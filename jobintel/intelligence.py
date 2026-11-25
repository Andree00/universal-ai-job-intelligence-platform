"""Deterministic search, compensation, and evidence-based suitability assessment."""

import math
import re
import unicodedata
from datetime import UTC, date, datetime
from functools import lru_cache
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import pycountry

from .currencies import is_currency_code
from .cv import cv_search_terms

DEFAULT_WEIGHTS = {
    "skills": 30,
    "experience": 25,
    "transferable": 15,
    "compensation": 15,
    "eligibility": 10,
    "progression": 5,
}
PER_YEAR = {
    "annual": 1,
    "annually": 1,
    "yearly": 1,
    "year": 1,
    "monthly": 12,
    "month": 12,
    "hourly": 2080,
    "hour": 2080,
}


def _items(record, key):
    value = record.get(key) or []
    if isinstance(value, str):
        value = [value]
    return (
        [s.strip() for s in value if isinstance(s, str) and s.strip()]
        if isinstance(value, (tuple, list))
        else []
    )


def _norm(text):
    return " ".join(unicodedata.normalize("NFKC", str(text or "")).casefold().split())


def _unique(terms):
    seen = set()
    result = []
    for term in terms:
        key = _norm(term)
        if key and key not in seen:
            seen.add(key)
            result.append(term)
    return result


@lru_cache(maxsize=2048)
def _pattern(term):
    return re.compile(r"(?<![\w+#])" + re.escape(term) + r"(?![\w+#])")


def _mentions(normalized_text, term):
    return bool(term and _pattern(_norm(term)).search(normalized_text))


def _any(text, terms):
    return any(_mentions(text, term) for term in terms)


def _affirmed(terms, requirement):
    """Avoid treating an explicitly negated line as supporting experience."""
    negation = r"\b(?:no|not|never|lack|lacks|lacking|without)\b"
    return any(_mentions(_norm(line), requirement) and not re.search(negation, _norm(line)) for line in terms)


def _number(value):
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return result if math.isfinite(result) and result >= 0 else None


def generate_queries(profile: dict, prefs: dict) -> list[str]:
    """Keep explicit targets first and use CV evidence when expansion is enabled."""
    requested = _items(prefs, "keywords") + _items(prefs, "target_titles")
    terms = requested.copy()
    if prefs.get("expand_queries", True):
        roles = _items(profile, "titles")[:8] + _items(profile, "target_titles")[:8]
        specialties = _items(profile, "specializations")[:8]
        skills = _items(profile, "skills")[:8] + _items(profile, "transferable_skills")[:8]
        text = profile.get("text")
        if not (requested or roles) and isinstance(text, str):
            prose_roles, prose_skills = cv_search_terms(text)
            roles = _unique(prose_roles)[:8]
            if not skills:
                skills = _unique(prose_skills)[:8]
        terms += roles + specialties + skills
    excluded = _items(prefs, "excluded_keywords")
    return [s for s in _unique(terms) if not _any(_norm(s), excluded)]


def _target_result(low, high, target):
    """Return a label and credit for a guaranteed, possible, or unknown lower target."""
    if low is not None and (low >= target or math.isclose(low, target, rel_tol=1e-15)):
        return "Meets minimum", 1.0
    if high is None:
        return "Unknown", 0.0
    if high >= target or math.isclose(high, target, rel_tol=1e-15):
        return "Can meet minimum", 0.5
    return "Below minimum", 0.0


