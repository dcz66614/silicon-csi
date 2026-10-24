"""Two-path JSON and image storage for public cases and private truth."""

from __future__ import annotations

import csv
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from silicon_csi.cases.observation import ObservationRecord, ObservationService
from silicon_csi.cases.schema import (
    ID_PATTERN,
    CaseBundle,
    PrivateTruth,
    PublicCase,
    _validate_private_write_path,
)
from silicon_csi.core.materials import MATERIAL_COLORS

PUBLIC_CASES_DIR = ("data", "cases")
PRIVATE_DIR = ("data", "private")
MEASUREMENT_COLUMNS = (
    "value",
    "unit",
    "noise_model",
    "probe_cost",
    "probe_type",
    "x",
    "z",
    "query_id",
)
_PROBE_UNITS = {
    "HEIGHT_PROBE": "cell",
    "MATERIAL_PROBE": "material_code",
    "WINDOW_SCAN": "material_code",
}


@dataclass(frozen=True)
class StoredCase:
    """Paths written for one public case and its private truth."""

    public_case: Path
    private_truth: Path
    public_image: Path
    observations: Path


def _root(base: str | Path | None) -> Path:
    return Path.cwd() if base is None else Path(base)


def _case_id(case_id: str) -> str:
    if not isinstance(case_id, str) or re.fullmatch(ID_PATTERN, case_id) is None:
        raise ValueError("case_id must be a valid case identifier")
    return case_id


def case_directory(case_id: str, base: str | Path | None = None) -> Path:
    return _root(base).joinpath(*PUBLIC_CASES_DIR, _case_id(case_id))


def public_case_path(case_id: str, base: str | Path | None = None) -> Path:
    return case_directory(case_id, base) / "public.json"


def private_truth_path(case_id: str, base: str | Path | None = None) -> Path:
    return _root(base).joinpath(*PRIVATE_DIR, f"{_case_id(case_id)}.json")


def _asset_path(case_dir: Path, relative: str) -> Path:
    target = case_dir / relative
    root = case_dir.resolve()
    resolved = target.resolve(strict=False)
    if resolved != root and root not in resolved.parents:
        raise ValueError("public assets must stay inside the case directory")
    return target


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def save_case(
    bundle: CaseBundle,
    observations: ObservationService,
    base: str | Path | None = None,
) -> StoredCase:
    """Write the public half under ``data/cases`` and the truth under ``data/private``."""

    if not isinstance(bundle, CaseBundle):
        raise ValueError("bundle must be a CaseBundle")
    if not isinstance(observations, ObservationService):
        raise ValueError("observations must be an ObservationService")

    case = bundle.public_case
    truth = bundle.private_truth
    case_dir = case_directory(case.case_id, base)

    public_path = public_case_path(case.case_id, base)
    image_path = _asset_path(case_dir, case.public_image_file)
    observations_path = _asset_path(case_dir, case.published_observations_file)
    truth_path = _validate_private_write_path(
        f"data/private/{truth.case_id}.json",
        base=base,
    )

    _write_json(public_path, case.model_dump(mode="json"))

    image_path.parent.mkdir(parents=True, exist_ok=True)
    palette = np.asarray(MATERIAL_COLORS, dtype=np.uint8)
    Image.fromarray(palette[observations.image], mode="RGB").save(image_path)

    observations_path.parent.mkdir(parents=True, exist_ok=True)
    _write_observation_lines(observations_path, observations.observations)

    _write_json(truth_path, truth.model_dump(mode="json"))
    return StoredCase(
        public_case=public_path,
        private_truth=truth_path,
        public_image=image_path,
        observations=observations_path,
    )


def load_public_case(case_id: str, base: str | Path | None = None) -> PublicCase:
    path = public_case_path(case_id, base)
    return PublicCase.model_validate_json(path.read_text(encoding="utf-8"))


