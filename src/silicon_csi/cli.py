"""Command-line entry point.

``benchmark`` scores Full, B0, and B1 on VAL. simulate and generate remain later.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

import numpy as np
from pydantic import ValidationError

from silicon_csi.cases.generator import rebuild_observation_service
from silicon_csi.cases.observation import ObservationService, replay_recorded_probes
from silicon_csi.cases.recipes import load_recipe
from silicon_csi.cases.schema import ProbeType, PublicCase, Recipe
from silicon_csi.cases.storage import (
    load_observations,
    load_private_truth,
    load_public_case,
    load_public_image,
    save_observation_history,
    write_measurements_csv,
)
from silicon_csi.diagnostics.counterfactual import (
    CounterfactualReport,
    hypothesis_from_mapping,
    replay_counterfactual,
)
from silicon_csi.diagnostics.hypotheses import Hypothesis
from silicon_csi.diagnostics.infer import PublicObservations, diagnose
from silicon_csi.evaluation.benchmark import generate_dev_cases, run_val_benchmark

_PROBES = ("WINDOW_SCAN", "HEIGHT_PROBE", "MATERIAL_PROBE")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m silicon_csi.cli",
        description="Silicon CSI command-line interface.",
    )
    subparsers = parser.add_subparsers(dest="command")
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
        help="Score Full, B0, and B1 on a VAL config. TEST is refused.",
    )
    benchmark_cmd.add_argument("--config", type=Path, required=True)
    benchmark_cmd.add_argument("--out", type=Path, required=True)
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
    if args.command == "diagnose":
        return _diagnose_command(args)
    if args.command == "inspect":
        return _inspect_command(args)
    if args.command == "replay":
        return _replay_command(args)
    if args.command == "benchmark":
        return _benchmark_command(args)
    return 0


def _benchmark_command(args: argparse.Namespace) -> int:
    try:
        summary = run_val_benchmark(args.config, args.out)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"{type(exc).__name__}: {exc}", file=sys.stderr)
        return 5
    full = summary["by_method"]["Full"]["Top1"]["rate"]
    print(f"VAL n_total={summary['n_total']} Full Top1={full}")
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
            write_measurements_csv(service.observations, _result_dir(args) / "measurements.csv")
        destination = _write_report(args.out, report.model_dump_json(indent=2), args.overwrite)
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
        save_observation_history(public_case, service.observations, args.base)
        csv_path = write_measurements_csv(
            service.observations,
            _result_dir(args) / "measurements.csv",
        )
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
    _write_grid(
        out_dir,
        "candidate_fault_world.npy",
        report.candidate_fault_world.final_grid,
        args.overwrite,
    )
    _write_grid(
        out_dir,
        "candidate_repaired_world.npy",
        report.candidate_repaired_world.final_grid,
        args.overwrite,
    )
    _write_grid(out_dir, "design_target.npy", report.design_target.final_grid, args.overwrite)
    return destination


def _write_named(out_dir: Path, name: str, overwrite: bool) -> Path:
    path = out_dir / name
    if path.exists() and not overwrite:
        path = _versioned_path(path)
    return path


def _write_grid(out_dir: Path, name: str, grid: np.ndarray, overwrite: bool) -> None:
    path = _write_named(out_dir, name, overwrite)
    np.save(path, np.array(grid, dtype=np.uint8, copy=True))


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
        path = _versioned_path(path)
    path.write_text(payload + "\n", encoding="utf-8")
    return path


def _versioned_path(path: Path) -> Path:
    counter = 2
    while True:
        candidate = path.with_name(f"{path.stem}-v{counter}{path.suffix}")
        if not candidate.exists():
            return candidate
        counter += 1


if __name__ == "__main__":
    raise SystemExit(main())
