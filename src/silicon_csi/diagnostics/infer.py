"""Posterior over the enumerated hypotheses, and the public diagnosis runner.

The unnormalised weight of a hypothesis is its prior times its likelihood.
Normalisation is a log-sum-exp softmax, which is the same operation as
``softmax(-Loss)`` for the section 8.2 loss. Those weights are relative weights
inside the enumerated model. They are not calibrated probabilities.

``diagnose`` ranks that posterior and returns the section 9.3 Top-3 report.
It reads the public case, the public observations, and the public recipe only.
"""

from __future__ import annotations

import math
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

import numpy as np
from pydantic import Field, field_serializer, field_validator, model_validator
from scipy.special import logsumexp

from silicon_csi.cases.observation import ObservationRecord
from silicon_csi.cases.schema import SHA256_PATTERN, ObservationProfile, PublicCase, Recipe
from silicon_csi.config import StrictModel
from silicon_csi.core.simulator import SimulationResult, simulate
from silicon_csi.diagnostics.hypotheses import (
    DEFAULT_MAX_SIMULATIONS,
    Hypothesis,
    enumerate_hypotheses,
)
from silicon_csi.diagnostics.likelihood import (
    PredictedObservations,
    negative_log_likelihood,
    predict_expected,
)

MODEL_NAME = "generative-enumeration-v1"
DIAGNOSIS_SCHEMA_VERSION = "1.0"
# Section 8.7. Several times the default label-flip rate of 0.02, so ordinary
# sensor noise is not treated as an unknown fault class.
_OUT_OF_MODEL_IMAGE_DISAGREEMENT = 0.15
_HEIGHT_SLACK_CELLS = 2.0
_N_WRONG_LABELS = 4
DiagnosisStatus = Literal["ok", "out_of_model", "undetermined"]
ReportedFault = Literal["H0", "MASK_SHIFT", "OVERETCH", "UNDERDEPOSIT", "PARTICLE_BLOCK"]
ProbeName = Literal["WINDOW_SCAN", "HEIGHT_PROBE", "MATERIAL_PROBE"]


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


@dataclass(frozen=True)
class PublicObservations:
    """The public image and the published probe records. No hidden grid."""

    image: np.ndarray
    records: tuple[object, ...]

    def __post_init__(self) -> None:
        image = np.array(self.image, dtype=np.uint8, copy=True)
        if image.ndim != 2 or image.size == 0:
            raise ValueError("public image must be a non-empty 2-d material grid")
        image.setflags(write=False)
        object.__setattr__(self, "image", image)
        object.__setattr__(self, "records", tuple(self.records))


class SuggestedCheck(StrictModel):
    """One next probe to show when two candidates are near-equivalent."""

    probe: ProbeName
    x: int = Field(ge=0)
    z: int | None = None

    @field_validator("x", "z")
    @classmethod
    def _reject_bool(cls, value: int | None) -> int | None:
        if isinstance(value, bool):
            raise ValueError("probe coordinates must be integers")
        return value


class TopCandidate(StrictModel):
    """One ranked row of the section 9.3 diagnosis report."""

    rank: int = Field(ge=1, le=3)
    fault_type: ReportedFault
    step_id: str | None
    parameters: Mapping[str, int]
    loss: float
    relative_weight: float = Field(ge=0.0, le=1.0)
    supporting_evidence: tuple[str, ...]

    @field_validator("parameters", mode="after")
    @classmethod
    def _freeze_parameters(cls, value: Mapping[str, int]) -> Mapping[str, int]:
        return dict(value)

    @field_serializer("parameters")
    def _serialize_parameters(self, value: Mapping[str, int]) -> dict[str, int]:
        return dict(value)

    @field_validator("relative_weight", "loss")
    @classmethod
    def _finite(cls, value: float) -> float:
        if not math.isfinite(value):
            raise ValueError("loss and relative_weight must be finite")
        return value


