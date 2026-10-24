"""Streamlit entry point for the Silicon CSI workbench."""

from __future__ import annotations

import streamlit as st

from silicon_csi.ui import COMPARE, HOME, INVESTIGATION, PAGE_NAMES, TIMELINE
from silicon_csi.ui.compare import render_compare
from silicon_csi.ui.home import render_home
from silicon_csi.ui.investigation import render_investigation
from silicon_csi.ui.timeline import render_timeline


def main() -> None:
    """Home, fabrication timeline, target versus observation, and investigation."""

    st.set_page_config(page_title="Silicon CSI", layout="wide")
    if "page" not in st.session_state:
        st.session_state["page"] = HOME
    st.sidebar.radio("Page", PAGE_NAMES, key="page")
    page = st.session_state["page"]
    if page == HOME:
        render_home()
    elif page == TIMELINE:
        render_timeline()
    elif page == COMPARE:
        render_compare()
    elif page == INVESTIGATION:
        render_investigation()
    else:
        st.error("Unknown page.")


main()
