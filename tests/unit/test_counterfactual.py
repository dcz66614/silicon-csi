"""T17: counterfactual replay calls the engine and keeps fit and repair evidence."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from silicon_csi.cases.generator import generate_case
from silicon_csi.cases.recipes import load_recipe
from silicon_csi.cases.schema import FaultSpec, Recipe
from silicon_csi.core.simulator import simulate
from silicon_csi.diagnostics import counterfactual as counterfactual_module
from silicon_csi.diagnostics.counterfactual import replay_counterfactual
from silicon_csi.diagnostics.hypotheses import Hypothesis
from silicon_csi.diagnostics.infer import PublicObservations, diagnose
from silicon_csi.evaluation.benchmark import DEV_CATEGORIES, fault_for

PROJECT_ROOT = Path(__file__).resolve().parents[2]
RECIPE_PATH = PROJECT_ROOT / "recipes" / "via_basic_v1.json"
REQUIRED_EVIDENCE = (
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


def _dev_case(recipe: Recipe, seed: int = 1):
    category = DEV_CATEGORIES[seed % len(DEV_CATEGORIES)]
    fault = fault_for(seed, category, recipe)
    generated = generate_case(recipe, f"DEV-{seed:03d}", seed, fault)
    observations = PublicObservations(
        image=generated.observations.image,
        records=generated.observations.observations,
    )
    return generated.bundle.public_case, observations, fault


def _replay(recipe: Recipe, public, observations, fault: FaultSpec | None):
    return replay_counterfactual(
        public,
        Hypothesis(fault),
        observations=observations,
        recipe=recipe,
    )


def test_replay_calls_the_engine_with_one_seed(
    recipe: Recipe, monkeypatch: pytest.MonkeyPatch
) -> None:
    public, observations, fault = _dev_case(recipe)
    calls: list[tuple[object, object]] = []
    real = counterfactual_module.simulate

    def wrapped(recipe_arg, config=None, overrides=None):
        assert config is recipe.simulation
        calls.append((config.seed, overrides))
        return real(recipe_arg, config, overrides)

    monkeypatch.setattr(counterfactual_module, "simulate", wrapped)
    report = _replay(recipe, public, observations, fault)

    assert len(calls) == 3
    assert {seed for seed, _ in calls} == {recipe.simulation.seed}
    assert report.same_seed is True
    assert report.simulated_only is True
    assert report.candidate_fault_world.config.seed == recipe.simulation.seed
    assert report.candidate_repaired_world.config.seed == recipe.simulation.seed
    assert report.design_target.config.seed == recipe.simulation.seed
    assert (
        report.candidate_fault_world.final_digest == simulate(recipe, overrides=fault).final_digest
    )
    assert report.candidate_repaired_world.final_digest == simulate(recipe).final_digest
    assert report.design_target.final_digest == simulate(recipe).final_digest


def test_different_hypotheses_produce_different_worlds(recipe: Recipe) -> None:
    public, observations, _fault = _dev_case(recipe)
    shift = FaultSpec(step_id="S03", fault_type="MASK_SHIFT", parameters={"mask_shift": 4})
    etch = FaultSpec(step_id="S04", fault_type="OVERETCH", parameters={"extra_depth": 6})
    shifted = _replay(recipe, public, observations, shift)
    etched = _replay(recipe, public, observations, etch)

    assert shifted.candidate_fault_world.final_digest != etched.candidate_fault_world.final_digest
    assert not np.array_equal(
        shifted.candidate_fault_world.final_grid,
        etched.candidate_fault_world.final_grid,
    )
    assert shifted.candidate_repaired_world.final_digest == etched.design_target.final_digest


def test_dev_top_candidate_repairs_and_a_poor_fit_is_not_root_cause(recipe: Recipe) -> None:
    public, observations, _fault = _dev_case(recipe, seed=1)
    diagnosis = diagnose(public, observations, recipe=recipe)
    top = diagnosis.top_candidates[0]
    assert top.fault_type != "H0"
    assert top.step_id is not None
    top_fault = FaultSpec(
        step_id=top.step_id,
        fault_type=top.fault_type,
        parameters=dict(top.parameters),
    )
    good = _replay(recipe, public, observations, top_fault)
    poor_fault = FaultSpec(step_id="S04", fault_type="OVERETCH", parameters={"extra_depth": 6})
    poor = _replay(recipe, public, observations, poor_fault)

    assert good.delta_error > 0.0
    assert good.root_cause_supported is True
    assert poor.delta_error > 0.0
    assert poor.root_cause_supported is False
    assert poor.hypothesis_fit_loss > good.hypothesis_fit_loss
    assert np.isfinite(poor.hypothesis_fit_loss)
    for report in (good, poor):
        evidence = report.evidence()
        for field in REQUIRED_EVIDENCE:
            assert field in evidence
        assert evidence["same_seed"] is True
        assert evidence["simulated_only"] is True
        assert report.defect_cells_before > 0


def test_implausible_observations_are_not_declared_root_cause(recipe: Recipe) -> None:
    public, _observations, fault = _dev_case(recipe)
    profile = public.observation_profile
    image = np.full(profile.image_shape, np.uint8(3), dtype=np.uint8)
    records = tuple(
        {"probe": "HEIGHT_PROBE", "x": x, "value": 0, "cost": 0}
        for x in profile.public_height_probe_x
    )
    report = _replay(recipe, public, PublicObservations(image=image, records=records), fault)

    assert report.delta_error > 0.0
    assert report.root_cause_supported is False
    assert np.isfinite(report.hypothesis_fit_loss)
    assert report.repair_target_error_before > report.repair_target_error_after


def test_replay_is_deterministic_and_shares_the_pre_fault_state(recipe: Recipe) -> None:
    public, observations, fault = _dev_case(recipe)
    assert fault is not None
    first = _replay(recipe, public, observations, fault)
    second = _replay(recipe, public, observations, fault)
    step_index = next(index for index, step in enumerate(recipe.steps) if step.id == fault.step_id)

    assert first.evidence() == second.evidence()
    assert np.array_equal(
        first.candidate_fault_world.final_grid, second.candidate_fault_world.final_grid
    )
    assert np.array_equal(
        first.candidate_repaired_world.final_grid,
        second.candidate_repaired_world.final_grid,
    )
    assert (
        first.candidate_fault_world.snapshots[step_index].digest
        == first.candidate_repaired_world.snapshots[step_index].digest
        == first.design_target.snapshots[step_index].digest
    )
    assert first.candidate_fault_world.final_digest != first.candidate_repaired_world.final_digest
    assert first.delta_error == pytest.approx(
        first.repair_target_error_before - first.repair_target_error_after
    )
