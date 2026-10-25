"""Score a diagnosis report against private truth.

This module is the only diagnosis-evaluation path that reads ``PrivateTruth``.
The diagnostic runner never calls it. A hit is an exact match of fault type,
step, and parameters. The blueprint names a parameter tolerance and does not
give a number, so none is invented here.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from silicon_csi.cases.generator import generate_case
from silicon_csi.cases.recipes import load_recipe
from silicon_csi.cases.schema import CaseBundle, FaultSpec, PrivateTruth, Recipe
from silicon_csi.core.materials import Material
from silicon_csi.core.simulator import simulate
from silicon_csi.diagnostics.infer import (
    DiagnosisReport,
    PublicObservations,
    TopCandidate,
    diagnose,
)
from silicon_csi.diagnostics.inspection import PROBE_SELECTION
from silicon_csi.evaluation.baselines import BaselineReport
from silicon_csi.evaluation.benchmark import (
    DEFAULT_RECIPE_PATH,
    DEV_CATEGORIES,
    DEV_SEEDS,
    fault_for,
)
from silicon_csi.evaluation.confidence import (
    BOOTSTRAP_DRAWS,
    BOOTSTRAP_SEED,
    binomial_ci,
    brier_score,
    expected_calibration_error,
    mean_ci,
    paired_difference_ci,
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
    return _matches_truth(candidate.fault_type, candidate.step_id, candidate.parameters, truth)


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


METHOD_NAMES = ("Full", "B0", "B1")
CONFUSION_LABELS = ("H0", "MASK_SHIFT", "OVERETCH", "UNDERDEPOSIT", "PARTICLE_BLOCK")
_PAIRS = (("Full", "B0"), ("Full", "B1"), ("B1", "B0"))


def grid_error(left: np.ndarray, right: np.ndarray) -> float:
    """Return ``mean(left != right)``. Different shapes are an error."""

    if left.shape != right.shape:
        raise ValueError(f"grid shape {left.shape} does not match {right.shape}")
    if left.size == 0:
        raise ValueError("grid must be non-empty")
    return float(np.mean(left != right))


def metal_iou(left: np.ndarray, right: np.ndarray) -> float:
    """Metal overlap. Both empty is 1. One empty and the other not is 0."""

    if left.shape != right.shape:
        raise ValueError(f"grid shape {left.shape} does not match {right.shape}")
    metal = int(Material.METAL)
    left_metal = left == metal
    right_metal = right == metal
    intersection = int(np.count_nonzero(left_metal & right_metal))
    union = int(np.count_nonzero(left_metal | right_metal))
    if union == 0:
        return 1.0
    return intersection / union


def structure_scores(recipe: Recipe, private_truth: PrivateTruth) -> tuple[float, float]:
    """TargetError and MetalIoU of the true final grid against the nominal grid."""

    if not isinstance(recipe, Recipe):
        raise ValueError("recipe must be a validated Recipe")
    if not isinstance(private_truth, PrivateTruth):
        raise ValueError("private_truth must be a PrivateTruth")
    nominal = simulate(recipe)
    if private_truth.true_hypothesis is None:
        faulty = nominal.final_grid
    else:
        faulty = simulate(recipe, overrides=private_truth.true_hypothesis).final_grid
    return grid_error(faulty, nominal.final_grid), metal_iou(faulty, nominal.final_grid)


def grade_prediction(fields: Mapping[str, Any], private_truth: PrivateTruth) -> dict[str, Any]:
    """Score one public ranking against private truth.

    ``fields`` carries the ordered candidates and the top-label confidence.
    A failed run counts as a miss. Top-3 uses the first three distinct
    candidates. Parameter error is the mean absolute deviation on the cases
    whose type and step already match, and only those cases enter its
    denominator.
    """

    if not isinstance(private_truth, PrivateTruth):
        raise ValueError("private_truth must be a PrivateTruth")
    reported_case = fields.get("case_id")
    if reported_case is not None and reported_case != private_truth.case_id:
        raise ValueError("report and private truth must share a case_id")

    truth = private_truth.true_hypothesis
    h0_case = truth is None
    truth_type = "H0" if h0_case else truth.fault_type
    failed = bool(fields.get("failed", False))
    if failed:
        return {
            "failed": True,
            "error": None if fields.get("error") is None else str(fields["error"]),
            "top1_hit": False,
            "top3_hit": False,
            "type_hit": False,
            "step_hit": None if h0_case else False,
            "param_abs_error": None,
            "false_alarm": False if h0_case else None,
            "uncertain": False,
            "probe_cost_spent": _optional_cost(fields.get("probe_cost_spent")),
            "elapsed_ms": _optional_elapsed(fields.get("elapsed_ms")),
            "confidence": None,
            "outcome": None,
            "top1_fault_type": None,
            "truth_type": truth_type,
            "status": "failed",
            "ambiguous": False,
        }

    candidates = _distinct(_candidate_tuples(fields.get("candidates")))
    if not candidates:
        raise ValueError("a successful prediction needs at least one candidate")
    top_type, top_step, top_parameters = candidates[0]
    top1 = _matches_truth(top_type, top_step, top_parameters, truth)
    top3 = any(
        _matches_truth(fault_type, step_id, parameters, truth)
        for fault_type, step_id, parameters in candidates
    )
    type_hit = top_type == truth_type
    if h0_case:
        step_hit = None
        param_abs_error = None
        false_alarm = top_type != "H0"
    else:
        step_hit = top_step == truth.step_id
        param_abs_error = _param_abs_error(top_parameters, truth) if type_hit and step_hit else None
        false_alarm = None
    status = str(fields.get("status", "ok"))
    ambiguous = bool(fields.get("ambiguous", False))
    confidence = _confidence(fields.get("confidence"))
    return {
        "failed": False,
        "error": None,
        "top1_hit": top1,
        "top3_hit": top3,
        "type_hit": type_hit,
        "step_hit": step_hit,
        "param_abs_error": param_abs_error,
        "false_alarm": false_alarm,
        "uncertain": ambiguous or status == "out_of_model",
        "probe_cost_spent": _optional_cost(fields.get("probe_cost_spent")),
        "elapsed_ms": _optional_elapsed(fields.get("elapsed_ms")),
        "confidence": confidence,
        "outcome": 1.0 if top1 else 0.0,
        "top1_fault_type": top_type,
        "truth_type": truth_type,
        "status": status,
        "ambiguous": ambiguous,
    }


def score_public_run(
    recipe: Recipe,
    bundle: CaseBundle,
    payloads: Mapping[str, Any],
) -> dict[str, Any]:
    """Grade Full, B0, and B1 for one generated case. Truth is read here."""

    if not isinstance(bundle, CaseBundle):
        raise ValueError("bundle must be a CaseBundle")
    truth = bundle.private_truth
    if set(payloads) != set(METHOD_NAMES):
        raise ValueError("payloads must contain Full, B0, and B1")
    target_error, metal = structure_scores(recipe, truth)
    methods: dict[str, dict[str, Any]] = {}
    for name in METHOD_NAMES:
        payload = payloads[name]
        if isinstance(payload, Exception):
            methods[name] = grade_prediction(
                {"failed": True, "error": f"{type(payload).__name__}: {payload}"},
                truth,
            )
            continue
        fields = _fields_from_payload(payload)
        if fields["case_id"] != truth.case_id:
            raise ValueError("report and private truth must share a case_id")
        methods[name] = grade_prediction(fields, truth)
    hypothesis = truth.true_hypothesis
    return {
        "case_id": truth.case_id,
        "seed": truth.master_seed,
        "category": "NO_FAULT" if hypothesis is None else hypothesis.fault_type,
        "identifiability_tag": truth.identifiability_tag,
        "h0_case": hypothesis is None,
        "target_error": target_error,
        "metal_iou": metal,
        "methods": methods,
    }


def failed_case_row(case_id: str, seed: int, category: str, exc: Exception) -> dict[str, Any]:
    """One case that never produced a public ranking. It stays in the denominator."""

    h0_case = category == "NO_FAULT"
    error = f"{type(exc).__name__}: {exc}"
    methods = {name: _failed_grade(h0_case, category, error) for name in METHOD_NAMES}
    return {
        "case_id": case_id,
        "seed": seed,
        "category": category,
        "identifiability_tag": None,
        "h0_case": h0_case,
        "target_error": None,
        "metal_iou": None,
        "methods": methods,
    }


def summarize_val(cases: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Aggregate VAL case rows. Hit rates carry bootstrap and binomial intervals."""

    rows = [dict(case) for case in cases]
    identifiable = [case for case in rows if case.get("identifiability_tag") == "identifiable"]
    return {
        "calibration": {
            "kind": "top_label",
            "temperature": None,
            "note": (
                "Brier and ECE use the uncalibrated top-candidate relative_weight. "
                "No temperature was fit."
            ),
        },
        "bootstrap": {
            "B": BOOTSTRAP_DRAWS,
            "seed": BOOTSTRAP_SEED,
            "unit": "case",
            "ci": 0.95,
        },
        "n_total": len(rows),
        "n_identifiable": sum(case.get("identifiability_tag") == "identifiable" for case in rows),
        "n_nonidentifiable": sum(
            case.get("identifiability_tag") == "nonidentifiable" for case in rows
        ),
        "n_requires_validation": sum(
            case.get("identifiability_tag") == "requires_validation" for case in rows
        ),
        "n_no_fault": sum(bool(case.get("h0_case")) for case in rows),
        "TargetError": _mean_field(rows, "target_error"),
        "MetalIoU": _mean_field(rows, "metal_iou"),
        "by_method": {name: _method_block(rows, name) for name in METHOD_NAMES},
        "paired": _paired_block(rows),
        "identifiable_subset": _subset_block(identifiable),
        "cases": rows,
    }


