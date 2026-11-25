"""Currency labels from SIX, the ISO 4217 Maintenance Agency."""

import re
from datetime import date
from functools import cache
from importlib.resources import files
from threading import Lock, Thread
from time import monotonic
from xml.etree import ElementTree

import httpx
import pycountry

LIST_ONE = "https://www.six-group.com/dam/download/financial-information/data-center/iso-currrency/lists/list-one.xml"
MAX_XML_BYTES = 128_000
REFRESH_AFTER = 7 * 24 * 60 * 60
RETRY_AFTER = 60 * 60
_refresh_lock = Lock()
_next_refresh = 0.0
_online_catalog: tuple[date, dict[str, str]] | None = None


def parse_list_one(content: bytes) -> tuple[date, dict[str, str]]:
    if len(content) > MAX_XML_BYTES or b"<!DOCTYPE" in content.upper():
        raise ValueError("Unexpected ISO 4217 response.")
    try:
        root = ElementTree.fromstring(content)
        published = date.fromisoformat(root.get("Pblshd", ""))
    except (ElementTree.ParseError, ValueError):
        raise ValueError("Invalid ISO 4217 publication.") from None
    names = {}
    for row in root.findall("./CcyTbl/CcyNtry"):
        code = row.findtext("Ccy", "").strip()
        name = row.findtext("CcyNm", "").strip()
        if re.fullmatch(r"[A-Z]{3}", code) and name:
            names.setdefault(code, name)
    if root.tag != "ISO_4217" or not {"USD", "EUR"}.issubset(names):
        raise ValueError("The ISO 4217 publication has no usable currency list.")
    return published, names


@cache
def _bundled_catalog():
    return parse_list_one(files("jobintel").joinpath("iso_4217_list_one.xml").read_bytes())


def _download_catalog():
    with httpx.stream("GET", LIST_ONE, timeout=3) as response:
        response.raise_for_status()
        content = bytearray()
        for chunk in response.iter_bytes():
            content.extend(chunk)
            if len(content) > MAX_XML_BYTES:
                raise ValueError("The ISO 4217 publication exceeded the size limit.")
    return parse_list_one(bytes(content))


def _refresh_catalog():
    global _next_refresh, _online_catalog
    try:
        catalog = _download_catalog()
        published, _ = _online_catalog or _bundled_catalog()
        if catalog[0] < published:
            raise ValueError("The ISO 4217 publication predates the cached list.")
    except (httpx.HTTPError, ValueError):
        delay = RETRY_AFTER
    else:
        _online_catalog = catalog
        delay = REFRESH_AFTER
    with _refresh_lock:
        _next_refresh = monotonic() + delay


def _refresh_in_background():
    global _next_refresh
    with _refresh_lock:
        if monotonic() >= _next_refresh:
            _next_refresh = float("inf")
            Thread(target=_refresh_catalog, daemon=True).start()


def is_currency_code(code: str) -> bool:
    return bool(
        (_online_catalog and code in _online_catalog[1])
        or code in _bundled_catalog()[1]
        or pycountry.currencies.get(alpha_3=code)
    )


def currency_labels(saved_code: str) -> dict[str, str]:
    """Keep saved codes selectable even after the official catalog changes."""
    _, names = _online_catalog or _bundled_catalog()
    labels = {code: f"{name} ({code})" for code, name in names.items()}
    if saved_code not in labels:
        legacy = pycountry.currencies.get(alpha_3=saved_code)
        labels[saved_code] = f"{legacy.name} ({saved_code})" if legacy else f"{saved_code} (saved code)"
    return dict(sorted(labels.items(), key=lambda item: item[1].casefold()))


def currency_selectbox(container, label: str, saved_code: str, *, key: str) -> str:
    import streamlit as st

    _refresh_in_background()
    labels_key = f"{key}_labels"
    if key not in st.session_state:
        # Keep labels stable from the first render through form submission.
        st.session_state[labels_key] = currency_labels(saved_code)
    labels = st.session_state[labels_key]
    codes = list(labels)
    index = codes.index(saved_code) if saved_code in labels else 0
    return container.selectbox(label, codes, index=index, format_func=labels.get, key=key)
