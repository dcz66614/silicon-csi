"""T21: CLI commands export a DEV case and keep truth out of the public commands."""

from __future__ import annotations

import ast
import csv
import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from silicon_csi.cases.generator import generate_case
from silicon_csi.cases.recipes import load_recipe
from silicon_csi.cases.schema import Recipe
from silicon_csi.cases.storage import MEASUREMENT_COLUMNS, save_case
from silicon_csi.cli import main
from silicon_csi.core.simulator import SimulationResult, simulate
from silicon_csi.diagnostics.counterfactual import hypothesis_from_mapping, replay_counterfactual
from silicon_csi.diagnostics.infer import PublicObservations, diagnose
from silicon_csi.evaluation.benchmark import (
    DEV_CATEGORIES,
    fault_for,
    run_benchmark,
)
from silicon_csi.reporting.exporter import EVENT_FIELDS, WORLD_CSV_COLUMNS
from silicon_csi.reporting.plots import WATERMARK

PROJECT_ROOT = Path(__file__).resolve().parents[2]
RECIPE_PATH = PROJECT_ROOT / "recipes" / "via_basic_v1.json"
TEST_CONFIG = PROJECT_ROOT / "configs" / "bench_test.yaml"
COMMANDS = ("simulate", "generate", "diagnose", "inspect", "replay", "benchmark")
HELP_FLAG = {
    "simulate": "--recipe",
    "generate": "--seed",
    "diagnose": "--case-id",
    "inspect": "--probe",
    "replay": "--hypothesis",
    "benchmark": "--config",
}
BANNED_TEXT = (
    "master_seed",
    "fault_seed",
    "true_hypothesis",
    "golden_final_grid_sha256",
    "faulty_final_grid_sha256",
    "identifiability_tag",
)
TIMING_KEYS = {"wall_clock_s", "report_path", "elapsed_ms", "Runtime"}
BENCHMARK_HEADER = (
    "case_id",
    "category",
    "full_top1_hit",
    "full_top3_hit",
    "b0_top1_hit",
    "b1_top1_hit",
)


@pytest.fixture(scope="module")
def recipe() -> Recipe:
    return load_recipe(RECIPE_PATH)


def test_every_subcommand_help_exits_zero(capsys: pytest.CaptureFixture[str]) -> None:
    for command in COMMANDS:
        with pytest.raises(SystemExit) as caught:
            main([command, "--help"])
        assert caught.value.code == 0
        text = capsys.readouterr().out
        assert command in text
        assert HELP_FLAG[command] in text
        assert "--overwrite" in text


