"""Match local text to public O*NET job titles for outbound search requests."""

import re
from functools import lru_cache
from importlib.resources import files


@lru_cache(maxsize=1)
def _dictionary():
    index = {}
    for line in files("jobintel").joinpath("reported_titles.txt").read_text(encoding="utf-8").splitlines():
        title, _, alias = line.partition(" (")
        for name in (title, alias.rstrip(")")):
            words = tuple(re.findall(r"\w+", name.casefold()))
            if words and len(name) >= 3:
                index.setdefault(words, name)
    return index


def public_occupations(phrases, limit=8):
    """Return literal dictionary entries, never a substring copied from a private document."""
    dictionary = _dictionary()
    found = []
    for phrase in phrases:
        words = re.findall(r"\w+", str(phrase).casefold())[:100]
        start = 0
        while start < len(words):
            for end in range(min(start + 12, len(words)), start, -1):
                name = dictionary.get(tuple(words[start:end]))
                if name:
                    if name not in found:
                        found.append(name)
                    start = end
                    break
            else:
                start += 1
            if len(found) >= limit:
                return found
    return found
