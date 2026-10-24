"""T13-T14: posterior behaviour on generated DEV cases."""

from __future__ import annotations

from pathlib import Path

import pytest

from silicon_csi.cases.generator import generate_case
from silicon_csi.cases.recipes import load_recipe
from silicon_csi.diagnostics.infer import PosteriorResult, evaluate_posterior
from silicon_csi.evaluation.benchmark import (
    DEV_CATEGORIES,
    DEV_SEEDS,
    fault_for,
    observations_differ,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
RECIPE_PATH = PROJECT_ROOT / "recipes" / "via_basic_v1.json"
CHANCE = 1 / len(DEV_CATEGORIES)


def _family_mass(result: PosteriorResult, family: str, field: str) -> float:
    return sum(
        getattr(score, field) for score in result.scores if score.hypothesis.family == family
    )


def test_dev_posteriors_are_normalised_and_move_toward_the_truth() -> None:
    recipe = load_recipe(RECIPE_PATH)
    h0_cases = 0
    h0_wins = 0
    observable = 0
    raised = 0
    map_hits = 0
    prior_total = 0.0
    posterior_total = 0.0

    for seed in DEV_SEEDS:
        category = DEV_CATEGORIES[seed % len(DEV_CATEGORIES)]
        fault = fault_for(seed, category, recipe)
        case_id = f"DEV-{seed:03d}"
        generated = generate_case(recipe, case_id, seed, fault)
        result = evaluate_posterior(
            recipe,
            generated.bundle.public_case,
            generated.observations.image,
            generated.observations.observations,
        )

        total = sum(score.posterior for score in result.scores)
        assert total == pytest.approx(1.0)
        assert all(score.posterior >= 0.0 for score in result.scores)
        assert result.scores[0].hypothesis.fault is None
        assert not result.search_truncated

        if fault is None:
            h0_cases += 1
            h0 = result.scores[0]
            if all(h0.posterior >= score.posterior for score in result.scores):
                h0_wins += 1
            continue

        nominal = generate_case(recipe, case_id, seed)
        if not observations_differ(nominal, generated):
            continue

        observable += 1
        family = fault.fault_type
        prior = _family_mass(result, family, "prior")
        posterior = _family_mass(result, family, "posterior")
        prior_total += prior
        posterior_total += posterior
        if posterior > prior:
            raised += 1
        best = max(result.scores, key=lambda score: score.posterior)
        if best.hypothesis.family == family:
            map_hits += 1

    assert h0_cases > 0
    assert observable > 0
    summary = (
        f"H0 wins {h0_wins}/{h0_cases}, "
        f"true family raised {raised}/{observable}, "
        f"MAP family hits {map_hits}/{observable}, "
        f"mean prior {prior_total / observable}, "
        f"mean posterior {posterior_total / observable}"
    )
    assert h0_wins / h0_cases > CHANCE, summary
    assert raised / observable > CHANCE, summary
    assert posterior_total / observable > prior_total / observable, summary
    assert map_hits / observable > CHANCE, summary
