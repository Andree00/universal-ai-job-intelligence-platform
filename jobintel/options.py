"""User-facing runtime and alert preferences. Credentials stay in the environment."""

import os

import streamlit as st

from .notifications import KINDS, configure_email, destination


def render_options(store):
    prefs = store.preferences()
    opts = store.get_setting("ai_options", {})
    st.subheader("External AI")
    configured = os.environ.get("JOBINTEL_AI_ENABLED", "").lower() == "true"
    st.caption("Each external request needs your consent. Environment limits cap the limits saved here.")
    if not configured:
        st.info(
            "External AI is disabled in the process environment. Local research and matching are available."
        )
    with st.form("runtime_options"):
        allowed = st.checkbox(
            "Allow opt-in external AI actions",
            value=opts.get("allowed", True) and configured,
            disabled=not configured,
        )
        models = {}
        for key, label in (
            ("model", "Default model"),
            ("light_model", "Keyword suggestion model"),
            ("advanced_model", "CV and guidance model"),
        ):
            models[key] = st.text_input(
                label, value=opts.get(key, ""), placeholder="Use provider configuration"
            )
        a, b = st.columns(2)
        limits = {
            "daily_requests": a.number_input(
                "Daily request ceiling", 1, 10000, value=opts.get("daily_requests", 10)
            ),
            "max_tokens": b.number_input(
                "Response token ceiling", 1, 4096, value=opts.get("max_tokens", 500)
            ),
            "monthly_usd": a.number_input(
                "Monthly estimate ceiling (USD)", 0.0, 100000.0, value=opts.get("monthly_usd", 2.0)
            ),
            "run_usd": b.number_input(
                "Per-action estimate ceiling (USD)", 0.0, 1000.0, value=opts.get("run_usd", 0.05), step=0.01
            ),
        }
        if st.form_submit_button("Save AI preferences"):
            store.set_setting("ai_options", {"allowed": allowed, **models, **limits})
            st.success("AI preferences saved.")
    with store.connection() as db:
        usage = db.execute("""SELECT count(*),coalesce(sum(reserved_usd),0) FROM ai_usage
                           WHERE at>=strftime('%Y-%m','now')""").fetchone()
    st.caption(f"This month · {usage[0]} provider requests · USD {usage[1]:.4f} estimated or reserved")
    st.subheader("Alerts")
    config = store.get_setting("email", {})
    dest = destination()
    st.caption(
        "The scheduler can send future alerts by email. Digests include listing titles, employers and links."
    )
    with st.form("alert_preferences"):
        kinds = st.multiselect(
            "Dashboard alert categories", KINDS, default=prefs.get("alert_kinds", list(KINDS))
        )
        enabled = st.checkbox(
            f"Send email digests to {dest[3]}" if dest else "Enable email digests (configure SMTP first)",
            value=bool(dest and config.get("enabled") and config.get("recipient") == dest[3]),
            disabled=not dest,
        )
        if st.form_submit_button("Save alert preferences"):
            configure_email(store, enabled)
            store.save_preferences({**store.preferences(), "alert_kinds": kinds})
            st.success("Alert preferences saved.")
    if status := store.get_setting("email", {}).get("outcome"):
        st.caption("Mail delivery · " + status)
