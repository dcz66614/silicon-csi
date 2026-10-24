"""Target snapshot beside the public observation image."""

from __future__ import annotations

import streamlit as st

from silicon_csi.application import (
    GOLDEN_RECIPE_FILE,
    REPO_ROOT,
    frames_from_result,
    public_case_mtime_ns,
    public_case_token,
    recipe_file,
)
from silicon_csi.reporting.plots import WATERMARK, plot_grid
from silicon_csi.ui.cache import cached_observation, cached_public_cases, cached_simulation


def _show_grid(grid, title: str, key: str) -> None:
    st.plotly_chart(
        plot_grid(grid, title=title),
        width="stretch",
        theme=None,
        key=key,
    )


def render_target_and_observation(case_id: str, recipe_id: str, root: str) -> None:
    """Nominal final snapshot beside the published observation for one case."""

    recipe_path = recipe_file(recipe_id, root)
    if not recipe_path.is_file():
        st.error(f"Recipe file for {recipe_id} is not in recipes/.")
        return

    result = cached_simulation(str(recipe_path))
    target = frames_from_result(result)[-1]
    left, right = st.columns(2)
    with left:
        st.markdown("**Target**")
        _show_grid(target, "target", "target-grid")
    with right:
        st.markdown("**Public observation**")
        try:
            observed = cached_observation(
                str(case_id), root, public_case_mtime_ns(str(case_id), root)
            )
        except (OSError, ValueError) as exc:
            st.error(f"Public observation could not be read: {exc}")
            return
        _show_grid(observed, "observation", "observation-grid")
        st.caption(
            f"Target {target.shape[0]}x{target.shape[1]} cells. "
            f"Public observation {observed.shape[0]}x{observed.shape[1]} cells. "
            "The grids are not resized."
        )
        st.caption(
            "Materials are named in the colour bar and the hover label, not by colour alone."
        )


def render_compare() -> None:
    """Nominal final snapshot and one public observation, side by side."""

    st.title("Target vs observation")
    st.header("Design target and public observation")
    st.subheader("Material names are in the legend and the hover label")
    st.warning(WATERMARK + " Private labels are not loaded.")

    root = str(REPO_ROOT)
    cases, rejected = cached_public_cases(root, public_case_token(root), None)
    if rejected:
        st.caption("Skipped public files that failed validation: " + ", ".join(rejected))

    if not cases:
        st.info("No public cases under data/cases. The figure below is the nominal target.")
        if not GOLDEN_RECIPE_FILE.is_file():
            st.error("The nominal recipe file is missing.")
            return
        result = cached_simulation(str(GOLDEN_RECIPE_FILE))
        _show_grid(frames_from_result(result)[-1], "target", "target-grid")
        return

    ids = [str(row["case_id"]) for row in cases]
    if st.session_state.get("case_id") not in ids:
        st.session_state.pop("case_id", None)
    case_id = st.selectbox("Public case", ids, key="case_id")
    selected = next(row for row in cases if row["case_id"] == case_id)
    render_target_and_observation(str(case_id), str(selected["recipe_id"]), root)
