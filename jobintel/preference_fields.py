"""Additional preference inputs inside the dashboard's search form."""

import re

import streamlit as st


def render_extended(prefs: dict) -> dict:
    left, right = st.columns(2)
    values = {}
    for column, key, label in (
        (left, "occupations", "Occupations"),
        (right, "specializations", "Job specializations"),
        (left, "preferred_benefits", "Preferred benefits"),
        (right, "preferred_working_hours", "Preferred working hours"),
    ):
        entered = column.text_input(label, ", ".join(prefs.get(key) or []))
        values[key] = list(
            dict.fromkeys(term.strip() for term in re.split(r"[,\n]", entered) if term.strip())
        )
    st.caption(
        "Benefits and working hours are compared with the listing's explicit terms and appear in the match explanation."
    )
    for column, key, label, choices in (
        (left, "salary_basis", "Gross or net comparison", ("", "Gross", "Net")),
        (right, "pay_relationship", "Employee or contractor comparison", ("", "Employee", "Contractor")),
    ):
        current = str(prefs.get(key) or "").title()
        values[key] = column.selectbox(
            label,
            choices,
            index=choices.index(current) if current in choices else 0,
            format_func=lambda choice: choice or "No preference",
        )
    for column, key, label in (
        (left, "preferred_salary_min", "Preferred salary lower target"),
        (right, "preferred_salary_max", "Preferred salary upper target"),
    ):
        current = prefs.get(key)
        values[key] = column.number_input(
            label, min_value=0.0, value=float(current) if current else None, placeholder="Optional"
        )
    st.caption(
        "The preferred range uses your target currency and pay period. Reaching either endpoint earns ranking credit. Higher salaries stay in the search."
    )
    return values
