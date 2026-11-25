# Automatic model delegation

Coordinate development of the Universal AI Job Intelligence Platform. At each task
boundary, read the relevant project state and delegate to the specialist whose scope
fits the work. The user authorizes automatic delegation for this project.

| Specialist | Model and reasoning effort | When to delegate |
| --- | --- | --- |
| developer | gpt-6.2-sol, medium | Default for implementation, database changes, connectors, dashboards, integration, and tests. |
| architect | gpt-6.2-astra, high | Architecture decisions, security reviews, advanced matching logic, and debugging that requires reasoning across components. |
| lightweight | gpt-6-luna, high | Straightforward documentation, formatting, configuration, and small mechanical edits. |

Use the named role when the client exposes it. If the client exposes model and
reasoning overrides instead, use the settings in the table and pass the instructions
from the matching file in `.codex/agents/` with a self-contained assignment.
Use one specialist for a simple task. Run multiple specialists only for independent
work, give each a distinct scope, and send only the context needed. Specialists
return their results to the coordinator.

Review the changes and verify the result against the user's request. At each task
boundary, record completed work, checks, and next steps in the project's existing
checkpoint or the chat. Continue with the next task. Before a context limit or
session handoff, leave a concise checkpoint that another session can use to resume.

Report a delegated model only when the environment confirms it. Report a weekly
usage percentage only when the environment provides it. If delegation is
unavailable, explain the limitation and suggest the role's model for manual selection.

## Project conventions

- Commit and push each verified project milestone to the configured private Git remote. Verify the remote branch matches the local commit. Keep private workspace data, local credentials and generated reports out of Git.

- Keep the first deployment a private, single-user local Streamlit application. Preserve local-first processing and do not enable external AI unless explicitly configured and consented to in the UI.
- Keep source, eligibility and salary claims evidence-based. Preserve unknowns for human review; model output is advisory and user-reviewed.
- Store workspace data outside the checkout by default. Treat CVs, application records, backups, exports and downloaded reports as sensitive; the workspace owner controls their retention and deletion.
- Keep edits focused on the assigned work and follow existing Python conventions: Python 3.12, Ruff formatting/lint rules, type and naming style already present in the module.
- Use the project virtual environment for checks. Install development dependencies with `py -m pip install -e ".[dev]"`, then run `.venv\Scripts\python -m pytest` and `.venv\Scripts\python -m ruff check .` from the repository root. Do not claim checks that were not run.
- For documentation or configuration-only changes, verify referenced commands, environment names, defaults and paths against the implementation. Do not add tests unless the task requests them.
