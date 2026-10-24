"""T11: downsampled image, noisy height probes, and the budgeted probe interface."""

from __future__ import annotations

import numpy as np
import pytest

from silicon_csi.cases.observation import (
    PROBE_COSTS,
    WINDOW_WIDTH,
    ObservationService,
    add_label_noise,
    downsample_material_grid,
    initial_observations,
    measure_height,
    observe_image,
)
from silicon_csi.cases.schema import ObservationProfile
from silicon_csi.core.materials import Material
from silicon_csi.core.random import create_rng_streams


def profile(**overrides: object) -> ObservationProfile:
    payload: dict[str, object] = {
        "image_shape": (8, 16),
        "label_flip_probability": 0.02,
        "height_sigma": 1.0,
        "public_height_probe_x": (2, 4, 6, 8, 10, 12),
    }
    payload.update(overrides)
    return ObservationProfile(**payload)


def layered_grid() -> np.ndarray:
    grid = np.full((16, 16), int(Material.AIR), dtype=np.uint8)
    grid[8:, :] = int(Material.SI)
    grid[4:8, 4:12] = int(Material.OXIDE)
    grid[2:4, 6:10] = int(Material.METAL)
    return grid


class TestDownsampling:
    def test_majority_material_is_kept_per_block(self) -> None:
        grid = np.array(
            [
                [1, 1, 2, 2],
                [1, 3, 2, 2],
                [0, 0, 4, 4],
                [0, 0, 4, 4],
            ],
            dtype=np.uint8,
        )
        image = downsample_material_grid(grid, (2, 2))
        assert image.tolist() == [[1, 2], [0, 4]]

    def test_image_shape_must_not_exceed_the_grid(self) -> None:
        with pytest.raises(ValueError, match="must not exceed"):
            downsample_material_grid(layered_grid(), (17, 8))

    def test_downsampled_values_are_material_codes(self) -> None:
        image = downsample_material_grid(layered_grid(), (8, 8))
        assert image.shape == (8, 8)
        assert set(np.unique(image)) <= {int(material) for material in Material}


class TestNoise:
    def test_label_noise_is_reproducible_and_can_change_cells(self) -> None:
        image = np.zeros((32, 32), dtype=np.uint8)
        first = add_label_noise(image, 0.5, np.random.default_rng(7))
        second = add_label_noise(image, 0.5, np.random.default_rng(7))
        assert np.array_equal(first, second)
        assert np.any(first != 0)
        assert set(np.unique(first)) <= {int(material) for material in Material}

    def test_flipped_cells_never_keep_the_original_label(self) -> None:
        image = np.zeros((64, 64), dtype=np.uint8)
        noisy = add_label_noise(image, 1.0, np.random.default_rng(11))
        assert np.all(noisy != 0)
        assert set(np.unique(noisy)) == {1, 2, 3, 4}

    def test_observe_image_uses_the_observation_stream(self) -> None:
        grid = layered_grid()
        first_rng = create_rng_streams(123).observation
        second_rng = create_rng_streams(123).observation
        first = observe_image(grid, profile(), first_rng)
        second = observe_image(grid, profile(), second_rng)
        assert np.array_equal(first, second)

        other = observe_image(grid, profile(label_flip_probability=0.5), np.random.default_rng(124))
        assert not np.array_equal(other, first)


class TestHeightMeasurement:
    def test_noise_is_rounded_and_reproducible(self) -> None:
        grid = layered_grid()
        x = 5
        sigma = 1.0
        first_rng = np.random.default_rng(99)
        expected = int(np.rint(4 + first_rng.normal(0.0, sigma)))
        expected = min(max(expected, 0), grid.shape[0])

        second_rng = np.random.default_rng(99)
        assert measure_height(grid, x, sigma, second_rng) == expected

    def test_reading_is_clipped_to_the_grid_range(self) -> None:
        air = np.full((16, 16), int(Material.AIR), dtype=np.uint8)
        solid = np.full((16, 16), int(Material.SI), dtype=np.uint8)
        rng = np.random.default_rng(5)

        assert 0 <= measure_height(air, 3, 100.0, rng) <= 16
        assert 0 <= measure_height(solid, 3, 100.0, rng) <= 16

    def test_initial_observations_are_fixed_public_heights(self) -> None:
        current = profile()
        records = initial_observations(layered_grid(), current, np.random.default_rng(3))

        assert tuple(record.x for record in records) == current.public_height_probe_x
        assert all(record.probe == "HEIGHT_PROBE" for record in records)
        assert all(record.cost == 0 for record in records)
        assert [record.request_index for record in records] == list(range(6))
        assert all(0 <= record.value <= 16 for record in records)


class TestObservationService:
    def make_service(
        self,
        *,
        budget: int = 8,
        allowed: tuple[str, ...] = ("WINDOW_SCAN", "HEIGHT_PROBE", "MATERIAL_PROBE"),
        seed: int = 42,
    ) -> ObservationService:
        return ObservationService(
            layered_grid(),
            profile(),
            budget,
            allowed,
            create_rng_streams(seed).observation,
        )

    def test_same_seed_replays_the_image_and_observations(self) -> None:
        first = self.make_service()
        second = self.make_service()

        assert np.array_equal(first.image, second.image)
        assert first.observations == second.observations
        assert not first.image.flags.writeable

    def test_different_seeds_change_the_observation_stream(self) -> None:
        first = self.make_service(seed=42)
        second = self.make_service(seed=43)
        assert not np.array_equal(first.image, second.image)

    def test_probes_charge_the_fixed_cost_and_respect_the_budget(self) -> None:
        service = self.make_service(budget=4)

        window = service.window_scan(8)
        assert window.cost == PROBE_COSTS["WINDOW_SCAN"]
        assert service.remaining_budget == 2

        height = service.height_probe(4)
        assert height.cost == PROBE_COSTS["HEIGHT_PROBE"]
        assert service.remaining_budget == 1

        material = service.material_probe(3, 10)
        assert material.cost == PROBE_COSTS["MATERIAL_PROBE"]
        assert service.remaining_budget == 0

        with pytest.raises(ValueError, match="budget exhausted"):
            service.height_probe(5)

    def test_repeated_query_is_free_and_returns_the_same_record(self) -> None:
        service = self.make_service(budget=2)
        first = service.height_probe(4)
        second = service.height_probe(4)

        assert first == second
        assert service.remaining_budget == 1
        assert len(service.observations) == 7

    def test_invalid_position_does_not_charge(self) -> None:
        service = self.make_service(budget=1)
        with pytest.raises(ValueError, match="inside the grid width"):
            service.height_probe(99)
        assert service.remaining_budget == 1

    def test_disallowed_probe_is_rejected_before_charging(self) -> None:
        service = self.make_service(budget=1, allowed=("HEIGHT_PROBE",))
        with pytest.raises(ValueError, match="not allowed"):
            service.material_probe(0, 0)
        assert service.remaining_budget == 1

    def test_window_scan_and_material_probe_return_material_codes(self) -> None:
        service = self.make_service()
        window = service.window_scan(8)
        assert len(window.value) == 16
        assert {len(row) for row in window.value} == {WINDOW_WIDTH}
        assert len(window.value[0]) <= 16
        assert all(code in range(5) for row in window.value for code in row)

        material = service.material_probe(1, 1)
        assert material.value in range(5)
        assert material.z == 1
