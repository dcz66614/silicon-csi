"""Budgeted observation world: downsampled image and noisy probe measurements."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TypeAlias

import numpy as np

from silicon_csi.cases.schema import ObservationProfile, ProbeType
from silicon_csi.core.materials import Material, validate_material_codes
from silicon_csi.core.state import surface_z

PROBE_COSTS: dict[ProbeType, int] = {
    "WINDOW_SCAN": 2,
    "HEIGHT_PROBE": 1,
    "MATERIAL_PROBE": 1,
}
WINDOW_WIDTH = 16

ProbeValue: TypeAlias = int | tuple[tuple[int, ...], ...]


def window_column_bounds(x: int, width: int) -> tuple[int, int]:
    """Return the inclusive-exclusive columns of a width-16 window centered at ``x``."""

    start = max(0, int(x) - WINDOW_WIDTH // 2)
    end = min(int(width), start + WINDOW_WIDTH)
    return start, end


@dataclass(frozen=True)
class ObservationRecord:
    """One published or requested observation in the public history."""

    request_index: int
    probe: ProbeType
    x: int | None
    z: int | None
    value: ProbeValue
    noise: str
    cost: int


def downsample_material_grid(grid: np.ndarray, image_shape: tuple[int, int]) -> np.ndarray:
    """Reduce ``grid`` to ``image_shape`` by taking each block's majority material."""

    validate_material_codes(grid)
    out_height, out_width = image_shape
    if out_height <= 0 or out_width <= 0:
        raise ValueError("image_shape entries must be positive")
    if out_height > grid.shape[0] or out_width > grid.shape[1]:
        raise ValueError("image_shape must not exceed the simulation grid")

    row_edges = np.linspace(0, grid.shape[0], out_height + 1, dtype=int)
    column_edges = np.linspace(0, grid.shape[1], out_width + 1, dtype=int)
    image = np.empty((out_height, out_width), dtype=np.uint8)
    for row in range(out_height):
        for column in range(out_width):
            block = grid[
                row_edges[row] : row_edges[row + 1],
                column_edges[column] : column_edges[column + 1],
            ]
            counts = np.bincount(block.ravel(), minlength=len(Material))
            image[row, column] = int(np.argmax(counts))
    return image


def add_label_noise(
    image: np.ndarray,
    probability: float,
    rng: np.random.Generator,
) -> np.ndarray:
    """Replace each cell independently with one of the other four materials."""

    if not 0.0 <= probability <= 1.0:
        raise ValueError("probability must be in [0, 1]")
    flips = rng.random(image.shape) < probability
    offsets = rng.integers(1, len(Material), size=image.shape)
    replacements = (image.astype(np.int64) + offsets) % len(Material)
    return np.where(flips, replacements, image).astype(np.uint8)


def observe_image(
    grid: np.ndarray,
    profile: ObservationProfile,
    rng: np.random.Generator,
) -> np.ndarray:
    """Downsample the final material grid and apply the public label noise."""

    image = downsample_material_grid(grid, profile.image_shape)
    return add_label_noise(image, profile.label_flip_probability, rng)


def measure_height(
    grid: np.ndarray,
    x: int,
    sigma: float,
    rng: np.random.Generator,
) -> int:
    """Return ``clip(round(true_height + N(0, sigma^2)), 0, H)`` for one column."""

    validate_material_codes(grid)
    if isinstance(x, bool) or not isinstance(x, int | np.integer) or not 0 <= x < grid.shape[1]:
        raise ValueError("height probe x must be inside the grid width")
    if sigma <= 0.0:
        raise ValueError("height sigma must be positive")

    true_height = int(surface_z(grid)[x])
    noisy = int(np.rint(true_height + rng.normal(0.0, sigma)))
    return min(max(noisy, 0), grid.shape[0])


def initial_observations(
    grid: np.ndarray,
    profile: ObservationProfile,
    rng: np.random.Generator,
) -> tuple[ObservationRecord, ...]:
    """Publish the fixed public height measurements for all six probe columns."""

    noise = f"gaussian:sigma={profile.height_sigma}"
    return tuple(
        ObservationRecord(
            request_index=index,
            probe="HEIGHT_PROBE",
            x=x,
            z=None,
            value=measure_height(grid, x, profile.height_sigma, rng),
            noise=noise,
            cost=0,
        )
        for index, x in enumerate(profile.public_height_probe_x)
    )


