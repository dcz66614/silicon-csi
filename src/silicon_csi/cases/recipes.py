"""Recipe loading helpers."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from silicon_csi.cases.schema import Recipe


def recipe_hash(recipe: Recipe) -> str:
    """Return a public hash of the recipe, excluding its private seed."""

    payload = recipe.model_dump(mode="json")
    payload["simulation"].pop("seed", None)
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def load_recipe(path: str | Path) -> Recipe:
    """Load and strictly validate one recipe JSON file."""

    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    return Recipe.model_validate(payload)
