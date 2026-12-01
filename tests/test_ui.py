from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from jobintel import currencies, dashboard, getonboard, himalayas, public_feeds, sources
from jobintel.store import Store

APP = Path(__file__).resolve().parents[1] / "app.py"


def _widget(elements, label):
    return next(element for element in elements if element.label == label)


def _navigate(app, page):
    app.radio(key="workspace_page").set_value(page).run()
    assert not app.exception


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBINTEL_HOME", str(tmp_path))
    monkeypatch.setattr(currencies, "_refresh_in_background", lambda: None)
    monkeypatch.setattr(currencies, "_online_catalog", None)
    monkeypatch.setattr(public_feeds, "collect_public", lambda *_: [])
    monkeypatch.setattr(himalayas, "collect", lambda *_: [])
    monkeypatch.setattr(getonboard, "collect", lambda *_: [])
    return AppTest.from_file(APP, default_timeout=10).run()


def test_workspace_renders_on_clean_start(app):
    assert app.metric[0].value == "0"
    assert len(app.radio(key="workspace_page").options) == 10
    _widget(app.button, "Run research now").click().run()
    assert not app.error and Store().runs()[0]["status"] == "Completed"
    _widget(app.button, "Manage CV profile").click().run()
    assert app.radio(key="workspace_page").value == "CV Profile"
    for page in app.radio(key="workspace_page").options:
        _navigate(app, page)


def test_search_job_sites_on_overview_and_save_reviewed_listing(app, monkeypatch):
    calls = []
    links = ["https://www.linkedin.com/jobs/view/12345/", "https://id.jobstreet.com/job/98765"]

    def search(query, *, local, location, on_error=None):
        calls.append((query, local, location))
        return [
            {"title": "Data Analyst", "source": "LinkedIn Jobs", "url": links[0], "snippet": "Jakarta"},
            {"title": "Data Analyst II", "source": "Jobstreet", "url": links[1], "snippet": "Indonesia"},
        ]

    monkeypatch.setattr(dashboard, "search_jobs", search)
    _widget(app.text_input, "Job title or keywords").set_value("  data analyst  ")
    _widget(app.text_input, "Search location").set_value("  Jakarta  ")
    _widget(app.button, "Search job sites").click().run()

    store = Store()
    assert not app.exception and calls == [("data analyst", False, "Jakarta")]
    assert not store.jobs() and not store.preferences()["boards"]
    results = app.dataframe[0].value
    assert results["Source"].tolist() == ["LinkedIn Jobs", "Jobstreet"]
    assert results["Link"].tolist() == links
    assert {button.proto.label: button.proto.url for button in app.get("link_button")} == {
        "LinkedIn Jobs": "https://www.linkedin.com/jobs/search/?keywords=data+analyst&location=Jakarta",
        "Jobstreet": "https://id.jobstreet.com/data-analyst-jobs/in-Jakarta",
        "Glints": "https://glints.com/id/en/explore?keywords=data-analyst",
        "Kalibrr": "https://www.kalibrr.id/home/te/data%20analyst/l/Jakarta",
    }

    _widget(app.selectbox, "Choose a listing").select_index(1).run()
    assert _widget(app.text_input, "Original listing URL").value == links[1]
    _widget(app.text_input, "Employer").set_value("Example employer")
    _widget(app.button, "Add listing").click().run()
    assert not app.exception and calls == [("data analyst", False, "Jakarta")]
    (saved,) = store.jobs()
    assert saved["title"] == "Data Analyst II"
    assert saved["employer"] == "Example employer"
    assert saved["url"] == links[1]
    assert saved["verification"] == "Unverified"


def test_browse_job_boards_without_running_aggregate(app, monkeypatch):
    monkeypatch.setattr(dashboard, "search_jobs", lambda *_a, **_kw: pytest.fail("Unexpected search"))
    _widget(app.text_input, "Job title or keywords").set_value("C++ / R&D")
    _widget(app.checkbox, "Local Indonesia").set_value(True)
    _widget(app.button, "Browse directly on job boards").click().run()
    assert not app.exception
    links = {button.proto.label: button.proto.url for button in app.get("link_button")}
    assert links["Kalibrr"].endswith("/te/C%2B%2B%20%2F%20R%26D/l/Indonesia")
    assert links["LinkedIn Jobs"].endswith("keywords=C%2B%2B+%2F+R%26D&location=Indonesia")
    assert "On Glints, select Indonesia" in " ".join(item.value for item in app.caption)


