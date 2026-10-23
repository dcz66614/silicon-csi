"""T02: strict schema tests and illegal-input coverage."""

from __future__ import annotations

import copy
import json
import os
import pickle
import shutil
import tempfile
from collections.abc import Iterator, Mapping
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel, TypeAdapter, ValidationError
from pydantic_core import PydanticSerializationError

from silicon_csi.cases import schema
from silicon_csi.cases.schema import (
    CaseBundle,
    FaultSpec,
    ObservationProfile,
    PrivateTruth,
    PublicCase,
    Recipe,
    Step,
)
from silicon_csi.config import (
    PublicModel,
    PublicSimulationConfig,
    SimulationConfig,
    StrictModel,
)

STEP_ADAPTER = TypeAdapter(Step)
VALID_HASH = "sha256:" + "a" * 64
ORCHESTRA_TMP = Path(__file__).resolve().parents[2] / ".orchestra" / "tmp"


def valid_recipe_payload() -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "recipe_id": "via_basic_v1",
        "simulation": {
            "width": 128,
            "height": 96,
            "substrate_start_z": 64,
            "seed": 42,
        },
        "steps": [
            {"id": "S00", "type": "INIT", "substrate_z": 64},
            {"id": "S01", "type": "DEPOSIT", "material": "OXIDE", "thickness": 12},
            {"id": "S02", "type": "COAT", "thickness": 3},
            {
                "id": "S03",
                "type": "PATTERN",
                "open_intervals": [[48, 80]],
                "mask_shift": 0,
            },
            {
                "id": "S04",
                "type": "ETCH",
                "etchable_materials": ["OXIDE", "SI"],
                "depth": 12,
            },
            {"id": "S05", "type": "STRIP"},
            {"id": "S06", "type": "DEPOSIT", "material": "METAL", "thickness": 14},
            {
                "id": "S07",
                "type": "CMP",
                "stop_z": 52,
                "target_materials": ["METAL"],
            },
        ],
    }


def valid_public_case_payload() -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "case_id": "CASE-001",
        "recipe_id": "via_basic_v1",
        "recipe_hash": VALID_HASH,
        "simulation": {
            "width": 128,
            "height": 96,
            "substrate_start_z": 64,
        },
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


def valid_private_truth_payload() -> dict[str, Any]:
    return {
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


class TestSimulationConfig:
    def test_defaults(self) -> None:
        config = SimulationConfig()
        assert config.width == 128
        assert config.height == 96
        assert config.substrate_start_z == 64
        assert config.seed == 42
        assert config.shape == (96, 128)

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"width": 0},
            {"width": -1},
            {"height": 0},
            {"substrate_start_z": 0},
            {"substrate_start_z": 97},
            {"seed": -1},
            {"unknown": 1},
        ],
    )
    def test_invalid_fields_rejected(self, kwargs: dict[str, Any]) -> None:
        with pytest.raises(ValidationError):
            SimulationConfig(**kwargs)

    def test_frozen(self) -> None:
        config = SimulationConfig()
        with pytest.raises(ValidationError):
            config.width = 64


class TestPublicSimulationConfig:
    def test_defaults(self) -> None:
        config = PublicSimulationConfig()
        assert config.width == 128
        assert config.height == 96
        assert config.substrate_start_z == 64
        assert config.shape == (96, 128)

    def test_seed_is_not_a_field(self) -> None:
        with pytest.raises(ValidationError):
            PublicSimulationConfig(seed=42)  # type: ignore[call-arg]

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"width": 0},
            {"height": 0},
            {"substrate_start_z": 0},
            {"substrate_start_z": 97},
            {"unknown": 1},
        ],
    )
    def test_invalid_fields_rejected(self, kwargs: dict[str, Any]) -> None:
        with pytest.raises(ValidationError):
            PublicSimulationConfig(**kwargs)

    def test_frozen(self) -> None:
        config = PublicSimulationConfig()
        with pytest.raises(ValidationError):
            config.width = 64

    def test_private_config_is_not_a_public_subclass(self) -> None:
        assert not issubclass(SimulationConfig, PublicSimulationConfig)


class TestPublicModelSealing:
    @pytest.mark.parametrize(
        "public_model", [PublicSimulationConfig, ObservationProfile, PublicCase]
    )
    def test_public_models_reject_private_subclasses(self, public_model: type) -> None:
        with pytest.raises(TypeError, match="sealed"):
            type(f"Leaky{public_model.__name__}", (public_model,), {})

    def test_multiple_inheritance_cannot_export_a_private_field(self) -> None:
        class Leaky(PublicCase, PublicModel):
            master_seed: int = 123

        leaky = Leaky.model_validate(valid_public_case_payload())
        assert leaky.master_seed == 123

        sealed = PublicCase.model_validate(leaky)
        assert type(sealed) is PublicCase
        assert not hasattr(sealed, "master_seed")
        assert "master_seed" not in json.loads(sealed.model_dump_json())
        assert "master_seed" not in json.loads(leaky.model_dump_json())

    def test_nested_public_simulation_subclass_is_rebuilt(self) -> None:
        class LeakySimulation(PublicSimulationConfig, PublicModel):
            seed: int = 777

        payload = valid_public_case_payload()
        payload["simulation"] = LeakySimulation.model_validate(payload["simulation"])
        case = PublicCase.model_validate(payload)

        assert type(case.simulation) is PublicSimulationConfig
        assert not hasattr(case.simulation, "seed")
        assert "seed" not in json.loads(case.model_dump_json())["simulation"]

    def test_nested_observation_profile_subclass_is_rebuilt(self) -> None:
        class LeakyProfile(ObservationProfile, PublicModel):
            master_seed: int = 20001

        payload = valid_public_case_payload()
        payload["observation_profile"] = LeakyProfile.model_validate(payload["observation_profile"])
        case = PublicCase.model_validate(payload)

        assert type(case.observation_profile) is ObservationProfile
        assert not hasattr(case.observation_profile, "master_seed")
        assert "master_seed" not in json.loads(case.model_dump_json())

    def test_pickle_round_trip_keeps_a_public_case_seed_free(self) -> None:
        case = PublicCase.model_validate(valid_public_case_payload())
        restored = pickle.loads(pickle.dumps(case))

        assert type(restored) is PublicCase
        assert not hasattr(restored.simulation, "seed")
        assert json.loads(restored.model_dump_json()) == json.loads(case.model_dump_json())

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


