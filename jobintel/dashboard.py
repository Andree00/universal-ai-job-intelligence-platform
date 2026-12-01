"""Streamlit views for the local job research workspace."""

import csv
import io
import json
import re
import sqlite3
from collections import Counter, defaultdict
from datetime import date
from html import escape
from pathlib import PureWindowsPath
from urllib.parse import quote, urlencode
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import streamlit as st

from jobintel.currencies import currency_selectbox
from jobintel.cv import extract_profile, parse_cv
from jobintel.indonesia_search import EMPLOYER_BOARDS
from jobintel.intelligence import DEFAULT_WEIGHTS, assess, generate_queries, matches_search, salary_details
from jobintel.options import render_options
from jobintel.reports import csv_bytes, csv_zip, report_groups, xlsx_bytes
from jobintel.review import render_review
from jobintel.saved_pages import merge_saved_listings, parse_saved_page
from jobintel.service import PUBLIC_SOURCES, discover, import_jobs
from jobintel.sources import SOURCES, SourceError
from jobintel.store import ARRANGEMENTS, LIFECYCLES, STATUSES
from jobintel.web_search import _location_matches, search_jobs

_INDONESIA_SEARCH_LINKS = {
    "LinkedIn Jobs": "https://www.linkedin.com/jobs/search/?location=Indonesia",
    "Jobstreet": "https://id.jobstreet.com/jobs",
    "Glints": "https://glints.com/id/en/opportunities/jobs/explore",
    "Kalibrr": "https://www.kalibrr.id/home/all-jobs",
    "Karirhub Kemnaker": "https://karirhub.kemnaker.go.id/lowongan-dalam-negeri/lowongan",
    "Indeed Indonesia": "https://id.indeed.com/",
    "Loker.id": "https://www.loker.id/",
}

PAGES = (
    "Overview",
    "CV Profile",
    "Search Preferences",
    "Job Explorer",
    "Local Jobs",
    "Remote Jobs",
    "Recommendations",
    "Salary Intelligence",
    "Application Tracker",
    "Research History",
)
PROFILE_FIELDS = {
    "titles": "Job titles",
    "skills": "Skills",
    "credentials": "Certifications and credentials",
    "unavailable_credentials": "Credentials you know you do not hold",
    "transferable_skills": "Transferable skills",
    "tools": "Tools and software",
    "specializations": "Specializations",
    "experience": "Experience",
    "education": "Education",
    "projects": "Projects",
    "languages": "Languages",
    "industries": "Industries",
    "management": "Management experience",
    "achievements": "Achievements",
    "target_titles": "Target titles",
    "learning": "Skills in progress",
    "needs_review": "CV lines to review",
}
PERIODS = ("annual", "monthly", "hourly")
MATCH_CATEGORIES = ("Excellent Match", "Strong Match", "Potential / Stretch Match", "Low Match")
WEIGHTS = {
    "skills": "Skills",
    "experience": "Experience",
    "transferable": "Transferable skills",
    "compensation": "Compensation",
    "eligibility": "Location and eligibility",
    "progression": "Career progression",
}


def _split(value):
    return list(dict.fromkeys(item.strip() for item in re.split(r"[,\n]", value) if item.strip()))


def _lines(value):
    return [item.strip() for item in value.splitlines() if item.strip()]


def _list(value):
    if not value:
        return []
    if isinstance(value, str):
        return _split(value)
    return list(value)


def _joined(value):
    return ", ".join(map(str, _list(value)))


def _pretty(value):
    return str(value or "Unknown").replace("_", " ").title()


def _style():
    st.html("""
    <style>
      [data-testid="stMainBlockContainer"] {
        max-width: 1240px;
        padding-top: 2.2rem;
      }
      [data-testid="stSidebar"] { border-right: 1px solid #dfd4c9; }
      [data-testid="stSidebar"] h2 { font-size: 1.25rem; letter-spacing: -.035em; }
      [data-testid="stSidebar"] [role="radiogroup"] { gap: .25rem; }
      [data-testid="stText"] { white-space: pre-wrap; overflow-wrap: anywhere; }
      [data-testid="stMetric"] {
        padding: .7rem 1rem;
        border-radius: .65rem;
        border: 1px solid #e1d5c9;
        background: #fffdfa;
      }
      .ji-header {
        background: #372d27;
        color: #f8f4ef;
        border-radius: .9rem;
        padding: clamp(1.1rem, 3.6vw, 2.8rem);
        margin-bottom: 1.25rem;
      }
      .ji-header h1 {
        color: inherit;
        margin: 0 0 .4rem;
        padding: 0;
        font-size: clamp(2rem, 5vw, 3.5rem);
        letter-spacing: -.055em;
        line-height: 1.03;
      }
      .ji-header p { margin: 0; color: #e6d8cb; max-width: 55ch; }
      .ji-context {
        font-size: .78rem;
        letter-spacing: .08em;
        text-transform: uppercase;
        margin-bottom: .65rem;
        color: #e5bd9c;
      }
      @media (max-width: 680px) {
        [data-testid="stMainBlockContainer"] { padding-top: 1rem; }
        .ji-header { border-radius: .65rem; }
      }
    </style>
    """)


def _header(title, summary, context=None):
    label = f'<div class="ji-context">{escape(context)}</div>' if context else ""
    st.html(f'<header class="ji-header">{label}<h1>{escape(title)}</h1><p>{escape(summary)}</p></header>')


def _show_feedback(result):
    if not result:
        return
    public = {_pretty(key): result[key] for key in ("seen", "matched", "new", "updated") if key in result}
    if public:
        status = result.get("status") or "Completed"
        text = f"{status} · " + " · ".join(f"{key} {value:,}" for key, value in public.items())
        _run_notice(status, text)
    errors = result.get("errors") or []
    if isinstance(errors, (str, dict)):
        errors = [errors]
    for item in errors:
        st.warning(str(item))


def _run_notice(status, text):
    notice = {
        "Completed": st.success,
        "Partial": st.warning,
        "Failed": st.error,
        "Interrupted": st.warning,
    }
    notice.get(status, st.info)(text)


def _run(store, key):
    if st.button("Run research now", type="primary", key=key):
        with st.spinner("Searching online job listings…"):
            try:
                st.session_state.research_result = discover(store)
            except (OSError, sqlite3.Error, ValueError) as exc:
                st.error(f"Research failed. {exc}")
            else:
                st.rerun()
    result = st.session_state.get("research_result")
    _show_feedback(result)
    if result and result.get("status") in ("Completed", "Partial"):
        if result.get("matched"):

            def show_results():
                st.session_state.workspace_page = "Job Explorer"
                st.session_state.explorer_listing_scope = "Latest research"

            st.button("View research results", key=f"{key}_results", on_click=show_results)
        else:
            st.info(
                "No listings matched this search. You can broaden your search preferences or try again as new jobs appear."
            )


def _go(page, label, key):
    st.button(label, key=key, on_click=lambda: st.session_state.update(workspace_page=page))


def _browse_job_boards(query, location, local):
    place = location or ("Indonesia" if local else "")
    keyword_slug = quote("-".join(query.split()), safe="")
    place_slug = quote("-".join(place.split()), safe="")
    linkedin = urlencode({key: value for key, value in (("keywords", query), ("location", place)) if value})
    jobstreet = f"https://id.jobstreet.com/{keyword_slug + '-' if query else ''}jobs"
    if place:
        jobstreet += f"/in-{place_slug}"
    glints = _INDONESIA_SEARCH_LINKS["Glints"]
    if query:
        glints = "https://glints.com/id/en/explore?" + urlencode({"keywords": "-".join(query.split())})
    kalibrr_filters = []
    if query:
        kalibrr_filters.extend(("te", quote(query, safe="")))
    if place:
        kalibrr_filters.extend(("l", quote(place, safe="")))
    links = {
        "LinkedIn Jobs": "https://www.linkedin.com/jobs/search/" + (f"?{linkedin}" if linkedin else ""),
        "Jobstreet": jobstreet,
        "Glints": glints,
        "Kalibrr": "https://www.kalibrr.id/home/" + "/".join(kalibrr_filters or ["all-jobs"]),
    }
    st.markdown("**Browse job boards**")
    for column, (name, url) in zip(st.columns(len(links)), links.items()):
        column.link_button(name, url, width="stretch")
    if place:
        st.caption(f"On Glints, select {place} in the location filter.")


