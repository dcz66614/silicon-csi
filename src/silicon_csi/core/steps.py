"""Dispatch blueprint 6.3 process steps to the geometry primitives."""

from __future__ import annotations

import numpy as np

from silicon_csi.cases.schema import (
    CmpStep,
    CoatStep,
    DepositStep,
    EtchStep,
    PatternStep,
    Step,
    StripStep,
)
from silicon_csi.core.geometry import (
    GeometryError,
    cmp_planar,
    coat,
    deposit,
    etch,
    pattern,
    strip,
)


def apply_step(
    grid: np.ndarray, step: Step, *, blocked_columns: frozenset[int] = frozenset()
) -> np.ndarray:
    """Apply one validated step to ``grid`` in place.

    ``INIT`` is handled by the simulator because it creates the initial world.
    ``blocked_columns`` applies only to ETCH and is used by fault overrides.
    """

    if isinstance(step, DepositStep):
        return deposit(grid, step.material, step.thickness)
    if isinstance(step, CoatStep):
        return coat(grid, step.thickness)
    if isinstance(step, PatternStep):
        return pattern(grid, step.open_intervals, step.mask_shift)
    if isinstance(step, EtchStep):
        return etch(grid, step.etchable_materials, step.depth, blocked_columns)
    if isinstance(step, StripStep):
        return strip(grid)
    if isinstance(step, CmpStep):
        return cmp_planar(grid, step.stop_z, step.target_materials)
    raise GeometryError(f"unsupported step type: {step.type}")
