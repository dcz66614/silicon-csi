"""T15: diagnosis runner, Top-3 report, ambiguous / out_of_model, DEV scoring."""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

import numpy as np
import pytest
from pydantic import ValidationError

from silicon_csi.cases.generator import generate_case
from silicon_csi.cases.recipes import load_recipe, recipe_hash
from silicon_csi.cases.schema import ObservationProfile, PrivateTruth, PublicCase, Recipe
from silicon_csi.cases.storage import load_public_image, save_case
from silicon_csi.cli import main
from silicon_csi.config import PublicSimulationConfig
from silicon_csi.core.simulator import simulate
from silicon_csi.diagnostics.hypotheses import Hypothesis, enumerate_hypotheses
from silicon_csi.diagnostics.infer import (
    DiagnosisReport,
    PublicObservations,
    ScoredHypothesis,
    _suggest_next_check,
    diagnose,
    evaluate_posterior,
)
from silicon_csi.diagnostics.likelihood import predict_expected
from silicon_csi.evaluation.scorer import SUMMARY_RELATIVE_PATH, evaluate_dev_diagnosis, grade

PROJECT_ROOT = Path(__file__).resolve().parents[2]
RECIPE_PATH = PROJECT_ROOT / "recipes" / "via_basic_v1.json"
VALID_HASH = "sha256:" + "ab" * 32
REPORT_KEYS = {
    "ambiguous",
    "case_id",
    "elapsed_ms",
    "evaluated_hypotheses",
    "model_name",
    "probe_cost_spent",
    "probe_selection",
    "schema_version",
    "search_truncated",
    "simulator_digest",
    "status",
    "suggested_next_check",
    "top_candidates",
}
CANDIDATE_KEYS = {
    "fault_type",
    "loss",
    "parameters",
    "rank",
    "relative_weight",
    "step_id",
    "supporting_evidence",
}
KNOWN_FAULTS = {"H0", "MASK_SHIFT", "OVERETCH", "UNDERDEPOSIT", "PARTICLE_BLOCK"}
PRIVATE_FIELDS = (
    "true_hypothesis",
    "master_seed",
    "fault_seed",
    "golden_final_grid_sha256",
    "faulty_final_grid_sha256",
)


@pytest.fixture(scope="module")
def recipe() -> Recipe:
    return load_recipe(RECIPE_PATH)


def _profile(**overrides: object) -> ObservationProfile:
    payload: dict[str, object] = {
        "image_shape": (48, 64),
        "label_flip_probability": 0.02,
        "height_sigma": 1.0,
        "public_height_probe_x": (16, 32, 48, 64, 80, 96),
    }
    payload.update(overrides)
    return ObservationProfile.model_validate(payload)


def _public_case(
    recipe: Recipe,
    profile: ObservationProfile,
    case_id: str,
    *,
    inspection_budget: int = 8,
    allowed_probes: tuple[str, ...] = ("WINDOW_SCAN", "HEIGHT_PROBE", "MATERIAL_PROBE"),
) -> PublicCase:
    return PublicCase(
        case_id=case_id,
        recipe_id=recipe.recipe_id,
        recipe_hash=recipe_hash(recipe),
        simulation=PublicSimulationConfig(
            width=recipe.simulation.width,
            height=recipe.simulation.height,
            substrate_start_z=recipe.simulation.substrate_start_z,
        ),
        observation_profile=profile,
        inspection_budget=inspection_budget,
        allowed_probes=allowed_probes,
        public_image_file="observed_lowres.png",
        published_observations_file="observations.jsonl",
    )


def _identity(
    fault_type: str, step_id: str | None, parameters: dict[str, int]
) -> tuple[object, ...]:
    return (fault_type, step_id, tuple(sorted(parameters.items())))