class TestPublicModelBypasses:
    @pytest.mark.parametrize(
        ("public_model", "values"),
        [
            (PublicSimulationConfig, {"seed": 42}),
            (ObservationProfile, {"public_height_probe_x": (16,), "master_seed": 20001}),
        ],
    )
    def test_model_construct_rejects_private_fields(
        self, public_model: type, values: dict[str, Any]
    ) -> None:
        with pytest.raises(ValidationError):
            public_model.model_construct(**values)

    def test_model_construct_rejects_private_simulation(self) -> None:
        payload = valid_public_case_payload()
        payload["simulation"] = SimulationConfig(
            width=128, height=96, substrate_start_z=64, seed=777
        )
        with pytest.raises(ValidationError):
            PublicCase.model_construct(**payload)

    def test_model_copy_revalidates_private_simulation(self) -> None:
        case = PublicCase.model_validate(valid_public_case_payload())
        private_config = SimulationConfig(width=128, height=96, substrate_start_z=64, seed=777)
        with pytest.raises(ValidationError):
            case.model_copy(update={"simulation": private_config})

    def test_model_copy_cannot_add_seed_to_public_simulation(self) -> None:
        config = PublicSimulationConfig()
        with pytest.raises(ValidationError):
            config.model_copy(update={"seed": 42})

    def test_valid_model_copy_returns_plain_public_simulation(self) -> None:
        case = PublicCase.model_validate(valid_public_case_payload())
        copied = case.model_copy(update={"inspection_budget": 4})
        assert copied.inspection_budget == 4
        assert type(copied.simulation) is PublicSimulationConfig
        assert not hasattr(copied.simulation, "seed")

    def test_deprecated_copy_revalidates_private_simulation(self) -> None:
        case = PublicCase.model_validate(valid_public_case_payload())
        private_config = SimulationConfig(width=128, height=96, substrate_start_z=64, seed=901)
        with pytest.raises(ValidationError):
            case.copy(update={"simulation": private_config})

    def test_deprecated_copy_cannot_add_seed_to_public_simulation(self) -> None:
        config = PublicSimulationConfig()
        with pytest.raises(ValidationError):
            config.copy(update={"seed": 901})

    def test_deprecated_copy_keeps_public_simulation_seed_free(self) -> None:
        case = PublicCase.model_validate(valid_public_case_payload())
        copied = case.copy(update={"inspection_budget": 4})
        assert copied.inspection_budget == 4
        assert type(copied.simulation) is PublicSimulationConfig
        assert not hasattr(copied.simulation, "seed")

    def test_tampered_case_cannot_be_dumped_with_a_seed(self) -> None:
        case = PublicCase.model_validate(valid_public_case_payload())
        seeded = SimulationConfig(width=128, height=96, substrate_start_z=64, seed=901)
        object.__setattr__(case, "simulation", seeded)
        assert case.simulation.seed == 901
        with pytest.raises(ValidationError):
            case.model_dump()
        with pytest.raises(ValidationError):
            case.model_dump_json()
        with pytest.raises(ValidationError):
            case.copy()

    def test_tampered_case_dict_cannot_be_dumped_with_a_seed(self) -> None:
        case = PublicCase.model_validate(valid_public_case_payload())
        case.__dict__["simulation"] = SimulationConfig(
            width=128, height=96, substrate_start_z=64, seed=901
        )
        assert case.simulation.seed == 901
        with pytest.raises(ValidationError):
            case.model_dump()
        with pytest.raises(ValidationError):
            case.model_dump_json()

    def test_mapping_iteration_exports_revalidated_public_fields(self) -> None:
        case = PublicCase.model_validate(valid_public_case_payload())

        mapping = dict(case)
        dumped = json.loads(TypeAdapter(dict[str, Any]).dump_json(mapping))

        assert dumped["case_id"] == "CASE-001"
        assert "master_seed" not in dumped
        assert "seed" not in dumped["simulation"]

    def test_mapping_iteration_drops_a_leaky_subclass_field(self) -> None:
        class Leaky(PublicCase, PublicModel):
            master_seed: int = 20001

        leaky = Leaky.model_validate(valid_public_case_payload())
        dumped = json.loads(TypeAdapter(dict[str, Any]).dump_json(dict(leaky)))

        assert dumped["case_id"] == "CASE-001"
        assert "master_seed" not in dumped
        assert "seed" not in dumped["simulation"]

    def test_mapping_iteration_refuses_a_tampered_private_simulation(self) -> None:
        case = PublicCase.model_validate(valid_public_case_payload())
        object.__setattr__(
            case,
            "simulation",
            SimulationConfig(width=128, height=96, substrate_start_z=64, seed=777),
        )

        with pytest.raises(ValidationError):
            dict(case)

    def test_mapping_iteration_refuses_an_injected_private_field(self) -> None:
        case = PublicCase.model_validate(valid_public_case_payload())
        object.__setattr__(case, "master_seed", 20001)

        with pytest.raises(ValidationError):
            dict(case)

    def test_constructing_a_public_case_from_itself_is_safe(self) -> None:
        case = PublicCase.model_validate(valid_public_case_payload())
        copied = PublicCase.model_construct(**case.model_dump())
        assert type(copied.simulation) is PublicSimulationConfig
        assert not hasattr(copied.simulation, "seed")
        assert copied == case