def _import_browser_pages():
    with st.expander("Add listings from saved job-board pages"):
        st.caption(
            "Save a results page or individual listing as HTML in your browser, then add it here. "
            "Only listings present in the saved file can be read. Individual listings often include more location details."
        )
        with st.form("saved_job_pages", clear_on_submit=True):
            uploads = st.file_uploader("Saved HTML pages", type=["html", "htm"], accept_multiple_files=True)
            origin = st.text_input(
                "Original page URL (optional)",
                help="Use for relative links when a file lacks its original address.",
            )
            submitted = st.form_submit_button("Add to search results")
        if not submitted:
            return
        if not uploads:
            st.info("Choose a saved HTML page first.")
            return
        existing = st.session_state.get("web_job_results", [])
        imported = []
        for upload in uploads:
            try:
                imported.extend(parse_saved_page(upload.getvalue(), origin.strip()))
            except ValueError as exc:
                st.warning(f"{upload.name}: {exc}")
        if not imported:
            st.info("No supported vacancy links were found in these files.")
            return
        location = st.session_state.get("web_job_location", "")
        local = st.session_state.get("web_job_local", False)
        if location or local:
            imported = [
                row for row in imported if _location_matches(row.get("location", ""), location, local=local)
            ]
            st.caption(
                "The current location filters exclude saved listings without a matching work location."
            )
        rows = merge_saved_listings(existing, imported)
        st.session_state.web_job_results = rows
        st.session_state.pop("web_job_import", None)
        _reset_web_search_page()
        st.info(f"{len(imported):,} matching entries read. The table now contains {len(rows):,} listings.")


def _web_search(store):
    st.subheader("Search across job sites")
    st.caption("Search job boards, employer careers and web results in one step.")
    with st.form("web_job_search", border=False):
        query = st.text_input(
            "Job title or keywords",
            value=st.session_state.get("web_job_query", ""),
            placeholder="e.g. data analyst",
            key="web_job_query_input",
            max_chars=500,
            help="Search terms are sent to FreeSerp (or Brave if configured), Dealls, Loker.id, Himalayas and SmartRecruiters. "
            "The app matches Karirhub, Lever and Greenhouse listings on this computer.",
        )
        location = st.text_input(
            "Search location",
            value=st.session_state.get("web_job_location", ""),
            placeholder="e.g. Jakarta",
            key="web_job_location_input",
            max_chars=120,
            help="Filter by city, region or country. Local Indonesia can narrow this filter further.",
        )
        local = st.checkbox(
            "Local Indonesia",
            value=st.session_state.get("web_job_local", False),
            key="web_job_local_input",
            help="Show jobs with evidence of a work location in Indonesia. Listings with an unknown location "
            "are excluded.",
        )
        search, browse = st.columns(2)
        submitted = search.form_submit_button("Search job sites", type="primary")
        browse_only = browse.form_submit_button("Browse directly on job boards")
    if submitted or browse_only:
        query = query.strip()
        location = location.strip()
        st.session_state.web_job_query = query
        st.session_state.web_job_location = location
        st.session_state.web_job_local = local
        st.session_state.pop("web_job_results", None)
        st.session_state.pop("web_job_import", None)
        st.session_state.pop("web_job_error", None)
        st.session_state.pop("web_job_warnings", None)
        _reset_web_search_page()
    _browse_job_boards(query.strip(), location.strip(), local)
    if submitted:
        if not (query or location):
            st.error("Enter a job title, keyword or location.")
            return
        failures = []
        with st.spinner("Searching job sites…"):
            try:
                st.session_state.web_job_results = search_jobs(
                    query,
                    local=local,
                    location=location,
                    on_error=lambda provider, error: failures.append(f"{provider}: {error}"),
                )
            except SourceError as exc:
                st.session_state.web_job_error = str(exc)
        st.session_state.web_job_warnings = failures
    _import_browser_pages()
    results = st.session_state.get("web_job_results")
    error = st.session_state.get("web_job_error")
    if error is not None:
        st.error(error)
    if results == [] and error is None:
        if st.session_state.get("web_job_location"):
            st.info("No listings matched your search location. Try a nearby city or broader region.")
        elif st.session_state.get("web_job_local"):
            st.info(
                "No listings with an Indonesia location were found. Try a shorter job title or another city."
            )
        else:
            st.info("No listing links were found. Try a shorter job title or a broader location.")
    elif results:
        _web_search_results(store, results)
    if warnings := st.session_state.get("web_job_warnings"):
        st.warning("Some sources could not be fully searched: " + "; ".join(warnings))


def _reset_web_search_page():
    st.session_state.update(web_job_page=1, web_job_pick=None)


def _web_search_results(store, results):
    st.caption("Search results are leads. Open a listing to check its current status and details.")
    left, right = st.columns(2)
    size = left.selectbox(
        "Results per page", (10, 20, 50, 100), key="web_job_page_size", on_change=_reset_web_search_page
    )
    page_count = (len(results) + size - 1) // size
    if st.session_state.get("web_job_page", 1) > page_count:
        _reset_web_search_page()
    page = right.selectbox(
        "Page",
        range(1, page_count + 1),
        key="web_job_page",
        disabled=page_count == 1,
        on_change=lambda: st.session_state.update(web_job_pick=None),
    )
    first = (page - 1) * size
    visible = results[first : first + size]
    st.caption(f"Showing {first + 1:,}–{first + len(visible):,} of {len(results):,} results")
    st.dataframe(
        [
            {
                "Listing": row["title"],
                "Link": row["url"],
                "Source": row["source"],
                "Employer": row.get("employer") or "",
                "Location": row.get("location") or "",
                "Preview": row.get("snippet", ""),
                "Page status": row.get("page_status", ""),
                "Posted": row.get("posted_at", ""),
            }
            for row in visible
        ],
        hide_index=True,
        column_config={"Link": st.column_config.LinkColumn("Link", display_text="Open listing")},
    )
    with st.expander("Save a listing to Job Explorer"):
        st.caption("Open the source first to confirm the employer and other details before saving.")
        picked = st.selectbox(
            "Choose a listing",
            range(first, first + len(visible)),
            format_func=lambda index: f"{results[index]['title']} · {results[index]['source']}",
            index=None,
            key="web_job_pick",
        )
        if picked is not None:
            _manual_job(store, lead=results[picked], result_key="web_job_import")
        _show_feedback(st.session_state.get("web_job_import"))


def _overview(store):
    profile = store.active_profile()
    prefs = store.preferences()
    jobs = store.jobs()
    runs = store.runs()
    _header(
        "Your job research workspace",
        "Collect opportunities, understand how they fit your background, and track your next move.",
        "Job Intelligence",
    )
    _web_search(store)
    lifecycle = Counter(job.get("lifecycle") for job in jobs)
    columns = st.columns(5)
    columns[0].metric("Jobs collected", len(jobs))
    columns[1].metric("Marked active", lifecycle["Verified Active"] + lifecycle["Likely Active"])
    columns[2].metric("Newly discovered", lifecycle["Newly Discovered"])
    columns[3].metric("Remote jobs", sum(job.get("arrangement") == "Remote" for job in jobs))
    columns[4].metric("Research sources", len(PUBLIC_SOURCES) + len(prefs.get("boards") or []))
    if runs:
        last = runs[0]
        when = last.get("finished_at") or last.get("started_at") or "Time unavailable"
        action = "CSV import" if last.get("trigger") == "import" else "Research run"
        status = last.get("status", "Unknown")
        message = f"Last {action.lower()} · {status} · {when}"
        if status == "Completed" or last["id"] == st.session_state.get("research_result", {}).get("id"):
            st.caption(message)
        else:
            _run_notice(status, message)
    else:
        st.caption("No research runs yet.")
    missing_setup = not profile
    st.subheader("Get started" if missing_setup else "Research controls")
    first, second, third = st.columns(3)
    with first:
        st.markdown("**CV profile**")
        st.write(
            f"Active profile: {profile.get('name')}"
            if profile
            else "Upload a CV or enter your career details."
        )
        _go("CV Profile", "Manage CV profile", "overview_profile")
    with second:
        st.markdown("**Search preferences**")
        st.write("Optionally narrow your results by role, location or salary.")
        _go("Search Preferences", "Edit preferences", "overview_preferences")
    with third:
        st.markdown("**Research**")
        st.write(
            "Search public job listings using your active CV."
            if profile
            else "Browse public listings, or save a CV to personalize your search."
        )
        _run(store, "overview_run")
    if jobs:
        _overview_insights(profile, prefs, jobs)
        st.subheader("Recently seen jobs")
        latest = sorted(jobs, key=lambda row: row.get("last_seen") or "", reverse=True)[:8]
        st.dataframe(_job_table(latest), hide_index=True)
        _go("Job Explorer", "Open job explorer", "overview_jobs")
    alerts = store.alerts()
    if alerts:
        st.subheader("Recent alerts")
        _records(alerts[:8])