def test_saved_pages_join_overview_results_and_can_be_reviewed(app, monkeypatch):
    existing = {"title": "Backend engineer", "url": "https://id.jobstreet.com/job/123", "source": "Jobstreet"}
    monkeypatch.setattr(dashboard, "search_jobs", lambda *a, **kw: [existing])
    _widget(app.text_input, "Job title or keywords").set_value("backend")
    _widget(app.button, "Search job sites").click().run()
    page = (
        b'<a href="https://id.jobstreet.com/job/123?ref=test">Duplicate</a>'
        b'<a href="https://www.linkedin.com/jobs/view/456/">Backend developer</a>'
    )
    app.file_uploader[0].set_value([("jobs.html", page, "text/html")])
    _widget(app.button, "Add to search results").click().run()
    assert not app.exception
    assert app.dataframe[0].value["Listing"].tolist() == ["Backend engineer", "Backend developer"]
    _widget(app.selectbox, "Choose a listing").select_index(1).run()
    assert _widget(app.text_input, "Original listing URL").value.rstrip("/").endswith("/view/456")
    assert not Store().jobs()


def test_saved_detail_respects_location_filter_in_browse_mode(app):
    _widget(app.text_input, "Search location").set_value("Jakarta")
    _widget(app.checkbox, "Local Indonesia").set_value(True)
    _widget(app.button, "Browse directly on job boards").click().run()
    html = (
        b'<script type="application/ld+json">{"@type":"JobPosting","title":"Engineer",'
        b'"url":"https://id.jobstreet.com/job/321","jobLocation":{"address":{'
        b'"addressLocality":"Jakarta","addressCountry":"ID"}}}</script>'
        b'<a href="https://id.jobstreet.com/job/322">Unknown location</a>'
    )
    app.file_uploader[0].set_value([("engineer.html", html, "text/html")])
    _widget(app.button, "Add to search results").click().run()
    assert not app.exception
    assert app.dataframe[0].value["Listing"].tolist() == ["Engineer"]
    assert "Jakarta" in app.dataframe[0].value["Location"][0]


def test_overview_pages_results_and_saves_the_listing_from_the_current_page(app, monkeypatch):
    queries = []

    def search(query, *, local, location, on_error=None):
        queries.append(query)
        return [
            {
                "title": f"{query} {number}",
                "source": "Glints",
                "url": f"https://glints.com/job/{number}",
            }
            for number in range(1, 26 if query == "Analyst" else 4)
        ]

    monkeypatch.setattr(dashboard, "search_jobs", search)
    _widget(app.text_input, "Job title or keywords").set_value("Analyst")
    _widget(app.button, "Search job sites").click().run()
    assert not app.exception
    assert app.selectbox(key="web_job_page_size").options == ["10", "20", "50", "100"]
    assert app.dataframe[0].value["Listing"].tolist() == [f"Analyst {number}" for number in range(1, 11)]

    app.selectbox(key="web_job_page").set_value(3).run()
    assert app.dataframe[0].value["Listing"].tolist() == [f"Analyst {number}" for number in range(21, 26)]
    assert any(caption.value == "Showing 21–25 of 25 results" for caption in app.caption)
    _widget(app.selectbox, "Choose a listing").select_index(1).run()
    assert _widget(app.text_input, "Original listing URL").value == "https://glints.com/job/22"
    _widget(app.text_input, "Employer").set_value("Example employer")
    _widget(app.button, "Add listing").click().run()
    assert not app.exception and queries == ["Analyst"]
    (saved,) = Store().jobs()
    assert saved["title"] == "Analyst 22"
    assert saved["url"] == "https://glints.com/job/22"

    app.selectbox(key="web_job_page_size").set_value(20).run()
    assert app.selectbox(key="web_job_page").value == 1
    assert app.selectbox(key="web_job_pick").value is None
    assert len(app.dataframe[0].value) == 20
    app.selectbox(key="web_job_page").set_value(2).run()
    assert _widget(app.selectbox, "Choose a listing").value is None

    _widget(app.text_input, "Job title or keywords").set_value("Developer")
    _widget(app.button, "Search job sites").click().run()
    assert not app.exception and queries == ["Analyst", "Developer"]
    assert app.selectbox(key="web_job_page").value == 1
    assert app.selectbox(key="web_job_page_size").value == 20
    assert app.dataframe[0].value["Listing"].tolist() == ["Developer 1", "Developer 2", "Developer 3"]


