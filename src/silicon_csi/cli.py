"""Command-line entry point.

Only ``--help`` exists in P0. The required subcommands are implemented in T21.
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m silicon_csi.cli",
        description="Silicon CSI command-line interface (P0 skeleton).",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    parser.parse_args(argv)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