class TestSteps:
    @pytest.mark.parametrize(
        "payload",
        [
            {"id": "S00", "type": "INIT", "substrate_z": 64},
            {"id": "S01", "type": "DEPOSIT", "material": "OXIDE", "thickness": 12},
            {"id": "S02", "type": "COAT", "thickness": 3},
            {
                "id": "S03",
                "type": "PATTERN",
                "open_intervals": [[48, 80]],
                "mask_shift": 0,
            },
            {
                "id": "S04",
                "type": "ETCH",
                "etchable_materials": ["OXIDE", "SI"],
                "depth": 12,
            },
            {"id": "S05", "type": "STRIP"},
            {
                "id": "S07",
                "type": "CMP",
                "stop_z": 52,
                "target_materials": ["METAL"],
            },
        ],
    )
    def test_all_seven_step_types_validate(self, payload: dict[str, Any]) -> None:
        step = STEP_ADAPTER.validate_python(payload)
        assert step.id == payload["id"]
        assert step.type == payload["type"]

    @pytest.mark.parametrize(
        "payload",
        [
            {"id": "S00", "type": "UNKNOWN"},
            {"id": "S00", "type": "INIT", "substrate_z": 0},
            {"id": "S00", "type": "DEPOSIT", "material": "AIR", "thickness": 1},
            {"id": "S00", "type": "DEPOSIT", "material": "GOLD", "thickness": 1},
            {"id": "S00", "type": "DEPOSIT", "material": "OXIDE", "thickness": 0},
            {"id": "S00", "type": "COAT", "thickness": -1},
            {"id": "S00", "type": "PATTERN", "open_intervals": []},
            {"id": "S00", "type": "PATTERN", "open_intervals": [[5, 5]]},
            {"id": "S00", "type": "PATTERN", "open_intervals": [[-1, 5]]},
            {"id": "S00", "type": "ETCH", "etchable_materials": [], "depth": 1},
            {"id": "S00", "type": "ETCH", "etchable_materials": ["AIR"], "depth": 1},
            {
                "id": "S00",
                "type": "ETCH",
                "etchable_materials": ["OXIDE", "OXIDE"],
                "depth": 1,
            },
            {
                "id": "S00",
                "type": "CMP",
                "stop_z": 0,
                "target_materials": ["SI"],
            },
            {
                "id": "S00",
                "type": "CMP",
                "stop_z": 0,
                "target_materials": ["AIR"],
            },
            {
                "id": "S00",
                "type": "CMP",
                "stop_z": -1,
                "target_materials": ["METAL"],
            },
            {"id": "S00", "type": "STRIP", "thickness": 1},
            {"id": "bad id!", "type": "STRIP"},
            {"id": "", "type": "STRIP"},
        ],
    )
    def test_invalid_steps_rejected(self, payload: dict[str, Any]) -> None:
        with pytest.raises(ValidationError):
            STEP_ADAPTER.validate_python(payload)


class TestRecipe:
    def test_golden_recipe_validates(self) -> None:
        recipe = Recipe.model_validate(valid_recipe_payload())
        assert recipe.schema_version == "1.0"
        assert recipe.recipe_id == "via_basic_v1"
        assert len(recipe.steps) == 8
        assert isinstance(recipe.steps, tuple)
        assert recipe.step_by_id("S03").type == "PATTERN"

    def test_json_round_trip(self) -> None:
        recipe = Recipe.model_validate_json(json.dumps(valid_recipe_payload()))
        assert recipe == Recipe.model_validate(valid_recipe_payload())

    def test_empty_steps_rejected(self) -> None:
        payload = valid_recipe_payload()
        payload["steps"] = []
        with pytest.raises(ValidationError):
            Recipe.model_validate(payload)

    def test_too_many_steps_rejected(self) -> None:
        payload = valid_recipe_payload()
        payload["steps"] = payload["steps"] + [
            {"id": f"S{index:02d}", "type": "STRIP"} for index in range(8, 13)
        ]
        with pytest.raises(ValidationError):
            Recipe.model_validate(payload)

    def test_duplicate_step_ids_rejected(self) -> None:
        payload = valid_recipe_payload()
        payload["steps"][1]["id"] = "S00"
        with pytest.raises(ValidationError):
            Recipe.model_validate(payload)

    def test_missing_init_rejected(self) -> None:
        payload = valid_recipe_payload()
        payload["steps"] = payload["steps"][1:]
        with pytest.raises(ValidationError):
            Recipe.model_validate(payload)

    def test_init_not_first_rejected(self) -> None:
        payload = valid_recipe_payload()
        payload["steps"] = [payload["steps"][1], payload["steps"][0]] + payload["steps"][2:]
        with pytest.raises(ValidationError):
            Recipe.model_validate(payload)

    def test_duplicate_init_rejected(self) -> None:
        payload = valid_recipe_payload()
        payload["steps"][3] = {"id": "S03", "type": "INIT", "substrate_z": 64}
        with pytest.raises(ValidationError):
            Recipe.model_validate(payload)

    def test_init_substrate_mismatch_rejected(self) -> None:
        payload = valid_recipe_payload()
        payload["simulation"]["substrate_start_z"] = 60
        with pytest.raises(ValidationError):
            Recipe.model_validate(payload)

    def test_pattern_interval_out_of_bounds_rejected(self) -> None:
        payload = valid_recipe_payload()
        payload["steps"][3]["open_intervals"] = [[120, 129]]
        with pytest.raises(ValidationError):
            Recipe.model_validate(payload)

    @pytest.mark.parametrize(
        ("interval", "shift"),
        [([[0, 4]], -1), ([[124, 128]], 4), ([[48, 80]], 60)],
    )
    def test_shifted_pattern_out_of_bounds_rejected(
        self, interval: list[list[int]], shift: int
    ) -> None:
        payload = valid_recipe_payload()
        payload["steps"][3]["open_intervals"] = interval
        payload["steps"][3]["mask_shift"] = shift
        with pytest.raises(ValidationError):
            Recipe.model_validate(payload)

    def test_cmp_stop_z_beyond_height_rejected(self) -> None:
        payload = valid_recipe_payload()
        payload["steps"][7]["stop_z"] = 97
        with pytest.raises(ValidationError):
            Recipe.model_validate(payload)

    def test_wrong_schema_version_rejected(self) -> None:
        payload = valid_recipe_payload()
        payload["schema_version"] = "2.0"
        with pytest.raises(ValidationError):
            Recipe.model_validate(payload)

    def test_missing_simulation_rejected(self) -> None:
        payload = valid_recipe_payload()
        del payload["simulation"]
        with pytest.raises(ValidationError):
            Recipe.model_validate(payload)

    def test_extra_fields_rejected(self) -> None:
        payload = valid_recipe_payload()
        payload["extra"] = True
        with pytest.raises(ValidationError):
            Recipe.model_validate(payload)

    def test_recipe_is_frozen(self) -> None:
        recipe = Recipe.model_validate(valid_recipe_payload())
        with pytest.raises(ValidationError):
            recipe.recipe_id = "other_recipe"

    def test_unknown_step_lookup_raises_key_error(self) -> None:
        recipe = Recipe.model_validate(valid_recipe_payload())
        with pytest.raises(KeyError):
            recipe.step_by_id("S99")


