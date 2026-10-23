"""T03: material codes, initial state, snapshots, and the fixed legend."""

from __future__ import annotations

import numpy as np
import pytest

from silicon_csi.config import SimulationConfig
from silicon_csi.core.materials import (
    COLOR_LEGEND,
    MATERIAL_CODES,
    MATERIAL_COLORS,
    MATERIAL_NAMES,
    Material,
    color_for,
    legend_entries,
    material_code,
    material_from_code,
    material_name,
    validate_material_codes,
)
from silicon_csi.core.state import (
    Snapshot,
    WorldState,
    create_initial_grid,
    surface_z,
    surface_z_column,
    validate_world_grid,
)


class TestMaterialCodes:
    @pytest.mark.parametrize(
        ("name", "code"),
        [("AIR", 0), ("SI", 1), ("OXIDE", 2), ("METAL", 3), ("RESIST", 4)],
    )
    def test_locked_codes(self, name: str, code: int) -> None:
        assert material_code(name) == code
        assert material_name(code) == name
        assert material_from_code(code) is Material[name]

    def test_material_order_and_names(self) -> None:
        assert MATERIAL_NAMES == ("AIR", "SI", "OXIDE", "METAL", "RESIST")
        assert MATERIAL_CODES == frozenset({0, 1, 2, 3, 4})

    def test_lowercase_names_are_accepted(self) -> None:
        assert material_code("oxide") == 2
        assert color_for("metal") == MATERIAL_COLORS[3]

    @pytest.mark.parametrize("bad", [-1, 5, 99])
    def test_unknown_code_rejected(self, bad: int) -> None:
        with pytest.raises(ValueError, match="unknown material code"):
            material_from_code(bad)

    @pytest.mark.parametrize("bad", ["GOLD", "", "SI "])
    def test_unknown_name_rejected(self, bad: str) -> None:
        with pytest.raises(ValueError, match="unknown material name"):
            material_code(bad)

    @pytest.mark.parametrize("bad", [True, 1.0, "1"])
    def test_non_integer_code_rejected(self, bad: object) -> None:
        with pytest.raises(ValueError, match="integer"):
            material_from_code(bad)  # type: ignore[arg-type]


class TestLegend:
    def test_palette_covers_every_material(self) -> None:
        assert len(MATERIAL_COLORS) == len(Material)
        assert set(COLOR_LEGEND) == set(MATERIAL_NAMES)

    def test_colours_are_rgb_triplets(self) -> None:
        for rgb in MATERIAL_COLORS:
            assert len(rgb) == 3
            assert all(isinstance(channel, int) and 0 <= channel <= 255 for channel in rgb)

    def test_palette_is_not_all_the_same(self) -> None:
        assert len(set(MATERIAL_COLORS)) == len(MATERIAL_COLORS)

    def test_legend_entries_are_in_code_order(self) -> None:
        entries = legend_entries()
        assert tuple(entry[0] for entry in entries) == (0, 1, 2, 3, 4)
        assert entries[2] == (2, "OXIDE", MATERIAL_COLORS[2])


class TestGridValidation:
    def test_valid_grid_accepted(self) -> None:
        validate_material_codes(np.zeros((4, 5), dtype=np.uint8))

    def test_non_uint8_rejected(self) -> None:
        with pytest.raises(ValueError, match="uint8"):
            validate_material_codes(np.zeros((4, 5), dtype=np.int64))

    @pytest.mark.parametrize("shape", [(0, 4), (4, 0), (4,)])
    def test_invalid_shape_rejected(self, shape: tuple[int, ...]) -> None:
        with pytest.raises(ValueError, match="non-empty 2D"):
            validate_material_codes(np.zeros(shape, dtype=np.uint8))

    def test_invalid_material_code_rejected(self) -> None:
        grid = np.zeros((2, 2), dtype=np.uint8)
        grid[0, 0] = 5
        with pytest.raises(ValueError, match=r"invalid material codes: \[5\]"):
            validate_material_codes(grid)

    def test_world_validation_requires_ndarray(self) -> None:
        with pytest.raises(ValueError, match="numpy.ndarray"):
            validate_world_grid([[0, 1]])  # type: ignore[arg-type]


class TestInitialState:
    def test_default_initial_grid(self) -> None:
        grid = create_initial_grid(SimulationConfig())
        assert grid.shape == (96, 128)
        assert grid.dtype == np.uint8
        assert np.all(grid[:64, :] == Material.AIR)
        assert np.all(grid[64:, :] == Material.SI)

    def test_custom_initial_grid(self) -> None:
        config = SimulationConfig(width=8, height=10, substrate_start_z=6)
        grid = create_initial_grid(config)
        assert grid.shape == (10, 8)
        assert np.all(grid[:6, :] == Material.AIR)
        assert np.all(grid[6:, :] == Material.SI)

    def test_world_state_starts_at_step_zero(self) -> None:
        state = WorldState.initial(SimulationConfig())
        assert state.step_index == 0
        assert state.grid.shape == (96, 128)

    def test_world_state_copy_is_independent(self) -> None:
        state = WorldState.initial(SimulationConfig())
        copied = state.copy()
        copied.grid[0, 0] = Material.METAL
        assert state.grid[0, 0] == Material.AIR
        copied.step_index = 3
        assert state.step_index == 0

    @pytest.mark.parametrize("index", [-1, True])
    def test_invalid_step_index_rejected(self, index: object) -> None:
        with pytest.raises(ValueError, match="step_index"):
            WorldState(grid=np.zeros((2, 2), dtype=np.uint8), step_index=index)  # type: ignore[arg-type]


class TestSnapshots:
    def test_snapshot_deep_copies_input(self) -> None:
        grid = np.zeros((3, 4), dtype=np.uint8)
        snapshot = Snapshot(grid=grid, step_index=0, step_id=None)
        grid[0, 0] = Material.SI
        assert snapshot.grid[0, 0] == Material.AIR

    def test_snapshot_is_read_only(self) -> None:
        snapshot = Snapshot(grid=np.zeros((3, 4), dtype=np.uint8), step_index=1, step_id="S01")
        assert not snapshot.grid.flags.writeable
        with pytest.raises(ValueError, match="read-only"):
            snapshot.grid[0, 0] = 1

    def test_snapshots_do_not_alias_each_other(self) -> None:
        grid = np.zeros((3, 4), dtype=np.uint8)
        first = Snapshot(grid=grid, step_index=0)
        grid[0, 0] = Material.OXIDE
        second = Snapshot(grid=grid, step_index=1)
        assert first.grid[0, 0] == Material.AIR
        assert second.grid[0, 0] == Material.OXIDE

    def test_snapshot_metadata(self) -> None:
        snapshot = Snapshot(grid=np.zeros((3, 4), dtype=np.uint8), step_index=2, step_id="S02")
        assert snapshot.shape == (3, 4)
        assert snapshot.step_index == 2
        assert snapshot.step_id == "S02"
        assert snapshot.to_readonly() is snapshot.grid


class TestSurface:
    def test_surface_is_first_non_air_cell(self) -> None:
        column = np.array([0, 0, 2, 2, 1], dtype=np.uint8)
        assert surface_z_column(column) == 2

    def test_empty_column_surface_is_height(self) -> None:
        assert surface_z_column(np.zeros(5, dtype=np.uint8)) == 5

    def test_surface_z_per_column(self) -> None:
        grid = np.array(
            [
                [0, 0, 0],
                [0, 1, 0],
                [2, 1, 0],
            ],
            dtype=np.uint8,
        )
        assert surface_z(grid).tolist() == [2, 1, 3]
