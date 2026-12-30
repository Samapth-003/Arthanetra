"""Streamlit entry point. Start everything with: python -m arthanetra start"""

from __future__ import annotations

import sys
from pathlib import Path

# Streamlit runs this file directly, so the project folder must be importable.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import streamlit as st  # noqa: E402

from arthanetra.ui import pages  # noqa: E402
from arthanetra.ui.shared import CSS, updater  # noqa: E402

st.set_page_config(page_title="ARTHANETRA", page_icon=":material/visibility:", layout="wide")
st.html(CSS)
updater()  # fetches prices, new results and coming events in the background

st.navigation([pages.HOME, pages.COMPANY, pages.EVENTS, pages.ASK], position="top").run()