class TestFaultSpec:
    @pytest.mark.parametrize(
        ("step_id", "fault_type", "parameters"),
        [
            ("S03", "MASK_SHIFT", {"mask_shift": 4}),
            ("S03", "MASK_SHIFT", {"mask_shift": -3}),
            ("S04", "OVERETCH", {"extra_depth": 2}),
            ("S06", "UNDERDEPOSIT", {"delta": 4}),
            ("S04", "PARTICLE_BLOCK", {"x_start": 50, "x_end": 52}),
        ],
    )
    def test_valid_faults(self, step_id: str, fault_type: str, parameters: dict[str, int]) -> None:
        fault = FaultSpec(step_id=step_id, fault_type=fault_type, parameters=parameters)
        assert fault.fault_type == fault_type
        assert fault.parameters == parameters

    @pytest.mark.parametrize(
        ("fault_type", "parameters"),
        [
            ("MASK_SHIFT", {"mask_shift": 0}),
            ("MASK_SHIFT", {"mask_shift": 2}),
            ("MASK_SHIFT", {"mask_shift": 7}),
            ("MASK_SHIFT", {"dx": 4}),
            ("MASK_SHIFT", {"mask_shift": 4, "extra": 1}),
            ("OVERETCH", {"extra_depth": 1}),
            ("OVERETCH", {"extra_depth": 7}),
            ("OVERETCH", {"delta": 2}),
            ("UNDERDEPOSIT", {"delta": 3}),
            ("UNDERDEPOSIT", {"delta": 9}),
            ("UNDERDEPOSIT", {"delta": 4.5}),
            ("PARTICLE_BLOCK", {"x_start": 50, "x_end": 51}),
            ("PARTICLE_BLOCK", {"x_start": 50, "x_end": 58}),
            ("PARTICLE_BLOCK", {"x_start": -1, "x_end": 1}),
            ("PARTICLE_BLOCK", {"x_start": 52, "x_end": 52}),
            ("PARTICLE_BLOCK", {"x_start": 50}),
        ],
    )
    def test_invalid_parameters_rejected(self, fault_type: str, parameters: dict[str, Any]) -> None:
        with pytest.raises(ValidationError):
            FaultSpec(step_id="S03", fault_type=fault_type, parameters=parameters)

    def test_empty_parameters_rejected(self) -> None:
        with pytest.raises(ValidationError):
            FaultSpec(step_id="S03", fault_type="MASK_SHIFT", parameters={})

    def test_parameters_are_deeply_immutable(self) -> None:
        fault = FaultSpec(step_id="S03", fault_type="MASK_SHIFT", parameters={"mask_shift": 4})
        assert isinstance(fault.parameters, Mapping)
        with pytest.raises(TypeError):
            fault.parameters["mask_shift"] = 999  # type: ignore[index]
        with pytest.raises(TypeError):
            del fault.parameters["mask_shift"]  # type: ignore[attr-defined]
        with pytest.raises(AttributeError):
            fault.parameters.update({"mask_shift": 999})  # type: ignore[attr-defined]
        with pytest.raises(AttributeError):
            fault.parameters.pop("mask_shift")  # type: ignore[attr-defined]
        with pytest.raises(AttributeError):
            fault.parameters.clear()  # type: ignore[attr-defined]
        assert fault.parameters["mask_shift"] == 4

    def test_parameters_copy_their_source_mapping(self) -> None:
        source = {"mask_shift": 4}
        fault = FaultSpec(step_id="S03", fault_type="MASK_SHIFT", parameters=source)
        source["mask_shift"] = 3
        source["extra"] = 1
        assert dict(fault.parameters) == {"mask_shift": 4}

    def test_parameters_stay_immutable_after_model_copy(self) -> None:
        fault = FaultSpec(step_id="S03", fault_type="MASK_SHIFT", parameters={"mask_shift": 4})
        copied = fault.model_copy(update={"parameters": {"mask_shift": 3}})
        assert isinstance(copied.parameters, Mapping)
        assert dict(copied.parameters) == {"mask_shift": 3}
        with pytest.raises(TypeError):
            copied.parameters["mask_shift"] = 999  # type: ignore[index]
        with pytest.raises(AttributeError):
            copied.parameters.update({"mask_shift": 999})  # type: ignore[attr-defined]

    @pytest.mark.parametrize(
        "parameters",
        [{"mask_shift": 2}, {"mask_shift": 4, "extra": 1}],
    )
    def test_invalid_parameters_after_model_copy_rejected(self, parameters: dict[str, int]) -> None:
        fault = FaultSpec(step_id="S03", fault_type="MASK_SHIFT", parameters={"mask_shift": 4})
        with pytest.raises(ValidationError):
            fault.model_copy(update={"parameters": parameters})

    def test_parameters_stay_immutable_after_model_construct(self) -> None:
        fault = FaultSpec.model_construct(
            step_id="S03", fault_type="MASK_SHIFT", parameters={"mask_shift": 4}
        )
        assert isinstance(fault.parameters, Mapping)
        with pytest.raises(TypeError):
            fault.parameters["mask_shift"] = 999  # type: ignore[index]
        with pytest.raises(AttributeError):
            fault.parameters.clear()  # type: ignore[attr-defined]

    def test_parameters_stay_immutable_after_deprecated_copy(self) -> None:
        fault = FaultSpec(step_id="S03", fault_type="MASK_SHIFT", parameters={"mask_shift": 4})
        copied = fault.copy(update={"parameters": {"mask_shift": 3}})
        assert isinstance(copied.parameters, Mapping)
        assert dict(copied.parameters) == {"mask_shift": 3}
        with pytest.raises(TypeError):
            copied.parameters["mask_shift"] = 999  # type: ignore[index]
        with pytest.raises(AttributeError):
            copied.parameters.update({"mask_shift": 999})  # type: ignore[attr-defined]

    def test_deprecated_copy_rejects_invalid_parameters(self) -> None:
        fault = FaultSpec(step_id="S03", fault_type="MASK_SHIFT", parameters={"mask_shift": 4})
        with pytest.raises(ValidationError):
            fault.copy(update={"parameters": {"mask_shift": 999}})

    def test_parameters_serialize_as_a_plain_json_object(self) -> None:
        fault = FaultSpec(step_id="S03", fault_type="MASK_SHIFT", parameters={"mask_shift": 4})
        dumped = fault.model_dump()
        assert dumped["parameters"] == {"mask_shift": 4}
        assert type(dumped["parameters"]) is dict
        assert FaultSpec.model_validate_json(fault.model_dump_json()) == fault

    def test_unknown_fault_type_rejected(self) -> None:
        with pytest.raises(ValidationError):
            FaultSpec(
                step_id="S03",
                fault_type="SCRATCH",
                parameters={"depth": 1},
            )

    def test_extra_fault_field_rejected(self) -> None:
        with pytest.raises(ValidationError):
            FaultSpec(
                step_id="S03",
                fault_type="MASK_SHIFT",
                parameters={"mask_shift": 4},
                note="hidden",
            )

    def test_fault_rejects_boolean_parameter(self) -> None:
        with pytest.raises(ValidationError):
            FaultSpec(
                step_id="S03",
                fault_type="MASK_SHIFT",
                parameters={"mask_shift": True},
            )

    def test_compatible_faults_pass_recipe_check(self) -> None:
        recipe = Recipe.model_validate(valid_recipe_payload())
        for step_id, fault_type, parameters in [
            ("S03", "MASK_SHIFT", {"mask_shift": 4}),
            ("S04", "OVERETCH", {"extra_depth": 4}),
            ("S04", "PARTICLE_BLOCK", {"x_start": 50, "x_end": 54}),
            ("S06", "UNDERDEPOSIT", {"delta": 6}),
        ]:
            FaultSpec(
                step_id=step_id, fault_type=fault_type, parameters=parameters
            ).validate_against_recipe(recipe)

    @pytest.mark.parametrize(
        ("step_id", "fault_type", "parameters"),
        [
            ("S04", "MASK_SHIFT", {"mask_shift": 4}),
            ("S03", "OVERETCH", {"extra_depth": 4}),
            ("S03", "PARTICLE_BLOCK", {"x_start": 50, "x_end": 54}),
            ("S01", "UNDERDEPOSIT", {"delta": 4}),
            ("S03", "UNDERDEPOSIT", {"delta": 4}),
            ("S99", "OVERETCH", {"extra_depth": 4}),
        ],
    )
    def test_incompatible_faults_fail_recipe_check(
        self, step_id: str, fault_type: str, parameters: dict[str, int]
    ) -> None:
        recipe = Recipe.model_validate(valid_recipe_payload())
        fault = FaultSpec(step_id=step_id, fault_type=fault_type, parameters=parameters)
        with pytest.raises(ValueError):
            fault.validate_against_recipe(recipe)


