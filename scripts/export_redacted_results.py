"""Copy redacted benchmark summaries from local data/results reports.

The source reports stay gitignored. This script keeps summary metrics,
baselines, paired differences, config, environment, and commit. It drops
per-case rows. It does not rerun TEST. Wilson and Clopper-Pearson intervals
are computed here from the hit counts already in those reports.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT / "src"))

from silicon_csi.evaluation.confidence import binomial_ci  # noqa: E402

RESULTS_DIR = PROJECT_ROOT / "docs" / "results"
SOURCES = {
    "test_v2.json": PROJECT_ROOT / "data" / "results" / "test_report" / "report.json",
    "test_v1.json": PROJECT_ROOT / "data" / "results" / "test_report_v1" / "report.json",
    "val.json": PROJECT_ROOT / "data" / "results" / "val_report" / "report.json",
}
SUMMARY_KEYS = (
    "schema_version",
    "split",
    "commit",
    "wall_clock_s",
    "difficulty",
    "max_simulations",
    "frozen_parameters",
    "full_method",
    "config_seeds",
    "methods",
    "baselines",
    "bootstrap",
    "calibration",
    "n_total",
    "n_identifiable",
    "n_nonidentifiable",
    "n_requires_validation",
    "n_no_fault",
    "TargetError",
    "MetalIoU",
    "by_method",
    "h0_null",
    "paired",
    "paired_with_h0",
    "identifiable_subset",
    "gates",
    "go_no_go",
    "runtime_environment",
)
_FORBIDDEN_KEYS = {
    "case_id",
    "cases",
    "category",
    "h0_case",
    "identifiability_tag",
    "master_seed",
    "seeds",
    "true_hypothesis",
    "true_type",
    "truth_type",
}
_HIT_KEYS = {"hits", "n", "low", "high", "B"}


def redact_report(report: dict[str, Any], source: str) -> dict[str, Any]:
    """Return a summary that does not carry per-case truth."""

    if not isinstance(report, dict):
        raise ValueError("report must be a JSON object")
    if not isinstance(source, str) or source == "":
        raise ValueError("source must name the report file")
    redacted: dict[str, Any] = {
        key: json.loads(json.dumps(report[key])) for key in SUMMARY_KEYS if key in report
    }
    misses = report.get("full_top1_misses")
    if isinstance(misses, list):
        redacted["full_top1_miss_count"] = len(misses)
    redacted["redacted_from"] = source
    _attach_binomial(redacted)
    assert_redacted(redacted)
    return redacted


def assert_redacted(report: dict[str, Any]) -> None:
    """Reject a summary that still has per-case seed, category, or truth."""

    if "cases" in report or "seeds" in report:
        raise ValueError("redacted report still has per-case rows or seeds")
    _walk(report)


def _attach_binomial(node: object) -> None:
    if isinstance(node, dict):
        hits = node.get("hits")
        n = node.get("n")
        if _HIT_KEYS <= node.keys() and isinstance(hits, int) and isinstance(n, int):
            interval = binomial_ci(hits, n)
            node["wilson"] = interval["wilson"]
            node["clopper_pearson"] = interval["clopper_pearson"]
        for value in node.values():
            _attach_binomial(value)
        return
    if isinstance(node, list):
        for item in node:
            _attach_binomial(item)


def _walk(node: object) -> None:
    if isinstance(node, dict):
        for key, value in node.items():
            if key in _FORBIDDEN_KEYS:
                raise ValueError(f"redacted report contains {key}")
            if key == "seed" and "B" not in node:
                raise ValueError("redacted report contains a seed outside a bootstrap interval")
            _walk(value)
        return
    if isinstance(node, list):
        for item in node:
            _walk(item)


def export_redacted_results() -> list[Path]:
    """Read the three local reports and write docs/results JSON files."""

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for name, source in SOURCES.items():
        if not source.is_file():
            raise FileNotFoundError(f"missing source report: {source}")
        report = json.loads(source.read_text(encoding="utf-8"))
        redacted = redact_report(report, source.relative_to(PROJECT_ROOT).as_posix())
        destination = RESULTS_DIR / name
        destination.write_text(
            json.dumps(redacted, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        written.append(destination)
    return written


def main() -> int:
    written = export_redacted_results()
    for path in written:
        print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
