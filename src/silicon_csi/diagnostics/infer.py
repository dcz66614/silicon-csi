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

from silicon_csi.cases.observation import ObservationRecord, ObservationService
from silicon_csi.cases.recipes import recipe_hash
from silicon_csi.cases.schema import SHA256_PATTERN, ObservationProfile, PublicCase, Recipe
from silicon_csi.config import StrictModel
from silicon_csi.core.simulator import SimulationResult, simulate
from silicon_csi.diagnostics.hypotheses import (
    DEFAULT_MAX_SIMULATIONS,
    Hypothesis,
    HypothesisSpace,
    enumerate_hypotheses,
)
from silicon_csi.diagnostics.inspection import (
    PROBE_SELECTION,
    ProbeScore,
    recorded_query_keys,
    select_probe,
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
    predictions, _digests = _simulate_candidates(recipe, space, public_case.observation_profile)
    return _posterior_from_predictions(
        space,
        predictions,
        image,
        records,
        public_case.observation_profile,
    )


def _require_same_world(recipe: Recipe, public_case: PublicCase) -> None:
    if not isinstance(recipe, Recipe):
        raise ValueError("recipe must be a validated Recipe")
    if not isinstance(public_case, PublicCase):
        raise ValueError("public_case must be a PublicCase")
    if public_case.recipe_id != recipe.recipe_id:
        raise ValueError("public case recipe_id does not match the public recipe")
    if public_case.recipe_hash != recipe_hash(recipe):
        raise ValueError("public case recipe_hash does not match the public recipe")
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
    """One next probe. Its score is the disagreement/cost heuristic."""

    probe: ProbeName
    x: int = Field(ge=0)
    z: int | None = None
    cost: int = Field(default=1, ge=1)
    weighted_prediction_disagreement: float = Field(default=0.0, ge=0.0)
    score: float = Field(default=0.0, ge=0.0)
    score_kind: Literal["heuristic"] = "heuristic"
    note: str = PROBE_SELECTION

    @field_validator("x", "z")
    @classmethod
    def _reject_bool(cls, value: int | None) -> int | None:
        if isinstance(value, bool):
            raise ValueError("probe coordinates must be integers")
        return value

    @field_validator("weighted_prediction_disagreement", "score")
    @classmethod
    def _finite_score(cls, value: float) -> float:
        if not math.isfinite(value):
            raise ValueError("probe score must be finite")
        return value

    @model_validator(mode="after")
    def _heuristic_score(self) -> SuggestedCheck:
        if self.note != PROBE_SELECTION:
            raise ValueError("suggested check must name the disagreement/cost heuristic")
        expected = self.weighted_prediction_disagreement / self.cost
        if abs(self.score - expected) > 1e-9:
            raise ValueError("score must equal weighted_prediction_disagreement / cost")
        return self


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
    probe_selection: str = PROBE_SELECTION
    probe_cost_spent: int = Field(ge=0)
    elapsed_ms: float = Field(ge=0.0)
    simulator_digest: str

    @field_validator("probe_selection")
    @classmethod
    def _probe_selection(cls, value: str) -> str:
        if value != PROBE_SELECTION:
            raise ValueError(
                "probe_selection must name the disagreement/cost heuristic, "
                "not exact expected information gain"
            )
        return value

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
        if self.suggested_next_check is not None and not self.ambiguous:
            raise ValueError("a suggested next check is present only when the ranking is ambiguous")
        if self.status != "ok" and self.ambiguous:
            raise ValueError("ambiguous is only set on an ok ranking")
        return self


@dataclass(frozen=True)
class ActiveProbeStep:
    """One probe the active loop actually requested."""

    probe: ProbeName
    x: int
    z: int | None
    cost: int
    charged: int
    remaining_before: int
    weighted_prediction_disagreement: float
    score: float
    score_kind: str
    note: str


@dataclass(frozen=True)
class ActiveInspection:
    """Public observations after the budgeted loop, and the posterior they imply."""

    observations: PublicObservations
    steps: tuple[ActiveProbeStep, ...]
    posterior: PosteriorResult
    predictions: tuple[PredictedObservations, ...]
    digests: tuple[str, ...]


def diagnose(
    public_case: PublicCase,
    observations: PublicObservations,
    max_simulations: int = DEFAULT_MAX_SIMULATIONS,
    *,
    recipe: Recipe,
    service: ObservationService | None = None,
) -> DiagnosisReport:
    """Rank public hypotheses and return a Top-3 report.

    ``recipe`` is passed separately because a ``PublicCase`` stores ``recipe_id``
    and ``recipe_hash``, not the recipe body. The hidden world is not an input.
    When ``service`` is passed, probes are bought from that service until the
    check budget cannot pay for another disagreeing probe, and the posterior
    is updated after each observation.
    """

    if not isinstance(observations, PublicObservations):
        raise ValueError("observations must be PublicObservations")

    started = time.perf_counter()
    cached_predictions: tuple[PredictedObservations, ...] | None = None
    cached_digests: tuple[str, ...] | None = None
    if service is None:
        posterior = evaluate_posterior(
            recipe,
            public_case,
            observations.image,
            observations.records,
            max_simulations=max_simulations,
        )
    else:
        active = run_active_inspection(
            recipe,
            public_case,
            observations,
            service,
            max_simulations=max_simulations,
        )
        observations = active.observations
        posterior = active.posterior
        cached_predictions = active.predictions
        cached_digests = active.digests

    ranked = sorted(enumerate(posterior.scores), key=lambda item: (item[1].loss, item[0]))
    top_ranked = ranked[:3]
    top_scores = [score for _, score in top_ranked]
    profile = public_case.observation_profile
    if cached_predictions is None or cached_digests is None:
        simulated = [_resimulate(recipe, score.hypothesis, profile) for score in top_scores]
        top_predictions = [predicted for _, predicted in simulated]
        digest = simulated[0][0].final_digest
    else:
        top_predictions = [cached_predictions[index] for index, _ in top_ranked]
        digest = cached_digests[top_ranked[0][0]]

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
        suggestion = _suggest_next_check(
            public_case,
            observations,
            top_scores,
            top_predictions,
        )

    candidates = tuple(
        _top_candidate(rank, score, predicted, observations, profile)
        for rank, (score, predicted) in enumerate(
            zip(top_scores, top_predictions, strict=True), start=1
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
        simulator_digest=digest,
    )


def run_active_inspection(
    recipe: Recipe,
    public_case: PublicCase,
    observations: PublicObservations,
    service: ObservationService,
    *,
    max_simulations: int = DEFAULT_MAX_SIMULATIONS,
) -> ActiveInspection:
    """Spend the check budget on the current best heuristic probe.

    Candidate worlds are simulated once. Each accepted observation is appended
    to the public history and the posterior is recomputed from those records.
    The service is the only object that reads the hidden world.
    """

    if not isinstance(observations, PublicObservations):
        raise ValueError("observations must be PublicObservations")
    if not isinstance(service, ObservationService):
        raise ValueError("probes must go through an ObservationService")
    _require_same_world(recipe, public_case)
    if not np.array_equal(observations.image, service.image):
        raise ValueError("public image does not match the ObservationService image")
    if len(observations.records) != len(service.observations):
        raise ValueError("public observations and ObservationService history differ")

    space = enumerate_hypotheses(recipe, max_simulations=max_simulations)
    if not space.hypotheses:
        raise ValueError("simulation budget left no hypotheses to score")
    profile = public_case.observation_profile
    predictions, digests = _simulate_candidates(recipe, space, profile)
    records = list(observations.records)
    queried = recorded_query_keys(records)
    steps: list[ActiveProbeStep] = []
    posterior = _posterior_from_predictions(
        space, predictions, observations.image, records, profile
    )
    step_limit = public_case.inspection_budget + 1

    while len(steps) < step_limit:
        choice = _choice_from_posterior(
            posterior,
            predictions,
            public_case,
            queried,
            service.remaining_budget,
        )
        if choice is None or choice.weighted_prediction_disagreement <= 0.0:
            break
        if choice.query.cost > service.remaining_budget:
            break
        remaining_before = service.remaining_budget
        before_count = len(service.observations)
        record = service.request_probe(choice.query.probe, choice.query.x, choice.query.z)
        charged = remaining_before - service.remaining_budget
        if charged < 0 or service.remaining_budget < 0 or charged > remaining_before:
            raise RuntimeError("active probing exceeded the inspection budget")
        queried.add(choice.query.key)
        if len(service.observations) == before_count:
            break
        records.append(record)
        steps.append(
            ActiveProbeStep(
                probe=choice.query.probe,
                x=choice.query.x,
                z=choice.query.z,
                cost=choice.query.cost,
                charged=charged,
                remaining_before=remaining_before,
                weighted_prediction_disagreement=choice.weighted_prediction_disagreement,
                score=choice.score,
                score_kind=choice.score_kind,
                note=choice.note,
            )
        )
        posterior = _posterior_from_predictions(
            space, predictions, observations.image, records, profile
        )

    spent = sum(step.charged for step in steps)
    if spent > public_case.inspection_budget or service.remaining_budget < 0:
        raise RuntimeError("active probing exceeded the inspection budget")
    updated = PublicObservations(image=observations.image, records=tuple(records))
    return ActiveInspection(
        observations=updated,
        steps=tuple(steps),
        posterior=posterior,
        predictions=predictions,
        digests=digests,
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


def one_height_cell_nll(profile: ObservationProfile) -> float:
    """Negative log likelihood of one cell of height error, ``1 / (2 sigma^2)``."""

    return 1.0 / (2.0 * profile.height_sigma * profile.height_sigma)


def _near_equivalent(
    first: ScoredHypothesis,
    second: ScoredHypothesis,
    profile: ObservationProfile,
) -> bool:
    """True when the public observations do not separate the two candidates.

    A gap no larger than one height cell is one probe, one cell.
    """

    gap = abs(first.negative_log_likelihood - second.negative_log_likelihood)
    return gap <= one_height_cell_nll(profile)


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
    public_case: PublicCase,
    observations: PublicObservations,
    top_scores: Sequence[ScoredHypothesis],
    top_predictions: Sequence[PredictedObservations],
) -> SuggestedCheck | None:
    """Return the next legal probe, or none when every probe is unavailable.

    A disallowed, already queried, or unaffordable probe is not replaced with
    ``HEIGHT_PROBE`` at ``x=0``.
    """

    remaining = public_case.inspection_budget - _probe_cost(observations.records)
    choice = select_probe(
        top_predictions,
        [score.posterior for score in top_scores],
        width=public_case.simulation.width,
        height=public_case.simulation.height,
        allowed_probes=public_case.allowed_probes,
        remaining_budget=max(remaining, 0),
        queried=tuple(recorded_query_keys(observations.records)),
    )
    if choice is None:
        return None
    return _check_from_score(choice)


def _check_from_score(choice: ProbeScore) -> SuggestedCheck:
    return SuggestedCheck(
        probe=choice.query.probe,
        x=choice.query.x,
        z=choice.query.z,
        cost=choice.query.cost,
        weighted_prediction_disagreement=choice.weighted_prediction_disagreement,
        score=choice.score,
        score_kind="heuristic",
        note=choice.note,
    )


def _choice_from_posterior(
    posterior: PosteriorResult,
    predictions: Sequence[PredictedObservations],
    public_case: PublicCase,
    queried: set[tuple[str, int, int | None]],
    remaining_budget: int,
) -> ProbeScore | None:
    ranked = sorted(enumerate(posterior.scores), key=lambda item: (item[1].loss, item[0]))
    top = ranked[:3]
    return select_probe(
        [predictions[index] for index, _ in top],
        [score.posterior for _, score in top],
        width=public_case.simulation.width,
        height=public_case.simulation.height,
        allowed_probes=public_case.allowed_probes,
        remaining_budget=remaining_budget,
        queried=tuple(queried),
    )


def _simulate_candidates(
    recipe: Recipe,
    space: HypothesisSpace,
    profile: ObservationProfile,
) -> tuple[tuple[PredictedObservations, ...], tuple[str, ...]]:
    predictions: list[PredictedObservations] = []
    digests: list[str] = []
    for hypothesis in space.hypotheses:
        result = simulate(recipe, overrides=hypothesis.fault)
        predictions.append(predict_expected(result, profile))
        digests.append(result.final_digest)
    return tuple(predictions), tuple(digests)


def _posterior_from_predictions(
    space: HypothesisSpace,
    predictions: Sequence[PredictedObservations],
    image: np.ndarray,
    records: Sequence[ObservationRecord | Mapping[str, Any]],
    profile: ObservationProfile,
) -> PosteriorResult:
    if len(predictions) != len(space.hypotheses):
        raise ValueError("each hypothesis needs one prediction")
    log_likelihoods: list[float] = []
    terms: list[tuple[float, float, float]] = []
    for predicted, prior in zip(predictions, space.priors, strict=True):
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