def _subset_block(cases: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(cases)
    return {
        "n": n,
        "note": None if n >= 2 else "insufficient sample",
        "by_method": {name: _method_block(cases, name) for name in METHOD_NAMES},
        "paired": _paired_block(cases),
    }


def _method_block(cases: Sequence[Mapping[str, Any]], name: str) -> dict[str, Any]:
    grades = [_method_grade(case, name) for case in cases]
    confidences = [grade["confidence"] for grade in grades if grade["confidence"] is not None]
    outcomes = [grade["outcome"] for grade in grades if grade["outcome"] is not None]
    if confidences:
        brier = brier_score(confidences, outcomes)
        ece = expected_calibration_error(confidences, outcomes)
    else:
        brier = None
        ece = None
    return {
        "n_total": len(grades),
        "n_failed": sum(bool(grade["failed"]) for grade in grades),
        "Top1": _hit_metric(grades, "top1_hit"),
        "Top3": _hit_metric(grades, "top3_hit"),
        "TypeAcc": _rate_metric(grades, "type_hit"),
        "StepAcc": _step_metric(grades),
        "ParamMAE": _param_metric(grades),
        "FalseAlarm": _alarm_metric(grades),
        "InspectCost": _cost_metric(grades),
        "Runtime": _runtime_metric(grades),
        "UncertainRate": _rate_metric(grades, "uncertain"),
        "Brier": brier,
        "ECE": ece,
        "confusion": _confusion(grades),
    }


def _paired_block(cases: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    paired: dict[str, Any] = {}
    for left, right in _PAIRS:
        left_grades = [_method_grade(case, left) for case in cases]
        right_grades = [_method_grade(case, right) for case in cases]
        paired[f"{left}_minus_{right}"] = {
            "Top1": paired_difference_ci(
                _indicator(left_grades, "top1_hit"),
                _indicator(right_grades, "top1_hit"),
            ),
            "Top3": paired_difference_ci(
                _indicator(left_grades, "top3_hit"),
                _indicator(right_grades, "top3_hit"),
            ),
        }
    return paired


def _hit_metric(grades: Sequence[Mapping[str, Any]], key: str) -> dict[str, Any]:
    indicators = _indicator(grades, key)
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


def _rate_metric(grades: Sequence[Mapping[str, Any]], key: str) -> dict[str, Any]:
    hits = sum(bool(grade[key]) for grade in grades)
    n = len(grades)
    return {"hits": hits, "n": n, "rate": None if n == 0 else hits / n}


def _step_metric(grades: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    selected = [grade for grade in grades if grade["step_hit"] is not None]
    hits = sum(bool(grade["step_hit"]) for grade in selected)
    n = len(selected)
    return {"hits": hits, "n": n, "rate": None if n == 0 else hits / n}


def _param_metric(grades: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    errors = [
        float(grade["param_abs_error"]) for grade in grades if grade["param_abs_error"] is not None
    ]
    n = len(errors)
    return {"mean": None if n == 0 else sum(errors) / n, "n": n}


def _alarm_metric(grades: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    selected = [grade for grade in grades if grade["false_alarm"] is not None]
    alarms = sum(bool(grade["false_alarm"]) for grade in selected)
    n = len(selected)
    return {"alarms": alarms, "n": n, "rate": None if n == 0 else alarms / n}


def _cost_metric(grades: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    costs = [
        float(grade["probe_cost_spent"])
        for grade in grades
        if grade["probe_cost_spent"] is not None
    ]
    if not costs:
        return {"mean": None, "median": None, "p25": None, "p75": None, "n": 0}
    values = np.asarray(costs, dtype=np.float64)
    return {
        "mean": float(values.mean()),
        "median": float(np.percentile(values, 50)),
        "p25": float(np.percentile(values, 25)),
        "p75": float(np.percentile(values, 75)),
        "n": int(values.size),
    }


def _runtime_metric(grades: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    elapsed = [float(grade["elapsed_ms"]) for grade in grades if grade["elapsed_ms"] is not None]
    n = len(elapsed)
    return {"mean_elapsed_ms": None if n == 0 else sum(elapsed) / n, "n": n}


def _mean_field(cases: Sequence[Mapping[str, Any]], key: str) -> dict[str, Any]:
    values = [float(case[key]) for case in cases if case.get(key) is not None]
    n = len(values)
    return {"mean": None if n == 0 else sum(values) / n, "n": n}


def _confusion(grades: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    labels = list(CONFUSION_LABELS)
    index = {label: position for position, label in enumerate(labels)}
    counts = [[0 for _ in labels] for _ in labels]
    for grade in grades:
        if grade["failed"] or grade["top1_fault_type"] is None:
            continue
        truth_type = grade["truth_type"]
        predicted = grade["top1_fault_type"]
        if truth_type not in index or predicted not in index:
            raise ValueError(f"confusion labels do not include {truth_type!r} or {predicted!r}")
        counts[index[truth_type]][index[predicted]] += 1
    return {"labels": labels, "counts": counts}


def _indicator(grades: Sequence[Mapping[str, Any]], key: str) -> list[float]:
    return [1.0 if grade[key] else 0.0 for grade in grades]


def _method_grade(case: Mapping[str, Any], name: str) -> Mapping[str, Any]:
    methods = case.get("methods")
    if not isinstance(methods, Mapping) or name not in methods:
        raise ValueError(f"case is missing method {name}")
    grade = methods[name]
    if not isinstance(grade, Mapping):
        raise ValueError(f"method {name} grade must be a mapping")
    return grade


def _fields_from_payload(payload: Any) -> dict[str, Any]:
    if isinstance(payload, DiagnosisReport):
        candidates = [
            (item.fault_type, item.step_id, dict(item.parameters))
            for item in payload.top_candidates
        ]
        return {
            "case_id": payload.case_id,
            "failed": False,
            "candidates": candidates,
            "confidence": float(payload.top_candidates[0].relative_weight),
            "status": payload.status,
            "ambiguous": payload.ambiguous,
            "probe_cost_spent": payload.probe_cost_spent,
            "elapsed_ms": payload.elapsed_ms,
        }
    if isinstance(payload, BaselineReport):
        candidates = [
            (item.fault_type, item.step_id, dict(item.parameters)) for item in payload.ranked
        ]
        return {
            "case_id": payload.case_id,
            "failed": False,
            "candidates": candidates,
            "confidence": float(payload.ranked[0].relative_weight),
            "status": payload.status,
            "ambiguous": payload.ambiguous,
            "probe_cost_spent": payload.probe_cost_spent,
            "elapsed_ms": payload.elapsed_ms,
        }
    raise TypeError("payload must be a diagnosis report, a baseline report, or an exception")


def _failed_grade(h0_case: bool, category: str, error: str) -> dict[str, Any]:
    truth_type = "H0" if h0_case else category
    return {
        "failed": True,
        "error": error,
        "top1_hit": False,
        "top3_hit": False,
        "type_hit": False,
        "step_hit": None if h0_case else False,
        "param_abs_error": None,
        "false_alarm": False if h0_case else None,
        "uncertain": False,
        "probe_cost_spent": None,
        "elapsed_ms": None,
        "confidence": None,
        "outcome": None,
        "top1_fault_type": None,
        "truth_type": truth_type,
        "status": "failed",
        "ambiguous": False,
    }


def _matches_truth(
    fault_type: str,
    step_id: str | None,
    parameters: Mapping[str, int],
    truth: FaultSpec | None,
) -> bool:
    if truth is None:
        return fault_type == "H0" and step_id is None
    return (
        fault_type == truth.fault_type
        and step_id == truth.step_id
        and dict(parameters) == dict(truth.parameters)
    )


def _param_abs_error(parameters: Mapping[str, int], truth: FaultSpec) -> float | None:
    predicted = dict(parameters)
    actual = dict(truth.parameters)
    if set(predicted) != set(actual):
        return None
    if not actual:
        return 0.0
    total = sum(abs(int(predicted[key]) - int(value)) for key, value in actual.items())
    return total / len(actual)


def _candidate_tuples(value: object) -> list[tuple[str, str | None, Mapping[str, int]]]:
    if not isinstance(value, Sequence) or isinstance(value, str | bytes):
        raise ValueError("candidates must be a sequence")
    tuples: list[tuple[str, str | None, Mapping[str, int]]] = []
    for item in value:
        if not isinstance(item, Sequence) or isinstance(item, str | bytes) or len(item) != 3:
            raise ValueError("each candidate is fault_type, step_id, parameters")
        fault_type, step_id, parameters = item
        if not isinstance(fault_type, str) or not isinstance(parameters, Mapping):
            raise ValueError("each candidate is fault_type, step_id, parameters")
        if step_id is not None and not isinstance(step_id, str):
            raise ValueError("step_id must be a string or null")
        tuples.append((fault_type, step_id, parameters))
    return tuples


def _distinct(
    candidates: Sequence[tuple[str, str | None, Mapping[str, int]]],
) -> list[tuple[str, str | None, dict[str, int]]]:
    seen: set[tuple[str, str | None, tuple[tuple[str, int], ...]]] = set()
    chosen: list[tuple[str, str | None, dict[str, int]]] = []
    for fault_type, step_id, parameters in candidates:
        frozen = tuple(sorted((str(key), int(value)) for key, value in dict(parameters).items()))
        key = (fault_type, step_id, frozen)
        if key in seen:
            continue
        seen.add(key)
        chosen.append((fault_type, step_id, dict(parameters)))
        if len(chosen) == 3:
            break
    return chosen


def _confidence(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError("confidence must be a float in [0, 1]")
    confidence = float(value)
    if not np.isfinite(confidence) or confidence < 0.0 or confidence > 1.0:
        raise ValueError("confidence must be a float in [0, 1]")
    return confidence


def _optional_cost(value: object) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError("probe_cost_spent must be a non-negative integer")
    return value


def _optional_elapsed(value: object) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError("elapsed_ms must be finite and non-negative")
    elapsed = float(value)
    if not np.isfinite(elapsed) or elapsed < 0.0:
        raise ValueError("elapsed_ms must be finite and non-negative")
    return elapsed
