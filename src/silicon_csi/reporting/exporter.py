"""PNG, CSV, Markdown, and timeline export for simulation results."""

from __future__ import annotations

import csv
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

from silicon_csi.config import PublicSimulationConfig
from silicon_csi.core.simulator import SimulationResult
from silicon_csi.reporting.plots import WATERMARK, render_grid, render_timeline

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_EXPORT_DIR = PROJECT_ROOT / "data" / "results"
EXPORT_SCHEMA_VERSION = "1.0"
WORLD_CSV_COLUMNS = ("case_id", "step_id", "x", "z", "material_code")
EVENT_FIELDS = (
    "timestamp_utc",
    "event_type",
    "case_id",
    "sequence_no",
    "parameters",
    "result_code",
)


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


def ensure_output_path(path: str | Path, overwrite: bool) -> Path:
    """Return ``path`` for writing. An existing file needs ``overwrite``."""

    target = Path(path)
    if target.exists() and not overwrite:
        raise FileExistsError(f"refusing to overwrite {target} without --overwrite")
    target.parent.mkdir(parents=True, exist_ok=True)
    return target


def export_world_csv(
    result: SimulationResult,
    path: str | Path,
    case_id: str,
    *,
    overwrite: bool = False,
) -> Path:
    """Write every snapshot cell as ``case_id,step_id,x,z,material_code``."""

    if not isinstance(result, SimulationResult):
        raise ValueError("result must be a SimulationResult")
    if not isinstance(case_id, str):
        raise ValueError("case_id must be a string")
    target = ensure_output_path(path, overwrite)
    with target.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=WORLD_CSV_COLUMNS,
            lineterminator="\n",
        )
        writer.writeheader()
        for snapshot in result.snapshots:
            _write_grid_rows(writer, snapshot.grid, case_id, snapshot.step_id)
    return target


def export_uint8_grid(grid: np.ndarray, path: str | Path, *, overwrite: bool = False) -> Path:
    """Save one material grid as a uint8 ``.npy`` array."""

    array = np.asarray(grid)
    if array.dtype != np.uint8:
        raise ValueError("world grid must be uint8")
    target = ensure_output_path(path, overwrite)
    np.save(target, np.array(array, copy=True))
    return target


def write_markdown(path: str | Path, title: str, body: str, *, overwrite: bool = False) -> Path:
    """Write a report whose first line under the title is the simulation watermark."""

    if not isinstance(title, str) or title.strip() == "":
        raise ValueError("title must be a non-empty string")
    if not isinstance(body, str):
        raise ValueError("body must be a string")
    target = ensure_output_path(path, overwrite)
    text = f"# {title}\n\n{WATERMARK}\n\n{body.rstrip()}\n"
    target.write_text(text, encoding="utf-8")
    return target


def write_event_log(
    path: str | Path,
    *,
    event_type: str,
    case_id: str,
    parameters: Mapping[str, object],
    result_code: int,
    overwrite: bool = False,
) -> Path:
    """Write one JSONL event. The row has the section 9.5 log fields."""

    if not isinstance(event_type, str) or event_type == "":
        raise ValueError("event_type must be a non-empty string")
    if not isinstance(case_id, str):
        raise ValueError("case_id must be a string")
    if isinstance(result_code, bool) or not isinstance(result_code, int):
        raise ValueError("result_code must be an integer")
    if not isinstance(parameters, Mapping):
        raise ValueError("parameters must be a mapping")
    target = ensure_output_path(path, overwrite)
    payload = {
        "timestamp_utc": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "event_type": event_type,
        "case_id": case_id,
        "sequence_no": 1,
        "parameters": {str(key): _log_value(value) for key, value in parameters.items()},
        "result_code": result_code,
    }
    if tuple(payload) != EVENT_FIELDS:
        raise RuntimeError("event log fields drifted from the export contract")
    target.write_text(json.dumps(payload, sort_keys=True) + "\n", encoding="utf-8")
    return target


def _write_grid_rows(
    writer: csv.DictWriter,
    grid: np.ndarray,
    case_id: str,
    step_id: str | None,
) -> None:
    array = np.asarray(grid)
    if array.dtype != np.uint8 or array.ndim != 2:
        raise ValueError("world grid must be a 2D uint8 array")
    step = "" if step_id is None else step_id
    rows = (
        {
            "case_id": case_id,
            "step_id": step,
            "x": x,
            "z": z,
            "material_code": int(array[z, x]),
        }
        for z, x in np.ndindex(array.shape)
    )
    writer.writerows(rows)


def _log_value(value: object) -> object:
    if isinstance(value, str | int | float | bool) or value is None:
        return value
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, Sequence) and not isinstance(value, str | bytes):
        return [_log_value(item) for item in value]
    raise ValueError("event parameters must be JSON values")
