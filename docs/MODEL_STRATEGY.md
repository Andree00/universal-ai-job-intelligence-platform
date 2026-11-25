# Optional model strategy

The platform's normal workflow is deterministic and local. CV parsing, search query generation, filtering, compensation comparisons and suitability scoring do not require a model. External AI is an optional, explicit assistive layer; it does not determine eligibility or edit the saved profile automatically.

## Task routing

The adapter speaks an HTTPS chat-completions-style JSON API. Set `JOBINTEL_AI_ENDPOINT`, `JOBINTEL_AI_KEY`, and either a common `JOBINTEL_AI_MODEL` or task-specific model names. `JOBINTEL_AI_LIGHT_MODEL` is used for keyword suggestions. `JOBINTEL_AI_ADVANCED_MODEL` is used for CV draft review and job-specific career guidance. Model selection order is: saved task-specific model, task-specific environment model, saved default model, then `JOBINTEL_AI_MODEL`. The platform does not select a provider or model for you.

| Task | Shared data sent after consent | Model role | Result handling |
| --- | --- | --- | --- |
| CV review | Up to 120 non-empty extracted CV lines, clipped to 400 characters each | Advanced | Returns line references to explicit CV evidence. Review the draft before saving. |
| Keyword suggestions | Up to 12 reviewed titles, skills and specializations, plus up to 20 generated search terms | Light | Returns at most six terms. Choose which ones to add to the editable keyword list. |
| Career guidance | Up to 45 reviewed profile evidence items and 40 selected job-description lines, plus job title and local match context | Advanced | Returns up to three suggested evidence pairings. Review before using. |

Each action is unavailable unless `JOBINTEL_AI_ENABLED=true`, AI actions are allowed in **AI and alerts**, provider settings are complete and the user checks the corresponding per-request consent control. The CV upload/paste is otherwise handled locally. Normal discovery does not send profile information to board providers; it sends board identifiers and provider API parameters. Job-board reads and optional AI calls are distinct network operations.

## Runtime budgets and charges

The adapter applies these defaults and ceilings (values must be positive):

| Variable | Default | Maximum |
| --- | ---: | ---: |
| `JOBINTEL_AI_MAX_TOKENS` | 500 | 4,096 |
| `JOBINTEL_AI_DAILY_REQUESTS` | 10 | 10,000 |
| `JOBINTEL_AI_MONTHLY_USD` | 2 | 100,000 |
| `JOBINTEL_AI_RUN_USD` | 0.05 | 1,000 |
| `JOBINTEL_AI_INPUT_USD_PER_MILLION` | 0 | 1,000,000 |
| `JOBINTEL_AI_OUTPUT_USD_PER_MILLION` | 0 | 1,000,000 |

Before a non-cached request, the adapter reserves an estimated amount from input length and maximum output tokens, rejects requests above the per-request or monthly reservation budget, and enforces the daily request count. It records reported token usage when the provider returns it, and caches successful JSON results. This is a local guardrail, not a provider billing guarantee: configure current rates accurately, monitor the provider account, and treat the cap as dependent on provider response usage/pricing. Failed requests can still incur provider charges. Cached responses avoid another provider request for an identical task/input fingerprint.

The **AI and alerts** page also saves a daily request ceiling, response-token ceiling, monthly USD estimate ceiling and per-action USD estimate ceiling. The effective values are the lower of the process-environment limit and saved UI limit; a UI cost ceiling of zero blocks uncached requests. UI ceilings are local settings, not credentials. Endpoint, API key and token-price inputs remain in the process environment.

## Configure safely

The app does not automatically read `.env` files. Set variables in the environment of the process that launches Streamlit or the CLI. For a one-session PowerShell configuration:

```powershell
$env:JOBINTEL_AI_ENABLED = "true"
$env:JOBINTEL_AI_ENDPOINT = "https://provider.example/v1/chat/completions"
$env:JOBINTEL_AI_KEY = "your-private-key"
$env:JOBINTEL_AI_MODEL = "model-name"
```

Set budget and token-price variables and, optionally, task-specific models before launch. Keep the key private and out of source control. A scheduled task must inherit or receive the required environment values separately. The `.env.example` file lists supported variables but contains no usable credential.

The endpoint must use HTTPS and cannot include embedded username/password credentials. Calls have a 25-second timeout and a 192 KB response limit. Model output is treated as untrusted and accepted only in a narrow JSON shape; generated material remains a suggestion. If disabled or unavailable, the local assessment remains available.

## Local records and limits

SQLite stores successful responses, model names, request times, reported token counts and estimated costs. Database backups include those records. The private JSON export includes AI preferences, profiles, listings and application history. Clearing the workspace erases its cache and usage records. The provider's own terms govern its retention of submitted data.

CV and listing text can be incomplete, misleading or adversarial. Model output cannot prove a qualification, license, work authorization, vacancy status, or legal eligibility. Inspect the original CV evidence and job listing before saving or acting on suggestions.

## Optional alert email

In **AI and alerts**, select alert categories and enable email after configuring `JOBINTEL_SMTP_HOST`, `JOBINTEL_SMTP_FROM`, and `JOBINTEL_SMTP_TO`. The default port is 465; `JOBINTEL_SMTP_USER` and `JOBINTEL_SMTP_PASSWORD` are optional. The app uses SMTP over implicit TLS with certificate validation. Set these values in the environment of the CLI `tick` or `worker` process as well as Streamlit, and keep **Record local job and status alerts** enabled. Email is sent only by a tick/worker and only for future alerts after opt-in. A digest includes the alert category, employer, title and listing URL. It excludes CV text and application notes. Delivery outcomes appear in settings, and alerts remain on the dashboard when delivery is failed or ambiguous. A batch with an ambiguous outcome is not automatically retried, to avoid duplicate email.
