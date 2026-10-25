"""Generator identifiability tags stay on the private truth."""

from __future__ import annotations

from pathlib import Path

import pytest

from silicon_csi.cases import generator
from silicon_csi.cases.generator import generate_case
from silicon_csi.cases.recipes import load_recipe
from silicon_csi.cases.schema import FaultSpec, Recipe

PROJECT_ROOT = Path(__file__).resolve().parents[2]
RECIPE_PATH = PROJECT_ROOT / "recipes" / "via_basic_v1.json"
DIAGNOSTICS_ROOT = PROJECT_ROOT / "src" / "silicon_csi" / "diagnostics"


@pytest.fixture
def recipe() -> Recipe:
    return load_recipe(RECIPE_PATH)


def test_distinct_mask_shift_is_identifiable(recipe: Recipe) -> None:
    fault = FaultSpec(step_id="S03", fault_type="MASK_SHIFT", parameters={"mask_shift": 6})
    generated = generate_case(recipe, "CASE-CLEAR", 11, fault)

    truth = generated.bundle.private_truth
    public = generated.bundle.public_case.model_dump(mode="json")
    assert truth.identifiability_tag == "identifiable"
    assert truth.master_seed == 11
    assert "identifiability_tag" not in public


def test_aliased_particle_is_nonidentifiable(recipe: Recipe) -> None:
    # Width 2 at x=49 and width 4 at x=48 share the public image and heights.
    fault = FaultSpec(
        step_id="S04",
        fault_type="PARTICLE_BLOCK",
        parameters={"x_start": 49, "x_end": 51},
    )
    generated = generate_case(recipe, "CASE-ALIAS", 12, fault)

    assert generated.bundle.private_truth.identifiability_tag == "nonidentifiable"
    assert "identifiability_tag" not in generated.bundle.public_case.model_dump(mode="json")


def test_failed_check_uses_requires_validation(
    recipe: Recipe,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def unavailable(*args: object, **kwargs: object) -> object:
        raise RuntimeError("candidate set unavailable")

    monkeypatch.setattr(generator, "_candidate_observations", unavailable)
    generated = generate_case(recipe, "CASE-OPEN", 9)

    truth = generated.bundle.private_truth
    assert truth.identifiability_tag == "requires_validation"
    assert truth.master_seed == 9
    assert generated.observations.image.size > 0


def test_diagnostics_do_not_read_the_identifiability_tag() -> None:
    sources = list(DIAGNOSTICS_ROOT.glob("*.py"))
    assert sources
    for path in sources:
        text = path.read_text(encoding="utf-8")
        assert "identifiability_tag" not in text
        assert "PrivateTruth" not in text
