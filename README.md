# Universal AI Job Intelligence Platform

A private, single-user job research workspace for Windows. The dashboard and scheduler share a local SQLite database. Research contacts public job services. Currency names and exchange rates come from SIX and the ECB.

## Install and start

Use PowerShell from this project directory. Python 3.12 is required. This machine's working interpreter is selected with `py -V:Astral/CPython3.12.16` (the generic `py` command may point to a stale installation). Create the environment with that interpreter, then use the environment's Python for all remaining commands.

```powershell
py -V:Astral/CPython3.12.16 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m streamlit run app.py
```

Open the loopback address Streamlit prints. On **Overview**, enter a role, keywords or location in **Search across job sites**, then choose **Search job sites**. For example, try `data analyst Jakarta`. Each lead shows its source and links to the listing. Open the listing to check its current status and details. Use **Save a listing to Job Explorer** to review and add a lead to your workspace. The search sends only your entered terms to public job services and keeps the results in this browser session until you save a listing.

The search checks Dealls, Loker.id, Karirhub, Himalayas, Ajaib, selected employer career sites and the FreeSerp web index. Search terms are sent to those search providers. Set the optional `JOBINTEL_BRAVE_SEARCH_KEY` to use Brave Search for web discovery. Indexed pages may include job sites such as Glints and Kalibrr. Open each listing to confirm its current details. Providers limit their own results and may be temporarily unavailable.

For CV-based matching, go to **CV Profile** and upload a PDF, DOCX or TXT file, or paste your résumé, then choose **Save CV**. This creates an active local profile. Click **Run research now** on that page. **View research results** opens the matching jobs from that run. You can refine roles, locations and salary in **Search Preferences** at any time.

Research automatically checks public multi-employer job feeds and searches using public occupation titles identified locally from your CV. The original CV and contact details stay on your computer during job discovery. You can optionally follow an employer's Greenhouse, Lever or Ashby board or import a listing. Each result links to its source. [Job sources and coverage](docs/DATA_SOURCES.md)

