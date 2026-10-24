"""T06: the single simulate() entry point, snapshots, and deterministic digests."""

from __future__ import annotations

import re
from dataclasses import FrozenInstanceError
from typing import Any

import numpy as np
import pytest

from silicon_csi.cases.schema import Recipe
from silicon_csi.config import SimulationConfig
from silicon_csi.core.materials import Material
from silicon_csi.core.random import create_rng_streams
from silicon_csi.core.simulator import (
    SimulationResult,
    StepOverride,
    final_grid_digest,
    simulate,
)
from silicon_csi.core.state import create_initial_grid, grid_digest

SHA256 = re.compile(r"^sha256:[0-9a-f]{64}$")


def recipe_payload() -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "recipe_id": "via_basic_v1",
        "simulation": {"width": 128, "height": 96, "substrate_start_z": 64, "seed": 42},
        "steps": [
            {"id": "S00", "type": "INIT", "substrate_z": 64},
            {"id": "S01", "type": "DEPOSIT", "material": "OXIDE", "thickness": 12},
            {"id": "S02", "type": "COAT", "thickness": 3},
            {"id": "S03", "type": "PATTERN", "open_intervals": [[48, 80]], "mask_shift": 0},
            {"id": "S04", "type": "ETCH", "etchable_materials": ["OXIDE", "SI"], "depth": 12},
            {"id": "S05", "type": "STRIP"},
            {"id": "S06", "type": "DEPOSIT", "material": "METAL", "thickness": 14},
            {"id": "S07", "type": "CMP", "stop_z": 52, "target_materials": ["METAL"]},
        ],
    }


def make_recipe() -> Recipe:
    return Recipe.model_validate(recipe_payload())


class TestSimulationShape:
    def test_snapshots_include_initial_and_every_step(self) -> None:
        result = simulate(make_recipe())
        assert isinstance(result, SimulationResult)
        assert len(result.snapshots) == 9
        assert result.initial_snapshot.step_index == 0
        assert result.initial_snapshot.step_id is None
        assert result.final_snapshot.step_index == 8
        assert result.final_snapshot.step_id == "S07"
        assert result.step_ids == ("S00", "S01", "S02", "S03", "S04", "S05", "S06", "S07")

    def test_initial_snapshot_is_the_default_world(self) -> None:
        result = simulate(make_recipe())
        expected = create_initial_grid(result.config)
        assert np.array_equal(result.initial_snapshot.grid, expected)

    def test_init_snapshot_matches_initial_world(self) -> None:
        result = simulate(make_recipe())
        assert result.snapshots[1].step_id == "S00"
        assert np.array_equal(result.snapshots[0].grid, result.snapshots[1].grid)

    def test_final_grid_is_last_snapshot_and_read_only(self) -> None:
        result = simulate(make_recipe())
        assert result.final_grid is result.final_snapshot.grid
        assert not result.final_grid.flags.writeable
        with pytest.raises(ValueError, match="read-only"):
            result.final_grid[0, 0] = Material.SI

    def test_result_is_frozen(self) -> None:
        result = simulate(make_recipe())
        with pytest.raises(FrozenInstanceError):
            result.recipe_id = "other"  # type: ignore[misc]


class TestSnapshotHistory:
    @pytest.mark.parametrize("snapshot_index", [0, 2, -1], ids=["initial", "intermediate", "final"])
    @pytest.mark.parametrize("accessor", ["grid", "to_readonly"])
    @pytest.mark.parametrize("method", ["setflags", "flags"])
    def test_snapshot_writes_cannot_be_reenabled(
        self, snapshot_index: int, accessor: str, method: str
    ) -> None:
        result = simulate(make_recipe())
        snapshot = result.snapshots[snapshot_index]
        before = snapshot.grid.copy()
        digests = result.snapshot_digests
        grid = snapshot.grid if accessor == "grid" else snapshot.to_readonly()

        with pytest.raises(ValueError):
            if method == "setflags":
                grid.setflags(write=True)
            else:
                grid.flags.writeable = True
        with pytest.raises(ValueError, match="read-only"):
            grid[0, 0] = Material.METAL

        assert np.array_equal(snapshot.grid, before)
        assert result.snapshot_digests == digests
        for stored in result.snapshots:
            assert stored.digest == grid_digest(stored.grid)
        assert result.final_digest == grid_digest(result.final_grid)

    def test_later_steps_do_not_mutate_earlier_snapshots(self) -> None:
        result = simulate(make_recipe())
        assert np.all(result.snapshots[1].grid[64:, :] == Material.SI)
        assert np.all(result.snapshots[1].grid[:64, :] == Material.AIR)
        assert np.any(result.final_grid == Material.METAL)

    def test_mutating_a_snapshot_copy_does_not_change_the_result(self) -> None:
        result = simulate(make_recipe())
        working = result.final_grid.copy()
        working[0, 0] = Material.METAL
        assert result.final_grid[0, 0] == Material.AIR

    def test_snapshot_digests_are_stored(self) -> None:
        result = simulate(make_recipe())
        assert len(result.snapshot_digests) == 9
        assert all(SHA256.fullmatch(digest) for digest in result.snapshot_digests)
        assert result.snapshot_digests[0] == grid_digest(result.snapshots[0].grid)


