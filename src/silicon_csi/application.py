"""Public data for the Streamlit pages.

The pages call this module. Simulation frames come from ``simulate``.
Case lists come from ``data/cases/*/public.json``.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
from pydantic import ValidationError

from silicon_csi.cases.recipes import load_recipe
from silicon_csi.cases.schema import PublicCase, Recipe
from silicon_csi.cases.storage import case_directory, load_public_case, load_public_image
from silicon_csi.core.materials import MATERIAL_NAMES, validate_material_codes
from silicon_csi.core.simulator import SimulationResult, simulate
from silicon_csi.core.state import surface_z

REPO_ROOT = Path(__file__).resolve().parents[2]
GOLDEN_RECIPE_FILE = REPO_ROOT / "recipes" / "via_basic_v1.json"


def recipe_file(recipe_id: str, root: str | Path | None = None) -> Path:
    """Return ``recipes/<recipe_id>.json`` under ``root``."""

    base = REPO_ROOT if root is None else Path(root)
    return base / "recipes" / f"{recipe_id}.json"


def nominal_simulation(recipe_path: str | Path) -> SimulationResult:
    """Run the single forward model on one recipe file."""

    return simulate(load_recipe(recipe_path))


def frames_from_result(result: SimulationResult) -> tuple[np.ndarray, ...]:
    """Copy every snapshot grid, in simulation order."""

    if not isinstance(result, SimulationResult):
        raise ValueError("result must be a SimulationResult")
    return tuple(np.array(snapshot.grid, copy=True) for snapshot in result.snapshots)


def timeline_frames(recipe: Recipe) -> tuple[np.ndarray, ...]:
    """Return the snapshot grids ``simulate`` stores for ``recipe``."""

    if not isinstance(recipe, Recipe):
        raise ValueError("recipe must be a validated Recipe")
    return frames_from_result(simulate(recipe))


def frame_labels(result: SimulationResult) -> tuple[str, ...]:
    """Label the initial world and each executed step."""

    if not isinstance(result, SimulationResult):
        raise ValueError("result must be a SimulationResult")
    labels = ["initial"]
    for snapshot, step_type in zip(result.snapshots[1:], result.step_types, strict=True):
        labels.append(f"{snapshot.step_id} {step_type}")
    return tuple(labels)


def recipe_steps(recipe_path: str | Path) -> tuple[dict[str, object], ...]:
    """Return each nominal step id, type, and parameter mapping."""

    rows: list[dict[str, object]] = []
    for step in load_recipe(recipe_path).steps:
        payload = step.model_dump(mode="json")
        rows.append(
            {
                "id": payload["id"],
                "type": payload["type"],
                "parameters": {
                    key: value for key, value in payload.items() if key not in {"id", "type"}
                },
            }
        )
    return tuple(rows)


def snapshot_overview(
    grid: np.ndarray,
    previous: np.ndarray | None = None,
) -> dict[str, object]:
    """Thickness, material fraction, and cells changed from the previous frame."""

    validate_material_codes(grid)
    changed_cells: int | None = None
    changed_fraction: float | None = None
    if previous is not None:
        validate_material_codes(previous)
        if previous.shape != grid.shape:
            raise ValueError("grids must share a shape")
        changed_cells = int(np.count_nonzero(grid != previous))
        changed_fraction = changed_cells / grid.size

    counts = np.bincount(grid.ravel(), minlength=len(MATERIAL_NAMES))
    total = int(grid.size)
    fractions = {name: float(counts[index]) / total for index, name in enumerate(MATERIAL_NAMES)}
    thickness = float(np.mean(grid.shape[0] - surface_z(grid)))
    return {
        "mean_solid_thickness_cells": thickness,
        "material_fraction": fractions,
        "changed_cells": changed_cells,
        "changed_fraction": changed_fraction,
    }


def public_case_files(base: str | Path) -> list[Path]:
    """Public case files, newest first."""

    root = Path(base) / "data" / "cases"
    if not root.is_dir():
        return []
    files = [entry / "public.json" for entry in root.iterdir() if (entry / "public.json").is_file()]
    files.sort(key=lambda path: (path.stat().st_mtime_ns, path.parent.name), reverse=True)
    return files


def public_case_token(base: str | Path) -> tuple[tuple[str, int], ...]:
    """Cache key for the public case directory."""

    return tuple((path.parent.name, path.stat().st_mtime_ns) for path in public_case_files(base))


def summary_from_public_file(path: str | Path) -> dict[str, object]:
    """Read one ``public.json`` into the fields the Home page may show."""

    case = PublicCase.model_validate_json(Path(path).read_text(encoding="utf-8"))
    return _summary(case)


def _summary(case: PublicCase) -> dict[str, object]:
    return {
        "case_id": case.case_id,
        "recipe_id": case.recipe_id,
        "recipe_hash": case.recipe_hash,
        "width": case.simulation.width,
        "height": case.simulation.height,
        "substrate_start_z": case.simulation.substrate_start_z,
        "inspection_budget": case.inspection_budget,
        "allowed_probes": list(case.allowed_probes),
        "image_shape": list(case.observation_profile.image_shape),
    }


def case_index(base: str | Path) -> tuple[list[dict[str, object]], list[str]]:
    """Valid public summaries, newest first, and directory names that failed."""

    cases: list[dict[str, object]] = []
    rejected: list[str] = []
    for path in public_case_files(base):
        try:
            cases.append(summary_from_public_file(path))
        except ValidationError:
            rejected.append(path.parent.name)
    return cases, rejected


def recent_case_summaries(
    base: str | Path,
    limit: int = 5,
) -> tuple[list[dict[str, object]], list[str]]:
    """The newest ``limit`` public summaries, plus every rejected directory."""

    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 0:
        raise ValueError("limit must be a non-negative integer")
    cases, rejected = case_index(base)
    return cases[:limit], rejected


def public_case_mtime_ns(case_id: str, base: str | Path) -> int:
    """Modification time of one public case file."""

    return (case_directory(case_id, base) / "public.json").stat().st_mtime_ns


def public_observation_grid(case_id: str, base: str | Path) -> np.ndarray:
    """Material codes of the published observation image."""

    case = load_public_case(case_id, base)
    return load_public_image(case, base)
