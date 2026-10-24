"""Batch-generate the fixed DEV cases and score a DEV or VAL config.

The fixed case batch is seeds 0-49. A DEV benchmark config may use seeds
0-199, which is the blueprint DEV range. VAL is seeds 10000-10099.
TEST seeds 20000-20099 are refused.
"""

from __future__ import annotations

import json
import os
import platform
import subprocess
import time
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np
import yaml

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
from silicon_csi.diagnostics.infer import PublicObservations, diagnose
from silicon_csi.evaluation.baselines import image_only_baseline, random_baseline

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_RECIPE_PATH = PROJECT_ROOT / "recipes" / "via_basic_v1.json"
SUMMARY_RELATIVE_PATH = Path("data") / "results" / "dev_cases_summary.json"

DEV_SEEDS = tuple(range(50))
DEV_CONFIG_SEED_START = 0
DEV_CONFIG_SEED_END = 199
VAL_SEED_START = 10_000
VAL_SEED_END = 10_099
TEST_SEED_START = 20_000
TEST_SEED_END = 20_099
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


def load_bench_config(path: str | Path) -> dict[str, Any]:
    """Load one benchmark YAML file. Unknown schema versions are refused."""

    source = Path(path)
    if not source.is_file():
        raise ValueError(f"benchmark config not found: {source}")
    loaded = yaml.safe_load(source.read_text(encoding="utf-8"))
    if not isinstance(loaded, dict):
        raise ValueError("benchmark config must be a mapping")
    if loaded.get("schema_version") != "1.0":
        raise ValueError("benchmark config schema_version must be 1.0")
    return loaded


def prepare_val_run(config: Mapping[str, Any]) -> dict[str, Any]:
    """Return the VAL seed list. A TEST profile or TEST seed is an error."""

    profile = config.get("profile")
    if not isinstance(profile, str):
        raise ValueError("benchmark config profile must be a string")
    seeds = config.get("seeds")
    if not isinstance(seeds, dict) or "start" not in seeds or "end" not in seeds:
        raise ValueError("benchmark config seeds.start and seeds.end are required")
    start = seeds["start"]
    end = seeds["end"]
    if (
        isinstance(start, bool)
        or isinstance(end, bool)
        or not isinstance(start, int)
        or not isinstance(end, int)
    ):
        raise ValueError("seeds.start and seeds.end must be integers")
    if end < start:
        raise ValueError("seeds.end must be greater than or equal to seeds.start")
    selected = range(start, end + 1)
    overlaps_test = any(TEST_SEED_START <= seed <= TEST_SEED_END for seed in selected)
    if profile.casefold() == "test" or overlaps_test:
        raise ValueError("TEST seeds 20000-20099 are not run by this evaluator")
    if profile.casefold() != "val" or start < VAL_SEED_START or end > VAL_SEED_END:
        raise ValueError("this evaluator only runs VAL seeds 10000-10099")
    if config.get("difficulty", "standard") != "standard":
        raise ValueError("VAL benchmark uses the standard difficulty profile")
    max_simulations = config.get("max_simulations", 300)
    if (
        isinstance(max_simulations, bool)
        or not isinstance(max_simulations, int)
        or max_simulations < 1
    ):
        raise ValueError("max_simulations must be a positive integer")
    return {
        "seeds": tuple(selected),
        "start": start,
        "end": end,
        "max_simulations": max_simulations,
        "difficulty": "standard",
    }


