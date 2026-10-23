"""PNG and timeline export for simulation results."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from silicon_csi.config import PublicSimulationConfig
from silicon_csi.core.simulator import SimulationResult
from silicon_csi.reporting.plots import WATERMARK, render_grid, render_timeline

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_EXPORT_DIR = PROJECT_ROOT / "data" / "results"
EXPORT_SCHEMA_VERSION = "1.0"


@dataclass(frozen=True)
class ExportManifest:
    """Paths written by one export call."""

    final_png: Path
    timeline_png: Path
    timeline_json: Path
    final_digest: str


def _versioned_path(path: Path) -> Path:
    if not path.exists():
        return path
    counter = 2
    while True:
        candidate = path.with_name(f"{path.stem}-v{counter}{path.suffix}")
        if not candidate.exists():
            return candidate
        counter += 1


def _write_png(image, path: Path, overwrite: bool) -> Path:
    target = path if overwrite or not path.exists() else _versioned_path(path)
    image.save(target, format="PNG", optimize=True)
    return target


def export_grid_png(
    grid: np.ndarray,
    path: str | Path,
    *,
    title: str = "",
    scale: int = 4,
    overwrite: bool = False,
) -> Path:
    """Render one grid to PNG and return the actual written path."""

    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    return _write_png(render_grid(grid, title=title, scale=scale), target, overwrite)


def export_simulation(
    result: SimulationResult,
    out_dir: str | Path | None = None,
    *,
    overwrite: bool = False,
) -> ExportManifest:
    """Export the final frame, the full timeline sheet, and a JSON timeline."""

    directory = Path(out_dir) if out_dir is not None else DEFAULT_EXPORT_DIR
    directory.mkdir(parents=True, exist_ok=True)

    final_png = _write_png(
        render_grid(result.final_grid, title=f"{result.recipe_id} | FINAL"),
        directory / "final.png",
        overwrite,
    )
    timeline_png = _write_png(render_timeline(result), directory / "timeline.png", overwrite)

    step_types = (None,) + tuple(result.step_types)
    timeline_payload = {
        "schema_version": EXPORT_SCHEMA_VERSION,
        "artifact_type": "simulation_timeline",
        "recipe_id": result.recipe_id,
        "simulation": PublicSimulationConfig(
            width=result.config.width,
            height=result.config.height,
            substrate_start_z=result.config.substrate_start_z,
        ).model_dump(),
        "simulation_units": "cell",
        "coordinate_system": "origin top-left; x increases right, z increases down; grid[z, x]",
        "watermark": WATERMARK,
        "final_digest": result.final_digest,
        "snapshots": [
            {
                "step_index": snapshot.step_index,
                "step_id": snapshot.step_id,
                "step_type": step_types[index],
                "digest": snapshot.digest,
            }
            for index, snapshot in enumerate(result.snapshots)
        ],
        "images": {
            "final": final_png.name,
            "timeline": timeline_png.name,
        },
    }

    json_path = directory / "timeline.json"
    json_target = json_path if overwrite or not json_path.exists() else _versioned_path(json_path)
    json_target.write_text(
        json.dumps(timeline_payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    return ExportManifest(
        final_png=final_png,
        timeline_png=timeline_png,
        timeline_json=json_target,
        final_digest=result.final_digest,
    )
