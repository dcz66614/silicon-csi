"""T18: scorer metrics on hand-built rankings, plus grid error and metal IoU."""

from __future__ import annotations

import numpy as np
import pytest

from silicon_csi.cases.schema import FaultSpec, PrivateTruth
from silicon_csi.core.materials import Material
from silicon_csi.evaluation.scorer import (
    grade_prediction,
    grid_error,
    metal_iou,
    summarize_val,
)

VALID_HASH = "sha256:" + "ab" * 32


def _truth(
    case_id: str,
    hypothesis: FaultSpec | None,
    tag: str,
    seed: int,
) -> PrivateTruth:
    return PrivateTruth(
        case_id=case_id,
        true_hypothesis=hypothesis,
        master_seed=seed,
        identifiability_tag=tag,
        golden_final_grid_sha256=VALID_HASH,
        faulty_final_grid_sha256=VALID_HASH,
    )


def _fields(
    case_id: str, candidates: list[tuple[str, str | None, dict[str, int]]], **overrides: object
) -> dict:
    payload: dict[str, object] = {
        "case_id": case_id,
        "failed": False,
        "candidates": candidates,
        "confidence": 0.5,
        "status": "ok",
        "ambiguous": False,
        "probe_cost_spent": 0,
        "elapsed_ms": 1.0,
    }
    payload.update(overrides)
    return payload


def _case(
    case_id: str,
    seed: int,
    category: str,
    tag: str | None,
    h0_case: bool,
    target_error: float | None,
    metal: float | None,
    methods: dict[str, dict[str, object]],
) -> dict[str, object]:
    return {
        "case_id": case_id,
        "seed": seed,
        "category": category,
        "identifiability_tag": tag,
        "h0_case": h0_case,
        "target_error": target_error,
        "metal_iou": metal,
        "methods": methods,
    }


def test_grade_prediction_counts_exact_hits_and_distinct_top3() -> None:
    truth = _truth(
        "CASE-A",
        FaultSpec(step_id="S03", fault_type="MASK_SHIFT", parameters={"mask_shift": 6}),
        "identifiable",
        1,
    )
    exact = grade_prediction(
        _fields("CASE-A", [("MASK_SHIFT", "S03", {"mask_shift": 6})], confidence=0.8),
        truth,
    )
    assert exact["top1_hit"] is True
    assert exact["top3_hit"] is True
    assert exact["type_hit"] is True
    assert exact["step_hit"] is True
    assert exact["param_abs_error"] == 0.0
    assert exact["false_alarm"] is None

    buried = grade_prediction(
        _fields(
            "CASE-A",
            [
                ("OVERETCH", "S04", {"extra_depth": 2}),
                ("OVERETCH", "S04", {"extra_depth": 2}),
                ("MASK_SHIFT", "S03", {"mask_shift": 4}),
                ("MASK_SHIFT", "S03", {"mask_shift": 6}),
            ],
        ),
        truth,
    )
    assert buried["top1_hit"] is False
    assert buried["top3_hit"] is True
    assert buried["type_hit"] is False
    assert buried["step_hit"] is False
    assert buried["param_abs_error"] is None

    with pytest.raises(ValueError, match="case_id"):
        grade_prediction(_fields("CASE-OTHER", [("H0", None, {})]), truth)


def test_parameter_error_step_and_false_alarm() -> None:
    particle = _truth(
        "CASE-P",
        FaultSpec(
            step_id="S04",
            fault_type="PARTICLE_BLOCK",
            parameters={"x_start": 10, "x_end": 16},
        ),
        "identifiable",
        2,
    )
    close = grade_prediction(
        _fields("CASE-P", [("PARTICLE_BLOCK", "S04", {"x_start": 12, "x_end": 14})]),
        particle,
    )
    assert close["type_hit"] is True
    assert close["step_hit"] is True
    assert close["top1_hit"] is False
    assert close["param_abs_error"] == pytest.approx(2.0)

    wrong_step = grade_prediction(
        _fields("CASE-P", [("PARTICLE_BLOCK", "S06", {"x_start": 12, "x_end": 14})]),
        particle,
    )
    assert wrong_step["step_hit"] is False
    assert wrong_step["param_abs_error"] is None

    no_fault = _truth("CASE-H", None, "nonidentifiable", 3)
    alarm = grade_prediction(
        _fields("CASE-H", [("MASK_SHIFT", "S03", {"mask_shift": 3})]),
        no_fault,
    )
    assert alarm["false_alarm"] is True
    assert alarm["top1_hit"] is False
    assert alarm["step_hit"] is None

    accepted = grade_prediction(_fields("CASE-H", [("H0", None, {})]), no_fault)
    assert accepted["false_alarm"] is False
    assert accepted["top1_hit"] is True

    failed = grade_prediction(
        _fields("CASE-H", [], failed=True, error="RuntimeError: boom"), no_fault
    )
    assert failed["failed"] is True
    assert failed["top1_hit"] is False
    assert failed["false_alarm"] is False
    assert failed["outcome"] is None
    assert failed["uncertain"] is False


