"""Generate a strictly separated public case and private truth pair."""

from __future__ import annotations

from dataclasses import dataclass

from silicon_csi.cases.observation import ObservationService
from silicon_csi.cases.recipes import recipe_hash
from silicon_csi.cases.schema import (
    CaseBundle,
    FaultSpec,
    IdentifiabilityTag,
    ObservationProfile,
    PrivateTruth,
    ProbeType,
    PublicCase,
    Recipe,
)
from silicon_csi.config import PublicSimulationConfig
from silicon_csi.core.random import create_rng_streams
from silicon_csi.core.simulator import SimulationResult, simulate
from silicon_csi.diagnostics.hypotheses import enumerate_hypotheses
from silicon_csi.diagnostics.likelihood import PredictedObservations, predict_expected

PUBLIC_IMAGE_FILE = "observed_lowres.png"
PUBLIC_OBSERVATIONS_FILE = "observations.jsonl"
ALLOWED_PROBES: tuple[ProbeType, ...] = ("WINDOW_SCAN", "HEIGHT_PROBE", "MATERIAL_PROBE")
DEFAULT_INSPECTION_BUDGET = 8

# Noise-free public observations for one recipe and profile. The case id and
# the observation seed are not part of the key: candidate worlds do not
# depend on either.
_CANDIDATE_OBSERVATIONS: dict[
    tuple[str, str],
    tuple[tuple[FaultSpec | None, PredictedObservations], ...],
] = {}


@dataclass(frozen=True)
class GeneratedCase:
    """One generated bundle together with its public observation world."""

    bundle: CaseBundle
    observations: ObservationService


def default_probe_columns(width: int) -> tuple[int, ...]:
    """Return six evenly spaced public height-probe columns inside ``width``."""

    if width <= 0:
        raise ValueError("width must be positive")
    step = max(1, width // 8)
    columns = tuple(range(step, width, step))[:6]
    return columns or (0,)


def generate_case(
    recipe: Recipe,
    case_id: str,
    master_seed: int,
    true_hypothesis: FaultSpec | None = None,
    *,
    observation_profile: ObservationProfile | None = None,
    inspection_budget: int = DEFAULT_INSPECTION_BUDGET,
    allowed_probes: tuple[ProbeType, ...] = ALLOWED_PROBES,
) -> GeneratedCase:
    """Simulate one case and split its public presentation from the truth."""

    if not isinstance(recipe, Recipe):
        raise ValueError("recipe must be a validated Recipe")
    if isinstance(master_seed, bool) or not isinstance(master_seed, int) or master_seed < 0:
        raise ValueError("master_seed must be a non-negative integer")

    nominal = simulate(recipe)
    faulty = nominal if true_hypothesis is None else simulate(recipe, overrides=true_hypothesis)

    width = recipe.simulation.width
    height = recipe.simulation.height
    profile = (
        ObservationProfile(public_height_probe_x=default_probe_columns(width))
        if observation_profile is None
        else observation_profile
    )

    public_case = PublicCase(
        case_id=case_id,
        recipe_id=recipe.recipe_id,
        recipe_hash=recipe_hash(recipe),
        simulation=PublicSimulationConfig(
            width=width,
            height=height,
            substrate_start_z=recipe.simulation.substrate_start_z,
        ),
        observation_profile=profile,
        inspection_budget=inspection_budget,
        allowed_probes=allowed_probes,
        public_image_file=PUBLIC_IMAGE_FILE,
        published_observations_file=PUBLIC_OBSERVATIONS_FILE,
    )
    private_truth = PrivateTruth(
        case_id=case_id,
        true_hypothesis=true_hypothesis,
        master_seed=master_seed,
        identifiability_tag=_identifiability_tag(recipe, true_hypothesis, faulty, profile),
        golden_final_grid_sha256=nominal.final_digest,
        faulty_final_grid_sha256=faulty.final_digest,
    )
    bundle = CaseBundle(public_case=public_case, private_truth=private_truth)
    observations = ObservationService(
        faulty.final_grid,
        profile,
        inspection_budget,
        allowed_probes,
        create_rng_streams(master_seed).observation,
    )
    return GeneratedCase(bundle=bundle, observations=observations)


def rebuild_observation_service(
    recipe: Recipe,
    public_case: PublicCase,
    private_truth: PrivateTruth,
) -> ObservationService:
    """Open the hidden world again so a later probe can go through ObservationService.

    Diagnostics does not call this. The CLI does, after a case has been saved
    and the original service is gone. Only the returned service holds the grid.
    """

    if not isinstance(recipe, Recipe):
        raise ValueError("recipe must be a validated Recipe")
    if not isinstance(public_case, PublicCase):
        raise ValueError("public_case must be a PublicCase")
    if not isinstance(private_truth, PrivateTruth):
        raise ValueError("private_truth must be a PrivateTruth")
    if public_case.case_id != private_truth.case_id:
        raise ValueError("public case and private truth must share a case_id")
    if public_case.recipe_id != recipe.recipe_id:
        raise ValueError("public case recipe_id does not match the recipe")

    result = simulate(recipe, overrides=private_truth.true_hypothesis)
    return ObservationService(
        result.final_grid,
        public_case.observation_profile,
        public_case.inspection_budget,
        public_case.allowed_probes,
        create_rng_streams(private_truth.master_seed).observation,
    )


def _identifiability_tag(
    recipe: Recipe,
    true_hypothesis: FaultSpec | None,
    truth: SimulationResult,
    profile: ObservationProfile,
) -> IdentifiabilityTag:
    """Estimate whether another candidate matches the true public observation.

    ``requires_validation`` is only used when that comparison cannot run.
    The check reads the forward simulator and the candidate set. It does not
    draw observation noise, so the published image stays independent of the
    case id.
    """

    try:
        candidates = _candidate_observations(recipe, profile)
        true_observation = predict_expected(truth, profile)
    except Exception:
        return "requires_validation"
    if not candidates:
        return "requires_validation"
    for fault, predicted in candidates:
        if _same_fault(fault, true_hypothesis):
            continue
        if _within_observation_noise(true_observation, predicted, profile):
            return "nonidentifiable"
    return "identifiable"


def _candidate_observations(
    recipe: Recipe,
    profile: ObservationProfile,
) -> tuple[tuple[FaultSpec | None, PredictedObservations], ...]:
    key = (recipe_hash(recipe), profile.model_dump_json())
    cached = _CANDIDATE_OBSERVATIONS.get(key)
    if cached is not None:
        return cached
    space = enumerate_hypotheses(recipe)
    rows = tuple(
        (
            hypothesis.fault,
            predict_expected(simulate(recipe, overrides=hypothesis.fault), profile),
        )
        for hypothesis in space.hypotheses
    )
    _CANDIDATE_OBSERVATIONS[key] = rows
    return rows


def _same_fault(left: FaultSpec | None, right: FaultSpec | None) -> bool:
    if left is None or right is None:
        return left is None and right is None
    return left == right


def _within_observation_noise(
    truth: PredictedObservations,
    other: PredictedObservations,
    profile: ObservationProfile,
) -> bool:
    """True when the other candidate is inside the public sensor tolerance.

    The downsampled images must match. One wrong cell is a worse fit, under
    the label-flip likelihood, than a height error of one ``height_sigma``.
    Each public height may differ by at most that sigma.
    """

    if truth.image.shape != other.image.shape:
        return False
    if not bool((truth.image == other.image).all()):
        return False
    limit = profile.height_sigma
    return all(
        abs(truth.height_at(x) - other.height_at(x)) <= limit for x in profile.public_height_probe_x
    )