def salary_details(prefs: dict, job: dict) -> dict:
    """Normalize only comparable published amounts, retaining inputs and FX provenance."""
    currency = str(job.get("currency") or "").strip().upper()
    target = str(prefs.get("currency") or currency).strip().upper()
    period = _norm(job.get("period"))
    target_period = _norm(prefs.get("period") or "annual")
    low, high = (_number(job.get(k)) for k in ("salary_min", "salary_max"))
    threshold = _number(prefs.get("min_salary"))
    source, confidence = "Unspecified source", "Unspecified"
    if job.get("verification") == "Public ATS" and (low is not None or high is not None):
        source, confidence = "Employer-advertised", "Published on employer board"
    elif job.get("source") == "Manual" and (low is not None or high is not None):
        source, confidence = "User-supplied", "Unverified"
    if job.get("salary_source") and _norm(job["salary_source"]) != _norm(source):
        source, confidence = job["salary_source"], "Unspecified"
    confidence = job.get("salary_confidence") or confidence
    detail = {
        "original_min": job.get("salary_min"),
        "original_max": job.get("salary_max"),
        "original_currency": currency,
        "original_period": period,
        "salary_basis": job.get("salary_basis") or "Unspecified",
        "pay_relationship": job.get("pay_relationship") or "Unspecified",
        "currency": target,
        "source": source,
        "confidence": confidence,
        "status": "Unknown",
        "fx_source": "",
        "annual_min": None,
        "annual_max": None,
        "alignment": 0.0,
    }
    if low is None and high is None:
        detail["label"] = "Undisclosed salary"
        return detail
    amount = (
        f"{low:g}–{high:g}"
        if low is not None and high is not None and low != high
        else f"{low:g}"
        if low == high
        else f"from {low:g}"
        if low is not None
        else f"up to {high:g}"
    )
    label = f"{currency or 'Currency unknown'} {amount} / {period or 'period unknown'}"
    for key in ("salary_basis", "pay_relationship"):
        if job.get(key):
            label += f" · {job[key]}"
    detail["label"] = label
    if (
        (low is not None and high is not None and high < low)
        or period not in PER_YEAR
        or not is_currency_code(currency)
    ):
        detail["label"] += " · Incomparable range, currency or period"
        return detail
    factor = PER_YEAR[period]
    if period in {"hour", "hourly"} or target_period in {"hour", "hourly"}:
        detail["label"] += " · Annual equivalent assumes 2,080 hours/year"
    if currency != target:
        rates = prefs.get("_fx_rates") or {}
        rate = _number(rates.get(f"{currency}:{target}"))
        if not rate:
            detail["label"] += f" · No {currency}/{target} exchange rate"
            return detail
        detail["fx_source"] = prefs.get("_fx_source") or "Configured rate (source unspecified)"
        detail["fx_as_of"] = prefs.get("_fx_as_of") or ""
        detail["fx_rate"] = rate
        detail["fx_confidence"] = prefs.get("_fx_confidence") or "Rate supplied by configured source"
        factor *= rate
        detail["label"] += (
            f" · {target} conversion at {rate:g} ({detail['fx_source']} {detail['fx_as_of']})".replace(
                " )", ")"
            )
        )
    low = low * factor if low is not None else None
    high = high * factor if high is not None else None
    detail.update(annual_min=low, annual_max=high)
    if any(value is not None and not math.isfinite(value) for value in (low, high)):
        detail.update(annual_min=None, annual_max=None)
        detail["label"] += " · Amount exceeds the comparison range"
        return detail
    if "benchmark" in _norm(source) or "estimate" in _norm(source):
        detail["label"] += " · " + source + " (advertised pay unconfirmed)"
        return detail
    for key, field in (
        ("salary_basis", "gross/net basis"),
        ("pay_relationship", "employee/contractor basis"),
    ):
        wanted = _norm(prefs.get(key))
        if wanted and wanted != _norm(job.get(key)):
            detail["label"] += f" · Cannot compare {wanted} target with advertised {field} ({detail[key]})"
            return detail
    band = [_number(prefs.get(key)) for key in ("preferred_salary_min", "preferred_salary_max")]
    targets = list(dict.fromkeys(value for value in band if value))
    if not threshold and not targets:
        detail["status"] = "Disclosed"
        return detail
    if target_period not in PER_YEAR or not prefs.get("currency"):
        detail["label"] += " · Target salary currency or period is unspecified"
        return detail
    annual = PER_YEAR[target_period]
    if threshold:
        detail["status"], detail["alignment"] = _target_result(low, high, threshold * annual)
        detail["label"] += " · " + detail["status"]
    else:
        detail["status"] = "Disclosed"
    if targets:
        labels = {
            "Meets minimum": "reaches",
            "Can meet minimum": "may reach",
            "Below minimum": "falls below",
            "Unknown": "unconfirmed against",
        }
        band_scores = []
        for goal in targets:
            status, credit = _target_result(low, high, goal * annual)
            band_scores.append(credit)
            detail["label"] += f" · {labels[status].capitalize()} preferred {target} {goal:g}/{target_period}"
        detail["preferred_alignment"] = sum(band_scores) / len(band_scores)
        if not threshold:
            detail["alignment"] = detail["preferred_alignment"]
        elif detail["status"] in {"Meets minimum", "Can meet minimum"}:
            detail["alignment"] = (detail["alignment"] + detail["preferred_alignment"]) / 2
    return detail


