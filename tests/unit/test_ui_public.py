"""T19: plot grid, nominal timeline frames, and public Home summaries."""

from __future__ import annotations

import ast
import json
import os
from pathlib import Path

import numpy as np
import pytest
from PIL import Image
from pydantic import ValidationError

from silicon_csi.application import (
    case_index,
    frame_labels,
    public_observation_grid,
    recent_case_summaries,
    snapshot_overview,
    summary_from_public_file,
    timeline_frames,
)
from silicon_csi.cases.generator import generate_case
from silicon_csi.cases.recipes import load_recipe
from silicon_csi.cases.schema import FaultSpec, Recipe
from silicon_csi.cases.storage import save_case
from silicon_csi.core.materials import MATERIAL_NAMES
from silicon_csi.core.simulator import simulate
from silicon_csi.core.state import surface_z
from silicon_csi.reporting.plots import WATERMARK, plot_grid

PROJECT_ROOT = Path(__file__).resolve().parents[2]
RECIPE_PATH = PROJECT_ROOT / "recipes" / "via_basic_v1.json"
SOURCE_ROOT = PROJECT_ROOT / "src" / "silicon_csi"
UI_ROOT = SOURCE_ROOT / "ui"
PUBLIC_SUMMARY_KEYS = {
    "case_id",
    "recipe_id",
    "recipe_hash",
    "width",
    "height",
    "substrate_start_z",
    "inspection_budget",
    "allowed_probes",
    "image_shape",
}
TRUTH_FIELDS = {
    "true_hypothesis",
    "master_seed",
    "fault_seed",
    "golden_final_grid_sha256",
    "faulty_final_grid_sha256",
    "identifiability_tag",
    "fault_type",
    "private_truth",
}
FORBIDDEN_MODULES = {
    "silicon_csi.evaluation",
    "silicon_csi.evaluation.scorer",
    "silicon_csi.cases.generator",
}
FORBIDDEN_NAMES = {"PrivateTruth", "load_private_truth", "private_truth_path"}