def _overview_insights(profile, prefs, jobs):
    match, salary = st.columns(2)
    results = [assess(profile, prefs, job) for job in jobs] if profile else []
    with match:
        st.subheader("Match categories")
        if results:
            counts = Counter(result["category"] for result in results)
            verified = Counter(
                result["category"] for result in results if result["eligibility"] == "Verified Eligible"
            )
            _records(
                [
                    {"Category": label, "Jobs": counts[label], "Verified eligible": verified[label]}
                    for label in MATCH_CATEGORIES
                ]
            )
        else:
            st.caption("Add a CV profile to see the distribution of match scores.")
    with salary:
        st.subheader("Salary insights")
        details = (
            [result["salary_detail"] for result in results]
            if profile
            else [salary_details(prefs, job) for job in jobs]
        )
        disclosed = sum(
            detail["original_min"] is not None or detail["original_max"] is not None for detail in details
        )
        comparable = sum(
            detail["annual_min"] is not None or detail["annual_max"] is not None for detail in details
        )
        rows = [
            {"Salary coverage": "Disclosed", "Jobs": disclosed},
            {"Salary coverage": f"Comparable in {prefs['currency']}", "Jobs": comparable},
            {"Salary coverage": "Undisclosed", "Jobs": len(jobs) - disclosed},
        ]
        if prefs.get("min_salary"):
            rows.append(
                {
                    "Salary coverage": "Listed minimum meets target",
                    "Jobs": sum(detail["status"] == "Meets minimum" for detail in details),
                }
            )
        _records(rows)
        _go("Salary Intelligence", "Compare salaries", "overview_salaries")


def _save_cv(store, name, profile):
    try:
        store.save_profile(name.strip() or "CV profile", profile)
    except (ValueError, OSError, sqlite3.Error) as exc:
        st.error(f"CV profile could not be saved. {exc}")
    else:
        st.session_state.profile_saved = True
        st.rerun()


def _parse_profile(store, active):
    draft = st.session_state.get("profile_draft", {})
    revision = st.session_state.get("profile_revision", 0)
    with st.expander("Upload or paste a CV", expanded=not (active or draft)):
        with st.form(f"cv_source_{revision}"):
            upload = st.file_uploader("CV file", type=["pdf", "docx", "txt"], key=f"cv_file_{revision}")
            paste = st.text_area(
                "Or paste CV text",
                height=100,
                key=f"cv_paste_{revision}",
                help="If you also upload a file, the uploaded file will be used.",
            )
            save, review = st.columns(2)
            save_cv = save.form_submit_button("Save CV", type="primary")
            extract = review.form_submit_button("Extract profile", help="Open the CV in the profile editor.")
        if save_cv or extract:
            if upload is None and not paste.strip():
                st.error("Upload a CV file or paste your CV text.")
                return draft
            try:
                profile = (
                    parse_cv(upload.name, upload.getvalue()) if upload is not None else extract_profile(paste)
                )
            except (ValueError, OSError) as exc:
                st.error(f"CV could not be read. {exc}")
            else:
                name = PureWindowsPath(upload.name).stem if upload is not None else "Pasted CV"
                if save_cv:
                    _save_cv(store, name, profile)
                else:
                    st.session_state.profile_draft = {**profile, "name": name}
                    st.session_state.profile_revision = revision + 1
                    st.rerun()
    return draft


def _reset_profile_session():
    for key in (
        "profile_draft",
        "career_guidance",
        "suggested_terms",
        "settings_keywords",
        "cv_review_error",
        "keyword_suggestion_error",
        "career_guidance_error",
    ):
        st.session_state.pop(key, None)
    st.session_state.profile_revision = st.session_state.get("profile_revision", 0) + 1


def _external_request(scope, identity, consent_label, action_label, progress, action):
    revision = st.session_state.get(f"{scope}_request", 0)
    consent = st.checkbox(consent_label, key=f"{scope}_{identity}_{revision}_consent")
    if error := st.session_state.pop(f"{scope}_error", None):
        st.error(error)
    if not st.button(action_label, disabled=not consent, key=f"{scope}_{identity}_action"):
        return None
    st.session_state[f"{scope}_request"] = revision + 1
    try:
        with st.spinner(progress):
            return action()
    except (OSError, RuntimeError, ValueError) as exc:
        st.session_state[f"{scope}_error"] = str(exc)
        st.rerun()


def _review_cv(store, draft):
    from jobintel.guidance import review_draft

    with st.expander("Optional AI-assisted CV review"):
        st.caption(
            "If configured, this shares extracted CV text with the external AI provider. Review the result before saving."
        )
        revision = st.session_state.get("profile_revision", 0)
        reviewed = _external_request(
            "cv_review",
            revision,
            "Allow sharing the extracted CV for this request",
            "Organize extracted CV",
            "Organizing draft…",
            lambda: review_draft(store, draft),
        )
        if reviewed is not None:
            st.session_state.profile_draft = {**draft, **reviewed}
            st.session_state.profile_revision = revision + 1
            st.rerun()


def _profiles(store):
    _header(
        "CV profile", "Upload or paste your CV to start job research. Review or edit the details anytime."
    )
    profiles = store.profiles()
    active = store.active_profile() or {}
    if st.session_state.pop("profile_saved", False):
        st.success("Saved a new active CV profile.")
    if active:
        queries = generate_queries(active, store.preferences())
        if queries:
            st.text("Search terms: " + ", ".join(queries))
        _run(store, "profile_run")
    if profiles:
        by_id = {row["id"]: row for row in profiles}
        options = list(by_id)
        selected = st.selectbox(
            "Profile versions",
            options,
            index=options.index(active["id"]) if active.get("id") in options else 0,
            format_func=lambda key: (
                f"{by_id[key]['name']} · #{key}" + (" · Active" if key == active.get("id") else "")
            ),
        )
        activate, edit, delete = st.columns(3)
        if activate.button("Make active", disabled=selected == active.get("id")):
            store.activate_profile(selected)
            st.rerun()
        if edit.button("Load into editor"):
            st.session_state.profile_draft = by_id[selected]
            st.session_state.profile_revision = st.session_state.get("profile_revision", 0) + 1
            st.rerun()
        show_delete = delete.checkbox("Show deletion control")
        if show_delete and st.button("Delete selected CV version"):
            store.delete_profile(selected)
            _reset_profile_session()
            st.rerun()
    draft = _parse_profile(store, active) or active
    if draft.get("text"):
        with st.expander("Review original CV text"):
            st.text(draft["text"])
        _review_cv(store, draft)
    key = st.session_state.get("profile_revision", 0)
    with st.expander("Profile editor", expanded=bool(st.session_state.get("profile_draft"))):
        st.caption("Check the extracted information. Each save creates a new active version.")
        with st.form(f"profile_form_{key}"):
            name = st.text_input("Profile name", value=draft.get("name") or "", help="Optional.")
            values = {
                field: st.text_area(
                    label,
                    value="\n".join(map(str, _list(draft.get(field)))),
                    help="Enter one item per line.",
                )
                for field, label in PROFILE_FIELDS.items()
            }
            if st.form_submit_button("Save profile", type="primary"):
                profile = {
                    field: value
                    for field, value in draft.items()
                    if field not in {"id", "name", "created_at", "active"}
                }
                profile.update({field: _lines(value) for field, value in values.items()})
                _save_cv(store, name.strip() or draft.get("name") or "", profile)


def _preferences(store):
    prefs = store.preferences()
    _header("Search preferences", "Choose where to look, what to prioritize, and when to run research.")
    search, sources, schedule, options = st.tabs(
        ["Search and matching", "Sources and import", "Schedule and backup", "AI and alerts"]
    )
    with search:
        _search_preferences(store, prefs)
    with sources:
        _sources(store, prefs)
    with schedule:
        _schedule(store, prefs)
    with options:
        render_options(store)


