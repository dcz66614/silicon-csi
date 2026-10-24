"""Temporary recipe-step replacements for the supported fault specifications."""

from __future__ import annotations

from silicon_csi.cases.schema import (
    DepositStep,
    EtchStep,
    FaultSpec,
    PatternStep,
    Recipe,
    Step,
)


def fault_step_override(recipe: Recipe, fault: FaultSpec) -> tuple[Step, frozenset[int]]:
    """Build one validated step replacement without changing ``recipe``."""

    fault.validate_against_recipe(recipe)
    step = recipe.step_by_id(fault.step_id)
    parameters = fault.parameters

    if fault.fault_type == "MASK_SHIFT":
        assert isinstance(step, PatternStep)
        return step.model_copy(update={"mask_shift": parameters["mask_shift"]}), frozenset()

    if fault.fault_type == "OVERETCH":
        assert isinstance(step, EtchStep)
        return step.model_copy(
            update={"depth": step.depth + parameters["extra_depth"]}
        ), frozenset()

    if fault.fault_type == "UNDERDEPOSIT":
        assert isinstance(step, DepositStep)
        return step.model_copy(
            update={"thickness": max(1, step.thickness - parameters["delta"])}
        ), frozenset()

    assert fault.fault_type == "PARTICLE_BLOCK"
    assert isinstance(step, EtchStep)
    x_start = parameters["x_start"]
    x_end = parameters["x_end"]
    if x_end > recipe.simulation.width:
        raise ValueError("PARTICLE_BLOCK interval must stay within the grid width")

    etch_index = recipe.steps.index(step)
    pattern_steps = [
        candidate for candidate in recipe.steps[:etch_index] if isinstance(candidate, PatternStep)
    ]
    if not pattern_steps:
        raise ValueError("PARTICLE_BLOCK requires a preceding PATTERN opening")

    pattern = pattern_steps[-1]
    openings = [
        (start + pattern.mask_shift, end + pattern.mask_shift)
        for start, end in pattern.open_intervals
    ]
    if not any(start <= x_start and x_end <= end for start, end in openings):
        raise ValueError("PARTICLE_BLOCK interval must be inside a preceding PATTERN opening")

    return step, frozenset(range(x_start, x_end))