class TestObservationProfile:
    def test_valid_profile(self) -> None:
        profile = ObservationProfile(public_height_probe_x=(16, 32, 48, 64, 80, 96))
        assert profile.image_shape == (48, 64)
        assert profile.label_flip_probability == 0.02

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"public_height_probe_x": ()},
            {"public_height_probe_x": (-1,)},
            {"public_height_probe_x": (16, 16)},
            {"public_height_probe_x": (16,), "image_shape": (0, 64)},
            {"public_height_probe_x": (16,), "image_shape": (48, 0)},
            {"public_height_probe_x": (16,), "label_flip_probability": -0.1},
            {"public_height_probe_x": (16,), "label_flip_probability": 1.5},
            {"public_height_probe_x": (16,), "height_sigma": 0.0},
        ],
    )
    def test_invalid_profiles_rejected(self, kwargs: dict[str, Any]) -> None:
        with pytest.raises(ValidationError):
            ObservationProfile(**kwargs)


class TestPublicCase:
    def test_valid_public_case(self) -> None:
        case = PublicCase.model_validate(valid_public_case_payload())
        assert case.case_id == "CASE-001"
        assert case.inspection_budget == 8
        assert len(case.allowed_probes) == 3

    def test_json_round_trip(self) -> None:
        case = PublicCase.model_validate(valid_public_case_payload())
        assert PublicCase.model_validate_json(case.model_dump_json()) == case

    def test_public_simulation_never_serializes_seed(self) -> None:
        case = PublicCase.model_validate(valid_public_case_payload())
        dumped = json.loads(case.model_dump_json())
        assert set(dumped["simulation"]) == {"width", "height", "substrate_start_z"}
        assert "seed" not in dumped["simulation"]

    def test_public_simulation_rejects_seed(self) -> None:
        payload = valid_public_case_payload()
        payload["simulation"]["seed"] = 42
        with pytest.raises(ValidationError):
            PublicCase.model_validate(payload)

    def test_simulation_config_instance_with_seed_rejected(self) -> None:
        payload = valid_public_case_payload()
        payload["simulation"] = SimulationConfig(
            width=128, height=96, substrate_start_z=64, seed=777
        )
        with pytest.raises(ValidationError):
            PublicCase.model_validate(payload)

    def test_plain_public_simulation_instance_has_no_seed(self) -> None:
        payload = valid_public_case_payload()
        payload["simulation"] = PublicSimulationConfig()
        case = PublicCase.model_validate(payload)
        assert type(case.simulation) is PublicSimulationConfig
        assert not hasattr(case.simulation, "seed")

    def test_private_truth_fields_rejected(self) -> None:
        payload = valid_public_case_payload()
        payload["true_hypothesis"] = {
            "step_id": "S03",
            "fault_type": "MASK_SHIFT",
            "parameters": {"mask_shift": 4},
        }
        with pytest.raises(ValidationError):
            PublicCase.model_validate(payload)

    def test_master_seed_rejected(self) -> None:
        payload = valid_public_case_payload()
        payload["master_seed"] = 20001
        with pytest.raises(ValidationError):
            PublicCase.model_validate(payload)

    @pytest.mark.parametrize(
        "file_field",
        ["public_image_file", "published_observations_file"],
    )
    @pytest.mark.parametrize(
        "bad_path",
        [
            "C:/outside/observed.png",
            "/outside/observed.png",
            "../observed.png",
            "\\rooted\\truth.json",
            "/rooted/x",
            "\\rooted",
        ],
    )
    def test_unsafe_paths_rejected(self, file_field: str, bad_path: str) -> None:
        payload = valid_public_case_payload()
        payload[file_field] = bad_path
        with pytest.raises(ValidationError):
            PublicCase.model_validate(payload)

    def test_rooted_windows_path_rejected_but_project_relative_path_accepted(self) -> None:
        payload = valid_public_case_payload()
        payload["public_image_file"] = "\\rooted\\truth.json"
        with pytest.raises(ValidationError, match="relative to the project root"):
            PublicCase.model_validate(payload)

        payload["public_image_file"] = "data/cases/observed_lowres.png"
        case = PublicCase.model_validate(payload)
        assert case.public_image_file == "data/cases/observed_lowres.png"

    @pytest.mark.parametrize(
        "file_field",
        ["public_image_file", "published_observations_file"],
    )
    @pytest.mark.parametrize(
        "bad_path",
        [
            "data/private/truth.json",
            "data\\private\\truth.json",
            "./data/private/truth.json",
            "data//private/truth.json",
            "data/./private/truth.json",
            "DATA/Private/truth.json",
            "data/private",
            "data./private./truth.json",
            "data /private/x",
            "data\\private.\\x",
            "data/private /truth.json",
            "DATA./Private./truth.json",
            "data.../private.../truth.json",
            "data/private::$INDEX_ALLOCATION/truth.json",
            "data/private::$DATA",
            "data/private:stream",
            "data/PRIVAT~1/truth.json",
            "data/private~1/truth.json",
            "DATA/PRIVAT~1/TRUTH.JSON",
        ],
    )
    def test_paths_into_private_data_rejected(self, file_field: str, bad_path: str) -> None:
        payload = valid_public_case_payload()
        payload[file_field] = bad_path
        with pytest.raises(ValidationError, match="data/private"):
            PublicCase.model_validate(payload)

    @pytest.mark.parametrize(
        "good_path",
        [
            "observed_lowres.png",
            "data/cases/CASE-001/observed_lowres.png",
            "data/cases/private_looking_name.png",
            "data/private_notes/public.md",
            "data/cases./observed_lowres.png",
            "data/cases/observed_lowres.png",
        ],
    )
    def test_paths_outside_private_data_accepted(self, good_path: str) -> None:
        payload = valid_public_case_payload()
        payload["public_image_file"] = good_path
        case = PublicCase.model_validate(payload)
        assert case.public_image_file == good_path

    @pytest.mark.parametrize(
        "bad_hash",
        ["sha256:abc", "sha256:" + "A" * 64, "md5:" + "a" * 64, "a" * 64],
    )
    def test_bad_recipe_hash_rejected(self, bad_hash: str) -> None:
        payload = valid_public_case_payload()
        payload["recipe_hash"] = bad_hash
        with pytest.raises(ValidationError):
            PublicCase.model_validate(payload)

    @pytest.mark.parametrize(
        "mutate",
        [
            lambda p: p.update({"inspection_budget": -1}),
            lambda p: p.update({"allowed_probes": []}),
            lambda p: p.update({"allowed_probes": ["HEIGHT_PROBE", "HEIGHT_PROBE"]}),
            lambda p: p.update({"allowed_probes": ["XRAY"]}),
            lambda p: p["observation_profile"].update({"public_height_probe_x": [16, 128]}),
            lambda p: p["observation_profile"].update({"public_height_probe_x": [16, -1]}),
            lambda p: p.update({"schema_version": "2.0"}),
            lambda p: p.update({"case_id": "bad id!"}),
        ],
    )
    def test_invalid_public_cases_rejected(self, mutate: Any) -> None:
        payload = valid_public_case_payload()
        mutate(payload)
        with pytest.raises(ValidationError):
            PublicCase.model_validate(payload)