def test_search_job_sites_replaces_results_with_empty_or_unavailable_state(app, monkeypatch):
    def search(query, *, local, location, on_error=None):
        if query == "analyst":
            return [
                {"title": "Analyst", "source": "Glints", "url": "https://glints.com/job/1", "snippet": ""}
            ]
        if query == "server failure":
            raise sources.SourceError("unavailable", "Public job search is temporarily unavailable.")
        return []

    monkeypatch.setattr(dashboard, "search_jobs", search)

    def submit(query):
        _widget(app.text_input, "Job title or keywords").set_value(query)
        _widget(app.button, "Search job sites").click().run()
        assert not app.exception

    submit("analyst")
    assert app.dataframe[0].value["Listing"].tolist() == ["Analyst"]
    submit("server failure")
    assert not app.dataframe and "temporarily unavailable" in app.error[0].value
    submit("nothing here")
    assert not app.dataframe and "No listing links were found" in app.info[0].value


def test_local_indonesia_search_persists_on_overview_and_can_be_cleared(app, monkeypatch):
    calls = []

    def search(query, *, local, location, on_error=None):
        calls.append((query, local, location))
        if local:
            return []
        return [
            {
                "title": "Analyst",
                "source": "Grab",
                "url": "https://jobs.smartrecruiters.com/Grab/1",
                "location": "Singapore",
                "snippet": "",
            }
        ]

    monkeypatch.setattr(dashboard, "search_jobs", search)
    _widget(app.text_input, "Job title or keywords").set_value("analyst")
    _widget(app.checkbox, "Local Indonesia").check()
    _widget(app.button, "Search job sites").click().run()
    assert not app.exception and calls == [("analyst", True, "")]
    assert not app.dataframe and "No listings with an Indonesia location" in app.info[0].value

    _navigate(app, "CV Profile")
    _navigate(app, "Overview")
    assert _widget(app.checkbox, "Local Indonesia").value is True
    assert _widget(app.text_input, "Job title or keywords").value == "analyst"
    assert calls == [("analyst", True, "")]

    _widget(app.checkbox, "Local Indonesia").uncheck()
    _widget(app.button, "Search job sites").click().run()
    assert not app.exception and calls == [("analyst", True, ""), ("analyst", False, "")]
    assert app.dataframe[0].value["Location"].tolist() == ["Singapore"]


def test_overview_allows_location_only_and_keeps_submitted_location(app, monkeypatch):
    def search(query, *, local, location, on_error=None):
        assert (query, local, location) == ("", True, "Bandung")
        return []

    monkeypatch.setattr(dashboard, "search_jobs", search)
    _widget(app.text_input, "Search location").set_value(" Bandung ")
    _widget(app.checkbox, "Local Indonesia").check()
    _widget(app.button, "Search job sites").click().run()
    assert not app.exception and "No listings matched your search location" in app.info[0].value

    _navigate(app, "CV Profile")
    _navigate(app, "Overview")
    assert _widget(app.text_input, "Search location").value == "Bandung"
    assert _widget(app.checkbox, "Local Indonesia").value is True


def test_indonesia_source_setup_preserves_boards_and_runs_discovery(app, monkeypatch):
    store = Store()
    store.save_preferences({**store.preferences(), "boards": [{"source": "Greenhouse", "board": "xendit"}]})
    _navigate(app, "Search Preferences")
    assert any("www.kalibrr.id" in element.value for element in app.markdown)
    _widget(app.button, "Add Indonesia employer boards").click().run()
    assert not app.exception and _widget(app.button, "Add Indonesia employer boards").disabled
    collected = []

    def collect(source, board):
        collected.append((source, board))
        return []

    monkeypatch.setattr(sources, "collect", collect)
    _widget(app.button, "Run research now").click().run()
    assert not app.exception and store.runs()[0]["status"] == "Completed"
    assert collected == [
        ("Greenhouse", "xendit"),
        ("Lever", "GoToGroup"),
        ("Greenhouse", "acommerce"),
        ("Greenhouse", "straitsx"),
    ]


