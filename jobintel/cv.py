"""Local CV text extraction and reviewable, literal section parsing."""

import re
import subprocess
import sys
from io import BytesIO
from pathlib import Path
from zipfile import BadZipFile, ZipFile

MAX_BYTES = 5 * 1024 * 1024
MAX_TEXT = 180_000
MAX_PAGES = 80
PARSER_MEMORY = 512 * 1024 * 1024
SECTION_NAMES = {
    "skills": (
        "skills",
        "core skills",
        "professional skills",
        "technical skills",
        "competencies",
        "core competencies",
    ),
    "transferable_skills": ("transferable skills", "transferable competencies", "interpersonal skills"),
    "titles": ("title", "titles", "job title", "job titles", "professional title", "positions held", "roles"),
    "credentials": (
        "certifications",
        "certificates",
        "credentials",
        "licenses",
        "licences",
        "licenses and certifications",
        "certifications and licenses",
        "registrations",
    ),
    "experience": (
        "experience",
        "employment",
        "professional experience",
        "work experience",
        "work history",
        "career history",
        "employment history",
        "relevant experience",
    ),
    "education": ("education", "academic background", "academic qualifications"),
    "tools": ("tools", "technical tools", "software", "systems"),
    "languages": ("languages", "language proficiencies"),
    "achievements": ("achievements", "accomplishments", "awards"),
    "industries": ("industries", "industry experience"),
    "management": ("management experience", "leadership experience"),
    "projects": ("projects", "portfolios", "portfolio", "selected projects"),
    "specializations": ("specialization", "specializations", "specialties"),
    "target_titles": ("target roles", "career goals", "target titles"),
    "learning": (
        "learning",
        "professional development in progress",
        "skills in development",
        "currently learning",
    ),
}
HEADINGS = {label: key for key, labels in SECTION_NAMES.items() for label in labels}
OTHER_HEADINGS = {
    "summary",
    "profile",
    "references",
    "interests",
    "publications",
    "volunteering",
    "volunteer experience",
    "contact details",
    "contact information",
}
DELIMITED = {
    "skills",
    "transferable_skills",
    "credentials",
    "titles",
    "tools",
    "languages",
    "industries",
    "specializations",
    "target_titles",
}
ROLE_CLAUSE = re.compile(
    r"(?:\bi(?:\s+(?:am|was)|['’]m)\s+an?\s+|"
    r"(?:^|\bi\s+)(?:have\s+|currently\s+)?"
    r"(?:(?:am|was)\s+employed|(?:am\s+)?working|work(?:ed)?|serv(?:e|ed|ing))"
    r"\s+as\s+(?:(?:an?|the)\s+)?)",
    re.IGNORECASE,
)
ROLE_CONTEXT = re.compile(
    r"\s+(?:with|at|for|in|since|from|who|where|responsible for|and i)\s+|[,;|]",
    re.IGNORECASE,
)
SUMMARY_ROLE = re.compile(
    r"^(?P<role>[^,;|]+?)\s+with\s+(?:(?:over|nearly|more than)\s+)?\d+\+?\s+years?\b",
    re.IGNORECASE,
)
SKILL_CLAUSE = re.compile(
    r"\b(?:speciali[sz](?:e|ed|ing) in|skilled in|proficient in|expertise in|experience (?:in|with))\s+",
    re.IGNORECASE,
)
UNCERTAIN_CLAIM = re.compile(
    r"\b(?:no(?!-)|not|never|without|aspir(?:ing|e)|prospective|seeking|"
    r"(?:currently|still) learning|studying to|pursuing|hope to|plan to|interested in)\b",
    re.IGNORECASE,
)
PERSONAL_LINE = re.compile(
    r"^(?:references?|personal details|contact(?: information| details)?|e-?mail|"
    r"phone|address|nationality|passport|hobbies)\s*(?::|$)|"
    r"\b(?:my name|date of birth|passport number|permanent resident)\b|https?://|www\.",
    re.IGNORECASE,
)


def _search_phrase(text):
    phrase = text.strip(" \t,:;•|–—-").rstrip(".").rstrip()
    if (
        2 <= len(phrase) <= 60
        and len(phrase.split()) <= 7
        and re.fullmatch(r"\.?[^\W_][\w\s+#&./'’-]*", phrase)
        and not re.search(r"\b\d+\b", phrase)
        and not UNCERTAIN_CLAIM.search(phrase)
        and not PERSONAL_LINE.search(phrase)
    ):
        return phrase
    return ""