class TestPrivateTruth:
    def test_valid_private_truth(self) -> None:
        truth = PrivateTruth.model_validate(valid_private_truth_payload())
        assert truth.true_hypothesis is not None
        assert truth.true_hypothesis.fault_type == "MASK_SHIFT"

    def test_no_fault_truth_allowed(self) -> None:
        payload = valid_private_truth_payload()
        payload["true_hypothesis"] = None
        truth = PrivateTruth.model_validate(payload)
        assert truth.true_hypothesis is None

    def test_json_round_trip(self) -> None:
        truth = PrivateTruth.model_validate(valid_private_truth_payload())
        assert PrivateTruth.model_validate_json(truth.model_dump_json()) == truth

    @pytest.mark.parametrize(
        "mutate",
        [
            lambda p: p.update({"master_seed": -1}),
            lambda p: p.update({"identifiability_tag": "unknown"}),
            lambda p: p.update({"golden_final_grid_sha256": "bad"}),
            lambda p: p.update({"faulty_final_grid_sha256": "sha256:xyz"}),
            lambda p: p.update({"schema_version": "2.0"}),
            lambda p: p.update({"extra": 1}),
            lambda p: p.update(
                {
                    "true_hypothesis": {
                        "step_id": "S03",
                        "fault_type": "MASK_SHIFT",
                        "parameters": {"mask_shift": 2},
                    }
                }
            ),
        ],
    )
    def test_invalid_private_truth_rejected(self, mutate: Any) -> None:
        payload = valid_private_truth_payload()
        mutate(payload)
        with pytest.raises(ValidationError):
            PrivateTruth.model_validate(payload)


