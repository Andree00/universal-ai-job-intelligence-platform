# Project status

## Fresh checkout verification · 2026-11-26

- Python 3.12.14 passed all 68 tests, Ruff lint and formatting, and the dependency check. The dashboard returned a healthy response on loopback port 8501.
- A clean-start UI test exceeded its original three-second render timeout once. The workspace UI tests now use the bundled currency catalog and allow ten seconds per render. The precise cause of the initial timeout was not established.
- Live AI and SMTP verification still requires user-provided test configuration and opt-in.

## CV-first discovery update · 2026-11-26

- Upload or paste a résumé in CV Profile and choose **Save CV**. The saved version becomes active immediately. Both structured fields and literal professional phrases can guide a search. A profile name, preferences and employer boards are optional.
- **Run research now** checks Arbeitnow, Jobicy, Himalayas and Get on Board automatically. The latter two services accept public occupation labels. All results retain provider attribution. Feed reuse and online checks are distinguished in Research History.
- Target and benchmark currencies are searchable by official name or code using the SIX ISO 4217 publication. The bundled list works offline.
- Verification covered 68 tests, Ruff lint and formatting, and package dependency checks. A real Chrome upload and CV-only research run in a temporary workspace scanned 920 listings and found 19 matches across four source attempts. Get on Board returned zero for that accounting search. A separate live query returned remote, hybrid and on-site Get on Board postings. Typing **rupiah** in Chrome filtered the currency list and saved IDR after form submission.
- Git checkpoints are pushed to the configured private remote at each verified milestone. Refresh source adapters and currency data as publishers change their feeds.

## Initial release

**Checkpoint:** local single-user release, 2026-11-25. The current implementation and validation summary are captured here so work can resume without repeating completed checks. See [release tasks](TASKS.md) for outstanding items.

## Delivered areas

| Area | Main code |
| --- | --- |
| Streamlit workspace, profile review, preferences and job views | `app.py`, `jobintel/dashboard.py`, `jobintel/preference_fields.py`, `jobintel/options.py` |
| CV extraction and local evidence assessment | `jobintel/cv.py`, `jobintel/intelligence.py`, `jobintel/review.py` |
| Automatic public-feed discovery, employer ATS boards and manual/CSV import | `jobintel/public_feeds.py`, `jobintel/himalayas.py`, `jobintel/getonboard.py`, `jobintel/sources.py` |
| Shared discovery, scheduling, alerts and application workflow | `jobintel/service.py`, `jobintel/notifications.py`, `jobintel/cli.py` |
| Local workspace, history, backups and erasure | `jobintel/store.py` |
| Research exports, salary and exchange rates | `jobintel/reports.py`, `jobintel/benchmarks.py`, `jobintel/fx.py` |
| Optional external AI guidance | `jobintel/guidance.py` |

## Release validation

Coordinator-reported results:

- 55 tests passed; Ruff lint and format checks and `pip check` passed.
- Chrome verified a real TXT upload into a reviewable CV draft and a 390 px mobile-width layout.
- Fresh live checks covered all four adapters: Greenhouse `stripe` 771 scanned / 68 keyword matches; Lever `palantir` 305 / 20; Lever EU `lever` 6 / 0; Ashby `Ashby` 79 / 0. Total: 1,161 scanned / 88 keyword matches. The repeat run completed with zero new listings. Export validation produced an 88-row CSV and an Excel workbook with 88 rows in `All Jobs` and 11 worksheets.
- Exchange-rate refresh used the ECB feed dated 2026-11-24.
- Optional AI and SMTP paths were exercised with mocks. No paid AI credentials or live SMTP account were configured.
- Local HTTP health check returned 200 on loopback port 8501.

Fixture-backed tests and live provider observations are separate evidence: passing offline tests does not guarantee that a public board is available now. Live counts are a snapshot of the configured boards at check time, not a guarantee of ongoing availability or completeness.

## Operating scope and known limits

- The deployment is a private local app for one Windows user, bound to `127.0.0.1` by default. Workspace data is local; backups and generated/downloaded exports are sensitive copies whose retention and deletion are owned by the user.
- CV parsing handles text-based TXT, PDF and DOCX. Scanned PDFs, ambiguous CV lines and credential/licensing claims need human review.
- Automatic discovery checks the public Arbeitnow, Jobicy, Himalayas and Get on Board feeds; users can also configure Greenhouse, Lever, Lever EU and Ashby board slugs or import listings manually/by CSV. Coverage is bounded by each provider's feed and query behavior. It is not a general web search and does not submit job applications.
- Public feeds can omit eligibility, authorization, credential and compensation evidence. A score or model suggestion is not verification of a vacancy, qualification or legal eligibility.
- AI is disabled unless runtime configuration and user settings allow it; each request requires consent. SMTP requires an explicit opt-in and credentials. Neither service has been verified with a live paid/provider account in this release.

## Resume here

The initial release source is available at the portable `local-release` tag (commit `6b4c542fb6c29f52d1e13cf555cc6a0f8b3ee06d`). Inspect it with `git ls-tree -r --name-only local-release`. To recover the files separately, run `git archive --format=zip --output=local-release.zip local-release`. The snapshot includes application code, tests, project configuration and documentation. Personal workspaces and credentials stay outside it.

The next optional provider integration check fits the developer role at medium reasoning effort. The environment supplied no weekly usage percentage.

1. Treat further live AI or SMTP verification as optional and dependent on user-supplied provider configuration. Never commit secrets.
2. Keep multi-user or network deployment out of scope until authentication, per-user storage isolation, and retention/deletion controls are designed.
