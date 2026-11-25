"""Cache dated ECB reference rates locally for indicative compensation comparisons."""

import math
import re
from datetime import UTC, date, datetime, timedelta
from xml.etree import ElementTree

import httpx

from .store import now

ECB = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml"


def parse_rates(content):
    if len(content) > 128_000 or b"<!DOCTYPE" in content.upper():
        raise ValueError("Unexpected exchange-rate response.")
    try:
        root = ElementTree.fromstring(content)
        day = next(n for n in root.iter() if "time" in n.attrib)
        published = date.fromisoformat(day.attrib["time"])
        rates = {"EUR": 1.0}
        for node in day:
            code = node.get("currency", "")
            rate = float(node.get("rate", "0"))
            if re.fullmatch("[A-Z]{3}", code) and math.isfinite(rate) and rate > 0:
                rates[code] = rate
        if len(rates) < 2:
            raise ValueError
    except (ValueError, StopIteration, ElementTree.ParseError):
        raise ValueError("ECB returned no usable dated rates.") from None
    return {
        "_fx_rates": {
            f"{base}:{target}": value / rates[base] for base in rates for target, value in rates.items()
        },
        "_fx_as_of": published.isoformat(),
        "_fx_source": "European Central Bank",
        "_fx_confidence": "Indicative reference rate",
        "_fx_checked": now(),
    }


def refresh_rates(store):
    cached = store.get_setting("fx", {})
    stamp = cached.get("_fx_checked")
    if stamp and datetime.now(UTC) - datetime.fromisoformat(stamp) < timedelta(hours=4):
        return cached
    try:
        with httpx.stream("GET", ECB, timeout=12) as response:
            response.raise_for_status()
            data = bytearray()
            for chunk in response.iter_bytes():
                data.extend(chunk)
                if len(data) > 128_000:
                    raise ValueError("Exchange-rate feed exceeded the size limit.")
        rates = parse_rates(bytes(data))
    except httpx.HTTPError:
        raise ValueError("The ECB feed is unavailable. Previously saved rates are still available.") from None
    store.set_setting("fx", rates)
    return rates
