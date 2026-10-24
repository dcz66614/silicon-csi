"""Home page: introduction, entries, and the newest public case summaries."""

from __future__ import annotations

import streamlit as st

from silicon_csi.application import REPO_ROOT, case_index, public_case_token
from silicon_csi.reporting.plots import WATERMARK
from silicon_csi.ui import COMPARE, TIMELINE
from silicon_csi.ui.cache import cached_public_cases


def _open_timeline() -> None:
    st.session_state["page"] = TIMELINE


def _open_standard_case() -> None:
    st.session_state["page"] = COMPARE
    cases, _rejected = case_index(REPO_ROOT)
    ids = [str(row["case_id"]) for row in cases]
    if "CASE-001" in ids:
        st.session_state["case_id"] = "CASE-001"
    elif ids:
        st.session_state["case_id"] = ids[0]


def _note_benchmark() -> None:
    st.session_state["benchmark_note"] = True


def _display_rows(cases: list[dict[str, object]]) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for case in cases:
        shape = case["image_shape"]
        probes = case["allowed_probes"]
        rows.append(
            {
                "case_id": case["case_id"],
                "recipe_id": case["recipe_id"],
                "grid": f"{case['height']}x{case['width']}",
                "substrate_start_z": case["substrate_start_z"],
                "inspection_budget": case["inspection_budget"],
                "allowed_probes": ", ".join(str(probe) for probe in probes),
                "image_shape": f"{shape[0]}x{shape[1]}",
                "recipe_hash": case["recipe_hash"],
            }
        )
    return rows


def render_home() -> None:
    """Project introduction and the five newest local public cases."""

    st.title("Silicon CSI")
    st.header("Case entry")
    st.write(
        "Silicon CSI is a local synthetic lab for a 2D via process. "
        "It shows a nominal fabrication timeline and the public half of saved cases."
    )
    st.warning(
        "Pure local simulation. No fabrication hardware. No large-model inference. " + WATERMARK
    )
    st.button("Start standard case", on_click=_open_standard_case)
    st.button("Learn fabrication", on_click=_open_timeline)
    st.button("Run benchmark", on_click=_note_benchmark)
    if st.session_state.get("benchmark_note"):
        st.info(
            "Benchmark results are not shown on this page. "
            "Use the benchmark command in python -m silicon_csi.cli."
        )

    st.subheader("Recent local cases")
    cases, rejected = cached_public_cases(str(REPO_ROOT), public_case_token(REPO_ROOT), 5)
    if rejected:
        st.caption("Skipped public files that failed validation: " + ", ".join(rejected))
    if not cases:
        st.info("No local public cases.")
        return
    st.caption("The five newest public cases. Private labels are not read.")
    st.table(_display_rows(cases))