def test_research_workspace_tracks_and_reviews_listings(app, tmp_path, monkeypatch):
    store = Store()

    _navigate(app, "CV Profile")
    _widget(app.text_input, "Profile name").set_value("Research CV")
    _widget(app.text_area, "Job titles").set_value("Researcher")
    _widget(app.text_area, "Skills").set_value("Interviewing\nQualitative analysis")
    _widget(app.button, "Save profile").click().run()
    assert not app.exception
    assert store.active_profile()["skills"] == ["Interviewing", "Qualitative analysis"]

    _navigate(app, "Search Preferences")
    assert _widget(app.number_input, "Maximum requests per run").max == 500
    assert _widget(app.number_input, "Maximum runtime per run (seconds)").max == 1800
    _widget(app.text_area, "Target titles and keywords").set_value("Researcher")
    _widget(app.button, "Save search preferences").click().run()
    _widget(app.text_input, "Board identifier").set_value("example")
    _widget(app.button, "Add job board").click().run()
    assert not app.exception
    assert store.preferences()["boards"] == [{"source": "Greenhouse", "board": "example"}]

    def collect(source, board):
        assert (source, board) == ("Greenhouse", "example")
        job = sources.manual_listing(
            "Researcher",
            "Example",
            "https://example.org/jobs/researcher",
            arrangement="Remote",
            description="Qualitative analysis and interviewing.",
            salary_min="30",
            salary_max="40",
            currency="USD",
            period="hourly",
            seniority="Mid-level",
        )
        return [{**job, "source": source, "verification": "Public ATS"}]

    monkeypatch.setattr(sources, "collect", collect)
    _widget(app.button, "Run research now").click().run()
    assert not app.exception
    assert store.runs()[0]["new"] == 1
    assert store.jobs()[0]["title"] == "Researcher"

    _navigate(app, "Overview")
    assert _widget(app.metric, "Newly discovered").value == "1"
    assert _widget(app.metric, "Marked active").value == "0"
    assert app.dataframe[0].value["Jobs"].sum() == 1
    assert app.dataframe[1].value["Jobs"].tolist() == [1, 1, 0]

    _navigate(app, "Salary Intelligence")
    groups = _widget(app.selectbox, "Group ranges by")
    assert groups.options == ["Occupation", "Location", "Seniority", "Arrangement"]
    groups.set_value("Seniority").run()
    assert not app.exception
    summary = app.dataframe[0].value.iloc[0]
    assert summary["Seniority"] == "Mid-level"
    assert summary["Lowest minimum"] == 62400
    assert summary["Highest maximum"] == 83200
    assert summary["Distinct sources"] == 1

    _navigate(app, "Job Explorer")
    _widget(app.text_area, "Required skills").set_value("Qualitative analysis")
    _widget(app.text_area, "Source quotation or employer confirmation").set_value(
        "The source lists qualitative analysis as a requirement."
    )
    _widget(app.button, "Save reviewed requirements").click().run()
    assert not app.exception
    assert store.jobs()[0]["review_current"]
    assert store.jobs()[0]["required_skills"] == ["Qualitative analysis"]

    _widget(app.selectbox, "Application stage").set_value("Applied")
    _widget(app.text_area, "Application notes").set_value("Sent writing sample.")
    _widget(app.button, "Save application").click().run()
    assert not app.exception
    assert store.jobs()[0]["status"] == "Applied"
    assert store.jobs()[0]["notes"] == "Sent writing sample."

    _navigate(app, "Recommendations")
    assert "Researcher" not in str(app.dataframe)
    _widget(app.radio, "Recommendation queue").set_value("Eligibility review").run()
    assert _widget(app.selectbox, "Inspect a job").value == store.jobs()[0]["id"]

    _navigate(app, "Job Explorer")
    _widget(app.selectbox, "Listing lifecycle").set_value("Confirmed Closed")
    _widget(app.text_area, "Evidence for this status").set_value(
        "Employer's original listing was marked closed."
    )
    _widget(app.button, "Save listing status").click().run()
    assert not app.exception
    assert store.jobs()[0]["lifecycle"] == "Confirmed Closed"
    _navigate(app, "Research History")
    assert len(app.dataframe) >= 2
    _widget(app.checkbox, "Prepare complete report").check().run()
    assert not app.exception
    assert len(app.get("download_button")) == 2

    _navigate(app, "Search Preferences")
    _widget(app.button, "Create database backup").click().run()
    copies = list((tmp_path / "backups").glob("*.sqlite3"))
    assert len(copies) == 1
    _widget(
        app.checkbox, "Confirm permanent deletion of jobs, CV profiles, applications, settings and history"
    ).check().run()
    _widget(app.button, "Erase workspace").click().run()
    assert not app.exception
    assert not store.jobs()
    assert not store.active_profile()
    assert copies[0].exists()
