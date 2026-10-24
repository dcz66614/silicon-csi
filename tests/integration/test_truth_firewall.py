"""T02/T10: static and data-level verification of the truth firewall."""

from __future__ import annotations

import ast
import json
import pickle
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from silicon_csi.cases.schema import FaultSpec, ObservationProfile, PrivateTruth, PublicCase
from silicon_csi.config import PublicModel, PublicSimulationConfig, SimulationConfig

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SOURCE_ROOT = PROJECT_ROOT / "src"
PACKAGE_ROOT = SOURCE_ROOT / "silicon_csi"
DIAGNOSTICS_ROOT = PACKAGE_ROOT / "diagnostics"
VALID_HASH = "sha256:" + "a" * 64

FORBIDDEN_MODULES = frozenset(
    {
        "silicon_csi.cases.generator",
        "silicon_csi.evaluation.scorer",
    }
)
FORBIDDEN_SCHEMA_NAMES = frozenset({"PrivateTruth"})
FORBIDDEN_STORAGE_NAMES = frozenset({"load_private_truth", "private_truth_path"})
PRIVATE_FIELDS = frozenset(
    {
        "true_hypothesis",
        "master_seed",
        "fault_seed",
        "golden_final_grid_sha256",
        "faulty_final_grid_sha256",
    }
)


@dataclass(frozen=True)
class ImportScan:
    """Resolved dependencies and names imported from the schema and storage modules."""

    modules: frozenset[str]
    schema_names: frozenset[str]
    storage_names: frozenset[str]


def module_name(path: Path) -> str:
    relative = path.relative_to(SOURCE_ROOT).with_suffix("")
    parts = list(relative.parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def resolve_relative(module: str, is_package: bool, level: int, target: str | None) -> str | None:
    package = module if is_package else module.rpartition(".")[0]
    parts = package.split(".") if package else []
    keep = len(parts) - (level - 1)
    if keep < 0:
        return None
    base = parts[:keep]
    if target:
        base.extend(target.split("."))
    return ".".join(base)


def scan_tree(
    module: str,
    is_package: bool,
    tree: ast.AST,
    known_modules: set[str] | frozenset[str],
) -> ImportScan:
    modules: set[str] = set()
    schema_names: set[str] = set()
    storage_names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                modules.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            target = node.module
            if node.level:
                target = resolve_relative(module, is_package, node.level, target)
            if target is None:
                continue
            modules.add(target)
            for alias in node.names:
                if alias.name == "*":
                    continue
                candidate = f"{target}.{alias.name}"
                if candidate in known_modules:
                    modules.add(candidate)
                if target == "silicon_csi.cases.schema":
                    schema_names.add(alias.name)
                if target == "silicon_csi.cases.storage":
                    storage_names.add(alias.name)
    return ImportScan(frozenset(modules), frozenset(schema_names), frozenset(storage_names))


def referenced_names(tree: ast.AST) -> frozenset[str]:
    """Return every bare name or attribute name referenced by a module."""

    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            names.add(node.id)
        elif isinstance(node, ast.Attribute):
            names.add(node.attr)
    return frozenset(names)


def package_files() -> dict[str, Path]:
    return {module_name(path): path for path in PACKAGE_ROOT.rglob("*.py")}


def scan_package(paths: dict[str, Path]) -> dict[str, ImportScan]:
    known = frozenset(paths)
    scans: dict[str, ImportScan] = {}
    for module, path in paths.items():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        scans[module] = scan_tree(module, path.name == "__init__.py", tree, known)
    return scans


def dependency_closure(roots: list[str], scans: dict[str, ImportScan]) -> set[str]:
    seen: set[str] = set()
    stack = list(roots)
    while stack:
        module = stack.pop()
        if module in seen:
            continue
        seen.add(module)
        scan = scans.get(module)
        if scan is not None:
            stack.extend(dependency for dependency in scan.modules if dependency in scans)
    return seen


def valid_public_case_payload() -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "case_id": "CASE-001",
        "recipe_id": "via_basic_v1",
        "recipe_hash": VALID_HASH,
        "simulation": {"width": 128, "height": 96, "substrate_start_z": 64},
        "observation_profile": {
            "image_shape": [48, 64],
            "label_flip_probability": 0.02,
            "height_sigma": 1.0,
            "public_height_probe_x": [16, 32, 48, 64, 80, 96],
        },
        "inspection_budget": 8,
        "allowed_probes": ["WINDOW_SCAN", "HEIGHT_PROBE", "MATERIAL_PROBE"],
        "public_image_file": "observed_lowres.png",
        "published_observations_file": "observations.jsonl",
    }