def _search_preferences(store, prefs):
    st.caption("Separate multiple values with commas or new lines.")
    _suggest_terms(store, prefs)
    if "settings_keywords" not in st.session_state:
        st.session_state.settings_keywords = _joined(prefs.get("keywords"))
    with st.form("search_preferences"):
        left, right = st.columns(2)
        with left:
            keywords = st.text_area("Target titles and keywords", key="settings_keywords")
            target_titles = st.text_input("Career progression targets", _joined(prefs.get("target_titles")))
            employers = st.text_area("Target employers", _joined(prefs.get("employers")))
            locations = st.text_area("Target locations", _joined(prefs.get("locations")))
            residence = st.text_input("Current country of residence", prefs.get("residence") or "")
        with right:
            excluded_keywords = st.text_area("Exclude keywords", _joined(prefs.get("excluded_keywords")))
            excluded_employers = st.text_area("Exclude employers", _joined(prefs.get("excluded_employers")))
            arrangements = st.multiselect(
                "Work arrangements",
                ARRANGEMENTS,
                [item for item in _list(prefs.get("arrangements")) if item in ARRANGEMENTS],
            )
            authorizations = st.text_input(
                "Countries where you can work", _joined(prefs.get("work_authorizations"))
            )
            auth_complete = st.checkbox(
                "My work authorization list is complete",
                value=prefs.get("work_authorizations_complete", False),
            )
            attendance = st.text_input(
                "Locations you can attend in person",
                _joined(prefs.get("can_attend_locations")),
            )
        expand_queries = st.checkbox(
            "Expand searches with CV titles and skills",
            value=prefs.get("expand_queries", True),
        )
        st.subheader("Compensation target")
        a, b, c = st.columns(3)
        salary = a.number_input("Minimum salary", min_value=0.0, value=float(prefs.get("min_salary") or 0))
        currency = currency_selectbox(
            b, "Target currency", prefs.get("currency") or "USD", key="target_currency"
        )
        period = c.selectbox(
            "Pay period", PERIODS, index=_period_index(prefs.get("period")), format_func=str.title
        )
        unknown_salary = st.checkbox(
            "Include jobs with unknown or non-comparable salary",
            value=prefs.get("include_unknown_salary", True),
        )
        advanced = _advanced_filters(prefs)
        with st.expander("Matching weights"):
            st.caption("Increase a weight to give that factor more influence in the ranking.")
            weights = {}
            for item, label in WEIGHTS.items():
                weights[item] = st.slider(
                    label,
                    0,
                    100,
                    int((prefs.get("weights") or {}).get(item, DEFAULT_WEIGHTS[item])),
                )
        if st.form_submit_button("Save search preferences", type="primary"):
            settings = {
                "keywords": _split(keywords),
                "excluded_keywords": _split(excluded_keywords),
                "employers": _split(employers),
                "excluded_employers": _split(excluded_employers),
                "locations": _split(locations),
                "arrangements": arrangements,
                "residence": residence.strip(),
                "work_authorizations": _split(authorizations),
                "min_salary": salary,
                "currency": currency,
                "period": period,
                "include_unknown_salary": unknown_salary,
                "weights": weights,
                "expand_queries": expand_queries,
                "target_titles": _split(target_titles),
                "work_authorizations_complete": auth_complete,
                "can_attend_locations": _split(attendance),
            }
            new_prefs = {**prefs, **settings, **advanced}
            new_prefs.pop("queries", None)
            try:
                store.save_preferences(new_prefs)
            except ValueError as exc:
                st.error(str(exc))
                return
            st.success("Search preferences saved.")
            prefs = new_prefs
    queries = generate_queries(store.active_profile() or {}, prefs)
    if queries:
        st.markdown("**Queries for the next run**")
        st.write(_joined(queries))


def _advanced_filters(prefs):
    from .preference_fields import render_extended

    with st.expander("Advanced search filters"):
        st.caption("These filters use fields explicitly available for each listing.")
        left, right = st.columns(2)
        fields = {
            "industries": "Industries",
            "seniorities": "Seniority levels",
            "employment_types": "Employment types",
            "required_terms": "Required terms",
            "timezones": "Job time zones",
        }
        values = {
            field: _split((left if index % 2 == 0 else right).text_input(label, _joined(prefs.get(field))))
            for index, (field, label) in enumerate(fields.items())
        }
        values["posted_within_days"] = right.number_input(
            "Posted within days (0 disables)",
            min_value=0,
            step=1,
            value=int(prefs.get("posted_within_days") or 0),
        )
        choices = (None, True, False)
        relocation = prefs.get("willing_to_relocate")
        values["willing_to_relocate"] = left.selectbox(
            "Willing to relocate",
            choices,
            index=choices.index(relocation),
            format_func=lambda value: {True: "Yes", False: "No", None: "Unspecified"}[value],
        )
        values["requires_sponsorship"] = right.checkbox(
            "I require sponsorship",
            value=prefs.get("requires_sponsorship", False),
        )
        values["open_deadline_only"] = left.checkbox(
            "Only jobs with a known open deadline",
            value=prefs.get("open_deadline_only", False),
        )
        return {**values, **render_extended(prefs)}


def _suggest_terms(store, prefs):
    from jobintel.guidance import suggest_terms

    profile = store.active_profile()
    if not profile:
        return
    with st.expander("Optional AI keyword suggestions"):
        st.caption(
            "If configured, this shares reviewed career fields and search keywords with the external AI provider."
        )
        suggestions = _external_request(
            "keyword_suggestion",
            profile["id"],
            "Allow sharing profile fields for this request",
            "Suggest keywords",
            "Suggesting keywords…",
            lambda: suggest_terms(store),
        )
        if suggestions is not None:
            st.session_state.suggested_terms = (profile["id"], suggestions)
            st.rerun()
        previous = st.session_state.get("suggested_terms")
        if previous and previous[0] == profile["id"] and previous[1]:
            chosen = st.multiselect("Suggestions to add", previous[1])
            if st.button("Add to keyword editor", disabled=not chosen):
                current = st.session_state.get("settings_keywords", _joined(prefs.get("keywords")))
                st.session_state.settings_keywords = ", ".join(dict.fromkeys([*_split(current), *chosen]))
                st.session_state.pop("suggested_terms", None)
                st.rerun()


def _period_index(value):
    return PERIODS.index(value) if value in PERIODS else 0


def _sources(store, prefs):
    st.subheader("Automatic job discovery")
    _run(store, "preferences_run")
    with st.expander("Find jobs in Indonesia"):
        _indonesia_sources(store, prefs)
    with st.expander("Follow a specific employer (optional)"):
        _employer_boards(store, prefs)
    _imports(store)


def _indonesia_sources(store, prefs):
    boards = prefs["boards"]
    configured = {(entry["source"], entry["board"].casefold()) for entry in boards}
    starter = [
        {"source": source, "board": board}
        for _, source, board in EMPLOYER_BOARDS
        if (source, board.casefold()) not in configured
    ]
    names = ", ".join(name for name, _, _ in EMPLOYER_BOARDS)
    st.caption(
        f"Follow {names} to collect their public vacancies on your next run. These boards also publish "
        "jobs in other countries. Use Target locations to narrow results by the country or city listed."
    )
    if st.button("Add Indonesia employer boards", disabled=not starter):
        try:
            store.save_preferences({**prefs, "boards": [*boards, *starter]})
        except ValueError as exc:
            st.error(str(exc))
        else:
            st.rerun()
    st.markdown(" · ".join(f"[{name}]({url})" for name, url in _INDONESIA_SEARCH_LINKS.items()))
    st.caption("Browse these job sites and save a vacancy with Add one job manually or Import CSV below.")


def _source_links():
    st.caption(
        "Research run feeds · " + " · ".join(f"[{name}]({link})" for name, link in PUBLIC_SOURCES.items())
    )


def _employer_boards(store, prefs):
    st.caption("Add an employer’s public board to include its vacancies in your research.")
    boards = prefs.get("boards") or []
    if boards:
        last_success = {}
        for run in store.runs():
            for outcome in run.get("sources", []):
                if run.get("finished_at") and not outcome.get("error"):
                    last_success.setdefault((outcome["source"], outcome["board"]), run["finished_at"])
        st.dataframe(
            [
                {
                    "Source": item["source"],
                    "Board": item["board"],
                    "Last successful research (UTC)": last_success.get((item["source"], item["board"])),
                }
                for item in boards
            ],
            hide_index=True,
        )
        selection = st.selectbox(
            "Board to remove",
            range(len(boards)),
            format_func=lambda index: f"{boards[index]['source']} · {boards[index]['board']}",
        )
        if st.button("Remove board"):
            store.save_preferences(
                {**prefs, "boards": [board for i, board in enumerate(boards) if i != selection]}
            )
            st.rerun()
    with st.form("job_board", clear_on_submit=True):
        left, right = st.columns(2)
        source = left.selectbox("Source", list(SOURCES))
        board = right.text_input("Board identifier", placeholder="example")
        if st.form_submit_button("Add job board"):
            entry = {"source": source, "board": board.strip()}
            if not entry["board"]:
                st.error("Enter the job board identifier.")
            elif entry in boards:
                st.info("That job board is already configured.")
            else:
                try:
                    store.save_preferences({**prefs, "boards": [*boards, entry]})
                except ValueError as exc:
                    st.error(str(exc))
                else:
                    st.rerun()