def matches_search(prefs: dict, job: dict) -> bool:
    """Apply user filters. OR within each inclusion field, AND across fields."""
    employer = _norm(job.get("employer"))
    search_text = _norm(
        " ".join(
            [
                str(job.get(k) or "")
                for k in ("title", "description", "industry", "occupation", "specialization")
            ]
            + _items(job, "required_skills")
            + _items(job, "preferred_skills")
        )
    )
    if _any(search_text, _items(prefs, "excluded_keywords")) or _any(
        employer, _items(prefs, "excluded_employers")
    ):
        return False
    # An explicitly empty generated set cannot turn an excluded keyword into an all-jobs query.
    requested = _items(prefs, "keywords") + _items(prefs, "target_titles")
    queries = _items(prefs, "queries") if "queries" in prefs else requested
    if queries or requested:
        allowed = {_norm(term) for term in queries}
        explicit = {_norm(term) for term in requested}
        direct = [term for term in requested if _norm(term) in allowed]
        if not _any(search_text, direct):
            expanded = [term for term in queries if _norm(term) not in explicit]
            role_fields = ["title"] if requested else ["title", "occupation", "specialization"]
            role_evidence = _norm(
                " ".join(
                    [*(str(job.get(field) or "") for field in role_fields), *_items(job, "required_skills")]
                )
            )
            evidence = [term for term in expanded if _mentions(search_text, term)]
            phrase_match = not requested and any(len(term.split()) > 1 for term in evidence)
            if not (_any(role_evidence, expanded) or len(evidence) >= 2 or phrase_match):
                return False
    for key, field in (
        ("employers", employer),
        (
            "locations",
            _norm(" ".join(str(job.get(k) or "") for k in ("location", "city", "region", "country"))),
        ),
        ("industries", _norm(job.get("industry"))),
        ("occupations", _norm(job.get("occupation"))),
        ("specializations", _norm(job.get("specialization"))),
        ("seniorities", _norm(job.get("seniority"))),
        ("employment_types", _norm(job.get("employment_type"))),
        ("timezones", _norm(job.get("timezone"))),
    ):
        terms = _items(prefs, key)
        if terms and not _any(field, terms):
            return False
    desired = {_norm(value) for value in _items(prefs, "arrangements")}
    if (
        desired
        and not desired.intersection({"any", "any arrangement"})
        and _norm(job.get("arrangement")) not in desired
    ):
        return False
    qualifications = _norm(
        " ".join(
            [
                search_text,
                *_items(job, "required_experience"),
                *_items(job, "required_education"),
                *_items(job, "mandatory_credentials"),
            ]
        )
    )
    if any(not _mentions(qualifications, term) for term in _items(prefs, "required_terms")):
        return False
    if prefs.get("requires_sponsorship") is True and job.get("visa_sponsorship") is False:
        return False
    days = _number(prefs.get("posted_within_days"))
    if days or prefs.get("open_deadline_only"):
        try:
            zone = ZoneInfo(prefs.get("timezone") or "UTC")
        except (ZoneInfoNotFoundError, ValueError, TypeError):
            zone = UTC
        instant = datetime.now(zone)
        today = instant.date()
        posted = _listing_date(job.get("posted_at"), zone)
        if days and (posted is None or not 0 <= (today - posted).days <= days):
            return False
        if prefs.get("open_deadline_only") and not _deadline_open(job, instant):
            return False
    salary = salary_details(prefs, job)
    return salary["status"] != "Below minimum" and (
        salary["status"] != "Unknown" or prefs.get("include_unknown_salary", True)
    )


def _listing_date(value, zone):
    if not isinstance(value, str) or not value:
        return None
    try:
        if len(value) == 10:
            return date.fromisoformat(value)
        parsed = datetime.fromisoformat(value)
        return parsed.astimezone(zone).date() if parsed.tzinfo else parsed.date()
    except (ValueError, OverflowError):
        return None


def _deadline_open(job, instant):
    value = job.get("deadline")
    if not isinstance(value, str) or not value.strip():
        return False
    try:
        zone = ZoneInfo(job["timezone"]) if job.get("timezone") else instant.tzinfo
        if len(value) == 10:
            return date.fromisoformat(value) >= instant.astimezone(zone).date()
        stamp = datetime.fromisoformat(value)
        if stamp.tzinfo is None and not job.get("timezone"):
            # A precise expiration time needs the source's timezone.
            return False
        return (stamp if stamp.tzinfo else stamp.replace(tzinfo=zone)) >= instant
    except (ValueError, OverflowError, ZoneInfoNotFoundError):
        return False


