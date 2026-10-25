"""T18: bootstrap intervals use B=1000 and seed 20261023."""

from __future__ import annotations

import numpy as np
import pytest
from scipy.stats import binomtest

from silicon_csi.evaluation.confidence import (
    BOOTSTRAP_DRAWS,
    BOOTSTRAP_SEED,
    binomial_ci,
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


def test_binomial_intervals_match_wilson_and_clopper_pearson() -> None:
    interval = binomial_ci(84, 100)
    wilson = binomtest(84, 100).proportion_ci(confidence_level=0.95, method="wilson")
    exact = binomtest(84, 100).proportion_ci(confidence_level=0.95, method="exact")
    assert interval["wilson"]["low"] == pytest.approx(wilson.low)
    assert interval["wilson"]["high"] == pytest.approx(wilson.high)
    assert interval["clopper_pearson"]["low"] == pytest.approx(exact.low)
    assert interval["clopper_pearson"]["high"] == pytest.approx(exact.high)
    assert interval["wilson"]["low"] <= 0.84 <= interval["wilson"]["high"]
    assert interval["clopper_pearson"]["low"] <= 0.84 <= interval["clopper_pearson"]["high"]
    assert interval["confidence"] == 0.95


def test_all_successes_are_not_a_point_interval_at_one() -> None:
    interval = binomial_ci(100, 100)
    assert interval["wilson"]["high"] == pytest.approx(1.0)
    assert interval["clopper_pearson"]["high"] == pytest.approx(1.0)
    assert interval["wilson"]["low"] < 1.0
    assert interval["clopper_pearson"]["low"] < 1.0
    assert interval["wilson"]["low"] == pytest.approx(interval["clopper_pearson"]["low"], abs=0.01)

    none = binomial_ci(0, 20)
    assert none["wilson"]["low"] == pytest.approx(0.0)
    assert none["clopper_pearson"]["low"] == pytest.approx(0.0)
    assert none["wilson"]["high"] > 0.0
    assert none["clopper_pearson"]["high"] > 0.0


def test_empty_binomial_sample_has_no_interval() -> None:
    empty = binomial_ci(0, 0)
    assert empty["wilson"]["low"] is None
    assert empty["wilson"]["high"] is None
    assert empty["clopper_pearson"]["low"] is None
    assert empty["clopper_pearson"]["high"] is None


def test_binomial_ci_rejects_bad_counts() -> None:
    with pytest.raises(ValueError):
        binomial_ci(True, 1)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        binomial_ci(-1, 10)
    with pytest.raises(ValueError):
        binomial_ci(3, 2)
    with pytest.raises(ValueError):
        binomial_ci(1, 0)
    wider = binomial_ci(50, 100, confidence=0.99)
    narrower = binomial_ci(50, 100, confidence=0.9)
    assert wider["wilson"]["low"] < narrower["wilson"]["low"]
    assert wider["clopper_pearson"]["low"] < narrower["clopper_pearson"]["low"]


def test_brier_and_ece_on_a_hand_built_sample() -> None:
    perfect_confidence = [1.0, 1.0, 0.0, 0.0]
    perfect_outcome = [1.0, 1.0, 0.0, 0.0]
    assert brier_score(perfect_confidence, perfect_outcome) == 0.0
    assert expected_calibration_error(perfect_confidence, perfect_outcome) == 0.0

    confidence = [0.9, 0.9]
    outcome = [1.0, 0.0]
    assert brier_score(confidence, outcome) == pytest.approx(0.41)
    assert expected_calibration_error(confidence, outcome) == pytest.approx(0.4)
