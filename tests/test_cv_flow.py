from pathlib import Path

from streamlit.testing.v1 import AppTest

from jobintel import himalayas, public_feeds, sources
from jobintel.cv import extract_profile
from jobintel.intelligence import generate_queries, matches_search
from jobintel.store import Store

APP = Path(__file__).resolve().parents[1] / "app.py"


def _widget(elements, label):
    return next(element for element in elements if element.label == label)


def test_unstructured_paste_can_save_and_run_without_manual_fields(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBINTEL_HOME", str(tmp_path))
    store = Store()
    text = (
        "For several years I worked as a Dance Notation Archivist. I specialize in choreography cataloging."
    )
    app = AppTest.from_file(APP).run()
    app.radio(key="workspace_page").set_value("CV Profile").run()

    _widget(app.text_area, "Or paste CV text").set_value(text)
    _widget(app.button, "Save CV").click().run()
    active = store.active_profile()
    assert not app.exception
    assert active["name"] == "Pasted CV"
    assert active["text"] == text
    assert active["titles"] == active["skills"] == []
    assert "Saved a new active CV profile." in [notice.value for notice in app.success]

    jobs = [
        sources.manual_listing(title, "Example", f"https://example.org/jobs/{slug}")
        for slug, title in [
            ("relevant", "Dance Notation Archivist"),
            ("unrelated", "Accountant"),
        ]
    ]
    monkeypatch.setattr(public_feeds, "collect_public", lambda source, _: jobs if source == "Jobicy" else [])
    monkeypatch.setattr(himalayas, "collect", lambda *_: [])
    _widget(app.button, "Run research now").click().run()
    assert not app.exception
    assert store.runs()[0]["matched"] == 1
    assert [job["title"] for job in store.jobs()] == ["Dance Notation Archivist"]
    assert store.preferences()["boards"] == []
    assert store.preferences()["keywords"] == []


def test_extract_and_save_editor_with_blank_name_and_optional_fields(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBINTEL_HOME", str(tmp_path))
    store = Store()
    app = AppTest.from_file(APP).run()
    app.radio(key="workspace_page").set_value("CV Profile").run()

    text = "This is a plain CV without recognized headings."
    _widget(app.text_area, "Or paste CV text").set_value(text)
    _widget(app.button, "Extract profile").click().run()
    assert not store.active_profile()
    _widget(app.text_input, "Profile name").set_value("")
    _widget(app.button, "Save profile").click().run()
    assert not app.exception
    active = store.active_profile()
    assert active["name"] == "Pasted CV"
    assert active["text"] == text

    _widget(app.text_area, "Or paste CV text").set_value("Binary\x00text")
    _widget(app.button, "Save CV").click().run()
    assert not app.exception
    assert any("CV could not be read" in notice.value for notice in app.error)
    assert store.active_profile() == active


def test_raw_cv_queries_use_literal_positive_professional_phrases():
    profile = extract_profile(
        "Mary Example\nmary@example.org\nPhone 123 456 7890\n"
        "Marine Habitat Mapper with 8 years of experience in reef surveys and bathymetric mapping.\n"
        "I am not a marine ecologist. I am a prospective oceanographer.\n"
        "I have experience with no diving credentials."
    )
    queries = generate_queries(profile, {})
    assert queries == ["Marine Habitat Mapper", "reef surveys", "bathymetric mapping"]
    assert not profile["titles"] and not profile["skills"] and not profile["credentials"]
    assert generate_queries(profile, {"excluded_keywords": ["surveys"]}) == [
        "Marine Habitat Mapper",
        "bathymetric mapping",
    ]
    assert generate_queries(profile, {"expand_queries": False}) == []
    assert generate_queries(profile, {"keywords": ["Fisheries Researcher"]}) == ["Fisheries Researcher"]

    job = {"title": "Conservation Specialist", "description": "Uses bathymetric mapping."}
    assert matches_search({"queries": queries}, job)
    assert not matches_search({"keywords": ["Geologist"], "queries": ["Geologist", *queries]}, job)


def test_heading_free_role_line_can_drive_search():
    assert generate_queries(extract_profile("Jane Baker\njane@example.org"), {}) == []
    profile = extract_profile(
        "Jane Example\nexample@example.org\nArt Director | Example Studio | 2019–2025\n"
        "I am not a museum curator."
    )
    assert generate_queries(profile, {}) == ["Art Director"]
