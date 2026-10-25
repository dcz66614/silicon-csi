"""Redacted benchmark summaries omit per-case truth and keep hit counts."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import ModuleType

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
RESULTS_DIR = PROJECT_ROOT / "docs" / "results"
EXPORT_PATH = PROJECT_ROOT / "scripts" / "export_redacted_results.py"


def _export() -> ModuleType:
    spec = importlib.util.spec_from_file_location("export_redacted_results", EXPORT_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError("could not load export_redacted_results")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_redact_report_drops_case_truth_and_adds_binomial_intervals() -> None:
    export = _export()
    report = {
        "split": "TEST",
        "commit": "abc",
        "n_total": 2,
        "seeds": [20000, 20001],
        "cases": [
            {
                "case_id": "TEST-20001",
                "seed": 20000,
                "category": "MASK_SHIFT",
                "identifiability_tag": "identifiable",
                "h0_case": False,
                "methods": {"Full": {"truth_type": "MASK_SHIFT"}},
            }
        ],
        "by_method": {
            "Full": {
                "Top1": {
                    "hits": 2,
                    "n": 2,
                    "rate": 1.0,
                    "low": 1.0,
                    "high": 1.0,
                    "B": 1000,
                    "seed": 20261023,
                    "sufficient": True,
                }
            }
        },
        "full_top1_misses": [{"case_id": "TEST-20001", "seed": 20000, "category": "MASK_SHIFT"}],
        "bootstrap": {"B": 1000, "seed": 20261023, "unit": "case", "ci": 0.95},
    }
    redacted = export.redact_report(report, "data/results/test_report/report.json")
    text = json.dumps(redacted)
    assert "cases" not in redacted
    assert "seeds" not in redacted
    assert "TEST-20001" not in text
    assert "MASK_SHIFT" not in text
    assert redacted["full_top1_miss_count"] == 1
    assert redacted["bootstrap"]["seed"] == 20261023
    top1 = redacted["by_method"]["Full"]["Top1"]
    assert top1["low"] == 1.0
    assert top1["high"] == 1.0
    assert top1["wilson"]["low"] < 1.0
    assert top1["clopper_pearson"]["low"] < 1.0
    assert top1["wilson"]["high"] == pytest.approx(1.0)
    export.assert_redacted(redacted)


def test_committed_summaries_stay_redacted() -> None:
    export = _export()
    expected = {
        "test_v2.json": "6e301a75007e626c18346a8c3a6e81565094b6e3",
        "test_v1.json": "a6bad30a3975bfe38f12d393720555eb77b83e99",
        "val.json": "6e301a75007e626c18346a8c3a6e81565094b6e3",
    }
    for name, commit in expected.items():
        path = RESULTS_DIR / name
        report = json.loads(path.read_text(encoding="utf-8"))
        export.assert_redacted(report)
        assert report["commit"] == commit
        assert report["n_total"] == 100
        top1 = report["by_method"]["Full"]["Top1"]
        assert top1["hits"] == 100
        assert top1["wilson"]["low"] < 1.0
        assert top1["clopper_pearson"]["low"] < 1.0
        assert "docs/results" not in report["redacted_from"]
