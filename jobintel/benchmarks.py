"""User-curated compensation research. Benchmarks live outside vacancy records."""

import math
from datetime import date
from urllib.parse import urlsplit

from .currencies import currency_selectbox, is_currency_code
from .intelligence import salary_details


def validate_reference(values):
    row = dict(values)
    for key in ("occupation", "location", "source_url", "currency", "observed_on", "seniority"):
        row[key] = str(row.get(key, "")).strip()
    if not row["occupation"] or not row["location"]:
        raise ValueError("Enter the occupation and geography covered by the reference.")
    url = urlsplit(row["source_url"])
    if url.scheme != "https" or not url.hostname or url.username or url.password:
        raise ValueError("Link to the published salary research using HTTPS.")
    row["currency"] = row["currency"].upper()
    if not is_currency_code(row["currency"]):
        raise ValueError("Enter a recognized currency code.")
    if row.get("period") not in ("annual", "monthly", "hourly"):
        raise ValueError("Select a salary period.")
    lower, upper = (float(row.get(k) or 0) for k in ("salary_min", "salary_max"))
    if not all(math.isfinite(n) for n in (lower, upper)) or not 0 < lower <= upper:
        raise ValueError("Enter a positive range with the upper amount at least equal to the lower amount.")
    day = date.fromisoformat(row["observed_on"])
    if day > date.today():
        raise ValueError("Use an observation date in the past or today.")
    return {
        **row,
        "salary_min": lower,
        "salary_max": upper,
        "salary_source": "User-entered external benchmark",
        "salary_confidence": "User-supplied reference",
    }


def render_benchmarks(store):
    import streamlit as st

    st.subheader("Market references")
    with st.expander("Add published salary research"), st.form("salary_reference"):
        occupation = st.text_input("Occupation covered by the research")
        location = st.text_input("Market location")
        seniority = st.text_input("Seniority covered (optional)")
        source_url = st.text_input("Salary research URL")
        day = st.date_input("Date observed", value=date.today())
        c1, c2 = st.columns(2)
        low = c1.number_input("Published lower amount", min_value=0.0)
        high = c2.number_input("Published upper amount", min_value=0.0)
        currency = currency_selectbox(
            c1, "Reference currency", store.preferences()["currency"], key="reference_currency"
        )
        period = c2.selectbox("Reference period", ("annual", "monthly", "hourly"))
        if st.form_submit_button("Save market reference"):
            try:
                ref = validate_reference(
                    {
                        "occupation": occupation,
                        "location": location,
                        "seniority": seniority,
                        "source_url": source_url,
                        "observed_on": day.isoformat(),
                        "salary_min": low,
                        "salary_max": high,
                        "currency": currency,
                        "period": period,
                    }
                )
            except ValueError as exc:
                st.error(str(exc))
            else:
                refs = store.get_setting("benchmarks", [])
                if ref not in refs:
                    store.set_setting("benchmarks", [*refs, ref])
                st.success("Reference saved.")
    refs = store.get_setting("benchmarks", [])
    if refs:
        prefs = store.preferences()
        selected = st.selectbox(
            "Reference for salary discussion",
            range(len(refs)),
            format_func=lambda i: (
                f"{refs[i]['occupation']} · {refs[i]['location']} · {refs[i]['seniority'] or 'All levels'} · {refs[i]['observed_on']}"
            ),
        )
        row = refs[selected]
        detail = salary_details(prefs, row)
        st.write(f"Published market range · {detail['label']}")
        st.caption(
            "Use this range when the role, location and seniority match the published research. Employer offers can differ."
        )
        st.link_button("Read salary source", row["source_url"])
