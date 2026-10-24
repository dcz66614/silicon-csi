"""Command-line entry point.

The remaining blueprint subcommands are implemented in T21.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from pydantic import ValidationError

from silicon_csi.cases.recipes import load_recipe
from silicon_csi.cases.storage import load_observations, load_public_case, load_public_image
from silicon_csi.diagnostics.infer import PublicObservations, diagnose
from silicon_csi.evaluation.benchmark import generate_dev_cases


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
        recipe_path = args.recipe or Path("recipes") / f"{public_case.recipe_id}.json"
        if not recipe_path.is_file():
            print(f"recipe file not found: {recipe_path}", file=sys.stderr)
            return 2
        recipe = load_recipe(recipe_path)
        image = load_public_image(public_case, args.base)
        records = load_observations(public_case, args.base)
        report = diagnose(
            public_case,
            PublicObservations(image=image, records=records),
            args.max_simulations,
            recipe=recipe,
        )
        destination = _write_report(args.out, report.model_dump_json(indent=2), args.overwrite)
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 4
    except (ValueError, ValidationError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        return 5

    print(
        f"{report.case_id} status={report.status} ambiguous={str(report.ambiguous).lower()} "
        f"wrote {destination}"
    )
    return 0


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