def _imports(store):
    st.subheader("Import a job list")
    st.caption(
        "Use a UTF-8 CSV with title, employer and url columns. Add location, arrangement, description, "
        "salary_min, salary_max, currency and period when known. Separate list values with |."
    )
    uploaded = st.file_uploader("Job list CSV", type=["csv"])
    if st.button("Import CSV", disabled=uploaded is None):
        _import(store, uploaded.getvalue())
    with st.expander("Add one job manually"):
        _manual_job(store)
    _show_feedback(st.session_state.get("import_result"))


def _import(store, data, *, result_key="import_result"):
    try:
        st.session_state[result_key] = import_jobs(store, data)
    except (OSError, sqlite3.Error, ValueError) as exc:
        st.error(f"Listings could not be imported. {exc}")
    else:
        st.rerun()


def _manual_job(store, *, lead=None, result_key="import_result"):
    lead = lead or {}
    with st.form(f"manual_job_{lead['url']}" if lead else "manual_job", clear_on_submit=True):
        left, right = st.columns(2)
        title = left.text_input("Job title", value=lead.get("title", ""))
        employer = right.text_input("Employer", value=lead.get("employer") or "")
        url = st.text_input("Original listing URL", value=lead.get("url", ""), placeholder="https://")
        location = left.text_input("Location", value=lead.get("location") or "")
        arrangement = right.selectbox("Arrangement", ("Unknown", "Remote", "Hybrid", "Onsite"))
        description = st.text_area("Job description", value=lead.get("description") or "")
        if st.form_submit_button("Add listing"):
            example = io.StringIO()
            writer = csv.writer(example)
            writer.writerow(("title", "employer", "url", "location", "arrangement", "description"))
            writer.writerow((title, employer, url, location, arrangement, description))
            _import(store, example.getvalue().encode("utf-8"), result_key=result_key)


def _schedule(store, prefs):
    st.subheader("Scheduled research")
    st.caption("Keep the separate scheduler process running to execute jobs on this interval.")
    st.code("python -m jobintel.cli worker", language="text")
    with st.form("research_schedule"):
        interval = st.number_input(
            "Hours between runs (0 disables scheduling)",
            min_value=0,
            step=1,
            value=int(prefs.get("interval_hours") or 0),
        )
        timezone = st.text_input("Time zone", prefs.get("timezone") or "UTC", placeholder="Asia/Jakarta")
        request_budget = st.number_input(
            "Maximum requests per run",
            min_value=1,
            max_value=500,
            step=1,
            value=int(prefs.get("max_requests") or 60),
        )
        runtime_budget = st.number_input(
            "Maximum runtime per run (seconds)",
            min_value=1,
            max_value=1800,
            step=1,
            value=int(prefs.get("max_runtime_seconds") or 180),
        )
        attempts = st.number_input("HTTP attempts per request", 1, 3, value=int(prefs.get("max_attempts", 3)))
        notifications = st.checkbox(
            "Record local job and status alerts", value=prefs.get("notifications", True)
        )
        auto_export = st.checkbox(
            "Save an export after scheduled research", value=prefs.get("auto_export", False)
        )
        if st.form_submit_button("Save schedule", type="primary"):
            try:
                ZoneInfo(timezone.strip())
            except (ZoneInfoNotFoundError, ValueError):
                st.error("Enter a valid IANA time zone such as Asia/Jakarta or UTC.")
            else:
                store.save_preferences(
                    {
                        **prefs,
                        "interval_hours": interval,
                        "timezone": timezone.strip(),
                        "notifications": notifications,
                        "auto_export": auto_export,
                        "max_requests": request_budget,
                        "max_attempts": attempts,
                        "max_runtime_seconds": runtime_budget,
                    }
                )
                st.success("Schedule preferences saved.")
    st.subheader("Workspace backup")
    st.caption("Save a local copy of the database, including CV profiles, jobs and application notes.")
    if st.button("Create database backup"):
        try:
            path = store.backup()
        except OSError as exc:
            st.error(f"Backup could not be created. {exc}")
        else:
            st.success(f"Backup saved to {path}")
    with st.expander("Export or erase workspace data"):
        st.download_button(
            "Download private data",
            data=json.dumps(store.export_private(), indent=2, ensure_ascii=False, default=str),
            file_name="private-data.json",
            mime="application/json",
        )
        st.caption(
            "Previously downloaded data, automated exports and local backups remain on disk after erasure."
        )
        confirmed = st.checkbox(
            "Confirm permanent deletion of jobs, CV profiles, applications, settings and history"
        )
        if st.button("Erase workspace", disabled=not confirmed):
            try:
                store.erase_private()
            except ValueError as exc:
                st.error(str(exc))
            else:
                for key in list(st.session_state):
                    if key != "workspace_page":
                        del st.session_state[key]
                st.session_state.private_erased = True
                st.rerun()
        if st.session_state.pop("private_erased", False):
            st.success("Workspace data erased.")


def _salary(job):
    low, high = job.get("salary_min"), job.get("salary_max")
    if low is None and high is None:
        return "Undisclosed"
    if low is not None and high is not None and low != high:
        amount = f"{low:,.0f}–{high:,.0f}"
    elif low is None:
        amount = f"Up to {high:,.0f}"
    elif high is None:
        amount = f"From {low:,.0f}"
    else:
        amount = f"{low:,.0f}"
    return " · ".join(
        part for part in (" ".join(filter(None, [job.get("currency"), amount])), job.get("period")) if part
    )


def _job_table(jobs, assessments=None):
    assessments = assessments or {}
    rows = []
    for job in jobs:
        row = {
            "Job ID": job["id"],
            "Title": job.get("title"),
            "Employer": job.get("employer"),
            "Location": job.get("location") or "Unspecified",
            "Arrangement": job.get("arrangement") or "Unknown",
            "Salary": _salary(job),
            "Status": job.get("status") or STATUSES[0],
            "Lifecycle": job.get("lifecycle") or "",
            "Posted": job.get("posted_at") or "",
            "Source": job.get("source") or "",
            "URL": job.get("url") or job.get("source_url") or "",
        }
        result = assessments.get(job["id"])
        if result:
            row.update(
                {
                    "Match": result.get("score"),
                    "Category": result.get("category"),
                    "Eligibility": result.get("eligibility"),
                    "Priority": result.get("priority"),
                    "Compensation": result.get("compensation"),
                }
            )
        rows.append(row)
    return rows


def _job_label(job):
    return f"{job['title']} · {job['employer']} · {job.get('location') or 'Unspecified'} · #{job['id']}"


def _local_job(job, prefs):
    locations = _list(prefs.get("locations")) or _list(prefs.get("residence"))
    terms = [str(term).strip().casefold() for term in locations]
    geography = [str(job.get(key) or "").casefold() for key in ("country", "region", "city", "location")]
    if job.get("arrangement") == "Remote":
        return False
    if terms:
        return any(
            re.search(rf"(?<!\w){re.escape(term)}(?!\w)", value) for term in terms for value in geography
        )
    return job.get("arrangement") in {"Onsite", "Hybrid"}


def _filters(store, jobs, key):
    defaults = {}
    if key == "explorer":
        saved = store.get_setting("saved_filters", {})
        choice = st.selectbox("Saved filters", ["", *saved], format_func=lambda value: value or "Custom")
        defaults = saved.get(choice, {})
    else:
        choice = ""
    left, mid, right = st.columns(3)
    keyword = left.text_input(
        "Filter title, employer or location", defaults.get("keyword", ""), key=f"{key}_{choice}_term"
    )
    arrangements = mid.multiselect(
        "Arrangement",
        ARRANGEMENTS,
        defaults.get("arrangements", []),
        key=f"{key}_{choice}_arr",
    )
    statuses = right.multiselect(
        "Application status",
        STATUSES,
        [status for status in defaults.get("statuses", []) if status in STATUSES],
        key=f"{key}_{choice}_status",
    )
    if key == "explorer":
        use_preferences = st.checkbox(
            "Apply saved search preferences",
            value=defaults.get("use_preferences", False),
            key=f"{key}_{choice}_pref",
        )
        if use_preferences:
            prefs = store.preferences()
            prefs["queries"] = generate_queries(store.active_profile() or {}, prefs)
            jobs = [job for job in jobs if matches_search(prefs, job)]
        with st.expander("Manage saved filters"):
            name = st.text_input("Filter name", value=choice)
            save, delete = st.columns(2)
            if save.button("Save filter", disabled=not name.strip()):
                saved[name.strip()] = {
                    "keyword": keyword,
                    "arrangements": arrangements,
                    "statuses": statuses,
                    "use_preferences": use_preferences,
                }
                store.set_setting("saved_filters", saved)
                st.rerun()
            if delete.button("Delete saved filter", disabled=not choice):
                del saved[choice]
                store.set_setting("saved_filters", saved)
                st.rerun()
    term = keyword.casefold().strip()
    return [
        job
        for job in jobs
        if (not arrangements or job.get("arrangement", "Unknown") in arrangements)
        and (not statuses or job.get("status", STATUSES[0]) in statuses)
        and (
            not term
            or any(
                term in str(job.get(field) or "").casefold() for field in ("title", "employer", "location")
            )
        )
    ]


