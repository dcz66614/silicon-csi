"""The single authoritative forward simulator for Silicon CSI.

Blueprint 6.4 item 7: every diagnosis candidate and repair replay must call
this module; no second forward model is permitted.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

import numpy as np

from silicon_csi.cases.faults import fault_step_override
from silicon_csi.cases.schema import (
    CmpStep,
    CoatStep,
    DepositStep,
    EtchStep,
    FaultSpec,
    InitStep,
    PatternStep,
    Recipe,
    Step,
    StripStep,
)
from silicon_csi.config import SimulationConfig
from silicon_csi.core.state import Snapshot, create_initial_grid, grid_digest
from silicon_csi.core.steps import apply_step

STEP_TYPES = (
    InitStep,
    DepositStep,
    CoatStep,
    PatternStep,
    EtchStep,
    StripStep,
    CmpStep,
)


@dataclass(frozen=True)
class StepOverride:
    """One temporary step replacement used by fault injection and replay."""

    step: Step
    blocked_columns: frozenset[int] = frozenset()

    def __post_init__(self) -> None:
        if not isinstance(self.step, STEP_TYPES):
            raise TypeError("StepOverride.step must be a validated step model")
        blocked = frozenset(self.blocked_columns)
        for column in blocked:
            if isinstance(column, bool) or not isinstance(column, int | np.integer):
                raise ValueError("blocked_columns must contain integers")
            if column < 0:
                raise ValueError("blocked_columns must be non-negative")
        object.__setattr__(self, "blocked_columns", frozenset(int(c) for c in blocked))


@dataclass(frozen=True)
class SimulationResult:
    """Immutable result of one forward simulation.

    ``snapshots[0]`` is the initial world and ``snapshots[i]`` is the copy after
    executing step ``i``. Every snapshot carries its own deterministic digest.
    """

    recipe_id: str
    config: SimulationConfig
    snapshots: tuple[Snapshot, ...] = field(repr=False)
    step_types: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.snapshots:
            raise ValueError("a simulation result must contain at least one snapshot")
        expected = self.snapshots[0].step_index
        for index, snapshot in enumerate(self.snapshots):
            if snapshot.step_index != expected + index:
                raise ValueError("snapshot step indexes must be consecutive from zero")
        if self.step_types and len(self.step_types) != len(self.snapshots) - 1:
            raise ValueError("step_types must match the number of executed steps")

    @property
    def initial_snapshot(self) -> Snapshot:
        return self.snapshots[0]

    @property
    def final_snapshot(self) -> Snapshot:
        return self.snapshots[-1]

    @property
    def final_grid(self) -> np.ndarray:
        """Return the read-only final material grid."""

        return self.final_snapshot.grid

    @property
    def final_digest(self) -> str:
        return self.final_snapshot.digest

    @property
    def snapshot_digests(self) -> tuple[str, ...]:
        return tuple(snapshot.digest for snapshot in self.snapshots)

    @property
    def step_ids(self) -> tuple[str, ...]:
        return tuple(
            snapshot.step_id for snapshot in self.snapshots[1:] if snapshot.step_id is not None
        )


def _normalise_overrides(
    recipe: Recipe,
    overrides: Mapping[str, Step | StepOverride | FaultSpec] | FaultSpec | None,
) -> dict[str, StepOverride]:
    if overrides is None:
        return {}
    if isinstance(overrides, FaultSpec):
        overrides = {overrides.step_id: overrides}
    if not isinstance(overrides, Mapping):
        raise ValueError("overrides must be a FaultSpec or mapping of step_id to replacement")

    known_ids = {step.id for step in recipe.steps}
    normalised: dict[str, StepOverride] = {}
    for step_id, override in overrides.items():
        if step_id not in known_ids:
            raise ValueError(f"override step_id {step_id!r} is not in the recipe")
        if isinstance(override, FaultSpec):
            if override.step_id != step_id:
                raise ValueError(
                    f"override key {step_id!r} does not match fault step id {override.step_id!r}"
                )
            step, blocked_columns = fault_step_override(recipe, override)
            candidate = StepOverride(step, blocked_columns)
        else:
            candidate = override if isinstance(override, StepOverride) else StepOverride(override)
        if candidate.step.id != step_id:
            raise ValueError(
                f"override key {step_id!r} does not match step id {candidate.step.id!r}"
            )
        if isinstance(candidate.step, InitStep):
            raise ValueError("INIT cannot be overridden; it defines the initial world")
        if candidate.blocked_columns and not isinstance(candidate.step, EtchStep):
            raise ValueError("blocked_columns are only valid for ETCH overrides")
        normalised[step_id] = candidate
    return normalised


def simulate(
    recipe: Recipe,
    config: SimulationConfig | None = None,
    overrides: Mapping[str, Step | StepOverride | FaultSpec] | FaultSpec | None = None,
) -> SimulationResult:
    """Execute ``recipe`` and return every immutable intermediate snapshot.

    ``config`` defaults to ``recipe.simulation``. If supplied it must match the
    recipe configuration exactly, so the initial world and the schema-validated
    mask bounds can never disagree.
    """

    if not isinstance(recipe, Recipe):
        raise ValueError("recipe must be a validated Recipe")
    effective_config = recipe.simulation if config is None else config
    if not isinstance(effective_config, SimulationConfig):
        raise ValueError("config must be a SimulationConfig")
    if effective_config != recipe.simulation:
        raise ValueError("config must equal recipe.simulation for a reproducible world")

    replacements = _normalise_overrides(recipe, overrides)
    working = create_initial_grid(effective_config)
    snapshots: list[Snapshot] = [Snapshot(grid=working, step_index=0, step_id=None)]
    step_types: list[str] = []

    for step_index, recipe_step in enumerate(recipe.steps, start=1):
        replacement = replacements.get(recipe_step.id)
        step = replacement.step if replacement is not None else recipe_step
        blocked = replacement.blocked_columns if replacement is not None else frozenset()

        if isinstance(step, InitStep):
            if step.substrate_z != effective_config.substrate_start_z:
                raise ValueError("INIT substrate_z does not match simulation config")
            working = create_initial_grid(effective_config)
        else:
            apply_step(working, step, blocked_columns=blocked)

        snapshots.append(Snapshot(grid=working, step_index=step_index, step_id=step.id))
        step_types.append(step.type)

    return SimulationResult(
        recipe_id=recipe.recipe_id,
        config=effective_config,
        snapshots=tuple(snapshots),
        step_types=tuple(step_types),
    )


def final_grid_digest(result: SimulationResult) -> str:
    """Return the final digest, validating that it matches the stored grid."""

    return grid_digest(result.final_grid)
