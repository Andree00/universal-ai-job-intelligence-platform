# Project decisions

These decisions describe the current first deployment. Revisit them if the app moves beyond a single-user local workspace.

| Area | Decision | Reason / consequence |
| --- | --- | --- |
| Deployment | One person runs Streamlit and the CLI on their own computer, using one SQLite workspace. | Keeps CVs, application notes and research local by default. There is no login, tenant isolation or remote access layer. |
| Data location | Use `%LOCALAPPDATA%\JobIntelligence` by default on Windows; allow `JOBINTEL_HOME` to override it. | Keeps workspace data separate from the source checkout. Backups and generated exports are sibling directories under the selected data directory. |
| Discovery | Read public Greenhouse, Lever, Lever EU and Ashby listings through provider-specific adapters; accept manual records/CSV imports as unverified. | The app does not scrape arbitrary sites or submit applications. A source URL remains available for review. |
| Matching | Use deterministic local evidence and explicit user weights/filters. Preserve missing evidence and unresolved eligibility instead of treating unknown as eligible. | Scores express documented alignment, not a hiring probability or verified qualification. |
| AI | Keep AI disabled by default. Require runtime opt-in, HTTPS provider configuration and an explicit UI consent action for each task. Route light keyword work and advanced profile/job guidance through configurable task model names. | Provides optional assistance without making model output authoritative. Provider fees and data handling remain outside the app's control. |
| Email alerts | Permit an explicit opt-in to SMTP digests using credentials and endpoints in the process environment; send only through CLI ticks/workers over TLS. | Keeps email separate from local dashboard alerts. Messages include alert kind, listing employer, title and URL, not CV content or application notes. |
| Scheduling | Store the desired interval in the workspace; use a separate CLI worker or scheduled `tick` to check due work. A run lease blocks overlapping discovery. | Saving a cadence does not create a background process. The machine/account must run the worker or scheduled task. |
| Backups and erasure | Generate local SQLite backups and exports on request or by the opt-in scheduled-export setting. Workspace erasure clears database records, not previously generated files. | The owner controls the lifetime and deletion of backups, exports, browser downloads and copies outside the workspace. |
| Verification | Keep source evidence, match evidence, user review and eligibility verification distinguishable. | Public feeds are incomplete and can change; the user should confirm important requirements and listing status at the original source. |

## Operational limits

Discovery defaults to at most 60 HTTP requests and 180 seconds per run. The settings permit up to 500 requests and 1,800 seconds. Each configured board is additionally limited by its source adapter. AI defaults to 10 requests/day, USD 2 monthly reservation, USD 0.05 per-request reservation and 500 output tokens. UI ceilings can lower environment ceilings; these are local controls, and provider billing and source availability can vary. Email digests send only through the configured SMTP TLS endpoint during CLI ticks. Details are in [README](../README.md), [Model strategy](MODEL_STRATEGY.md), and [Job data sources](DATA_SOURCES.md).

## Reconsider before multi-user deployment

Add authentication and per-user storage boundaries, deployment-specific secrets, retention and access controls, migration/restore procedures, and an explicit data deletion policy before exposing this app to other users or networks. The current operating-system file permissions and local-only design do not provide those controls for a shared deployment.