def test_simulate_exports_and_refuses_a_second_write(
    recipe: Recipe,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    out = tmp_path / "golden"
    command = ["simulate", "--recipe", str(RECIPE_PATH), "--out", str(out)]
    assert main(command) == 0
    result = simulate(recipe)

    loaded = np.load(out / "final_grid.npy")
    assert loaded.dtype == np.uint8
    assert np.array_equal(loaded, result.final_grid)
    _assert_world_csv(out / "world.csv", result, result.recipe_id)
    timeline = json.loads((out / "timeline.json").read_text(encoding="utf-8"))
    assert timeline["watermark"] == WATERMARK
    assert timeline["final_digest"] == result.final_digest
    _assert_watermark_png(out / "final.png")
    _assert_watermark_png(out / "timeline.png")
    assert WATERMARK in (out / "report.md").read_text(encoding="utf-8")
    _assert_event(out / "events.jsonl", "simulate", result.recipe_id)
    _assert_no_truth(out)

    before = (out / "final_grid.npy").read_bytes()
    capsys.readouterr()
    assert main(command) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "overwrite" in captured.err
    assert (out / "final_grid.npy").read_bytes() == before
    assert main([*command, "--overwrite"]) == 0
    assert np.array_equal(np.load(out / "final_grid.npy"), result.final_grid)

    missing = tmp_path / "missing-recipe.json"
    missing_out = tmp_path / "not-created"
    assert main(["simulate", "--recipe", str(missing), "--out", str(missing_out)]) == 2
    assert "recipe file not found" in capsys.readouterr().err
    assert not missing_out.exists()


def test_generate_writes_a_dev_case_and_refuses_overwrite(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    first = tmp_path / "one"
    second = tmp_path / "two"
    command = [
        "generate",
        "--seed",
        "4",
        "--difficulty",
        "standard",
        "--out",
        str(first / "data" / "cases"),
    ]
    assert main(command) == 0
    public = first / "data" / "cases" / "DEV-004" / "public.json"
    private = first / "data" / "private" / "DEV-004.json"
    results = first / "data" / "results" / "DEV-004"
    assert public.is_file()
    assert private.is_file()
    public_text = public.read_text(encoding="utf-8")
    assert "true_hypothesis" not in public_text
    assert "master_seed" not in public_text
    assert "master_seed" in private.read_text(encoding="utf-8")
    _assert_header(results / "measurements.csv", MEASUREMENT_COLUMNS)
    _assert_watermark_png(results / "observation.png")
    assert WATERMARK in (results / "report.md").read_text(encoding="utf-8")
    summary = json.loads((results / "summary.json").read_text(encoding="utf-8"))
    assert summary["case_id"] == "DEV-004"
    assert summary["watermark"] == WATERMARK
    assert "seed" not in summary
    _assert_no_truth(results)

    second_command = [
        "generate",
        "--seed",
        "4",
        "--difficulty",
        "standard",
        "--out",
        str(second / "data" / "cases"),
    ]
    assert main(second_command) == 0
    first_image = (first / "data" / "cases" / "DEV-004" / "observed_lowres.png").read_bytes()
    second_image = (second / "data" / "cases" / "DEV-004" / "observed_lowres.png").read_bytes()
    assert first_image == second_image

    assert main(command) == 2
    assert "overwrite" in capsys.readouterr().err
    assert (
        main(
            ["generate", "--seed", "-1", "--difficulty", "standard", "--out", str(tmp_path / "bad")]
        )
        == 2
    )
    assert capsys.readouterr().err.strip() != ""
    assert (
        main(["generate", "--seed", "4", "--difficulty", "nope", "--out", str(tmp_path / "bad")])
        == 2
    )
    assert "unknown difficulty" in capsys.readouterr().err


def test_diagnose_inspect_and_replay_hide_truth(
    recipe: Recipe,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    seed = 1
    fault = fault_for(seed, DEV_CATEGORIES[seed % len(DEV_CATEGORIES)], recipe)
    generated = generate_case(recipe, "DEV-001", seed, fault)
    save_case(generated.bundle, generated.observations, base=tmp_path)
    public = generated.bundle.public_case
    observations = PublicObservations(
        image=generated.observations.image,
        records=generated.observations.observations,
    )
    expected = diagnose(public, observations, recipe=recipe)

    diagnosis_out = tmp_path / "diagnosis"
    diagnose_command = [
        "diagnose",
        "--case-id",
        "DEV-001",
        "--base",
        str(tmp_path),
        "--recipe",
        str(RECIPE_PATH),
        "--out",
        str(diagnosis_out),
    ]
    assert main(diagnose_command) == 0
    payload = json.loads((diagnosis_out / "diagnosis.json").read_text(encoding="utf-8"))
    assert [row["fault_type"] for row in payload["top_candidates"]] == [
        candidate.fault_type for candidate in expected.top_candidates
    ]
    assert [row["parameters"] for row in payload["top_candidates"]] == [
        dict(candidate.parameters) for candidate in expected.top_candidates
    ]
    _assert_header(diagnosis_out / "measurements.csv", MEASUREMENT_COLUMNS)
    _assert_watermark_png(diagnosis_out / "observation.png")
    assert WATERMARK in (diagnosis_out / "report.md").read_text(encoding="utf-8")
    _assert_event(diagnosis_out / "events.jsonl", "diagnose", "DEV-001")
    _assert_no_truth(diagnosis_out)
    assert main(diagnose_command) == 2
    assert "overwrite" in capsys.readouterr().err

    inspect_out = tmp_path / "inspect"
    inspect_command = [
        "inspect",
        "--case-id",
        "DEV-001",
        "--probe",
        "HEIGHT_PROBE",
        "--x",
        "16",
        "--base",
        str(tmp_path),
        "--recipe",
        str(RECIPE_PATH),
        "--out",
        str(inspect_out),
    ]
    assert main(inspect_command) == 0
    _assert_header(inspect_out / "measurements.csv", MEASUREMENT_COLUMNS)
    with (inspect_out / "measurements.csv").open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    height_rows = [row for row in rows if row["probe_type"] == "HEIGHT_PROBE" and row["x"] == "16"]
    assert height_rows
    assert height_rows[-1]["z"] == ""
    inspection = json.loads((inspect_out / "inspection.json").read_text(encoding="utf-8"))
    assert inspection["case_id"] == "DEV-001"
    assert inspection["watermark"] == WATERMARK
    assert WATERMARK in (inspect_out / "report.md").read_text(encoding="utf-8")
    _assert_no_truth(inspect_out)
    assert main(inspect_command) == 2
    assert "overwrite" in capsys.readouterr().err

    hypothesis_path = tmp_path / "top1.json"
    hypothesis_path.write_text(json.dumps(payload["top_candidates"][0]), encoding="utf-8")
    replay_out = tmp_path / "replay"
    replay_command = [
        "replay",
        "--case-id",
        "DEV-001",
        "--hypothesis",
        str(hypothesis_path),
        "--base",
        str(tmp_path),
        "--recipe",
        str(RECIPE_PATH),
        "--out",
        str(replay_out),
    ]
    assert main(replay_command) == 0
    expected_replay = replay_counterfactual(
        public,
        hypothesis_from_mapping(payload["top_candidates"][0]),
        observations=observations,
        recipe=recipe,
    )
    written = json.loads((replay_out / "counterfactual.json").read_text(encoding="utf-8"))
    assert written["delta_error"] == pytest.approx(expected_replay.delta_error)
    assert written["same_seed"] is True
    assert np.array_equal(
        np.load(replay_out / "candidate_fault_world.npy"),
        expected_replay.candidate_fault_world.final_grid,
    )
    assert np.load(replay_out / "design_target.npy").dtype == np.uint8
    _assert_world_csv(
        replay_out / "world.csv",
        expected_replay.candidate_fault_world,
        "DEV-001",
    )
    _assert_watermark_png(replay_out / "candidate_fault_world.png")
    assert WATERMARK in (replay_out / "report.md").read_text(encoding="utf-8")
    _assert_no_truth(replay_out)
    before = (replay_out / "counterfactual.json").read_bytes()
    assert main(replay_command) == 2
    assert "overwrite" in capsys.readouterr().err
    assert (replay_out / "counterfactual.json").read_bytes() == before


def test_benchmark_matches_the_library_on_a_small_dev_config(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    config = tmp_path / "bench_dev_small.yaml"
    config.write_text(
        "\n".join(
            (
                'schema_version: "1.0"',
                "profile: dev",
                "seeds:",
                "  start: 0",
                "  end: 1",
                "difficulty: standard",
                "max_simulations: 300",
                "",
            )
        ),
        encoding="utf-8",
    )
    library_out = tmp_path / "library"
    cli_out = tmp_path / "cli"
    run_benchmark(config, library_out)
    command = ["benchmark", "--config", str(config), "--out", str(cli_out)]
    assert main(command) == 0
    library_report = json.loads((library_out / "report.json").read_text(encoding="utf-8"))
    written = json.loads((cli_out / "report.json").read_text(encoding="utf-8"))
    assert _without_timing(written) == _without_timing(library_report)
    assert written["split"] == "DEV"
    assert written["seeds"] == [0, 1]
    _assert_header(cli_out / "cases.csv", BENCHMARK_HEADER)
    assert WATERMARK in (cli_out / "report.md").read_text(encoding="utf-8")
    _assert_event(cli_out / "events.jsonl", "benchmark", "DEV")

    before = (cli_out / "report.json").read_bytes()
    assert main(command) == 2
    assert "overwrite" in capsys.readouterr().err
    assert (cli_out / "report.json").read_bytes() == before

    tampered = tmp_path / "bench_test_open.yaml"
    tampered.write_text(
        TEST_CONFIG.read_text(encoding="utf-8").replace(
            "max_simulations: 300",
            "max_simulations: 1",
            1,
        ),
        encoding="utf-8",
    )
    refused = tmp_path / "test-split"
    assert main(["benchmark", "--config", str(tampered), "--out", str(refused)]) == 2
    assert "TEST seeds 20000-20099" in capsys.readouterr().err
    assert not refused.exists()


def test_public_commands_do_not_name_scorer_or_private_truth() -> None:
    source = (PROJECT_ROOT / "src" / "silicon_csi" / "cli.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    names = {
        "_diagnose_command",
        "_inspect_command",
        "_replay_command",
        "_reopen_service",
        "_write_replay",
        "_write_inspection",
        "_diagnosis_body",
        "_replay_body",
    }
    found: set[str] = set()
    for node in tree.body:
        if not isinstance(node, ast.FunctionDef) or node.name not in names:
            continue
        found.add(node.name)
        for child in ast.walk(node):
            if isinstance(child, ast.Import | ast.ImportFrom):
                modules = []
                if isinstance(child, ast.ImportFrom):
                    modules.append(child.module or "")
                modules.extend(alias.name for alias in child.names)
                assert not any("scorer" in module or "PrivateTruth" in module for module in modules)
            if isinstance(child, ast.Name):
                assert child.id not in {"PrivateTruth", "scorer"}
            if isinstance(child, ast.Attribute):
                assert child.attr not in {"PrivateTruth", "scorer"}
    assert found == names


def test_running_public_commands_does_not_import_scorer(tmp_path: Path) -> None:
    script = tmp_path / "check_scorer_import.py"
    script.write_text(
        textwrap.dedent(
            """\
            import json
            import sys
            import tempfile
            from pathlib import Path

            from silicon_csi.cases.generator import generate_case
            from silicon_csi.cases.recipes import load_recipe
            from silicon_csi.cases.storage import save_case
            from silicon_csi.cli import main
            from silicon_csi.evaluation.benchmark import DEV_CATEGORIES, fault_for

            assert "silicon_csi.evaluation.scorer" not in sys.modules
            recipe = load_recipe(sys.argv[1])
            seed = 1
            category = DEV_CATEGORIES[seed % len(DEV_CATEGORIES)]
            fault = fault_for(seed, category, recipe)
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                generated = generate_case(recipe, "DEV-001", seed, fault)
                save_case(generated.bundle, generated.observations, base=root)
                hypothesis = root / "hypothesis.json"
                hypothesis.write_text(
                    json.dumps({"fault_type": "H0"}),
                    encoding="utf-8",
                )
                diagnose_out = root / "diagnosis"
                inspect_out = root / "inspect"
                replay_out = root / "replay"
                diagnose_args = [
                    "diagnose",
                    "--case-id",
                    "DEV-001",
                    "--base",
                    str(root),
                    "--recipe",
                    sys.argv[1],
                    "--out",
                    str(diagnose_out),
                ]
                inspect_args = [
                    "inspect",
                    "--case-id",
                    "DEV-001",
                    "--probe",
                    "HEIGHT_PROBE",
                    "--x",
                    "16",
                    "--base",
                    str(root),
                    "--recipe",
                    sys.argv[1],
                    "--out",
                    str(inspect_out),
                ]
                replay_args = [
                    "replay",
                    "--case-id",
                    "DEV-001",
                    "--hypothesis",
                    str(hypothesis),
                    "--base",
                    str(root),
                    "--recipe",
                    sys.argv[1],
                    "--out",
                    str(replay_out),
                ]
                assert main(diagnose_args) == 0
                assert main(inspect_args) == 0
                assert main(replay_args) == 0
                assert "silicon_csi.evaluation.scorer" not in sys.modules
                banned = (
                    "master_seed",
                    "true_hypothesis",
                    "fault_seed",
                    "golden_final_grid_sha256",
                    "faulty_final_grid_sha256",
                )
                for directory in (diagnose_out, inspect_out, replay_out):
                    for path in directory.rglob("*"):
                        if path.suffix.lower() not in {".json", ".md", ".csv", ".jsonl"}:
                            continue
                        text = path.read_text(encoding="utf-8")
                        for name in banned:
                            assert name not in text, name
            print("ok")
            """
        ),
        encoding="utf-8",
    )
    env = os.environ.copy()
    env["PYTHONPATH"] = str(PROJECT_ROOT / "src")
    completed = subprocess.run(
        [sys.executable, str(script), str(RECIPE_PATH)],
        check=False,
        capture_output=True,
        text=True,
        env=env,
        cwd=str(tmp_path),
    )
    assert completed.returncode == 0, completed.stderr
    assert "ok" in completed.stdout


def _assert_header(path: Path, columns: tuple[str, ...]) -> None:
    with path.open(encoding="utf-8", newline="") as handle:
        header = next(csv.reader(handle))
    assert header == list(columns)


def _assert_world_csv(path: Path, result: SimulationResult, case_id: str) -> None:
    step_id = result.final_snapshot.step_id
    assert isinstance(step_id, str) and step_id != ""
    rebuilt = np.full(result.final_grid.shape, np.uint8(255))
    seen = 0
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        assert reader.fieldnames == list(WORLD_CSV_COLUMNS)
        for row in reader:
            assert row["case_id"] == case_id
            if row["step_id"] != step_id:
                continue
            rebuilt[int(row["z"]), int(row["x"])] = np.uint8(int(row["material_code"]))
            seen += 1
    assert seen == rebuilt.size
    assert np.array_equal(rebuilt, result.final_grid)


def _assert_watermark_png(path: Path) -> None:
    with Image.open(path) as image:
        pixels = np.asarray(image.convert("RGB"))
    footer = pixels[-20:, :, :].reshape(-1, 3).astype(int)
    reddish = (footer[:, 0] - footer[:, 1] > 20) & (footer[:, 0] - footer[:, 2] > 20)
    assert int(reddish.sum()) > 0


def _assert_event(path: Path, event_type: str, case_id: str) -> None:
    row = json.loads(path.read_text(encoding="utf-8").splitlines()[0])
    assert tuple(sorted(row)) == tuple(sorted(EVENT_FIELDS))
    assert row["event_type"] == event_type
    assert row["case_id"] == case_id
    assert row["sequence_no"] == 1
    assert row["result_code"] == 0
    assert isinstance(row["timestamp_utc"], str) and row["timestamp_utc"].endswith("Z")


def _assert_no_truth(directory: Path) -> None:
    for path in directory.rglob("*"):
        if not path.is_file() or path.suffix.lower() not in {".json", ".md", ".csv", ".jsonl"}:
            continue
        text = path.read_text(encoding="utf-8")
        for banned in BANNED_TEXT:
            assert banned not in text
        if path.suffix.lower() == ".json":
            assert "seed" not in _json_keys(json.loads(text))


def _json_keys(value: object) -> set[str]:
    found: set[str] = set()
    if isinstance(value, dict):
        for key, item in value.items():
            found.add(str(key))
            found.update(_json_keys(item))
    elif isinstance(value, list):
        for item in value:
            found.update(_json_keys(item))
    return found


def _without_timing(value: object) -> object:
    if isinstance(value, dict):
        return {key: _without_timing(item) for key, item in value.items() if key not in TIMING_KEYS}
    if isinstance(value, list):
        return [_without_timing(item) for item in value]
    return value
