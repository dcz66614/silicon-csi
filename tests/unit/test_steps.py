"""T04/T05: deterministic process steps and their geometry invariants."""

from __future__ import annotations

import numpy as np
import pytest

from silicon_csi.cases.schema import (
    CoatStep,
    DepositStep,
    PatternStep,
    StripStep,
)
from silicon_csi.core.geometry import GeometryError, coat, deposit, pattern, strip
from silicon_csi.core.materials import Material
from silicon_csi.core.state import surface_z


def base_grid(height: int = 12, width: int = 8, substrate_z: int = 8) -> np.ndarray:
    grid = np.full((height, width), int(Material.AIR), dtype=np.uint8)
    grid[substrate_z:, :] = int(Material.SI)
    return grid


class TestDeposit:
    def test_deposit_uniform_thickness_on_substrate(self) -> None:
        grid = base_grid()
        deposit(grid, Material.OXIDE, 3)
        assert np.all(grid[5:8, :] == Material.OXIDE)
        assert np.all(grid[:5, :] == Material.AIR)
        assert np.all(grid[8:, :] == Material.SI)

    def test_deposit_uses_air_cells_above_surface(self) -> None:
        grid = base_grid()
        grid[7, :] = Material.METAL
        deposit(grid, Material.OXIDE, 2)
        assert np.all(grid[5:7, :] == Material.OXIDE)
        assert np.all(grid[7, :] == Material.METAL)

    def test_deposit_thickness_is_monotonic(self) -> None:
        grid = base_grid()
        surfaces = []
        for _ in range(3):
            deposit(grid, Material.OXIDE, 1)
            surfaces.append(int(surface_z(grid)[0]))
        assert surfaces == [7, 6, 5]

    def test_deposit_can_reach_top_boundary(self) -> None:
        grid = base_grid(height=8, substrate_z=8)
        deposit(grid, Material.OXIDE, 8)
        assert np.all(grid == Material.OXIDE)

    @pytest.mark.parametrize("thickness", [0, -1, True, 1.5])
    def test_deposit_rejects_invalid_thickness(self, thickness: object) -> None:
        grid = base_grid()
        with pytest.raises(GeometryError, match="thickness"):
            deposit(grid, Material.OXIDE, thickness)  # type: ignore[arg-type]

    def test_deposit_rejects_air(self) -> None:
        with pytest.raises(GeometryError, match="must not be AIR"):
            deposit(base_grid(), Material.AIR, 1)

    @pytest.mark.parametrize("material", [5, -1, "GOLD"])
    def test_deposit_rejects_invalid_material(self, material: object) -> None:
        with pytest.raises(GeometryError, match="material"):
            deposit(base_grid(), material, 1)  # type: ignore[arg-type]

    def test_deposit_beyond_top_is_atomic(self) -> None:
        grid = base_grid(height=8, substrate_z=6)
        grid[1, 0] = Material.SI  # column 0 has only one AIR cell
        original = grid.copy()
        with pytest.raises(GeometryError, match="top boundary"):
            deposit(grid, Material.OXIDE, 2)
        assert np.array_equal(grid, original)

    def test_deposit_rejects_bad_grid(self) -> None:
        with pytest.raises(GeometryError, match="uint8"):
            deposit(np.zeros((4, 4), dtype=np.int64), Material.OXIDE, 1)


class TestCoat:
    def test_coat_adds_resist_above_substrate(self) -> None:
        grid = base_grid()
        coat(grid, 3)
        assert np.all(grid[5:8, :] == Material.RESIST)
        assert np.all(grid[8:, :] == Material.SI)

    def test_coat_does_not_write_into_silicon(self) -> None:
        grid = base_grid()
        before = (grid == Material.SI).sum()
        coat(grid, 2)
        assert (grid == Material.SI).sum() == before

    def test_coat_rejects_existing_resist(self) -> None:
        grid = base_grid()
        grid[4, 0] = Material.RESIST
        with pytest.raises(GeometryError, match="existing RESIST"):
            coat(grid, 1)

    def test_coat_rejects_zero_thickness(self) -> None:
        with pytest.raises(GeometryError, match="thickness"):
            coat(base_grid(), 0)


