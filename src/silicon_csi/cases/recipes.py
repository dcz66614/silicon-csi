"""Recipe loading helpers."""

from __future__ import annotations

import json
from pathlib import Path

from silicon_csi.cases.schema import Recipe


def load_recipe(path: str | Path) -> Recipe:
    """Load and strictly validate one recipe JSON file."""

    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    return Recipe.model_validate(payload)
