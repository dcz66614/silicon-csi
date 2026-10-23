"""Strict, versioned data contracts for recipes, cases, and private truth.

The schemas in this module follow blueprint sections 5.2, 6.3, 7.1, 9.2, and
9.3. Unknown fields are rejected so that a ``PublicCase`` can never silently
carry a ground-truth field.
"""

from __future__ import annotations

import json
import os
import re
import stat
from collections.abc import Mapping
from pathlib import Path, PurePosixPath, PureWindowsPath
from types import MappingProxyType
from typing import Annotated, Any, Literal, NoReturn

from pydantic import (
    AfterValidator,
    Field,
    StrictInt,
    field_serializer,
    field_validator,
    model_serializer,
    model_validator,
)

from silicon_csi.config import (
    PublicModel,
    PublicSimulationConfig,
    SimulationConfig,
    StrictModel,
    seal_public_input,
)

SCHEMA_VERSION = "1.0"

SchemaVersion = Literal["1.0"]
MaterialName = Literal["AIR", "SI", "OXIDE", "METAL", "RESIST"]
FaultType = Literal["MASK_SHIFT", "OVERETCH", "UNDERDEPOSIT", "PARTICLE_BLOCK"]
ProbeType = Literal["WINDOW_SCAN", "HEIGHT_PROBE", "MATERIAL_PROBE"]
IdentifiabilityTag = Literal["identifiable", "nonidentifiable", "requires_validation"]

MASK_SHIFT_VALUES = frozenset({-6, -5, -4, -3, 3, 4, 5, 6})
OVERETCH_EXTRA_DEPTHS = frozenset({2, 3, 4, 5, 6})
UNDERDEPOSIT_DELTAS = frozenset({4, 5, 6, 7, 8})
PARTICLE_BLOCK_MIN_WIDTH = 2
PARTICLE_BLOCK_MAX_WIDTH = 7

ID_PATTERN = r"^[A-Za-z][A-Za-z0-9_-]{0,63}$"
SHA256_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")

StepId = Annotated[str, Field(min_length=1, max_length=64, pattern=ID_PATTERN)]


def _validate_sha256(value: str) -> str:
    if not SHA256_PATTERN.fullmatch(value):
        raise ValueError("must be 'sha256:' followed by 64 lowercase hex characters")
    return value


def _validate_relative_path(value: str) -> str:
    if value != value.strip() or not value:
        raise ValueError("path must be non-empty without surrounding whitespace")
    windows_path = PureWindowsPath(value)
    posix_path = PurePosixPath(value)
    if (
        windows_path.drive
        or windows_path.root
        or windows_path.is_absolute()
        or posix_path.is_absolute()
        or value.startswith(("/", "\\"))
    ):
        raise ValueError("path must be relative to the project root")
    if ".." in windows_path.parts or ".." in posix_path.parts:
        raise ValueError("path must not contain '..'")
    return value


PRIVATE_DATA_PARTS = ("data", "private")


def _normalise_public_parts(value: str) -> tuple[str, ...]:
    """Split a path into Windows-normalised, case-folded segments.

    Windows strips trailing dots and spaces from every file-name segment, so
    ``data./private./truth.json`` names the same location as
    ``data/private/truth.json``. Normalising before the private-directory check
    is what stops those aliases from slipping through.

    NTFS alternate data streams (``data/private::$DATA``) and 8.3 short names
    (``data/PRIVAT~1/truth.json``) also alias ordinary directories. Neither
    spelling is ever needed by a public asset path, so both are rejected before
    the private-directory check can be bypassed.
    """

    normalised: list[str] = []
    for raw_part in re.split(r"[\\/]+", value):
        part = raw_part.rstrip(" .")
        if part in {"", "."}:
            continue
        if part == "..":
            raise ValueError("path must not contain '..'")
        if ":" in part:
            raise ValueError(
                "public paths must not contain ':' (NTFS streams), or point into data/private"
            )
        if "~" in part:
            raise ValueError(
                "public paths must not contain 8.3 short-name segments "
                "('~'), or point into data/private"
            )
        normalised.append(part.casefold())
    return tuple(normalised)


