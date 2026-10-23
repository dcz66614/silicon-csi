"""World state, initial substrate construction, and immutable snapshots."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from silicon_csi.config import SimulationConfig
from silicon_csi.core.materials import Material, validate_material_codes


def create_initial_grid(config: SimulationConfig) -> np.ndarray:
    """Create the blueprint 6.1 initial world: AIR above, SI below the substrate."""

    grid = np.full(config.shape, int(Material.AIR), dtype=np.uint8)
    grid[config.substrate_start_z :, :] = int(Material.SI)
    return grid


def validate_world_grid(grid: np.ndarray) -> None:
    """Validate the mandatory grid invariants from blueprint 6.4 item 1."""

    if not isinstance(grid, np.ndarray):
        raise ValueError("grid must be a numpy.ndarray")
    validate_material_codes(grid)


@dataclass
class WorldState:
    """Mutable working state used inside one simulation call.

    ``step_index`` is the number of completed steps, so the initial world has
    index ``0``. Snapshots must never alias this array (blueprint 6.4 item 6).
    """

    grid: np.ndarray
    step_index: int = 0

    def __post_init__(self) -> None:
        validate_world_grid(self.grid)
        if (
            isinstance(self.step_index, bool)
            or not isinstance(self.step_index, (int, np.integer))
            or self.step_index < 0
        ):
            raise ValueError("step_index must be a non-negative integer")

    @classmethod
    def initial(cls, config: SimulationConfig) -> WorldState:
        """Build the default initial state for ``config``."""

        return cls(grid=create_initial_grid(config), step_index=0)

    def copy(self) -> WorldState:
        """Return an independent copy of this working state."""

        return WorldState(grid=self.grid.copy(), step_index=self.step_index)


@dataclass(frozen=True)
class Snapshot:
    """An immutable historical view of a world.

    Construction always copies and write-protects the array so later process
    steps cannot mutate stored history.
    """

    grid: np.ndarray = field(repr=False)
    step_index: int
    step_id: str | None = None

    def __post_init__(self) -> None:
        copied = np.array(self.grid, dtype=np.uint8, copy=True)
        validate_world_grid(copied)
        copied.setflags(write=False)
        object.__setattr__(self, "grid", copied)
        if (
            isinstance(self.step_index, bool)
            or not isinstance(self.step_index, (int, np.integer))
            or self.step_index < 0
        ):
            raise ValueError("step_index must be a non-negative integer")

    @property
    def shape(self) -> tuple[int, int]:
        return self.grid.shape

    def to_readonly(self) -> np.ndarray:
        """Return the read-only grid array."""

        return self.grid


def surface_z_column(column: np.ndarray) -> int:
    """Return the first non-AIR row index in one column, or its length."""

    solid = np.flatnonzero(column != int(Material.AIR))
    return int(solid[0]) if solid.size else int(column.shape[0])


def surface_z(grid: np.ndarray) -> np.ndarray:
    """Return blueprint 6.2 ``surface_z[x]`` for every column."""

    validate_world_grid(grid)
    surface = np.full(grid.shape[1], grid.shape[0], dtype=np.int64)
    for x in range(grid.shape[1]):
        surface[x] = surface_z_column(grid[:, x])
    return surface
