"""Dispatch blueprint 6.3 process steps to the geometry primitives."""

from __future__ import annotations

import numpy as np

from silicon_csi.cases.schema import (
    CoatStep,
    DepositStep,
    PatternStep,
    Step,
    StripStep,
)
from silicon_csi.core.geometry import GeometryError, coat, deposit, pattern, strip


def apply_step(grid: np.ndarray, step: Step) -> np.ndarray:
    """Apply one validated step to ``grid`` in place.

    ``INIT`` is handled by the simulator because it creates the initial world.
    ETCH and CMP are added by T05.
    """

    if isinstance(step, DepositStep):
        return deposit(grid, step.material, step.thickness)
    if isinstance(step, CoatStep):
        return coat(grid, step.thickness)
    if isinstance(step, PatternStep):
        return pattern(grid, step.open_intervals, step.mask_shift)
    if isinstance(step, StripStep):
        return strip(grid)
    raise GeometryError(f"unsupported step type for this stage: {step.type}")
