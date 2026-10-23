"""T07: via_basic_v1 golden geometry and the first PNG/timeline export."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from silicon_csi.cases.recipes import load_recipe
from silicon_csi.core.materials import MATERIAL_COLORS, Material
from silicon_csi.core.simulator import simulate
from silicon_csi.core.state import grid_digest
from silicon_csi.reporting.exporter import export_simulation
from silicon_csi.reporting.plots import DEFAULT_SCALE, LABEL_HEIGHT, WATERMARK, render_grid

PROJECT_ROOT = Path(__file__).resolve().parents[2]
RECIPE_PATH = PROJECT_ROOT / "recipes" / "via_basic_v1.json"
EXPECTED_FINAL_DIGEST = "sha256:8bedffb65e6d2bab45bfabc809bf54f020b44117f2c0ac89a2dbcfe59afa37f0"


def golden_result():
    return simulate(load_recipe(RECIPE_PATH))


class TestGoldenRecipeFile:
    def test_recipe_loads_with_locked_values(self) -> None:
        recipe = load_recipe(RECIPE_PATH)
        assert recipe.recipe_id == "via_basic_v1"
        assert recipe.simulation.width == 128
        assert recipe.simulation.height == 96
        assert recipe.simulation.substrate_start_z == 64
        assert [step.type for step in recipe.steps] == [
            "INIT",
            "DEPOSIT",
            "COAT",
            "PATTERN",
            "ETCH",
            "STRIP",
            "DEPOSIT",
            "CMP",
        ]

    def test_recipe_uses_cells_not_nanometres(self) -> None:
        payload = json.loads(RECIPE_PATH.read_text(encoding="utf-8"))
        assert "unit" not in payload
        assert payload["simulation"]["width"] == 128


class TestGoldenGeometry:
    def test_after_oxide_deposit(self) -> None:
        grid = golden_result().snapshots[2].grid
        assert np.all(grid[52:64, :] == Material.OXIDE)
        assert np.all(grid[:52, :] == Material.AIR)
        assert np.all(grid[64:, :] == Material.SI)

    def test_after_coat_and_pattern(self) -> None:
        result = golden_result()
        after_coat = result.snapshots[3].grid
        assert np.all(after_coat[49:52, :] == Material.RESIST)
        after_pattern = result.snapshots[4].grid
        assert np.all(after_pattern[49:52, 48:80] == Material.AIR)
        assert np.all(after_pattern[49:52, :48] == Material.RESIST)
        assert np.all(after_pattern[49:52, 80:] == Material.RESIST)

    def test_after_etch_and_strip(self) -> None:
        result = golden_result()
        after_etch = result.snapshots[5].grid
        assert np.all(after_etch[52:64, 48:80] == Material.AIR)
        assert np.all(after_etch[52:64, :48] == Material.OXIDE)
        assert np.all(after_etch[52:64, 80:] == Material.OXIDE)
        assert np.all(after_etch[64:, :] == Material.SI)
        after_strip = result.snapshots[6].grid
        assert not np.any(after_strip == Material.RESIST)

    def test_after_metal_deposit_before_cmp(self) -> None:
        grid = golden_result().snapshots[7].grid
        assert np.all(grid[50:64, 48:80] == Material.METAL)
        assert np.all(grid[38:52, :48] == Material.METAL)
        assert np.all(grid[38:52, 80:] == Material.METAL)
        assert np.all(grid[52:64, :48] == Material.OXIDE)

    def test_final_via_geometry_is_exact(self) -> None:
        grid = golden_result().final_grid
        assert grid.shape == (96, 128)
        assert grid.dtype == np.uint8

        metal = np.argwhere(grid == Material.METAL)
        assert metal.min(axis=0).tolist() == [52, 48]
        assert metal.max(axis=0).tolist() == [63, 79]
        assert metal.shape[0] == 32 * 12

        assert np.all(grid[52:64, 48:80] == Material.METAL)
        assert np.all(grid[52:64, :48] == Material.OXIDE)
        assert np.all(grid[52:64, 80:] == Material.OXIDE)
        assert np.all(grid[64:, :] == Material.SI)
        assert np.all(grid[:52, :] == Material.AIR)
        assert not np.any(grid == Material.RESIST)

    def test_final_material_counts(self) -> None:
        grid = golden_result().final_grid
        expected = {
            Material.AIR: 6656,
            Material.SI: 4096,
            Material.OXIDE: 1152,
            Material.METAL: 384,
            Material.RESIST: 0,
        }
        for material, count in expected.items():
            assert int((grid == material).sum()) == count

    def test_substrate_is_never_erased(self) -> None:
        result = golden_result()
        assert np.all(result.final_grid[64:, :] == Material.SI)
        for snapshot in result.snapshots:
            assert np.all(snapshot.grid[64:, :] != Material.AIR)

    def test_golden_final_digest_is_stable(self) -> None:
        result = golden_result()
        assert result.final_digest == EXPECTED_FINAL_DIGEST
        assert grid_digest(result.final_grid) == EXPECTED_FINAL_DIGEST
        assert simulate(load_recipe(RECIPE_PATH)).final_digest == EXPECTED_FINAL_DIGEST


class TestPngAndTimelineExport:
    def test_export_matches_final_digest_after_attempted_write(self, tmp_path: Path) -> None:
        result = golden_result()
        with pytest.raises(ValueError):
            result.final_grid.setflags(write=True)
        with pytest.raises(ValueError, match="read-only"):
            result.final_grid[0, 0] = Material.METAL

        manifest = export_simulation(result, tmp_path)
        payload = json.loads(manifest.timeline_json.read_text(encoding="utf-8"))
        assert manifest.final_digest == payload["final_digest"] == result.final_digest
        assert result.final_digest == grid_digest(result.final_grid) == EXPECTED_FINAL_DIGEST
        for snapshot, entry in zip(result.snapshots, payload["snapshots"], strict=True):
            assert entry["digest"] == snapshot.digest == grid_digest(snapshot.grid)

        with Image.open(manifest.final_png) as image:
            pixels = np.asarray(image.convert("RGB"))
        height = result.final_grid.shape[0]
        exported_rgb = pixels[LABEL_HEIGHT : LABEL_HEIGHT + height * DEFAULT_SCALE]
        exported_rgb = exported_rgb[::DEFAULT_SCALE, ::DEFAULT_SCALE]
        palette = np.asarray(MATERIAL_COLORS, dtype=np.uint8)
        assert np.array_equal(exported_rgb, palette[result.final_grid])

    def test_export_writes_final_png_timeline_and_json(self, tmp_path: Path) -> None:
        result = golden_result()
        manifest = export_simulation(result, tmp_path)

        assert manifest.final_png == tmp_path / "final.png"
        assert manifest.timeline_png == tmp_path / "timeline.png"
        assert manifest.timeline_json == tmp_path / "timeline.json"
        assert manifest.final_digest == EXPECTED_FINAL_DIGEST
        assert manifest.final_png.exists()
        assert manifest.timeline_png.exists()
        assert manifest.timeline_json.exists()

        with Image.open(manifest.final_png) as image:
            assert image.size == (128 * 4, 96 * 4 + 18 + 20)
            assert image.mode == "RGB"
            pixels = np.asarray(image.convert("RGB"))
        colours = {tuple(colour) for colour in pixels.reshape(-1, 3)}
        for code in (Material.AIR, Material.SI, Material.OXIDE, Material.METAL):
            assert MATERIAL_COLORS[int(code)] in colours
        assert MATERIAL_COLORS[int(Material.RESIST)] not in colours

        footer = pixels[-20:, :, :].reshape(-1, 3).astype(int)
        reddish = (footer[:, 0] - footer[:, 1] > 20) & (footer[:, 0] - footer[:, 2] > 20)
        assert int(reddish.sum()) > 0

    def test_timeline_json_describes_every_snapshot(self, tmp_path: Path) -> None:
        result = golden_result()
        manifest = export_simulation(result, tmp_path)
        payload = json.loads(manifest.timeline_json.read_text(encoding="utf-8"))

        assert payload["schema_version"] == "1.0"
        assert payload["simulation_units"] == "cell"
        assert "origin top-left" in payload["coordinate_system"]
        assert payload["watermark"] == WATERMARK
        assert payload["final_digest"] == EXPECTED_FINAL_DIGEST
        assert len(payload["snapshots"]) == 9
        assert payload["snapshots"][0]["step_id"] is None
        assert payload["snapshots"][-1]["step_id"] == "S07"
        assert payload["snapshots"][-1]["step_type"] == "CMP"
        assert payload["snapshots"][-1]["digest"] == EXPECTED_FINAL_DIGEST
        assert payload["images"] == {"final": "final.png", "timeline": "timeline.png"}

    def test_timeline_json_has_no_seed(self, tmp_path: Path) -> None:
        result = golden_result()
        manifest = export_simulation(result, tmp_path)
        payload = json.loads(manifest.timeline_json.read_text(encoding="utf-8"))

        def keys(node):
            if isinstance(node, dict):
                for key, value in node.items():
                    yield key
                    yield from keys(value)
            elif isinstance(node, list):
                for item in node:
                    yield from keys(item)

        assert "seed" not in set(keys(payload))
        assert payload["simulation"] == {"width": 128, "height": 96, "substrate_start_z": 64}

    def test_timeline_sheet_uses_fixed_frame_size(self, tmp_path: Path) -> None:
        result = golden_result()
        manifest = export_simulation(result, tmp_path)
        with Image.open(manifest.timeline_png) as image:
            assert image.size == (800, 722)

    def test_export_is_versioned_without_overwrite(self, tmp_path: Path) -> None:
        result = golden_result()
        first = export_simulation(result, tmp_path)
        second = export_simulation(result, tmp_path)
        assert first.final_png.name == "final.png"
        assert second.final_png.name == "final-v2.png"
        assert second.timeline_png.name == "timeline-v2.png"
        assert second.timeline_json.name == "timeline-v2.json"
        assert second.final_png.exists()

        third = export_simulation(result, tmp_path, overwrite=True)
        assert third.final_png.name == "final.png"
        assert third.timeline_json.name == "timeline.json"

    def test_render_never_auto_crops_or_rescales(self) -> None:
        air = np.zeros((20, 30), dtype=np.uint8)
        metal = np.full((20, 30), Material.METAL, dtype=np.uint8)
        assert render_grid(air).size == render_grid(metal).size

    def test_watermark_constant_is_exact(self) -> None:
        assert WATERMARK == "SIMULATED DATA / NOT A REAL MICROGRAPH"

    def test_render_rejects_invalid_material_code(self) -> None:
        grid = np.zeros((4, 4), dtype=np.uint8)
        grid[0, 0] = 5
        with pytest.raises(ValueError, match="invalid material codes"):
            render_grid(grid)
