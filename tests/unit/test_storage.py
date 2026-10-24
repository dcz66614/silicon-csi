"""T10/T11: public/private two-path storage and generated observations."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from silicon_csi.cases.generator import GeneratedCase, generate_case, recipe_hash
from silicon_csi.cases.recipes import load_recipe
from silicon_csi.cases.schema import FaultSpec, Recipe
from silicon_csi.cases.storage import (
    load_observations,
    load_private_truth,
    load_public_case,
    private_truth_path,
    public_case_path,
    save_case,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
RECIPE_PATH = PROJECT_ROOT / "recipes" / "via_basic_v1.json"
PRIVATE_FIELDS = (
    "true_hypothesis",
    "master_seed",
    "golden_final_grid_sha256",
    "faulty_final_grid_sha256",
)


@pytest.fixture
def recipe() -> Recipe:
    return load_recipe(RECIPE_PATH)


@pytest.fixture
def generated(recipe: Recipe) -> GeneratedCase:
    fault = FaultSpec(step_id="S03", fault_type="MASK_SHIFT", parameters={"mask_shift": 4})
    return generate_case(recipe, "CASE-001", 20001, fault)


class TestGenerator:
    def test_public_half_has_no_seed_or_truth(self, generated: GeneratedCase) -> None:
        public = generated.bundle.public_case
        payload = json.loads(public.model_dump_json())

        assert public.case_id == "CASE-001"
        assert not hasattr(public.simulation, "seed")
        assert set(payload["simulation"]) == {"width", "height", "substrate_start_z"}
        assert set(payload).isdisjoint(PRIVATE_FIELDS)

    def test_private_truth_keeps_the_hypothesis_and_digests(self, generated: GeneratedCase) -> None:
        truth = generated.bundle.private_truth
        assert truth.case_id == "CASE-001"
        assert truth.true_hypothesis is not None
        assert truth.true_hypothesis.fault_type == "MASK_SHIFT"
        assert truth.master_seed == 20001
        assert truth.golden_final_grid_sha256 != truth.faulty_final_grid_sha256

    def test_h0_case_has_equal_golden_and_faulty_digests(self, recipe: Recipe) -> None:
        generated = generate_case(recipe, "CASE-H0", 7)
        truth = generated.bundle.private_truth
        assert truth.true_hypothesis is None
        assert truth.golden_final_grid_sha256 == truth.faulty_final_grid_sha256

    def test_recipe_hash_is_stable_and_does_not_depend_on_the_seed(self, recipe: Recipe) -> None:
        first = recipe_hash(recipe)
        second = recipe_hash(recipe)
        reseeded_simulation = recipe.simulation.model_copy(update={"seed": 99})
        reseeded = recipe.model_copy(update={"simulation": reseeded_simulation})

        assert first == second
        assert first == recipe_hash(reseeded)
        assert first.startswith("sha256:") and len(first) == 71

    def test_observation_world_matches_the_public_profile(self, generated: GeneratedCase) -> None:
        public = generated.bundle.public_case
        service = generated.observations

        assert service.image.shape == public.observation_profile.image_shape
        assert tuple(record.x for record in service.observations) == (
            public.observation_profile.public_height_probe_x
        )
        assert service.remaining_budget == public.inspection_budget


class TestStorage:
    def test_public_and_private_files_are_written_to_separate_trees(
        self, generated: GeneratedCase, tmp_path: Path
    ) -> None:
        generated.observations.height_probe(16)
        stored = save_case(generated.bundle, generated.observations, base=tmp_path)

        assert stored.public_case == public_case_path("CASE-001", tmp_path)
        assert stored.private_truth == private_truth_path("CASE-001", tmp_path)
        assert stored.public_case.parent.parent == tmp_path / "data" / "cases"
        assert stored.private_truth.parent == tmp_path / "data" / "private"
        assert stored.public_image.is_file()
        assert stored.observations.is_file()

    def test_public_json_contains_no_truth_or_seed(
        self, generated: GeneratedCase, tmp_path: Path
    ) -> None:
        stored = save_case(generated.bundle, generated.observations, base=tmp_path)
        text = stored.public_case.read_text(encoding="utf-8")
        payload = json.loads(text)

        assert "master_seed" not in text
        assert "true_hypothesis" not in text
        assert "golden_final_grid_sha256" not in text
        assert "faulty_final_grid_sha256" not in text
        assert "seed" not in text
        assert set(payload["simulation"]) == {"width", "height", "substrate_start_z"}

    def test_private_json_contains_the_truth(
        self, generated: GeneratedCase, tmp_path: Path
    ) -> None:
        stored = save_case(generated.bundle, generated.observations, base=tmp_path)
        payload = json.loads(stored.private_truth.read_text(encoding="utf-8"))

        assert payload["case_id"] == "CASE-001"
        assert payload["master_seed"] == 20001
        assert payload["true_hypothesis"]["fault_type"] == "MASK_SHIFT"
        assert payload["golden_final_grid_sha256"] != payload["faulty_final_grid_sha256"]

    def test_public_and_private_halves_load_back(
        self, generated: GeneratedCase, tmp_path: Path
    ) -> None:
        stored = save_case(generated.bundle, generated.observations, base=tmp_path)

        public = load_public_case("CASE-001", base=tmp_path)
        truth = load_private_truth("CASE-001", base=tmp_path)

        assert public == generated.bundle.public_case
        assert truth == generated.bundle.private_truth
        assert public.case_id == truth.case_id
        assert stored.public_case.is_file() and stored.private_truth.is_file()

    def test_image_and_observation_history_are_saved(
        self, generated: GeneratedCase, tmp_path: Path
    ) -> None:
        service = generated.observations
        service.height_probe(16)
        stored = save_case(generated.bundle, service, base=tmp_path)

        with Image.open(stored.public_image) as image:
            assert image.size == tuple(
                reversed(generated.bundle.public_case.observation_profile.image_shape)
            )

        records = load_observations(generated.bundle.public_case, base=tmp_path)
        assert len(records) == len(service.observations)
        assert records[-1]["probe"] == "HEIGHT_PROBE"
        assert records[-1]["x"] == 16
        assert records[-1]["cost"] == 1

    def test_saved_image_matches_the_service_image(
        self, generated: GeneratedCase, tmp_path: Path
    ) -> None:
        stored = save_case(generated.bundle, generated.observations, base=tmp_path)
        with Image.open(stored.public_image) as image:
            saved = np.asarray(image)

        assert saved.shape == (*generated.observations.image.shape, 3)

    def test_invalid_case_identifier_is_rejected(self) -> None:
        for case_id in ("../private/CASE", "CASE/001", "", "1CASE"):
            with pytest.raises(ValueError):
                public_case_path(case_id)

    def test_save_case_requires_the_matching_bundle_and_service(
        self, generated: GeneratedCase, tmp_path: Path
    ) -> None:
        with pytest.raises(ValueError, match="bundle"):
            save_case("not-a-bundle", generated.observations, base=tmp_path)
        with pytest.raises(ValueError, match="observations"):
            save_case(generated.bundle, "not-observations", base=tmp_path)
