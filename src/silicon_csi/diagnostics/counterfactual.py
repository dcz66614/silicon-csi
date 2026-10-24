"""Paired counterfactual replay for one public hypothesis.

Both worlds are produced by ``simulate`` with the recipe seed. The repaired
world restores only the hypothesized step to its nominal parameters and is
checked against the same pre-fault snapshot. A positive target-error change
is not a root-cause claim unless that candidate also fits the public
observations better than the nominal world.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import numpy as np

from silicon_csi.cases.schema import FaultSpec, PublicCase, Recipe, Step
from silicon_csi.core.simulator import SimulationResult, simulate
from silicon_csi.diagnostics.hypotheses import Hypothesis
from silicon_csi.diagnostics.infer import (
    PublicObservations,
    _best_fit_is_implausible,
    _require_same_world,
    one_height_cell_nll,
)
from silicon_csi.diagnostics.likelihood import negative_log_likelihood, predict_expected

COUNTERFACTUAL_SCHEMA_VERSION = "1.0"
_KNOWN_FAULTS = frozenset({"MASK_SHIFT", "OVERETCH", "UNDERDEPOSIT", "PARTICLE_BLOCK"})


@dataclass(frozen=True)
class CounterfactualReport:
    """Fit and repair evidence for one replayed hypothesis.

    ``candidate_fault_world``, ``candidate_repaired_world``, and
    ``design_target`` are the three ``simulate`` results. ``same_seed`` and
    ``simulated_only`` are true for every report this function builds.
    """

    schema_version: str
    case_id: str
    hypothesis_fit_loss: float
    nominal_fit_loss: float
    repair_target_error_before: float
    repair_target_error_after: float
    delta_error: float
    defect_cells_before: int
    defect_cells_after: int
    same_seed: bool
    simulated_only: bool
    root_cause_supported: bool
    candidate_fault_world: SimulationResult
    candidate_repaired_world: SimulationResult
    design_target: SimulationResult

    def __post_init__(self) -> None:
        if self.schema_version != COUNTERFACTUAL_SCHEMA_VERSION:
            raise ValueError("unsupported counterfactual schema_version")
        if self.same_seed is not True:
            raise ValueError("paired replay must set same_seed true")
        if self.simulated_only is not True:
            raise ValueError("replay must set simulated_only true")
        seeds = {
            self.candidate_fault_world.config.seed,
            self.candidate_repaired_world.config.seed,
            self.design_target.config.seed,
        }
        if len(seeds) != 1:
            raise ValueError("paired worlds must share one seed")
        shape = self.design_target.final_grid.shape
        if (
            self.candidate_fault_world.final_grid.shape != shape
            or self.candidate_repaired_world.final_grid.shape != shape
        ):
            raise ValueError("counterfactual grids must share one shape")
        if (
            abs(
                self.delta_error
                - (self.repair_target_error_before - self.repair_target_error_after)
            )
            > 1e-12
        ):
            raise ValueError("delta_error must equal before minus after")
        for name in (
            "hypothesis_fit_loss",
            "nominal_fit_loss",
            "repair_target_error_before",
            "repair_target_error_after",
            "delta_error",
        ):
            if not np.isfinite(getattr(self, name)):
                raise ValueError(f"{name} must be finite")

    def evidence(self) -> dict[str, Any]:
        """JSON-ready evidence. World values are the digests of the simulate calls."""

        return {
            "schema_version": self.schema_version,
            "case_id": self.case_id,
            "hypothesis_fit_loss": self.hypothesis_fit_loss,
            "nominal_fit_loss": self.nominal_fit_loss,
            "repair_target_error_before": self.repair_target_error_before,
            "repair_target_error_after": self.repair_target_error_after,
            "delta_error": self.delta_error,
            "defect_cells_before": self.defect_cells_before,
            "defect_cells_after": self.defect_cells_after,
            "same_seed": self.same_seed,
            "simulated_only": self.simulated_only,
            "root_cause_supported": self.root_cause_supported,
            "candidate_fault_world": self.candidate_fault_world.final_digest,
            "candidate_repaired_world": self.candidate_repaired_world.final_digest,
            "design_target": self.design_target.final_digest,
        }


def hypothesis_from_mapping(payload: Mapping[str, Any]) -> Hypothesis:
    """Build a hypothesis from a top-candidate object. ``H0`` has no fault."""

    if not isinstance(payload, Mapping):
        raise ValueError("hypothesis must be an object")
    fault_type = payload.get("fault_type")
    if fault_type == "H0":
        return Hypothesis(None)
    if not isinstance(fault_type, str) or fault_type not in _KNOWN_FAULTS:
        raise ValueError("hypothesis fault_type is not a known candidate")
    step_id = payload.get("step_id")
    parameters = payload.get("parameters")
    if not isinstance(step_id, str) or step_id == "":
        raise ValueError("hypothesis step_id is required")
    if not isinstance(parameters, Mapping) or isinstance(parameters, str):
        raise ValueError("hypothesis parameters are required")
    cleaned: dict[str, int] = {}
    for key, value in parameters.items():
        if isinstance(value, bool) or not isinstance(value, int | np.integer):
            raise ValueError(f"hypothesis parameter {key} must be an integer")
        cleaned[str(key)] = int(value)
    return Hypothesis(FaultSpec(step_id=step_id, fault_type=fault_type, parameters=cleaned))


def replay_counterfactual(
    public_case: PublicCase,
    hypothesis: Hypothesis,
    *,
    observations: PublicObservations,
    recipe: Recipe,
) -> CounterfactualReport:
    """Replay ``hypothesis`` and the same world with its fault parameter restored.

    ``recipe`` is separate because a public case stores ``recipe_id`` and
    ``recipe_hash`` only. The hidden case is not an input. Observation noise
    is not drawn again; the fit uses the public observations already in hand.
    """

    if not isinstance(hypothesis, Hypothesis):
        raise ValueError("hypothesis must be a Hypothesis")
    if not isinstance(observations, PublicObservations):
        raise ValueError("observations must be PublicObservations")
    _require_same_world(recipe, public_case)
    if hypothesis.fault is not None:
        hypothesis.fault.validate_against_recipe(recipe)

    config = recipe.simulation
    fault_world = simulate(recipe, config, overrides=hypothesis.fault)
    repaired_world = simulate(recipe, config, overrides=_restored_overrides(recipe, hypothesis))
    design_target = simulate(recipe, config)
    _require_paired_prefix(recipe, hypothesis, fault_world, repaired_world, design_target)

    profile = public_case.observation_profile
    fault_loss = negative_log_likelihood(
        predict_expected(fault_world, profile),
        observations.image,
        observations.records,
        profile,
    ).negative_log_likelihood
    nominal_loss = negative_log_likelihood(
        predict_expected(design_target, profile),
        observations.image,
        observations.records,
        profile,
    ).negative_log_likelihood

    before_cells, before_error = _grid_error(fault_world.final_grid, design_target.final_grid)
    after_cells, after_error = _grid_error(repaired_world.final_grid, design_target.final_grid)
    delta_error = before_error - after_error
    fits = not _best_fit_is_implausible(fault_loss, observations.image.size, profile)
    # Nominal restoration moves a changed world toward the design target even
    # when the hypothesis does not explain the observations. That comparison
    # is kept, and it supports a root cause only when the candidate fits.
    explains = fault_loss + one_height_cell_nll(profile) < nominal_loss
    return CounterfactualReport(
        schema_version=COUNTERFACTUAL_SCHEMA_VERSION,
        case_id=public_case.case_id,
        hypothesis_fit_loss=fault_loss,
        nominal_fit_loss=nominal_loss,
        repair_target_error_before=before_error,
        repair_target_error_after=after_error,
        delta_error=delta_error,
        defect_cells_before=before_cells,
        defect_cells_after=after_cells,
        same_seed=True,
        simulated_only=True,
        root_cause_supported=fits and explains and delta_error > 0.0,
        candidate_fault_world=fault_world,
        candidate_repaired_world=repaired_world,
        design_target=design_target,
    )


def _restored_overrides(recipe: Recipe, hypothesis: Hypothesis) -> dict[str, Step] | None:
    """Put the hypothesized step back to the nominal step. Other steps stay."""

    fault = hypothesis.fault
    if fault is None:
        return None
    return {fault.step_id: recipe.step_by_id(fault.step_id)}


def _require_paired_prefix(
    recipe: Recipe,
    hypothesis: Hypothesis,
    fault_world: SimulationResult,
    repaired_world: SimulationResult,
    design_target: SimulationResult,
) -> None:
    seeds = {
        fault_world.config.seed,
        repaired_world.config.seed,
        design_target.config.seed,
        recipe.simulation.seed,
    }
    if len(seeds) != 1:
        raise RuntimeError("counterfactual worlds did not share the recipe seed")
    index = _pre_fault_index(recipe, hypothesis)
    prefix = fault_world.snapshots[index].digest
    if (
        repaired_world.snapshots[index].digest != prefix
        or design_target.snapshots[index].digest != prefix
    ):
        raise RuntimeError("counterfactual worlds diverged before the fault step")


def _pre_fault_index(recipe: Recipe, hypothesis: Hypothesis) -> int:
    """Snapshot index of the state before the hypothesized step.

    ``snapshots[0]`` is the initial world and ``snapshots[k]`` follows step
    ``k - 1``. An H0 replay has no fault step, so the shared state is the end.
    """

    fault = hypothesis.fault
    if fault is None:
        return len(recipe.steps)
    for position, step in enumerate(recipe.steps):
        if step.id == fault.step_id:
            return position
    raise ValueError(f"step_id {fault.step_id!r} is not in the recipe")


def _grid_error(candidate: np.ndarray, target: np.ndarray) -> tuple[int, float]:
    """Return mismatched cell count and ``TargetError`` without resizing."""

    if candidate.shape != target.shape:
        raise ValueError(
            f"grid shape {candidate.shape} does not match design target shape {target.shape}"
        )
    mismatched = int(np.count_nonzero(candidate != target))
    return mismatched, mismatched / candidate.size
