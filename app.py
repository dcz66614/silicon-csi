"""Streamlit entry point. P1 process kernel is available; the workbench is pending."""

import streamlit as st

st.set_page_config(page_title="Silicon CSI", layout="wide")
st.title("Silicon CSI")
st.warning("SIMULATED DATA / NOT A REAL MICROGRAPH")
st.caption(
    "P1 process kernel complete. Case generation, diagnostics, and the "
    "investigation workbench are not implemented yet."
)