def _export(all_jobs, filtered, assessments, key):
    with st.expander("Export jobs"):
        scope = st.radio(
            "Jobs to export", ["All", "Filtered", "Selected"], index=1, horizontal=True, key=f"{key}_scope"
        )
        if scope == "All":
            jobs = all_jobs
        elif scope == "Filtered":
            jobs = filtered
        else:
            choices = {job["id"]: job for job in filtered}
            selected = st.multiselect(
                "Select jobs",
                list(choices),
                format_func=lambda job_id: _job_label(choices[job_id]),
                key=f"{key}_export_jobs",
            )
            jobs = [choices[job_id] for job_id in selected]
        if not jobs:
            st.info("Choose at least one job to export.")
            return
        rows = [
            {
                **{field: value for field, value in job.items() if field not in {"application", "notes"}},
                **assessments.get(job["id"], {}),
            }
            for job in jobs
        ]
        data = {"Jobs": rows}
        if assessments:
            data["Matches"] = [
                {"Job ID": job["id"], **assessments[job["id"]]} for job in jobs if job["id"] in assessments
            ]
        st.caption(f"{len(rows):,} jobs")
        format = st.selectbox("File format", ["CSV", "Excel workbook", "CSV bundle"], key=f"{key}_format")
        if format == "CSV":
            download, file, mime = csv_bytes(rows), "jobs.csv", "text/csv"
        elif format == "Excel workbook":
            download, file = xlsx_bytes(data), "jobs.xlsx"
            mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        else:
            download, file, mime = csv_zip(data), "jobs.zip", "application/zip"
        st.download_button(f"Download {format}", download, file, mime, key=f"{key}_download")


def _job_view(store, page):
    labels = {
        "Job Explorer": (
            "Job explorer",
            "Explore job listings and open the original posting.",
            "explorer",
        ),
        "Local Jobs": (
            "Local jobs",
            "Review office and hybrid opportunities in your target locations.",
            "local",
        ),
        "Remote Jobs": (
            "Remote jobs",
            "Find remote opportunities and check geographic and authorization requirements.",
            "remote",
        ),
        "Recommendations": (
            "Recommendations",
            "Rank opportunities by CV fit, eligibility, salary and career progression.",
            "recommendations",
        ),
    }
    title, summary, key = labels[page]
    _header(title, summary)
    all_jobs = store.jobs()
    if key == "explorer":
        _run(store, "explorer_run")
        last = next(
            (
                r
                for r in store.runs()
                if r.get("trigger") != "import" and r["status"] in ("Completed", "Partial")
            ),
            None,
        )
        if (
            all_jobs
            and last
            and st.radio(
                "Show listings",
                ["All collected jobs", "Latest research"],
                horizontal=True,
                key="explorer_listing_scope",
            )
            == "Latest research"
        ):
            ids = set(last["job_ids"])
            all_jobs = [job for job in all_jobs if job["id"] in ids]
            if not all_jobs:
                st.info("Your latest research found no matching listings.")
                return
    if not all_jobs:
        st.info("Run research to find current openings. A saved CV personalizes your results.")
        if key != "explorer":
            _go("Job Explorer", "Open job explorer", f"{key}_explorer")
        return
    prefs = store.preferences()
    profile = store.active_profile() or {}
    assessments = {}
    if key in {"recommendations", "local", "remote"}:
        assessments = {job["id"]: assess(profile, prefs, job) for job in all_jobs}
    if key == "recommendations":
        if not profile:
            st.info("Add a CV profile to see how your experience compares with each job.")
            _go("CV Profile", "Open CV profile", "recommend_profile")
            return
        active_jobs = [
            job
            for job in all_jobs
            if job.get("status") != "Archived"
            and job.get("lifecycle") not in {"Archived", "Confirmed Closed", "Potentially Closed"}
        ]
        queue = st.radio(
            "Recommendation queue",
            ["Recommended", "Eligibility review", "Other verified", "Ineligible"],
            horizontal=True,
        )
        effective = {**prefs, "queries": generate_queries(profile, prefs)}
        jobs = sorted(
            (
                job
                for job in active_jobs
                if _recommendation_queue(assessments[job["id"]]) == queue
                and (queue != "Recommended" or matches_search(effective, job))
            ),
            key=lambda job: assessments[job["id"]]["score"],
            reverse=True,
        )
    elif key == "remote":
        jobs = [job for job in all_jobs if job.get("arrangement") == "Remote"]
    elif key == "local":
        jobs = [job for job in all_jobs if _local_job(job, prefs)]
        targets = _joined(prefs.get("locations")) or prefs.get("residence")
        st.caption(
            f"Target locations: {targets}"
            if targets
            else "Set target locations in Search Preferences to narrow this view."
        )
    else:
        jobs = all_jobs
    filtered = _filters(store, jobs, key)
    _export(all_jobs, filtered, assessments, key)
    if not filtered:
        st.info("No jobs match these filters.")
        return
    visible = _paged_jobs(filtered, key)
    st.dataframe(
        _job_table(visible, assessments),
        hide_index=True,
        column_config={"URL": st.column_config.LinkColumn("URL")},
    )
    choices = {job["id"]: job for job in visible}
    job_id = st.selectbox(
        "Inspect a job",
        list(choices),
        format_func=lambda key: _job_label(choices[key]),
        key=f"{key}_job",
    )
    job = choices[job_id]
    _job_detail(store, job, assessments.get(job_id) or assess(profile, prefs, job), key)


def _recommendation_queue(result):
    if result["eligibility"] == "Not Eligible":
        return "Ineligible"
    if result["eligibility"] != "Verified Eligible" or result["gaps"]:
        return "Eligibility review"
    return "Recommended" if result["priority"] in {"Apply first", "Consider"} else "Other verified"


def _paged_jobs(jobs, key):
    sorts = {
        "Most recently seen": lambda job: job.get("last_seen") or "",
        "Most recently posted": lambda job: job.get("posted_at") or "",
        "Title A to Z": lambda job: job["title"].casefold(),
        "Employer A to Z": lambda job: job["employer"].casefold(),
    }
    default = "Recommendation priority" if key == "recommendations" else "Most recently seen"
    options = list(dict.fromkeys([default, *sorts]))
    left, middle, right = st.columns(3)
    order = left.selectbox("Sort jobs", options, key=f"{key}_sort")
    size = middle.selectbox("Jobs per page", [25, 50, 100], key=f"{key}_page_size")
    count = (len(jobs) + size - 1) // size
    page = right.selectbox("Page", list(range(1, count + 1)), key=f"{key}_page")
    if order in sorts:
        jobs = sorted(jobs, key=sorts[order], reverse=order.startswith("Most"))
    first = (page - 1) * size
    st.caption(f"Showing {first + 1:,}–{min(first + size, len(jobs)):,} of {len(jobs):,} matching jobs")
    return jobs[first : first + size]