def prepare_dev_run(config: Mapping[str, Any]) -> dict[str, Any]:
    """Return the DEV seed list. A TEST profile or TEST seed is an error."""

    profile = config.get("profile")
    if not isinstance(profile, str):
        raise ValueError("benchmark config profile must be a string")
    seeds = config.get("seeds")
    if not isinstance(seeds, dict) or "start" not in seeds or "end" not in seeds:
        raise ValueError("benchmark config seeds.start and seeds.end are required")
    start = seeds["start"]
    end = seeds["end"]
    if (
        isinstance(start, bool)
        or isinstance(end, bool)
        or not isinstance(start, int)
        or not isinstance(end, int)
    ):
        raise ValueError("seeds.start and seeds.end must be integers")
    if end < start:
        raise ValueError("seeds.end must be greater than or equal to seeds.start")
    selected = range(start, end + 1)
    overlaps_test = any(TEST_SEED_START <= seed <= TEST_SEED_END for seed in selected)
    if profile.casefold() == "test" or overlaps_test:
        raise ValueError("TEST seeds 20000-20099 are not run by this evaluator")
    if profile.casefold() != "dev" or start < DEV_CONFIG_SEED_START or end > DEV_CONFIG_SEED_END:
        raise ValueError("this evaluator only runs DEV seeds 0-199")
    if config.get("difficulty", "standard") != "standard":
        raise ValueError("DEV benchmark uses the standard difficulty profile")
    max_simulations = config.get("max_simulations", 300)
    if (
        isinstance(max_simulations, bool)
        or not isinstance(max_simulations, int)
        or max_simulations < 1
    ):
        raise ValueError("max_simulations must be a positive integer")
    return {
        "seeds": tuple(selected),
        "start": start,
        "end": end,
        "max_simulations": max_simulations,
        "difficulty": "standard",
    }


