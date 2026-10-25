"""T22: fault limits, empty budgets, grid bounds, and spec exit codes.

The frozen parameters live in ``configs/frozen_v1.yaml``. These tests prepare
the TEST seed list and do not generate or score seeds 20000-20099.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
import yaml
from pydantic import ValidationError

from silicon_csi.cases.generator import generate_case
from silicon_csi.cases.recipes import load_recipe
from silicon_csi.cases.schema import (
    FaultSpec,
    InitStep,
    ObservationProfile,
    Recipe,
)
from silicon_csi.cases.storage import load_private_truth, save_case
from silicon_csi.cli import main
from silicon_csi.config import SimulationConfig
from silicon_csi.core.materials import Material
from silicon_csi.core.simulator import simulate
from silicon_csi.diagnostics.hypotheses import (
    DEFAULT_MAX_SIMULATIONS,
    H0_PRIOR,
    enumerate_hypotheses,
)
from silicon_csi.diagnostics.infer import (
    _HEIGHT_SLACK_CELLS,
    _OUT_OF_MODEL_IMAGE_DISAGREEMENT,
    one_height_cell_nll,
)
from silicon_csi.evaluation.benchmark import load_bench_config, prepare_test_run, prepare_val_run

PROJECT_ROOT = Path(__file__).resolve().parents[2]
RECIPE_PATH = PROJECT_ROOT / "recipes" / "via_basic_v1.json"
FROZEN_PATH = PROJECT_ROOT / "configs" / "frozen_v1.yaml"
STANDARD_PATH = PROJECT_ROOT / "configs" / "standard.yaml"
BENCH_TEST_PATH = PROJECT_ROOT / "configs" / "bench_test.yaml"


@pytest.fixture
def recipe() -> Recipe:
    return load_recipe(RECIPE_PATH)


def _resized(recipe: Recipe, width: int, height: int) -> Recipe:
    config = recipe.simulation.model_copy(update={"width": width, "height": height})
    return recipe.model_copy(update={"simulation": config})


@pytest.mark.parametrize(
    ("fault", "kind"),
    [
        (
            FaultSpec(step_id="S03", fault_type="MASK_SHIFT", parameters={"mask_shift": -6}),
            "mask_low",
        ),
        (
            FaultSpec(step_id="S03", fault_type="MASK_SHIFT", parameters={"mask_shift": 6}),
            "mask_high",
        ),
        (
            FaultSpec(step_id="S04", fault_type="OVERETCH", parameters={"extra_depth": 6}),
            "etch_high",
        ),
        (
            FaultSpec(step_id="S06", fault_type="UNDERDEPOSIT", parameters={"delta": 8}),
            "deposit_high",
        ),
        (
            FaultSpec(
                step_id="S04",
                fault_type="PARTICLE_BLOCK",
                parameters={"x_start": 48, "x_end": 50},
            ),
            "particle_narrow",
        ),
        (
            FaultSpec(
                step_id="S04",
                fault_type="PARTICLE_BLOCK",
                parameters={"x_start": 74, "x_end": 80},
            ),
            "particle_wide",
        ),
        (
            FaultSpec(
                step_id="S04",
                fault_type="PARTICLE_BLOCK",
                parameters={"x_start": 48, "x_end": 55},
            ),
            "particle_max_width",
        ),
    ],
)
def test_extreme_legal_faults_change_the_via_geometry(
    recipe: Recipe, fault: FaultSpec, kind: str
) -> None:
    original = recipe.model_dump()
    original_file = RECIPE_PATH.read_bytes()
    nominal = simulate(recipe)

    result = simulate(recipe, overrides=fault)

    assert result.final_grid.shape == nominal.final_grid.shape == (96, 128)
    assert result.final_digest != nominal.final_digest
    assert recipe.model_dump() == original
    assert RECIPE_PATH.read_bytes() == original_file
    if kind == "mask_low":
        assert np.all(result.snapshots[4].grid[49:52, 42:74] == int(Material.AIR))
        assert np.all(result.snapshots[4].grid[49:52, 74:80] == int(Material.RESIST))
    elif kind == "mask_high":
        assert np.all(result.snapshots[4].grid[49:52, 54:86] == int(Material.AIR))
        assert np.all(result.snapshots[4].grid[49:52, 48:54] == int(Material.RESIST))
    elif kind == "etch_high":
        assert np.all(result.snapshots[5].grid[64:70, 48:80] == int(Material.AIR))
        assert np.all(result.snapshots[5].grid[70:71, 48:80] == int(Material.SI))
    elif kind == "deposit_high":
        assert np.all(result.snapshots[7].grid[58:64, 48:80] == int(Material.METAL))
        assert np.all(result.snapshots[7].grid[52:58, 48:80] == int(Material.AIR))
    elif kind == "particle_narrow":
        assert np.all(result.final_grid[52:64, 48:50] == int(Material.OXIDE))
        assert np.all(result.final_grid[52:64, 50:51] == int(Material.METAL))
    elif kind == "particle_wide":
        assert np.all(result.final_grid[52:64, 74:80] == int(Material.OXIDE))
        assert np.all(result.final_grid[52:64, 73:74] == int(Material.METAL))
    else:
        assert np.all(result.final_grid[52:64, 48:55] == int(Material.OXIDE))
        assert np.all(result.final_grid[52:64, 55:56] == int(Material.METAL))


def test_smallest_and_larger_grids_simulate(recipe: Recipe) -> None:
    tiny = Recipe(
        recipe_id="grid_min",
        simulation=SimulationConfig(width=1, height=1, substrate_start_z=1, seed=1),
        steps=(InitStep(id="S00", type="INIT", substrate_z=1),),
    )
    tiny_result = simulate(tiny)
    assert tiny_result.final_grid.shape == (1, 1)
    assert int(tiny_result.final_grid[0, 0]) == int(Material.AIR)

    with_silicon = Recipe(
        recipe_id="grid_min_si",
        simulation=SimulationConfig(width=1, height=2, substrate_start_z=1, seed=1),
        steps=(InitStep(id="S00", type="INIT", substrate_z=1),),
    )
    silicon = simulate(with_silicon)
    assert silicon.final_grid.shape == (2, 1)
    assert int(silicon.final_grid[0, 0]) == int(Material.AIR)
    assert int(silicon.final_grid[1, 0]) == int(Material.SI)

    small = simulate(_resized(recipe, 80, 64))
    assert small.final_grid.shape == (64, 80)
    with pytest.raises(ValidationError):
        _resized(recipe, 79, 64)
    with pytest.raises(ValidationError):
        _resized(recipe, 80, 63)

    large = simulate(_resized(recipe, 256, 192))
    assert large.final_grid.shape == (192, 256)
    assert large.final_digest != small.final_digest


def test_empty_and_exhausted_probe_budgets(recipe: Recipe, tmp_path: Path) -> None:
    empty = generate_case(recipe, "CASE-EMPTY", 3, inspection_budget=0)
    before = len(empty.observations.observations)
    assert empty.observations.remaining_budget == 0
    with pytest.raises(ValueError, match="inspection budget exhausted"):
        empty.observations.request_probe("HEIGHT_PROBE", 16)
    assert empty.observations.remaining_budget == 0
    assert len(empty.observations.observations) == before

    save_case(empty.bundle, empty.observations, base=tmp_path)
    refused = main(
        [
            "inspect",
            "--case-id",
            "CASE-EMPTY",
            "--probe",
            "HEIGHT_PROBE",
            "--x",
            "16",
            "--base",
            str(tmp_path),
            "--recipe",
            str(RECIPE_PATH),
            "--out",
            str(tmp_path / "empty-inspect"),
        ]
    )
    assert refused == 3
    assert not (tmp_path / "empty-inspect").exists()

    spent = generate_case(recipe, "CASE-SPENT", 5, inspection_budget=1)
    spent.observations.request_probe("HEIGHT_PROBE", 16)
    assert spent.observations.remaining_budget == 0
    with pytest.raises(ValueError, match="inspection budget exhausted"):
        spent.observations.request_probe("MATERIAL_PROBE", 16, 64)
    assert spent.observations.remaining_budget == 0


def test_no_fault_dev_case_repeats_and_ranks_h0(
    recipe: Recipe,
    tmp_path: Path,
) -> None:
    assert (
        main(
            [
                "generate",
                "--seed",
                "0",
                "--difficulty",
                "standard",
                "--out",
                str(tmp_path / "data" / "cases"),
            ]
        )
        == 0
    )
    truth = load_private_truth("DEV-000", tmp_path)
    public_text = (tmp_path / "data" / "cases" / "DEV-000" / "public.json").read_text(
        encoding="utf-8"
    )
    assert truth.true_hypothesis is None
    assert truth.golden_final_grid_sha256 == truth.faulty_final_grid_sha256
    assert "true_hypothesis" not in public_text
    assert "master_seed" not in public_text

    payloads = []
    for name in ("first", "second"):
        out = tmp_path / name
        assert (
            main(
                [
                    "diagnose",
                    "--case-id",
                    "DEV-000",
                    "--base",
                    str(tmp_path),
                    "--recipe",
                    str(RECIPE_PATH),
                    "--out",
                    str(out),
                    "--max-simulations",
                    "300",
                ]
            )
            == 0
        )
        payloads.append(json.loads((out / "diagnosis.json").read_text(encoding="utf-8")))

    space = enumerate_hypotheses(recipe)
    assert payloads[0]["status"] == "ok"
    assert payloads[0]["top_candidates"][0]["fault_type"] == "H0"
    assert payloads[0]["top_candidates"][0]["step_id"] is None
    assert payloads[0]["evaluated_hypotheses"] == len(space.hypotheses)
    assert payloads[0]["search_truncated"] is False
    assert payloads[0]["evaluated_hypotheses"] <= DEFAULT_MAX_SIMULATIONS
    assert payloads[0]["elapsed_ms"] > 0
    assert payloads[1]["elapsed_ms"] > 0
    first = {key: value for key, value in payloads[0].items() if key != "elapsed_ms"}
    second = {key: value for key, value in payloads[1].items() if key != "elapsed_ms"}
    assert first == second


def test_invalid_configs_use_the_spec_exit_codes(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    missing_out = tmp_path / "missing-out"
    missing = main(
        ["benchmark", "--config", str(tmp_path / "absent.yaml"), "--out", str(missing_out)]
    )
    missing_err = capsys.readouterr().err
    assert missing == 2
    assert "benchmark config not found" in missing_err
    assert not missing_out.exists()

    bad_yaml = tmp_path / "bad.yaml"
    bad_yaml.write_text("schema_version: [\n", encoding="utf-8")
    bad_out = tmp_path / "bad-out"
    bad = main(["benchmark", "--config", str(bad_yaml), "--out", str(bad_out)])
    assert bad == 2
    assert capsys.readouterr().err.strip() != ""
    assert not bad_out.exists()

    def write_config(name: str, body: str) -> Path:
        path = tmp_path / name
        path.write_text(body, encoding="utf-8")
        return path

    wrong_version = write_config(
        "version.yaml",
        'schema_version: "2.0"\nprofile: val\nseeds:\n  start: 10000\n  end: 10000\n'
        "difficulty: standard\nmax_simulations: 300\n",
    )
    assert main(["benchmark", "--config", str(wrong_version), "--out", str(tmp_path / "v")]) == 2
    assert "schema_version" in capsys.readouterr().err
    assert not (tmp_path / "v").exists()

    inverted = write_config(
        "inverted.yaml",
        'schema_version: "1.0"\nprofile: val\nseeds:\n  start: 10010\n  end: 10000\n'
        "difficulty: standard\nmax_simulations: 300\n",
    )
    assert main(["benchmark", "--config", str(inverted), "--out", str(tmp_path / "inv")]) == 2
    assert not (tmp_path / "inv").exists()

    zero_budget = write_config(
        "zero.yaml",
        'schema_version: "1.0"\nprofile: val\nseeds:\n  start: 10000\n  end: 10000\n'
        "difficulty: standard\nmax_simulations: 0\n",
    )
    assert main(["benchmark", "--config", str(zero_budget), "--out", str(tmp_path / "zero")]) == 2
    assert "max_simulations" in capsys.readouterr().err

    assert (
        main(
            [
                "generate",
                "--seed",
                "2",
                "--difficulty",
                "standard",
                "--out",
                str(tmp_path / "data" / "cases"),
            ]
        )
        == 0
    )
    capsys.readouterr()
    diagnosis_out = tmp_path / "diagnosis-zero"
    exhausted = main(
        [
            "diagnose",
            "--case-id",
            "DEV-002",
            "--base",
            str(tmp_path),
            "--recipe",
            str(RECIPE_PATH),
            "--out",
            str(diagnosis_out),
            "--max-simulations",
            "0",
        ]
    )
    assert exhausted == 3
    assert "budget" in capsys.readouterr().err
    assert not diagnosis_out.exists()

    missing_case = main(
        [
            "diagnose",
            "--case-id",
            "DEV-NONE",
            "--base",
            str(tmp_path),
            "--recipe",
            str(RECIPE_PATH),
            "--out",
            str(tmp_path / "no-case"),
        ]
    )
    assert missing_case == 4
    assert not (tmp_path / "no-case").exists()


def test_frozen_parameters_are_locked_and_a_retuned_test_config_is_refused(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    frozen = yaml.safe_load(FROZEN_PATH.read_text(encoding="utf-8"))
    standard = yaml.safe_load(STANDARD_PATH.read_text(encoding="utf-8"))
    bench_test = yaml.safe_load(BENCH_TEST_PATH.read_text(encoding="utf-8"))

    assert frozen["schema_version"] == "1.0"
    assert frozen["profile"] == "test"
    assert frozen["seeds"] == {"start": 20000, "end": 20099}
    assert frozen["seeds"] == bench_test["seeds"]
    assert bench_test["freeze_after_run"] is True
    assert bench_test["frozen_parameters"] == "configs/frozen_v1.yaml"
    assert frozen["difficulty"] == "standard"
    assert frozen["difficulty"] == standard["profile"]
    assert frozen["max_simulations"] == DEFAULT_MAX_SIMULATIONS == standard["max_simulations"]
    assert frozen["inspection_budget"] == standard["inspection_budget"] == 8
    assert frozen["simulation"]["width"] == standard["simulation"]["width"] == 128
    assert frozen["simulation"]["height"] == standard["simulation"]["height"] == 96
    assert frozen["simulation"]["substrate_start_z"] == standard["simulation"]["substrate_start_z"]
    assert frozen["observation"] == standard["observation"]
    assert frozen["priors"]["h0"] == pytest.approx(H0_PRIOR)
    assert frozen["priors"]["fault_mass"] == pytest.approx(1.0 - H0_PRIOR)
    assert frozen["thresholds"]["out_of_model_image_disagreement"] == pytest.approx(
        _OUT_OF_MODEL_IMAGE_DISAGREEMENT
    )
    assert frozen["thresholds"]["height_slack_cells"] == pytest.approx(_HEIGHT_SLACK_CELLS)
    assert frozen["thresholds"]["ambiguous_rule"] == "one_height_cell"
    profile = ObservationProfile.model_validate(frozen["observation"])
    assert one_height_cell_nll(profile) == pytest.approx(1.0 / (2.0 * profile.height_sigma**2))
    assert frozen["calibration"]["temperature"] is None
    assert frozen["bootstrap"] == {"B": 1000, "seed": 20261023, "unit": "case", "ci": 0.95}

    loaded = load_bench_config(FROZEN_PATH)
    with pytest.raises(ValueError, match="TEST seeds 20000-20099"):
        prepare_val_run(loaded)
    prepared = prepare_test_run(loaded)
    assert prepared["seeds"] == tuple(range(20_000, 20_100))
    assert prepare_test_run(load_bench_config(BENCH_TEST_PATH)) == prepared

    retuned = dict(loaded)
    retuned["max_simulations"] = 299
    tampered = tmp_path / "retuned.yaml"
    tampered.write_text(yaml.safe_dump(retuned), encoding="utf-8")
    with pytest.raises(ValueError, match="TEST seeds 20000-20099"):
        prepare_test_run(load_bench_config(tampered))
    out = tmp_path / "frozen-out"
    code = main(["benchmark", "--config", str(tampered), "--out", str(out)])
    assert code == 2
    assert "TEST seeds 20000-20099" in capsys.readouterr().err
    assert not out.exists()