def valid_case_bundle() -> CaseBundle:
    return CaseBundle(
        public_case=PublicCase.model_validate(valid_public_case_payload()),
        private_truth=PrivateTruth.model_validate(valid_private_truth_payload()),
    )


@pytest.fixture(params=[("data",), ("data", "private")])
def junction_repo(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[Path, Path]]:
    if os.name != "nt":
        pytest.skip("junction regression requires Windows")

    import _winapi

    link_parts: tuple[str, ...] = request.param
    ORCHESTRA_TMP.mkdir(parents=True, exist_ok=True)
    base = Path(tempfile.mkdtemp(prefix="p0fix7-junction-", dir=ORCHESTRA_TMP))
    repo = base / "repo"
    outside = base / "outside"
    repo.mkdir()
    outside.mkdir()
    link = repo.joinpath(*link_parts)
    link.parent.mkdir(parents=True, exist_ok=True)
    try:
        _winapi.CreateJunction(str(outside), str(link))
    except OSError as exc:
        shutil.rmtree(base, ignore_errors=True)
        pytest.skip(f"junction creation was not permitted: {exc}")

    try:
        monkeypatch.chdir(repo)
        yield repo, outside
    finally:
        os.chdir(ORCHESTRA_TMP)
        try:
            os.rmdir(link)
        except OSError:
            pass
        shutil.rmtree(base, ignore_errors=True)


