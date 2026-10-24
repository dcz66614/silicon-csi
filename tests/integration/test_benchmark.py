"""T12: batch-generate the fixed DEV set and verify its public outputs."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from silicon_csi.cases.storage import (
    load_observations,
    load_private_truth,
    load_public_case,
    private_truth_path,
    public_case_path,
)
from silicon_csi.evaluation import benchmark

PRIVATE_FIELDS = (
    "true_hypothesis",
    "master_seed",
    "fault_seed",
    "golden_final_grid_sha256",
    "faulty_final_grid_sha256",
)


@pytest.fixture(scope="module")
def batch(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, dict[str, Any]]:
    base = tmp_path_factory.mktemp("dev-batch")
    summary = benchmark.generate_dev_cases(base)
    return base, summary


def test_batch_writes_fifty_cases_with_the_fixed_dev_seeds(
    batch: tuple[Path, dict[str, Any]],
) -> None:
    base, summary = batch

    assert summary["split"] == "DEV"
    assert summary["seeds"] == list(range(50))
    assert summary["total_cases"] == 50
    assert summary["generated_cases"] == 50
    assert summary["invalid_cases"] == 0
    assert summary["invalid_case_ids"] == []

    case_ids = [case["case_id"] for case in summary["cases"]]
    assert case_ids == [f"DEV-{seed:03d}" for seed in range(50)]
    for case_id in case_ids:
        assert public_case_path(case_id, base).is_file()
        assert private_truth_path(case_id, base).is_file()
        assert (public_case_path(case_id, base).parent / "observed_lowres.png").is_file()
        assert (public_case_path(case_id, base).parent / "observations.jsonl").is_file()


def test_category_and_fault_proportions_match_the_generated_cases(
    batch: tuple[Path, dict[str, Any]],
) -> None:
    _, summary = batch

    counts = summary["category_counts"]
    assert set(counts) == set(benchmark.DEV_CATEGORIES)
    assert sum(counts.values()) == summary["generated_cases"]
    for category in benchmark.DEV_CATEGORIES:
        assert counts[category] == 10
        assert summary["category_proportions"][category] == pytest.approx(
            counts[category] / summary["generated_cases"]
        )

    fault_total = sum(counts[category] for category in benchmark.FAULT_CATEGORIES)
    assert fault_total == 40
    for category in benchmark.FAULT_CATEGORIES:
        assert summary["fault_proportions"][category] == pytest.approx(
            counts[category] / fault_total
        )
    assert sum(summary["fault_proportions"].values()) == pytest.approx(1.0)


def test_particle_block_widths_use_the_diagnosis_grid(
    batch: tuple[Path, dict[str, Any]],
) -> None:
    base, summary = batch

    particle_cases = [case for case in summary["cases"] if case["category"] == "PARTICLE_BLOCK"]
    assert particle_cases
    for case in particle_cases:
        truth = load_private_truth(case["case_id"], base)
        parameters = truth.true_hypothesis.parameters
        assert parameters["x_end"] - parameters["x_start"] in {2, 4, 6}


def test_each_fault_case_reports_whether_public_observations_changed(
    batch: tuple[Path, dict[str, Any]],
) -> None:
    base, summary = batch

    fault_cases = [
        case for case in summary["cases"] if case["category"] in benchmark.FAULT_CATEGORIES
    ]
    no_fault_cases = [case for case in summary["cases"] if case["category"] == "NO_FAULT"]
    assert len(fault_cases) == 40
    assert len(no_fault_cases) == 10
    assert all(case["observable"] is None for case in no_fault_cases)
    assert all(isinstance(case["observable"], bool) for case in fault_cases)

    observability = summary["observability"]
    assert observability["evaluated_cases"] == len(fault_cases)
    assert observability["not_applicable_cases"] == len(no_fault_cases)
    assert observability["observable_cases"] == sum(int(case["observable"]) for case in fault_cases)
    assert observability["not_observable_cases"] == sum(
        int(not case["observable"]) for case in fault_cases
    )
    for category in benchmark.FAULT_CATEGORIES:
        bucket = observability["by_category"][category]
        assert bucket["evaluated"] == sum(case["category"] == category for case in fault_cases)
        assert bucket["observable"] + bucket["not_observable"] == bucket["evaluated"]

    summary_path = base / benchmark.SUMMARY_RELATIVE_PATH
    assert json.loads(summary_path.read_text(encoding="utf-8")) == summary


def test_public_case_files_contain_no_private_truth_fields(
    batch: tuple[Path, dict[str, Any]],
) -> None:
    base, summary = batch

    assert set(summary).isdisjoint(PRIVATE_FIELDS)
    for case in summary["cases"]:
        case_id = case["case_id"]
        public_text = public_case_path(case_id, base).read_text(encoding="utf-8")
        payload = json.loads(public_text)
        assert set(payload).isdisjoint(PRIVATE_FIELDS)
        assert set(payload["simulation"]) == {"width", "height", "substrate_start_z"}

        observations_text = (
            public_case_path(case_id, base).parent / "observations.jsonl"
        ).read_text(encoding="utf-8")
        for private_field in PRIVATE_FIELDS:
            assert private_field not in public_text
            assert private_field not in observations_text
        assert "seed" not in public_text
        assert "data/private" not in public_text
        assert "data\\private" not in public_text

        public = load_public_case(case_id, base)
        truth = load_private_truth(case_id, base)
        assert public.case_id == truth.case_id == case_id
        records = load_observations(public, base)
        assert records


def test_invalid_generation_is_counted_and_does_not_stop_the_batch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = benchmark.generate_case

    def fail_first_case(*args: Any, **kwargs: Any) -> Any:
        if args[2] == 0:
            raise ValueError("synthetic invalid case")
        return original(*args, **kwargs)

    monkeypatch.setattr(benchmark, "generate_case", fail_first_case)
    summary = benchmark.generate_dev_cases(tmp_path)

    assert summary["total_cases"] == 50
    assert summary["generated_cases"] == 49
    assert summary["invalid_cases"] == 1
    assert summary["invalid_case_ids"] == ["DEV-000"]
    assert "DEV-000" not in [case["case_id"] for case in summary["cases"]]
    assert not public_case_path("DEV-000", tmp_path).exists()
    assert public_case_path("DEV-001", tmp_path).is_file()


def test_cli_dev_batch_writes_the_summary(tmp_path: Path) -> None:
    from silicon_csi.cli import main

    out = tmp_path / "new-root"
    assert not out.exists()
    assert main(["dev-batch", "--out", str(out)]) == 0
    summary = json.loads((out / benchmark.SUMMARY_RELATIVE_PATH).read_text(encoding="utf-8"))
    assert summary["generated_cases"] == 50
    assert summary["invalid_cases"] == 0