def cv_search_terms(text: str) -> tuple[list[str], list[str]]:
    """Use literal role and skill phrases in prose as local search hints."""
    roles, skills, title_lines = [], [], []
    for sentence in re.split(r"(?<=[.!?])\s+|[\r\n]+", text[:MAX_TEXT]):
        sentence = sentence.strip(" \t•●▪◦*-")
        if UNCERTAIN_CLAIM.search(sentence) or PERSONAL_LINE.search(sentence):
            continue
        if title := _search_phrase(sentence.partition("|")[0]):
            title_lines.append(title)
        clause = ROLE_CLAUSE.search(sentence)
        summary = SUMMARY_ROLE.match(sentence)
        if clause or summary:
            head = sentence[clause.end() :] if clause else summary["role"]
            phrase = _search_phrase(ROLE_CONTEXT.split(head, maxsplit=1)[0])
            if (
                phrase
                and phrase.casefold() not in {"professional", "specialist", "employee", "member", "resident"}
                and not phrase.casefold().endswith(" citizen")
            ):
                roles.append(phrase)
        clause = SKILL_CLAUSE.search(sentence)
        if clause:
            evidence = re.split(
                r"\s+(?:at|for|since|along with|and i)\s+",
                sentence[clause.end() :],
                maxsplit=1,
                flags=re.IGNORECASE,
            )[0]
            for item in re.split(r"[,;|]|\s+and\s+", evidence, flags=re.IGNORECASE):
                if phrase := _search_phrase(item):
                    skills.append(phrase)
    if not roles and title_lines:
        from .occupation_terms import public_occupations

        complete = {line.casefold() for line in title_lines}
        roles = [role for role in public_occupations(title_lines) if role.casefold() in complete]
    return roles, skills


def _check_text(text):
    if len(text) > MAX_TEXT:
        raise ValueError("CV exceeds the 180,000-character limit.")
    if not text.strip():
        raise ValueError(
            "No readable text found. For a scan, upload a text-based copy or enter your profile manually."
        )
    if any(ord(c) < 32 and c not in "\n\r\t\f" for c in text):
        raise ValueError("CV contains binary data. Save a text-based copy.")
    return text


def extract_profile(text: str) -> dict:
    """Preserve CV text and extract literal claims under recognizable headings."""
    _check_text(text)
    result = {key: [] for key in SECTION_NAMES}
    result["needs_review"] = []
    sections = {}
    heading = "Preamble"
    previous_blank = True
    for raw in text.splitlines():
        line = re.sub(r"^\s*[•●▪◦*\-]\s+", "", raw).strip()
        if not line:
            previous_blank = True
            continue
        label, colon, value = line.partition(":")
        label = label.strip()
        canonical = HEADINGS.get(label.casefold())
        separated_title = (
            previous_blank
            and sections.get(heading)
            and not colon
            and 2 <= len(label.split()) <= 7
            and (label.isupper() or label.istitle())
        )
        unknown_heading = (
            label.casefold() in OTHER_HEADINGS
            or separated_title
            or (colon and (not value.strip() or label.replace(" ", "").isalpha()))
        )
        if canonical or (len(label) <= 70 and unknown_heading):
            heading = label
            sections.setdefault(heading, [])
            line = value.strip()
        if line:
            sections.setdefault(heading, []).append(line)
        previous_blank = False
    for name, lines in sections.items():
        field = HEADINGS.get(name.casefold())
        if not field:
            continue
        for line in lines:
            if field in {"skills", "tools", "credentials", "education", "transferable_skills"} and re.search(
                r"\b(?:not|never|no|without|expired|lapsed|revoked|suspended|pending|pursuing|planned|"
                r"studying|in progress|incomplete|expected|candidate for|working toward)\b",
                line,
                re.IGNORECASE,
            ):
                result["needs_review"].append(line)
                continue
            pieces = re.split(r"[,;•|]", line) if field in DELIMITED else [line]
            result[field].extend(piece.strip() for piece in pieces if piece.strip())
    # Only use a distinct role column in employment history. Ambiguous prose
    # stays available for review under experience.
    role_column = None
    for line in result["experience"]:
        parts = [part.strip() for part in line.split("|")]
        labels = [part.casefold() for part in parts]
        if len(labels) > 1 and any(part in ("title", "role", "job title") for part in labels):
            role_column = next(i for i, part in enumerate(labels) if part in ("title", "role", "job title"))
        elif role_column is not None and len(parts) > max(1, role_column):
            result["titles"].append(parts[role_column])
        else:
            role_column = None
    for key, values in result.items():
        result[key] = list(dict.fromkeys(values))
    return {**result, "text": text, "sections": sections}


