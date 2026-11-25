# Session recap for November 25–26, 2026

## Release and Git history

The Universal AI Job Intelligence Platform shipped as a private, single-user Streamlit app. The project code was pushed to a new private GitHub repository. CVs, application records and credentials stay in the local workspace. The project now records a checkpoint and pushes it to GitHub after each verified milestone.

| Date | Milestone | Commit |
| --- | --- | --- |
| Nov 25 | Initial local release with CV profiles, employer-board research, application tracking and exports | [6b4c542](https://github.com/Andree00/universal-ai-job-intelligence-platform/commit/6b4c542) |
| Nov 26 | One-click CV saving, CV-only job research and searchable currencies | [25f53e3](https://github.com/Andree00/universal-ai-job-intelligence-platform/commit/25f53e3) |
| Nov 26 | Expanded automatic discovery to include hybrid and on-site openings from Get on Board | [2e21687](https://github.com/Andree00/universal-ai-job-intelligence-platform/commit/2e21687) |

## What changed for the user

- **Save a CV.** The old form required a separate extraction step and a profile name before saving. In **CV Profile**, uploading a file or pasting text and clicking **Save CV** now saves the CV and makes it the active profile. Reviewing the extracted fields is optional.
- **Find jobs from the CV alone.** Clicking **Run research now** checks Arbeitnow, Jobicy, Himalayas and Get on Board. Employer boards and search preferences are optional. The last two services receive public occupation titles selected locally. The CV and contact details stay on the computer. Research History shows which sources were contacted and which feeds were reused. [Source coverage and refresh intervals](DATA_SOURCES.md)
- **Search currencies.** The target and benchmark currency fields accept a currency name or code. They use the official ISO 4217 list published online by SIX, with a bundled copy available offline. Typing **rupiah** finds **IDR**.

## Verification during the session

The automated suite passed 55 tests for the initial release, 66 after the CV and currency changes, and 68 after Get on Board was added. Ruff lint, formatting and dependency checks passed at the final implementation milestone.

A Chrome test uploaded a CV in a temporary workspace and ran research with no boards configured. That run scanned **920 listings** and found **19 matches**. Get on Board returned zero for that search. A separate query found remote, hybrid and on-site openings there. A browser check also confirmed that selecting rupiah persisted IDR. The running dashboard was reloaded and the new **Save CV** button verified on local port 8501. [Project checkpoint](PROJECT_STATUS.md)