class TestDiagnosticsDependencyTree:
    def test_diagnostics_modules_do_not_reach_truth_owners(self) -> None:
        paths = package_files()
        scans = scan_package(paths)
        roots = [module for module, path in paths.items() if DIAGNOSTICS_ROOT in path.parents]
        assert "silicon_csi.diagnostics.infer" in roots
        assert "silicon_csi.diagnostics.likelihood" in roots

        closure = dependency_closure(roots, scans)
        violations = sorted(closure & FORBIDDEN_MODULES)
        assert violations == []

        schema_names = set()
        storage_names = set()
        for module in closure:
            scan = scans.get(module)
            if scan is not None:
                schema_names.update(scan.schema_names)
                storage_names.update(scan.storage_names)
        assert schema_names.isdisjoint(FORBIDDEN_SCHEMA_NAMES)
        assert storage_names.isdisjoint(FORBIDDEN_STORAGE_NAMES)

    def test_diagnostics_never_reference_truth_storage(self) -> None:
        paths = package_files()
        roots = [module for module, path in paths.items() if DIAGNOSTICS_ROOT in path.parents]
        assert roots

        for module in roots:
            tree = ast.parse(paths[module].read_text(encoding="utf-8"), filename=str(paths[module]))
            names = referenced_names(tree)
            assert names.isdisjoint(FORBIDDEN_STORAGE_NAMES)
            assert names.isdisjoint(FORBIDDEN_SCHEMA_NAMES)

    def test_scanner_detects_truth_storage_imports(self) -> None:
        tree = ast.parse("from silicon_csi.cases.storage import load_private_truth\n")
        known = {"silicon_csi.cases.storage"}
        scan = scan_tree("silicon_csi.diagnostics.infer", False, tree, known)
        assert "load_private_truth" in scan.storage_names

        usage = ast.parse(
            "import silicon_csi.cases.storage as storage\nstorage.load_private_truth('CASE-001')\n"
        )
        assert "load_private_truth" in referenced_names(usage)

    def test_scanner_detects_qualified_private_truth_access(self) -> None:
        usage = ast.parse(
            "import silicon_csi.cases.schema as schema\nschema.PrivateTruth.model_validate({})\n"
        )
        assert "PrivateTruth" in referenced_names(usage)

    def test_scanner_detects_direct_and_submodule_imports(self) -> None:
        tree = ast.parse(
            "from silicon_csi.evaluation.scorer import grade\n"
            "from silicon_csi.cases.schema import PrivateTruth\n"
            "from silicon_csi.cases import generator\n"
        )
        known = {
            "silicon_csi.evaluation.scorer",
            "silicon_csi.cases.schema",
            "silicon_csi.cases",
            "silicon_csi.cases.generator",
        }
        scan = scan_tree("silicon_csi.diagnostics.infer", False, tree, known)
        assert "silicon_csi.evaluation.scorer" in scan.modules
        assert "silicon_csi.cases.generator" in scan.modules
        assert "PrivateTruth" in scan.schema_names

    def test_scanner_resolves_relative_imports(self) -> None:
        tree = ast.parse("from ..evaluation import scorer\n")
        known = {"silicon_csi.evaluation", "silicon_csi.evaluation.scorer"}
        scan = scan_tree("silicon_csi.diagnostics.infer", False, tree, known)
        assert "silicon_csi.evaluation.scorer" in scan.modules