def test_top3_is_ranked_structured_and_weights_are_normalised(recipe: Recipe) -> None:
    generated = generate_case(recipe, "CASE-RANK", 3)
    public_case = generated.bundle.public_case
    observations = PublicObservations(
        image=generated.observations.image,
        records=generated.observations.observations,
    )
    report = diagnose(public_case, observations, recipe=recipe)
    posterior = evaluate_posterior(
        recipe,
        public_case,
        observations.image,
        observations.records,
    )

    payload = json.loads(report.model_dump_json())
    assert set(payload) == REPORT_KEYS
    assert payload["schema_version"] == "1.0"
    assert payload["model_name"] == "generative-enumeration-v1"
    assert payload["case_id"] == "CASE-RANK"
    assert payload["status"] in {"ok", "out_of_model", "undetermined"}
    assert "probability" not in report.model_dump_json()
    for field in PRIVATE_FIELDS:
        assert field not in report.model_dump_json()

    rows = payload["top_candidates"]
    assert [row["rank"] for row in rows] == [1, 2, 3]
    assert all(set(row) == CANDIDATE_KEYS for row in rows)
    assert all(row["fault_type"] in KNOWN_FAULTS for row in rows)
    losses = [row["loss"] for row in rows]
    weights = [row["relative_weight"] for row in rows]
    assert losses == sorted(losses)
    assert weights == sorted(weights, reverse=True)
    assert all(0.0 <= weight <= 1.0 for weight in weights)

    scored = {
        _identity(
            "H0" if score.hypothesis.fault is None else score.hypothesis.fault.fault_type,
            None if score.hypothesis.fault is None else score.hypothesis.fault.step_id,
            {} if score.hypothesis.fault is None else dict(score.hypothesis.fault.parameters),
        ): score
        for score in posterior.scores
    }
    matched = []
    for candidate in report.top_candidates:
        score = scored[
            _identity(candidate.fault_type, candidate.step_id, dict(candidate.parameters))
        ]
        matched.append(score)
        assert candidate.relative_weight == pytest.approx(score.posterior)
        assert candidate.loss == pytest.approx(score.loss)
    assert sum(score.posterior for score in posterior.scores) == pytest.approx(1.0)
    assert sum(candidate.relative_weight for candidate in report.top_candidates) == pytest.approx(
        sum(score.posterior for score in matched)
    )
    assert report.evaluated_hypotheses == len(posterior.scores)
    assert report.simulator_digest.startswith("sha256:")
    assert report.probe_cost_spent == 0
    assert report.probe_selection.startswith("heuristic:")
    assert "not exact expected information gain" in report.probe_selection


def test_repeated_runs_keep_the_same_ranking(recipe: Recipe) -> None:
    generated = generate_case(recipe, "CASE-REPEAT", 5)
    observations = PublicObservations(
        image=generated.observations.image,
        records=generated.observations.observations,
    )
    first = diagnose(generated.bundle.public_case, observations, recipe=recipe)
    second = diagnose(generated.bundle.public_case, observations, recipe=recipe)

    assert first.model_dump(exclude={"elapsed_ms"}) == second.model_dump(exclude={"elapsed_ms"})
    assert [candidate.rank for candidate in first.top_candidates] == [1, 2, 3]


def test_ambiguous_when_top_candidates_are_near_equivalent(recipe: Recipe) -> None:
    found: tuple[ObservationProfile, list[tuple[object, object]]] | None = None
    for image_shape in ((1, 1), (2, 2), (4, 4)):
        profile = _profile(image_shape=image_shape, public_height_probe_x=(0,))
        groups: dict[tuple[object, ...], list[tuple[object, object]]] = defaultdict(list)
        for hypothesis in enumerate_hypotheses(recipe).hypotheses:
            predicted = predict_expected(simulate(recipe, overrides=hypothesis.fault), profile)
            key = (
                predicted.image.tobytes(),
                tuple(predicted.height_at(x) for x in profile.public_height_probe_x),
            )
            groups[key].append((hypothesis, predicted))
        shared = [group for group in groups.values() if len(group) >= 2]
        if shared:
            found = (profile, max(shared, key=len))
            break

    assert found is not None
    profile, group = found
    _, predicted = group[0]
    observations = PublicObservations(
        image=predicted.image,
        records=(
            {
                "probe": "HEIGHT_PROBE",
                "x": 0,
                "value": predicted.height_at(0),
                "cost": 0,
            },
        ),
    )
    report = diagnose(_public_case(recipe, profile, "CASE-AMBIG"), observations, recipe=recipe)

    assert report.status == "ok"
    assert report.ambiguous is True
    assert report.suggested_next_check is not None
    check = report.suggested_next_check
    assert check.probe in {"WINDOW_SCAN", "HEIGHT_PROBE", "MATERIAL_PROBE"}
    assert 0 <= check.x < recipe.simulation.width
    assert check.score_kind == "heuristic"
    assert check.note == report.probe_selection
    assert "not exact expected information gain" in check.note
    assert check.score == pytest.approx(check.weighted_prediction_disagreement / check.cost)
    group_ids = {
        _identity(
            "H0" if hypothesis.fault is None else hypothesis.fault.fault_type,
            None if hypothesis.fault is None else hypothesis.fault.step_id,
            {} if hypothesis.fault is None else dict(hypothesis.fault.parameters),
        )
        for hypothesis, _ in group
    }
    for candidate in report.top_candidates[:2]:
        assert _identity(candidate.fault_type, candidate.step_id, dict(candidate.parameters)) in (
            group_ids
        )


