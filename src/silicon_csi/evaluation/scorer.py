"""Score a diagnosis report against private truth.

This module is the only diagnosis-evaluation path that reads ``PrivateTruth``.
The diagnostic runner never calls it. A hit is an exact match of fault type,
step, and parameters. The blueprint names a parameter tolerance and does not
give a number, so none is invented here.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from silicon_csi.cases.generator import generate_case
from silicon_csi.cases.recipes import load_recipe
from silicon_csi.cases.schema import FaultSpec, PrivateTruth, Recipe
from silicon_csi.diagnostics.infer import (
    DiagnosisReport,
    PublicObservations,
    TopCandidate,
    diagnose,
)
from silicon_csi.diagnostics.inspection import PROBE_SELECTION
from silicon_csi.evaluation.benchmark import (
    DEFAULT_RECIPE_PATH,
    DEV_CATEGORIES,
    DEV_SEEDS,
    fault_for,
)

SUMMARY_RELATIVE_PATH = Path("data") / "results" / "dev_diagnosis_summary.json"


@dataclass(frozen=True)
class GradeReport:
    """One case scored after diagnosis, never during it."""

    case_id: str
    top1_hit: bool
    top3_hit: bool
    h0_case: bool
    h0_recognized: bool
    uncertain: bool
    status: str
    ambiguous: bool
    failed: bool = False


def grade(report: DiagnosisReport, private_truth: PrivateTruth) -> GradeReport:
    """Compare one public report with the private truth for the same case."""

    if not isinstance(report, DiagnosisReport):
        raise ValueError("report must be a DiagnosisReport")
    if not isinstance(private_truth, PrivateTruth):
        raise ValueError("private_truth must be a PrivateTruth")
    if report.case_id != private_truth.case_id:
        raise ValueError("report and private truth must share a case_id")

    truth = private_truth.true_hypothesis
    top1 = _matches(report.top_candidates[0], truth)
    top3 = any(_matches(candidate, truth) for candidate in report.top_candidates)
    h0_case = truth is None
    return GradeReport(
        case_id=report.case_id,
        top1_hit=top1,
        top3_hit=top3,
        h0_case=h0_case,
        h0_recognized=h0_case and top1,
        uncertain=_is_uncertain(report),
        status=report.status,
        ambiguous=report.ambiguous,
    )


def evaluate_dev_diagnosis(
    base: str | Path | None = None,
    *,
    recipe: Recipe | None = None,
    active: bool = False,
) -> dict[str, Any]:
    """Run the public runner on the 50 DEV cases and write the scored summary.

    Diagnosis sees only the public case, the public observations, and, when
    ``active`` is set, probe results from ``ObservationService``. Truth is
    read here, after the report exists. TEST is not touched.
    """

    effective_recipe = load_recipe(DEFAULT_RECIPE_PATH) if recipe is None else recipe
    root = Path.cwd() if base is None else Path(base)
    rows: list[dict[str, Any]] = []

    for seed in DEV_SEEDS:
        case_id = f"DEV-{seed:03d}"
        category = DEV_CATEGORIES[seed % len(DEV_CATEGORIES)]
        try:
            fault = fault_for(seed, category, effective_recipe)
            generated = generate_case(effective_recipe, case_id, seed, fault)
            public_case = generated.bundle.public_case
            observations = PublicObservations(
                image=generated.observations.image,
                records=generated.observations.observations,
            )
            report = diagnose(
                public_case,
                observations,
                recipe=effective_recipe,
                service=generated.observations if active else None,
            )
            graded = grade(report, generated.bundle.private_truth)
        except Exception as exc:
            rows.append(_failed_row(case_id, seed, category, exc))
            continue
        rows.append(_row(seed, category, report, graded, include_probe_cost=active))

    summary = _summary(rows)
    if active:
        costs = [
            float(row["probe_cost_spent"])
            for row in rows
            if row.get("probe_cost_spent") is not None
        ]
        summary["active_probing"] = True
        summary["probe_selection"] = PROBE_SELECTION
        summary["mean_probe_cost_spent"] = (sum(costs) / len(costs)) if costs else None
        summary["max_probe_cost_spent"] = max(costs) if costs else None
        path = root / "data" / "results" / "dev_diagnosis_active_summary.json"
    else:
        path = root / SUMMARY_RELATIVE_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return summary


def _matches(candidate: TopCandidate, truth: FaultSpec | None) -> bool:
    if truth is None:
        return candidate.fault_type == "H0" and candidate.step_id is None
    return (
        candidate.fault_type == truth.fault_type
        and candidate.step_id == truth.step_id
        and dict(candidate.parameters) == dict(truth.parameters)
    )


def _is_uncertain(report: DiagnosisReport) -> bool:
    return report.ambiguous or report.status == "out_of_model"


def _failed_row(case_id: str, seed: int, category: str, exc: Exception) -> dict[str, Any]:
    return {
        "ambiguous": False,
        "case_id": case_id,
        "category": category,
        "elapsed_ms": None,
        "error": f"{type(exc).__name__}: {exc}",
        "failed": True,
        "h0_case": category == "NO_FAULT",
        "h0_recognized": False,
        "seed": seed,
        "status": "failed",
        "top1_fault_type": None,
        "top1_hit": False,
        "top3_hit": False,
        "uncertain": False,
    }


def _row(
    seed: int,
    category: str,
    report: DiagnosisReport,
    graded: GradeReport,
    *,
    include_probe_cost: bool = False,
) -> dict[str, Any]:
    payload = {
        "ambiguous": report.ambiguous,
        "case_id": report.case_id,
        "category": category,
        "elapsed_ms": report.elapsed_ms,
        "error": None,
        "failed": False,
        "h0_case": graded.h0_case,
        "h0_recognized": graded.h0_recognized,
        "seed": seed,
        "status": report.status,
        "top1_fault_type": report.top_candidates[0].fault_type,
        "top1_hit": graded.top1_hit,
        "top3_hit": graded.top3_hit,
        "uncertain": graded.uncertain,
    }
    if include_probe_cost:
        payload["probe_cost_spent"] = report.probe_cost_spent
    return payload


def _summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    n_total = len(rows)
    h0_rows = [row for row in rows if row["h0_case"]]
    n_h0 = len(h0_rows)
    top1_hits = sum(bool(row["top1_hit"]) for row in rows)
    top3_hits = sum(bool(row["top3_hit"]) for row in rows)
    h0_hits = sum(bool(row["h0_recognized"]) for row in h0_rows)
    uncertain = sum(bool(row["uncertain"]) for row in rows)
    ambiguous = sum(bool(row["ambiguous"]) for row in rows)
    out_of_model = sum(row["status"] == "out_of_model" for row in rows)
    undetermined = sum(row["status"] == "undetermined" for row in rows)
    failed = sum(bool(row["failed"]) for row in rows)
    elapsed = [float(row["elapsed_ms"]) for row in rows if row["elapsed_ms"] is not None]

    by_category: dict[str, dict[str, int]] = {}
    for category in DEV_CATEGORIES:
        selected = [row for row in rows if row["category"] == category]
        by_category[category] = {
            "n": len(selected),
            "top1_hits": sum(bool(row["top1_hit"]) for row in selected),
            "top3_hits": sum(bool(row["top3_hit"]) for row in selected),
        }

    return {
        "schema_version": "1.0",
        "split": "DEV",
        "model_name": "generative-enumeration-v1",
        "parameter_tolerance": "exact fault_type, step_id, and parameters",
        "weight_kind": "uncalibrated_relative_weight",
        "n_total": n_total,
        "n_failed": failed,
        "n_no_fault": n_h0,
        "top1_hits": top1_hits,
        "top3_hits": top3_hits,
        "h0_hits": h0_hits,
        "top1": top1_hits / n_total if n_total else 0.0,
        "top3": top3_hits / n_total if n_total else 0.0,
        "h0_recognition": h0_hits / n_h0 if n_h0 else 0.0,
        "uncertain_rate": uncertain / n_total if n_total else 0.0,
        "n_uncertain": uncertain,
        "n_ambiguous": ambiguous,
        "n_out_of_model": out_of_model,
        "n_undetermined": undetermined,
        "mean_elapsed_ms": (sum(elapsed) / len(elapsed)) if elapsed else None,
        "by_category": by_category,
        "cases": rows,
    }
