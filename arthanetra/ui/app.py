"""Streamlit entry point. Start everything with: python -m arthanetra start"""

from __future__ import annotations

import sys
import threading
from pathlib import Path
from types import SimpleNamespace

# Streamlit runs this file directly, so the project folder must be importable.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import streamlit as st  # noqa: E402


@st.cache_resource(show_spinner=False)
def _imported() -> SimpleNamespace:
    return SimpleNamespace(lock=threading.Lock(), code=0.0)


def _forget_old_code() -> None:
    """Streamlit reads this file again for every visit, but Python keeps the modules that it imported before.
    After an update of the online app the two would not fit together. So changed code is imported again."""
    code = max(path.stat().st_mtime for path in Path(__file__).resolve().parents[1].rglob("*.py"))
    if code != _imported().code:
        for name in [name for name in sys.modules if name.partition(".")[0] == "arthanetra"]:
            del sys.modules[name]
        st.cache_data.clear()
        _imported().code = code


with _imported().lock:  # one visitor at a time, because all of them share the modules
    _forget_old_code()
    from arthanetra.ui import pages
    from arthanetra.ui.shared import CSS, updater

st.set_page_config(page_title="ARTHANETRA", page_icon=":material/visibility:", layout="wide")
st.html(CSS)
updater()  # fetches prices, new results and coming events in the background

st.navigation([pages.HOME, pages.COMPANY, pages.EVENTS, pages.ASK], position="top").run()
