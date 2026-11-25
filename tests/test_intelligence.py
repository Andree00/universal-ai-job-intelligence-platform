from datetime import UTC, datetime, timedelta
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from docx import Document
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from jobintel.cv import MAX_BYTES, extract_profile, parse_cv
from jobintel.intelligence import DEFAULT_WEIGHTS, assess, generate_queries, matches_search, salary_details


def test_reviewable_universal_profile():
    text = (
        "Experience\nRole | Employer | Dates\nWard coordinator | Care center | 2020–2023\n"
        "Credentials: Registration AB-12\nSkills: Scheduling, Triage\n"
        "Research focus:\nPatient handovers\nEducation: Diploma in nursing"
    )
    profile = parse_cv("Résumé.TXT", text.encode("utf-16"))
    assert profile["titles"] == ["Ward coordinator"]
    assert profile["skills"] == ["Scheduling", "Triage"]
    assert profile["credentials"] == ["Registration AB-12"]
    assert profile["education"] == ["Diploma in nursing"]
    assert profile["sections"]["Research focus"] == ["Patient handovers"]
    assert text == profile["text"]
    assert not extract_profile("I intend to train as a surgeon.")["credentials"]


def test_docx_paragraph_and_table():
    output = BytesIO()
    document = Document()
    document.add_paragraph("Skills")
    table = document.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "Casting"
    table.cell(0, 1).text = "Sculpting"
    document.save(output)
    assert parse_cv("cv.docx", output.getvalue())["skills"] == ["Casting", "Sculpting"]


