"""Case-level bootstrap intervals, top-label Brier score, and ECE.

Bootstrap draws are cases, not pixels. The default is B=1000 and
seed=20261023. Paired comparisons reuse one resample for every method.
A group smaller than two cases does not get an interval.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import numpy as np

BOOTSTRAP_DRAWS = 1000
BOOTSTRAP_SEED = 20261023
CI_LOW = 0.025
CI_HIGH = 0.975
MIN_CASES_FOR_INTERVAL = 2
ECE_BINS = 10


def mean_ci(
    values: Sequence[float],
    *,
    draws: int = BOOTSTRAP_DRAWS,
    seed: int = BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """Percentile interval of the sample mean. The resample unit is one case."""

    sample = _sample(values)
    n = int(sample.size)
    point = None if n == 0 else float(sample.mean())
    interval = _interval(sample, draws=draws, seed=seed)
    return {
        "mean": point,
        "low": interval["low"],
        "high": interval["high"],
        "n": n,
        "sufficient": interval["sufficient"],
        "B": draws,
        "seed": seed,
    }


def paired_difference_ci(
    left: Sequence[float],
    right: Sequence[float],
    *,
    draws: int = BOOTSTRAP_DRAWS,
    seed: int = BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """Percentile interval of mean(left - right) on shared case indices."""

    left_sample = _sample(left)
    right_sample = _sample(right)
    if left_sample.shape != right_sample.shape:
        raise ValueError("paired samples must contain the same cases")
    difference = left_sample - right_sample
    n = int(difference.size)
    point = None if n == 0 else float(difference.mean())
    interval = _interval(difference, draws=draws, seed=seed)
    return {
        "mean": point,
        "low": interval["low"],
        "high": interval["high"],
        "n": n,
        "sufficient": interval["sufficient"],
        "B": draws,
        "seed": seed,
    }


def brier_score(confidence: Sequence[float], outcome: Sequence[float]) -> float:
    """Mean squared error of a top-label confidence against a 0/1 outcome."""

    conf, y = _confidence_pair(confidence, outcome)
    return float(np.mean((conf - y) ** 2))


def expected_calibration_error(
    confidence: Sequence[float],
    outcome: Sequence[float],
    *,
    n_bins: int = ECE_BINS,
) -> float:
    """Equal-width ECE. The last bin includes confidence 1."""

    conf, y = _confidence_pair(confidence, outcome)
    if isinstance(n_bins, bool) or not isinstance(n_bins, int) or n_bins < 1:
        raise ValueError("n_bins must be a positive integer")

    edges = np.linspace(0.0, 1.0, n_bins + 1)
    total = 0.0
    n = int(conf.size)
    for index in range(n_bins):
        lower = float(edges[index])
        upper = float(edges[index + 1])
        if index == n_bins - 1:
            mask = (conf >= lower) & (conf <= upper)
        else:
            mask = (conf >= lower) & (conf < upper)
        count = int(np.count_nonzero(mask))
        if count == 0:
            continue
        bin_accuracy = float(y[mask].mean())
        bin_confidence = float(conf[mask].mean())
        total += (count / n) * abs(bin_accuracy - bin_confidence)
    return float(total)


def _interval(sample: np.ndarray, *, draws: int, seed: int) -> dict[str, Any]:
    _check_draws(draws, seed)
    n = int(sample.size)
    if n < MIN_CASES_FOR_INTERVAL:
        return {"low": None, "high": None, "sufficient": False}
    rng = np.random.default_rng(seed)
    indices = rng.integers(0, n, size=(draws, n))
    means = sample[indices].mean(axis=1)
    low, high = np.quantile(means, [CI_LOW, CI_HIGH])
    return {"low": float(low), "high": float(high), "sufficient": True}


def _sample(values: Sequence[float]) -> np.ndarray:
    sample = np.asarray(list(values), dtype=np.float64)
    if sample.ndim != 1:
        raise ValueError("bootstrap values must be one case per entry")
    if sample.size and not np.all(np.isfinite(sample)):
        raise ValueError("bootstrap values must be finite")
    return sample


def _confidence_pair(
    confidence: Sequence[float],
    outcome: Sequence[float],
) -> tuple[np.ndarray, np.ndarray]:
    conf = np.asarray(list(confidence), dtype=np.float64)
    y = np.asarray(list(outcome), dtype=np.float64)
    if conf.ndim != 1 or conf.shape != y.shape or conf.size == 0:
        raise ValueError("confidence and outcome must be non-empty and the same length")
    if not np.all(np.isfinite(conf)) or np.any((conf < 0.0) | (conf > 1.0)):
        raise ValueError("confidence must be finite and in [0, 1]")
    if not np.all(np.isfinite(y)) or np.any((y < 0.0) | (y > 1.0)):
        raise ValueError("outcome must be finite and in [0, 1]")
    return conf, y


def _check_draws(draws: int, seed: int) -> None:
    if isinstance(draws, bool) or not isinstance(draws, int) or draws < 1:
        raise ValueError("bootstrap draws must be a positive integer")
    if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
        raise ValueError("bootstrap seed must be a non-negative integer")
