"""Public data for the Streamlit pages.

The pages call this module. Simulation frames come from ``simulate``.
Case lists come from ``data/cases/*/public.json``.

An investigation can request probes and, after the user submits, ask the
scorer to read the hidden fault. Pages do not import the scorer themselves.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from pydantic import ValidationError

from silicon_csi.cases.generator import rebuild_observation_service
from silicon_csi.cases.observation import (
    PROBE_COSTS,
    ObservationRecord,
    ObservationService,
    replay_recorded_probes,
)
from silicon_csi.cases.recipes import load_recipe
from silicon_csi.cases.schema import PublicCase, Recipe
from silicon_csi.cases.storage import (
    case_directory,
    load_observations,
    load_private_truth,
    load_public_case,
    load_public_image,
)
from silicon_csi.core.materials import MATERIAL_NAMES, validate_material_codes
from silicon_csi.core.simulator import SimulationResult, simulate
from silicon_csi.core.state import surface_z
from silicon_csi.diagnostics.counterfactual import (
    CounterfactualReport,
    hypothesis_from_mapping,
    replay_counterfactual,
)
from silicon_csi.diagnostics.infer import DiagnosisReport, PublicObservations, diagnose
from silicon_csi.evaluation.scorer import grade, grade_prediction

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


@dataclass
class Investigation:
    """One open case. The probe service stays here; the page calls functions."""

    case_id: str
    recipe_id: str
    base: str
    budget: int
    width: int
    height: int
    allowed_probes: tuple[str, ...]
    recipe: Recipe
    public_case: PublicCase
    service: ObservationService
    ranking: DiagnosisReport | None = None
    submitted: bool = False
    submitted_report: DiagnosisReport | None = None
    inspections_at_submit: int | None = None


def probe_cost(probe: str) -> int:
    """Catalog cost of one probe. Looking up the cost does not charge it."""

    if not isinstance(probe, str) or probe not in PROBE_COSTS:
        raise ValueError(f"probe {probe} is not allowed for this case")
    return PROBE_COSTS[probe]


def start_investigation(case_id: str, base: str | Path | None = None) -> Investigation:
    """Open a saved case. Published probes are restored. Nothing new is charged."""

    if not isinstance(case_id, str) or case_id == "":
        raise ValueError("case_id must be a valid case identifier")
    root = str(REPO_ROOT if base is None else Path(base))
    public_case = load_public_case(case_id, root)
    recipe = load_recipe(recipe_file(public_case.recipe_id, root))
    records = load_observations(public_case, root)
    service = _open_probe_service(public_case, recipe, records, root)
    return Investigation(
        case_id=public_case.case_id,
        recipe_id=public_case.recipe_id,
        base=root,
        budget=public_case.inspection_budget,
        width=public_case.simulation.width,
        height=public_case.simulation.height,
        allowed_probes=tuple(public_case.allowed_probes),
        recipe=recipe,
        public_case=public_case,
        service=service,
    )


def probe_balance(investigation: Investigation) -> dict[str, int]:
    """Budget, amount spent, and what remains. This does not request a probe."""

    _require_investigation(investigation)
    remaining = investigation.service.remaining_budget
    return {
        "inspection_budget": investigation.budget,
        "remaining": remaining,
        "spent": investigation.budget - remaining,
    }


def inspection_history(investigation: Investigation) -> tuple[dict[str, object], ...]:
    """Public probe rows. Window scans are summarized instead of expanded."""

    _require_investigation(investigation)
    return tuple(_history_row(record) for record in investigation.service.observations)


def run_probe(
    investigation: Investigation,
    probe: str,
    x: int,
    z: int | None = None,
) -> dict[str, object]:
    """Request one inspection. The balance drops only when this call charges it."""

    _require_investigation(investigation)
    if investigation.submitted:
        raise RuntimeError("inspection is closed after submit")
    if probe not in investigation.allowed_probes:
        raise ValueError(f"probe {probe} is not allowed for this case")
    before = investigation.service.remaining_budget
    record = investigation.service.request_probe(probe, x, z)
    charged = before - investigation.service.remaining_budget
    if charged:
        investigation.ranking = None
    return {
        "probe": record.probe,
        "x": record.x,
        "z": record.z,
        "value": _shown_value(record.value),
        "cost": record.cost,
        "charged": charged,
        "remaining": investigation.service.remaining_budget,
    }


def rank_candidates(investigation: Investigation) -> DiagnosisReport:
    """Rank the public observations. This does not buy a probe and does not grade."""

    _require_investigation(investigation)
    if investigation.submitted:
        raise RuntimeError("ranking is closed after submit")
    report = diagnose(
        investigation.public_case,
        _public_observations(investigation),
        recipe=investigation.recipe,
    )
    investigation.ranking = report
    return report


def ranking_is_uncertain(report: DiagnosisReport) -> bool:
    """True when the public ranking is ambiguous or out of the fault model."""

    if not isinstance(report, DiagnosisReport):
        raise ValueError("report must be a DiagnosisReport")
    return report.ambiguous or report.status == "out_of_model"


def counterfactual_for_candidate(
    investigation: Investigation,
    candidate: object,
) -> CounterfactualReport:
    """Replay one candidate with ``simulate``. This does not charge a probe."""

    _require_investigation(investigation)
    hypothesis = hypothesis_from_mapping(_hypothesis_payload(candidate))
    return replay_counterfactual(
        investigation.public_case,
        hypothesis,
        observations=_public_observations(investigation),
        recipe=investigation.recipe,
    )


def submit_conclusion(investigation: Investigation) -> DiagnosisReport:
    """Lock the current ranking. The hidden fault is not read here."""

    _require_investigation(investigation)
    if investigation.submitted:
        raise RuntimeError("conclusion is already submitted")
    if investigation.ranking is None:
        rank_candidates(investigation)
    report = investigation.ranking
    if report is None:
        raise RuntimeError("ranking did not produce a report")
    investigation.submitted = True
    investigation.submitted_report = report
    investigation.inspections_at_submit = _charged_inspections(investigation)
    return report


def reveal_conclusion(investigation: Investigation) -> dict[str, object]:
    """Return the scorer's grade. Refused until ``submit_conclusion`` has run."""

    _require_investigation(investigation)
    report = investigation.submitted_report
    if not investigation.submitted or report is None:
        raise RuntimeError("reveal is refused before submit")
    truth = load_private_truth(investigation.case_id, investigation.base)
    graded = grade(report, truth)
    scored = grade_prediction(_prediction_fields(report), truth)
    hypothesis = truth.true_hypothesis
    if hypothesis is None:
        true_fault: str = "H0"
        location = None
        true_parameters: dict[str, int] = {}
    else:
        true_fault = hypothesis.fault_type
        location = hypothesis.step_id
        true_parameters = dict(hypothesis.parameters)
    return {
        "grade": {
            "case_id": graded.case_id,
            "top1_hit": graded.top1_hit,
            "top3_hit": graded.top3_hit,
            "h0_case": graded.h0_case,
            "h0_recognized": graded.h0_recognized,
            "uncertain": graded.uncertain,
            "status": graded.status,
            "ambiguous": graded.ambiguous,
            "failed": graded.failed,
        },
        "score": scored,
        "true_fault": true_fault,
        "location": location,
        "true_parameters": true_parameters,
        "parameter_delta": scored["param_abs_error"],
        "hit": graded.top1_hit,
        "inspections_used": investigation.inspections_at_submit,
    }


