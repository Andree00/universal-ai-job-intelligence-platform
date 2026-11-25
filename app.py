import streamlit as st

from jobintel import dashboard
from jobintel.store import Store

st.set_page_config(
    page_title="Job Intelligence",
    page_icon="🔎",
    layout="wide",
    initial_sidebar_state="expanded",
)
dashboard.render(Store())