def _job_detail(store, job, result, key):
    st.subheader(job["title"])
    st.caption(
        " · ".join(
            str(value)
            for value in (
                job["employer"],
                job.get("location") or "Unspecified location",
                job.get("arrangement") or "Unknown arrangement",
                job.get("verification") or job.get("source"),
            )
            if value
        )
    )
    if job.get("url"):
        st.link_button("Open original listing", job["url"])
    description, match, source, application = st.tabs(
        ["Job details", "Match explanation", "Source history", "Application"]
    )
    with description:
        st.markdown(f"**Listed compensation** — {_salary(job)}")
        for label, field in (
            ("Required skills", "required_skills"),
            ("Preferred skills", "preferred_skills"),
            ("Required credentials", "mandatory_credentials"),
            ("Required education", "required_education"),
            ("Required experience", "required_experience"),
            ("Eligible countries", "eligible_countries"),
            ("Work authorizations", "required_work_authorizations"),
            ("Other stated restrictions", "other_restrictions"),
        ):
            if job.get(field):
                st.markdown(f"**{label}**")
                st.text(_joined(job[field]))
        facts = {
            "Closing date": job.get("deadline"),
            "Time zone": job.get("timezone"),
            "Employment type": job.get("employment_type"),
            "Seniority": job.get("seniority"),
        }
        for field, label in (
            ("visa_sponsorship", "Visa sponsorship"),
            ("relocation_required", "Relocation required"),
        ):
            value = job.get(field)
            if value is not None:
                facts[label] = "Yes" if value else "No"
        if stated := {label: value for label, value in facts.items() if value}:
            _records([stated])
        st.text(job.get("description") or "No description provided.")
    with match:
        _match_detail(store, job, result, key)
    with source:
        st.caption(
            f"First seen {job.get('first_seen') or 'unknown'} · Last seen {job.get('last_seen') or 'unknown'}"
        )
        st.caption(
            "Source records show how the listing was collected. Eligibility depends on the stated requirements and your profile."
        )
        st.markdown("**Source records**")
        _records(job.get("sources") or [])
        if history := store.history(job["id"]):
            st.markdown("**Listing changes**")
            _records(
                [
                    {
                        "Time": item["at"],
                        "Event": _pretty(item["event"]),
                        "Source": item["data"].get("source"),
                        "Location": item["data"].get("location"),
                        "Salary": _salary(item["data"]),
                        "Evidence": item["data"].get("evidence")
                        if isinstance(item["data"].get("evidence"), str)
                        else "",
                    }
                    for item in history
                ]
            )
        render_review(store, job)
        _lifecycle_form(store, job, key)
    with application:
        _application_form(store, job, key)


def _match_detail(store, job, result, key):
    st.markdown(f"**{result['score']}/100** · {result['category']} · {result['priority']}")
    st.markdown("**Eligibility**")
    st.write(result["eligibility"])
    st.markdown("**Compensation**")
    st.write(result["compensation"])
    if result.get("salary_detail"):
        _records([result["salary_detail"]])
    for field, label in (
        ("reasons", "Ranking reasons"),
        ("matched", "Matched evidence"),
        ("missing", "Missing evidence"),
        ("gaps", "Requirements to verify"),
        ("transferable", "Transferable experience"),
    ):
        items = result.get(field) or []
        if items:
            st.markdown(f"**{label}**")
            for item in items:
                st.text(f"• {item}")
    if result.get("components") and result.get("weights"):
        with st.expander("Score breakdown"):
            _records(
                [
                    {
                        "Factor": WEIGHTS.get(name, _pretty(name)),
                        "Evidence score": f"{score:.0%}",
                        "Weight": result["weights"].get(name),
                    }
                    for name, score in result["components"].items()
                ]
            )
    _compare_profiles(store, job, key)
    with st.expander("Optional career guidance"):
        from jobintel.guidance import advise

        st.caption(
            "If configured, this sends career details and the selected listing to the external AI provider."
        )
        profile = store.active_profile() or {}
        fingerprint = (job["id"], profile.get("id"), job.get("source_fingerprint"), job.get("reviewed_at"))
        answer = _external_request(
            "career_guidance",
            f"{key}_{fingerprint!r}",
            "Allow sharing for this request",
            "Generate career guidance",
            "Preparing guidance…",
            lambda: advise(store, job),
        )
        if answer is not None:
            st.session_state.career_guidance = (fingerprint, answer)
            st.rerun()
        prior = st.session_state.get("career_guidance")
        if prior and prior[0] == fingerprint:
            st.text(prior[1])


def _compare_profiles(store, job, key):
    profiles = store.profiles()
    if len(profiles) < 2:
        return
    with st.expander("Compare CV versions for this job"):
        by_id = {profile["id"]: profile for profile in profiles}
        chosen = st.multiselect(
            "CV versions to compare",
            list(by_id),
            format_func=lambda value: f"{by_id[value]['name']} · #{value}",
            key=f"{key}_{job['id']}_compare",
        )
        prefs = store.preferences()
        rows = []
        for version in chosen:
            result = assess(by_id[version], prefs, job)
            rows.append(
                {
                    "Profile": f"{by_id[version]['name']} · #{version}",
                    "Score": result["score"],
                    "Fit": result["category"],
                    "Eligibility": result["eligibility"],
                    "Priority": result["priority"],
                    "Remaining gaps": _joined(result["gaps"]),
                }
            )
        _records(rows)


def _records(rows):
    if rows:
        st.dataframe(rows, hide_index=True)


def _lifecycle_form(store, job, key):
    current = job.get("lifecycle") or LIFECYCLES[0]
    with st.expander("Record listing status evidence"):
        with st.form(f"{key}_{job['id']}_lifecycle"):
            state = st.selectbox("Listing lifecycle", LIFECYCLES, index=LIFECYCLES.index(current))
            evidence = st.text_area(
                "Evidence for this status", placeholder="Observed date, original URL and what it showed"
            )
            if st.form_submit_button("Save listing status"):
                if not evidence.strip():
                    st.error("Enter the evidence you used to determine this status.")
                    return
                try:
                    store.set_lifecycle(job["id"], state, evidence.strip())
                except ValueError as exc:
                    st.error(str(exc))
                else:
                    st.session_state.lifecycle_saved = (key, job["id"])
                    st.rerun()
        if st.session_state.get("lifecycle_saved") == (key, job["id"]):
            st.session_state.pop("lifecycle_saved")
            st.success("Listing status recorded.")


def _application_form(store, job, key):
    details = job.get("application") or {}
    profile_names = {profile["id"]: profile["name"] for profile in store.profiles()}
    profile_id = details.get("profile_id")
    if profile_id is not None and profile_id not in profile_names:
        profile_names[profile_id] = "Deleted profile version"
    versions = [None, *profile_names]
    status = details.get("status", STATUSES[0])
    with st.form(f"{key}_{job['id']}_application"):
        left, right = st.columns(2)
        with left:
            selected_status = st.selectbox("Application stage", STATUSES, index=STATUSES.index(status))
            selected_profile = st.selectbox(
                "CV version used",
                versions,
                index=versions.index(profile_id),
                format_func=lambda value: (
                    f"{profile_names[value]} · #{value}" if value is not None else "Unspecified"
                ),
            )
            applied = st.text_input(
                "Application date", details.get("applied_on") or "", placeholder="YYYY-MM-DD"
            )
            contact = st.text_input("Recruiter or contact", details.get("contact") or "")
            link = st.text_input("Application URL", details.get("application_url") or job.get("url") or "")
        with right:
            interview = st.text_input(
                "Interview date", details.get("interview_on") or "", placeholder="YYYY-MM-DD"
            )
            follow_up = st.text_input(
                "Follow-up date", details.get("follow_up") or "", placeholder="YYYY-MM-DD"
            )
            expected = st.text_input(
                "Expected salary and currency", str(details.get("expected_salary") or "")
            )
            offered = st.text_input("Offered salary and currency", str(details.get("offered_salary") or ""))
            documents = st.text_area(
                "Local document references",
                "\n".join(map(str, _list(details.get("documents")))),
                help="Enter one local file path or reference per line.",
            )
        notes = st.text_area("Application notes", details.get("notes") or "")
        if st.form_submit_button("Save application", type="primary"):
            try:
                dates = {
                    field: date.fromisoformat(value.strip()).isoformat() if value.strip() else ""
                    for field, value in (
                        ("applied_on", applied),
                        ("interview_on", interview),
                        ("follow_up", follow_up),
                    )
                }
            except ValueError:
                st.error("Enter dates in YYYY-MM-DD format.")
                return
            try:
                store.save_application(
                    job["id"],
                    {
                        "status": selected_status,
                        "profile_id": selected_profile,
                        "contact": contact.strip(),
                        "application_url": link.strip(),
                        "expected_salary": expected,
                        "offered_salary": offered,
                        "documents": _lines(documents),
                        "notes": notes,
                        **dates,
                    },
                )
            except ValueError as exc:
                st.error(str(exc))
            else:
                st.session_state.application_saved = (key, job["id"])
                st.rerun()
        if st.session_state.get("application_saved") == (key, job["id"]):
            st.session_state.pop("application_saved")
            st.success("Application details saved.")


