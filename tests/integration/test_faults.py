from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from silicon_csi.cases.recipes import load_recipe
from silicon_csi.cases.schema import FaultSpec, Recipe
from silicon_csi.core.materials import Material
from silicon_csi.core.simulator import simulate

PROJECT_ROOT = Path(__file__).resolve().parents[2]
RECIPE_PATH = PROJECT_ROOT / "recipes" / "via_basic_v1.json"


@pytest.fixture
def recipe() -> Recipe:
    return load_recipe(RECIPE_PATH)


@pytest.mark.parametrize(
    ("step_id", "fault_type", "parameters"),
    [
        ("S03", "MASK_SHIFT", {"mask_shift": 4}),
        ("S04", "OVERETCH", {"extra_depth": 2}),
        ("S06", "UNDERDEPOSIT", {"delta": 4}),
        ("S04", "PARTICLE_BLOCK", {"x_start": 50, "x_end": 52}),
    ],
)
def test_fault_changes_geometry_without_mutating_recipe_or_file(
    recipe: Recipe, step_id: str, fault_type: str, parameters: dict[str, int]
) -> None:
    original = recipe.model_dump()
    original_file = RECIPE_PATH.read_bytes()
    nominal = simulate(recipe)
    fault = FaultSpec(step_id=step_id, fault_type=fault_type, parameters=parameters)

    result = simulate(recipe, overrides=fault)

    assert result.final_digest != nominal.final_digest
    assert recipe.model_dump() == original
    assert RECIPE_PATH.read_bytes() == original_file

    if fault_type == "MASK_SHIFT":
        assert np.all(result.snapshots[4].grid[49:52, 52:84] == Material.AIR)
        assert np.all(result.snapshots[4].grid[49:52, 48:52] == Material.RESIST)
    elif fault_type == "OVERETCH":
        assert np.all(result.snapshots[5].grid[64:66, 48:80] == Material.AIR)
    elif fault_type == "UNDERDEPOSIT":
        assert np.all(result.snapshots[7].grid[54:64, 48:80] == Material.METAL)
        assert np.all(result.snapshots[7].grid[50:54, 48:80] == Material.AIR)
    else:
        assert np.all(result.final_grid[52:64, 50:52] == Material.OXIDE)


@pytest.mark.parametrize(
    ("step_id", "fault_type", "parameters"),
    [
        ("S04", "MASK_SHIFT", {"mask_shift": 4}),
        ("S03", "OVERETCH", {"extra_depth": 2}),
        ("S03", "PARTICLE_BLOCK", {"x_start": 50, "x_end": 52}),
        ("S01", "UNDERDEPOSIT", {"delta": 4}),
    ],
)
def test_fault_with_incompatible_step_rejected(
    recipe: Recipe, step_id: str, fault_type: str, parameters: dict[str, int]
) -> None:
    fault = FaultSpec(step_id=step_id, fault_type=fault_type, parameters=parameters)

    with pytest.raises(ValueError, match="not compatible"):
        simulate(recipe, overrides=fault)


def test_fault_spec_mapping_key_must_match_step_id(recipe: Recipe) -> None:
    fault = FaultSpec(step_id="S03", fault_type="MASK_SHIFT", parameters={"mask_shift": 4})

    with pytest.raises(ValueError, match="does not match fault step id"):
        simulate(recipe, overrides={"S04": fault})


def test_particle_block_outside_pattern_opening_rejected(recipe: Recipe) -> None:
    fault = FaultSpec(
        step_id="S04", fault_type="PARTICLE_BLOCK", parameters={"x_start": 40, "x_end": 42}
    )

    with pytest.raises(ValueError, match="inside a preceding PATTERN opening"):
        simulate(recipe, overrides=fault)
