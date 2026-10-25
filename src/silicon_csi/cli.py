"""Command-line entry point.

``simulate``, ``generate``, ``diagnose``, ``inspect``, ``replay``, and
``benchmark`` are the section 9.4 commands. ``dev-batch`` still writes the
fixed 50-case DEV set. ``benchmark`` is the only command that calls the scorer.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

import numpy as np
import yaml
from pydantic import ValidationError

from silicon_csi.cases.generator import generate_case, rebuild_observation_service
from silicon_csi.cases.observation import (
    ObservationRecord,
    ObservationService,
    replay_recorded_probes,
)
from silicon_csi.cases.recipes import load_recipe
from silicon_csi.cases.schema import ObservationProfile, ProbeType, PublicCase, Recipe
from silicon_csi.cases.storage import (
    load_observations,
    load_private_truth,
    load_public_case,
    load_public_image,
    private_truth_path,
    public_case_path,
    save_case,
    save_observation_history,
    write_measurements_csv,
)
from silicon_csi.core.simulator import SimulationResult, simulate
from silicon_csi.diagnostics.counterfactual import (
    CounterfactualReport,
    hypothesis_from_mapping,
    replay_counterfactual,
)
from silicon_csi.diagnostics.hypotheses import Hypothesis
from silicon_csi.diagnostics.infer import DiagnosisReport, PublicObservations, diagnose
from silicon_csi.evaluation.benchmark import (
    DEFAULT_RECIPE_PATH,
    DEV_CATEGORIES,
    DEV_CONFIG_SEED_END,
    fault_for,
    generate_dev_cases,
    run_benchmark,
)
from silicon_csi.reporting.exporter import (
    export_grid_png,
    export_simulation,
    export_uint8_grid,
    export_world_csv,
    write_event_log,
    write_markdown,
)
from silicon_csi.reporting.plots import WATERMARK

_PROBES = ("WINDOW_SCAN", "HEIGHT_PROBE", "MATERIAL_PROBE")
_PROJECT_ROOT = DEFAULT_RECIPE_PATH.parents[1]
_BENCHMARK_COLUMNS = (
    "case_id",
    "category",
    "full_top1_hit",
    "full_top3_hit",
    "b0_top1_hit",
    "b1_top1_hit",
)
_DIFFICULTY_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,63}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m silicon_csi.cli",
        description="Silicon CSI command-line interface.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    simulate_cmd = subparsers.add_parser(
        "simulate",
        help="Run one recipe and export PNG, JSON, CSV, and Markdown.",
    )
    simulate_cmd.add_argument("--recipe", type=Path, required=True)
    simulate_cmd.add_argument("--out", type=Path, required=True)
    simulate_cmd.add_argument("--overwrite", action="store_true")
    generate_cmd = subparsers.add_parser(
        "generate",
        help="Generate one DEV case from a seed and a difficulty profile.",
    )
    generate_cmd.add_argument("--seed", type=int, required=True)
    generate_cmd.add_argument("--difficulty", required=True)
    generate_cmd.add_argument("--out", type=Path, required=True)
    generate_cmd.add_argument("--recipe", type=Path, default=None)
    generate_cmd.add_argument("--overwrite", action="store_true")
    dev_batch = subparsers.add_parser(
        "dev-batch",
        help="Generate the 50 fixed DEV cases and write the summary.",
    )
    dev_batch.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Project root for data/cases, data/private, and data/results.",
    )
    diagnose_cmd = subparsers.add_parser(
        "diagnose",
        help="Rank public hypotheses for one case and write diagnosis.json.",
    )
    diagnose_cmd.add_argument("--case-id", required=True)
    diagnose_cmd.add_argument("--out", type=Path, required=True)
    diagnose_cmd.add_argument("--recipe", type=Path, default=None)
    diagnose_cmd.add_argument("--base", type=Path, default=None)
    diagnose_cmd.add_argument("--max-simulations", type=int, default=300)
    diagnose_cmd.add_argument("--overwrite", action="store_true")
    diagnose_cmd.add_argument(
        "--active",
        action="store_true",
        help="Spend the check budget through ObservationService before ranking.",
    )
    inspect_cmd = subparsers.add_parser(
        "inspect",
        help="Request one probe through ObservationService.",
    )
    inspect_cmd.add_argument("--case-id", required=True)
    inspect_cmd.add_argument("--probe", required=True, choices=_PROBES)
    inspect_cmd.add_argument("--x", type=int, required=True)
    inspect_cmd.add_argument("--z", type=int, default=None)
    inspect_cmd.add_argument("--recipe", type=Path, default=None)
    inspect_cmd.add_argument("--base", type=Path, default=None)
    inspect_cmd.add_argument("--out", type=Path, default=None)
    inspect_cmd.add_argument("--overwrite", action="store_true")
    replay_cmd = subparsers.add_parser(
        "replay",
        help="Replay one hypothesis and the same world with that fault restored.",
    )
    replay_cmd.add_argument("--case-id", required=True)
    replay_cmd.add_argument("--hypothesis", type=Path, required=True)
    replay_cmd.add_argument("--recipe", type=Path, default=None)
    replay_cmd.add_argument("--base", type=Path, default=None)
    replay_cmd.add_argument("--out", type=Path, default=None)
    replay_cmd.add_argument("--overwrite", action="store_true")
    benchmark_cmd = subparsers.add_parser(
        "benchmark",
        help="Score H0, B0, B1, and Full. TEST runs only from the frozen config.",
    )
    benchmark_cmd.add_argument("--config", type=Path, required=True)
    benchmark_cmd.add_argument("--out", type=Path, required=True)
    benchmark_cmd.add_argument("--overwrite", action="store_true")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "dev-batch":
        if args.out is not None:
            args.out.mkdir(parents=True, exist_ok=True)
        summary = generate_dev_cases(args.out)
        print(
            f"generated {summary['generated_cases']} DEV cases, "
            f"{summary['invalid_cases']} invalid, "
            f"{summary['observability']['observable_cases']} observable"
        )
        return 0
    if args.command == "simulate":
        return _simulate_command(args)
    if args.command == "generate":
        return _generate_command(args)
    if args.command == "diagnose":
        return _diagnose_command(args)
    if args.command == "inspect":
        return _inspect_command(args)
    if args.command == "replay":
        return _replay_command(args)
    if args.command == "benchmark":
        return _benchmark_command(args)
    print("unknown command", file=sys.stderr)
    return 2


def _simulate_command(args: argparse.Namespace) -> int:
    try:
        if not args.recipe.is_file():
            raise FileNotFoundError(f"recipe file not found: {args.recipe}")
        recipe = load_recipe(args.recipe)
        out_dir = args.out
        _refuse_outputs(_simulate_outputs(out_dir), args.overwrite)
        result = simulate(recipe)
        export_simulation(result, out_dir, overwrite=args.overwrite)
        export_world_csv(
            result,
            out_dir / "world.csv",
            result.recipe_id,
            overwrite=args.overwrite,
        )
        export_uint8_grid(result.final_grid, out_dir / "final_grid.npy", overwrite=args.overwrite)
        write_markdown(
            out_dir / "report.md",
            f"Simulation {result.recipe_id}",
            _simulation_body(result),
            overwrite=args.overwrite,
        )
        _write_event(
            out_dir,
            "simulate",
            result.recipe_id,
            {"recipe": str(args.recipe)},
            args.overwrite,
        )
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except (ValueError, ValidationError, OSError) as exc:
        return _input_error(exc)
    except Exception as exc:
        print(f"{type(exc).__name__}: {exc}", file=sys.stderr)
        return 5
    print(f"{result.recipe_id} final_digest={result.final_digest} wrote {out_dir}")
    return 0


def _generate_command(args: argparse.Namespace) -> int:
    try:
        seed = _require_dev_seed(args.seed)
        difficulty = _load_difficulty(args.difficulty)
        recipe_path = args.recipe or DEFAULT_RECIPE_PATH
        if not Path(recipe_path).is_file():
            raise FileNotFoundError(f"recipe file not found: {recipe_path}")
        recipe = load_recipe(recipe_path)
        profile = ObservationProfile.model_validate(difficulty["observation"])
        budget = _require_budget(difficulty.get("inspection_budget", 8))
        case_id = f"DEV-{seed:03d}"
        category = DEV_CATEGORIES[seed % len(DEV_CATEGORIES)]
        fault = fault_for(seed, category, recipe)
        base = _cases_base(args.out)
        base.mkdir(parents=True, exist_ok=True)
        result_dir = base / "data" / "results" / case_id
        _refuse_outputs(
            [
                public_case_path(case_id, base),
                private_truth_path(case_id, base),
                *_generate_outputs(result_dir),
            ],
            args.overwrite,
        )
        generated = generate_case(
            recipe,
            case_id,
            seed,
            fault,
            observation_profile=profile,
            inspection_budget=budget,
        )
        stored = save_case(generated.bundle, generated.observations, base=base)
        _write_generated_exports(
            result_dir,
            generated.bundle.public_case,
            generated.observations,
            args.difficulty,
            args.overwrite,
        )
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except (ValueError, ValidationError, OSError, yaml.YAMLError) as exc:
        return _input_error(exc)
    except Exception as exc:
        print(f"{type(exc).__name__}: {exc}", file=sys.stderr)
        return 5
    print(f"generated {case_id} difficulty={args.difficulty} wrote {stored.public_case}")
    return 0


def _benchmark_command(args: argparse.Namespace) -> int:
    out_dir = args.out
    try:
        _refuse_outputs(_benchmark_outputs(out_dir), args.overwrite)
        summary = run_benchmark(args.config, out_dir, overwrite=args.overwrite)
        _write_benchmark_sidecar(out_dir, summary, args.overwrite)
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 4
    except (ValueError, ValidationError, OSError, yaml.YAMLError) as exc:
        return _input_error(exc)
    except Exception as exc:
        print(f"{type(exc).__name__}: {exc}", file=sys.stderr)
        return 5
    full = summary["by_method"]["Full"]["Top1"]["rate"]
    message = f"{summary['split']} n_total={summary['n_total']} Full Top1={full}"
    decision = summary.get("go_no_go")
    if isinstance(decision, str):
        message = f"{message} {decision}"
    print(message)
    return 0


def _diagnose_command(args: argparse.Namespace) -> int:
    try:
        public_case = load_public_case(args.case_id, args.base)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 4

    try:
        _refuse_outputs(_diagnosis_outputs(args.out), args.overwrite)
        recipe = _load_recipe(public_case, args.recipe)
        image = load_public_image(public_case, args.base)
        records = load_observations(public_case, args.base)
        service = None
        if args.active:
            service = _reopen_service(public_case, recipe, records, args.base)
            image = service.image
            records = service.observations
        report = diagnose(
            public_case,
            PublicObservations(image=image, records=records),
            args.max_simulations,
            recipe=recipe,
            service=service,
        )
        if service is not None:
            save_observation_history(public_case, service.observations, args.base)
        destination = _write_report(args.out, report.model_dump_json(indent=2), args.overwrite)
        write_measurements_csv(records, args.out / "measurements.csv")
        export_grid_png(
            image,
            args.out / "observation.png",
            title=public_case.case_id,
            overwrite=args.overwrite,
        )
        write_markdown(
            args.out / "report.md",
            f"Diagnosis {report.case_id}",
            _diagnosis_body(report),
            overwrite=args.overwrite,
        )
        _write_event(
            args.out,
            "diagnose",
            report.case_id,
            {"active": bool(args.active), "max_simulations": args.max_simulations},
            args.overwrite,
        )
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 4
    except (ValueError, ValidationError, OSError) as exc:
        return _input_error(exc)
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        return 5

    print(
        f"{report.case_id} status={report.status} ambiguous={str(report.ambiguous).lower()} "
        f"probe_cost_spent={report.probe_cost_spent} wrote {destination}"
    )
    return 0


def _inspect_command(args: argparse.Namespace) -> int:
    try:
        public_case = load_public_case(args.case_id, args.base)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 4

    try:
        recipe = _load_recipe(public_case, args.recipe)
        records = load_observations(public_case, args.base)
        service = _reopen_service(public_case, recipe, records, args.base)
        probe: ProbeType = args.probe
        before = service.remaining_budget
        record = service.request_probe(probe, args.x, args.z)
        charged = before - service.remaining_budget
        out_dir = _result_dir(args)
        _refuse_outputs(_inspect_outputs(out_dir), args.overwrite)
        save_observation_history(public_case, service.observations, args.base)
        csv_path = write_measurements_csv(service.observations, out_dir / "measurements.csv")
        _write_inspection(out_dir, public_case.case_id, record, charged, service, args.overwrite)
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 4
    except (ValueError, ValidationError, OSError) as exc:
        return _input_error(exc)
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        return 5

    z_text = "" if record.z is None else str(record.z)
    print(
        f"{record.probe} x={record.x} z={z_text} charged={charged} "
        f"remaining={service.remaining_budget} value={record.value} csv={csv_path}"
    )
    return 0


def _replay_command(args: argparse.Namespace) -> int:
    try:
        public_case = load_public_case(args.case_id, args.base)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 4

    try:
        hypothesis = _read_hypothesis(args.hypothesis)
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except (ValueError, ValidationError, json.JSONDecodeError, OSError) as exc:
        return _input_error(exc)

    try:
        out_dir = _result_dir(args)
        _refuse_outputs(_replay_outputs(out_dir), args.overwrite)
        recipe = _load_recipe(public_case, args.recipe)
        image = load_public_image(public_case, args.base)
        records = load_observations(public_case, args.base)
        report = replay_counterfactual(
            public_case,
            hypothesis,
            observations=PublicObservations(image=image, records=records),
            recipe=recipe,
        )
        destination = _write_replay(args, report)
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 4
    except (ValueError, ValidationError, OSError) as exc:
        return _input_error(exc)
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        return 5

    print(
        f"{report.case_id} fit_loss={report.hypothesis_fit_loss} "
        f"delta_error={report.delta_error} "
        f"root_cause_supported={str(report.root_cause_supported).lower()} "
        f"same_seed=true simulated_only=true wrote {destination}"
    )
    return 0


def _read_hypothesis(path: Path) -> Hypothesis:
    if not path.is_file():
        raise FileNotFoundError(f"hypothesis file not found: {path}")
    payload = json.loads(path.read_text(encoding="utf-8"))
    return hypothesis_from_mapping(payload)


def _write_replay(args: argparse.Namespace, report: CounterfactualReport) -> Path:
    out_dir = _result_dir(args)
    out_dir.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(report.evidence(), indent=2, sort_keys=True) + "\n"
    destination = _write_named(out_dir, "counterfactual.json", args.overwrite)
    destination.write_text(payload, encoding="utf-8")
    export_uint8_grid(
        report.candidate_fault_world.final_grid,
        out_dir / "candidate_fault_world.npy",
        overwrite=args.overwrite,
    )
    export_uint8_grid(
        report.candidate_repaired_world.final_grid,
        out_dir / "candidate_repaired_world.npy",
        overwrite=args.overwrite,
    )
    export_uint8_grid(
        report.design_target.final_grid,
        out_dir / "design_target.npy",
        overwrite=args.overwrite,
    )
    export_world_csv(
        report.candidate_fault_world,
        out_dir / "world.csv",
        report.case_id,
        overwrite=args.overwrite,
    )
    for name, result in (
        ("candidate_fault_world", report.candidate_fault_world),
        ("candidate_repaired_world", report.candidate_repaired_world),
        ("design_target", report.design_target),
    ):
        export_grid_png(
            result.final_grid,
            out_dir / f"{name}.png",
            title=name,
            overwrite=args.overwrite,
        )
    write_markdown(
        out_dir / "report.md",
        f"Replay {report.case_id}",
        _replay_body(report),
        overwrite=args.overwrite,
    )
    _write_event(
        out_dir,
        "replay",
        report.case_id,
        {"hypothesis": str(args.hypothesis)},
        args.overwrite,
    )
    return destination


def _write_named(out_dir: Path, name: str, overwrite: bool) -> Path:
    path = out_dir / name
    if path.exists() and not overwrite:
        raise FileExistsError(f"refusing to overwrite {path} without --overwrite")
    return path


def _load_recipe(public_case: PublicCase, recipe_path: Path | None) -> Recipe:
    path = recipe_path or Path("recipes") / f"{public_case.recipe_id}.json"
    if not path.is_file():
        raise ValueError(f"recipe file not found: {path}")
    return load_recipe(path)


def _reopen_service(
    public_case: PublicCase,
    recipe: Recipe,
    records: Sequence[object],
    base: Path | None,
) -> ObservationService:
    truth = load_private_truth(public_case.case_id, base)
    service = rebuild_observation_service(recipe, public_case, truth)
    replay_recorded_probes(service, records)
    return service


def _result_dir(args: argparse.Namespace) -> Path:
    if args.out is not None:
        return args.out
    root = Path.cwd() if args.base is None else args.base
    return root / "data" / "results" / args.case_id


def _input_error(exc: Exception) -> int:
    print(str(exc), file=sys.stderr)
    if isinstance(exc, ValueError) and "budget" in str(exc):
        return 3
    return 2


def _write_report(out_dir: Path, payload: str, overwrite: bool) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "diagnosis.json"
    if path.exists() and not overwrite:
        raise FileExistsError(f"refusing to overwrite {path} without --overwrite")
    path.write_text(payload + "\n", encoding="utf-8")
    return path


def _write_generated_exports(
    result_dir: Path,
    public_case: PublicCase,
    observations: ObservationService,
    difficulty: str,
    overwrite: bool,
) -> None:
    result_dir.mkdir(parents=True, exist_ok=True)
    summary = {
        "schema_version": "1.0",
        "artifact_type": "generated_case",
        "case_id": public_case.case_id,
        "recipe_id": public_case.recipe_id,
        "recipe_hash": public_case.recipe_hash,
        "difficulty": difficulty,
        "inspection_budget": public_case.inspection_budget,
        "watermark": WATERMARK,
    }
    (result_dir / "summary.json").write_text(
        json.dumps(summary, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    write_measurements_csv(observations.observations, result_dir / "measurements.csv")
    export_grid_png(
        observations.image,
        result_dir / "observation.png",
        title=public_case.case_id,
        overwrite=overwrite,
    )
    write_markdown(
        result_dir / "report.md",
        f"Generated case {public_case.case_id}",
        "\n".join(
            (
                f"case_id: {public_case.case_id}",
                f"recipe_id: {public_case.recipe_id}",
                f"difficulty: {difficulty}",
                f"inspection_budget: {public_case.inspection_budget}",
            )
        ),
        overwrite=overwrite,
    )
    _write_event(
        result_dir,
        "generate",
        public_case.case_id,
        {"difficulty": difficulty},
        overwrite,
    )


def _write_inspection(
    out_dir: Path,
    case_id: str,
    record: ObservationRecord,
    charged: int,
    service: ObservationService,
    overwrite: bool,
) -> None:
    payload = {
        "schema_version": "1.0",
        "case_id": case_id,
        "probe_type": record.probe,
        "x": record.x,
        "z": record.z,
        "value": _json_value(record.value),
        "charged": charged,
        "remaining": service.remaining_budget,
        "watermark": WATERMARK,
    }
    (out_dir / "inspection.json").write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    z_text = "" if payload["z"] is None else str(payload["z"])
    write_markdown(
        out_dir / "report.md",
        f"Inspection {case_id}",
        "\n".join(
            (
                f"case_id: {case_id}",
                f"probe_type: {payload['probe_type']}",
                f"x: {payload['x']}",
                f"z: {z_text}",
                f"charged: {charged}",
                f"remaining: {service.remaining_budget}",
            )
        ),
        overwrite=overwrite,
    )
    _write_event(
        out_dir,
        "inspect",
        case_id,
        {"probe": payload["probe_type"], "x": payload["x"], "z": payload["z"]},
        overwrite,
    )


def _format_bounds(block: Mapping[str, object]) -> str:
    low = block.get("low")
    high = block.get("high")
    if not isinstance(low, (int, float)) or not isinstance(high, (int, float)):
        return "not defined"
    return f"[{float(low):.4f}, {float(high):.4f}]"


def _write_benchmark_sidecar(
    out_dir: Path,
    summary: Mapping[str, object],
    overwrite: bool,
) -> None:
    full = summary["by_method"]["Full"]["Top1"]
    body = "\n".join(
        (
            f"split: {summary['split']}",
            f"n_total: {summary['n_total']}",
            f"Full Top1 hits: {full['hits']}",
            f"Full Top1 rate: {full['rate']}",
            f"Full Top1 bootstrap 95%: {_format_bounds(full)}",
            f"Full Top1 Wilson 95%: {_format_bounds(full['wilson'])}",
            f"Full Top1 Clopper-Pearson 95%: {_format_bounds(full['clopper_pearson'])}",
            "A bootstrap interval of [1.00, 1.00] does not mean the true accuracy is 100%.",
            f"commit: {summary['commit']}",
            f"seeds: {summary['seeds']}",
        )
    )
    write_markdown(
        out_dir / "report.md", f"{summary['split']} benchmark", body, overwrite=overwrite
    )
    path = out_dir / "cases.csv"
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=_BENCHMARK_COLUMNS, lineterminator="\n")
        writer.writeheader()
        for case in summary["cases"]:
            methods = case["methods"]
            writer.writerow(
                {
                    "case_id": case["case_id"],
                    "category": case["category"],
                    "full_top1_hit": _bool_cell(methods["Full"]["top1_hit"]),
                    "full_top3_hit": _bool_cell(methods["Full"]["top3_hit"]),
                    "b0_top1_hit": _bool_cell(methods["B0"]["top1_hit"]),
                    "b1_top1_hit": _bool_cell(methods["B1"]["top1_hit"]),
                }
            )
    _write_event(
        out_dir,
        "benchmark",
        str(summary["split"]),
        {"seeds": list(summary["seeds"])},
        overwrite,
    )


def _write_event(
    out_dir: Path,
    event_type: str,
    case_id: str,
    parameters: Mapping[str, object],
    overwrite: bool,
) -> None:
    write_event_log(
        out_dir / "events.jsonl",
        event_type=event_type,
        case_id=case_id,
        parameters=parameters,
        result_code=0,
        overwrite=overwrite,
    )


def _refuse_outputs(paths: Sequence[Path], overwrite: bool) -> None:
    existing = [path for path in paths if path.exists()]
    if existing and not overwrite:
        joined = ", ".join(str(path) for path in existing)
        raise FileExistsError(
            f"refusing to overwrite existing output without --overwrite: {joined}"
        )


def _simulate_outputs(out_dir: Path) -> tuple[Path, ...]:
    return tuple(
        out_dir / name
        for name in (
            "final.png",
            "timeline.png",
            "timeline.json",
            "world.csv",
            "final_grid.npy",
            "report.md",
            "events.jsonl",
        )
    )


def _generate_outputs(result_dir: Path) -> tuple[Path, ...]:
    return tuple(
        result_dir / name
        for name in (
            "summary.json",
            "measurements.csv",
            "observation.png",
            "report.md",
            "events.jsonl",
        )
    )


def _diagnosis_outputs(out_dir: Path) -> tuple[Path, ...]:
    return tuple(
        out_dir / name
        for name in (
            "diagnosis.json",
            "measurements.csv",
            "observation.png",
            "report.md",
            "events.jsonl",
        )
    )


def _inspect_outputs(out_dir: Path) -> tuple[Path, ...]:
    return tuple(
        out_dir / name
        for name in ("inspection.json", "measurements.csv", "report.md", "events.jsonl")
    )


def _replay_outputs(out_dir: Path) -> tuple[Path, ...]:
    return tuple(
        out_dir / name
        for name in (
            "counterfactual.json",
            "candidate_fault_world.npy",
            "candidate_repaired_world.npy",
            "design_target.npy",
            "candidate_fault_world.png",
            "candidate_repaired_world.png",
            "design_target.png",
            "world.csv",
            "report.md",
            "events.jsonl",
        )
    )


def _benchmark_outputs(out_dir: Path) -> tuple[Path, ...]:
    return tuple(
        out_dir / name for name in ("report.json", "report.md", "cases.csv", "events.jsonl")
    )


def _simulation_body(result: SimulationResult) -> str:
    public = {
        "width": result.config.width,
        "height": result.config.height,
        "substrate_start_z": result.config.substrate_start_z,
    }
    return "\n".join(
        (
            f"recipe_id: {result.recipe_id}",
            f"final_digest: {result.final_digest}",
            f"snapshots: {len(result.snapshots)}",
            f"simulation: {json.dumps(public, sort_keys=True)}",
            "coordinate_system: origin top-left; x increases right, z increases down; grid[z, x]",
        )
    )


def _diagnosis_body(report: DiagnosisReport) -> str:
    lines = [
        f"case_id: {report.case_id}",
        f"status: {report.status}",
        f"ambiguous: {str(report.ambiguous).lower()}",
        f"evaluated_hypotheses: {report.evaluated_hypotheses}",
    ]
    for candidate in report.top_candidates:
        lines.append(
            f"{candidate.rank}. {candidate.fault_type} step={candidate.step_id} "
            f"loss={candidate.loss}"
        )
    return "\n".join(lines)


def _replay_body(report: CounterfactualReport) -> str:
    return "\n".join(
        (
            f"case_id: {report.case_id}",
            f"hypothesis_fit_loss: {report.hypothesis_fit_loss}",
            f"delta_error: {report.delta_error}",
            "same_seed: true",
            "simulated_only: true",
            f"root_cause_supported: {str(report.root_cause_supported).lower()}",
        )
    )


def _cases_base(out: Path) -> Path:
    if out.name == "cases" and out.parent.name == "data":
        return out.parent.parent
    return out


def _load_difficulty(name: str) -> Mapping[str, object]:
    if not isinstance(name, str) or _DIFFICULTY_NAME.fullmatch(name) is None:
        raise ValueError("difficulty must be a profile name such as standard")
    path = _PROJECT_ROOT / "configs" / f"{name}.yaml"
    if not path.is_file():
        raise ValueError(f"unknown difficulty: {name}")
    loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(loaded, dict) or loaded.get("schema_version") != "1.0":
        raise ValueError("difficulty config schema_version must be 1.0")
    observation = loaded.get("observation")
    if not isinstance(observation, dict):
        raise ValueError("difficulty config must include an observation profile")
    return loaded


def _require_dev_seed(seed: int) -> int:
    if isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed <= DEV_CONFIG_SEED_END:
        raise ValueError("seed must be a DEV seed from 0 to 199")
    return seed


def _require_budget(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError("inspection_budget must be a non-negative integer")
    return value


def _bool_cell(value: object) -> str:
    return "true" if value else "false"


def _json_value(value: object) -> object:
    if isinstance(value, tuple):
        return [_json_value(item) for item in value]
    if isinstance(value, np.integer):
        return int(value)
    return value


if __name__ == "__main__":
    raise SystemExit(main())
