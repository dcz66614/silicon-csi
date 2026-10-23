"""World state, initial substrate construction, and immutable snapshots."""

from __future__ import annotations

import hashlib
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


def grid_digest(grid: np.ndarray) -> str:
    """Return a deterministic ``sha256:`` digest including shape and material bytes."""

    validate_world_grid(grid)
    height, width = grid.shape
    header = f"{height}x{width}:".encode("ascii")
    payload = header + np.ascontiguousarray(grid, dtype=np.uint8).tobytes(order="C")
    return "sha256:" + hashlib.sha256(payload).hexdigest()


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
            or not isinstance(self.step_index, int | np.integer)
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

    Construction copies the array into immutable bytes so later process
    steps cannot mutate stored history.
    """

    grid: np.ndarray = field(repr=False)
    step_index: int
    step_id: str | None = None
    digest: str = field(init=False)

    def __post_init__(self) -> None:
        copied = np.array(self.grid, dtype=np.uint8, copy=True)
        validate_world_grid(copied)
        # Immutable backing storage prevents callers from re-enabling writes.
        copied = np.frombuffer(copied.tobytes(), dtype=np.uint8).reshape(copied.shape)
        object.__setattr__(self, "grid", copied)
        object.__setattr__(self, "digest", grid_digest(copied))
        if (
            isinstance(self.step_index, bool)
            or not isinstance(self.step_index, int | np.integer)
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