def _document_text(kind, data):
    from io import StringIO

    output = StringIO()

    def append(value):
        if output.tell() + len(value) + 1 > MAX_TEXT:
            raise ValueError("CV exceeds the 180,000-character limit.")
        output.write(value + "\n")

    if kind == ".pdf":
        from pypdf import PdfReader

        if not data.startswith(b"%PDF-"):
            raise ValueError("This file has no PDF header.")
        reader = PdfReader(BytesIO(data))
        if reader.is_encrypted:
            raise ValueError("Open and save an unencrypted copy of the PDF.")
        if len(reader.pages) > MAX_PAGES:
            raise ValueError("PDF exceeds the 80-page limit.")
        for page in reader.pages:
            append(page.extract_text() or "")
    else:
        from docx import Document
        from docx.table import Table
        from docx.text.paragraph import Paragraph

        with ZipFile(BytesIO(data)) as archive:
            entries = archive.infolist()
            if len(entries) > 512 or sum(e.file_size for e in entries) > 20 * 1024 * 1024:
                raise ValueError("DOCX exceeds the unpacked document limit.")
            if "word/document.xml" not in archive.namelist():
                raise ValueError("This file has no Word document body.")
        document = Document(BytesIO(data))
        for item in document.iter_inner_content():
            if isinstance(item, Paragraph):
                append(item.text)
            elif isinstance(item, Table):
                for row in item.rows:
                    append(" | ".join(cell.text for cell in row.cells))
    return _check_text(output.getvalue().strip())


def _limit_parser_memory():
    """Set a hard allocation limit before loading a document parser in the worker."""
    if sys.platform != "win32":
        import resource

        _, hard = resource.getrlimit(resource.RLIMIT_AS)
        bound = PARSER_MEMORY if hard == resource.RLIM_INFINITY else min(PARSER_MEMORY, hard)
        resource.setrlimit(resource.RLIMIT_AS, (bound, bound))
        return

    import ctypes
    from ctypes import wintypes

    class BasicLimits(ctypes.Structure):
        _fields_ = [
            ("process_time", ctypes.c_longlong),
            ("job_time", ctypes.c_longlong),
            ("flags", wintypes.DWORD),
            ("working_set_min", ctypes.c_size_t),
            ("working_set_max", ctypes.c_size_t),
            ("active_processes", wintypes.DWORD),
            ("affinity", ctypes.c_size_t),
            ("priority", wintypes.DWORD),
            ("scheduling", wintypes.DWORD),
        ]

    class ExtendedLimits(ctypes.Structure):
        _fields_ = [
            ("basic", BasicLimits),
            ("io_counters", ctypes.c_ulonglong * 6),
            ("process_memory", ctypes.c_size_t),
            ("job_memory", ctypes.c_size_t),
            ("peak_process", ctypes.c_size_t),
            ("peak_job", ctypes.c_size_t),
        ]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
    kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    job = kernel.CreateJobObjectW(None, None)
    limits = ExtendedLimits()
    limits.basic.flags = 0x100  # JOB_OBJECT_LIMIT_PROCESS_MEMORY
    limits.process_memory = PARSER_MEMORY
    # The subprocess owns this handle until exit. Closing it early releases the limit.
    if not job or not kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
        raise ValueError("The local document parser could not set its memory limit. Use plain text.")
    if not kernel.AssignProcessToJobObject(job, wintypes.HANDLE(-1)):
        raise ValueError("The operating system could not isolate the document parser. Use plain text.")


def parse_cv(filename: str, data: bytes) -> dict:
    """Read a local document with byte, text, format and parsing-time limits."""
    if not data or len(data) > MAX_BYTES:
        raise ValueError("Upload a nonempty CV of at most 5 MiB.")
    kind = Path(filename).suffix.lower()
    if kind == ".txt":
        encoding = "utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
        try:
            return extract_profile(data.decode(encoding))
        except UnicodeError as exc:
            raise ValueError("Save plain text as UTF-8 or UTF-16 with a byte order mark.") from exc
    if kind not in {".pdf", ".docx"}:
        raise ValueError("Supported CV formats are TXT, PDF and DOCX.")
    try:
        child = subprocess.run(
            [sys.executable, "-I", str(Path(__file__).resolve()), kind],
            input=data,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=15,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError("Document parsing exceeded 15 seconds. Try a simpler text-based copy.") from exc
    message = child.stdout.decode("utf-8")
    if child.returncode:
        raise ValueError(message or "Could not read this document.")
    return extract_profile(message)


if __name__ == "__main__":
    try:
        _limit_parser_memory()
        parsed = _document_text(sys.argv[1], sys.stdin.buffer.read(MAX_BYTES + 1))
    except (BadZipFile, KeyError):
        parsed, status = "Invalid or incomplete document.", 1
    except ValueError as error:
        parsed, status = str(error)[:300], 1
    else:
        status = 0
    sys.stdout.buffer.write(parsed.encode("utf-8"))
    sys.exit(status)
