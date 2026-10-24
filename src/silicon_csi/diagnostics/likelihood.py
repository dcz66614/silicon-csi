"""Sensor-space predictions and the section 8.2 negative log likelihood.

Predictions reuse the public downsample and ``surface_z``. They are not a
second geometry engine. The image term is the categorical observation model
(correct label probability ``1 - p``, each of the other four labels ``p / 4``).
The measurement term is ``sum((m_obs - m_h)^2 / (2 sigma^2))`` over published
height probes. Missing or ``unavailable`` measurements are skipped.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from silicon_csi.cases.observation import (
    ObservationRecord,
    downsample_material_grid,
    window_column_bounds,
)
from silicon_csi.cases.schema import ObservationProfile, ProbeType
from silicon_csi.core.materials import Material, validate_material_codes
from silicon_csi.core.simulator import SimulationResult
from silicon_csi.core.state import surface_z

_HEIGHT_PROBE: ProbeType = "HEIGHT_PROBE"
_KNOWN_PROBES = frozenset({"WINDOW_SCAN", "HEIGHT_PROBE", "MATERIAL_PROBE"})
_N_WRONG_LABELS = len(Material) - 1


@dataclass(frozen=True)
class PredictedObservations:
    """Noise-free public image, column heights, and optional candidate grid.

    ``grid`` is the candidate's own simulated world. It is how a material probe
    or window scan is predicted. It is never the hidden case grid.
    """

    image: np.ndarray
    surface: np.ndarray
    grid: np.ndarray | None = None

    def __post_init__(self) -> None:
        validate_material_codes(self.image)
        if self.surface.ndim != 1 or self.surface.shape[0] == 0:
            raise ValueError("surface must be a non-empty 1-d height array")
        if self.surface.dtype.kind not in {"i", "u"}:
            raise ValueError("surface heights must be integers")
        if self.grid is None:
            return
        validate_material_codes(self.grid)
        if self.grid.shape[1] != self.surface.shape[0]:
            raise ValueError("candidate grid width must match the surface")
        grid = np.array(self.grid, dtype=np.uint8, copy=True)
        grid.setflags(write=False)
        object.__setattr__(self, "grid", grid)

    def height_at(self, x: int) -> int:
        index = _probe_x(x, self.surface.shape[0])
        return int(self.surface[index])


@dataclass(frozen=True)
class Likelihood:
    """Image and measurement negative log terms, plus ``-log prior`` when given."""

    image: float
    measurement: float
    log_prior: float | None = None

    @property
    def negative_log_likelihood(self) -> float:
        """L_img + L_meas, without the prior."""

        return self.image + self.measurement

    @property
    def log_likelihood(self) -> float:
        return -self.negative_log_likelihood

    @property
    def loss(self) -> float:
        """Section 8.2 loss: L_img + L_meas - log Prior."""

        if self.log_prior is None:
            raise ValueError("prior is required to form the section 8.2 loss")
        return self.negative_log_likelihood - self.log_prior


def predict_expected(
    result: SimulationResult,
    profile: ObservationProfile,
) -> PredictedObservations:
    """Turn one authoritative simulation into the public sensor representation."""

    if not isinstance(result, SimulationResult):
        raise ValueError("result must be a SimulationResult")
    if not isinstance(profile, ObservationProfile):
        raise ValueError("profile must be an ObservationProfile")

    image = downsample_material_grid(result.final_grid, profile.image_shape)
    image.setflags(write=False)
    surface = np.array(surface_z(result.final_grid), dtype=np.int64, copy=True)
    surface.setflags(write=False)
    return PredictedObservations(image=image, surface=surface, grid=result.final_grid)


def negative_log_likelihood(
    predicted: PredictedObservations,
    image: np.ndarray,
    records: Sequence[ObservationRecord | Mapping[str, Any]],
    profile: ObservationProfile,
    *,
    prior: float | None = None,
) -> Likelihood:
    """Score public observations under ``predicted`` and the case noise model."""

    if not isinstance(predicted, PredictedObservations):
        raise ValueError("predicted must be a PredictedObservations")
    if not isinstance(profile, ObservationProfile):
        raise ValueError("profile must be an ObservationProfile")

    log_prior = None if prior is None else _log_prior(prior)
    return Likelihood(
        image=_image_nll(predicted.image, image, profile),
        measurement=_measurement_nll(predicted, records, profile),
        log_prior=log_prior,
    )


def _image_nll(
    predicted: np.ndarray,
    observed: np.ndarray,
    profile: ObservationProfile,
) -> float:
    if not isinstance(observed, np.ndarray):
        observed = np.asarray(observed)
    validate_material_codes(observed)
    if observed.shape != predicted.shape:
        raise ValueError(
            f"observed image shape {observed.shape} does not match "
            f"prediction shape {predicted.shape}"
        )
    if observed.shape != profile.image_shape:
        raise ValueError("observed image shape does not match the observation profile")

    p_flip = profile.label_flip_probability
    p_correct = 1.0 - p_flip
    p_wrong = p_flip / _N_WRONG_LABELS
    log_correct = math.log(p_correct) if p_correct > 0.0 else -math.inf
    log_wrong = math.log(p_wrong) if p_wrong > 0.0 else -math.inf
    log_probs = np.where(observed == predicted, log_correct, log_wrong)
    return float(-np.sum(log_probs, dtype=np.float64))


def _measurement_nll(
    predicted: PredictedObservations,
    records: Sequence[ObservationRecord | Mapping[str, Any]],
    profile: ObservationProfile,
) -> float:
    sigma = profile.height_sigma
    denominator = 2.0 * sigma * sigma
    total = 0.0
    for x, value in _height_records(records):
        if _is_missing(value) or x is None:
            continue
        observed = _height_value(value)
        delta = float(observed - predicted.height_at(x))
        total += (delta * delta) / denominator
    return total + _extra_probe_nll(predicted, records, profile)


def _extra_probe_nll(
    predicted: PredictedObservations,
    records: Sequence[ObservationRecord | Mapping[str, Any]],
    profile: ObservationProfile,
) -> float:
    """Categorical term for material probes and window scans.

    Height probes stay on the quadratic measurement term. A prediction with no
    candidate grid leaves these probes unscored, which keeps a height-only
    record at the section 8.2 measurement.
    """

    if predicted.grid is None:
        return 0.0
    total = 0.0
    grid = predicted.grid
    height, width = grid.shape
    flip = profile.label_flip_probability
    for record in records:
        probe, x, z, value = _probe_fields(record)
        if probe == "MATERIAL_PROBE":
            if z is None or x is None or _is_missing(value):
                continue
            _require_coordinate(x, width, "material probe x")
            _require_coordinate(z, height, "material probe z")
            observed = np.asarray([[_material_code(value)]], dtype=np.uint8)
            expected = grid[z : z + 1, x : x + 1]
            total += _label_nll(observed, expected, flip)
        elif probe == "WINDOW_SCAN":
            if x is None or _is_missing(value):
                continue
            _require_coordinate(x, width, "window scan x")
            start, end = window_column_bounds(x, width)
            total += _label_nll(_window_array(value), grid[:, start:end], flip)
    return total


def _label_nll(observed: np.ndarray, expected: np.ndarray, flip_probability: float) -> float:
    if observed.shape != expected.shape:
        raise ValueError("observed probe shape does not match the candidate prediction")
    validate_material_codes(observed)
    p_correct = 1.0 - flip_probability
    p_wrong = flip_probability / _N_WRONG_LABELS
    log_correct = math.log(p_correct) if p_correct > 0.0 else -math.inf
    log_wrong = math.log(p_wrong) if p_wrong > 0.0 else -math.inf
    match = observed == expected
    n_match = int(np.count_nonzero(match))
    n_miss = int(match.size - n_match)
    return -n_match * log_correct - n_miss * log_wrong


def _probe_fields(
    record: ObservationRecord | Mapping[str, Any],
) -> tuple[str, int | None, int | None, Any]:
    probe, x, value = _record_parts(record)
    if isinstance(record, ObservationRecord):
        z: object = record.z
    else:
        z = record.get("z")
    if z is not None:
        z = _probe_x(z, None)
    return probe, x, z, value


def _window_array(value: object) -> np.ndarray:
    if isinstance(value, bool | int | np.integer | str):
        raise ValueError("window scan value must be a 2-d material grid")
    array = np.asarray(value, dtype=np.uint8)
    if array.ndim != 2 or array.size == 0:
        raise ValueError("window scan value must be a 2-d material grid")
    return array


def _material_code(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int | np.integer):
        raise ValueError("material probe value must be a material code")
    return int(value)


def _require_coordinate(value: int, limit: int, label: str) -> None:
    if value < 0 or value >= limit:
        raise ValueError(f"{label} must be inside the candidate grid")


def _height_records(
    records: Sequence[ObservationRecord | Mapping[str, Any]],
) -> list[tuple[int | None, Any]]:
    parsed: list[tuple[int | None, Any]] = []
    for record in records:
        probe, x, value = _record_parts(record)
        if probe != _HEIGHT_PROBE:
            continue
        parsed.append((x, value))
    return parsed


def _record_parts(
    record: ObservationRecord | Mapping[str, Any],
) -> tuple[str, int | None, Any]:
    if isinstance(record, ObservationRecord):
        probe: object = record.probe
        x: object = record.x
        value: Any = record.value
    elif isinstance(record, Mapping):
        if "probe" not in record:
            raise ValueError("observation record is missing probe")
        probe = record["probe"]
        x = record.get("x")
        value = record.get("value")
    else:
        raise TypeError("observation record must be an ObservationRecord or a mapping")

    if not isinstance(probe, str) or probe not in _KNOWN_PROBES:
        raise ValueError(f"unsupported observation probe: {probe!r}")
    if x is not None:
        x = _probe_x(x, None)
    return probe, x, value


def _is_missing(value: object) -> bool:
    if value is None:
        return True
    return isinstance(value, str) and value.strip().casefold() == "unavailable"


def _height_value(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int | np.integer):
        raise ValueError("height measurement must be an integer or unavailable")
    return int(value)


def _probe_x(value: object, width: int | None) -> int:
    if isinstance(value, bool) or not isinstance(value, int | np.integer):
        raise ValueError("height probe x must be an integer")
    index = int(value)
    if index < 0 or (width is not None and index >= width):
        raise ValueError("height probe x must be inside the grid width")
    return index


def _log_prior(prior: float) -> float:
    if isinstance(prior, bool) or not isinstance(prior, float | int) or not 0.0 < prior <= 1.0:
        raise ValueError("prior must be in (0, 1]")
    return math.log(float(prior))
