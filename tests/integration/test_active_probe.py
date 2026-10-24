"""T16: active probing updates the posterior and stays inside the check budget."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from silicon_csi.cases.generator import generate_case, rebuild_observation_service
from silicon_csi.cases.observation import replay_recorded_probes
from silicon_csi.cases.recipes import load_recipe
from silicon_csi.cases.schema import FaultSpec, ObservationProfile, Recipe
from silicon_csi.cases.storage import (
    MEASUREMENT_COLUMNS,
    load_observations,
    load_private_truth,
    load_public_case,
    save_case,
)
from silicon_csi.cli import main
from silicon_csi.diagnostics.infer import (
    PROBE_SELECTION,
    PublicObservations,
    diagnose,
    evaluate_posterior,
    run_active_inspection,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
RECIPE_PATH = PROJECT_ROOT / "recipes" / "via_basic_v1.json"
DIAGNOSTICS = PROJECT_ROOT / "src" / "silicon_csi" / "diagnostics"


@pytest.fixture(scope="module")
def recipe() -> Recipe:
    return load_recipe(RECIPE_PATH)


def test_diagnostics_do_not_read_private_truth() -> None:
    for path in DIAGNOSTICS.glob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert "PrivateTruth" not in text
        assert "load_private_truth" not in text
        assert "data/private" not in text
        assert "._grid" not in text


def test_no_disagreement_spends_nothing(recipe: Recipe) -> None:
    generated = generate_case(recipe, "CASE-ONE", 11, inspection_budget=4)
    service = generated.observations
    report = diagnose(
        generated.bundle.public_case,
        PublicObservations(image=service.image, records=service.observations),
        max_simulations=1,
        recipe=recipe,
        service=service,
    )

    assert report.probe_cost_spent == 0
    assert service.remaining_budget == 4
    assert report.probe_selection == PROBE_SELECTION


def _active_run(recipe: Recipe, seed: int, budget: int) -> tuple[object, ...]:
    fault = FaultSpec(step_id="S03", fault_type="MASK_SHIFT", parameters={"mask_shift": 4})
    # A coarse public image leaves several candidates alive, so the next probe
    # has a real disagreement and the posterior can move.
    profile = ObservationProfile(
        image_shape=(4, 4),
        label_flip_probability=0.02,
        height_sigma=1.0,
        public_height_probe_x=(64,),
    )
    generated = generate_case(
        recipe,
        "CASE-ACT",
        seed,
        fault,
        observation_profile=profile,
        inspection_budget=budget,
    )
    service = generated.observations
    public = generated.bundle.public_case
    observations = PublicObservations(image=service.image, records=service.observations)
    before = evaluate_posterior(recipe, public, observations.image, observations.records)
    active = run_active_inspection(recipe, public, observations, service)
    after = evaluate_posterior(
        recipe, public, active.observations.image, active.observations.records
    )
    return before, active, after, service


def test_probe_updates_the_posterior_and_stays_in_budget(recipe: Recipe) -> None:
    budget = 2
    before, active, after, service = _active_run(recipe, 21, budget)
    again_before, again_active, again_after, again_service = _active_run(recipe, 21, budget)

    assert active.steps
    assert all(step.cost <= step.remaining_before for step in active.steps)
    assert all(step.charged <= step.remaining_before for step in active.steps)
    assert all(step.score_kind == "heuristic" for step in active.steps)
    assert all(step.note == PROBE_SELECTION for step in active.steps)
    spent = sum(step.charged for step in active.steps)
    assert 0 < spent <= budget
    assert service.remaining_budget == budget - spent
    assert service.remaining_budget >= 0
    assert sum(record.cost for record in service.observations) == spent

    before_weights = [score.posterior for score in before.scores]
    after_weights = [score.posterior for score in after.scores]
    assert after_weights == pytest.approx([score.posterior for score in active.posterior.scores])
    assert active.steps[0].weighted_prediction_disagreement > 0
    assert (
        max(abs(left - right) for left, right in zip(before_weights, after_weights, strict=True))
        > 1e-3
    )
    before_nll = [score.negative_log_likelihood for score in before.scores]
    after_nll = [score.negative_log_likelihood for score in after.scores]
    assert before_nll != after_nll

    assert [(step.probe, step.x, step.z, step.charged) for step in active.steps] == [
        (step.probe, step.x, step.z, step.charged) for step in again_active.steps
    ]
    assert after_weights == pytest.approx([score.posterior for score in again_after.scores])
    assert again_service.remaining_budget == service.remaining_budget
    assert before_weights == pytest.approx([score.posterior for score in again_before.scores])


def test_replay_and_cli_probe_are_deterministic(recipe: Recipe, tmp_path: Path) -> None:
    fault = FaultSpec(step_id="S03", fault_type="MASK_SHIFT", parameters={"mask_shift": 4})
    generated = generate_case(recipe, "CASE-REPLAY", 21, fault, inspection_budget=1)
    original = generated.observations.height_probe(20)
    save_case(generated.bundle, generated.observations, base=tmp_path)

    public = load_public_case("CASE-REPLAY", tmp_path)
    truth = load_private_truth("CASE-REPLAY", tmp_path)
    rebuilt = rebuild_observation_service(recipe, public, truth)
    replay_recorded_probes(rebuilt, load_observations(public, tmp_path))
    repeated = rebuilt.height_probe(20)

    assert repeated.value == original.value
    assert repeated.z is None
    assert rebuilt.remaining_budget == generated.observations.remaining_budget == 0

    out = tmp_path / "inspect-out"
    code = main(
        [
            "inspect",
            "--case-id",
            "CASE-REPLAY",
            "--probe",
            "HEIGHT_PROBE",
            "--x",
            "20",
            "--base",
            str(tmp_path),
            "--recipe",
            str(RECIPE_PATH),
            "--out",
            str(out),
        ]
    )
    refused = main(
        [
            "inspect",
            "--case-id",
            "CASE-REPLAY",
            "--probe",
            "HEIGHT_PROBE",
            "--x",
            "21",
            "--base",
            str(tmp_path),
            "--recipe",
            str(RECIPE_PATH),
            "--out",
            str(out),
        ]
    )
    invalid = main(
        [
            "inspect",
            "--case-id",
            "CASE-REPLAY",
            "--probe",
            "HEIGHT_PROBE",
            "--x",
            "999",
            "--base",
            str(tmp_path),
            "--recipe",
            str(RECIPE_PATH),
            "--out",
            str(out),
        ]
    )

    assert code == 0
    assert refused == 3
    assert invalid == 2
    history = load_observations(public, tmp_path)
    assert history[-1]["x"] == 20
    assert history[-1]["z"] is None
    assert sum(int(record["cost"]) for record in history) == 1
    with (out / "measurements.csv").open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        assert reader.fieldnames == list(MEASUREMENT_COLUMNS)
        rows = list(reader)
    assert any(row["probe_type"] == "HEIGHT_PROBE" and row["z"] == "" for row in rows)
    assert all(row["z"] == "" for row in rows if row["probe_type"] != "MATERIAL_PROBE")
    assert "None" not in (out / "measurements.csv").read_text(encoding="utf-8")


def test_active_diagnosis_reports_the_heuristic(recipe: Recipe, tmp_path: Path) -> None:
    fault = FaultSpec(step_id="S03", fault_type="MASK_SHIFT", parameters={"mask_shift": 4})
    generated = generate_case(recipe, "CASE-CLI-ACT", 4, fault, inspection_budget=2)
    save_case(generated.bundle, generated.observations, base=tmp_path)
    out = tmp_path / "diagnosis-out"
    code = main(
        [
            "diagnose",
            "--case-id",
            "CASE-CLI-ACT",
            "--base",
            str(tmp_path),
            "--recipe",
            str(RECIPE_PATH),
            "--out",
            str(out),
            "--active",
            "--max-simulations",
            "20",
            "--overwrite",
        ]
    )

    assert code == 0
    payload = json.loads((out / "diagnosis.json").read_text(encoding="utf-8"))
    budget = generated.bundle.public_case.inspection_budget
    assert payload["probe_selection"] == PROBE_SELECTION
    assert "heuristic" in payload["probe_selection"]
    assert "not exact expected information gain" in payload["probe_selection"]
    assert 0 <= payload["probe_cost_spent"] <= budget
    history = load_observations(generated.bundle.public_case, tmp_path)
    assert sum(int(record["cost"]) for record in history) == payload["probe_cost_spent"]
    with (out / "measurements.csv").open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        assert reader.fieldnames == list(MEASUREMENT_COLUMNS)
        rows = list(reader)
    assert rows
    assert all(row["z"] == "" for row in rows if row["probe_type"] != "MATERIAL_PROBE")
