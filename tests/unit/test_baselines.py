"""T18: B0 is a fixed-seed prior draw. B1 ranks by image loss only."""

from __future__ import annotations

import ast
from dataclasses import replace
from pathlib import Path

import pytest

from silicon_csi.cases.generator import generate_case
from silicon_csi.cases.recipes import load_recipe
from silicon_csi.cases.schema import FaultSpec
from silicon_csi.core.simulator import simulate
from silicon_csi.diagnostics.hypotheses import enumerate_hypotheses
from silicon_csi.diagnostics.infer import PublicObservations
from silicon_csi.diagnostics.likelihood import negative_log_likelihood, predict_expected
from silicon_csi.evaluation import baselines

PROJECT_ROOT = Path(__file__).resolve().parents[2]
RECIPE_PATH = PROJECT_ROOT / "recipes" / "via_basic_v1.json"


def _identity(
    candidate: baselines.RankedCandidate,
) -> tuple[str, str | None, tuple[tuple[str, int], ...]]:
    parameters = tuple(sorted(candidate.parameters.items()))
    return (candidate.fault_type, candidate.step_id, parameters)


@pytest.fixture(scope="module")
def generated_case():
    recipe = load_recipe(RECIPE_PATH)
    fault = FaultSpec(step_id="S03", fault_type="MASK_SHIFT", parameters={"mask_shift": 6})
    return recipe, generate_case(recipe, "CASE-B0", 11, fault)


def test_baselines_do_not_name_private_truth() -> None:
    root = PROJECT_ROOT / "src" / "silicon_csi" / "evaluation"
    for name in ("baselines.py", "confidence.py"):
        tree = ast.parse((root / name).read_text(encoding="utf-8"))
        names = {
            node.id if isinstance(node, ast.Name) else node.attr
            for node in ast.walk(tree)
            if isinstance(node, ast.Name | ast.Attribute)
        }
        assert names.isdisjoint({"PrivateTruth", "load_private_truth"})
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                assert "scorer" not in node.module
                assert "generator" not in node.module


def test_b0_is_deterministic_and_does_not_simulate(generated_case, monkeypatch) -> None:
    recipe, generated = generated_case
    public_case = generated.bundle.public_case

    def forbid_simulate(*args: object, **kwargs: object) -> None:
        raise AssertionError("B0 must draw from the prior without simulating")

    monkeypatch.setattr(baselines, "simulate", forbid_simulate)
    first = baselines.random_baseline(public_case, recipe, seed=1234)
    second = baselines.random_baseline(public_case, recipe, seed=1234)
    assert first.ranked == second.ranked
    assert first.method == "B0"
    assert len(first.ranked) == 3
    assert len({_identity(candidate) for candidate in first.ranked}) == 3
    assert first.probe_cost_spent == 0
    assert first.ranked[0].relative_weight > 0.0

    seen = {
        _identity(baselines.random_baseline(public_case, recipe, seed=seed).ranked[0])
        for seed in range(20)
    }
    assert len(seen) > 1


def test_b0_h0_rate_is_near_the_prior(generated_case) -> None:
    recipe, generated = generated_case
    public_case = generated.bundle.public_case
    draws = 400
    h0_draws = 0
    seen: set[tuple[str, str | None, tuple[tuple[str, int], ...]]] = set()
    for seed in range(draws):
        top = baselines.random_baseline(public_case, recipe, seed=seed).ranked[0]
        seen.add(_identity(top))
        h0_draws += int(top.fault_type == "H0")
    rate = h0_draws / draws
    assert 0.025 < rate < 0.175
    assert len(seen) > 1


def test_b0_rejects_a_bool_seed(generated_case) -> None:
    recipe, generated = generated_case
    with pytest.raises(ValueError, match="seed"):
        baselines.random_baseline(generated.bundle.public_case, recipe, seed=True)


def test_b1_uses_image_loss_and_ignores_height_records(generated_case) -> None:
    recipe, generated = generated_case
    public_case = generated.bundle.public_case
    profile = public_case.observation_profile
    records = generated.observations.observations
    observations = PublicObservations(image=generated.observations.image, records=records)
    poisoned = tuple(
        replace(record, value=0 if record.value != 0 else 40)
        if record.probe == "HEIGHT_PROBE"
        else record
        for record in records
    )
    poisoned_observations = PublicObservations(image=observations.image, records=poisoned)

    clean = baselines.image_only_baseline(public_case, observations, recipe, max_simulations=4)
    dirty = baselines.image_only_baseline(
        public_case,
        poisoned_observations,
        recipe,
        max_simulations=4,
    )
    assert clean.method == "B1"
    assert clean.probe_cost_spent == 0
    assert [_identity(candidate) for candidate in clean.ranked] == [
        _identity(candidate) for candidate in dirty.ranked
    ]
    assert [candidate.loss for candidate in clean.ranked] == pytest.approx(
        [candidate.loss for candidate in dirty.ranked]
    )

    space = enumerate_hypotheses(recipe, max_simulations=4)
    image_losses: list[float] = []
    measurement_changed = False
    for hypothesis in space.hypotheses:
        predicted = predict_expected(simulate(recipe, overrides=hypothesis.fault), profile)
        clean_fit = negative_log_likelihood(predicted, observations.image, records, profile)
        dirty_fit = negative_log_likelihood(predicted, observations.image, poisoned, profile)
        image_losses.append(clean_fit.image)
        measurement_changed = measurement_changed or clean_fit.measurement != dirty_fit.measurement
        assert clean_fit.image == pytest.approx(dirty_fit.image)
    assert measurement_changed
    winner = min(range(len(image_losses)), key=lambda index: (image_losses[index], index))
    assert clean.ranked[0].loss == pytest.approx(image_losses[winner])
    top = space.hypotheses[winner]
    if top.fault is None:
        assert clean.ranked[0].fault_type == "H0"
    else:
        assert clean.ranked[0].fault_type == top.fault.fault_type
        assert clean.ranked[0].step_id == top.fault.step_id
        assert clean.ranked[0].parameters == dict(top.fault.parameters)
