# Platform architecture

The first deployment serves one person on their own computer. Streamlit handles profile review, search configuration, discovery, exploration, and application tracking. A command-line entry point runs discovery independently of the browser. Both use the same job records, source adapters, assessment rules, and SQLite store.

## Data flow

1. Read a TXT, text-based PDF, or DOCX locally. Limit uploads to 5 MiB and extracted text to 180,000 characters. PDF and DOCX parsing run in a separate process with a 15-second timeout and a 512 MiB memory limit. Windows applies a job-object memory limit. PDFs allow 80 pages. DOCX packages allow 512 entries and 20 MiB of uncompressed content. [Windows job-object limits](https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-jobobject_extended_limit_information)
2. Preserve original text and section labels. Extract literal entries into editable fields including prior roles, experience, skills, transferable competencies, credentials, and education. Ambiguous text remains available to review. The user saves a version and chooses the active profile.
3. Generate search terms from requested roles, career goals, and optionally reviewed titles, specializations and skills. Save the actual terms with the run. Public board adapters retrieve employer listings. Local filters then apply. User-entered terms can match posting text. For a CV-expanded search, require one match in the title or structured required skills, or two matching terms in the posting text. Employer, location, arrangement, and salary constraints apply separately. Exclusions take precedence.
4. Normalize each vacancy with its employer, source identity, original URL, observed dates, and advertised fields. Keep collection provenance and application history in SQLite. The store reconciles repeated observations against source identity and canonical vacancy links. Fetch failures need an explicit run outcome before any lifecycle changes.
5. Compute suitability from the active profile and preferences. Keep source text, published compensation, normalized amounts, criterion contributions, and unresolved restrictions distinguishable. Dashboard, reports, and scheduled runs consume the same assessment function.

## Decision rules

| Decision | Evidence and behavior |
| --- | --- |
| Skills and experience | Give credit for reviewed skills named in structured requirements, explicit experience phrases, and prior titles. An unstructured listing can earn partial credit for exact skill mentions. |
| Transferability and progression | Check competencies the candidate identified as transferable against the listing. Compare the vacancy title with the candidate's stated career targets. |
| Weighted score | Default weights are 30/25/15/15/10/5 for skills, experience, transferable skills, compensation, eligibility and progression. Retain the full denominator when evidence is sparse. Each criterion returns a fraction and its weight. Users can set a weight to zero. |
| Hard gates | Evaluate explicit residence, work authorization, sponsorship, mandatory credentials and qualifications, office attendance and relocation. A documented conflict takes precedence over the fit score. Missing qualification evidence and unresolved source statements enter eligibility review. Country matches use ISO identifiers and explicit aliases. Remote arrangements alone provide no residence evidence. |
| Verification | A reviewed listing can set `eligibility_complete` after its source restrictions have been checked. Verified Eligible requires affirmative evidence, satisfaction of known gates, and this completeness flag. Candidate declarations support a profile comparison. Licensing-board verification requires independent evidence. |
| Salary | Preserve advertised amounts, source and confidence. Annualize monthly pay using 12 months and hourly pay using an explicit assumption of 2,080 hours/year. Compare across currencies only with a supplied exchange rate and retain its provenance. An overlapping range can meet a floor. A lower-bound-only range below the floor remains uncertain. The user chooses whether to retain unknown salaries. |

The source-review record includes its evidence and a fingerprint of the vacancy. A change to the stored listing makes the review stale. The local exchange-rate cache records ECB publication dates. Optional AI features require explicit configuration, UI consent, and budgets. Refer to the project status for the verification record.

## Incremental implementation and verification

1. Establish profile review, SQLite storage, a public board connector, evidence-based scoring, editable search preferences, and CSV export. Verify one complete local discovery run and a repeat run against the same board.
2. Extend discovery with separately documented source adapters, source-specific fixtures, identity reconciliation and failure handling. Confirm live network behavior independently from offline tests.
3. Add dated exchange-rate observations, compensation comparisons, and additional eligibility evidence. Introduce semantic extraction or query expansion behind an optional runtime adapter with consent, audit records, caching, and spending limits. Deterministic processing runs locally without a model service.
4. Extend analysis and exports, and exercise scheduling, backups, lifecycle changes, and tracking from the normal UI and CLI entry points. Test that profile edits affect existing matches on reassessment.
5. Before a shared deployment, add authenticated ownership, per-user storage boundaries and retention controls. The local application relies on operating-system access to its data directory.

The parser reads selectable text and Word body content. Scans and unsupported layouts can be entered manually. Source statements about law, language requirements, office attendance, visa sponsorship, and licensing can require human review. The score measures documented alignment, so sparsely described vacancies can receive low scores.
