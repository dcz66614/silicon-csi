"""T17: replay CLI writes the three simulated worlds and does not read hidden truth."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from silicon_csi.cases.generator import generate_case
from silicon_csi.cases.recipes import load_recipe
from silicon_csi.cases.schema import Recipe
from silicon_csi.cases.storage import save_case
from silicon_csi.cli import main
from silicon_csi.core.simulator import simulate
from silicon_csi.evaluation.benchmark import DEV_CATEGORIES, fault_for

PROJECT_ROOT = Path(__file__).resolve().parents[2]
RECIPE_PATH = PROJECT_ROOT / "recipes" / "via_basic_v1.json"
REQUIRED = (
    "hypothesis_fit_loss",
    "repair_target_error_before",
    "repair_target_error_after",
    "delta_error",
    "same_seed",
    "simulated_only",
    "candidate_fault_world",
    "candidate_repaired_world",
    "design_target",
)


@pytest.fixture(scope="module")
def recipe() -> Recipe:
    return load_recipe(RECIPE_PATH)


def test_replay_cli_writes_real_worlds(
    recipe: Recipe,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seed = 1
    fault = fault_for(seed, DEV_CATEGORIES[seed % len(DEV_CATEGORIES)], recipe)
    assert fault is not None
    generated = generate_case(recipe, "CASE-001", seed, fault)
    save_case(generated.bundle, generated.observations, base=tmp_path)
    hypothesis_path = tmp_path / "top1.json"
    hypothesis_path.write_text(
        json.dumps(
            {
                "rank": 1,
                "fault_type": fault.fault_type,
                "step_id": fault.step_id,
                "parameters": dict(fault.parameters),
                "loss": 0.0,
                "relative_weight": 1.0,
                "supporting_evidence": ["image_fit"],
            }
        ),
        encoding="utf-8",
    )

    def refuse_truth(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("replay must not read private truth")

    monkeypatch.setattr("silicon_csi.cli.load_private_truth", refuse_truth)
    first_dir = tmp_path / "replay-a"
    second_dir = tmp_path / "replay-b"
    command = [
        "replay",
        "--case-id",
        "CASE-001",
        "--hypothesis",
        str(hypothesis_path),
        "--base",
        str(tmp_path),
        "--recipe",
        str(RECIPE_PATH),
    ]
    assert main([*command, "--out", str(first_dir)]) == 0
    assert main([*command, "--out", str(second_dir)]) == 0

    first = json.loads((first_dir / "counterfactual.json").read_text(encoding="utf-8"))
    second = json.loads((second_dir / "counterfactual.json").read_text(encoding="utf-8"))
    assert first == second
    for field in REQUIRED:
        assert field in first
    assert first["schema_version"] == "1.0"
    assert first["case_id"] == "CASE-001"
    assert first["same_seed"] is True
    assert first["simulated_only"] is True
    assert first["delta_error"] > 0.0
    assert first["root_cause_supported"] is True
    dumped = json.dumps(first)
    assert "master_seed" not in dumped
    assert "true_hypothesis" not in dumped

    expected_fault = simulate(recipe, overrides=fault).final_grid
    expected_nominal = simulate(recipe).final_grid
    assert np.array_equal(np.load(first_dir / "candidate_fault_world.npy"), expected_fault)
    assert np.array_equal(np.load(first_dir / "candidate_repaired_world.npy"), expected_nominal)
    assert np.array_equal(np.load(first_dir / "design_target.npy"), expected_nominal)
    assert first["candidate_fault_world"] == simulate(recipe, overrides=fault).final_digest
    assert first["candidate_repaired_world"] == simulate(recipe).final_digest
    assert first["design_target"] == simulate(recipe).final_digest

    missing = main(
        [
            "replay",
            "--case-id",
            "CASE-NONE",
            "--hypothesis",
            str(hypothesis_path),
            "--base",
            str(tmp_path),
            "--recipe",
            str(RECIPE_PATH),
            "--out",
            str(tmp_path / "missing"),
        ]
    )
    assert missing == 4
    invalid_case = main(
        [
            "replay",
            "--case-id",
            "1BAD",
            "--hypothesis",
            str(hypothesis_path),
            "--out",
            str(tmp_path / "bad-case"),
        ]
    )
    assert invalid_case == 2
    bad_hypothesis = tmp_path / "bad.json"
    bad_hypothesis.write_text("{}", encoding="utf-8")
    invalid_hypothesis = main(
        [
            "replay",
            "--case-id",
            "CASE-001",
            "--hypothesis",
            str(bad_hypothesis),
            "--base",
            str(tmp_path),
            "--recipe",
            str(RECIPE_PATH),
            "--out",
            str(tmp_path / "bad-hypothesis"),
        ]
    )
    assert invalid_hypothesis == 2


def test_replay_cli_rejects_recipe_hash_mismatch(
    recipe: Recipe,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    generated = generate_case(recipe, "CASE-001", 1)
    save_case(generated.bundle, generated.observations, base=tmp_path)
    steps = list(recipe.steps)
    index = next(index for index, step in enumerate(steps) if step.type == "ETCH")
    steps[index] = steps[index].model_copy(update={"depth": steps[index].depth + 1})
    other_recipe = recipe.model_copy(update={"steps": tuple(steps)})
    other_path = tmp_path / "other_recipe.json"
    other_path.write_text(other_recipe.model_dump_json(indent=2), encoding="utf-8")
    hypothesis_path = tmp_path / "hypothesis.json"
    hypothesis_path.write_text(json.dumps({"fault_type": "H0"}), encoding="utf-8")

    code = main(
        [
            "replay",
            "--case-id",
            "CASE-001",
            "--hypothesis",
            str(hypothesis_path),
            "--base",
            str(tmp_path),
            "--recipe",
            str(other_path),
            "--out",
            str(tmp_path / "mismatch"),
        ]
    )

    assert code == 2
    assert "recipe_hash" in capsys.readouterr().err


def test_replay_cli_rejects_unhashable_fault_type(
    recipe: Recipe,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    generated = generate_case(recipe, "CASE-001", 1)
    save_case(generated.bundle, generated.observations, base=tmp_path)
    hypothesis_path = tmp_path / "hypothesis.json"
    hypothesis_path.write_text(
        json.dumps({"fault_type": ["MASK_SHIFT"], "step_id": "S03"}),
        encoding="utf-8",
    )

    code = main(
        [
            "replay",
            "--case-id",
            "CASE-001",
            "--hypothesis",
            str(hypothesis_path),
            "--base",
            str(tmp_path),
            "--recipe",
            str(RECIPE_PATH),
            "--out",
            str(tmp_path / "unhashable"),
        ]
    )

    assert code == 2
    assert capsys.readouterr().err
