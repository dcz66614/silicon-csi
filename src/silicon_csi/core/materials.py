"""Material codes, names, and the fixed rendering legend.

Blueprint 6.1 locks the integer codes and blueprint 6.2 requires a fixed colour
table so that every frame is rendered on the same scale.
"""

from __future__ import annotations

from enum import IntEnum

import numpy as np


class Material(IntEnum):
    """The five materials supported by the MVP process engine."""

    AIR = 0
    SI = 1
    OXIDE = 2
    METAL = 3
    RESIST = 4


MATERIAL_NAMES: tuple[str, ...] = tuple(material.name for material in Material)
MATERIAL_CODES = frozenset(int(material) for material in Material)

# Indexed by material code: AIR, SI, OXIDE, METAL, RESIST.
MATERIAL_COLORS: tuple[tuple[int, int, int], ...] = (
    (245, 245, 245),
    (120, 144, 156),
    (255, 183, 77),
    (66, 165, 245),
    (171, 71, 188),
)

COLOR_LEGEND: dict[str, tuple[int, int, int]] = {
    material.name: MATERIAL_COLORS[int(material)] for material in Material
}


def material_from_code(code: int) -> Material:
    """Return the material for ``code`` or raise ``ValueError``."""

    if isinstance(code, bool) or not isinstance(code, (int, np.integer)):
        raise ValueError(f"material code must be an integer, received {type(code).__name__}")
    try:
        return Material(int(code))
    except ValueError as exc:
        raise ValueError(f"unknown material code: {code!r}") from exc


def material_code(name: str) -> int:
    """Return the integer code for a material name or raise ``ValueError``."""

    try:
        return int(Material[name.upper()])
    except KeyError as exc:
        raise ValueError(f"unknown material name: {name!r}") from exc


def material_name(code: int) -> str:
    """Return the canonical upper-case name for a material code."""

    return material_from_code(code).name


def color_for(material: Material | int | str) -> tuple[int, int, int]:
    """Return the fixed RGB colour for a material code or name."""

    if isinstance(material, str):
        return COLOR_LEGEND[material_name(material_code(material))]
    return MATERIAL_COLORS[int(material_from_code(int(material)))]


def validate_material_codes(grid: np.ndarray) -> None:
    """Reject grids containing codes outside ``0..4``."""

    if grid.dtype != np.uint8:
        raise ValueError(f"grid dtype must be uint8, received {grid.dtype}")
    if grid.ndim != 2 or grid.shape[0] == 0 or grid.shape[1] == 0:
        raise ValueError(f"grid must be a non-empty 2D array, received shape {grid.shape}")
    codes = set(int(code) for code in np.unique(grid))
    invalid = codes - MATERIAL_CODES
    if invalid:
        raise ValueError(f"grid contains invalid material codes: {sorted(invalid)}")


def legend_entries() -> tuple[tuple[int, str, tuple[int, int, int]], ...]:
    """Return ``(code, name, rgb)`` rows in code order for UI legends."""

    return tuple(
        (int(material), material.name, MATERIAL_COLORS[int(material)]) for material in Material
    )
