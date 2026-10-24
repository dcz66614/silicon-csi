"""T16: disagreement/cost probe selection, budget, cache, and measurement CSV."""

from __future__ import annotations

import csv
from pathlib import Path

import numpy as np
import pytest

from silicon_csi.cases.observation import ObservationRecord, ObservationService
from silicon_csi.cases.schema import ObservationProfile, ProbeType
from silicon_csi.cases.storage import MEASUREMENT_COLUMNS, write_measurements_csv
from silicon_csi.core.random import create_rng_streams
from silicon_csi.diagnostics.inspection import (
    PROBE_SELECTION,
    prediction_disagreement,
    select_probe,
)
from silicon_csi.diagnostics.likelihood import PredictedObservations

ALLOWED: tuple[ProbeType, ...] = ("WINDOW_SCAN", "HEIGHT_PROBE", "MATERIAL_PROBE")
_PROBE_ORDER = {"HEIGHT_PROBE": 0, "MATERIAL_PROBE": 1, "WINDOW_SCAN": 2}


def _prediction(surface: list[int], grid: list[list[int]]) -> PredictedObservations:
    return PredictedObservations(
        image=np.zeros((1, 1), dtype=np.uint8),
        surface=np.asarray(surface, dtype=np.int64),
        grid=np.asarray(grid, dtype=np.uint8),
    )


def _worlds() -> tuple[PredictedObservations, PredictedObservations]:
    # One cell differs, and column x=2 differs in height by 10.
    shared = [[0, 0, 0, 0], [1, 1, 1, 1]]
    other = [[0, 1, 0, 0], [1, 1, 1, 1]]
    return (
        _prediction([0, 0, 0, 0], shared),
        _prediction([0, 0, 10, 0], other),
    )


def _all_scores(
    predictions: tuple[PredictedObservations, ...],
    weights: list[float],
    *,
    remaining_budget: int | None,
    queried: set[tuple[str, int, int | None]],
) -> list[tuple[float, int, int, int, int, ProbeType, int, int | None]]:
    grid = predictions[0].grid
    assert grid is not None
    height, width = grid.shape
    rows = []
    for probe in ALLOWED:
        cost = 2 if probe == "WINDOW_SCAN" else 1
        if remaining_budget is not None and cost > remaining_budget:
            continue
        positions: list[tuple[int, int | None]]
        if probe == "MATERIAL_PROBE":
            positions = [(x, z) for z in range(height) for x in range(width)]
        else:
            positions = [(x, None) for x in range(width)]
        for x, z in positions:
            if (probe, x, z) in queried:
                continue
            disagreement = prediction_disagreement(predictions, weights, probe, x, z)
            score = disagreement / cost
            rows.append(
                (
                    -score,
                    cost,
                    _PROBE_ORDER[probe],
                    x,
                    -1 if z is None else z,
                    probe,
                    x,
                    z,
                )
            )
    return rows


class TestProbeSelection:
    def test_weighted_height_disagreement_beats_a_single_cell(self) -> None:
        predictions = _worlds()
        weights = [0.25, 0.75]
        chosen = select_probe(
            predictions,
            weights,
            width=4,
            height=2,
            allowed_probes=ALLOWED,
            remaining_budget=8,
        )

        assert chosen is not None
        assert chosen.query.probe == "HEIGHT_PROBE"
        assert chosen.query.x == 2
        assert chosen.query.z is None
        # mean = 0.25*0 + 0.75*10 = 7.5; variance = 0.25*7.5**2 + 0.75*2.5**2
        assert chosen.weighted_prediction_disagreement == pytest.approx(18.75)
        assert chosen.score == pytest.approx(18.75)
        assert chosen.score_kind == "heuristic"
        assert chosen.note == PROBE_SELECTION
        assert "not exact expected information gain" in chosen.note

        ranked = _all_scores(predictions, weights, remaining_budget=8, queried=set())
        best = min(ranked)
        assert (chosen.query.probe, chosen.query.x, chosen.query.z) == (best[5], best[6], best[7])

    def test_one_disagreeing_cell_prefers_the_material_probe(self) -> None:
        calm = _prediction([3, 3, 3, 3], [[0, 0, 0, 0], [1, 1, 1, 1]])
        moved = _prediction([3, 3, 3, 3], [[0, 1, 0, 0], [1, 1, 1, 1]])
        chosen = select_probe(
            (calm, moved),
            [0.5, 0.5],
            width=4,
            height=2,
            allowed_probes=ALLOWED,
            remaining_budget=8,
        )

        assert chosen is not None
        assert (chosen.query.probe, chosen.query.x, chosen.query.z) == ("MATERIAL_PROBE", 1, 0)
        assert chosen.weighted_prediction_disagreement == pytest.approx(0.5)
        assert chosen.score == pytest.approx(0.5)

    def test_a_fully_disagreeing_window_beats_one_cell(self) -> None:
        calm = _prediction([1, 1, 1, 1], [[0, 0, 0, 0], [0, 0, 0, 0]])
        moved = _prediction([1, 1, 1, 1], [[1, 1, 1, 1], [1, 1, 1, 1]])
        chosen = select_probe(
            (calm, moved),
            [0.5, 0.5],
            width=4,
            height=2,
            allowed_probes=ALLOWED,
            remaining_budget=8,
        )

        assert chosen is not None
        assert chosen.query.probe == "WINDOW_SCAN"
        assert chosen.query.x == 0
        assert chosen.score == pytest.approx((8 * 0.5) / 2)

    def test_budget_skips_a_window_that_would_overspend(self) -> None:
        calm = _prediction([1, 1, 1, 1], [[0, 0, 0, 0], [0, 0, 0, 0]])
        moved = _prediction([1, 1, 1, 1], [[1, 1, 1, 1], [1, 1, 1, 1]])
        chosen = select_probe(
            (calm, moved),
            [0.5, 0.5],
            width=4,
            height=2,
            allowed_probes=ALLOWED,
            remaining_budget=1,
        )

        assert chosen is not None
        assert chosen.query.cost <= 1
        assert chosen.query.probe == "MATERIAL_PROBE"
        assert (chosen.query.x, chosen.query.z) == (0, 0)

    def test_an_already_answered_probe_is_not_chosen_again(self) -> None:
        predictions = _worlds()
        chosen = select_probe(
            predictions,
            [0.5, 0.5],
            width=4,
            height=2,
            allowed_probes=ALLOWED,
            remaining_budget=8,
            queried=(("HEIGHT_PROBE", 2, None),),
        )

        assert chosen is not None
        assert chosen.query.key != ("HEIGHT_PROBE", 2, None)
        assert chosen.query.probe == "MATERIAL_PROBE"

    def test_equal_scores_pick_the_lower_column(self) -> None:
        left = _prediction([0, 0, 0, 0], [[0, 0, 0, 0], [1, 1, 1, 1]])
        right = _prediction([2, 0, 0, 2], [[0, 0, 0, 0], [1, 1, 1, 1]])
        chosen = select_probe(
            (left, right),
            [0.5, 0.5],
            width=4,
            height=2,
            allowed_probes=("HEIGHT_PROBE",),
            remaining_budget=8,
        )

        assert chosen is not None
        assert chosen.query.x == 0
        assert chosen.weighted_prediction_disagreement == pytest.approx(1.0)