def test_uncertain_follows_ambiguous_and_out_of_model() -> None:
    truth = _truth("CASE-U", None, "identifiable", 4)
    out_of_model = grade_prediction(
        _fields("CASE-U", [("H0", None, {})], status="out_of_model"),
        truth,
    )
    assert out_of_model["uncertain"] is True
    undetermined = grade_prediction(
        _fields("CASE-U", [("H0", None, {})], status="undetermined"),
        truth,
    )
    assert undetermined["uncertain"] is False
    ambiguous = grade_prediction(
        _fields("CASE-U", [("H0", None, {})], ambiguous=True),
        truth,
    )
    assert ambiguous["uncertain"] is True


def test_summary_metrics_and_bootstrap_are_fixed() -> None:
    mask = FaultSpec(step_id="S03", fault_type="MASK_SHIFT", parameters={"mask_shift": 6})
    under = FaultSpec(step_id="S06", fault_type="UNDERDEPOSIT", parameters={"delta": 5})
    truths = {
        "A": _truth("A", mask, "identifiable", 1),
        "B": _truth("B", mask, "identifiable", 2),
        "C": _truth("C", None, "nonidentifiable", 3),
        "D": _truth("D", under, "requires_validation", 4),
        "E": _truth("E", None, "identifiable", 5),
    }
    full_fields = {
        "A": _fields(
            "A",
            [("MASK_SHIFT", "S03", {"mask_shift": 6})],
            confidence=0.9,
            probe_cost_spent=4,
            elapsed_ms=10.0,
        ),
        "B": _fields(
            "B",
            [
                ("OVERETCH", "S04", {"extra_depth": 2}),
                ("MASK_SHIFT", "S03", {"mask_shift": 4}),
                ("MASK_SHIFT", "S03", {"mask_shift": 6}),
            ],
            confidence=0.4,
            probe_cost_spent=0,
            elapsed_ms=20.0,
        ),
        "C": _fields(
            "C",
            [("MASK_SHIFT", "S03", {"mask_shift": 3})],
            confidence=0.2,
            probe_cost_spent=1,
            elapsed_ms=30.0,
        ),
        "D": _fields(
            "D",
            [("UNDERDEPOSIT", "S06", {"delta": 7})],
            confidence=0.6,
            ambiguous=True,
            probe_cost_spent=8,
            elapsed_ms=40.0,
        ),
        "E": _fields(
            "E",
            [],
            failed=True,
            error="RuntimeError: boom",
            probe_cost_spent=None,
            elapsed_ms=None,
        ),
    }
    miss = {
        "A": _fields("A", [("H0", None, {})], confidence=0.1),
        "B": _fields("B", [("H0", None, {})], confidence=0.1),
        "C": _fields("C", [("MASK_SHIFT", "S03", {"mask_shift": 3})], confidence=0.1),
        "D": _fields("D", [("H0", None, {})], confidence=0.1),
        "E": _fields(
            "E",
            [],
            failed=True,
            error="RuntimeError: boom",
            probe_cost_spent=None,
            elapsed_ms=None,
        ),
    }
    order = ("A", "B", "C", "D", "E")
    categories = {
        "A": "MASK_SHIFT",
        "B": "MASK_SHIFT",
        "C": "NO_FAULT",
        "D": "UNDERDEPOSIT",
        "E": "NO_FAULT",
    }
    targets = {"A": 0.1, "B": 0.2, "C": 0.0, "D": 0.4, "E": 0.0}
    metals = {"A": 0.5, "B": 0.25, "C": 1.0, "D": 0.0, "E": 1.0}
    cases = []
    for key in order:
        truth = truths[key]
        cases.append(
            _case(
                key,
                truth.master_seed,
                categories[key],
                truth.identifiability_tag,
                truth.true_hypothesis is None,
                targets[key],
                metals[key],
                {
                    "Full": grade_prediction(full_fields[key], truth),
                    "B0": grade_prediction(miss[key], truth),
                    "B1": grade_prediction(miss[key], truth),
                },
            )
        )

    summary = summarize_val(cases)
    again = summarize_val(cases)
    full = summary["by_method"]["Full"]
    assert full == again["by_method"]["Full"]
    assert summary["n_total"] == 5
    assert summary["n_identifiable"] == 3
    assert summary["n_nonidentifiable"] == 1
    assert summary["n_requires_validation"] == 1
    assert summary["n_no_fault"] == 2
    assert full["n_failed"] == 1
    assert full["Top1"]["hits"] == 1
    assert full["Top1"]["rate"] == pytest.approx(0.2)
    assert full["Top1"]["seed"] == 20261023
    assert full["Top1"]["B"] == 1000
    assert full["Top1"]["sufficient"] is True
    assert full["Top1"]["low"] <= full["Top1"]["rate"] <= full["Top1"]["high"]
    assert full["Top1"]["wilson"]["low"] <= full["Top1"]["rate"] <= full["Top1"]["wilson"]["high"]
    assert (
        full["Top1"]["clopper_pearson"]["low"]
        <= full["Top1"]["rate"]
        <= full["Top1"]["clopper_pearson"]["high"]
    )
    assert full["Top3"]["hits"] == 2
    assert full["Top3"]["rate"] == pytest.approx(0.4)
    assert full["TypeAcc"]["rate"] == pytest.approx(0.4)
    assert full["StepAcc"]["hits"] == 2
    assert full["StepAcc"]["n"] == 3
    assert full["StepAcc"]["rate"] == pytest.approx(2 / 3)
    assert full["ParamMAE"]["n"] == 2
    assert full["ParamMAE"]["mean"] == pytest.approx(1.0)
    assert full["FalseAlarm"]["alarms"] == 1
    assert full["FalseAlarm"]["n"] == 2
    assert full["FalseAlarm"]["rate"] == pytest.approx(0.5)
    assert full["UncertainRate"]["rate"] == pytest.approx(0.2)
    assert full["InspectCost"]["mean"] == pytest.approx(3.25)
    assert full["InspectCost"]["n"] == 4
    costs = np.array([4.0, 0.0, 1.0, 8.0])
    assert full["InspectCost"]["median"] == pytest.approx(float(np.percentile(costs, 50)))
    assert full["InspectCost"]["p25"] == pytest.approx(float(np.percentile(costs, 25)))
    assert full["InspectCost"]["p75"] == pytest.approx(float(np.percentile(costs, 75)))
    assert full["Runtime"]["mean_elapsed_ms"] == pytest.approx(25.0)
    assert full["Brier"] == pytest.approx(0.1425)
    assert full["ECE"] == pytest.approx(0.325)
    assert summary["TargetError"]["mean"] == pytest.approx(0.14)
    assert summary["MetalIoU"]["mean"] == pytest.approx(0.55)
    assert summary["paired"]["Full_minus_B0"]["Top1"]["mean"] == pytest.approx(0.2)
    assert summary["paired"]["Full_minus_B0"]["Top1"]["seed"] == 20261023
    labels = full["confusion"]["labels"]
    counts = full["confusion"]["counts"]
    assert counts[labels.index("H0")][labels.index("MASK_SHIFT")] == 1
    assert counts[labels.index("MASK_SHIFT")][labels.index("MASK_SHIFT")] == 1
    assert counts[labels.index("MASK_SHIFT")][labels.index("OVERETCH")] == 1
    assert counts[labels.index("UNDERDEPOSIT")][labels.index("UNDERDEPOSIT")] == 1
    assert sum(sum(row) for row in counts) == 4

    subset = summary["identifiable_subset"]
    assert subset["n"] == 3
    assert subset["note"] is None
    assert subset["by_method"]["Full"]["Top1"]["rate"] == pytest.approx(1 / 3)

    empty = summarize_val([])
    assert empty["identifiable_subset"]["n"] == 0
    assert empty["identifiable_subset"]["note"] == "insufficient sample"
    assert empty["by_method"]["Full"]["Top1"]["low"] is None


def test_grid_error_and_metal_iou() -> None:
    left = np.zeros((2, 2), dtype=np.uint8)
    right = left.copy()
    right[0, 0] = 1
    assert grid_error(left, left) == 0.0
    assert grid_error(left, right) == pytest.approx(0.25)
    with pytest.raises(ValueError, match="shape"):
        grid_error(left, np.zeros((2, 3), dtype=np.uint8))

    metal = int(Material.METAL)
    none = np.zeros((2, 2), dtype=np.uint8)
    assert metal_iou(none, none) == 1.0
    one = none.copy()
    one[0, 0] = metal
    assert metal_iou(one, none) == 0.0
    other = none.copy()
    other[0, 0] = metal
    other[1, 0] = metal
    both = none.copy()
    both[0, 0] = metal
    both[0, 1] = metal
    assert metal_iou(both, other) == pytest.approx(1 / 3)
    with pytest.raises(ValueError, match="shape"):
        metal_iou(none, np.zeros((1, 2), dtype=np.uint8))
