"""T20: investigation probes, ranking, counterfactual replay, and reveal."""

from __future__ import annotations

import ast
import os
import shutil
import tempfile
from collections.abc import Iterator
from dataclasses import asdict
from pathlib import Path

import numpy as np
import pytest

from silicon_csi.application import (
    counterfactual_for_candidate,
    inspection_history,
    probe_balance,
    rank_candidates,
    reveal_conclusion,
    run_probe,
    start_investigation,
    submit_conclusion,
)
from silicon_csi.cases.generator import generate_case
from silicon_csi.cases.observation import PROBE_COSTS
from silicon_csi.cases.recipes import load_recipe
from silicon_csi.cases.schema import PrivateTruth
from silicon_csi.cases.storage import (
    load_observations,
    load_private_truth,
    load_public_case,
    load_public_image,
    save_case,
)
from silicon_csi.diagnostics.counterfactual import replay_counterfactual
from silicon_csi.diagnostics.infer import DiagnosisReport, PublicObservations, diagnose
from silicon_csi.evaluation.benchmark import DEV_CATEGORIES, fault_for
from silicon_csi.evaluation.scorer import grade, grade_prediction
from silicon_csi.ui.investigation import _open

PROJECT_ROOT = Path(__file__).resolve().parents[2]
RECIPE_PATH = PROJECT_ROOT / "recipes" / "via_basic_v1.json"
UI_ROOT = PROJECT_ROOT / "src" / "silicon_csi" / "ui"
APP_PATH = PROJECT_ROOT / "app.py"
FORBIDDEN_MODULES = {
    "silicon_csi.evaluation",
    "silicon_csi.evaluation.scorer",
    "silicon_csi.cases.generator",
}
FORBIDDEN_NAMES = {"PrivateTruth", "load_private_truth", "private_truth_path"}


@pytest.fixture
def dev_root() -> Iterator[Path]:
    temp = os.environ["TEMP"]
    with tempfile.TemporaryDirectory(dir=temp, prefix="silicon-csi-t20-") as directory:
        root = Path(directory)
        recipes = root / "recipes"
        recipes.mkdir()
        shutil.copy(RECIPE_PATH, recipes / RECIPE_PATH.name)
        yield root


def _save_dev(root: Path, seed: int = 1) -> str:
    recipe = load_recipe(root / "recipes" / "via_basic_v1.json")
    category = DEV_CATEGORIES[seed % len(DEV_CATEGORIES)]
    fault = fault_for(seed, category, recipe)
    case_id = f"DEV-{seed:03d}"
    generated = generate_case(recipe, case_id, seed, fault)
    save_case(generated.bundle, generated.observations, base=root)
    return case_id


def _prediction_fields(report: DiagnosisReport) -> dict[str, object]:
    candidates = [
        (item.fault_type, item.step_id, dict(item.parameters)) for item in report.top_candidates
    ]
    return {
        "case_id": report.case_id,
        "failed": False,
        "candidates": candidates,
        "confidence": float(report.top_candidates[0].relative_weight),
        "status": report.status,
        "ambiguous": report.ambiguous,
        "probe_cost_spent": report.probe_cost_spent,
        "elapsed_ms": report.elapsed_ms,
    }


def _without_timer(report: DiagnosisReport) -> dict[str, object]:
    payload = report.model_dump(mode="json")
    payload.pop("elapsed_ms")
    return payload