def test_pdf_text():
    output = BytesIO()
    writer = PdfWriter()
    page = writer.add_blank_page(width=300, height=300)
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    page[NameObject("/Resources")] = DictionaryObject(
        {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
    )
    stream = DecodedStreamObject()
    stream.set_data(b"BT /F1 12 Tf 20 200 Td (Skills: Budgeting) Tj ET")
    page[NameObject("/Contents")] = writer._add_object(stream)
    writer.write(output)
    assert parse_cv("CV.pdf", output.getvalue())["skills"] == ["Budgeting"]


@pytest.mark.parametrize(
    ("filename", "data"),
    [
        ("empty.txt", b""),
        ("document.exe", b"text"),
        ("broken.pdf", b"hello"),
        ("bad.txt", b"foo\x00\x01bar"),
        ("broken.docx", b"PKbroken"),
        ("long.txt", b"a" * (MAX_BYTES + 1)),
    ],
)
def test_invalid_upload(filename, data):
    with pytest.raises(ValueError):
        parse_cv(filename, data)


def test_bounded_docx_package():
    content = BytesIO()
    with ZipFile(content, "w", ZIP_DEFLATED) as archive:
        for i in range(513):
            archive.writestr(str(i), "x")
    with pytest.raises(ValueError, match="limit"):
        parse_cv("cv.docx", content.getvalue())


def test_search_expansion_can_be_disabled_and_exclusions_win():
    profile = {"titles": ["Bookkeeper", "Cashier"], "skills": ["VAT"]}
    prefs = {"keywords": ["Accountant"], "excluded_keywords": ["Cashier"]}
    assert generate_queries(profile, prefs) == ["Accountant", "Bookkeeper", "VAT"]
    job = {"title": "Bookkeeper", "employer": "Example", "location": "Bandung", "arrangement": "Onsite"}
    assert matches_search({**prefs, "queries": generate_queries(profile, prefs)}, job)
    assert generate_queries(profile, {**prefs, "expand_queries": False}) == ["Accountant"]
    assert not matches_search(prefs, job)
    assert not matches_search({"keywords": ["Account"], "queries": []}, job)
    assert not matches_search({"locations": ["Bali"]}, job)
    assert not matches_search({"employers": ["Example"], "excluded_employers": ["example"]}, job)
    assert matches_search({"arrangements": ["Any"]}, job)
    assert not matches_search({"keywords": ["C"]}, {"title": "C++ developer"})


def test_salary_conversion_and_partial_ranges():
    prefs = {"min_salary": 50_000, "currency": "EUR", "period": "annual", "include_unknown_salary": False}
    job = {"salary_min": 4000, "salary_max": 5000, "currency": "USD", "period": "monthly"}
    assert not matches_search(prefs, job)
    fx = {**prefs, "_fx_rates": {"USD:EUR": 0.9}, "_fx_source": "Example feed", "_fx_as_of": "2026-01-10"}
    report = salary_details(fx, job)
    assert report["original_currency"] == "USD" and report["annual_min"] == pytest.approx(43200)
    assert report["annual_max"] == pytest.approx(54000) and report["status"] == "Can meet minimum"
    assert report["fx_source"] == "Example feed"
    assert matches_search(fx, job)
    assert not matches_search({**fx, "min_salary": 60000}, job)
    assert not matches_search(fx, {**job, "salary_max": None})
    assert matches_search({**fx, "include_unknown_salary": True}, {**job, "salary_max": None})
    assert not matches_search({"include_unknown_salary": False}, {})
    assert matches_search({}, {})
    higher = {"salary_min": 30, "currency": "EUR", "period": "hourly"}
    assert salary_details(prefs, higher)["annual_min"] == 62400
    assert "2,080" in salary_details(prefs, higher)["label"]


def test_regulated_role_and_country_are_independent_of_technical_fit():
    job = {
        "title": "Nurse",
        "required_skills": ["Triage"],
        "eligible_countries": ["US"],
        "mandatory_credentials": ["Active state nursing license"],
        "eligibility_complete": True,
    }
    prefs = {"residence": "United States", "weights": dict.fromkeys(DEFAULT_WEIGHTS, 0) | {"skills": 1}}
    profile = {
        "titles": ["Nurse"],
        "skills": ["Triage"],
        "text": "Hoping to earn Active state nursing license",
    }
    result = assess(profile, prefs, job)
    assert result["score"] == 100 and result["category"] == "Excellent Match"
    assert result["eligibility"] == "Eligibility Unknown" and result["priority"] == "Review eligibility"
    assert any("license" in gap for gap in result["gaps"])
    licensed = {**profile, "credentials": ["Active state nursing license"]}
    assert assess(licensed, prefs, job)["eligibility"] == "Verified Eligible"
    assert (
        assess(licensed, prefs, {**job, "eligibility_complete": False})["eligibility"]
        == "Potentially Eligible"
    )
    unavailable = assess({**licensed, "unavailable_credentials": licensed["credentials"]}, prefs, job)
    assert unavailable["priority"] == "Do not prioritize"
    denied = assess(licensed, {**prefs, "residence": "Canada"}, job)
    assert denied["eligibility"] == "Not Eligible" and denied["priority"] == "Do not prioritize"
    assert assess(licensed, {**prefs, "residence": "Vancouver"}, job)["eligibility"] == "Eligibility Unknown"


def test_authorization_remote_and_on_site_evidence():
    job = {"eligible_countries": ["Canada"], "required_work_authorizations": ["CA"], "arrangement": "Remote"}
    prefs = {"residence": "CA", "work_authorizations": ["BR"]}
    assert assess({}, prefs, job)["eligibility"] == "Eligibility Unknown"
    assert assess({}, {**prefs, "work_authorizations_complete": True}, job)["eligibility"] == "Not Eligible"
    assert (
        assess({}, {"residence": "Canada"}, {"arrangement": "Remote"})["eligibility"] == "Eligibility Unknown"
    )
    onsite = {"arrangement": "Hybrid", "location": "Ottawa", "eligibility_complete": True}
    assert assess({}, {}, onsite)["eligibility"] == "Eligibility Unknown"
    assert assess({}, {"can_attend_locations": ["Ottawa"]}, onsite)["eligibility"] == "Verified Eligible"


def test_components_and_stale_cv_corrections():
    profile = {
        "titles": ["Designer"],
        "skills": ["Typography"],
        "transferable_skills": ["Mentoring"],
        "experience": ["No hands-on fabrication experience."],
        "text": "Typography, fabrication",
    }
    job = {
        "title": "Designer",
        "required_skills": ["Typography", "Wayfinding"],
        "description": "Mentoring",
        "required_experience": ["fabrication"],
    }
    result = assess(profile, {"target_titles": ["Designer"]}, job)
    assert result["score"] == 35 and result["missing"] == ["Wayfinding"]
    assert result["transferable"] == ["Mentoring"] and result["components"]["experience"] == 0
    assert "Typography" not in assess({**profile, "skills": []}, {}, job)["matched"]
    assert assess({}, {}, {})["score"] == 0


def test_unstructured_hard_gate_requires_source_review():
    job = {
        "title": "Hospital clinician",
        "eligible_countries": ["Canada"],
        "eligibility_complete": True,
        "description": "Applicants must hold a medical license and have work authorization in Canada.",
    }
    result = assess({}, {"residence": "CA"}, job)
    assert result["eligibility"] == "Eligibility Unknown"
    assert any("medical license" in s for s in result["gaps"])
    assert any("authorization" in s for s in result["gaps"])
    # A candidate's missing location may never be 'verified' from a credential alone.
    job = {"mandatory_credentials": ["Certified"], "eligibility_complete": True}
    assert assess({"credentials": ["Certified"]}, {}, job)["eligibility"] != "Verified Eligible"


def test_sponsorship_and_advanced_search():
    today = datetime.now(UTC).date()
    job = {
        "title": "Accounting manager",
        "employment_type": "Full-time",
        "seniority": "Senior",
        "industry": "Banking",
        "timezone": "Asia/Singapore",
        "mandatory_credentials": ["CPA"],
        "description": "Financial reporting",
        "posted_at": (today - timedelta(days=2)).isoformat(),
        "deadline": (today + timedelta(days=1)).isoformat(),
        "visa_sponsorship": False,
    }
    prefs = {
        "employment_types": ["Full-time"],
        "seniorities": ["Senior"],
        "industries": ["Banking"],
        "timezones": ["Asia/Singapore"],
        "required_terms": ["CPA", "reporting"],
        "posted_within_days": 2,
        "open_deadline_only": True,
    }
    assert matches_search(prefs, job)
    assert not matches_search({**prefs, "posted_within_days": 1}, job)
    assert not matches_search(prefs, {**job, "deadline": ""})
    assert not matches_search(prefs, {**job, "timezone": ""})
    assert not matches_search({**prefs, "requires_sponsorship": True}, job)
    assert assess({}, {"requires_sponsorship": True}, job)["eligibility"] == "Not Eligible"
    assert (
        assess({}, {"requires_sponsorship": True}, {**job, "visa_sponsorship": None})["eligibility"]
        == "Eligibility Unknown"
    )


def test_salary_provenance_survives_normalization():
    job = {"salary_min": 5000, "period": "monthly", "currency": "SGD", "verification": "Public ATS"}
    assert salary_details({}, job)["source"] == "Employer-advertised"
    report = salary_details({"min_salary": 1, "currency": "SGD"}, {**job, "salary_source": "Market estimate"})
    assert report["status"] == "Unknown"
    assert "advertised pay unconfirmed" in report["label"]


def test_qualifier_scope_and_learning_survive_review():
    split = extract_profile(
        "Skills\n\nFirst Aid\n\nCommunity Service\nFood distribution\nReferences\nJane Smith"
    )
    assert split["skills"] == ["First Aid"]
    assert split["sections"]["Community Service"] == ["Food distribution"]
    draft = extract_profile("Credentials: RN, expired\nSkills: triage\nCurrently learning: venipuncture")
    assert draft["credentials"] == []
    assert draft["needs_review"] == ["RN, expired"]
    result = assess(
        draft,
        {"residence": "CA"},
        {
            "eligible_countries": ["CA"],
            "eligibility_complete": True,
            "required_skills": ["triage", "venipuncture"],
            "mandatory_credentials": ["RN"],
        },
    )
    assert result["learning"] == ["venipuncture"] and result["eligibility"] == "Eligibility Unknown"
    assert any("venipuncture" in item for item in result["gaps"])


def test_expansion_requires_more_than_a_boilerplate_skill():
    prefs = {"keywords": ["Accountant"], "queries": ["Accountant", "Excel", "Auditing"]}
    listing = {"title": "Stagehand", "description": "We log our time in Excel."}
    assert not matches_search(prefs, listing)
    assert matches_search(prefs, {**listing, "required_skills": ["Excel"]})
    assert matches_search(prefs, {**listing, "description": "Auditing our Excel models."})
    assert matches_search({"target_titles": ["Stagehand"]}, listing)


def test_deadline_and_currency_comparison_precision():
    past = datetime.now(UTC) - timedelta(seconds=10)
    assert not matches_search({"open_deadline_only": True}, {"deadline": past.isoformat()})
    pay = {"salary_min": 100, "salary_max": 100, "period": "annual", "currency": "USD"}
    prefs = {"min_salary": 57, "period": "annual", "currency": "GBP", "_fx_rates": {"USD:GBP": 0.57}}
    assert salary_details(prefs, pay)["status"] == "Meets minimum"


def test_pay_basis_and_relationship_need_explicit_comparable_evidence():
    job = {
        "salary_min": 6000,
        "salary_max": 6200,
        "period": "monthly",
        "currency": "SGD",
        "employment_type": "Full-time",
    }
    prefs = {
        "min_salary": 60000,
        "period": "annual",
        "currency": "SGD",
        "salary_basis": "Net",
        "pay_relationship": "Employee",
    }
    for fields in (
        {},
        {"salary_basis": "Gross", "pay_relationship": "Employee"},
        {"salary_basis": "Net", "pay_relationship": "Contractor"},
        {"salary_basis": "Net"},
    ):
        result = salary_details(prefs, job | fields)
        assert result["status"] == "Unknown" and result["alignment"] == 0
        assert result["original_min"] == 6000 and result["annual_min"] == 72000
        assert matches_search(prefs, job | fields)
        assert not matches_search(prefs | {"include_unknown_salary": False}, job | fields)
    assert (
        salary_details(prefs, job | {"salary_basis": "Net", "pay_relationship": "Employee"})["status"]
        == "Meets minimum"
    )
    assert salary_details({}, job)["status"] == "Disclosed"
    eligible = job | {"eligible_countries": ["Canada"], "eligibility_complete": True}
    assessed = assess({}, prefs | {"residence": "CA"}, eligible)
    assert assessed["eligibility"] == "Verified Eligible" and assessed["priority"] == "Review compensation"


def test_preferred_band_is_soft_and_never_overrides_minimum():
    prefs = {
        "preferred_salary_min": 60000,
        "preferred_salary_max": 84000,
        "currency": "EUR",
        "period": "annual",
        "include_unknown_salary": False,
    }
    job = {"currency": "EUR", "period": "monthly", "salary_min": 5000, "salary_max": 6500}
    assert matches_search(prefs, job)
    middle = salary_details(prefs, job)
    assert middle["status"] == "Disclosed"
    assert middle["preferred_alignment"] == 0.5 and "Reaches preferred" in middle["label"]
    assert salary_details(prefs, job | {"salary_max": 7500})["preferred_alignment"] == 0.75
    assert salary_details(prefs, job | {"salary_min": 9000, "salary_max": 9500})["alignment"] == 1
    lower = job | {"salary_min": 3000, "salary_max": 4000}
    assert matches_search(prefs, lower) and salary_details(prefs, lower)["alignment"] == 0
    assert salary_details(prefs | {"min_salary": 90000}, job)["alignment"] == 0
    assert not matches_search(prefs | {"min_salary": 90000}, job)
    assert assess({}, prefs | {"min_salary": 90000}, job)["priority"] == "Do not prioritize"


def test_occupation_filters_and_work_preference_evidence():
    prefs = {
        "occupations": ["Nursing"],
        "specializations": ["Emergency care"],
        "preferred_benefits": ["dental", "paid leave"],
        "preferred_working_hours": ["day shifts"],
    }
    job = {
        "occupation": "Nursing",
        "specialization": "Emergency care",
        "benefits": ["Dental after 90 days", "No paid leave"],
        "working_hours": ["Day shifts with occasional night cover"],
    }
    assert matches_search(prefs, job)
    assert not matches_search(prefs, job | {"specialization": ""})
    assert not matches_search(prefs, job | {"occupation": "Teaching"})
    reasons = assess({}, prefs, job)["reasons"]
    assert any("Dental after 90 days" in line for line in reasons)
    assert any("to confirm: paid leave" in line for line in reasons)
    assert any("occasional night cover" in line for line in reasons)
    without_terms = job | {"benefits": [], "working_hours": []}
    assert matches_search(prefs, without_terms)
    assert any("working hours to confirm" in line for line in assess({}, prefs, without_terms)["reasons"])
