"""Next-probe ranking by weighted prediction disagreement divided by cost.

The score is the section 8.4 MVP heuristic. It is not exact expected
information gain. Height probes use the weighted variance of predicted column
heights. A material cell uses ``1 - sum p_c^2`` under the candidate weights.
A window scan sums that quantity over the cells in its width-16 window.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import numpy as np

from silicon_csi.cases.observation import PROBE_COSTS, ObservationRecord, window_column_bounds
from silicon_csi.cases.schema import ProbeType
from silicon_csi.core.materials import Material
from silicon_csi.diagnostics.likelihood import PredictedObservations

PROBE_SELECTION = (
    "heuristic: weighted_prediction_disagreement / cost; not exact expected information gain"
)
_PROBE_ORDER = {"HEIGHT_PROBE": 0, "MATERIAL_PROBE": 1, "WINDOW_SCAN": 2}


@dataclass(frozen=True)
class ProbeQuery:
    """One affordable probe the ranker can recommend."""

    probe: ProbeType
    x: int
    z: int | None

    @property
    def cost(self) -> int:
        return PROBE_COSTS[self.probe]

    @property
    def key(self) -> tuple[str, int, int | None]:
        return (self.probe, self.x, self.z)


@dataclass(frozen=True)
class ProbeScore:
    """One ranked probe. ``score`` is disagreement / cost, and it is a heuristic."""

    query: ProbeQuery
    weighted_prediction_disagreement: float
    score: float
    score_kind: str = "heuristic"
    note: str = PROBE_SELECTION

    def __post_init__(self) -> None:
        if self.score_kind != "heuristic":
            raise ValueError("probe score must be marked as a heuristic")
        if self.note != PROBE_SELECTION:
            raise ValueError("probe score note must name the disagreement/cost heuristic")
        if self.query.cost <= 0:
            raise ValueError("probe cost must be positive")
        expected = self.weighted_prediction_disagreement / self.query.cost
        if abs(self.score - expected) > 1e-9:
            raise ValueError("score must equal weighted_prediction_disagreement / cost")


def recorded_query_keys(records: Sequence[object]) -> set[tuple[str, int, int | None]]:
    """Return probes already present in the public history."""

    keys: set[tuple[str, int, int | None]] = set()
    for record in records:
        key = _record_key(record)
        if key is not None:
            keys.add(key)
    return keys


def prediction_disagreement(
    predictions: Sequence[PredictedObservations],
    weights: Sequence[float],
    probe: ProbeType,
    x: int,
    z: int | None = None,
) -> float:
    """Return the weighted prediction disagreement of one probe."""

    height_var, cells, width, height = _disagreement_maps(predictions, weights)
    return _disagreement_at(height_var, cells, width, height, probe, x, z)


def select_probe(
    predictions: Sequence[PredictedObservations],
    weights: Sequence[float],
    *,
    width: int,
    height: int,
    allowed_probes: Sequence[ProbeType],
    remaining_budget: int | None = None,
    queried: Sequence[tuple[str, int, int | None]] = (),
) -> ProbeScore | None:
    """Pick the highest disagreement/cost probe that fits the remaining budget.

    Already answered queries are skipped. A probe whose catalog cost is above
    ``remaining_budget`` is skipped. ``None`` means nothing legal remains.
    """

    if width <= 0 or height <= 0:
        raise ValueError("grid dimensions must be positive")
    height_var, cells, pred_width, pred_height = _disagreement_maps(predictions, weights)
    if pred_width != width or (cells is not None and pred_height != height):
        raise ValueError("predictions do not match the public grid")

    allowed = tuple(allowed_probes)
    seen = set(queried)
    best: ProbeScore | None = None
    for probe in allowed:
        if probe not in PROBE_COSTS:
            raise ValueError(f"probe {probe} is not allowed for this case")
        cost = PROBE_COSTS[probe]
        if remaining_budget is not None and cost > remaining_budget:
            continue
        if probe == "HEIGHT_PROBE":
            for x in range(width):
                best = _consider(best, probe, x, None, float(height_var[x]), cost, seen)
        elif probe == "MATERIAL_PROBE" and cells is not None:
            for z in range(height):
                for x in range(width):
                    best = _consider(best, probe, x, z, float(cells[z, x]), cost, seen)
        elif probe == "WINDOW_SCAN" and cells is not None:
            for x in range(width):
                start, end = window_column_bounds(x, width)
                disagreement = float(cells[:, start:end].sum())
                best = _consider(best, probe, x, None, disagreement, cost, seen)
    return best


def _consider(
    best: ProbeScore | None,
    probe: ProbeType,
    x: int,
    z: int | None,
    disagreement: float,
    cost: int,
    seen: set[tuple[str, int, int | None]],
) -> ProbeScore | None:
    key = (probe, x, z)
    if key in seen:
        return best
    candidate = ProbeScore(
        query=ProbeQuery(probe=probe, x=x, z=z),
        weighted_prediction_disagreement=float(disagreement),
        score=float(disagreement) / cost,
    )
    if best is None or _rank_key(candidate) < _rank_key(best):
        return candidate
    return best


def _rank_key(item: ProbeScore) -> tuple[float, int, int, int, int]:
    z = -1 if item.query.z is None else item.query.z
    return (
        -item.score,
        item.query.cost,
        _PROBE_ORDER[item.query.probe],
        item.query.x,
        z,
    )


def _disagreement_at(
    height_var: np.ndarray,
    cells: np.ndarray | None,
    width: int,
    height: int,
    probe: ProbeType,
    x: int,
    z: int | None,
) -> float:
    if x < 0 or x >= width:
        raise ValueError("probe x must be inside the grid width")
    if probe == "HEIGHT_PROBE":
        return float(height_var[x])
    if cells is None:
        raise ValueError("candidate grids are required to score this probe")
    if probe == "MATERIAL_PROBE":
        if z is None or z < 0 or z >= height:
            raise ValueError("probe z must be inside the grid height")
        return float(cells[z, x])
    if probe == "WINDOW_SCAN":
        start, end = window_column_bounds(x, width)
        return float(cells[:, start:end].sum())
    raise ValueError(f"probe {probe} is not allowed for this case")


def _disagreement_maps(
    predictions: Sequence[PredictedObservations],
    weights: Sequence[float],
) -> tuple[np.ndarray, np.ndarray | None, int, int]:
    if not predictions:
        raise ValueError("predictions must not be empty")
    if any(not isinstance(item, PredictedObservations) for item in predictions):
        raise ValueError("predictions must be PredictedObservations")
    weight = _normalise(weights, len(predictions))
    surfaces = [_surface(item) for item in predictions]
    width = int(surfaces[0].shape[0])
    if any(surface.shape[0] != width for surface in surfaces):
        raise ValueError("predictions must share one grid width")
    stacked = np.stack(surfaces).astype(np.float64)
    mean = weight @ stacked
    height_var = weight @ (stacked - mean) ** 2
    agreed_heights = np.all(stacked == stacked[0], axis=0)
    height_var = np.where(agreed_heights, 0.0, height_var)

    grids = [item.grid for item in predictions]
    if all(grid is None for grid in grids):
        return height_var, None, width, 0
    if any(grid is None for grid in grids):
        raise ValueError("every candidate needs a grid to score material probes")
    present = [grid for grid in grids if grid is not None]
    grid_height = int(present[0].shape[0])
    if any(grid.shape != (grid_height, width) for grid in present):
        raise ValueError("candidate grids must share the public shape")
    return height_var, _cell_disagreement(np.stack(present), weight), width, grid_height


def _surface(prediction: PredictedObservations) -> np.ndarray:
    return np.asarray(prediction.surface, dtype=np.int64)


def _cell_disagreement(grids: np.ndarray, weight: np.ndarray) -> np.ndarray:
    n_hypotheses, height, width = grids.shape
    agreed = np.all(grids == grids[0], axis=0)
    probabilities = np.zeros((len(Material), height, width), dtype=np.float64)
    for index in range(n_hypotheses):
        grid = grids[index]
        mass = float(weight[index])
        for code in range(len(Material)):
            probabilities[code][grid == code] += mass
    disagreement = 1.0 - np.sum(probabilities * probabilities, axis=0)
    disagreement = np.maximum(disagreement, 0.0)
    disagreement[agreed] = 0.0
    return disagreement


def _normalise(weights: Sequence[float], count: int) -> np.ndarray:
    if len(weights) != count:
        raise ValueError("each prediction needs one weight")
    array = np.asarray(list(weights), dtype=np.float64)
    if array.ndim != 1 or not np.all(np.isfinite(array)) or np.any(array < 0.0):
        raise ValueError("weights must be finite and non-negative")
    total = float(array.sum())
    if total <= 0.0:
        raise ValueError("weights must sum to a positive number")
    return array / total


def _record_key(record: object) -> tuple[str, int, int | None] | None:
    if isinstance(record, ObservationRecord):
        probe: object = record.probe
        x: object = record.x
        z: object = record.z
    elif isinstance(record, Mapping):
        probe = record.get("probe")
        x = record.get("x")
        z = record.get("z")
    else:
        return None
    if not isinstance(probe, str) or probe not in PROBE_COSTS:
        return None
    if isinstance(x, bool) or not isinstance(x, int | np.integer):
        return None
    if z is not None and (isinstance(z, bool) or not isinstance(z, int | np.integer)):
        return None
    return (probe, int(x), None if z is None else int(z))