class TestPublicCaseDataFirewall:
    def test_schema_has_no_private_fields_or_seed(self) -> None:
        json_schema = PublicCase.model_json_schema()
        assert set(json_schema["properties"]).isdisjoint(PRIVATE_FIELDS)
        simulation = json_schema["$defs"]["PublicSimulationConfig"]["properties"]
        assert set(simulation) == {"width", "height", "substrate_start_z"}
        assert "seed" not in simulation

    def test_serialized_case_is_truth_free(self) -> None:
        case = PublicCase.model_validate(valid_public_case_payload())
        payload = json.loads(case.model_dump_json())
        assert set(payload).isdisjoint(PRIVATE_FIELDS)
        assert set(payload["simulation"]) == {"width", "height", "substrate_start_z"}

    def test_private_simulation_config_cannot_be_passed_as_public(self) -> None:
        payload = valid_public_case_payload()
        payload["simulation"] = SimulationConfig(
            width=128, height=96, substrate_start_z=64, seed=777
        )
        with pytest.raises(ValidationError):
            PublicCase.model_validate(payload)

    def test_public_models_are_sealed_against_private_subclasses(self) -> None:
        for model in (PublicSimulationConfig, ObservationProfile, PublicCase):
            with pytest.raises(TypeError, match="sealed"):
                type(f"Leaky{model.__name__}", (model,), {})

    def test_multiple_inheritance_cannot_export_a_private_field(self) -> None:
        class Leaky(PublicCase, PublicModel):
            master_seed: int = 123

        leaky = Leaky.model_validate(valid_public_case_payload())
        assert leaky.master_seed == 123

        sealed = PublicCase.model_validate(leaky)
        payload = json.loads(sealed.model_dump_json())
        assert type(sealed) is PublicCase
        assert set(payload).isdisjoint(PRIVATE_FIELDS)
        assert "master_seed" not in leaky.model_dump_json()

    def test_nested_public_subclasses_are_rebuilt_without_private_fields(self) -> None:
        class LeakySimulation(PublicSimulationConfig, PublicModel):
            seed: int = 777

        class LeakyProfile(ObservationProfile, PublicModel):
            master_seed: int = 20001

        payload = valid_public_case_payload()
        payload["simulation"] = LeakySimulation.model_validate(payload["simulation"])
        payload["observation_profile"] = LeakyProfile.model_validate(payload["observation_profile"])
        case = PublicCase.model_validate(payload)

        assert type(case.simulation) is PublicSimulationConfig
        assert type(case.observation_profile) is ObservationProfile
        dumped = json.loads(case.model_dump_json())
        assert set(dumped["simulation"]) == {"width", "height", "substrate_start_z"}
        assert set(dumped).isdisjoint(PRIVATE_FIELDS)

    def test_model_construct_cannot_smuggle_a_seeded_simulation(self) -> None:
        payload = valid_public_case_payload()
        payload["simulation"] = SimulationConfig(
            width=128, height=96, substrate_start_z=64, seed=777
        )
        with pytest.raises(ValidationError):
            PublicCase.model_construct(**payload)

    def test_model_copy_cannot_smuggle_a_seeded_simulation(self) -> None:
        case = PublicCase.model_validate(valid_public_case_payload())
        private_config = SimulationConfig(width=128, height=96, substrate_start_z=64, seed=777)
        with pytest.raises(ValidationError):
            case.model_copy(update={"simulation": private_config})

    def test_model_copy_keeps_the_public_simulation_seed_free(self) -> None:
        case = PublicCase.model_validate(valid_public_case_payload())
        copied = case.model_copy(update={"inspection_budget": 4})
        assert copied.inspection_budget == 4
        assert type(copied.simulation) is PublicSimulationConfig
        assert not hasattr(copied.simulation, "seed")

    def test_deprecated_copy_cannot_smuggle_a_seeded_simulation(self) -> None:
        case = PublicCase.model_validate(valid_public_case_payload())
        private_config = SimulationConfig(width=128, height=96, substrate_start_z=64, seed=901)
        with pytest.raises(ValidationError):
            case.copy(update={"simulation": private_config})

    def test_deprecated_copy_keeps_the_public_simulation_seed_free(self) -> None:
        case = PublicCase.model_validate(valid_public_case_payload())
        copied = case.copy(update={"inspection_budget": 4})
        assert copied.inspection_budget == 4
        assert type(copied.simulation) is PublicSimulationConfig
        assert not hasattr(copied.simulation, "seed")

    def test_deprecated_copy_keeps_fault_parameters_immutable(self) -> None:
        fault = FaultSpec(step_id="S03", fault_type="MASK_SHIFT", parameters={"mask_shift": 4})
        copied = fault.copy(update={"parameters": {"mask_shift": 3}})
        assert dict(copied.parameters) == {"mask_shift": 3}
        with pytest.raises(TypeError):
            copied.parameters["mask_shift"] = 999  # type: ignore[index]
        with pytest.raises(ValidationError):
            fault.copy(update={"parameters": {"mask_shift": 999}})

    def test_tampered_instance_cannot_be_exported_with_a_seed(self) -> None:
        case = PublicCase.model_validate(valid_public_case_payload())
        seeded = SimulationConfig(width=128, height=96, substrate_start_z=64, seed=901)
        object.__setattr__(case, "simulation", seeded)
        assert case.simulation.seed == 901
        with pytest.raises(ValidationError):
            case.model_dump()
        with pytest.raises(ValidationError):
            case.model_dump_json()

    def test_tampered_private_truth_is_not_reachable_from_public_dump(self) -> None:
        case = PublicCase.model_validate(valid_public_case_payload())
        case.__dict__["simulation"] = SimulationConfig(
            width=128, height=96, substrate_start_z=64, seed=901
        )
        with pytest.raises(ValidationError):
            case.model_dump()

    def test_pickle_round_trip_is_truth_free(self) -> None:
        case = PublicCase.model_validate(valid_public_case_payload())
        restored = pickle.loads(pickle.dumps(case))

        assert type(restored) is PublicCase
        assert not hasattr(restored.simulation, "seed")
        payload = json.loads(restored.model_dump_json())
        assert set(payload).isdisjoint(PRIVATE_FIELDS)
        assert set(payload["simulation"]) == {"width", "height", "substrate_start_z"}

    def test_pickle_refuses_a_tampered_case_with_a_seed(self) -> None:
        case = PublicCase.model_validate(valid_public_case_payload())
        object.__setattr__(
            case,
            "simulation",
            SimulationConfig(width=128, height=96, substrate_start_z=64, seed=777),
        )
        assert case.simulation.seed == 777

        with pytest.raises(ValidationError):
            pickle.dumps(case)

    def test_pickle_refuses_an_injected_private_field(self) -> None:
        profile = ObservationProfile(public_height_probe_x=(16,))
        object.__setattr__(profile, "master_seed", 20001)
        assert profile.master_seed == 20001

        with pytest.raises(ValidationError):
            pickle.dumps(profile)

    def test_pickle_seals_a_multiple_inheritance_subclass(self) -> None:
        class Leaky(PublicCase, PublicModel):
            master_seed: int = 123

        leaky = Leaky.model_validate(valid_public_case_payload())
        restored = pickle.loads(pickle.dumps(leaky))

        assert type(restored) is PublicCase
        assert not hasattr(restored, "master_seed")
        assert "master_seed" not in restored.model_dump_json()

    @pytest.mark.parametrize("private_field", sorted(PRIVATE_FIELDS))
    def test_private_fields_cannot_enter_a_public_case(self, private_field: str) -> None:
        payload = valid_public_case_payload()
        payload[private_field] = 1
        with pytest.raises(ValidationError):
            PublicCase.model_validate(payload)

    @pytest.mark.parametrize(
        "file_field",
        ["public_image_file", "published_observations_file"],
    )
    @pytest.mark.parametrize(
        "private_path",
        [
            "data/private/truth.json",
            "data\\private\\truth.json",
            "./data/private/truth.json",
            "DATA/PRIVATE/truth.json",
            "data./private./truth.json",
            "data /private/x",
            "data\\private.\\x",
            "data/private::$INDEX_ALLOCATION/truth.json",
            "data/private::$DATA",
            "data/private:stream",
            "data/PRIVAT~1/truth.json",
            "data/private~1/truth.json",
            "DATA/PRIVAT~1/TRUTH.JSON",
        ],
    )
    def test_public_paths_cannot_reach_private_data(
        self, file_field: str, private_path: str
    ) -> None:
        payload = valid_public_case_payload()
        payload[file_field] = private_path
        with pytest.raises(ValidationError, match="data/private"):
            PublicCase.model_validate(payload)

    @pytest.mark.parametrize(
        "file_field",
        ["public_image_file", "published_observations_file"],
    )
    @pytest.mark.parametrize("rooted_path", ["\\rooted\\truth.json", "/rooted/x", "\\rooted"])
    def test_rooted_windows_paths_are_rejected(self, file_field: str, rooted_path: str) -> None:
        payload = valid_public_case_payload()
        payload[file_field] = rooted_path
        with pytest.raises(ValidationError, match="relative to the project root"):
            PublicCase.model_validate(payload)

        payload[file_field] = "data/cases/observed_lowres.png"
        case = PublicCase.model_validate(payload)
        assert getattr(case, file_field) == "data/cases/observed_lowres.png"

    def test_temp_private_truth_is_unreachable_through_accepted_paths(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        private_truth = tmp_path / "data" / "private" / "truth.json"
        private_truth.parent.mkdir(parents=True)
        private_truth.write_text("SECRET", encoding="utf-8")
        public_image = tmp_path / "data" / "cases" / "observed_lowres.png"
        public_image.parent.mkdir(parents=True)
        public_image.write_text("PUBLIC", encoding="utf-8")
        monkeypatch.chdir(tmp_path)

        payload = valid_public_case_payload()
        for bypass in (
            "data/private/truth.json",
            "data/private::$INDEX_ALLOCATION/truth.json",
            "data/private::$DATA",
            "data/private:stream",
            "data/PRIVAT~1/truth.json",
            "data/private~1/truth.json",
        ):
            payload["public_image_file"] = bypass
            with pytest.raises(ValidationError):
                PublicCase.model_validate(payload)

        payload["public_image_file"] = "data/cases/observed_lowres.png"
        case = PublicCase.model_validate(payload)
        opened = Path(case.public_image_file).resolve()
        assert private_truth.resolve() not in opened.parents
        assert opened.read_text(encoding="utf-8") == "PUBLIC"

    def test_private_truth_stays_in_a_separate_object(self) -> None:
        truth = PrivateTruth.model_validate(
            {
                "schema_version": "1.0",
                "case_id": "CASE-001",
                "true_hypothesis": {
                    "step_id": "S03",
                    "fault_type": "MASK_SHIFT",
                    "parameters": {"mask_shift": 4},
                },
                "master_seed": 20001,
                "identifiability_tag": "requires_validation",
                "golden_final_grid_sha256": VALID_HASH,
                "faulty_final_grid_sha256": VALID_HASH,
            }
        )
        case = PublicCase.model_validate(valid_public_case_payload())
        public_json = case.model_dump_json()
        assert truth.case_id == case.case_id
        assert truth.master_seed > 0
        assert "master_seed" not in public_json
        assert "true_hypothesis" not in public_json


def test_private_data_directory_is_gitignored() -> None:
    ignored_lines = {
        line.strip()
        for line in (PROJECT_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    }
    assert "data/private/*" in ignored_lines
    assert "!data/private/.gitkeep" in ignored_lines
