"""VAL and TEST public ids are indexes. The seed stays private."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from silicon_csi.cases.generator import generate_case
from silicon_csi.cases.recipes import load_recipe
from silicon_csi.cases.schema import Recipe
from silicon_csi.cases.storage import save_case
from silicon_csi.evaluation.benchmark import (
    DEV_CATEGORIES,
    _test_case_id,
    _val_case_id,
    fault_for,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
RECIPE_PATH = PROJECT_ROOT / "recipes" / "via_basic_v1.json"


@pytest.fixture(scope="module")
def recipe() -> Recipe:
    return load_recipe(RECIPE_PATH)


@pytest.mark.parametrize(
    ("seed", "case_id", "expected"),
    [
        (10_000, _val_case_id(10_000), "VAL-001"),
        (10_099, _val_case_id(10_099), "VAL-100"),
        (20_000, _test_case_id(20_000), "TEST-001"),
        (20_099, _test_case_id(20_099), "TEST-100"),
    ],
)
def test_public_case_and_exported_files_omit_the_seed(
    recipe: Recipe,
    tmp_path: Path,
    seed: int,
    case_id: str,
    expected: str,
) -> None:
    assert case_id == expected
    assert str(seed) not in case_id

    category = DEV_CATEGORIES[seed % len(DEV_CATEGORIES)]
    fault = fault_for(seed, category, recipe)
    generated = generate_case(recipe, case_id, seed, fault)
    renamed = generate_case(recipe, "RENAMED", seed, fault)

    public = generated.bundle.public_case
    assert public.case_id == case_id
    assert str(seed) not in public.model_dump_json()
    assert np.array_equal(generated.observations.image, renamed.observations.image)
    assert [record.value for record in generated.observations.observations] == [
        record.value for record in renamed.observations.observations
    ]
    assert (
        generated.bundle.private_truth.identifiability_tag
        == renamed.bundle.private_truth.identifiability_tag
    )
    assert generated.bundle.private_truth.master_seed == seed

    stored = save_case(generated.bundle, generated.observations, base=tmp_path)
    seed_text = str(seed)
    for path in (stored.public_case, stored.observations):
        assert seed_text not in path.read_text(encoding="utf-8")
    assert seed_text not in stored.public_case.name
    assert seed_text not in stored.public_image.name
    assert seed_text not in stored.observations.name
    with Image.open(stored.public_image) as image:
        assert all(seed_text not in str(value) for value in image.info.values())

    private_text = stored.private_truth.read_text(encoding="utf-8")
    assert f'"master_seed": {seed}' in private_text
