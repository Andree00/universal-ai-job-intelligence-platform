import json
from contextlib import contextmanager

import httpx
import pytest

from jobintel import guidance, notifications
from jobintel.service import import_jobs
from jobintel.store import Store


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    for key in (
        "ENABLED",
        "MODEL",
        "LIGHT_MODEL",
        "ADVANCED_MODEL",
        "KEY",
        "MONTHLY_USD",
        "RUN_USD",
        "DAILY_REQUESTS",
    ):
        monkeypatch.delenv("JOBINTEL_AI_" + key, raising=False)
    s = Store(tmp_path / "workspace.sqlite3")
    s.save_profile(
        "Hospitality", {"titles": ["Chef"], "skills": ["Food preparation"], "text": "Private whole CV"}
    )
    return s


def configure_ai(monkeypatch):
    for key, val in {
        "ENABLED": "true",
        "ENDPOINT": "https://provider.example/v1/chat/completions",
        "KEY": "fake",
        "MODEL": "test",
        "INPUT_USD_PER_MILLION": "0.1",
        "OUTPUT_USD_PER_MILLION": "0.1",
    }.items():
        monkeypatch.setenv("JOBINTEL_AI_" + key, val)


def mock_provider(monkeypatch, reply, before_reply=None):
    requests = []

    @contextmanager
    def stream(method, url, **kwargs):
        body = kwargs["json"]
        requests.append(body)
        if before_reply:
            before_reply()
        envelope = {
            "choices": [{"message": {"content": json.dumps(reply)}}],
            "usage": {"prompt_tokens": 40, "completion_tokens": 12},
        }
        yield httpx.Response(200, json=envelope, request=httpx.Request(method, url))

    monkeypatch.setattr(httpx, "stream", stream)
    return requests


def test_guidance_off_then_budgeted_cached_and_evidence_only(workspace, monkeypatch):
    calls = mock_provider(monkeypatch, {"pairs": [[0, 0], [6, 200], [-1, 0]]})
    job = {"title": "Cook", "description": "Prepare ingredients.", "source_id": "a"}
    assert "disabled" in guidance.advise(workspace, job)
    assert not calls
    configure_ai(monkeypatch)
    workspace.set_setting("ai_options", {"daily_requests": 1, "advanced_model": "advanced"})
    answer = guidance.advise(workspace, job)
    assert "Food preparation" in answer and "Prepare ingredients." in answer
    assert guidance.advise(workspace, job) == answer and len(calls) == 1 and calls[0]["model"] == "advanced"
    assert "Private whole CV" not in str(calls)
    changed = guidance.advise(workspace, {**job, "description": "A changed listing"})
    assert "budget" in changed and len(calls) == 1
    with workspace.connection() as db:
        row = db.execute("select input_tokens,output_tokens from ai_usage").fetchone()
        assert tuple(row) == (40, 12)


def test_malformed_provider_and_deleted_profile_never_cached(workspace, monkeypatch):
    configure_ai(monkeypatch)
    mock_provider(monkeypatch, ["invalid"])
    with pytest.raises(guidance.GuidanceUnavailable):
        guidance.suggest_terms(workspace)
    profile = workspace.active_profile()
    mock_provider(monkeypatch, {"terms": ["Catering lead"]}, lambda: workspace.delete_profile(profile["id"]))
    with pytest.raises(guidance.GuidanceUnavailable, match="changed"):
        guidance.suggest_terms(workspace)
    with workspace.connection() as db:
        assert db.execute("select count(*) from ai_cache").fetchone()[0] == 0


def test_generated_profile_and_keywords_need_review(workspace, monkeypatch):
    configure_ai(monkeypatch)
    profile = {"text": "Sous chef\nLanguages: French"}
    mock_provider(monkeypatch, {"titles": [0, 90, -1], "skills": ["Invented skill"], "education": [True]})
    draft = guidance.review_draft(workspace, profile)
    assert draft["titles"] == ["Sous chef"] and not draft["skills"] and not draft["education"]
    assert workspace.active_profile()["titles"] == ["Chef"]
    mock_provider(monkeypatch, {"terms": ["Catering chef", "Catering chef", True, "x" * 200]})
    assert guidance.suggest_terms(workspace) == ["Catering chef"]
    assert not workspace.preferences()["keywords"]


def test_concurrent_identical_guidance_has_one_provider_call(workspace, monkeypatch):
    configure_ai(monkeypatch)

    def duplicate_request():
        with pytest.raises(guidance.GuidanceUnavailable, match="already running"):
            guidance.suggest_terms(workspace)

    calls = mock_provider(monkeypatch, {"terms": ["Catering"]}, duplicate_request)
    assert guidance.suggest_terms(workspace) == ["Catering"] and len(calls) == 1


def test_mail_delivers_only_future_public_fields_once(workspace, monkeypatch):
    for key, val in {"HOST": "smtp.example.org", "FROM": "app@example.org", "TO": "me@example.org"}.items():
        monkeypatch.setenv("JOBINTEL_SMTP_" + key, val)
    delivered = []

    class FakeMail:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def send_message(self, msg):
            delivered.append(msg)

    monkeypatch.setattr(notifications.smtplib, "SMTP_SSL", FakeMail)

    def add(slug):
        import_jobs(workspace, f"title,employer,url\n{slug},Kitchen,https://example.org/{slug}\n".encode())

    add("earlier")
    notifications.configure_email(workspace, True)
    notifications.deliver_digest(workspace)
    assert not delivered
    add("latest")
    workspace.save_application(workspace.jobs()[0]["id"], {"notes": "This is private"})
    notifications.deliver_digest(workspace)
    notifications.deliver_digest(workspace)
    assert len(delivered) == 1
    body = delivered[0].get_content()
    assert "latest" in body and "earlier" not in body and "private" not in body
    notifications.configure_email(workspace, False)
    add("later")
    notifications.deliver_digest(workspace)
    assert len(delivered) == 1