def test_out_of_model_when_every_hypothesis_fits_badly(recipe: Recipe) -> None:
    profile = _profile()
    image = np.full(profile.image_shape, np.uint8(3), dtype=np.uint8)
    records = tuple(
        {"probe": "HEIGHT_PROBE", "x": x, "value": 0, "cost": 0}
        for x in profile.public_height_probe_x
    )
    report = diagnose(
        _public_case(recipe, profile, "CASE-OOM"),
        PublicObservations(image=image, records=records),
        recipe=recipe,
    )

    assert report.status == "out_of_model"
    assert report.ambiguous is False
    assert report.suggested_next_check is None
    assert [candidate.rank for candidate in report.top_candidates] == [1, 2, 3]
    assert all(candidate.fault_type in KNOWN_FAULTS for candidate in report.top_candidates)


def test_flat_image_without_heights_is_undetermined(recipe: Recipe) -> None:
    profile = _profile(image_shape=(1, 1), public_height_probe_x=(0,))
    predicted = predict_expected(simulate(recipe), profile)
    report = diagnose(
        _public_case(recipe, profile, "CASE-THIN"),
        PublicObservations(image=predicted.image, records=()),
        recipe=recipe,
    )

    assert report.status == "undetermined"
    assert report.ambiguous is False
    assert report.suggested_next_check is None


def test_undetermined_report_is_not_counted_as_uncertain(recipe: Recipe) -> None:
    profile = _profile(image_shape=(1, 1), public_height_probe_x=(0,))
    predicted = predict_expected(simulate(recipe), profile)
    report = diagnose(
        _public_case(recipe, profile, "CASE-THIN"),
        PublicObservations(image=predicted.image, records=()),
        recipe=recipe,
    )
    truth = PrivateTruth(
        case_id="CASE-THIN",
        master_seed=0,
        golden_final_grid_sha256=VALID_HASH,
        faulty_final_grid_sha256=VALID_HASH,
    )

    assert report.status == "undetermined"
    assert grade(report, truth).uncertain is False


def test_incompatible_schema_version_is_rejected(recipe: Recipe) -> None:
    generated = generate_case(recipe, "CASE-SCHEMA", 7)
    report = diagnose(
        generated.bundle.public_case,
        PublicObservations(
            image=generated.observations.image,
            records=generated.observations.observations,
        ),
        recipe=recipe,
    )
    payload = report.model_dump(mode="json")
    payload["schema_version"] = "9.9"
    with pytest.raises(ValidationError):
        DiagnosisReport.model_validate(payload)


