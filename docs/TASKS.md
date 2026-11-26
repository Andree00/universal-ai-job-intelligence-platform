# Release checkpoint and next work

## Completed release scope

- [x] Local single-user Streamlit workspace for CV profiles, reviewed search preferences, automatic public-feed and employer-board discovery, explained matching, eligibility review, salary comparison, application tracking, research history and alerts.
- [x] Automatic discovery through Arbeitnow, Jobicy, Himalayas and Get on Board; optional Greenhouse, Lever, Lever (EU) and Ashby employer boards; CSV/manual import; SQLite history, backup, private export and workspace erasure.
- [x] CLI search, scheduled tick/worker, backup and export. Schedule settings, local alert categories, optional AI and optional SMTP email digests.
- [x] Installation, Windows scheduling, privacy, limits and model/provider documentation.

## Verified at initial release checkpoint

Coordinator-reported validation on 2026-11-25:

- 55 tests passed; Ruff lint and format checks and `pip check` passed.
- Chrome uploaded a real TXT CV into a reviewable draft. Mobile layout was checked at 390 px wide. Local HTTP health check returned 200 on loopback port 8501.
- Live source checks covered all adapters. Greenhouse `stripe`: 771 scanned / 68 keyword matches; Lever `palantir`: 305 / 20; Lever EU `lever`: 6 / 0; Ashby `Ashby`: 79 / 0. Total 1,161 scanned / 88 matches. Repeat completed with zero new listings. CSV had 88 rows; Excel `All Jobs` had 88 rows across 11 worksheets.
- Exchange-rate refresh used the European Central Bank feed dated 2026-11-24.
- AI and SMTP paths were exercised with mocks. No paid AI credentials or live email account were configured.

Live counts are snapshots, not guarantees of current provider availability or completeness. Fixture-backed tests and live source observations are separate evidence.

## Current limits and next work

- CV extraction supports text-based TXT, PDF and DOCX. Scanned documents and ambiguous credential claims need manual review.
- Automatic discovery checks the bounded public feeds from Arbeitnow, Jobicy, Himalayas and Get on Board. Users can add Greenhouse, Lever, Lever (EU) or Ashby employer boards and import listings manually or by CSV. This is not general web search and does not submit applications. Source feeds can omit eligibility, work authorization, credentials and salary evidence.
- The private local release has no authentication, multi-user isolation or shared-host retention policy. Backups and exports can contain sensitive data; the user owns their storage and deletion.
- Optionally verify live AI or SMTP if the user supplies test provider credentials and exercises the explicit consent/opt-in path. Never commit secrets.
- Keep multi-user or remote deployment out of scope until authentication, per-user data boundaries and retention/deletion controls are designed.