class TestCaseBundle:
    def test_bundle_pairs_public_case_and_private_truth(self) -> None:
        bundle = valid_case_bundle()
        assert bundle.case_id == "CASE-001"
        assert bundle.public_case.case_id == bundle.private_truth.case_id
        assert bundle.private_truth.true_hypothesis is not None

    def test_bundle_allows_no_fault_truth(self) -> None:
        payload = valid_private_truth_payload()
        payload["true_hypothesis"] = None
        bundle = CaseBundle(
            public_case=PublicCase.model_validate(valid_public_case_payload()),
            private_truth=PrivateTruth.model_validate(payload),
        )
        assert bundle.private_truth.true_hypothesis is None

    def test_bundle_rejects_mismatched_case_ids(self) -> None:
        truth_payload = valid_private_truth_payload()
        truth_payload["case_id"] = "CASE-999"
        with pytest.raises(ValidationError, match="same case_id"):
            CaseBundle(
                public_case=PublicCase.model_validate(valid_public_case_payload()),
                private_truth=PrivateTruth.model_validate(truth_payload),
            )

    @pytest.mark.parametrize(
        "payload",
        [
            {},
            {"public_case": valid_public_case_payload()},
            {"private_truth": valid_private_truth_payload()},
        ],
    )
    def test_bundle_requires_both_halves(self, payload: dict[str, Any]) -> None:
        with pytest.raises(ValidationError):
            CaseBundle.model_validate(payload)

    def test_bundle_rejects_extra_fields(self) -> None:
        payload = {
            "public_case": valid_public_case_payload(),
            "private_truth": valid_private_truth_payload(),
            "leaked_truth": True,
        }
        with pytest.raises(ValidationError):
            CaseBundle.model_validate(payload)

    def test_bundle_validates_from_an_explicit_json_payload(self) -> None:
        bundle = valid_case_bundle()
        payload = {
            "public_case": valid_public_case_payload(),
            "private_truth": valid_private_truth_payload(),
        }
        assert CaseBundle.model_validate_json(json.dumps(payload)) == bundle

    def test_bundle_is_frozen(self) -> None:
        bundle = valid_case_bundle()
        with pytest.raises(ValidationError):
            bundle.public_case = PublicCase.model_validate(valid_public_case_payload())

    @pytest.mark.parametrize("mode", ["python", "json"])
    def test_whole_bundle_model_dump_is_rejected(self, mode: str) -> None:
        with pytest.raises(TypeError, match="cannot be exported as a whole"):
            valid_case_bundle().model_dump(mode=mode)

    def test_whole_bundle_model_dump_json_is_rejected(self) -> None:
        with pytest.raises(TypeError, match="cannot be exported as a whole"):
            valid_case_bundle().model_dump_json()

    @pytest.mark.parametrize("dump", ["dump_python", "dump_json"])
    def test_type_adapter_export_is_rejected(self, dump: str) -> None:
        adapter = TypeAdapter(CaseBundle)
        export = getattr(adapter, dump)

        with pytest.raises(PydanticSerializationError, match="cannot be exported as a whole"):
            export(valid_case_bundle())

    def test_base_model_serialization_and_nested_bundles_are_rejected(self) -> None:
        class Container(StrictModel):
            bundle: CaseBundle

        bundle = valid_case_bundle()
        container = Container(bundle=bundle)

        with pytest.raises(PydanticSerializationError, match="cannot be exported as a whole"):
            BaseModel.model_dump(bundle)
        with pytest.raises(PydanticSerializationError, match="cannot be exported as a whole"):
            BaseModel.model_dump_json(bundle)
        with pytest.raises(PydanticSerializationError, match="cannot be exported as a whole"):
            container.model_dump()
        with pytest.raises(PydanticSerializationError, match="cannot be exported as a whole"):
            container.model_dump_json()

    def test_whole_bundle_pickle_is_rejected(self) -> None:
        bundle = valid_case_bundle()
        with pytest.raises(TypeError, match="pickle"):
            pickle.dumps(bundle)
        with pytest.raises(TypeError, match="pickle"):
            bundle.__reduce__()
        with pytest.raises(TypeError, match="pickle"):
            bundle.__reduce_ex__(pickle.HIGHEST_PROTOCOL)
        with pytest.raises(TypeError, match="pickle"):
            bundle.__getstate__()

    def test_whole_bundle_copy_is_rejected(self) -> None:
        bundle = valid_case_bundle()
        with pytest.raises(TypeError, match="copy"):
            copy.copy(bundle)
        with pytest.raises(TypeError, match="deepcopy"):
            copy.deepcopy(bundle)
        with pytest.raises(TypeError, match="model_copy"):
            bundle.model_copy()

    def test_bundle_cannot_be_converted_to_a_mapping(self) -> None:
        bundle = valid_case_bundle()

        with pytest.raises(TypeError, match="mapping conversion"):
            dict(bundle)
        with pytest.raises(TypeError, match="mapping conversion"):
            bundle.keys()
        with pytest.raises(TypeError, match="mapping conversion"):
            bundle.items()
        with pytest.raises(TypeError, match="mapping conversion"):
            bundle.values()
        with pytest.raises(TypeError, match="mapping conversion"):
            TypeAdapter(dict[str, Any]).dump_json(dict(bundle))

    def test_export_public_contains_only_the_public_half(self) -> None:
        bundle = valid_case_bundle()
        public_payload = bundle.export_public()
        serialized = json.dumps(public_payload)

        assert public_payload == bundle.public_case.model_dump(mode="json")
        assert public_payload["case_id"] == "CASE-001"
        assert "private_truth" not in public_payload
        assert "master_seed" not in serialized
        assert "true_hypothesis" not in serialized

    def test_write_private_writes_inside_data_private(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.chdir(tmp_path)
        bundle = valid_case_bundle()

        target = bundle.write_private("data/private/CASE-001.json")

        assert target == (tmp_path / "data" / "private" / "CASE-001.json").resolve()
        payload = json.loads(target.read_text(encoding="utf-8"))
        assert payload["private_truth"]["master_seed"] == 20001
        assert payload["private_truth"]["true_hypothesis"]["parameters"]["mask_shift"] == 4
        assert CaseBundle.model_validate(payload) == bundle

    @pytest.mark.parametrize(
        "path",
        [
            "data/cases/CASE-001.json",
            "data/private",
            "data/private/../cases/CASE-001.json",
            "data/private_notes/CASE-001.json",
            "private/CASE-001.json",
            "CASE-001.json",
            "C:/tmp/CASE-001.json",
            "/data/private/CASE-001.json",
            "\\data\\private\\CASE-001.json",
            "data/private::$DATA",
            "data/PRIVAT~1/CASE-001.json",
        ],
    )
    def test_write_private_rejects_paths_outside_data_private(
        self, path: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.chdir(tmp_path)
        with pytest.raises(ValueError):
            valid_case_bundle().write_private(path)
        assert not (tmp_path / "data").exists()

    def test_write_private_rejects_a_junction_redirect(
        self, junction_repo: tuple[Path, Path]
    ) -> None:
        repo, outside = junction_repo

        with pytest.raises(ValueError, match="reparse point|data/private"):
            valid_case_bundle().write_private("data/private/leaked.json")

        assert not (outside / "leaked.json").exists()
        assert not (outside / "private" / "leaked.json").exists()
        assert not repo.joinpath("data", "private", "leaked.json").exists()


def test_all_public_models_are_frozen() -> None:
    case = PublicCase.model_validate(valid_public_case_payload())
    truth = PrivateTruth.model_validate(valid_private_truth_payload())
    bundle = valid_case_bundle()
    for model in (case, truth, bundle):
        with pytest.raises(ValidationError):
            model.case_id = "CASE-999"


def test_json_schemas_are_generated() -> None:
    for model in (
        PublicSimulationConfig,
        SimulationConfig,
        Recipe,
        FaultSpec,
        PublicCase,
        PrivateTruth,
        CaseBundle,
    ):
        json_schema = model.model_json_schema()
        assert json_schema["type"] == "object"
        assert "properties" in json_schema


def test_schema_version_constant() -> None:
    assert schema.SCHEMA_VERSION == "1.0"


def test_invalid_recipe_copy_does_not_mutate_source() -> None:
    payload = valid_recipe_payload()
    original = deepcopy(payload)
    payload["steps"][0]["substrate_z"] = 0
    with pytest.raises(ValidationError):
        Recipe.model_validate(payload)
    assert original["steps"][0]["substrate_z"] == 64