def load_private_truth(case_id: str, base: str | Path | None = None) -> PrivateTruth:
    path = private_truth_path(case_id, base)
    return PrivateTruth.model_validate_json(path.read_text(encoding="utf-8"))


def load_observations(
    public_case: PublicCase,
    base: str | Path | None = None,
) -> tuple[dict[str, Any], ...]:
    case_dir = case_directory(public_case.case_id, base)
    path = _asset_path(case_dir, public_case.published_observations_file)
    return tuple(json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line)


def save_observation_history(
    public_case: PublicCase,
    records: Sequence[object],
    base: str | Path | None = None,
) -> Path:
    """Rewrite the public observation history. The hidden world is not written."""

    if not isinstance(public_case, PublicCase):
        raise ValueError("public_case must be a PublicCase")
    case_dir = case_directory(public_case.case_id, base)
    path = _asset_path(case_dir, public_case.published_observations_file)
    _write_observation_lines(path, records)
    return path


def write_measurements_csv(records: Sequence[object], path: str | Path) -> Path:
    """Write probe rows. Probes without z store an empty z cell, not 0."""

    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=MEASUREMENT_COLUMNS, lineterminator="\n")
        writer.writeheader()
        for index, record in enumerate(records):
            writer.writerow(_measurement_row(record, index))
    return target


def _write_observation_lines(path: Path, records: Sequence[object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [_dump_record(record) for record in records]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _dump_record(record: object) -> str:
    return json.dumps(_jsonable(_record_mapping(record)), sort_keys=True)


def _record_mapping(record: object) -> dict[str, Any]:
    if isinstance(record, ObservationRecord):
        return asdict(record)
    if isinstance(record, Mapping):
        return dict(record)
    raise TypeError("observation record must be an ObservationRecord or a mapping")


def _measurement_row(record: object, index: int) -> dict[str, str]:
    payload = _record_mapping(record)
    probe = str(payload["probe"])
    x = payload.get("x")
    z = payload.get("z")
    query_id = payload.get("request_index", index)
    return {
        "value": _csv_value(payload.get("value")),
        "unit": _PROBE_UNITS.get(probe, ""),
        "noise_model": "" if payload.get("noise") is None else str(payload["noise"]),
        "probe_cost": str(_csv_int(payload.get("cost", 0))),
        "probe_type": probe,
        "x": "" if x is None else str(_csv_int(x)),
        "z": "" if z is None else str(_csv_int(z)),
        "query_id": str(_csv_int(query_id)),
    }


def _csv_int(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int | np.integer):
        raise ValueError("measurement field must be an integer")
    return int(value)


def _csv_value(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, bool) or isinstance(value, int | np.integer):
        return str(int(value))
    return json.dumps(_jsonable(value), separators=(",", ":"))


def _jsonable(value: object) -> object:
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, tuple | list):
        return [_jsonable(item) for item in value]
    if isinstance(value, np.integer):
        return int(value)
    return value


def load_public_image(public_case: PublicCase, base: str | Path | None = None) -> np.ndarray:
    """Read the published palette PNG back into material codes."""

    if not isinstance(public_case, PublicCase):
        raise ValueError("public_case must be a PublicCase")
    case_dir = case_directory(public_case.case_id, base)
    path = _asset_path(case_dir, public_case.public_image_file)
    rgb = np.asarray(Image.open(path).convert("RGB"), dtype=np.uint8)
    if rgb.ndim != 3 or rgb.shape[2] != 3:
        raise ValueError("public image must be an RGB palette image")

    palette = np.asarray(MATERIAL_COLORS, dtype=np.uint8)
    codes = np.full(rgb.shape[:2], np.uint8(255), dtype=np.uint8)
    for code, color in enumerate(palette):
        codes[np.all(rgb == color, axis=2)] = np.uint8(code)
    if codes.size == 0 or int(codes.max()) > len(palette) - 1:
        raise ValueError("public image contains colors outside the material palette")
    return codes
