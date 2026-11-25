"""Local review of facts explicitly stated by the employer."""

FIELDS = {
    "eligible_countries": "Permitted countries of residence",
    "required_work_authorizations": "Required work authorizations (countries)",
    "mandatory_credentials": "Mandatory licenses and certifications",
    "required_education": "Required education",
    "required_experience": "Required experience",
    "required_skills": "Required skills",
    "preferred_skills": "Preferred skills",
    "other_restrictions": "Other conditions to confirm",
    "benefits": "Benefits stated in the listing",
    "working_hours": "Working hours stated in the listing",
}
DETAILS = {
    "occupation": "Occupation",
    "specialization": "Specialization",
    "industry": "Industry",
    "country": "Country",
    "region": "Region",
    "city": "City",
    "timezone": "Working time zone",
}
PAY = {"salary_basis": ("", "Gross", "Net"), "pay_relationship": ("", "Employee", "Contractor")}
TRISTATE = {
    "visa_sponsorship": "Employer offers visa sponsorship",
    "relocation_required": "Employer requires relocation",
}


def validate_review(fields, evidence):
    if not isinstance(evidence, str) or not evidence.strip() or len(evidence) > 8000:
        raise ValueError("Provide up to 8,000 characters of source evidence for the review.")
    if set(fields) - set(FIELDS) - set(TRISTATE) - set(DETAILS) - set(PAY) - {"eligibility_complete"}:
        raise ValueError("Unsupported requirement field.")
    result = {}
    for k, v in fields.items():
        if k in TRISTATE:
            if v is not None and type(v) is not bool:
                raise ValueError("Choose yes, no or unknown for the employer condition.")
            result[k] = v
        elif k in DETAILS or k in PAY:
            if not isinstance(v, str) or len(v) > 500 or (k in PAY and v not in PAY[k]):
                raise ValueError("Use a supported, short listing detail.")
            result[k] = v.strip()
        elif k == "eligibility_complete":
            if type(v) is not bool:
                raise ValueError("Choose whether the eligibility review is complete.")
            result[k] = v
        else:
            if not isinstance(v, list) or any(not isinstance(i, str) or len(i) > 500 for i in v):
                raise ValueError("Each requirement must be a short line of text.")
            result[k] = list(dict.fromkeys(i.strip() for i in v if i.strip()))
    return result


def render_review(store, job):
    import streamlit as st

    with st.expander("Review requirements against the employer’s listing"):
        if job.get("reviewed_at"):
            status = "Current review" if job.get("review_current") else "Listing changed since review"
            st.caption(f"{status} · {job['reviewed_at']}")
        st.caption(
            "Use the original listing or an employer confirmation. Enter one explicit condition per line."
        )
        with st.form(f"requirements_{job['id']}_{job['source_fingerprint'][:12]}"):
            fields = {
                k: st.text_area(label, "\n".join(job.get(k) or []), height=68).splitlines()
                for k, label in FIELDS.items()
            }
            for key, label in TRISTATE.items():
                choices = (None, True, False)
                fields[key] = st.selectbox(
                    label,
                    choices,
                    index=choices.index(job.get(key)),
                    format_func=lambda value: {None: "Unknown", True: "Yes", False: "No"}[value],
                )
            with st.expander("Occupation, location and pay terms"):
                for key, label in DETAILS.items():
                    fields[key] = st.text_input(label, value=job.get(key) or "")
                for key, choices in PAY.items():
                    value = job.get(key) or ""
                    fields[key] = st.selectbox(
                        "Salary basis" if key == "salary_basis" else "Pay relationship",
                        choices,
                        index=choices.index(value) if value in choices else 0,
                        format_func=lambda x: x or "Unknown",
                    )
            fields["eligibility_complete"] = st.checkbox(
                "I checked the complete eligibility requirements with the source",
                value=bool(job.get("eligibility_complete")),
            )
            evidence = st.text_area(
                "Source quotation or employer confirmation", value=job.get("review_evidence") or ""
            )
            if st.form_submit_button("Save reviewed requirements"):
                try:
                    store.review_requirements(job["id"], fields, evidence, job["source_fingerprint"])
                except ValueError as exc:
                    st.error(str(exc))
                else:
                    st.rerun()