def _open_probe_service(
    public_case: PublicCase,
    recipe: Recipe,
    records: tuple[dict[str, Any], ...],
    base: str,
) -> ObservationService:
    truth = load_private_truth(public_case.case_id, base)
    service = rebuild_observation_service(recipe, public_case, truth)
    replay_recorded_probes(service, records)
    return service


def _public_observations(investigation: Investigation) -> PublicObservations:
    return PublicObservations(
        image=investigation.service.image,
        records=investigation.service.observations,
    )


def _prediction_fields(report: DiagnosisReport) -> dict[str, Any]:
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


def _hypothesis_payload(candidate: object) -> dict[str, Any]:
    if isinstance(candidate, Mapping):
        return dict(candidate)
    fault_type = getattr(candidate, "fault_type", None)
    parameters = getattr(candidate, "parameters", None)
    if not isinstance(fault_type, str) or not isinstance(parameters, Mapping):
        raise ValueError("candidate must include fault_type, step_id, and parameters")
    return {
        "fault_type": fault_type,
        "step_id": getattr(candidate, "step_id", None),
        "parameters": dict(parameters),
    }


def _history_row(record: ObservationRecord) -> dict[str, object]:
    return {
        "probe": record.probe,
        "x": record.x,
        "z": record.z,
        "value": _shown_value(record.value),
        "cost": record.cost,
    }


def _shown_value(value: object) -> object:
    if isinstance(value, tuple):
        rows = len(value)
        columns = len(value[0]) if value else 0
        return f"{rows}x{columns} window"
    return value


def _charged_inspections(investigation: Investigation) -> int:
    return sum(1 for record in investigation.service.observations if record.cost > 0)


def _require_investigation(investigation: Investigation) -> None:
    if not isinstance(investigation, Investigation):
        raise ValueError("investigation must be an Investigation")