class DiagnosisReport(StrictModel):
    """Structured diagnosis. ``relative_weight`` is an uncalibrated model weight."""

    schema_version: Literal["1.0"] = DIAGNOSIS_SCHEMA_VERSION
    case_id: str
    model_name: Literal["generative-enumeration-v1"] = MODEL_NAME
    status: DiagnosisStatus
    evaluated_hypotheses: int = Field(ge=1)
    search_truncated: bool
    top_candidates: tuple[TopCandidate, ...] = Field(min_length=1, max_length=3)
    ambiguous: bool
    suggested_next_check: SuggestedCheck | None = None
    probe_cost_spent: int = Field(ge=0)
    elapsed_ms: float = Field(ge=0.0)
    simulator_digest: str

    @field_validator("simulator_digest")
    @classmethod
    def _digest(cls, value: str) -> str:
        if SHA256_PATTERN.fullmatch(value) is None:
            raise ValueError("simulator_digest must be a sha256 digest")
        return value

    @field_validator("elapsed_ms")
    @classmethod
    def _elapsed(cls, value: float) -> float:
        if not math.isfinite(value):
            raise ValueError("elapsed_ms must be finite")
        return value

    @model_validator(mode="after")
    def _check_ranking(self) -> DiagnosisReport:
        ranks = [candidate.rank for candidate in self.top_candidates]
        if ranks != list(range(1, len(self.top_candidates) + 1)):
            raise ValueError("top candidate ranks must be 1..n in order")
        losses = [candidate.loss for candidate in self.top_candidates]
        if any(left > right for left, right in zip(losses, losses[1:], strict=False)):
            raise ValueError("top candidates must be ranked by increasing loss")
        weights = [candidate.relative_weight for candidate in self.top_candidates]
        if any(left < right - 1e-12 for left, right in zip(weights, weights[1:], strict=False)):
            raise ValueError("relative weights must be non-increasing")
        if self.ambiguous != (self.suggested_next_check is not None):
            raise ValueError("a suggested next check is present exactly when ambiguous is set")
        if self.status != "ok" and self.ambiguous:
            raise ValueError("ambiguous is only set on an ok ranking")
        return self


def diagnose(
    public_case: PublicCase,
    observations: PublicObservations,
    max_simulations: int = DEFAULT_MAX_SIMULATIONS,
    *,
    recipe: Recipe,
) -> DiagnosisReport:
    """Rank public hypotheses and return a Top-3 report.

    ``recipe`` is passed separately because a ``PublicCase`` stores ``recipe_id``
    and ``recipe_hash``, not the recipe body. The hidden world is not an input.
    """

    if not isinstance(observations, PublicObservations):
        raise ValueError("observations must be PublicObservations")

    started = time.perf_counter()
    posterior = evaluate_posterior(
        recipe,
        public_case,
        observations.image,
        observations.records,
        max_simulations=max_simulations,
    )
    ranked = sorted(enumerate(posterior.scores), key=lambda item: (item[1].loss, item[0]))
    top_scores = [score for _, score in ranked[:3]]
    profile = public_case.observation_profile
    simulated = [_resimulate(recipe, score.hypothesis, profile) for score in top_scores]

    best_nll = min(score.negative_log_likelihood for score in posterior.scores)
    if _best_fit_is_implausible(best_nll, observations.image.size, profile):
        status: DiagnosisStatus = "out_of_model"
        ambiguous = False
    elif _low_evidence(observations):
        status = "undetermined"
        ambiguous = False
    else:
        status = "ok"
        ambiguous = len(top_scores) >= 2 and _near_equivalent(top_scores[0], top_scores[1], profile)

    suggestion = None
    if ambiguous:
        suggestion = _suggest_next_check(recipe, profile, simulated[0][1], simulated[1][1])

    candidates = tuple(
        _top_candidate(rank, score, predicted, observations, profile)
        for rank, (score, (_, predicted)) in enumerate(
            zip(top_scores, simulated, strict=True), start=1
        )
    )
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    return DiagnosisReport(
        case_id=public_case.case_id,
        status=status,
        evaluated_hypotheses=len(posterior.scores),
        search_truncated=posterior.search_truncated,
        top_candidates=candidates,
        ambiguous=ambiguous,
        suggested_next_check=suggestion,
        probe_cost_spent=_probe_cost(observations.records),
        elapsed_ms=elapsed_ms,
        simulator_digest=simulated[0][0].final_digest,
    )


def _resimulate(
    recipe: Recipe,
    hypothesis: Hypothesis,
    profile: ObservationProfile,
) -> tuple[SimulationResult, PredictedObservations]:
    result = simulate(recipe, overrides=hypothesis.fault)
    return result, predict_expected(result, profile)


def _top_candidate(
    rank: int,
    score: ScoredHypothesis,
    predicted: PredictedObservations,
    observations: PublicObservations,
    profile: ObservationProfile,
) -> TopCandidate:
    fault = score.hypothesis.fault
    if fault is None:
        fault_type: ReportedFault = "H0"
        step_id = None
        parameters: dict[str, int] = {}
    else:
        fault_type = fault.fault_type
        step_id = fault.step_id
        parameters = dict(fault.parameters)
    return TopCandidate(
        rank=rank,
        fault_type=fault_type,
        step_id=step_id,
        parameters=parameters,
        loss=float(score.loss),
        relative_weight=float(score.posterior),
        supporting_evidence=_supporting_evidence(predicted, observations, profile),
    )


