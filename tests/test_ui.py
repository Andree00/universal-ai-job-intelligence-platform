from pathlib import Path

from streamlit.testing.v1 import AppTest

from jobintel import getonboard, himalayas, public_feeds, sources
from jobintel.store import Store

APP = Path(__file__).resolve().parents[1] / "app.py"


def _widget(elements, label):
    return next(element for element in elements if element.label == label)


def _navigate(app, page):
    app.radio(key="workspace_page").set_value(page).run()
    assert not app.exception


def test_workspace_renders_on_clean_start(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBINTEL_HOME", str(tmp_path))
    monkeypatch.setattr(public_feeds, "collect_public", lambda *_: [])
    monkeypatch.setattr(himalayas, "collect", lambda *_: [])
    monkeypatch.setattr(getonboard, "collect", lambda *_: [])
    app = AppTest.from_file(APP).run()
    assert app.metric[0].value == "0"
    assert len(app.radio(key="workspace_page").options) == 10
    _widget(app.button, "Run research now").click().run()
    assert not app.error and Store().runs()[0]["status"] == "Completed"
    _widget(app.button, "Manage CV profile").click().run()
    assert app.radio(key="workspace_page").value == "CV Profile"
    for page in app.radio(key="workspace_page").options:
        _navigate(app, page)


def test_research_workspace_tracks_and_reviews_listings(tmp_path, monkeypatch):
    monkeypatch.setattr(public_feeds, "collect_public", lambda *_: [])
    monkeypatch.setattr(himalayas, "collect", lambda *_: [])
    monkeypatch.setattr(getonboard, "collect", lambda *_: [])
    monkeypatch.setenv("JOBINTEL_HOME", str(tmp_path))
    store = Store()
    app = AppTest.from_file(APP).run()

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