def _validate_public_path(value: str, *, base: Path | None = None) -> str:
    """Reject any public path that resolves into the private data directory."""

    _validate_relative_path(value)
    if _normalise_public_parts(value)[:2] == PRIVATE_DATA_PARTS:
        raise ValueError("public paths must not point into data/private")

    root = Path.cwd() if base is None else Path(base)
    private_root = (root / "data" / "private").resolve(strict=False)
    try:
        resolved = (root / value).resolve(strict=False)
    except (OSError, RuntimeError, ValueError):
        return value
    if resolved == private_root or private_root in resolved.parents:
        raise ValueError("public paths must not point into data/private")
    return value


def _reject_reparse_point(path: Path) -> None:
    """Refuse a directory reached through a symlink or Windows reparse point."""

    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return
    except OSError as exc:
        raise ValueError(f"private write path could not be inspected: {path}") from exc

    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    attributes = getattr(info, "st_file_attributes", 0)
    if stat.S_ISLNK(info.st_mode) or attributes & reparse_flag:
        raise ValueError("private writes must not pass through a symbolic link or reparse point")


def _validate_private_write_path(value: str | Path, *, base: Path | None = None) -> Path:
    """Return a resolved path proven to name a file under ``data/private``.

    This is the inverse of ``_validate_public_path``. The same Windows alias
    normalisation applies (separators, trailing dots/spaces, NTFS streams, and
    8.3 short names), so a private write cannot be redirected into the public
    tree by spelling the directory differently.

    The repository root and the private root are resolved separately. A
    ``data/private`` (or ``data``) junction is therefore never mistaken for the
    real private root: the target must stay under the repository's real
    ``data/private`` path, and every directory on the way is checked for
    symlink/reparse-point aliases.
    """

    raw = str(value)
    _validate_relative_path(raw)
    parts = _normalise_public_parts(raw)
    if parts[:2] != PRIVATE_DATA_PARTS or len(parts) < 3:
        raise ValueError("private writes must target a file under data/private")

    root = Path.cwd() if base is None else Path(base)
    try:
        repo_root = root.resolve(strict=True)
    except (OSError, RuntimeError, ValueError) as exc:
        raise ValueError("private write root could not be resolved") from exc
    private_root = repo_root / "data" / "private"

    raw_parts = [part for part in re.split(r"[\\/]+", raw) if part not in {"", "."}]
    directories = [repo_root / "data", private_root]
    nested = private_root
    for part in raw_parts[2:-1]:
        nested = nested / part
        directories.append(nested)
    for directory in directories:
        _reject_reparse_point(directory)

    try:
        target = (repo_root / raw).resolve(strict=False)
    except (OSError, RuntimeError, ValueError) as exc:
        raise ValueError("private write path could not be resolved") from exc
    if target == private_root or private_root not in target.parents:
        raise ValueError("private writes must target a file under data/private")
    return target


Sha256 = Annotated[str, AfterValidator(_validate_sha256)]
RelativePath = Annotated[str, AfterValidator(_validate_relative_path)]
PublicRelativePath = Annotated[str, AfterValidator(_validate_public_path)]
Probability = Annotated[float, Field(strict=True, ge=0.0, le=1.0)]
PositiveFloat = Annotated[float, Field(strict=True, gt=0.0)]


class _StepBase(StrictModel):
    id: StepId


class InitStep(_StepBase):
    type: Literal["INIT"]
    substrate_z: StrictInt = Field(gt=0)


class DepositStep(_StepBase):
    type: Literal["DEPOSIT"]
    material: MaterialName
    thickness: StrictInt = Field(gt=0)

    @field_validator("material")
    @classmethod
    def _reject_air(cls, value: str) -> str:
        if value == "AIR":
            raise ValueError("DEPOSIT material must not be AIR")
        return value


class CoatStep(_StepBase):
    type: Literal["COAT"]
    thickness: StrictInt = Field(gt=0)


