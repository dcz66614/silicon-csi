"""Investigation page: probes, ranking, submit and reveal, counterfactual replay."""

from __future__ import annotations

import json

import streamlit as st

from silicon_csi.application import (
    REPO_ROOT,
    Investigation,
    counterfactual_for_candidate,
    inspection_history,
    probe_balance,
    probe_cost,
    public_case_token,
    rank_candidates,
    ranking_is_uncertain,
    reveal_conclusion,
    run_probe,
    start_investigation,
    submit_conclusion,
)
from silicon_csi.reporting.plots import WATERMARK, plot_grid
from silicon_csi.ui.cache import cached_public_cases
from silicon_csi.ui.compare import render_target_and_observation


def _workspace() -> str:
    if "workspace_root" not in st.session_state:
        st.session_state["workspace_root"] = str(REPO_ROOT)
    return str(st.session_state["workspace_root"])


def _open(case_id: str, root: str) -> Investigation:
    store = st.session_state.get("investigations")
    if not isinstance(store, dict):
        store = {}
        st.session_state["investigations"] = store
    key = (case_id, root)
    current = store.get(key)
    if isinstance(current, Investigation) and current.case_id == case_id and current.base == root:
        return current
    opened = start_investigation(case_id, root)
    store[key] = opened
    return opened


def _show_grid(grid, title: str, key: str) -> None:
    st.plotly_chart(plot_grid(grid, title=title), width="stretch", theme=None, key=key)


def _candidate_rows(report) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for candidate in report.top_candidates:
        step = "" if candidate.step_id is None else candidate.step_id
        rows.append(
            {
                "rank": candidate.rank,
                "fault_type": candidate.fault_type,
                "step_id": step,
                "parameters": json.dumps(dict(candidate.parameters), sort_keys=True),
                "loss": candidate.loss,
                "relative_weight": candidate.relative_weight,
                "evidence": ", ".join(candidate.supporting_evidence),
            }
        )
    return rows


def _history_rows(investigation: Investigation) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for row in inspection_history(investigation):
        rows.append(
            {
                "probe": row["probe"],
                "x": "" if row["x"] is None else row["x"],
                "z": "" if row["z"] is None else row["z"],
                "value": row["value"],
                "cost": row["cost"],
            }
        )
    return rows


def _render_probes(investigation: Investigation) -> None:
    balance = probe_balance(investigation)
    st.metric("Remaining balance", balance["remaining"])
    st.caption(
        f"Budget {balance['inspection_budget']}. Spent {balance['spent']}. "
        "A probe is charged only when you request an inspection."
    )
    history = _history_rows(investigation)
    if history:
        st.markdown("**Inspection history**")
        st.table(history)
    else:
        st.caption("No inspections yet.")

    if investigation.submitted:
        st.caption("Inspections are closed.")
        return

    probe = st.selectbox("Probe", investigation.allowed_probes, key="probe_name")
    st.caption(f"This probe costs {probe_cost(str(probe))} when the request is new and valid.")
    x = st.number_input(
        "x",
        min_value=0,
        max_value=investigation.width - 1,
        value=0,
        step=1,
    )
    z_value = None
    if probe == "MATERIAL_PROBE":
        z_value = st.number_input(
            "z",
            min_value=0,
            max_value=investigation.height - 1,
            value=0,
            step=1,
        )
    if st.button("Request inspection"):
        try:
            outcome = run_probe(
                investigation,
                str(probe),
                int(x),
                None if z_value is None else int(z_value),
            )
        except ValueError as exc:
            st.error(str(exc))
        else:
            if outcome["charged"]:
                st.session_state.pop("counterfactual", None)
            st.success(f"Charged {outcome['charged']}. Remaining {outcome['remaining']}.")


def _render_ranking(investigation: Investigation) -> None:
    if not investigation.submitted and st.button("Rank candidates"):
        try:
            rank_candidates(investigation)
        except ValueError as exc:
            st.error(str(exc))

    report = investigation.submitted_report if investigation.submitted else investigation.ranking
    if report is None:
        st.info("No ranking yet. Rank candidates to score the public observations.")
    else:
        uncertain = "yes" if ranking_is_uncertain(report) else "no"
        st.markdown(f"Uncertain: {uncertain}")
        st.markdown(f"Status: {report.status}")
        st.caption("Relative weight is an uncalibrated model weight, not a probability.")
        st.table(_candidate_rows(report))

    if investigation.submitted:
        return
    if st.button("Submit conclusion"):
        try:
            submit_conclusion(investigation)
        except (OSError, ValueError, RuntimeError) as exc:
            st.error(str(exc))