def _spy_reads(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    opened: list[str] = []
    real_read_text = Path.read_text
    real_image_open = Image.open

    def spy_text(self: Path, *args: object, **kwargs: object) -> str:
        opened.append(str(self))
        return real_read_text(self, *args, **kwargs)

    def spy_image(path: object, *args: object, **kwargs: object):
        opened.append(str(path))
        return real_image_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", spy_text)
    monkeypatch.setattr(Image, "open", spy_image)
    return opened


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


class TestPlotGrid:
    def test_cells_match_a_snapshot_grid(self) -> None:
        snapshot = simulate(load_recipe(RECIPE_PATH)).snapshots[2]
        figure = plot_grid(snapshot.grid, title="oxide")

        drawn = np.asarray(figure.data[0].z)
        assert drawn.shape == snapshot.grid.shape
        assert np.array_equal(drawn, snapshot.grid)
        assert np.array_equal(
            np.asarray(figure.data[0].customdata),
            np.asarray(MATERIAL_NAMES, dtype=object)[snapshot.grid],
        )
        assert list(figure.data[0].colorbar.ticktext) == list(MATERIAL_NAMES)
        hover = figure.data[0].hovertemplate
        if isinstance(hover, tuple | list):
            hover = hover[0]
        assert "material=%{customdata}" in str(hover)
        assert figure.layout.yaxis.autorange == "reversed"
        assert figure.layout.yaxis.scaleanchor == "x"
        assert any(WATERMARK in str(annotation.text) for annotation in figure.layout.annotations)

    def test_invalid_material_code_is_rejected(self) -> None:
        grid = np.array([[0, 9]], dtype=np.uint8)
        with pytest.raises(ValueError, match="invalid material"):
            plot_grid(grid)


class TestTimelineFrames:
    def test_golden_frames_equal_simulate_snapshots(self) -> None:
        recipe = load_recipe(RECIPE_PATH)
        result = simulate(recipe)
        frames = timeline_frames(recipe)
        labels = frame_labels(result)

        assert len(frames) == len(result.snapshots) == len(labels) == len(recipe.steps) + 1
        for frame, snapshot in zip(frames, result.snapshots, strict=True):
            assert frame.shape == snapshot.grid.shape
            assert np.array_equal(frame, snapshot.grid)
        assert labels[0] == "initial"
        assert [label.split()[0] for label in labels[1:]] == [step.id for step in recipe.steps]

        overview = snapshot_overview(frames[2], frames[1])
        expected_changed = int(
            np.count_nonzero(result.snapshots[2].grid != result.snapshots[1].grid)
        )
        expected_thickness = float(np.mean(frames[2].shape[0] - surface_z(frames[2])))
        assert overview["changed_cells"] == expected_changed
        assert overview["mean_solid_thickness_cells"] == pytest.approx(expected_thickness)
        assert snapshot_overview(frames[0], None)["changed_cells"] is None

    def test_timeline_frames_reject_a_non_recipe(self) -> None:
        with pytest.raises(ValueError, match="Recipe"):
            timeline_frames("via_basic_v1")  # type: ignore[arg-type]

    def test_overview_rejects_a_shape_mismatch(self) -> None:
        frame = timeline_frames(load_recipe(RECIPE_PATH))[0]
        other = np.zeros((2, 2), dtype=np.uint8)
        with pytest.raises(ValueError, match="shape"):
            snapshot_overview(frame, other)


class TestHomeCaseSummaries:
    @pytest.fixture
    def recipe(self) -> Recipe:
        return load_recipe(RECIPE_PATH)

    def test_recent_summaries_read_only_public_files(
        self, recipe: Recipe, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        ids = [f"CASE-10{index}" for index in range(1, 7)]
        for index, case_id in enumerate(ids):
            generated = generate_case(recipe, case_id, 31000 + index)
            stored = save_case(generated.bundle, generated.observations, base=tmp_path)
            stamp = 1_700_000_000_000_000_000 + index * 1_000_000_000
            os.utime(stored.public_case, ns=(stamp, stamp))

        opened = _spy_reads(monkeypatch)
        cases, rejected = recent_case_summaries(tmp_path, limit=5)

        assert rejected == []
        assert [row["case_id"] for row in cases] == list(reversed(ids[-5:]))
        assert "CASE-101" not in [row["case_id"] for row in cases]
        assert opened
        for path in opened:
            parts = Path(path).parts
            assert "private" not in parts
            assert path.endswith("public.json")
        for row in cases:
            assert set(row) == PUBLIC_SUMMARY_KEYS
            assert set(row).isdisjoint(TRUTH_FIELDS)

    def test_summary_omits_a_real_fault_label(
        self, recipe: Recipe, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fault = FaultSpec(step_id="S03", fault_type="MASK_SHIFT", parameters={"mask_shift": 4})
        generated = generate_case(recipe, "CASE-201", 32001, fault)
        stored = save_case(generated.bundle, generated.observations, base=tmp_path)
        private_text = stored.private_truth.read_text(encoding="utf-8")
        assert "MASK_SHIFT" in private_text

        opened = _spy_reads(monkeypatch)
        cases, rejected = recent_case_summaries(tmp_path)

        rendered = json.dumps(cases)
        assert rejected == []
        assert "MASK_SHIFT" not in rendered
        assert "master_seed" not in rendered
        assert set(cases[0]).isdisjoint(TRUTH_FIELDS)
        assert all("private" not in Path(path).parts for path in opened)

        observed = public_observation_grid("CASE-201", tmp_path)
        assert np.array_equal(observed, generated.observations.image)
        assert all("private" not in Path(path).parts for path in opened)

    def test_truth_fields_in_public_json_are_rejected(self, recipe: Recipe, tmp_path: Path) -> None:
        generated = generate_case(recipe, "CASE-202", 32002)
        stored = save_case(generated.bundle, generated.observations, base=tmp_path)
        payload = json.loads(stored.public_case.read_text(encoding="utf-8"))
        payload["true_hypothesis"] = {
            "step_id": "S03",
            "fault_type": "MASK_SHIFT",
            "parameters": {"mask_shift": 4},
        }
        payload["master_seed"] = 7
        bad_dir = tmp_path / "data" / "cases" / "CASE-BAD"
        bad_dir.mkdir()
        bad_file = bad_dir / "public.json"
        bad_file.write_text(json.dumps(payload), encoding="utf-8")

        with pytest.raises(ValidationError):
            summary_from_public_file(bad_file)

        cases, rejected = case_index(tmp_path)
        assert "CASE-BAD" in rejected
        assert "CASE-BAD" not in [row["case_id"] for row in cases]
        assert "true_hypothesis" not in json.dumps(cases)
        assert "master_seed" not in json.dumps(cases)


class TestUiBoundary:
    def test_ui_modules_do_not_import_private_truth_or_scorer(self) -> None:
        paths = [PROJECT_ROOT / "app.py", *UI_ROOT.glob("*.py")]
        names = {path.name for path in paths}
        assert "investigation.py" in names
        assert "application.py" not in names
        assert len(list(UI_ROOT.glob("*.py"))) >= 5
        for path in paths:
            modules, imported = _imports(path)
            assert modules.isdisjoint(FORBIDDEN_MODULES), path.name
            assert imported.isdisjoint(FORBIDDEN_NAMES), path.name
            text = path.read_text(encoding="utf-8")
            assert "data/private" not in text
            assert "data\\private" not in text
            assert "evaluation.scorer" not in text
            assert "PrivateTruth" not in text
