"""Batch-generate the fixed DEV cases and summarise their categories."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np

from silicon_csi.cases.generator import GeneratedCase, generate_case
from silicon_csi.cases.recipes import load_recipe
from silicon_csi.cases.schema import (
    MASK_SHIFT_VALUES,
    OVERETCH_EXTRA_DEPTHS,
    UNDERDEPOSIT_DELTAS,
    FaultSpec,
    PatternStep,
    Recipe,
)
from silicon_csi.cases.storage import save_case
from silicon_csi.core.random import create_rng_streams
from silicon_csi.diagnostics.hypotheses import PARTICLE_BLOCK_WIDTHS

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_RECIPE_PATH = PROJECT_ROOT / "recipes" / "via_basic_v1.json"
SUMMARY_RELATIVE_PATH = Path("data") / "results" / "dev_cases_summary.json"

DEV_SEEDS = tuple(range(50))
DEV_CATEGORIES = ("NO_FAULT", "MASK_SHIFT", "OVERETCH", "UNDERDEPOSIT", "PARTICLE_BLOCK")
FAULT_CATEGORIES = DEV_CATEGORIES[1:]
TARGET_STEPS = {
    "MASK_SHIFT": "S03",
    "OVERETCH": "S04",
    "UNDERDEPOSIT": "S06",
    "PARTICLE_BLOCK": "S04",
}


def _case_id(seed: int) -> str:
    return f"DEV-{seed:03d}"


def _category(seed: int) -> str:
    return DEV_CATEGORIES[seed % len(DEV_CATEGORIES)]


def _pattern_opening(recipe: Recipe) -> tuple[int, int]:
    for step in recipe.steps:
        if isinstance(step, PatternStep):
            return step.open_intervals[0]
    raise ValueError("recipe has no PATTERN opening for PARTICLE_BLOCK")


def fault_for(seed: int, category: str, recipe: Recipe) -> FaultSpec | None:
    """Return the fixed fault for one DEV seed, or ``None`` for the H0 case."""

    if category == "NO_FAULT":
        return None

    rng = create_rng_streams(seed).fault
    step_id = TARGET_STEPS[category]

    if category == "MASK_SHIFT":
        options = sorted(MASK_SHIFT_VALUES)
        value = int(rng.choice(options))
        parameters = {"mask_shift": value}
    elif category == "OVERETCH":
        options = sorted(OVERETCH_EXTRA_DEPTHS)
        value = int(rng.choice(options))
        parameters = {"extra_depth": value}
    elif category == "UNDERDEPOSIT":
        options = sorted(UNDERDEPOSIT_DELTAS)
        value = int(rng.choice(options))
        parameters = {"delta": value}
    else:
        opening_start, opening_end = _pattern_opening(recipe)
        widths = tuple(
            width for width in PARTICLE_BLOCK_WIDTHS if width <= opening_end - opening_start
        )
        width = int(rng.choice(widths))
        x_start = int(rng.integers(opening_start, opening_end - width + 1))
        parameters = {"x_start": x_start, "x_end": x_start + width}

    return FaultSpec(step_id=step_id, fault_type=category, parameters=parameters)


def observations_differ(nominal: GeneratedCase, faulty: GeneratedCase) -> bool:
    """Return whether the public image or the six public heights changed."""

    if not np.array_equal(nominal.observations.image, faulty.observations.image):
        return True
    nominal_heights = tuple(
        (record.x, record.value) for record in nominal.observations.observations
    )
    faulty_heights = tuple((record.x, record.value) for record in faulty.observations.observations)
    return nominal_heights != faulty_heights


def generate_dev_cases(
    base: str | Path | None = None,
    *,
    recipe: Recipe | None = None,
) -> dict[str, Any]:
    """Write the 50 fixed DEV cases and return the summary that was saved."""

    effective_recipe = load_recipe(DEFAULT_RECIPE_PATH) if recipe is None else recipe
    root = Path.cwd() if base is None else Path(base)

    category_counts: Counter[str] = Counter()
    observability_by_category = {
        category: {"evaluated": 0, "observable": 0, "not_observable": 0}
        for category in FAULT_CATEGORIES
    }
    cases: list[dict[str, Any]] = []
    invalid_case_ids: list[str] = []
    observable_cases = 0
    not_observable_cases = 0

    for seed in DEV_SEEDS:
        case_id = _case_id(seed)
        category = _category(seed)
        try:
            fault = fault_for(seed, category, effective_recipe)
            generated = generate_case(effective_recipe, case_id, seed, fault)
            save_case(generated.bundle, generated.observations, base=root)
            if fault is None:
                observable: bool | None = None
            else:
                nominal = generate_case(effective_recipe, case_id, seed)
                observable = observations_differ(nominal, generated)
                bucket = observability_by_category[category]
                bucket["evaluated"] += 1
                bucket["observable" if observable else "not_observable"] += 1
                observable_cases += int(observable)
                not_observable_cases += int(not observable)
        except Exception:
            invalid_case_ids.append(case_id)
            continue

        category_counts[category] += 1
        cases.append(
            {
                "case_id": case_id,
                "seed": seed,
                "category": category,
                "observable": observable,
            }
        )

    generated_cases = sum(category_counts.values())
    fault_cases = sum(category_counts[category] for category in FAULT_CATEGORIES)
    summary: dict[str, Any] = {
        "schema_version": "1.0",
        "split": "DEV",
        "seeds": list(DEV_SEEDS),
        "total_cases": len(DEV_SEEDS),
        "generated_cases": generated_cases,
        "invalid_cases": len(invalid_case_ids),
        "invalid_case_ids": invalid_case_ids,
        "category_counts": {category: category_counts[category] for category in DEV_CATEGORIES},
        "category_proportions": {
            category: (category_counts[category] / generated_cases if generated_cases else 0.0)
            for category in DEV_CATEGORIES
        },
        "fault_proportions": {
            category: (category_counts[category] / fault_cases if fault_cases else 0.0)
            for category in FAULT_CATEGORIES
        },
        "observability": {
            "evaluated_cases": observable_cases + not_observable_cases,
            "observable_cases": observable_cases,
            "not_observable_cases": not_observable_cases,
            "not_applicable_cases": category_counts["NO_FAULT"],
            "by_category": observability_by_category,
        },
        "cases": cases,
    }

    summary_path = root / SUMMARY_RELATIVE_PATH
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    summary_path.write_text(
        json.dumps(summary, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return summary