def _render_reveal(investigation: Investigation) -> None:
    if not investigation.submitted:
        st.caption("The hidden fault stays hidden until you submit.")
        return
    shown = reveal_conclusion(investigation)
    grade = shown["grade"]
    if not isinstance(grade, dict):
        st.error("The scorer result could not be read.")
        return
    location = "none" if shown["location"] is None else shown["location"]
    result = "hit" if shown["hit"] else "miss"
    parameters = json.dumps(shown["true_parameters"], sort_keys=True)
    st.header("Reveal")
    st.markdown(f"True fault: {shown['true_fault']}")
    st.markdown(f"Location: {location}")
    st.markdown(f"True parameters: {parameters}")
    st.markdown(f"Parameter delta: {shown['parameter_delta']}")
    st.markdown(f"Result: {result}")
    st.markdown(f"Inspections used: {shown['inspections_used']}")
    st.markdown(
        f"Scorer top-1 hit: {grade['top1_hit']}; "
        f"top-3 hit: {grade['top3_hit']}; "
        f"status: {grade['status']}"
    )


def _render_counterfactual(investigation: Investigation) -> None:
    st.header("Counterfactual replay")
    report = investigation.submitted_report if investigation.submitted else investigation.ranking
    if report is None:
        st.caption("Rank candidates before replaying one.")
        return

    labels = []
    for candidate in report.top_candidates:
        step = "none" if candidate.step_id is None else candidate.step_id
        parameters = json.dumps(dict(candidate.parameters), sort_keys=True)
        labels.append(f"{candidate.rank} {candidate.fault_type} {step} {parameters}")
    choice = st.selectbox("Candidate", labels, key="counterfactual_choice")
    if st.button("Replay candidate"):
        picked = report.top_candidates[labels.index(str(choice))]
        try:
            st.session_state["counterfactual"] = counterfactual_for_candidate(investigation, picked)
        except ValueError as exc:
            st.error(str(exc))
            return

    replay = st.session_state.get("counterfactual")
    if replay is None or replay.case_id != investigation.case_id:
        st.caption("Replay runs simulate for the fault world, the repaired world, and the target.")
        return

    st.markdown(f"Fit loss: {replay.hypothesis_fit_loss}")
    st.markdown(f"Target error before: {replay.repair_target_error_before}")
    st.markdown(f"Target error after: {replay.repair_target_error_after}")
    st.caption("These numbers come from simulate, not from recolouring a picture.")
    fault, repaired, target = st.columns(3)
    with fault:
        st.markdown("**candidate_fault_world**")
        _show_grid(replay.candidate_fault_world.final_grid, "candidate_fault_world", "cf-fault")
    with repaired:
        st.markdown("**candidate_repaired_world**")
        _show_grid(
            replay.candidate_repaired_world.final_grid,
            "candidate_repaired_world",
            "cf-repaired",
        )
    with target:
        st.markdown("**design_target**")
        _show_grid(replay.design_target.final_grid, "design_target", "cf-target")


def render_investigation() -> None:
    """Candidate list, probes, balance, submit and reveal, and a counterfactual view."""

    st.title("Investigation")
    st.header("Target and public observation")
    st.warning(WATERMARK + " The hidden fault is revealed only after you submit.")

    root = _workspace()
    cases, rejected = cached_public_cases(root, public_case_token(root), None)
    if rejected:
        st.caption("Skipped public files that failed validation: " + ", ".join(rejected))
    if not cases:
        st.info("No public cases to investigate.")
        return

    ids = [str(row["case_id"]) for row in cases]
    if st.session_state.get("case_id") not in ids:
        st.session_state.pop("case_id", None)
    case_id = st.selectbox("Public case", ids, key="case_id")
    selected = next(row for row in cases if row["case_id"] == case_id)
    render_target_and_observation(str(case_id), str(selected["recipe_id"]), root)

    try:
        investigation = _open(str(case_id), root)
    except (OSError, ValueError) as exc:
        st.error(f"The case could not be opened: {exc}")
        return

    st.header("Inspections")
    middle, right = st.columns([3, 2])
    with middle:
        _render_probes(investigation)
    with right:
        st.markdown("**Candidates**")
        _render_ranking(investigation)
    _render_reveal(investigation)
    _render_counterfactual(investigation)
