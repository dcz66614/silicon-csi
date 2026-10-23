"""P1: column-wise geometry primitives, boundaries, and atomic failures."""

from __future__ import annotations

import numpy as np
import pytest

from silicon_csi.core.geometry import (
    GeometryError,
    cmp_planar,
    coat,
    deposit,
    etch,
    pattern,
    strip,
)
from silicon_csi.core.materials import Material


def base_grid(height: int = 12, width: int = 8, substrate_z: int = 8) -> np.ndarray:
    grid = np.full((height, width), int(Material.AIR), dtype=np.uint8)
    grid[substrate_z:, :] = int(Material.SI)
    return grid


class TestDepositPrimitive:
    def test_deposit_updates_the_owned_buffer_in_place(self) -> None:
        grid = base_grid()
        returned = deposit(grid, Material.OXIDE, 2)
        assert returned is grid
        assert np.all(grid[6:8, :] == Material.OXIDE)

    @pytest.mark.parametrize("material", [Material.OXIDE, 2, "OXIDE", "oxide"])
    def test_deposit_accepts_enum_code_and_name(self, material: object) -> None:
        grid = base_grid()
        deposit(grid, material, 1)  # type: ignore[arg-type]
        assert np.all(grid[7:8, :] == Material.OXIDE)

    def test_deposit_follows_uneven_column_surfaces(self) -> None:
        grid = base_grid(width=3)
        grid[5, 1] = Material.METAL
        deposit(grid, Material.OXIDE, 1)
        assert grid[7, 0] == Material.OXIDE
        assert grid[4, 1] == Material.OXIDE
        assert grid[7, 2] == Material.OXIDE
        assert grid[5, 1] == Material.METAL

    def test_deposit_failure_does_not_partially_fill_other_columns(self) -> None:
        grid = base_grid(height=8, width=3, substrate_z=6)
        grid[0, 1] = Material.SI
        original = grid.copy()
        with pytest.raises(GeometryError, match="top boundary"):
            deposit(grid, Material.OXIDE, 2)
        assert np.array_equal(grid, original)


class TestCoatPrimitive:
    def test_coat_updates_the_owned_buffer_in_place(self) -> None:
        grid = base_grid()
        returned = coat(grid, 2)
        assert returned is grid
        assert np.all(grid[6:8, :] == Material.RESIST)

    def test_coat_layers_on_top_of_existing_materials(self) -> None:
        grid = base_grid()
        grid[5:8, :] = Material.METAL
        coat(grid, 1)
        assert np.all(grid[4:5, :] == Material.RESIST)
        assert np.all(grid[5:8, :] == Material.METAL)

    def test_coat_rejects_existing_resist_below_surface(self) -> None:
        grid = base_grid()
        grid[2, 0] = Material.RESIST
        original = grid.copy()
        with pytest.raises(GeometryError, match="existing RESIST"):
            coat(grid, 1)
        assert np.array_equal(grid, original)


class TestPatternPrimitive:
    def test_pattern_updates_the_owned_buffer_in_place(self) -> None:
        grid = base_grid()
        coat(grid, 2)
        returned = pattern(grid, [(2, 4)])
        assert returned is grid
        assert np.all(grid[6:8, 2:4] == Material.AIR)

    def test_pattern_multiple_intervals_apply_as_a_union(self) -> None:
        grid = base_grid(width=10)
        coat(grid, 1)
        pattern(grid, [(1, 4), (3, 6)])
        assert np.all(grid[7:8, 1:6] == Material.AIR)
        assert np.all(grid[7:8, :1] == Material.RESIST)
        assert np.all(grid[7:8, 6:] == Material.RESIST)

    def test_pattern_is_atomic_when_a_later_interval_is_invalid(self) -> None:
        grid = base_grid(width=8)
        coat(grid, 2)
        original = grid.copy()
        with pytest.raises(GeometryError, match="outside the grid width"):
            pattern(grid, [(0, 2), (7, 9)])
        assert np.array_equal(grid, original)

    def test_pattern_accepts_numpy_integer_shift(self) -> None:
        grid = base_grid(width=8)
        coat(grid, 1)
        pattern(grid, [(1, 3)], mask_shift=np.int64(2))
        assert np.all(grid[7:8, 3:5] == Material.AIR)
        assert np.all(grid[7:8, 1:3] == Material.RESIST)

    def test_pattern_without_coat_removes_nothing(self) -> None:
        grid = base_grid()
        original = grid.copy()
        pattern(grid, [(2, 4)])
        assert np.array_equal(grid, original)

    @pytest.mark.parametrize(
        "intervals",
        [
            [(0, 2, 3)],
            [(-1, 2)],
            [(0, 0)],
            [(6, 9)],
        ],
    )
    def test_pattern_rejects_malformed_or_out_of_bounds_intervals(
        self, intervals: list[object]
    ) -> None:
        with pytest.raises(GeometryError):
            pattern(base_grid(width=8), intervals)  # type: ignore[arg-type]


class TestStripPrimitive:
    def test_strip_updates_the_owned_buffer_in_place(self) -> None:
        grid = base_grid()
        coat(grid, 1)
        returned = strip(grid)
        assert returned is grid
        assert not np.any(grid == Material.RESIST)

    def test_strip_is_idempotent(self) -> None:
        grid = base_grid()
        coat(grid, 2)
        strip(grid)
        once = grid.copy()
        strip(grid)
        assert np.array_equal(grid, once)

    def test_strip_removes_resist_at_every_depth(self) -> None:
        grid = base_grid(height=10, width=2, substrate_z=8)
        grid[2, 0] = Material.RESIST
        grid[5, 1] = Material.RESIST
        strip(grid)
        assert not np.any(grid == Material.RESIST)
        assert np.all(grid[8:, :] == Material.SI)


