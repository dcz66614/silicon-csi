"""T18: VAL benchmark report. T23 prepares the frozen TEST range without scoring it."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from silicon_csi.cli import main
from silicon_csi.evaluation.benchmark import (
    load_bench_config,
    prepare_test_run,
    prepare_val_run,
    run_val_benchmark,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
VAL_CONFIG = PROJECT_ROOT / "configs" / "bench_val.yaml"
TEST_CONFIG = PROJECT_ROOT / "configs" / "bench_test.yaml"
METHOD_FIELDS = {
    "Brier",
    "ECE",
    "FalseAlarm",
    "InspectCost",
    "ParamMAE",
    "Runtime",
    "StepAcc",
    "Top1",
    "Top3",
    "TypeAcc",
    "UncertainRate",
    "confusion",
    "n_failed",
    "n_total",
}


def test_val_config_is_the_only_accepted_split() -> None:
    prepared = prepare_val_run(load_bench_config(VAL_CONFIG))
    assert prepared["seeds"] == tuple(range(10_000, 10_100))
    assert prepared["max_simulations"] == 300
    with pytest.raises(ValueError, match="TEST"):
        prepare_val_run(load_bench_config(TEST_CONFIG))


def test_frozen_test_config_is_prepared_and_a_retuned_config_is_refused(tmp_path: Path) -> None:
    prepared = prepare_test_run(load_bench_config(TEST_CONFIG))
    assert prepared["seeds"] == tuple(range(20_000, 20_100))
    assert prepared["max_simulations"] == 300
    tampered = tmp_path / "bench_test_open.yaml"
    tampered.write_text(
        TEST_CONFIG.read_text(encoding="utf-8").replace(
            "max_simulations: 300",
            "max_simulations: 1",
            1,
        ),
        encoding="utf-8",
    )
    out = tmp_path / "out"
    code = main(["benchmark", "--config", str(tampered), "--out", str(out)])
    assert code == 2
    assert not out.exists()


def test_val_benchmark_report_on_two_cases(tmp_path: Path) -> None:
    summary = run_val_benchmark(VAL_CONFIG, tmp_path, seeds=(10_000, 10_001))
    report_path = tmp_path / "report.json"
    assert report_path.is_file()
    written = json.loads(report_path.read_text(encoding="utf-8"))

    assert summary["split"] == "VAL"
    assert summary["n_total"] == 2
    assert summary["n_no_fault"] == 1
    assert summary["seeds"] == [10_000, 10_001]
    tags = [case["identifiability_tag"] for case in summary["cases"]]
    assert summary["n_identifiable"] == tags.count("identifiable")
    assert summary["n_nonidentifiable"] == tags.count("nonidentifiable")
    assert summary["n_requires_validation"] == 0
    assert set(tags) <= {"identifiable", "nonidentifiable"}
    assert [case["case_id"] for case in summary["cases"]] == ["VAL-001", "VAL-002"]
    for case in summary["cases"]:
        assert str(case["seed"]) not in case["case_id"]
        assert case["seed"] in summary["seeds"]
    assert summary["bootstrap"] == {"B": 1000, "seed": 20261023, "unit": "case", "ci": 0.95}
    assert summary["calibration"]["temperature"] is None
    if (PROJECT_ROOT / ".git").exists():
        assert re.fullmatch(r"[0-9a-f]{40}", summary["commit"])
    else:
        assert summary["commit"] == "unknown"
    subset = summary["identifiable_subset"]
    if summary["n_identifiable"] >= 2:
        assert subset["note"] is None
        assert subset["by_method"]["Full"]["Top1"]["low"] is not None
    else:
        assert subset["note"] == "insufficient sample"
        assert subset["by_method"]["Full"]["Top1"]["low"] is None
    assert set(summary["methods"]) == {"Full", "B0", "B1"}
    assert set(summary["paired"]) == {"Full_minus_B0", "Full_minus_B1", "B1_minus_B0"}
    for name in ("Full", "B0", "B1"):
        block = summary["by_method"][name]
        assert METHOD_FIELDS <= set(block)
        assert block["n_total"] == 2
        assert block["Top1"]["n"] == 2
        assert block["Top1"]["seed"] == 20261023
        assert block["Top1"]["B"] == 1000
        assert block["Top1"]["low"] <= block["Top1"]["rate"] <= block["Top1"]["high"]
        assert block["Top3"]["low"] <= block["Top3"]["rate"] <= block["Top3"]["high"]
    assert summary["by_method"]["B0"]["InspectCost"]["mean"] == 0.0
    assert summary["by_method"]["B1"]["InspectCost"]["mean"] == 0.0
    assert 0.0 <= summary["TargetError"]["mean"] <= 1.0
    assert 0.0 <= summary["MetalIoU"]["mean"] <= 1.0
    assert {case["seed"] for case in summary["cases"]} == {10_000, 10_001}
    assert all(10_000 <= case["seed"] <= 10_099 for case in summary["cases"])

    text = report_path.read_text(encoding="utf-8")
    assert "true_hypothesis" not in text
    assert "master_seed" not in text
    assert written["n_total"] == 2
    assert written["by_method"]["Full"]["Top1"]["seed"] == 20261023
    assert "report_path" not in written
