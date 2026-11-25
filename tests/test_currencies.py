from datetime import timedelta
from pathlib import Path

import httpx
from streamlit.testing.v1 import AppTest

from jobintel import currencies
from jobintel.store import Store


def test_currency_refresh_retains_last_known_catalog(monkeypatch):
    published, bundled = currencies._bundled_catalog()
    assert len(bundled) >= 170
    assert bundled["IDR"] == "Rupiah"
    assert bundled["XCG"] == "Caribbean Guilder"
    assert {"USD", "EUR", "IDR"} <= bundled.keys()
    monkeypatch.setattr(currencies, "_online_catalog", None)
    monkeypatch.setattr(currencies, "_next_refresh", 0)
    assert currencies.currency_labels("ZZZ")["ZZZ"] == "ZZZ (saved code)"

    newer = published + timedelta(days=1)
    catalog = newer, {**bundled, "ZZZ": "Example currency"}
    monkeypatch.setattr(currencies, "_download_catalog", lambda: catalog)
    currencies._refresh_catalog()
    assert currencies.is_currency_code("ZZZ")
    assert currencies.currency_labels("USD")["ZZZ"] == "Example currency (ZZZ)"

    def unavailable():
        raise httpx.ConnectError("Offline")

    monkeypatch.setattr(currencies, "_download_catalog", unavailable)
    currencies._refresh_catalog()
    assert currencies.currency_labels("USD")["ZZZ"] == "Example currency (ZZZ)"


def test_currency_codes_are_saved_in_both_forms(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBINTEL_HOME", str(tmp_path))
    monkeypatch.setattr(currencies, "_refresh_in_background", lambda: None)
    monkeypatch.setattr(currencies, "_online_catalog", None)
    store = Store()
    store.save_preferences({**store.preferences(), "currency": "ZZZ"})

    app = AppTest.from_file(Path(__file__).resolve().parents[1] / "app.py").run()
    app.radio(key="workspace_page").set_value("Search Preferences").run()
    currency = app.selectbox(key="target_currency")
    assert currency.value == "ZZZ"
    assert "ZZZ (saved code)" in currency.options
    assert "Rupiah (IDR)" in currency.options
    next(button for button in app.button if button.label == "Save search preferences").click().run()
    assert not app.exception
    assert store.preferences()["currency"] == "ZZZ"

    app.selectbox(key="target_currency").set_value("IDR")
    next(button for button in app.button if button.label == "Save search preferences").click().run()
    assert not app.exception
    assert store.preferences()["currency"] == "IDR"

    app.radio(key="workspace_page").set_value("Salary Intelligence").run()
    reference = app.selectbox(key="reference_currency")
    assert reference.value == "IDR"
    assert "Caribbean Guilder (XCG)" in reference.options
    reference.set_value("XCG")
    for label, value in {
        "Occupation covered by the research": "Researcher",
        "Market location": "Curaçao",
        "Salary research URL": "https://example.org/salary",
    }.items():
        next(widget for widget in app.text_input if widget.label == label).set_value(value)
    for label, amount in {"Published lower amount": 50_000.0, "Published upper amount": 70_000.0}.items():
        next(widget for widget in app.number_input if widget.label == label).set_value(amount)
    next(button for button in app.button if button.label == "Save market reference").click().run()
    assert not app.exception
    assert store.get_setting("benchmarks")[0]["currency"] == "XCG"