COUNTRY_ALIASES = {
    "uk": "GB",
    "u.k.": "GB",
    "u.s.": "US",
    "u.s.a.": "US",
    "south korea": "KR",
    "north korea": "KP",
    "russia": "RU",
    "vietnam": "VN",
}

# Descriptive prose can disclose more restrictions than the normalized fields.
# These signals route ambiguous language to source review and never award eligibility.
RESTRICTION_SIGNALS = (
    (
        "eligible_countries",
        r"\b(?:must (?:currently )?(?:live|reside|be (?:based|located)) in|only (?:hire|hiring|available) (?:candidates )?(?:in|from)|residency (?:is )?required|residents? only)\b",
        "residency",
    ),
    (
        "required_work_authorizations",
        r"\b(?:right to work|work (?:authori[sz]ation|permit)|legally (?:authori[sz]ed|eligible) to work|authori[sz]ed to work)\b",
        "work authorization",
    ),
    (
        "mandatory_credentials",
        r"\b(?:licen[cs](?:e|ed|ure)|certification|registration|board.certified)\b",
        "professional credentials",
    ),
    (
        "required_education",
        r"\b(?:bachelor.s degree|master.s degree|degree (?:is )?required|must (?:hold|have|possess) (?:an? )?(?:degree|diploma))\b",
        "education",
    ),
    (
        "visa_sponsorship",
        r"\b(?:visa sponsorship|sponsor(?:ship)? (?:a |an )?(?:work visa|work permit|visas?))\b",
        "sponsorship",
    ),
    (
        "relocation_required",
        r"\b(?:relocation (?:is )?required|must (?:be willing to )?relocate)\b",
        "relocation",
    ),
)


def _prose_gaps(job):
    text = job.get("description") or ""
    gaps = []
    for field, pattern, label in RESTRICTION_SIGNALS:
        if job.get(field) or job.get(field) is False:
            continue
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            start = max(text.rfind("\n", 0, match.start()) + 1, match.start() - 40)
            quote = " ".join(text[start : match.end() + 70].split())
            gaps.append(f"Check source wording about {label}: “{quote}”.")
    if not _items(job, "mandatory_credentials") and not any(
        "professional credentials" in item for item in gaps
    ):
        formal_role = r"\b(?:registered nurse|licensed practical nurse|nurse practitioner|physician|surgeon|attorney|solicitor|pharmacist|dentist|licensed professional engineer)\b"
        if re.search(formal_role, _norm(job.get("title"))):
            gaps.append("Check the licensing rules for this role and jurisdiction against the source.")
    return gaps


@lru_cache(maxsize=1024)
def _country(text):
    value = _norm(text)
    if not value:
        return None
    try:
        return pycountry.countries.lookup(COUNTRY_ALIASES.get(value, value)).alpha_2
    except LookupError:
        return None