def _tracker(store):
    _header("Application tracker", "Track application stages, interviews, follow-ups and offers.")
    jobs = [
        j
        for j in store.jobs(include_expired=True)
        if j["lifecycle"] != "Confirmed Closed" or j["application"]
    ]
    if not jobs:
        st.info("Collected jobs will appear here once you run research or import a list.")
        return
    tracked = [job for job in jobs if job.get("application")]
    counts = Counter(job.get("status") for job in tracked)
    columns = st.columns(4)
    columns[0].metric("Tracked", len(tracked))
    columns[1].metric("Applied", counts["Applied"])
    columns[2].metric("Interviewing", counts["Interview"] + counts["Final Interview"])
    columns[3].metric("Offers", counts["Offer"])
    st.subheader("Upcoming interviews and follow-ups")
    upcoming = []
    today = date.today().isoformat()
    for job in tracked:
        for field, title in (("interview_on", "Interview"), ("follow_up", "Follow-up")):
            day = job["application"].get(field) or ""
            if day >= today:
                upcoming.append(
                    {"Date": day, "Action": title, "Title": job["title"], "Employer": job["employer"]}
                )
    if upcoming:
        _records(sorted(upcoming, key=lambda row: row["Date"]))
    else:
        st.caption("No upcoming dates recorded.")
    st.subheader("Applications")
    stages = st.multiselect("Filter by application stage", STATUSES)
    filtered = [job for job in tracked if not stages or job.get("status") in stages]
    if filtered:
        _records(
            [
                {**row, "Follow-up": job["application"].get("follow_up")}
                for job, row in zip(filtered, _job_table(filtered))
            ]
        )
    else:
        st.caption("Choose a job below to start tracking it.")
    choices = {job["id"]: job for job in jobs}
    job_id = st.selectbox(
        "Choose a job to update", list(choices), format_func=lambda item: _job_label(choices[item])
    )
    _application_form(store, choices[job_id], "tracker")


def _salary_page(store):
    _header(
        "Salary intelligence", "Compare disclosed pay with your target and review what can be normalized."
    )
    listings, benchmarks = st.tabs(["Listing compensation", "Market references"])
    with listings:
        _listing_compensation(store)
    with benchmarks:
        from jobintel.benchmarks import render_benchmarks

        render_benchmarks(store)


def _listing_compensation(store):
    prefs = store.preferences()
    jobs = store.jobs()
    target = prefs.get("min_salary") or 0
    st.caption(
        f"Target: {prefs['currency']} {target:,.0f} {prefs['period']}"
        if target
        else "Set a minimum salary in Search Preferences to compare jobs with your target."
    )
    st.caption(
        f"Exchange rates: {prefs.get('_fx_source') or 'saved source'} · {prefs.get('_fx_as_of') or 'date unavailable'}"
        if prefs.get("_fx_rates")
        else "Refresh exchange rates to compare disclosed salaries across currencies."
    )
    if st.button("Refresh exchange rates"):
        from jobintel.fx import refresh_rates

        try:
            with st.spinner("Refreshing exchange rates…"):
                refresh_rates(store)
        except (OSError, RuntimeError, ValueError) as exc:
            st.error(f"Exchange rates could not be refreshed. {exc}")
        else:
            st.rerun()
    details = {job["id"]: salary_details(prefs, job) for job in jobs}
    disclosed = [
        job for job in jobs if job.get("salary_min") is not None or job.get("salary_max") is not None
    ]
    normalized = [
        job
        for job in disclosed
        if (detail := details[job["id"]])["annual_min"] is not None or detail["annual_max"] is not None
    ]
    first, second, third = st.columns(3)
    first.metric("Disclosed", len(disclosed))
    second.metric("Annualized", len(normalized))
    third.metric("Undisclosed", len(jobs) - len(disclosed))
    if not jobs:
        st.info("Disclosed compensation will appear after job listings are collected.")
        return
    if normalized:
        _salary_ranges(normalized, details, prefs["currency"])
    elif disclosed:
        st.info(
            "The disclosed amounts lack the currency, period or exchange rate needed for annual comparison."
        )
    st.subheader("Compensation by listing")
    include_undisclosed = st.checkbox("Show jobs with undisclosed pay", value=True)
    rows = []
    for job in jobs if include_undisclosed else disclosed:
        detail = details[job["id"]]
        rows.append(
            {
                "Title": job["title"],
                "Employer": job["employer"],
                "Listed compensation": _salary(job),
                "Annual minimum": detail.get("annual_min"),
                "Annual maximum": detail.get("annual_max"),
                "Currency": detail.get("currency"),
                "Comparison": detail["label"],
                "Source": detail.get("source"),
                "Confidence": detail.get("confidence"),
                "Exchange rate source": detail.get("fx_source"),
            }
        )
    if not rows:
        st.info("None of the collected jobs disclose salary.")
    _records(rows)


def _salary_ranges(jobs, details, currency):
    st.subheader("Observed annual salary ranges")
    group_fields = {
        "Occupation": "title",
        "Location": "location",
        "Seniority": "seniority",
        "Arrangement": "arrangement",
    }
    group_by = st.selectbox("Group ranges by", tuple(group_fields))
    grouped = defaultdict(list)
    for job in jobs:
        label = job.get(group_fields[group_by]) or "Unspecified"
        grouped[label].append(job)
    rows = []
    for label, listings in sorted(grouped.items(), key=lambda item: (-len(item[1]), str(item[0]).casefold())):
        amounts = [details[job["id"]] for job in listings]
        minimums = [detail["annual_min"] for detail in amounts if detail["annual_min"] is not None]
        maximums = [detail["annual_max"] for detail in amounts if detail["annual_max"] is not None]
        source_count = len({(job.get("source"), job.get("board")) for job in listings})
        rows.append(
            {
                group_by: label,
                "Lowest minimum": min(minimums, default=None),
                "Highest maximum": max(maximums, default=None),
                "Listings": len(listings),
                "Distinct sources": source_count,
                "User-supplied listings": sum(job.get("source") == "Manual" for job in listings),
            }
        )
    st.caption(
        f"Annual equivalents in {currency}. Each group shows the lowest stated minimum and highest stated "
        "maximum among collected listings. Missing bounds stay blank. Occupational groups use listing titles."
    )
    if len(rows) > 12:
        st.caption("The chart shows up to 12 groups by listing count. The table includes every group.")
    st.bar_chart(
        rows[:12],
        x=group_by,
        y=["Lowest minimum", "Highest maximum"],
        color=["#835b47", "#3e3935"],
        horizontal=True,
        stack=False,
        y_label=f"{currency} per year",
        height=110 + 34 * min(12, len(rows)),
    )
    _records(rows)


def _history(store):
    _header("Research history", "Review the queries, source outcomes and alerts from previous research.")
    _run(store, "history_run")
    runs = store.runs()
    if not runs:
        st.info("Research runs and CSV imports will appear here.")
    else:
        labels = {run["id"]: run for run in runs}
        st.subheader("Past runs")
        _records(
            [
                {
                    "Run": run["id"],
                    "Started": run.get("started_at"),
                    "Finished": run.get("finished_at"),
                    "Status": _pretty(run.get("status")),
                    "Seen": run.get("seen") or 0,
                    "New": run.get("new") or 0,
                    "Updated": run.get("updated") or 0,
                }
                for run in runs
            ]
        )
        run_id = st.selectbox(
            "Inspect a run",
            list(labels),
            format_func=lambda value: f"Run #{value} · {labels[value]['started_at']}",
        )
        selected = labels[run_id]
        if selected.get("queries"):
            st.markdown("**Queries**")
            st.write(_joined(selected["queries"]))
        if selected.get("sources"):
            st.markdown("**Source outcomes**")
            _records(selected["sources"])
        for item in selected.get("errors") or []:
            st.warning(str(item))
    alerts = store.alerts()
    if alerts:
        st.subheader("Alerts")
        _records(alerts)
    with st.expander("Export research workbook"):
        if st.checkbox("Prepare complete report"):
            report = report_groups(store)
            first, second = st.columns(2)
            first.download_button(
                "Download Excel workbook",
                xlsx_bytes(report),
                "research.xlsx",
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
            second.download_button("Download CSV bundle", csv_zip(report), "research.zip", "application/zip")


def render(store):
    _style()
    active = store.active_profile() or {}
    profile_id = active.get("id")
    if st.session_state.get("visible_profile_id", profile_id) != profile_id:
        _reset_profile_session()
    st.session_state.visible_profile_id = profile_id
    with st.sidebar:
        st.header("Job Intelligence")
        st.caption(f"Active profile: {active['name']}" if active else "Local research workspace")
        page = st.radio("Workspace", PAGES, key="workspace_page", label_visibility="collapsed")
        _source_links()
    views = {
        "Overview": _overview,
        "CV Profile": _profiles,
        "Search Preferences": _preferences,
        "Salary Intelligence": _salary_page,
        "Application Tracker": _tracker,
        "Research History": _history,
    }
    if page in views:
        views[page](store)
    else:
        _job_view(store, page)
