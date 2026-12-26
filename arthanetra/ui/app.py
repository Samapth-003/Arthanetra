"""Streamlit entry point. Start everything with: python -m arthanetra start"""

from __future__ import annotations

import sys
from pathlib import Path

# Streamlit runs this file directly, so the project folder must be importable.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import streamlit as st  # noqa: E402

from arthanetra.errors import NotAuthorised  # noqa: E402
from arthanetra.ui import pages  # noqa: E402
from arthanetra.ui.shared import CSS, auth, is_admin  # noqa: E402

st.set_page_config(page_title="ARTHANETRA", page_icon=":material/visibility:", layout="wide")
st.html(CSS)

PAGES = [
    st.Page(pages.overview, title="Overview", icon=":material/list:", default=True),
    st.Page(pages.company, title="Company", icon=":material/domain:", url_path="company"),
    st.Page(pages.library, title="Report library", icon=":material/folder_open:", url_path="library"),
    st.Page(pages.ask, title="Ask ARTHANETRA", icon=":material/search:", url_path="ask"),
    st.Page(pages.compare, title="Compare", icon=":material/compare_arrows:", url_path="compare"),
    st.Page(pages.export, title="Export", icon=":material/download:", url_path="export"),
]
navigation = st.navigation(PAGES, position="hidden")

with st.sidebar:
    st.html('<p class="wordmark">ARTHANETRA</p>'
            '<p class="wordmark-sub">Published reports and their source pages</p>')
    for page in PAGES:
        st.page_link(page)
    st.divider()
    if is_admin():
        st.write("Signed in as administrator")
        if st.button("Sign out"):
            auth().logout(st.session_state.pop("token"))
            st.rerun()
    else:
        with st.expander("Administrator"), st.form("login"):
            password = st.text_input("Password", type="password")
            if st.form_submit_button("Sign in"):
                try:
                    st.session_state["token"] = auth().login(password)
                    st.rerun()
                except NotAuthorised as error:
                    st.error(str(error))

navigation.run()