def _eligibility(profile, prefs, job, missing_skills, missing_experience):
    confirmed, unknown, conflicts = [], [], []
    locations = _items(job, "eligible_countries")
    if locations:
        codes = [_country(place) for place in locations]
        residence = _country(prefs.get("residence"))
        if any(_norm(place) in {"worldwide", "global", "any country"} for place in locations):
            confirmed.append("The listing explicitly permits worldwide residence.")
        elif residence and residence in codes:
            confirmed.append(f"Residence matches the listing ({residence}).")
        elif (
            residence
            and all(codes)
            and job.get("relocation_required") is True
            and prefs.get("willing_to_relocate") is True
        ):
            unknown.append("Verify eligibility after relocation to " + " or ".join(locations) + ".")
        elif residence and all(codes):
            conflicts.append(
                f"Residence ({residence}) falls outside the eligible countries: {', '.join(locations)}."
            )
        else:
            unknown.append("Confirm residence against the listed locations: " + ", ".join(locations) + ".")
    elif _norm(job.get("arrangement")) == "remote":
        unknown.append("The remote listing does not specify permitted countries of residence.")
    required_auth = _items(job, "required_work_authorizations")
    if required_auth:
        wanted = [_country(item) for item in required_auth]
        held = [_country(item) for item in _items(prefs, "work_authorizations")]
        if set(filter(None, held)).intersection(wanted):
            confirmed.append("Declared work authorization matches a listed country.")
        elif prefs.get("work_authorizations_complete") and all(wanted) and all(held):
            conflicts.append("Declared work authorizations exclude the required jurisdiction.")
        else:
            unknown.append("Verify work authorization in " + " or ".join(required_auth) + ".")
    if prefs.get("requires_sponsorship") is True:
        if job.get("visa_sponsorship") is False:
            conflicts.append("Candidate requires sponsorship and the listing explicitly excludes it.")
        elif job.get("visa_sponsorship") is True:
            confirmed.append("Listing offers sponsorship. Confirm the candidate's individual terms.")
        else:
            unknown.append("Confirm sponsorship availability for this vacancy.")
    gate_sets = (
        ("mandatory_credentials", "credentials", "unavailable_credentials", "credential"),
        ("mandatory_qualifications", "education", "unavailable_qualifications", "qualification"),
        ("required_education", "education", "unavailable_qualifications", "education"),
    )
    for requirements, evidence, negative, label in gate_sets:
        available = {_norm(s) for s in _items(profile, evidence)}
        absent = {_norm(s) for s in _items(profile, negative)}
        for requirement in _items(job, requirements):
            if _norm(requirement) in absent:
                conflicts.append(f"Declared missing mandatory {label}: {requirement}.")
            elif _norm(requirement) in available:
                confirmed.append(f"Profile lists required {label}: {requirement}.")
            else:
                unknown.append(f"Verify mandatory {label}: {requirement}.")
    if job.get("relocation_required") is True:
        if prefs.get("willing_to_relocate") is False:
            conflicts.append("The listing requires relocation, which the candidate declined.")
        elif prefs.get("willing_to_relocate") is True:
            confirmed.append("Candidate accepts the listing's relocation requirement.")
        else:
            unknown.append("Confirm willingness to relocate.")
    if _norm(job.get("arrangement")) in {"hybrid", "onsite", "on-site"}:
        location = _norm(job.get("location"))
        if _any(location, _items(prefs, "cannot_attend_locations")):
            conflicts.append("Candidate cannot attend the listed office location.")
        elif _any(location, _items(prefs, "can_attend_locations")):
            confirmed.append("Candidate confirmed attendance at the listed office location.")
        else:
            unknown.append("Confirm attendance at the listed office location.")
    for restriction in _items(job, "other_restrictions"):
        unknown.append("Review source restriction: " + restriction)
    if missing_skills:
        unknown.append("Confirm evidence for listed required skills: " + ", ".join(missing_skills) + ".")
    if missing_experience:
        unknown.append("Confirm required experience: " + ", ".join(missing_experience) + ".")
    unknown.extend(_prose_gaps(job))
    if conflicts:
        status = "Not Eligible"
    elif unknown or not confirmed:
        status = "Eligibility Unknown"
    elif job.get("eligibility_complete") is True and (
        locations or _norm(job.get("arrangement")) in {"hybrid", "onsite", "on-site"}
    ):
        status = "Verified Eligible"
    else:
        status = "Potentially Eligible"
    return status, confirmed, conflicts + unknown


def _weights(prefs):
    custom = prefs.get("weights") or {}
    weights = {
        key: _number(custom.get(key)) if key in custom else value for key, value in DEFAULT_WEIGHTS.items()
    }
    if (
        any(value is None for value in weights.values())
        or not sum(weights.values())
        or not math.isfinite(sum(weights.values()))
    ):
        return DEFAULT_WEIGHTS
    return weights


