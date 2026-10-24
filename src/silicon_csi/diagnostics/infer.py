"""Posterior over the enumerated hypotheses.

The unnormalised weight of a hypothesis is its prior times its likelihood.
Normalisation is a log-sum-exp softmax, which is the same operation as
``softmax(-Loss)`` for the section 8.2 loss.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
from scipy.special import logsumexp

from silicon_csi.cases.observation import ObservationRecord
from silicon_csi.cases.schema import PublicCase, Recipe
from silicon_csi.core.simulator import simulate
from silicon_csi.diagnostics.hypotheses import (
    DEFAULT_MAX_SIMULATIONS,
    Hypothesis,
    enumerate_hypotheses,
)
from silicon_csi.diagnostics.likelihood import negative_log_likelihood, predict_expected


@dataclass(frozen=True)
class ScoredHypothesis:
    """One evaluated candidate, its prior, its likelihood, and its posterior."""

    hypothesis: Hypothesis
    prior: float
    negative_log_likelihood: float
    loss: float
    log_likelihood: float
    posterior: float


@dataclass(frozen=True)
class PosteriorResult:
    """Normalised posterior for the hypotheses the budget allowed."""

    scores: tuple[ScoredHypothesis, ...]
    search_truncated: bool
    enumerated_count: int

    def __post_init__(self) -> None:
        if not self.scores:
            raise ValueError("a posterior requires at least one hypothesis")


def posterior_weights(
    priors: Sequence[float],
    log_likelihoods: Sequence[float],
) -> np.ndarray:
    """Normalise ``prior * likelihood`` with a stable log-sum-exp."""

    log_priors = np.log(np.asarray(priors, dtype=np.float64))
    log_lik = np.asarray(log_likelihoods, dtype=np.float64)
    if log_priors.ndim != 1 or log_priors.shape != log_lik.shape or log_priors.size == 0:
        raise ValueError("priors and log-likelihoods must be non-empty and the same length")
    if not np.all(np.isfinite(log_priors)):
        raise ValueError("priors must be finite and positive")

    log_joints = log_priors + log_lik
    if not np.any(np.isfinite(log_joints)):
        raise ValueError("likelihood is zero for every hypothesis")
    return np.exp(log_joints - logsumexp(log_joints))


def evaluate_posterior(
    recipe: Recipe,
    public_case: PublicCase,
    image: np.ndarray,
    records: Sequence[ObservationRecord | Mapping[str, Any]],
    *,
    max_simulations: int = DEFAULT_MAX_SIMULATIONS,
) -> PosteriorResult:
    """Simulate each public hypothesis and return its posterior.

    ``recipe`` is the public nominal recipe. ``image`` and ``records`` are the
    public observations. The hidden full-resolution world is not an input.
    """

    _require_same_world(recipe, public_case)
    space = enumerate_hypotheses(recipe, max_simulations=max_simulations)
    if not space.hypotheses:
        raise ValueError("simulation budget left no hypotheses to score")

    profile = public_case.observation_profile
    log_likelihoods: list[float] = []
    terms: list[tuple[float, float, float]] = []
    for hypothesis, prior in zip(space.hypotheses, space.priors, strict=True):
        result = simulate(recipe, overrides=hypothesis.fault)
        predicted = predict_expected(result, profile)
        fit = negative_log_likelihood(predicted, image, records, profile, prior=prior)
        log_likelihoods.append(fit.log_likelihood)
        terms.append((fit.negative_log_likelihood, fit.loss, fit.log_likelihood))

    weights = posterior_weights(space.priors, log_likelihoods)
    scores = tuple(
        ScoredHypothesis(
            hypothesis=hypothesis,
            prior=prior,
            negative_log_likelihood=negative_log_likelihood_value,
            loss=loss,
            log_likelihood=log_likelihood,
            posterior=float(posterior),
        )
        for hypothesis, prior, (
            negative_log_likelihood_value,
            loss,
            log_likelihood,
        ), posterior in zip(
            space.hypotheses,
            space.priors,
            terms,
            weights,
            strict=True,
        )
    )
    return PosteriorResult(
        scores=scores,
        search_truncated=space.search_truncated,
        enumerated_count=space.enumerated_count,
    )


def _require_same_world(recipe: Recipe, public_case: PublicCase) -> None:
    if not isinstance(recipe, Recipe):
        raise ValueError("recipe must be a validated Recipe")
    if not isinstance(public_case, PublicCase):
        raise ValueError("public_case must be a PublicCase")
    if public_case.recipe_id != recipe.recipe_id:
        raise ValueError("public case recipe_id does not match the public recipe")
    simulation = public_case.simulation
    if (
        simulation.width != recipe.simulation.width
        or simulation.height != recipe.simulation.height
        or simulation.substrate_start_z != recipe.simulation.substrate_start_z
    ):
        raise ValueError("public case simulation grid does not match the public recipe")