Check **Local Indonesia** before choosing **Search job sites** to show listings with evidence of a work location in Indonesia. Listings with an unknown location are excluded. Enter a city or province in **Search location** to narrow the search. Your last submitted query and checkbox state are kept in the browser session. Choose **Browse directly on job boards** to use LinkedIn Jobs, Jobstreet Indonesia, Glints or Kalibrr in your browser. The buttons also appear while the aggregate search runs. LinkedIn, Jobstreet and Kalibrr receive your keywords and location. On Glints, select the location after opening the keyword results. Save the results page or individual vacancy as HTML in your browser. Under **Add listings from saved job-board pages**, select one or more HTML files and choose **Add to search results**. Listings join the current table and duplicates are merged. Location filters require location details in the listing. Starting a new search clears the table. **Search Preferences → Sources and import → Find jobs in Indonesia** also offers employer boards for recurring research and direct links to Indonesian job sites. [Indonesia source coverage](docs/DATA_SOURCES.md#indonesia-job-discovery)

## Local data and privacy

By default, the database and generated backups/exports live in `%LOCALAPPDATA%\JobIntelligence`. Set `JOBINTEL_HOME` before starting the app or CLI to choose another data directory. Keep that directory private to your Windows account: it can contain CV text, job records, application notes, alerts, settings, AI usage records and cached responses. The app is intended for one person on their own computer; it has no sign-in or multi-user access controls.

AI features are disabled by default. Ordinary local parsing, query generation, matching and assessment do not use an AI service. To enable optional CV review, career guidance or keyword suggestions, configure the provider variables shown in [`.env.example`](.env.example) in the process environment, including HTTPS endpoint, model name(s), API key, and budget values. The example file is a reference only; the app does not load `.env` files automatically. `JOBINTEL_AI_ENABLED=true` is required; then enable actions and set model and budget ceilings in **Search Preferences → AI and alerts**. Each request still needs a separate consent action. CV review sends extracted CV lines; career guidance sends selected listing text and reviewed career fields; keyword suggestions send reviewed career fields and search terms. Outputs remain suggestions until you review them. See [Model strategy](docs/MODEL_STRATEGY.md).

The app stores the SQLite database locally. A database backup is written under `backups`; scheduled exports, when enabled, are written under `exports`. **Download private data** produces a JSON copy in your browser, and report downloads can create further copies. These files are not removed by **Erase workspace**. You are responsible for deciding where backups/exports/downloads are stored and for deleting copies you no longer want, including copies in recycle bins or backup services.

## Optional scheduled refresh

In **Search Preferences → Schedule and backup**, set an interval in hours; `0` disables scheduled discovery. Set the time zone used for follow-up date checks, per-run request/runtime limits, dashboard alert categories and optional scheduled export. In **Search Preferences → AI and alerts**, you can also opt in to email digests. Email delivery requires the SMTP environment variables in [`.env.example`](.env.example), and a scheduler process must call the CLI `tick` or `worker`; the saved interval alone does not start anything. A due run is checked at each tick and is based on the last completed scheduled run.

For a continuous worker, open a second PowerShell window in the project directory and run:

```powershell
.\.venv\Scripts\python.exe -m jobintel.cli worker
```

It checks once per minute, records due follow-up alerts, can send new alert digests, and starts discovery when the saved interval is due. Keep the process running; Ctrl+C stops it. For a rebuildable Windows Task Scheduler setup that checks every 15 minutes:

1. Open **Task Scheduler** and choose **Create Task**. Name it `Job Intelligence tick`.
2. On **General**, select your Windows account and **Run only when user is logged on**.
3. On **Triggers**, add a **Daily** trigger. Set **Repeat task every** to `15 minutes` and **for a duration of** `Indefinitely`.
4. On **Actions**, choose **Start a program**. Set **Program/script** to the full path to this project's `.venv\Scripts\python.exe`; set **Add arguments** to `-m jobintel.cli tick`; set **Start in** to the project directory (without quotes).
5. Save the task, then use **Run** once and inspect its **Last Run Result**. Confirm that the app and task run as the same Windows account and see the same `JOBINTEL_HOME`, if configured.

Each tick does maintenance and only starts research when the configured hours have elapsed. The tick frequency controls how late a due run can start (up to about 15 minutes in this example). Pause by disabling the task or setting the interval to zero. A single worker/run lease prevents overlapping discovery.

## Backups, export and deletion

- **Create database backup** or `.venv\Scripts\python.exe -m jobintel.cli backup` writes a unique SQLite backup into `backups`.
- The dashboard's report controls download CSV, Excel or CSV bundle reports. `.venv\Scripts\python.exe -m jobintel.cli export` writes a current report bundle into `exports`; scheduled report export is separately controlled by the schedule preference.
- **Download private data** exports profiles, preferences, jobs, research, alerts, filters and change history as JSON.
- **Erase workspace** clears the app's database records and compacts the database. It does not delete backup files, exported files, browser downloads, or copies made elsewhere. Delete those separately if desired.

Email digests are optional. Configure `JOBINTEL_SMTP_HOST`, `JOBINTEL_SMTP_FROM`, and `JOBINTEL_SMTP_TO` in the environment of the tick/worker process; port defaults to 465 and optional login uses `JOBINTEL_SMTP_USER` and `JOBINTEL_SMTP_PASSWORD`. The app uses implicit TLS. The user must enable email in **AI and alerts**. Digests contain alert kind, employer, job title and listing URL, not CV text or application notes. They are sent only by CLI ticks/workers when alerts are enabled. Delivery state is shown in the settings, while alerts remain in the local dashboard if delivery fails or is ambiguous.

Use the same project environment for CLI commands:

```powershell
.\.venv\Scripts\python.exe -m jobintel.cli search
.\.venv\Scripts\python.exe -m jobintel.cli tick
.\.venv\Scripts\python.exe -m jobintel.cli backup
.\.venv\Scripts\python.exe -m jobintel.cli export
```

`search` performs discovery immediately; `tick` runs scheduled maintenance and discovery only when due. `worker` loops every minute. These commands use the same workspace as the dashboard when run under the same account and environment.

## Limits and known gaps

Search Preferences allow up to 25 boards, 500 HTTP requests and 1,800 seconds per run; defaults are 60 requests and 180 seconds. Each board is separately capped at 1,000 listings and 30 seconds, with provider pacing, retry and response-size limits. See [Job data sources](docs/DATA_SOURCES.md). Automated source tests use fixture responses and do not establish that a board is currently available; live smoke results should be considered separately. Public feeds can be incomplete, rate-limited or unavailable; a failed refresh may be partial.

CV parsing handles TXT, text-based PDF and DOCX, with size, page and time limits. Scans and unsupported layouts need manual review. Structured ATS data often omits work authorization, credentials and full eligibility rules. The fit score reflects documented evidence; it does not verify the employer, vacancy, legal eligibility or hiring outcome. Salary normalization depends on published figures and available exchange-rate evidence. See [Architecture](docs/ARCHITECTURE.md) and [Model strategy](docs/MODEL_STRATEGY.md).

## Development

Install the optional development tools with `.venv\Scripts\python.exe -m pip install -e ".[dev]"` in the active environment. Run checks with:

```powershell
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m ruff check .
```

The search preferences and market reference forms use ISO 4217 currency names and codes from SIX, the maintenance agency. The bundled list was published on 2026-09-17 and is available offline. The app checks for updates in the background when a currency picker opens and keeps its latest successful download in memory. [SIX ISO 4217 List One XML](https://www.six-group.com/dam/download/financial-information/data-center/iso-currrency/lists/list-one.xml)
