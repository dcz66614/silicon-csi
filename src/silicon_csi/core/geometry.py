"""Deterministic column-wise geometry primitives from blueprint 6.3.

Every function mutates the supplied ``grid`` in place and returns the same
array. The caller owns the working buffer; snapshots are created elsewhere.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence

import numpy as np

from silicon_csi.core.materials import (
    Material,
    material_code,
    material_from_code,
    validate_material_codes,
)
from silicon_csi.core.state import surface_z_column


class GeometryError(ValueError):
    """Structured error for an operation that would violate blueprint 6.1/6.4."""


def _validate_grid(grid: np.ndarray) -> None:
    if not isinstance(grid, np.ndarray):
        raise GeometryError("grid must be a numpy.ndarray")
    try:
        validate_material_codes(grid)
    except ValueError as exc:
        raise GeometryError(str(exc)) from exc


def _positive_int(value: object, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, np.integer)):
        raise GeometryError(f"{field} must be an integer")
    if value <= 0:
        raise GeometryError(f"{field} must be positive")
    return int(value)


def _material_code(value: Material | int | str) -> int:
    try:
        if isinstance(value, str):
            return material_code(value)
        return int(material_from_code(int(value)))
    except (TypeError, ValueError) as exc:
        raise GeometryError(str(exc)) from exc


def deposit(grid: np.ndarray, material: Material | int | str, thickness: int) -> np.ndarray:
    """Fill ``thickness`` AIR cells directly above each column's first solid cell."""

    _validate_grid(grid)
    material_code = _material_code(material)
    if material_code == int(Material.AIR):
        raise GeometryError("DEPOSIT material must not be AIR")
    count = _positive_int(thickness, "thickness")

    spans: list[tuple[int, int, int]] = []
    for x in range(grid.shape[1]):
        top = surface_z_column(grid[:, x])
        start = top - count
        if start < 0:
            raise GeometryError(
                f"DEPOSIT of {count} cells in column {x} would exceed the top boundary"
            )
        if np.any(grid[start:top, x] != int(Material.AIR)):
            raise GeometryError(f"DEPOSIT would overwrite a non-AIR cell in column {x}")
        spans.append((x, start, top))

    for x, start, top in spans:
        grid[start:top, x] = material_code
    return grid


def coat(grid: np.ndarray, thickness: int) -> np.ndarray:
    """Apply ``DEPOSIT(RESIST, thickness)`` only when no RESIST already exists."""

    _validate_grid(grid)
    count = _positive_int(thickness, "thickness")
    if np.any(grid == int(Material.RESIST)):
        raise GeometryError("COAT requires a surface with no existing RESIST")
    return deposit(grid, Material.RESIST, count)


def _normalise_intervals(
    intervals: Iterable[Sequence[int]], mask_shift: int, width: int
) -> list[tuple[int, int]]:
    if isinstance(mask_shift, bool) or not isinstance(mask_shift, (int, np.integer)):
        raise GeometryError("mask_shift must be an integer")
    shifted: list[tuple[int, int]] = []
    raw = list(intervals)
    if not raw:
        raise GeometryError("PATTERN requires at least one open interval")
    for interval in raw:
        if len(interval) != 2:
            raise GeometryError("each open interval must be a (start, end) pair")
        start, end = interval
        for value, label in ((start, "start"), (end, "end")):
            if isinstance(value, bool) or not isinstance(value, (int, np.integer)):
                raise GeometryError(f"open interval {label} must be an integer")
        start = int(start) + int(mask_shift)
        end = int(end) + int(mask_shift)
        if start < 0 or end <= start or end > width:
            raise GeometryError(
                f"PATTERN interval [{start}, {end}) is outside the grid width {width}"
            )
        shifted.append((start, end))
    return shifted


def pattern(
    grid: np.ndarray,
    open_intervals: Iterable[Sequence[int]],
    mask_shift: int = 0,
) -> np.ndarray:
    """Shift the mask in x, then remove contiguous top RESIST inside each opening."""

    _validate_grid(grid)
    intervals = _normalise_intervals(open_intervals, mask_shift, grid.shape[1])
    for start, end in intervals:
        for x in range(start, end):
            top = surface_z_column(grid[:, x])
            z = top
            while z < grid.shape[0] and grid[z, x] == int(Material.RESIST):
                grid[z, x] = int(Material.AIR)
                z += 1
    return grid


def strip(grid: np.ndarray) -> np.ndarray:
    """Replace every RESIST cell with AIR and leave all other materials untouched."""

    _validate_grid(grid)
    grid[grid == int(Material.RESIST)] = int(Material.AIR)
    return grid


def _normalise_materials(
    materials: Iterable[Material | int | str], field: str, *, allow_si: bool = True
) -> set[int]:
    names = list(materials)
    if not names:
        raise GeometryError(f"{field} must not be empty")
    codes: list[int] = []
    for material in names:
        try:
            code = _material_code(material)
        except GeometryError as exc:
            raise GeometryError(f"{field}: {exc}") from exc
        if code == int(Material.AIR):
            raise GeometryError(f"{field} must not include AIR")
        if not allow_si and code == int(Material.SI):
            raise GeometryError(f"{field} must not include SI")
        codes.append(code)
    if len(set(codes)) != len(codes):
        raise GeometryError(f"{field} must not contain duplicates")
    return set(codes)


def etch(
    grid: np.ndarray,
    etchable_materials: Iterable[Material | int | str],
    depth: int,
    blocked_columns: Iterable[int] = (),
) -> np.ndarray:
    """Remove up to ``depth`` target cells downward from each unshielded surface.

    A column whose surface cell is RESIST is shielded and does not etch.
    ``blocked_columns`` is the particle/blocking hook used by fault overrides.
    """

    _validate_grid(grid)
    targets = _normalise_materials(etchable_materials, "etchable_materials")
    count = _positive_int(depth, "depth")
    blocked = set()
    for column in blocked_columns:
        if isinstance(column, bool) or not isinstance(column, (int, np.integer)):
            raise GeometryError("blocked columns must be integers")
        if not 0 <= int(column) < grid.shape[1]:
            raise GeometryError(f"blocked column {column} is outside the grid width")
        blocked.add(int(column))

    for x in range(grid.shape[1]):
        if x in blocked:
            continue
        z = surface_z_column(grid[:, x])
        if z >= grid.shape[0]:
            continue
        if grid[z, x] == int(Material.RESIST):
            continue
        remaining = count
        while remaining > 0 and z < grid.shape[0]:
            cell = int(grid[z, x])
            if cell == int(Material.RESIST) or cell not in targets:
                break
            grid[z, x] = int(Material.AIR)
            z += 1
            remaining -= 1
    return grid


def cmp_planar(
    grid: np.ndarray,
    stop_z: int,
    target_materials: Iterable[Material | int | str],
) -> np.ndarray:
    """Set removable materials to AIR for all cells with ``z < stop_z``."""

    _validate_grid(grid)
    if isinstance(stop_z, bool) or not isinstance(stop_z, (int, np.integer)):
        raise GeometryError("stop_z must be an integer")
    if not 0 <= int(stop_z) <= grid.shape[0]:
        raise GeometryError(f"stop_z must be within 0..{grid.shape[0]}")
    targets = _normalise_materials(target_materials, "target_materials", allow_si=False)

    plane = grid[: int(stop_z), :]
    for code in targets:
        plane[plane == code] = int(Material.AIR)
    return grid
