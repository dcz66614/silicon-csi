"""Cached nominal simulations and public case reads."""

from __future__ import annotations

import streamlit as st

from silicon_csi.application import (
    case_index,
    nominal_simulation,
    public_observation_grid,
    recent_case_summaries,
    recipe_steps,
)


@st.cache_resource(show_spinner="Simulating the nominal recipe")
def cached_simulation(recipe_path: str):
    """Keep one ``SimulationResult`` for a recipe path."""

    return nominal_simulation(recipe_path)


@st.cache_data(show_spinner=False)
def cached_recipe_steps(recipe_path: str) -> tuple[dict[str, object], ...]:
    """Keep the nominal step table for a recipe path."""

    return recipe_steps(recipe_path)


@st.cache_data(show_spinner=False)
def cached_public_cases(
    base: str,
    _token: tuple[tuple[str, int], ...],
    limit: int | None,
) -> tuple[list[dict[str, object]], list[str]]:
    """Keep the public case index. ``_token`` drops the cache when files change."""

    if limit is None:
        return case_index(base)
    return recent_case_summaries(base, limit)


@st.cache_data(show_spinner=False)
def cached_observation(case_id: str, base: str, mtime_ns: int):
    """Keep one public observation grid. ``mtime_ns`` is the cache key."""

    if isinstance(mtime_ns, bool) or not isinstance(mtime_ns, int):
        raise ValueError("mtime_ns must be an integer")
    return public_observation_grid(case_id, base)