class PatternStep(_StepBase):
    type: Literal["PATTERN"]
    open_intervals: tuple[tuple[StrictInt, StrictInt], ...] = Field(min_length=1)
    mask_shift: StrictInt = 0

    @field_validator("open_intervals")
    @classmethod
    def _validate_interval_shape(
        cls, value: tuple[tuple[int, int], ...]
    ) -> tuple[tuple[int, int], ...]:
        for start, end in value:
            if start < 0:
                raise ValueError("open interval start must be >= 0")
            if end <= start:
                raise ValueError("open interval end must be greater than start")
        return value


class EtchStep(_StepBase):
    type: Literal["ETCH"]
    etchable_materials: tuple[MaterialName, ...] = Field(min_length=1)
    depth: StrictInt = Field(gt=0)

    @field_validator("etchable_materials")
    @classmethod
    def _validate_materials(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if "AIR" in value:
            raise ValueError("ETCH materials must not include AIR")
        if len(set(value)) != len(value):
            raise ValueError("ETCH materials must be unique")
        return value


class StripStep(_StepBase):
    type: Literal["STRIP"]


class CmpStep(_StepBase):
    type: Literal["CMP"]
    stop_z: StrictInt = Field(ge=0)
    target_materials: tuple[MaterialName, ...] = Field(min_length=1)

    @field_validator("target_materials")
    @classmethod
    def _validate_materials(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if "AIR" in value:
            raise ValueError("CMP target materials must not include AIR")
        if "SI" in value:
            raise ValueError("CMP must not target SI")
        if len(set(value)) != len(value):
            raise ValueError("CMP target materials must be unique")
        return value


Step = Annotated[
    InitStep | DepositStep | CoatStep | PatternStep | EtchStep | StripStep | CmpStep,
    Field(discriminator="type"),
]


class Recipe(StrictModel):
    """A nominal, serializable process recipe."""

    schema_version: SchemaVersion = SCHEMA_VERSION
    recipe_id: StepId
    simulation: SimulationConfig
    steps: tuple[Step, ...] = Field(min_length=1, max_length=12)

    @model_validator(mode="after")
    def _validate_recipe(self) -> Recipe:
        step_ids = [step.id for step in self.steps]
        if len(set(step_ids)) != len(step_ids):
            raise ValueError("step ids must be unique")

        init_positions = [
            index for index, step in enumerate(self.steps) if isinstance(step, InitStep)
        ]
        if init_positions != [0]:
            raise ValueError("recipe must start with exactly one INIT step and have no later INIT")

        if self.steps[0].substrate_z != self.simulation.substrate_start_z:
            raise ValueError("INIT substrate_z must equal simulation.substrate_start_z")

        for step in self.steps:
            if isinstance(step, PatternStep):
                for start, end in step.open_intervals:
                    shifted_start = start + step.mask_shift
                    shifted_end = end + step.mask_shift
                    if not 0 <= shifted_start < shifted_end <= self.simulation.width:
                        raise ValueError(
                            "PATTERN interval after mask_shift must stay within grid width"
                        )
            elif isinstance(step, CmpStep):
                if step.stop_z > self.simulation.height:
                    raise ValueError("CMP stop_z must not exceed grid height")
        return self

    def step_by_id(self, step_id: str) -> Step:
        """Return a step by id, raising ``KeyError`` when it is absent."""

        for step in self.steps:
            if step.id == step_id:
                return step
        raise KeyError(step_id)


class FaultSpec(StrictModel):
    """One hidden single fault, expressed as a step override."""

    step_id: StepId
    fault_type: FaultType
    parameters: Mapping[str, StrictInt] = Field(min_length=1)

    @field_validator("parameters", mode="after")
    @classmethod
    def _freeze_parameters(cls, value: Mapping[str, int]) -> Mapping[str, int]:
        return MappingProxyType(dict(value))

    @field_serializer("parameters")
    def _serialize_parameters(self, value: Mapping[str, int]) -> dict[str, int]:
        return dict(value)

    @model_validator(mode="after")
    def _validate_parameters(self) -> FaultSpec:
        if self.fault_type == "MASK_SHIFT":
            self._require_keys({"mask_shift"})
            if self.parameters["mask_shift"] not in MASK_SHIFT_VALUES:
                raise ValueError("MASK_SHIFT mask_shift must be one of the locked deltas")
        elif self.fault_type == "OVERETCH":
            self._require_keys({"extra_depth"})
            if self.parameters["extra_depth"] not in OVERETCH_EXTRA_DEPTHS:
                raise ValueError("OVERETCH extra_depth must be in 2..6")
        elif self.fault_type == "UNDERDEPOSIT":
            self._require_keys({"delta"})
            if self.parameters["delta"] not in UNDERDEPOSIT_DELTAS:
                raise ValueError("UNDERDEPOSIT delta must be in 4..8")
        elif self.fault_type == "PARTICLE_BLOCK":
            self._require_keys({"x_start", "x_end"})
            width = self.parameters["x_end"] - self.parameters["x_start"]
            if self.parameters["x_start"] < 0:
                raise ValueError("PARTICLE_BLOCK x_start must be >= 0")
            if not PARTICLE_BLOCK_MIN_WIDTH <= width <= PARTICLE_BLOCK_MAX_WIDTH:
                raise ValueError("PARTICLE_BLOCK width must be in 2..7")
        return self

    def _require_keys(self, expected: set[str]) -> None:
        actual = set(self.parameters)
        if actual != expected:
            raise ValueError(
                f"{self.fault_type} requires parameters {sorted(expected)}; "
                f"received {sorted(actual)}"
            )

    def validate_against_recipe(self, recipe: Recipe) -> None:
        """Check that this fault type is compatible with its target step."""

        try:
            step = recipe.step_by_id(self.step_id)
        except KeyError as exc:
            raise ValueError(f"step_id {self.step_id!r} is not in the recipe") from exc

        if self.fault_type == "MASK_SHIFT":
            compatible = isinstance(step, PatternStep)
        elif self.fault_type in {"OVERETCH", "PARTICLE_BLOCK"}:
            compatible = isinstance(step, EtchStep)
        else:
            compatible = isinstance(step, DepositStep) and step.material == "METAL"

        if not compatible:
            raise ValueError(
                f"{self.fault_type} is not compatible with step {self.step_id!r} "
                f"of type {step.type!r}"
            )


class ObservationProfile(PublicModel):
    """Public observation scale and noise description."""

    image_shape: tuple[StrictInt, StrictInt] = (48, 64)
    label_flip_probability: Probability = 0.02
    height_sigma: PositiveFloat = 1.0
    public_height_probe_x: tuple[StrictInt, ...] = Field(min_length=1)

    @field_validator("image_shape")
    @classmethod
    def _validate_image_shape(cls, value: tuple[int, int]) -> tuple[int, int]:
        if value[0] <= 0 or value[1] <= 0:
            raise ValueError("image_shape entries must be positive")
        return value

    @field_validator("public_height_probe_x")
    @classmethod
    def _validate_probe_columns(cls, value: tuple[int, ...]) -> tuple[int, ...]:
        if any(x < 0 for x in value):
            raise ValueError("public height probe x positions must be >= 0")
        if len(set(value)) != len(value):
            raise ValueError("public height probe x positions must be unique")
        return value


class PublicCase(PublicModel):
    """The only case object exposed to the diagnostics layer."""

    schema_version: SchemaVersion = SCHEMA_VERSION
    case_id: StepId
    recipe_id: StepId
    recipe_hash: Sha256
    simulation: PublicSimulationConfig
    observation_profile: ObservationProfile
    inspection_budget: StrictInt = Field(default=8, ge=0)
    allowed_probes: tuple[ProbeType, ...] = Field(min_length=1)
    public_image_file: PublicRelativePath
    published_observations_file: PublicRelativePath

    @field_validator("allowed_probes")
    @classmethod
    def _validate_probes(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if len(set(value)) != len(value):
            raise ValueError("allowed_probes must be unique")
        return value

    @field_validator("simulation", mode="before")
    @classmethod
    def _seal_simulation(cls, value: Any) -> Any:
        return seal_public_input(PublicSimulationConfig, value)

    @field_validator("observation_profile", mode="before")
    @classmethod
    def _seal_observation_profile(cls, value: Any) -> Any:
        return seal_public_input(ObservationProfile, value)

    @model_validator(mode="after")
    def _validate_probe_bounds(self) -> PublicCase:
        for x in self.observation_profile.public_height_probe_x:
            if x >= self.simulation.width:
                raise ValueError("public height probe x must be inside the grid width")
        return self


class PrivateTruth(StrictModel):
    """Ground truth. Only the evaluation layer may load this object."""

    schema_version: SchemaVersion = SCHEMA_VERSION
    case_id: StepId
    true_hypothesis: FaultSpec | None = None
    master_seed: StrictInt = Field(ge=0)
    identifiability_tag: IdentifiabilityTag = "requires_validation"
    golden_final_grid_sha256: Sha256
    faulty_final_grid_sha256: Sha256


def _reject_bundle_export(operation: str) -> NoReturn:
    raise TypeError(
        f"CaseBundle.{operation} is blocked: a bundle carries private truth and "
        "cannot be exported as a whole; use export_public() for the public half "
        "or write_private() for data/private storage"
    )


class CaseBundle(StrictModel):
    """Private-side container pairing a public case with its private truth.

    A bundle is deliberately not a public model and must never leave the private
    layer as a whole: it holds ``PrivateTruth`` (including ``master_seed`` and
    ``true_hypothesis``). Whole-bundle ``model_dump``, ``model_dump_json``,
    pickle, and copy/deepcopy are therefore rejected. Use ``export_public`` to
    export only the ``public_case`` half, or ``write_private`` to persist the
    full bundle under ``data/private``.
    """

    schema_version: SchemaVersion = SCHEMA_VERSION
    public_case: PublicCase
    private_truth: PrivateTruth

    @field_validator("public_case", mode="before")
    @classmethod
    def _seal_public_case(cls, value: Any) -> Any:
        return seal_public_input(PublicCase, value)

    @model_validator(mode="after")
    def _validate_same_case(self) -> CaseBundle:
        if self.public_case.case_id != self.private_truth.case_id:
            raise ValueError("public_case and private_truth must share the same case_id")
        return self

    @property
    def case_id(self) -> str:
        return self.public_case.case_id

    def export_public(self) -> dict[str, Any]:
        """Return only the public half as a JSON-compatible mapping."""

        return self.public_case.model_dump(mode="json")

    def write_private(self, path: str | Path) -> Path:
        """Write the full bundle to ``data/private`` and return the target path.

        The resolved target must stay under ``data/private``; any other location
        raises ``ValueError`` before the filesystem is touched.
        """

        target = _validate_private_write_path(path)
        payload = {
            "schema_version": self.schema_version,
            "public_case": self.public_case.model_dump(mode="json"),
            "private_truth": self.private_truth.model_dump(mode="json"),
        }
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(payload, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        return target

    def model_dump(self, *args: Any, **kwargs: Any) -> NoReturn:
        _reject_bundle_export("model_dump")

    def model_dump_json(self, *args: Any, **kwargs: Any) -> NoReturn:
        _reject_bundle_export("model_dump_json")

    def model_copy(
        self,
        *,
        update: Mapping[str, Any] | None = None,
        deep: bool = False,
    ) -> NoReturn:
        _reject_bundle_export("model_copy")

    def __copy__(self) -> NoReturn:
        _reject_bundle_export("copy")

    def __deepcopy__(self, memo: dict[int, Any] | None = None) -> NoReturn:
        _reject_bundle_export("deepcopy")

    def __iter__(self) -> NoReturn:
        _reject_bundle_export("mapping conversion")

    def keys(self) -> NoReturn:
        _reject_bundle_export("mapping conversion")

    def items(self) -> NoReturn:
        _reject_bundle_export("mapping conversion")

    def values(self) -> NoReturn:
        _reject_bundle_export("mapping conversion")

    def __reduce__(self) -> NoReturn:
        _reject_bundle_export("pickle")

    def __reduce_ex__(self, protocol: int) -> NoReturn:
        _reject_bundle_export("pickle")

    def __getstate__(self) -> NoReturn:
        _reject_bundle_export("pickle")

    @model_serializer(mode="plain")
    def _forbid_whole_bundle_serialization(self) -> Any:
        _reject_bundle_export("serialization")
