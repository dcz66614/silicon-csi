"""B0 prior draw and B1 image-only ranking.

Both see the public case. B1 also sees the public image. Neither reads
private truth. B0 draws from the section 8.2 prior and does not simulate. B1
ranks by ``L_img`` alone: published heights and active probes are not used.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

import numpy as np
from scipy.special import logsumexp

from silicon_csi.cases.recipes import recipe_hash
from silicon_csi.cases.schema import PublicCase, Recipe
from silicon_csi.core.simulator import simulate
from silicon_csi.diagnostics.hypotheses import (
    DEFAULT_MAX_SIMULATIONS,
    Hypothesis,
    enumerate_hypotheses,
)
from silicon_csi.diagnostics.infer import PublicObservations
from silicon_csi.diagnostics.likelihood import negative_log_likelihood, predict_expected

_TOP_K = 3


@dataclass(frozen=True)
class RankedCandidate:
    """One public candidate in baseline rank order."""

    fault_type: str
    step_id: str | None
    parameters: dict[str, int]
    loss: float
    relative_weight: float


@dataclass(frozen=True)
class BaselineReport:
    """Ranked public candidates from B0 or B1. No private fields."""

    case_id: str
    method: str
    ranked: tuple[RankedCandidate, ...]
    evaluated_hypotheses: int
    search_truncated: bool
    probe_cost_spent: int
    elapsed_ms: float
    status: str
    ambiguous: bool


def random_baseline(
    public_case: PublicCase,
    recipe: Recipe,
    seed: int,
    max_simulations: int = DEFAULT_MAX_SIMULATIONS,
) -> BaselineReport:
    """Draw up to three distinct candidates with probability proportional to the prior.

    Rank 1 is the section 8.6 prior draw. Ranks 2 and 3 continue that draw
    without replacement so Top-3 has distinct candidates. ``loss`` is the
    zero-based draw index. ``relative_weight`` is the normalised prior.
    """

    started = time.perf_counter()
    _require_public_recipe(recipe, public_case)
    draw_seed = _non_negative_seed(seed)
    space = enumerate_hypotheses(recipe, max_simulations=max_simulations)
    if not space.hypotheses:
        raise ValueError("simulation budget left no hypotheses to draw")

    priors = np.asarray(space.priors, dtype=np.float64)
    total = float(priors.sum())
    if not np.isfinite(total) or total <= 0.0:
        raise ValueError("priors must be finite and positive")
    normalised = priors / total
    order = _draw_without_replacement(normalised, np.random.default_rng(draw_seed), _TOP_K)
    ranked = tuple(
        _candidate(space.hypotheses[index], float(position), float(normalised[index]))
        for position, index in enumerate(order)
    )
    return _report(
        public_case.case_id,
        "B0",
        ranked,
        len(space.hypotheses),
        space.search_truncated,
        started,
    )


def image_only_baseline(
    public_case: PublicCase,
    observations: PublicObservations,
    recipe: Recipe,
    max_simulations: int = DEFAULT_MAX_SIMULATIONS,
) -> BaselineReport:
    """Rank legal candidates by image negative log likelihood only.

    The measurement term and any probe records are ignored. Active inspection
    is not run. ``relative_weight`` is ``softmax(-L_img)`` over the budgeted
    candidates, not a calibrated probability.
    """

    started = time.perf_counter()
    _require_public_recipe(recipe, public_case)
    if not isinstance(observations, PublicObservations):
        raise ValueError("observations must be PublicObservations")

    space = enumerate_hypotheses(recipe, max_simulations=max_simulations)
    if not space.hypotheses:
        raise ValueError("simulation budget left no hypotheses to score")

    profile = public_case.observation_profile
    image_losses: list[float] = []
    for hypothesis in space.hypotheses:
        result = simulate(recipe, overrides=hypothesis.fault)
        predicted = predict_expected(result, profile)
        fit = negative_log_likelihood(predicted, observations.image, (), profile)
        image_losses.append(fit.image)

    losses = np.asarray(image_losses, dtype=np.float64)
    if not np.all(np.isfinite(losses)):
        raise ValueError("image loss must be finite for every hypothesis")
    weights = np.exp(-losses - logsumexp(-losses))
    order = np.argsort(losses, kind="mergesort")
    ranked = tuple(
        _candidate(
            space.hypotheses[int(index)],
            float(losses[int(index)]),
            float(weights[int(index)]),
        )
        for index in order[:_TOP_K]
    )
    return _report(
        public_case.case_id,
        "B1",
        ranked,
        len(space.hypotheses),
        space.search_truncated,
        started,
    )


def _report(
    case_id: str,
    method: str,
    ranked: tuple[RankedCandidate, ...],
    evaluated: int,
    search_truncated: bool,
    started: float,
) -> BaselineReport:
    if not ranked:
        raise ValueError("a baseline ranking needs at least one candidate")
    return BaselineReport(
        case_id=case_id,
        method=method,
        ranked=ranked,
        evaluated_hypotheses=evaluated,
        search_truncated=search_truncated,
        probe_cost_spent=0,
        elapsed_ms=(time.perf_counter() - started) * 1000.0,
        status="ok",
        ambiguous=False,
    )


def _candidate(hypothesis: Hypothesis, loss: float, weight: float) -> RankedCandidate:
    fault = hypothesis.fault
    if fault is None:
        return RankedCandidate("H0", None, {}, loss, weight)
    return RankedCandidate(
        fault.fault_type,
        fault.step_id,
        dict(fault.parameters),
        loss,
        weight,
    )


def _draw_without_replacement(
    priors: np.ndarray, rng: np.random.Generator, count: int
) -> list[int]:
    available = list(range(int(priors.size)))
    weights = [float(prior) for prior in priors]
    chosen: list[int] = []
    for _ in range(min(count, len(available))):
        total = sum(weights)
        probs = np.asarray(weights, dtype=np.float64) / total
        pick = int(rng.choice(len(available), p=probs))
        chosen.append(available.pop(pick))
        weights.pop(pick)
    return chosen


def _require_public_recipe(recipe: Recipe, public_case: PublicCase) -> None:
    if not isinstance(recipe, Recipe):
        raise ValueError("recipe must be a validated Recipe")
    if not isinstance(public_case, PublicCase):
        raise ValueError("public_case must be a PublicCase")
    if public_case.recipe_id != recipe.recipe_id:
        raise ValueError("public case recipe_id does not match the public recipe")
    if public_case.recipe_hash != recipe_hash(recipe):
        raise ValueError("public case recipe_hash does not match the public recipe")


def _non_negative_seed(seed: int) -> int:
    if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
        raise ValueError("seed must be a non-negative integer")
    return seed