class TestProbeCost:
    def test_balance_drops_only_for_a_requested_probe(self, dev_root: Path) -> None:
        case_id = _save_dev(dev_root)
        session = start_investigation(case_id, dev_root)
        opened = probe_balance(session)
        public_case = load_public_case(case_id, dev_root)

        assert opened["spent"] == 0
        assert opened["remaining"] == opened["inspection_budget"]
        assert opened["inspection_budget"] == public_case.inspection_budget

        ranked = rank_candidates(session)
        assert probe_balance(session) == opened
        counterfactual_for_candidate(session, ranked.top_candidates[0])
        assert probe_balance(session) == opened

        outcome = run_probe(session, "HEIGHT_PROBE", 3)
        charged = probe_balance(session)
        assert outcome["charged"] == PROBE_COSTS["HEIGHT_PROBE"]
        assert opened["remaining"] - charged["remaining"] == PROBE_COSTS["HEIGHT_PROBE"]
        assert charged["spent"] == PROBE_COSTS["HEIGHT_PROBE"]

        repeat = run_probe(session, "HEIGHT_PROBE", 3)
        assert repeat["charged"] == 0
        assert probe_balance(session) == charged

        with pytest.raises(ValueError):
            run_probe(session, "HEIGHT_PROBE", session.width)
        assert probe_balance(session) == charged


class TestCandidateRanking:
    def test_ranking_matches_diagnose_on_a_dev_case(self, dev_root: Path) -> None:
        case_id = _save_dev(dev_root)
        session = start_investigation(case_id, dev_root)
        ranked = rank_candidates(session)

        public_case = load_public_case(case_id, dev_root)
        recipe = load_recipe(dev_root / "recipes" / "via_basic_v1.json")
        expected = diagnose(
            public_case,
            PublicObservations(
                image=load_public_image(public_case, dev_root),
                records=load_observations(public_case, dev_root),
            ),
            recipe=recipe,
        )

        assert _without_timer(ranked) == _without_timer(expected)
        assert ranked.case_id == case_id
        assert probe_balance(session)["spent"] == 0