class ObservationService:
    """The observation world for one public case.

    The hidden grid is copied on construction. Every returned observation is a
    record of the fixed probe interface, and requests consume the case budget.
    """

    def __init__(
        self,
        grid: np.ndarray,
        profile: ObservationProfile,
        budget: int,
        allowed_probes: tuple[ProbeType, ...],
        rng: np.random.Generator,
    ) -> None:
        validate_material_codes(grid)
        if isinstance(budget, bool) or not isinstance(budget, int) or budget < 0:
            raise ValueError("budget must be a non-negative integer")
        if not allowed_probes:
            raise ValueError("allowed_probes must not be empty")
        if len(set(allowed_probes)) != len(allowed_probes):
            raise ValueError("allowed_probes must be unique")

        self._grid = np.frombuffer(grid.tobytes(), dtype=np.uint8).reshape(grid.shape)
        self._profile = profile
        self._budget = budget
        self._allowed_probes = tuple(allowed_probes)
        self._rng = rng
        self._spent = 0
        self._queries: dict[
            tuple[ProbeType, int | None, int | None, int | None], ObservationRecord
        ] = {}
        self._image = observe_image(self._grid, profile, rng)
        self._image.setflags(write=False)
        self._records = list(initial_observations(self._grid, profile, rng))

    @property
    def image(self) -> np.ndarray:
        """Return the read-only downsampled, noisy public image."""

        return self._image

    @property
    def observations(self) -> tuple[ObservationRecord, ...]:
        return tuple(self._records)

    @property
    def remaining_budget(self) -> int:
        return self._budget - self._spent

    @property
    def profile(self) -> ObservationProfile:
        return self._profile

    def height_probe(self, x: int) -> ObservationRecord:
        return self._request("HEIGHT_PROBE", x=x, z=None)

    def material_probe(self, x: int, z: int) -> ObservationRecord:
        return self._request("MATERIAL_PROBE", x=x, z=z)

    def window_scan(self, x_center: int) -> ObservationRecord:
        return self._request("WINDOW_SCAN", x=x_center, z=None)

    def request_probe(self, probe: ProbeType, x: int, z: int | None = None) -> ObservationRecord:
        """Run one allowed probe. Invalid positions raise before the budget changes."""

        if probe == "HEIGHT_PROBE":
            if z is not None:
                raise ValueError("HEIGHT_PROBE does not take z")
            return self.height_probe(x)
        if probe == "MATERIAL_PROBE":
            if z is None:
                raise ValueError("MATERIAL_PROBE requires z")
            return self.material_probe(x, z)
        if probe == "WINDOW_SCAN":
            if z is not None:
                raise ValueError("WINDOW_SCAN does not take z")
            return self.window_scan(x)
        raise ValueError(f"probe {probe} is not allowed for this case")

    def _request(
        self,
        probe: ProbeType,
        *,
        x: int,
        z: int | None,
    ) -> ObservationRecord:
        if probe not in self._allowed_probes:
            raise ValueError(f"probe {probe} is not allowed for this case")
        if (
            isinstance(x, bool)
            or not isinstance(x, int | np.integer)
            or not 0 <= x < self._grid.shape[1]
        ):
            raise ValueError("probe x must be inside the grid width")
        if z is not None and (
            isinstance(z, bool)
            or not isinstance(z, int | np.integer)
            or not 0 <= z < self._grid.shape[0]
        ):
            raise ValueError("probe z must be inside the grid height")
        key = (probe, int(x), None if z is None else int(z))
        existing = self._queries.get(key)
        if existing is not None:
            return existing

        cost = PROBE_COSTS[probe]
        if cost > self.remaining_budget:
            raise ValueError("inspection budget exhausted")

        if probe == "HEIGHT_PROBE":
            value: ProbeValue = measure_height(
                self._grid, int(x), self._profile.height_sigma, self._rng
            )
            noise = f"gaussian:sigma={self._profile.height_sigma}"
            record_z = None
        elif probe == "MATERIAL_PROBE":
            block = add_label_noise(
                np.asarray([[self._grid[int(z), int(x)]]], dtype=np.uint8),
                self._profile.label_flip_probability,
                self._rng,
            )
            value = int(block[0, 0])
            noise = f"label_flip:p={self._profile.label_flip_probability}"
            record_z = int(z)
        else:
            start, end = window_column_bounds(int(x), self._grid.shape[1])
            block = add_label_noise(
                self._grid[:, start:end].copy(),
                self._profile.label_flip_probability,
                self._rng,
            )
            value = tuple(tuple(int(code) for code in row) for row in block)
            noise = f"label_flip:p={self._profile.label_flip_probability}"
            record_z = None

        record = ObservationRecord(
            request_index=len(self._records),
            probe=probe,
            x=int(x),
            z=record_z,
            value=value,
            noise=noise,
            cost=cost,
        )
        self._records.append(record)
        self._spent += cost
        self._queries[key] = record
        return record


def replay_recorded_probes(service: ObservationService, records: Sequence[object]) -> None:
    """Re-issue already charged probes so a rebuilt service restores cache and budget.

    Cost-0 publications are produced by the constructor. Replaying them would
    charge a second measurement. Charged probes are requested in file order.
    """

    if not isinstance(service, ObservationService):
        raise ValueError("observations must be an ObservationService")
    for record in records:
        probe, x, z, cost = _recorded_probe(record)
        if cost <= 0:
            continue
        service.request_probe(probe, x, z)


def _recorded_probe(record: object) -> tuple[ProbeType, int, int | None, int]:
    if isinstance(record, ObservationRecord):
        probe: object = record.probe
        x: object = record.x
        z: object = record.z
        cost: object = record.cost
    elif isinstance(record, Mapping):
        probe = record.get("probe")
        x = record.get("x")
        z = record.get("z")
        cost = record.get("cost", 0)
    else:
        raise TypeError("observation record must be an ObservationRecord or a mapping")
    if not isinstance(probe, str) or probe not in PROBE_COSTS:
        raise ValueError(f"probe {probe} is not allowed for this case")
    if isinstance(x, bool) or not isinstance(x, int | np.integer):
        raise ValueError("probe x must be an integer")
    if z is not None and (isinstance(z, bool) or not isinstance(z, int | np.integer)):
        raise ValueError("probe z must be an integer")
    if isinstance(cost, bool) or not isinstance(cost, int | np.integer) or int(cost) < 0:
        raise ValueError("probe cost must be a non-negative integer")
    return probe, int(x), None if z is None else int(z), int(cost)