class TestDigestReplay:
    def test_same_recipe_repeats_exactly(self) -> None:
        recipe = make_recipe()
        first = simulate(recipe)
        second = simulate(recipe)
        assert first.snapshot_digests == second.snapshot_digests
        assert first.final_digest == second.final_digest
        assert np.array_equal(first.final_grid, second.final_grid)

    def test_digest_is_sha256_format(self) -> None:
        result = simulate(make_recipe())
        assert SHA256.fullmatch(result.final_digest)
        assert final_grid_digest(result) == result.final_digest

    def test_digest_changes_with_material(self) -> None:
        grid = np.zeros((4, 4), dtype=np.uint8)
        before = grid_digest(grid)
        grid[0, 0] = Material.SI
        assert grid_digest(grid) != before

    def test_digest_includes_shape(self) -> None:
        first = np.zeros((2, 4), dtype=np.uint8)
        second = np.zeros((4, 2), dtype=np.uint8)
        assert first.tobytes() == second.tobytes()
        assert grid_digest(first) != grid_digest(second)

    def test_ui_call_order_cannot_change_recipe_digest(self) -> None:
        recipe = make_recipe()
        first = simulate(recipe)
        _ = simulate(recipe, overrides={"S01": _deposit_override(1)})
        second = simulate(recipe)
        assert first.final_digest == second.final_digest

    def test_seeded_grid_digest_is_repeatable(self) -> None:
        recipe = make_recipe()
        assert simulate(recipe).final_digest == simulate(recipe).final_digest


class TestRandomStreams:
    def test_streams_repeat_for_the_same_seed(self) -> None:
        first = create_rng_streams(123)
        second = create_rng_streams(123)
        for first_stream, second_stream in zip(first, second, strict=True):
            assert np.array_equal(
                first_stream.integers(0, 2**32, size=8),
                second_stream.integers(0, 2**32, size=8),
            )

    @pytest.mark.parametrize("advanced_index", range(3), ids=["process", "fault", "observation"])
    def test_advancing_one_stream_does_not_advance_the_others(self, advanced_index: int) -> None:
        advanced = create_rng_streams(123)
        reference = create_rng_streams(123)
        advanced[advanced_index].integers(0, 2**32, size=100)

        for index, (advanced_stream, reference_stream) in enumerate(
            zip(advanced, reference, strict=True)
        ):
            if index != advanced_index:
                assert np.array_equal(
                    advanced_stream.integers(0, 2**32, size=8),
                    reference_stream.integers(0, 2**32, size=8),
                )


def _deposit_override(thickness: int, step_id: str = "S01"):
    from silicon_csi.cases.schema import DepositStep

    return DepositStep(id=step_id, type="DEPOSIT", material="OXIDE", thickness=thickness)


class TestOverrides:
    def test_override_changes_output_without_mutating_recipe(self) -> None:
        recipe = make_recipe()
        before = recipe.model_dump()
        nominal = simulate(recipe)
        thin = simulate(recipe, overrides={"S01": _deposit_override(1)})
        assert thin.final_digest != nominal.final_digest
        assert recipe.model_dump() == before
        assert recipe.steps[1].thickness == 12

    def test_override_unknown_step_rejected(self) -> None:
        with pytest.raises(ValueError, match="not in the recipe"):
            simulate(make_recipe(), overrides={"S99": _deposit_override(2)})

    def test_override_id_mismatch_rejected(self) -> None:
        with pytest.raises(ValueError, match="does not match step id"):
            simulate(make_recipe(), overrides={"S02": _deposit_override(2)})

    def test_init_override_rejected(self) -> None:
        from silicon_csi.cases.schema import InitStep

        with pytest.raises(ValueError, match="INIT cannot be overridden"):
            simulate(
                make_recipe(),
                overrides={"S00": InitStep(id="S00", type="INIT", substrate_z=64)},
            )

    def test_particle_block_hook_uses_same_engine(self) -> None:
        recipe = make_recipe()
        nominal = simulate(recipe)
        etch_step = recipe.step_by_id("S04")
        blocked = simulate(
            recipe,
            overrides={"S04": StepOverride(step=etch_step, blocked_columns=frozenset({50, 51}))},
        )
        assert np.all(nominal.final_grid[52:64, 50:52] == Material.METAL)
        assert np.all(blocked.final_grid[52:64, 50:52] == Material.OXIDE)

    def test_blocked_columns_require_etch(self) -> None:
        with pytest.raises(ValueError, match="only valid for ETCH"):
            simulate(
                make_recipe(),
                overrides={
                    "S06": StepOverride(
                        step=_deposit_override(3, step_id="S06"),
                        blocked_columns=frozenset({1}),
                    )
                },
            )

    def test_non_mapping_overrides_rejected(self) -> None:
        with pytest.raises(ValueError, match="mapping"):
            simulate(make_recipe(), overrides=[])  # type: ignore[arg-type]


class TestConfigValidation:
    def test_matching_explicit_config_is_accepted(self) -> None:
        recipe = make_recipe()
        assert (
            simulate(recipe, config=recipe.simulation).final_digest == simulate(recipe).final_digest
        )

    def test_mismatched_config_rejected(self) -> None:
        with pytest.raises(ValueError, match="must equal recipe.simulation"):
            simulate(make_recipe(), config=SimulationConfig(width=64))

    def test_non_config_rejected(self) -> None:
        with pytest.raises(ValueError, match="SimulationConfig"):
            simulate(make_recipe(), config={})  # type: ignore[arg-type]

    def test_non_recipe_rejected(self) -> None:
        with pytest.raises(ValueError, match="Recipe"):
            simulate({})  # type: ignore[arg-type]