class TestCounterfactualView:
    def test_numbers_match_a_real_replay(
        self, dev_root: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        seed = 1
        case_id = _save_dev(dev_root, seed)
        recipe = load_recipe(dev_root / "recipes" / "via_basic_v1.json")
        fault = fault_for(seed, DEV_CATEGORIES[seed % len(DEV_CATEGORIES)], recipe)
        assert fault is not None
        candidate = {
            "fault_type": fault.fault_type,
            "step_id": fault.step_id,
            "parameters": dict(fault.parameters),
        }
        session = start_investigation(case_id, dev_root)
        before = probe_balance(session)

        import silicon_csi.diagnostics.counterfactual as counterfactual_module

        calls = {"count": 0}
        real_simulate = counterfactual_module.simulate

        def counting_simulate(*args: object, **kwargs: object):
            calls["count"] += 1
            return real_simulate(*args, **kwargs)

        monkeypatch.setattr(counterfactual_module, "simulate", counting_simulate)
        view = counterfactual_for_candidate(session, candidate)
        assert calls["count"] == 3
        assert probe_balance(session) == before

        public_case = load_public_case(case_id, dev_root)
        direct = replay_counterfactual(
            public_case,
            counterfactual_module.hypothesis_from_mapping(candidate),
            observations=PublicObservations(
                image=load_public_image(public_case, dev_root),
                records=load_observations(public_case, dev_root),
            ),
            recipe=recipe,
        )

        assert view.hypothesis_fit_loss == direct.hypothesis_fit_loss
        assert view.nominal_fit_loss == direct.nominal_fit_loss
        assert view.repair_target_error_before == direct.repair_target_error_before
        assert view.repair_target_error_after == direct.repair_target_error_after
        assert view.delta_error == direct.delta_error
        assert np.array_equal(
            view.candidate_fault_world.final_grid, direct.candidate_fault_world.final_grid
        )
        assert np.array_equal(
            view.candidate_repaired_world.final_grid, direct.candidate_repaired_world.final_grid
        )
        assert np.array_equal(view.design_target.final_grid, direct.design_target.final_grid)
        assert not np.array_equal(
            view.candidate_fault_world.final_grid, view.design_target.final_grid
        )
        assert calls["count"] == 6


class TestReveal:
    def test_reveal_is_refused_until_submit(
        self, dev_root: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        case_id = _save_dev(dev_root)
        session = start_investigation(case_id, dev_root)
        calls: list[str] = []
        real_grade = grade

        def spy(report: DiagnosisReport, truth: PrivateTruth):
            calls.append(report.case_id)
            return real_grade(report, truth)

        monkeypatch.setattr("silicon_csi.application.grade", spy)
        rank_candidates(session)
        run_probe(session, "HEIGHT_PROBE", 3)
        assert calls == []
        with pytest.raises(RuntimeError, match="refused before submit"):
            reveal_conclusion(session)
        assert calls == []

        submit_conclusion(session)
        shown = reveal_conclusion(session)
        assert calls == [case_id]

        truth = load_private_truth(case_id, dev_root)
        report = session.submitted_report
        assert report is not None
        assert shown["grade"] == asdict(grade(report, truth))
        assert shown["score"] == grade_prediction(_prediction_fields(report), truth)
        assert shown["hit"] == shown["grade"]["top1_hit"]
        assert shown["parameter_delta"] == shown["score"]["param_abs_error"]
        hypothesis = truth.true_hypothesis
        expected_fault = "H0" if hypothesis is None else hypothesis.fault_type
        expected_location = None if hypothesis is None else hypothesis.step_id
        assert shown["true_fault"] == expected_fault
        assert shown["location"] == expected_location
        used = sum(1 for row in inspection_history(session) if int(row["cost"]) > 0)
        assert shown["inspections_used"] == used
        assert used == 1


class TestInvestigationPerCase:
    def test_budget_history_and_submit_survive_switching_cases(
        self, dev_root: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        case_a = _save_dev(dev_root, 1)
        case_b = _save_dev(dev_root, 2)
        root = str(dev_root)
        state: dict[str, object] = {}
        monkeypatch.setattr("silicon_csi.ui.investigation.st.session_state", state)

        opened = _open(case_a, root)
        before = probe_balance(opened)
        outcome = run_probe(opened, "HEIGHT_PROBE", 3)
        assert outcome["charged"] == PROBE_COSTS["HEIGHT_PROBE"]
        spent = probe_balance(opened)
        assert spent["remaining"] == before["remaining"] - PROBE_COSTS["HEIGHT_PROBE"]
        history = inspection_history(opened)
        assert any(row["probe"] == "HEIGHT_PROBE" and row["x"] == 3 for row in history)
        ranked = rank_candidates(opened)

        other = _open(case_b, root)
        assert other is not opened
        other_balance = probe_balance(other)

        returned = _open(case_a, root)
        assert returned is opened
        assert probe_balance(returned) == spent
        assert inspection_history(returned) == history
        assert returned.ranking is ranked

        submit_conclusion(returned)
        assert returned.submitted
        assert _open(case_b, root) is other
        assert probe_balance(other) == other_balance
        locked = _open(case_a, root)
        assert locked is opened
        assert locked.submitted
        assert locked.submitted_report is ranked
        with pytest.raises(RuntimeError, match="inspection is closed after submit"):
            run_probe(locked, "HEIGHT_PROBE", 4)
        assert probe_balance(locked) == spent
        assert inspection_history(locked) == history


def _imports(path: Path) -> tuple[set[str], set[str]]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    modules: set[str] = set()
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module)
            names.update(alias.name for alias in node.names)
    return modules, names


class TestUiImports:
    def test_ui_modules_do_not_import_private_truth_or_scorer(self) -> None:
        paths = [APP_PATH, *UI_ROOT.glob("*.py")]
        assert any(path.name == "investigation.py" for path in paths)
        for path in paths:
            modules, names = _imports(path)
            assert modules.isdisjoint(FORBIDDEN_MODULES), path.name
            assert names.isdisjoint(FORBIDDEN_NAMES), path.name
            text = path.read_text(encoding="utf-8")
            assert "PrivateTruth" not in text
            assert "evaluation.scorer" not in text
            assert "data/private" not in text
            assert "data\\private" not in text