class TestPattern:
    def test_pattern_removes_resist_inside_opening(self) -> None:
        grid = base_grid()
        coat(grid, 3)
        pattern(grid, [(2, 5)], mask_shift=0)
        assert np.all(grid[5:8, 2:5] == Material.AIR)
        assert np.all(grid[5:8, :2] == Material.RESIST)
        assert np.all(grid[5:8, 5:] == Material.RESIST)

    def test_pattern_does_not_touch_non_resist(self) -> None:
        grid = base_grid()
        coat(grid, 2)
        pattern(grid, [(0, 2)], mask_shift=0)
        assert np.all(grid[8:, 0:2] == Material.SI)
        assert np.all(grid[6:8, 0:2] == Material.AIR)

    def test_pattern_stops_at_first_non_resist(self) -> None:
        grid = base_grid()
        grid[4, 1:3] = Material.RESIST
        grid[5, 1:3] = Material.RESIST
        grid[6, 1:3] = Material.OXIDE
        grid[7, 1:3] = Material.OXIDE
        pattern(grid, [(1, 3)], mask_shift=0)
        assert np.all(grid[4:6, 1:3] == Material.AIR)
        assert np.all(grid[6:8, 1:3] == Material.OXIDE)

    def test_positive_mask_shift_moves_opening(self) -> None:
        grid = base_grid(width=12)
        coat(grid, 2)
        pattern(grid, [(2, 5)], mask_shift=3)
        assert np.all(grid[6:8, 5:8] == Material.AIR)
        assert np.all(grid[6:8, 2:5] == Material.RESIST)

    def test_negative_mask_shift_moves_opening(self) -> None:
        grid = base_grid(width=12)
        coat(grid, 2)
        pattern(grid, [(5, 8)], mask_shift=-3)
        assert np.all(grid[6:8, 2:5] == Material.AIR)
        assert np.all(grid[6:8, 5:8] == Material.RESIST)

    def test_multiple_intervals_open_independently(self) -> None:
        grid = base_grid(width=12)
        coat(grid, 2)
        pattern(grid, [(0, 2), (8, 12)], mask_shift=0)
        assert np.all(grid[6:8, 0:2] == Material.AIR)
        assert np.all(grid[6:8, 2:8] == Material.RESIST)
        assert np.all(grid[6:8, 8:12] == Material.AIR)

    @pytest.mark.parametrize(
        "intervals",
        [[], [(0, 0)], [(3, 2)], [(-1, 2)], [(7, 9)]],
    )
    def test_pattern_rejects_invalid_intervals(self, intervals: list[tuple[int, int]]) -> None:
        with pytest.raises(GeometryError, match="interval"):
            pattern(base_grid(width=8), intervals)

    def test_pattern_rejects_shift_out_of_bounds(self) -> None:
        with pytest.raises(GeometryError, match="outside the grid width"):
            pattern(base_grid(width=8), [(6, 8)], mask_shift=1)

    def test_pattern_rejects_non_integer_shift(self) -> None:
        with pytest.raises(GeometryError, match="mask_shift"):
            pattern(base_grid(), [(1, 2)], mask_shift=1.5)  # type: ignore[arg-type]


class TestStrip:
    def test_strip_removes_all_resist(self) -> None:
        grid = base_grid()
        coat(grid, 2)
        strip(grid)
        assert not np.any(grid == Material.RESIST)

    def test_strip_preserves_non_resist_materials(self) -> None:
        grid = base_grid()
        coat(grid, 2)
        grid[0, 0] = Material.METAL
        grid[1, 1] = Material.OXIDE
        before = {
            code: int((grid == code).sum())
            for code in (Material.SI, Material.OXIDE, Material.METAL)
        }
        strip(grid)
        after = {
            code: int((grid == code).sum())
            for code in (Material.SI, Material.OXIDE, Material.METAL)
        }
        assert after == before

    def test_strip_without_resist_is_noop(self) -> None:
        grid = base_grid()
        original = grid.copy()
        strip(grid)
        assert np.array_equal(grid, original)


class TestApplyStep:
    def test_deposit_step_dispatches(self) -> None:
        from silicon_csi.core.steps import apply_step

        grid = base_grid()
        apply_step(grid, DepositStep(id="S01", type="DEPOSIT", material="OXIDE", thickness=2))
        assert np.all(grid[6:8, :] == Material.OXIDE)

    def test_coat_step_dispatches(self) -> None:
        from silicon_csi.core.steps import apply_step

        grid = base_grid()
        apply_step(grid, CoatStep(id="S02", type="COAT", thickness=1))
        assert np.all(grid[7:8, :] == Material.RESIST)

    def test_pattern_step_dispatches(self) -> None:
        from silicon_csi.core.steps import apply_step

        grid = base_grid()
        coat(grid, 1)
        apply_step(
            grid,
            PatternStep(id="S03", type="PATTERN", open_intervals=((2, 4),), mask_shift=0),
        )
        assert np.all(grid[7:8, 2:4] == Material.AIR)

    def test_strip_step_dispatches(self) -> None:
        from silicon_csi.core.steps import apply_step

        grid = base_grid()
        coat(grid, 1)
        apply_step(grid, StripStep(id="S05", type="STRIP"))
        assert not np.any(grid == Material.RESIST)

    def test_init_is_not_applied_by_dispatch(self) -> None:
        from silicon_csi.cases.schema import InitStep
        from silicon_csi.core.steps import apply_step

        with pytest.raises(GeometryError, match="unsupported"):
            apply_step(base_grid(), InitStep(id="S00", type="INIT", substrate_z=8))