class TestEtchPrimitive:
    def test_etch_updates_the_owned_buffer_in_place(self) -> None:
        grid = base_grid()
        returned = etch(grid, [Material.SI], 1)
        assert returned is grid
        assert np.all(grid[8:9, :] == Material.AIR)

    def test_etch_accepts_material_names(self) -> None:
        grid = base_grid()
        etch(grid, ["SI"], 2)
        assert np.all(grid[8:10, :] == Material.AIR)

    def test_etch_uses_each_column_surface_independently(self) -> None:
        grid = base_grid(width=2)
        grid[6, 0] = Material.OXIDE
        etch(grid, [Material.SI, Material.OXIDE], 2)
        assert np.all(grid[6:8, 0] == Material.AIR)
        assert np.all(grid[8:10, 1] == Material.AIR)
        assert np.all(grid[10:, :] == Material.SI)

    def test_etch_invalid_blocked_column_is_atomic(self) -> None:
        grid = base_grid()
        original = grid.copy()
        with pytest.raises(GeometryError, match="blocked column"):
            etch(grid, [Material.SI], 1, blocked_columns=[1, 99])
        assert np.array_equal(grid, original)

    def test_etch_invalid_material_is_atomic(self) -> None:
        grid = base_grid()
        original = grid.copy()
        with pytest.raises(GeometryError, match="etchable_materials"):
            etch(grid, [Material.SI, "GOLD"], 1)
        assert np.array_equal(grid, original)

    def test_etch_stops_at_the_column_bottom(self) -> None:
        grid = base_grid(height=5, width=2, substrate_z=2)
        etch(grid, [Material.SI], 10)
        assert np.all(grid == Material.AIR)

    def test_etch_accepts_a_frozenset_of_blocked_columns(self) -> None:
        grid = base_grid(width=3)
        etch(grid, [Material.SI], 1, blocked_columns=frozenset({1}))
        assert np.all(grid[8:9, 0] == Material.AIR)
        assert np.all(grid[8:9, 1] == Material.SI)
        assert np.all(grid[8:9, 2] == Material.AIR)


class TestCmpPrimitive:
    def test_cmp_updates_the_owned_buffer_in_place(self) -> None:
        grid = base_grid()
        grid[6:8, :] = Material.METAL
        returned = cmp_planar(grid, 7, [Material.METAL])
        assert returned is grid
        assert np.all(grid[6:7, :] == Material.AIR)
        assert np.all(grid[7:8, :] == Material.METAL)

    def test_cmp_supports_multiple_target_materials(self) -> None:
        grid = base_grid()
        grid[4:6, :] = Material.METAL
        grid[6:8, :] = Material.OXIDE
        cmp_planar(grid, 7, [Material.METAL, Material.OXIDE])
        assert np.all(grid[4:7, :] == Material.AIR)
        assert np.all(grid[7:8, :] == Material.OXIDE)

    def test_cmp_never_removes_cells_at_or_below_stop_z(self) -> None:
        grid = base_grid()
        grid[7:8, :] = Material.METAL
        cmp_planar(grid, 7, [Material.METAL])
        assert np.all(grid[7:8, :] == Material.METAL)

    def test_cmp_is_idempotent(self) -> None:
        grid = base_grid()
        grid[4:6, :] = Material.METAL
        cmp_planar(grid, 6, [Material.METAL])
        once = grid.copy()
        cmp_planar(grid, 6, [Material.METAL])
        assert np.array_equal(grid, once)

    def test_cmp_invalid_stop_z_is_atomic(self) -> None:
        grid = base_grid()
        grid[4, :] = Material.METAL
        original = grid.copy()
        with pytest.raises(GeometryError, match="stop_z"):
            cmp_planar(grid, 13, [Material.METAL])
        assert np.array_equal(grid, original)


class TestSharedValidation:
    @pytest.mark.parametrize(
        "operation",
        [
            lambda grid: deposit(grid, Material.OXIDE, 1),
            lambda grid: coat(grid, 1),
            lambda grid: pattern(grid, [(0, 1)]),
            lambda grid: strip(grid),
            lambda grid: etch(grid, [Material.SI], 1),
            lambda grid: cmp_planar(grid, 1, [Material.METAL]),
        ],
    )
    def test_primitives_reject_non_arrays(self, operation: object) -> None:
        with pytest.raises(GeometryError, match="numpy.ndarray"):
            operation([[1, 2], [3, 4]])  # type: ignore[operator]

    @pytest.mark.parametrize(
        "operation",
        [
            lambda grid: deposit(grid, Material.OXIDE, 1),
            lambda grid: coat(grid, 1),
            lambda grid: pattern(grid, [(0, 1)]),
            lambda grid: strip(grid),
            lambda grid: etch(grid, [Material.SI], 1),
            lambda grid: cmp_planar(grid, 1, [Material.METAL]),
        ],
    )
    def test_primitives_reject_invalid_material_codes(self, operation: object) -> None:
        grid = base_grid()
        grid[0, 0] = 5
        with pytest.raises(GeometryError, match="invalid material codes"):
            operation(grid)  # type: ignore[operator]
