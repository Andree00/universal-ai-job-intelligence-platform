"""Portable, spreadsheet-safe reports that retain source links."""

import csv
import io
import json
import re
import zipfile

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

JOB_COLUMNS = (
    "id",
    "title",
    "employer",
    "location",
    "arrangement",
    "salary_min",
    "salary_max",
    "currency",
    "period",
    "score",
    "eligibility",
    "status",
    "source",
    "url",
    "source_url",
)
CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def cell(value):
    if isinstance(value, (dict, list, tuple)):
        value = json.dumps(value, ensure_ascii=False, default=str)
    if isinstance(value, str):
        value = CONTROL.sub("", value)
        if value.lstrip().startswith(("=", "+", "-", "@")) or value.startswith(("\t", "\n", "\r")):
            return "'" + value
    return value


def _table(rows):
    keys = dict.fromkeys(key for row in rows for key in row)
    if not keys:
        return list(JOB_COLUMNS), []
    columns = [key for key in JOB_COLUMNS if key in keys] + [k for k in keys if k not in JOB_COLUMNS]
    return columns, ([cell(row.get(k)) for k in columns] for row in rows)


def csv_bytes(rows):
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    columns, values = _table(rows)
    writer.writerow(columns)
    writer.writerows(values)
    return output.getvalue().encode("utf-8-sig")


def csv_zip(sheets):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as z:
        for name, rows in sheets.items():
            safe_name = re.sub(r"[^\w -]", "_", name).strip().replace(" ", "_") or "Jobs"
            z.writestr(f"{safe_name}.csv", csv_bytes(rows))
    return output.getvalue()


def xlsx_bytes(sheets):
    wb = Workbook()
    wb.remove(wb.active)
    for name, rows in (sheets or {"Jobs": []}).items():
        title = re.sub(r"[\\/*?:\[\]]", "_", name).strip("'")[:31] or "Jobs"
        ws = wb.create_sheet(title)
        cols, values = _table(rows)
        ws.append(cols)
        for row in values:
            ws.append([v[:32767] if isinstance(v, str) else v for v in row])
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
        for col, item in enumerate(ws[1], 1):
            item.fill = PatternFill("solid", fgColor="45392F")
            item.font = Font(color="FFFFFF", bold=True)
            ws.column_dimensions[get_column_letter(col)].width = max(16, min(48, len(str(item.value)) + 6))
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def report_groups(store):
    from .intelligence import assess, generate_queries, matches_search

    prefs, profile = store.preferences(), store.active_profile()
    effective = {**prefs, "queries": generate_queries(profile, prefs)}
    rows = [{**job, **assess(profile, prefs, job)} for job in store.jobs()]
    return {
        "Dashboard": [
            {"jobs": len(rows), "profiles": len(store.profiles()), "research_runs": len(store.runs())}
        ],
        "All Jobs": rows,
        **{
            f"{a} Jobs": [j for j in rows if j.get("arrangement") == a]
            for a in ("Remote", "Hybrid", "Onsite")
        },
        "Best Matches": [
            j
            for j in rows
            if j["priority"] == "Apply first"
            and matches_search(effective, j)
            and j["eligibility"] == "Verified Eligible"
            and not j["gaps"]
            and j["status"] != "Archived"
            and j["lifecycle"] not in ("Archived", "Confirmed Closed", "Potentially Closed")
        ],
        "High Salary": [j for j in rows if j["salary_detail"]["status"] == "Meets minimum"],
        "Eligibility Review": [
            j for j in rows if j["eligibility"] in ("Eligibility Unknown", "Potentially Eligible")
        ],
        "Salary Unknown": [j for j in rows if j.get("salary_min") is None and j.get("salary_max") is None],
        "Application Tracker": [
            {**j, **assess(profile, prefs, j)}
            for j in store.jobs(include_expired=True)
            if j.get("application")
        ],
        "Research History": store.runs(),
    }
