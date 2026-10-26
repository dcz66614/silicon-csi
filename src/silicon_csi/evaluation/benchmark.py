"""Batch-generate the fixed DEV cases and score a DEV, VAL, or frozen TEST config.

The fixed case batch is seeds 0-49. A DEV benchmark config may use seeds
0-199, which is the blueprint DEV range. VAL is seeds 10000-10099.
TEST seeds 20000-20099 run only from the frozen config, as the full range.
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
from silicon_csi.diagnostics.hypotheses import (
    DEFAULT_MAX_SIMULATIONS,
    H0_PRIOR,
    PARTICLE_BLOCK_WIDTHS,
)
from silicon_csi.diagnostics.infer import (
    _HEIGHT_SLACK_CELLS,
    _OUT_OF_MODEL_IMAGE_DISAGREEMENT,
    PublicObservations,
    diagnose,
)
from silicon_csi.evaluation.baselines import image_only_baseline, random_baseline
from silicon_csi.evaluation.confidence import binomial_ci, mean_ci, paired_difference_ci

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_RECIPE_PATH = PROJECT_ROOT / "recipes" / "via_basic_v1.json"
FROZEN_PARAMETERS_PATH = PROJECT_ROOT / "configs" / "frozen_v1.yaml"
_TEST_REFUSAL = "TEST seeds 20000-20099 are not run by this evaluator"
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
        raise ValueError(_TEST_REFUSAL)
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
        raise ValueError(_TEST_REFUSAL)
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


def prepare_test_run(config: Mapping[str, Any]) -> dict[str, Any]:
    """Return seeds 20000-20099 when ``config`` is the frozen TEST entry.

    The frozen file itself is accepted. ``configs/bench_test.yaml`` is accepted
    when it points at that file and keeps the same seeds, difficulty, and
    simulation budget. Any other TEST config is refused before a case is built.
    """

    frozen = load_bench_config(FROZEN_PARAMETERS_PATH)
    _require_locked_test_record(frozen)
    if not _is_frozen_test_config(config, frozen):
        raise ValueError(_TEST_REFUSAL)
    selected = tuple(range(TEST_SEED_START, TEST_SEED_END + 1))
    return {
        "seeds": selected,
        "start": TEST_SEED_START,
        "end": TEST_SEED_END,
        "max_simulations": DEFAULT_MAX_SIMULATIONS,
        "difficulty": "standard",
    }


def _require_locked_test_record(frozen: Mapping[str, Any]) -> None:
    """Refuse a frozen file whose scoring parameters drifted from the code."""

    expected_observation = {
        "image_shape": [48, 64],
        "label_flip_probability": 0.02,
        "height_sigma": 1.0,
        "public_height_probe_x": [16, 32, 48, 64, 80, 96],
    }
    expected_thresholds = {
        "out_of_model_image_disagreement": _OUT_OF_MODEL_IMAGE_DISAGREEMENT,
        "height_slack_cells": _HEIGHT_SLACK_CELLS,
        "ambiguous_rule": "one_height_cell",
    }
    expected_bootstrap = {"B": 1000, "seed": 20261023, "unit": "case", "ci": 0.95}
    priors = frozen.get("priors")
    calibration = frozen.get("calibration")
    locked = (
        frozen.get("profile") == "test"
        and frozen.get("seeds") == {"start": TEST_SEED_START, "end": TEST_SEED_END}
        and frozen.get("difficulty") == "standard"
        and frozen.get("max_simulations") == DEFAULT_MAX_SIMULATIONS
        and frozen.get("inspection_budget") == 8
        and frozen.get("simulation") == {"width": 128, "height": 96, "substrate_start_z": 64}
        and frozen.get("observation") == expected_observation
        and isinstance(priors, Mapping)
        and priors.get("h0") == H0_PRIOR
        and priors.get("fault_mass") == 1.0 - H0_PRIOR
        and frozen.get("thresholds") == expected_thresholds
        and isinstance(calibration, Mapping)
        and calibration.get("temperature") is None
        and frozen.get("bootstrap") == expected_bootstrap
    )
    if not locked:
        raise ValueError(_TEST_REFUSAL)


def _is_frozen_test_config(config: Mapping[str, Any], frozen: Mapping[str, Any]) -> bool:
    if dict(config) == dict(frozen):
        return True
    pointer = config.get("frozen_parameters")
    profile = config.get("profile")
    if not isinstance(pointer, str) or not isinstance(profile, str):
        return False
    if profile.casefold() != "test" or config.get("freeze_after_run") is not True:
        return False
    if config.get("schema_version") != "1.0":
        return False
    if config.get("seeds") != frozen.get("seeds"):
        return False
    if config.get("difficulty") != frozen.get("difficulty"):
        return False
    if config.get("max_simulations") != frozen.get("max_simulations"):
        return False
    path = Path(pointer)
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    try:
        return path.resolve() == FROZEN_PARAMETERS_PATH.resolve()
    except OSError:
        return False


def run_benchmark(
    config_path: str | Path,
    out_dir: str | Path,
    *,
    seeds: Sequence[int] | None = None,
    recipe: Recipe | None = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Score the split named by ``config``.

    DEV and VAL stay on their own seeds. TEST scores H0, B0, B1, and Full
    only when ``config`` is the frozen record or points at it. A TEST subset
    is refused, so the frozen range cannot be sampled one case at a time.
    """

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
    if isinstance(profile, str) and profile.casefold() == "test":
        if seeds is not None:
            raise ValueError(_TEST_REFUSAL)
        return _run_split_benchmark(
            out_dir,
            seeds=None,
            recipe=recipe,
            overwrite=overwrite,
            prepared=prepare_test_run(config),
            split="TEST",
            case_id_for=_test_case_id,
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
    """Public VAL id. The seed stays in the private truth and the report."""

    return f"VAL-{seed - VAL_SEED_START + 1:03d}"


def _test_case_id(seed: int) -> str:
    """Public TEST id. The seed stays in the private truth and the report."""

    return f"TEST-{seed - TEST_SEED_START + 1:03d}"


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
    if split == "TEST":
        _attach_test_report(summary)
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
            raise ValueError(_TEST_REFUSAL)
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


def _git_commit(project_root: Path | None = None) -> str:
    root = PROJECT_ROOT if project_root is None else project_root
    try:
        toplevel = subprocess.check_output(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=root,
            stderr=subprocess.DEVNULL,
            text=True,
        ).strip()
        recorded = os.path.normcase(str(Path(toplevel).resolve()))
        expected = os.path.normcase(str(root.resolve()))
        if recorded != expected:
            return "unknown"
        commit = subprocess.check_output(
            ["git", "rev-parse", "--verify", "HEAD"],
            cwd=root,
            stderr=subprocess.DEVNULL,
            text=True,
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"
    if len(commit) == 40 and all(character in "0123456789abcdef" for character in commit):
        return commit
    return "unknown"


def _runtime_environment() -> dict[str, Any]:
    processor = platform.processor() or os.environ.get("PROCESSOR_IDENTIFIER")
    return {
        "cpu_count": os.cpu_count(),
        "machine": platform.machine(),
        "processor": processor or "unknown",
        "python": platform.python_version(),
        "release": platform.release(),
        "system": platform.system(),
    }


def _attach_test_report(summary: dict[str, Any]) -> None:
    """Add the section 11.4 gate, the H0 null, and the Full Top-1 misses.

    H0 always predicts no fault. It is scored from the case label and does
    not simulate. B0, B1, and Full are the rows already in ``by_method``.
    """

    cases = summary["cases"]
    h0_hit = [1.0 if case.get("h0_case") else 0.0 for case in cases]
    h0_top1 = _indicator_metric(h0_hit)
    no_fault = int(summary["n_no_fault"])
    summary["methods"] = ["H0", "B0", "B1", "Full"]
    summary["baselines"]["H0"] = "always predict no fault; no simulation"
    summary["frozen_parameters"] = "configs/frozen_v1.yaml"
    summary["h0_null"] = {
        "Top1": h0_top1,
        "Top3": dict(h0_top1),
        "TypeAcc": {"hits": h0_top1["hits"], "n": h0_top1["n"], "rate": h0_top1["rate"]},
        "FalseAlarm": {
            "alarms": 0,
            "n": no_fault,
            "rate": None if no_fault == 0 else 0.0,
        },
    }
    summary["paired_with_h0"] = {
        f"{name}_minus_H0": {
            "Top1": paired_difference_ci(_method_indicators(cases, name, "top1_hit"), h0_hit),
            "Top3": paired_difference_ci(_method_indicators(cases, name, "top3_hit"), h0_hit),
        }
        for name in ("Full", "B1", "B0")
    }
    full_top1 = summary["by_method"]["Full"]["Top1"]["rate"]
    full_top3 = summary["by_method"]["Full"]["Top3"]["rate"]
    random_top1 = summary["by_method"]["B0"]["Top1"]["rate"]
    gates = {
        "top1_at_least_0.65": full_top1 is not None and full_top1 >= 0.65,
        "top3_at_least_0.80": full_top3 is not None and full_top3 >= 0.80,
        "top1_above_random_baseline": (
            full_top1 is not None and random_top1 is not None and full_top1 > random_top1
        ),
    }
    summary["gates"] = gates
    summary["go_no_go"] = "Go" if all(gates.values()) else "No-Go"
    summary["full_top1_misses"] = _full_top1_misses(cases)


def _indicator_metric(indicators: Sequence[float]) -> dict[str, Any]:
    interval = mean_ci(indicators)
    hits = int(sum(indicators))
    n = len(indicators)
    binomial = binomial_ci(hits, n)
    return {
        "hits": hits,
        "n": n,
        "rate": None if n == 0 else hits / n,
        "low": interval["low"],
        "high": interval["high"],
        "sufficient": interval["sufficient"],
        "B": interval["B"],
        "seed": interval["seed"],
        "wilson": binomial["wilson"],
        "clopper_pearson": binomial["clopper_pearson"],
    }


def _method_indicators(
    cases: Sequence[Mapping[str, Any]],
    method: str,
    key: str,
) -> list[float]:
    return [1.0 if case["methods"][method][key] else 0.0 for case in cases]


def _full_top1_misses(cases: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    misses: list[dict[str, Any]] = []
    for case in cases:
        grade = case["methods"]["Full"]
        if grade["top1_hit"]:
            continue
        misses.append(
            {
                "ambiguous": grade["ambiguous"],
                "case_id": case["case_id"],
                "category": case["category"],
                "error": grade.get("error"),
                "failed": grade["failed"],
                "false_alarm": grade["false_alarm"],
                "predicted": grade["top1_fault_type"],
                "seed": case["seed"],
                "status": grade["status"],
                "top3_hit": grade["top3_hit"],
            }
        )
    return misses
