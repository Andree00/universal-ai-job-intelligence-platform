# Project status

**Checkpoint:** local single-user release, 2026-11-25. The current implementation and validation summary are captured here so work can resume without repeating completed checks. See [release tasks](TASKS.md) for outstanding items.

## Delivered areas

| Area | Main code |
| --- | --- |
| Streamlit workspace, profile review, preferences and job views | `app.py`, `jobintel/dashboard.py`, `jobintel/preference_fields.py`, `jobintel/options.py` |
| CV extraction and local evidence assessment | `jobintel/cv.py`, `jobintel/intelligence.py`, `jobintel/review.py` |
| Public ATS adapters and manual/CSV import | `jobintel/sources.py` |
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
- Discovery uses configured public Greenhouse, Lever, Lever EU and Ashby board slugs, plus manual/CSV listings. It is not a general web search and does not submit job applications.
- Public feeds can omit eligibility, authorization, credential and compensation evidence. A score or model suggestion is not verification of a vacancy, qualification or legal eligibility.
- AI is disabled unless runtime configuration and user settings allow it; each request requires consent. SMTP requires an explicit opt-in and credentials. Neither service has been verified with a live paid/provider account in this release.

## Resume here

The local release source is saved in Git at `refs/checkpoints/local-release`. Inspect it with `git ls-tree -r --name-only refs/checkpoints/local-release`. To recover the files separately, run `git archive --format=zip --output=local-release.zip refs/checkpoints/local-release`. The snapshot includes application code, tests, project configuration and documentation. Personal workspaces and credentials stay outside it.

The next optional provider integration check fits the developer role at medium reasoning effort. The environment supplied no weekly usage percentage.

1. Treat further live AI or SMTP verification as optional and dependent on user-supplied provider configuration. Never commit secrets.
2. Keep multi-user or network deployment out of scope until authentication, per-user storage isolation, and retention/deletion controls are designed.
