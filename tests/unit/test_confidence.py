"""T18: bootstrap intervals use B=1000 and seed 20261023."""

from __future__ import annotations

import numpy as np
import pytest

from silicon_csi.evaluation.confidence import (
    BOOTSTRAP_DRAWS,
    BOOTSTRAP_SEED,
    brier_score,
    expected_calibration_error,
    mean_ci,
    paired_difference_ci,
)


def test_bootstrap_interval_matches_the_spec_seed() -> None:
    values = np.array([0.0, 1.0, 0.0, 0.0, 1.0])
    first = mean_ci(values)
    second = mean_ci(values)
    assert first == second
    assert first["B"] == BOOTSTRAP_DRAWS == 1000
    assert first["seed"] == BOOTSTRAP_SEED == 20261023
    assert first["n"] == 5
    assert first["sufficient"] is True
    assert first["low"] <= first["mean"] <= first["high"]

    rng = np.random.default_rng(BOOTSTRAP_SEED)
    indices = rng.integers(0, values.size, size=(BOOTSTRAP_DRAWS, values.size))
    means = values[indices].mean(axis=1)
    low, high = np.quantile(means, [0.025, 0.975])
    assert first["low"] == pytest.approx(float(low))
    assert first["high"] == pytest.approx(float(high))
    assert first["mean"] == pytest.approx(float(values.mean()))

    varied = np.linspace(0.0, 1.0, 17)
    spec = mean_ci(varied)
    other = mean_ci(varied, seed=1)
    assert spec != other
    assert other == mean_ci(varied, seed=1)


def test_bootstrap_skips_intervals_for_fewer_than_two_cases() -> None:
    single = mean_ci([1.0])
    assert single["mean"] == 1.0
    assert single["low"] is None
    assert single["high"] is None
    assert single["sufficient"] is False

    empty = mean_ci([])
    assert empty["mean"] is None
    assert empty["n"] == 0
    assert empty["sufficient"] is False


def test_paired_difference_uses_one_resample() -> None:
    left = [1.0, 0.0, 1.0, 0.0]
    right = [0.0, 0.0, 1.0, 1.0]
    first = paired_difference_ci(left, right)
    assert first == paired_difference_ci(left, right)
    assert first["seed"] == BOOTSTRAP_SEED
    assert first["mean"] == pytest.approx(0.0)
    assert first["low"] <= first["mean"] <= first["high"]

    difference = np.array(left) - np.array(right)
    rng = np.random.default_rng(BOOTSTRAP_SEED)
    indices = rng.integers(0, difference.size, size=(BOOTSTRAP_DRAWS, difference.size))
    low, high = np.quantile(difference[indices].mean(axis=1), [0.025, 0.975])
    assert first["low"] == pytest.approx(float(low))
    assert first["high"] == pytest.approx(float(high))


def test_brier_and_ece_on_a_hand_built_sample() -> None:
    perfect_confidence = [1.0, 1.0, 0.0, 0.0]
    perfect_outcome = [1.0, 1.0, 0.0, 0.0]
    assert brier_score(perfect_confidence, perfect_outcome) == 0.0
    assert expected_calibration_error(perfect_confidence, perfect_outcome) == 0.0

    confidence = [0.9, 0.9]
    outcome = [1.0, 0.0]
    assert brier_score(confidence, outcome) == pytest.approx(0.41)
    assert expected_calibration_error(confidence, outcome) == pytest.approx(0.4)