def run_benchmark(
    config_path: str | Path,
    out_dir: str | Path,
    *,
    seeds: Sequence[int] | None = None,
    recipe: Recipe | None = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Score the split named by ``config``. TEST is refused before any case is built."""

    config = load_bench_config(config_path)
    profile = config.get("profile")
    if isinstance(profile, str) and profile.casefold() == "dev":
        return _run_split_benchmark(
            out_dir,
            seeds=seeds,
            recipe=recipe,
            overwrite=overwrite,
            prepared=prepare_dev_run(config),
            split="DEV",
            case_id_for=_case_id,
        )
    return run_val_benchmark(
        config_path,
        out_dir,
        seeds=seeds,
        recipe=recipe,
        overwrite=overwrite,
    )


def run_val_benchmark(
    config_path: str | Path,
    out_dir: str | Path,
    *,
    seeds: Sequence[int] | None = None,
    recipe: Recipe | None = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Score Full, B0, and B1 on VAL and write ``report.json``.

    ``seeds`` selects a subset of the config range. It cannot name a TEST seed.
    """

    config = load_bench_config(config_path)
    return _run_split_benchmark(
        out_dir,
        seeds=seeds,
        recipe=recipe,
        overwrite=overwrite,
        prepared=prepare_val_run(config),
        split="VAL",
        case_id_for=_val_case_id,
    )


def _val_case_id(seed: int) -> str:
    return f"VAL-{seed}"


def _run_split_benchmark(
    out_dir: str | Path,
    *,
    seeds: Sequence[int] | None,
    recipe: Recipe | None,
    overwrite: bool,
    prepared: Mapping[str, Any],
    split: str,
    case_id_for: Any,
) -> dict[str, Any]:
    from silicon_csi.evaluation.scorer import summarize_val

    selected = _selected_seeds(tuple(prepared["seeds"]), seeds)
    effective_recipe = load_recipe(DEFAULT_RECIPE_PATH) if recipe is None else recipe
    started = time.perf_counter()
    rows = [
        _run_val_case(
            effective_recipe,
            seed,
            prepared["max_simulations"],
            case_id=case_id_for(seed),
        )
        for seed in selected
    ]
    summary = summarize_val(rows)
    summary["schema_version"] = "1.0"
    summary["split"] = split
    summary["methods"] = ["Full", "B0", "B1"]
    summary["baselines"] = {
        "B0": "prior-weighted draw without replacement; rank 1 is the section 8.6 draw",
        "B1": "L_img only; measurements and active probes are not used",
    }
    summary["full_method"] = (
        "diagnose with the published heights and active ObservationService probes"
    )
    summary["difficulty"] = prepared["difficulty"]
    summary["max_simulations"] = prepared["max_simulations"]
    summary["config_seeds"] = {"start": prepared["start"], "end": prepared["end"]}
    summary["seeds"] = list(selected)
    summary["commit"] = _git_commit()
    summary["runtime_environment"] = _runtime_environment()
    summary["wall_clock_s"] = time.perf_counter() - started
    destination = _write_report(Path(out_dir), summary, overwrite=overwrite)
    summary["report_path"] = str(destination)
    return summary


def _selected_seeds(config_seeds: tuple[int, ...], seeds: Sequence[int] | None) -> tuple[int, ...]:
    if seeds is None:
        return config_seeds
    allowed = set(config_seeds)
    chosen: list[int] = []
    for seed in seeds:
        if isinstance(seed, bool) or not isinstance(seed, int) or seed not in allowed:
            raise ValueError("only VAL seeds from the config may be scored")
        if TEST_SEED_START <= seed <= TEST_SEED_END:
            raise ValueError("TEST seeds 20000-20099 are not run by this evaluator")
        chosen.append(seed)
    if not chosen:
        raise ValueError("VAL benchmark needs at least one seed")
    if len(set(chosen)) != len(chosen):
        raise ValueError("VAL seeds must be unique")
    return tuple(chosen)


def _run_val_case(
    recipe: Recipe,
    seed: int,
    max_simulations: int,
    case_id: str | None = None,
) -> dict[str, Any]:
    from silicon_csi.evaluation.scorer import failed_case_row, score_public_run

    category = DEV_CATEGORIES[seed % len(DEV_CATEGORIES)]
    if case_id is None:
        case_id = _val_case_id(seed)
    try:
        fault = fault_for(seed, category, recipe)
        generated = generate_case(recipe, case_id, seed, fault)
    except Exception as exc:
        row = failed_case_row(case_id, seed, category, exc)
        _print_case(row)
        return row

    public_case = generated.bundle.public_case
    service = generated.observations
    observations = PublicObservations(image=service.image, records=service.observations)
    payloads = {
        "B0": _attempt(
            lambda: random_baseline(
                public_case,
                recipe,
                seed,
                max_simulations=max_simulations,
            )
        ),
        "B1": _attempt(
            lambda: image_only_baseline(
                public_case,
                observations,
                recipe,
                max_simulations=max_simulations,
            )
        ),
        "Full": _attempt(
            lambda: diagnose(
                public_case,
                observations,
                max_simulations,
                recipe=recipe,
                service=service,
            )
        ),
    }
    row = score_public_run(recipe, generated.bundle, payloads)
    _print_case(row)
    return row


def _attempt(func: Any) -> Any:
    try:
        return func()
    except Exception as exc:
        return exc


def _print_case(row: dict[str, Any]) -> None:
    flags = " ".join(f"{name}={_case_flag(row['methods'][name])}" for name in ("Full", "B0", "B1"))
    print(f"{row['case_id']} {flags}", flush=True)


def _case_flag(grade: dict[str, Any]) -> str:
    if grade["failed"]:
        return "fail"
    if grade["top1_hit"]:
        return "hit"
    return "miss"


def _write_report(out_dir: Path, summary: dict[str, Any], *, overwrite: bool = False) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "report.json"
    if path.exists() and not overwrite:
        counter = 2
        while True:
            candidate = out_dir / f"report-v{counter}.json"
            if not candidate.exists():
                path = candidate
                break
            counter += 1
    path.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path


def _git_commit() -> str:
    try:
        output = subprocess.check_output(
            ["git", "rev-parse", "HEAD"],
            cwd=PROJECT_ROOT,
            stderr=subprocess.DEVNULL,
            text=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return "unknown"
    commit = output.strip()
    return commit or "unknown"


def _runtime_environment() -> dict[str, Any]:
    return {
        "cpu_count": os.cpu_count(),
        "machine": platform.machine(),
        "python": platform.python_version(),
        "release": platform.release(),
        "system": platform.system(),
    }
