"""Generate a strictly separated public case and private truth pair."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from silicon_csi.cases.observation import ObservationService
from silicon_csi.cases.schema import (
    CaseBundle,
    FaultSpec,
    ObservationProfile,
    PrivateTruth,
    ProbeType,
    PublicCase,
    Recipe,
)
from silicon_csi.config import PublicSimulationConfig
from silicon_csi.core.random import create_rng_streams
from silicon_csi.core.simulator import simulate

PUBLIC_IMAGE_FILE = "observed_lowres.png"
PUBLIC_OBSERVATIONS_FILE = "observations.jsonl"
ALLOWED_PROBES: tuple[ProbeType, ...] = ("WINDOW_SCAN", "HEIGHT_PROBE", "MATERIAL_PROBE")
DEFAULT_INSPECTION_BUDGET = 8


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


def recipe_hash(recipe: Recipe) -> str:
    """Return a public hash of the recipe, excluding its private seed."""

    payload = recipe.model_dump(mode="json")
    payload["simulation"].pop("seed", None)
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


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