def _supporting_evidence(
    predicted: PredictedObservations,
    observations: PublicObservations,
    profile: ObservationProfile,
) -> tuple[str, ...]:
    evidence: list[str] = []
    disagreement = float(np.mean(predicted.image != observations.image))
    if disagreement <= 3.0 * profile.label_flip_probability:
        evidence.append("image_fit")
    limit = max(1, int(round(profile.height_sigma)))
    seen: set[int] = set()
    for x, value in _height_values(observations.records):
        if x in seen:
            continue
        seen.add(x)
        if abs(predicted.height_at(x) - value) <= limit:
            evidence.append(f"height_probe_at_x{x}")
    return tuple(evidence)


def _near_equivalent(
    first: ScoredHypothesis,
    second: ScoredHypothesis,
    profile: ObservationProfile,
) -> bool:
    """True when the public observations do not separate the two candidates.

    The measurement term charges one cell of height error
    ``1 / (2 sigma^2)``. A gap no larger than that is one probe, one cell.
    """

    gap = abs(first.negative_log_likelihood - second.negative_log_likelihood)
    one_cell = 1.0 / (2.0 * profile.height_sigma * profile.height_sigma)
    return gap <= one_cell


def _best_fit_is_implausible(
    best_nll: float,
    n_pixels: int,
    profile: ObservationProfile,
) -> bool:
    """True when even the best hypothesis is a bad match to the public observations."""

    disagreement = max(_OUT_OF_MODEL_IMAGE_DISAGREEMENT, 5.0 * profile.label_flip_probability)
    threshold = _image_nll_at_disagreement(n_pixels, profile.label_flip_probability, disagreement)
    height_term = (len(profile.public_height_probe_x) * _HEIGHT_SLACK_CELLS**2) / (
        2.0 * profile.height_sigma * profile.height_sigma
    )
    return best_nll > threshold + height_term


def _image_nll_at_disagreement(
    n_pixels: int, flip_probability: float, disagreement: float
) -> float:
    if flip_probability <= 0.0:
        return 0.0 if disagreement <= 0.0 else math.inf
    p_correct = 1.0 - flip_probability
    p_wrong = flip_probability / _N_WRONG_LABELS
    if p_correct <= 0.0 or p_wrong <= 0.0:
        return math.inf
    log_correct = math.log(p_correct)
    log_wrong = math.log(p_wrong)
    return -n_pixels * ((1.0 - disagreement) * log_correct + disagreement * log_wrong)


def _low_evidence(observations: PublicObservations) -> bool:
    """A flat image and no usable height leave the case undetermined."""

    image = observations.image
    if int(image.min()) != int(image.max()):
        return False
    return not _height_values(observations.records)


def _suggest_next_check(
    recipe: Recipe,
    profile: ObservationProfile,
    first: PredictedObservations,
    second: PredictedObservations,
) -> SuggestedCheck:
    difference = np.abs(first.surface.astype(np.int64) - second.surface.astype(np.int64))
    if int(difference.max()) > 0:
        return SuggestedCheck(probe="HEIGHT_PROBE", x=int(np.argmax(difference)))

    mismatch = first.image != second.image
    if bool(np.any(mismatch)):
        column = int(np.argmax(mismatch.sum(axis=0)))
        width = int(first.surface.shape[0])
        edges = np.linspace(0, width, int(first.image.shape[1]) + 1, dtype=int)
        x = int(edges[column])
        if x >= width:
            x = width - 1
        return SuggestedCheck(probe="WINDOW_SCAN", x=x)

    probed = set(profile.public_height_probe_x)
    width = recipe.simulation.width
    for offset in range(width):
        x = (width // 2 + offset) % width
        if x not in probed:
            return SuggestedCheck(probe="HEIGHT_PROBE", x=x)
    return SuggestedCheck(probe="HEIGHT_PROBE", x=0)


def _height_values(records: Sequence[object]) -> list[tuple[int, int]]:
    values: list[tuple[int, int]] = []
    for record in records:
        if isinstance(record, ObservationRecord):
            probe: object = record.probe
            x: object = record.x
            value: object = record.value
        elif isinstance(record, Mapping):
            probe = record.get("probe")
            x = record.get("x")
            value = record.get("value")
        else:
            continue
        if probe != "HEIGHT_PROBE" or x is None or _is_missing(value):
            continue
        if isinstance(x, bool) or isinstance(value, bool):
            continue
        if not isinstance(x, int | np.integer) or not isinstance(value, int | np.integer):
            continue
        values.append((int(x), int(value)))
    return values


def _is_missing(value: object) -> bool:
    if value is None:
        return True
    return isinstance(value, str) and value.strip().casefold() == "unavailable"


def _probe_cost(records: Sequence[object]) -> int:
    total = 0
    for record in records:
        if isinstance(record, ObservationRecord):
            cost: object = record.cost
        elif isinstance(record, Mapping):
            cost = record.get("cost", 0)
        else:
            continue
        if cost is None:
            continue
        if isinstance(cost, bool) or not isinstance(cost, int | np.integer) or int(cost) < 0:
            raise ValueError("probe cost must be a non-negative integer")
        total += int(cost)
    return total