def assess(profile: dict, prefs: dict, job: dict) -> dict:
    """Score documented evidence and decide application priority after hard gates."""
    job_text = _norm(" ".join(str(job.get(k) or "") for k in ("title", "description")))
    title = _norm(job.get("title"))
    required = _unique(_items(job, "required_skills"))
    skills = _unique(_items(profile, "skills") + _items(profile, "tools"))
    skill_set = {_norm(item) for item in skills}
    if required:
        matched = [item for item in required if _norm(item) in skill_set]
        missing = [item for item in required if _norm(item) not in skill_set]
        skill_value = len(matched) / len(required)
        skill_reason = (
            f"{len(matched)} of {len(required)} listed required skills have matching profile evidence."
        )
    else:
        matched = [item for item in skills if _mentions(job_text, item)]
        missing = []
        skill_value = min(0.6, 0.2 * len(matched))
        skill_reason = (
            "The listing has no structured required skills. Exact skill mentions receive partial credit."
        )
    titles = _items(profile, "titles")
    same_title = [candidate for candidate in titles if _norm(candidate) == title]
    related_title = [candidate for candidate in titles if _mentions(title, candidate)]
    exp_reqs = _items(job, "required_experience")
    exp_hits = [item for item in exp_reqs if _affirmed(_items(profile, "experience"), item)]
    if exp_reqs:
        experience_value = len(exp_hits) / len(exp_reqs)
    else:
        experience_value = 1.0 if same_title else 0.5 if related_title else 0.0
    transfers = _items(profile, "transferable_skills")
    explicitly_listed = {_norm(s) for s in required + _items(job, "preferred_skills")}
    transfer_hits = [s for s in transfers if _norm(s) in explicitly_listed or _mentions(job_text, s)]
    # Extra capabilities outside the posting should never lower an existing match.
    transfer_value = 1.0 if transfer_hits else 0.0
    target = _items(prefs, "target_titles") + _items(profile, "target_titles")
    progression = any(_norm(t) == title for t in target)
    salary = salary_details(prefs, job)
    eligibility, evidence, gaps = _eligibility(
        profile, prefs, job, missing, [s for s in exp_reqs if s not in exp_hits]
    )
    components = {
        "skills": skill_value,
        "experience": experience_value,
        "transferable": transfer_value,
        "compensation": salary["alignment"],
        "eligibility": {"Verified Eligible": 1, "Potentially Eligible": 0.5}.get(eligibility, 0),
        "progression": int(progression),
    }
    weights = _weights(prefs)
    score = round(100 * (sum(weights[key] * val for key, val in components.items()) / sum(weights.values())))
    category = (
        "Excellent Match"
        if score >= 90
        else "Strong Match"
        if score >= 75
        else "Potential / Stretch Match"
        if score >= 60
        else "Low Match"
    )
    if eligibility == "Not Eligible" or salary["status"] == "Below minimum":
        priority = "Do not prioritize"
    elif eligibility in {"Eligibility Unknown", "Potentially Eligible"}:
        priority = "Review eligibility"
    elif salary["status"] == "Unknown" and (prefs.get("salary_basis") or prefs.get("pay_relationship")):
        priority = "Review compensation"
    else:
        priority = "Apply first" if score >= 75 else "Consider" if score >= 60 else "Low priority"
    reasons = [skill_reason]
    if salary["status"] == "Below minimum":
        reasons.append("The advertised upper amount is below the minimum salary.")
    for pref_key, job_key, label in (
        ("preferred_benefits", "benefits", "benefits"),
        ("preferred_working_hours", "working_hours", "working hours"),
    ):
        terms = _items(prefs, pref_key)
        if terms:
            statements = _items(job, job_key)
            positive = _unique(
                [line for line in statements if any(_affirmed([line], term) for term in terms)]
            )
            unknown = [term for term in terms if not _affirmed(statements, term)]
            if positive:
                reasons.append(f"Listing evidence for preferred {label}: " + " | ".join(positive) + ".")
            if unknown:
                reasons.append(f"Preferred {label} to confirm: " + ", ".join(unknown) + ".")
    if exp_reqs:
        reasons.append(
            f"{len(exp_hits)} of {len(exp_reqs)} explicit experience requirements appear in reviewed work history."
        )
    elif same_title or related_title:
        reasons.append("Reviewed role evidence: " + ", ".join(same_title or related_title) + ".")
    else:
        reasons.append("No explicit role or experience match found.")
    if transfer_hits:
        reasons.append("Transferable competencies in the listing: " + ", ".join(transfer_hits) + ".")
    developing = {_norm(item) for item in _items(profile, "learning")}
    learning = [s for s in missing if _norm(s) in developing]
    if learning:
        reasons.append("Candidate is developing these required skills: " + ", ".join(learning) + ".")
    if progression:
        reasons.append("The vacancy matches a stated career target.")
    reasons.extend(evidence)
    if not evidence and not gaps:
        gaps.append("Source eligibility evidence is unavailable.")
    if eligibility == "Potentially Eligible":
        gaps.append("Confirm that the source covers all mandatory eligibility conditions.")
    return {
        "score": score,
        "category": category,
        "eligibility": eligibility,
        "priority": priority,
        "matched": _unique(matched + same_title + exp_hits),
        "missing": missing,
        "gaps": gaps,
        "transferable": transfer_hits,
        "learning": learning,
        "reasons": reasons,
        "compensation": salary["label"],
        "salary_detail": salary,
        "components": components,
        "weights": dict(weights),
    }