def _service(budget: int = 8) -> ObservationService:
    grid = np.zeros((4, 4), dtype=np.uint8)
    grid[2:, :] = 1
    profile = ObservationProfile(
        image_shape=(2, 2),
        label_flip_probability=0.0,
        height_sigma=1.0,
        public_height_probe_x=(0, 1),
    )
    return ObservationService(
        grid,
        profile,
        budget,
        ALLOWED,
        create_rng_streams(7).observation,
    )


class TestObservationBudget:
    def test_invalid_positions_are_free(self) -> None:
        service = _service(budget=2)
        before = service.remaining_budget
        count = len(service.observations)
        with pytest.raises(ValueError, match="grid width"):
            service.request_probe("HEIGHT_PROBE", 99)
        with pytest.raises(ValueError, match="grid height"):
            service.request_probe("MATERIAL_PROBE", 0, 99)
        with pytest.raises(ValueError, match="grid width"):
            service.height_probe(-1)
        assert service.remaining_budget == before
        assert len(service.observations) == count

    def test_repeated_query_is_cached_and_not_charged_again(self) -> None:
        service = _service(budget=2)
        first = service.request_probe("MATERIAL_PROBE", 1, 2)
        remaining = service.remaining_budget
        second = service.request_probe("MATERIAL_PROBE", 1, 2)

        assert second == first
        assert second.value == first.value
        assert service.remaining_budget == remaining
        assert service.remaining_budget == 1
        assert len(service.observations) == 3

    def test_budget_refuses_the_next_probe_without_charging(self) -> None:
        service = _service(budget=1)
        service.height_probe(3)
        assert service.remaining_budget == 0
        with pytest.raises(ValueError, match="budget"):
            service.height_probe(2)
        assert service.remaining_budget == 0
        assert sum(record.cost for record in service.observations) == 1


class TestMeasurementCsv:
    def test_columns_and_empty_z(self, tmp_path: Path) -> None:
        records = (
            ObservationRecord(
                request_index=0,
                probe="HEIGHT_PROBE",
                x=16,
                z=None,
                value=0,
                noise="gaussian:sigma=1.0",
                cost=0,
            ),
            ObservationRecord(
                request_index=1,
                probe="MATERIAL_PROBE",
                x=3,
                z=10,
                value=2,
                noise="label_flip:p=0.02",
                cost=1,
            ),
            ObservationRecord(
                request_index=2,
                probe="WINDOW_SCAN",
                x=8,
                z=None,
                value=((0, 1), (1, 0)),
                noise="label_flip:p=0.02",
                cost=2,
            ),
        )
        path = write_measurements_csv(records, tmp_path / "measurements.csv")
        with path.open(encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            assert reader.fieldnames == list(MEASUREMENT_COLUMNS)
            rows = list(reader)

        assert rows[0]["z"] == ""
        assert rows[0]["value"] == "0"
        assert rows[0]["unit"] == "cell"
        assert rows[0]["probe_type"] == "HEIGHT_PROBE"
        assert rows[0]["probe_cost"] == "0"
        assert rows[0]["x"] == "16"
        assert rows[0]["query_id"] == "0"
        assert rows[0]["noise_model"] == "gaussian:sigma=1.0"
        assert rows[1]["z"] == "10"
        assert rows[1]["unit"] == "material_code"
        assert rows[1]["probe_type"] == "MATERIAL_PROBE"
        assert rows[2]["z"] == ""
        assert rows[2]["probe_type"] == "WINDOW_SCAN"
        assert "None" not in path.read_text(encoding="utf-8")
