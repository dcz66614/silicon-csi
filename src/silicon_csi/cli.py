"""Command-line entry point.

The remaining blueprint subcommands are implemented in T21.
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path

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


if __name__ == "__main__":
    raise SystemExit(main())
