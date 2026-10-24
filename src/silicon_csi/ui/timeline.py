"""Fabrication timeline. Frames are nominal SimulationResult snapshots."""

from __future__ import annotations

import json

import streamlit as st

from silicon_csi.application import (
    GOLDEN_RECIPE_FILE,
    frame_labels,
    frames_from_result,
    snapshot_overview,
)
from silicon_csi.reporting.plots import WATERMARK, plot_grid
from silicon_csi.ui.cache import cached_recipe_steps, cached_simulation


def _parameter_rows(parameters: dict[str, object]) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for key, value in parameters.items():
        if isinstance(value, str | int | float):
            text = str(value)
        else:
            text = json.dumps(value)
        rows.append({"parameter": key, "value": text})
    return rows


def render_timeline() -> None:
    """S00–S07 list, 2D cross-section, and the current overview."""

    st.title("Fabrication Timeline")
    st.header("Nominal process")
    if not GOLDEN_RECIPE_FILE.is_file():
        st.error("The nominal recipe file is missing.")
        return

    path = str(GOLDEN_RECIPE_FILE)
    result = cached_simulation(path)
    frames = frames_from_result(result)
    labels = frame_labels(result)
    steps = cached_recipe_steps(path)
    if len(frames) != len(labels):
        st.error("The snapshot list does not match the step labels.")
        return

    st.subheader(result.recipe_id)
    st.caption("Each frame is a SimulationResult snapshot. " + WATERMARK)

    # Blueprint 10.2: step list 25%, cross-section 55%, overview 20%.
    left, centre, right = st.columns([25, 55, 20])
    with left:
        st.markdown("**Steps and parameters**")
        choice = st.radio("Process step", labels, index=len(labels) - 1)
        index = labels.index(str(choice))
        if index == 0:
            st.caption("Initial world, before the first step.")
        else:
            step = steps[index - 1]
            st.write(f"{step['id']} {step['type']}")
            parameters = step["parameters"]
            if isinstance(parameters, dict) and parameters:
                st.table(_parameter_rows(parameters))
            else:
                st.caption("This step has no parameters.")

    with centre:
        st.markdown("**Cross-section**")
        st.plotly_chart(
            plot_grid(frames[index], title=labels[index]),
            width="stretch",
            theme=None,
            key="timeline-frame",
        )

    with right:
        st.markdown("**Overview**")
        previous = None if index == 0 else frames[index - 1]
        overview = snapshot_overview(frames[index], previous)
        thickness = overview["mean_solid_thickness_cells"]
        st.write(f"Mean solid thickness: {thickness:.2f} cells")
        fractions = overview["material_fraction"]
        st.markdown("**Material fraction**")
        st.table(
            [
                {"material": name, "fraction": f"{fraction:.4f}"}
                for name, fraction in fractions.items()
            ]
        )
        changed = overview["changed_cells"]
        if changed is None:
            st.caption("No previous snapshot.")
        else:
            st.write(
                f"Cells changed from the previous snapshot: {changed} "
                f"({overview['changed_fraction']:.4f})"
            )