def test_cli_diagnose_reads_the_public_case_and_not_private_truth(
    recipe: Recipe,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    generated = generate_case(recipe, "CASE-CLI", 8)
    save_case(generated.bundle, generated.observations, base=tmp_path)
    loaded = load_public_image(generated.bundle.public_case, tmp_path)
    assert np.array_equal(loaded, generated.observations.image)

    def refuse_truth(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("diagnose must not read private truth")

    monkeypatch.setattr("silicon_csi.cases.storage.load_private_truth", refuse_truth)
    out = tmp_path / "out"
    code = main(
        [
            "diagnose",
            "--case-id",
            "CASE-CLI",
            "--base",
            str(tmp_path),
            "--recipe",
            str(RECIPE_PATH),
            "--out",
            str(out),
        ]
    )

    assert code == 0
    payload = json.loads((out / "diagnosis.json").read_text(encoding="utf-8"))
    assert payload["case_id"] == "CASE-CLI"
    assert payload["schema_version"] == "1.0"
    assert [row["rank"] for row in payload["top_candidates"]] == [1, 2, 3]
    for field in PRIVATE_FIELDS:
        assert field not in json.dumps(payload)

    missing = main(
        [
            "diagnose",
            "--case-id",
            "CASE-NONE",
            "--base",
            str(tmp_path),
            "--recipe",
            str(RECIPE_PATH),
            "--out",
            str(tmp_path / "missing"),
        ]
    )
    assert missing == 4
    invalid = main(["diagnose", "--case-id", "1BAD", "--out", str(tmp_path / "bad")])
    assert invalid == 2


def test_dev_summary_metrics_are_computed_from_the_scored_rows(tmp_path: Path) -> None:
    summary = evaluate_dev_diagnosis(tmp_path)
    rows = summary["cases"]
    n_total = summary["n_total"]

    assert summary["split"] == "DEV"
    assert summary["schema_version"] == "1.0"
    assert n_total == 50
    assert summary["n_failed"] == 0, [row for row in rows if row["failed"]]
    assert len(rows) == n_total
    assert [row["case_id"] for row in rows] == [f"DEV-{seed:03d}" for seed in range(50)]
    assert summary["n_no_fault"] == sum(row["h0_case"] for row in rows)
    assert summary["top1_hits"] == sum(row["top1_hit"] for row in rows)
    assert summary["top3_hits"] == sum(row["top3_hit"] for row in rows)
    assert summary["h0_hits"] == sum(row["h0_recognized"] for row in rows)
    assert summary["top1_hits"] <= summary["top3_hits"]
    assert summary["top1"] == pytest.approx(summary["top1_hits"] / n_total)
    assert summary["top3"] == pytest.approx(summary["top3_hits"] / n_total)
    assert summary["h0_recognition"] == pytest.approx(summary["h0_hits"] / summary["n_no_fault"])
    uncertain = sum(row["ambiguous"] or row["status"] == "out_of_model" for row in rows)
    assert summary["n_uncertain"] == uncertain
    assert summary["uncertain_rate"] == pytest.approx(uncertain / n_total)
    assert 0.0 <= summary["top1"] <= summary["top3"] <= 1.0
    assert 0.0 <= summary["uncertain_rate"] <= 1.0
    assert 0.0 <= summary["h0_recognition"] <= 1.0

    written = json.loads((tmp_path / SUMMARY_RELATIVE_PATH).read_text(encoding="utf-8"))
    assert written["top1_hits"] == summary["top1_hits"]
    assert written["uncertain_rate"] == summary["uncertain_rate"]


def test_unavailable_probe_does_not_fall_back_to_height_at_zero(recipe: Recipe) -> None:
    profile = _profile()
    predicted = predict_expected(simulate(recipe), profile)
    observations = PublicObservations(image=predicted.image, records=())
    score = ScoredHypothesis(
        hypothesis=Hypothesis(None),
        prior=1.0,
        negative_log_likelihood=1.0,
        loss=1.0,
        log_likelihood=-1.0,
        posterior=1.0,
    )
    predictions = (predicted, predicted)
    unaffordable = _suggest_next_check(
        _public_case(recipe, profile, "CASE-BUDGET", inspection_budget=0),
        observations,
        (score, score),
        predictions,
    )
    disallowed = _suggest_next_check(
        _public_case(
            recipe,
            profile,
            "CASE-WINDOW",
            inspection_budget=1,
            allowed_probes=("WINDOW_SCAN",),
        ),
        observations,
        (score, score),
        predictions,
    )
    queried = PublicObservations(
        image=predicted.image,
        records=tuple(
            {"probe": "HEIGHT_PROBE", "x": x, "z": None, "value": 1, "cost": 0}
            for x in range(recipe.simulation.width)
        ),
    )
    already_queried = _suggest_next_check(
        _public_case(recipe, profile, "CASE-ASKED", allowed_probes=("HEIGHT_PROBE",)),
        queried,
        (score, score),
        predictions,
    )

    assert unaffordable is None
    assert disallowed is None
    assert already_queried is None

    generated = generate_case(recipe, "CASE-KEEP", 2)
    report = diagnose(
        generated.bundle.public_case,
        PublicObservations(
            image=generated.observations.image,
            records=generated.observations.observations,
        ),
        recipe=recipe,
    )
    payload = report.model_dump(mode="json")
    payload["status"] = "ok"
    payload["ambiguous"] = True
    payload["suggested_next_check"] = None
    accepted = DiagnosisReport.model_validate(payload)
    assert accepted.ambiguous is True
    assert accepted.suggested_next_check is None
