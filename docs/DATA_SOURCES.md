# Job data sources

Add the board slug from an employer's public ATS careers page under **Search Preferences**. Refresh checks only the configured boards. Public requests contain the board slug and provider-side pagination or display options.

| Source | Where to find the slug | Fields available |
| --- | --- | --- |
| Greenhouse | The board slug in `job-boards.greenhouse.io/{slug}` or `boards.greenhouse.io/{slug}` | Employer, title, locations, first publication date, listing URL, and full description. Structured salary is unavailable through the bulk endpoint. |
| Lever | The site name in `jobs.lever.co/{slug}` | Title, locations, primary workplace type, commitment, seniority, listing URL, description sections, and structured salary when provided. The posting creation time is identified separately from a publication date in the source evidence. |
| Lever (EU) | The site name in `jobs.eu.lever.co/{slug}` | The same fields as Lever on the EU endpoint. |
| Ashby | The jobs page name in `jobs.ashbyhq.com/{slug}` | Title, locations, workplace and employment type, last publication date, listing URL, and single-tier salary when explicitly published. |

Lever and Ashby use the slug as the employer label when the API has no separate name. A posting's locations describe the role. The sources leave geographic eligibility, work authorization, education, certifications, and other hard requirements blank when the feed offers no reliable structured evidence. The record retains the source URL and the provider's description for review. Ashby compensation across multiple tiers remains unscored until applicable terms can be established. Ashby unlisted postings and Greenhouse general-interest prospect posts are excluded.

Provider documentation is available from [Greenhouse Job Board API](https://docs.greenhouse.io/job-board.html), [Lever Postings API](https://github.com/Lever/postings-api), and [Ashby Job Postings API](https://developers.ashbyhq.com/docs/public-job-posting-api).

## Manual listings and CSV import

You can enter a listing URL with a title and employer or import those fields from UTF-8 CSV. Imports accept a UTF-8 byte-order mark. Listing references must use HTTPS and are stored as **Unverified**. The application sends no request to the referenced URL during validation.

```csv
title,employer,url,location,arrangement,salary_min,salary_max,currency,period,required_skills,eligible_countries
Research Associate,Example Employer,https://example.org/careers/123,Canada,Remote,70000,90000,CAD,annual,Excel|SQL,Canada
```

The required headers are `title`, `employer`, and `url`. Optional headers are `description`, `location`, `arrangement`, `salary_min`, `salary_max`, `currency`, `period`, `posted_at`, `deadline`, `employment_type`, `seniority`, `industry`, `timezone`, `required_skills`, `mandatory_credentials`, `eligible_countries`, `required_work_authorizations`, `required_experience`, `required_education`, `other_restrictions`, `visa_sponsorship`, `relocation_required`, and `eligibility_complete`.

- Use vertical bars inside list fields. Include only countries that the listing explicitly permits applicants to live in. Use `required_work_authorizations` for countries where the applicant must already have a right to work.
- Optional `benefits` and `working_hours` are lists. Use `occupation`, `specialization`, `country`, `region` and `city` when the listing provides those details. `salary_basis` accepts Gross or Net. `pay_relationship` accepts Employee or Contractor. Leave unspecified terms blank.
- Use `Remote`, `Hybrid`, `Onsite`, or `Unknown` for arrangement. Enter dates as `YYYY-MM-DD` or an ISO timestamp.
- For compensation, enter at least one numeric bound, a three-letter currency code, and `annual`, `monthly`, or `hourly` for the period. Leave those fields blank if the listing does not establish them.
- Set `visa_sponsorship` and `relocation_required` to `true` or `false` if the listing specifies them. A blank value means unknown.
- Use `eligibility_complete=true` only after independently confirming that the imported fields capture all the listing's eligibility requirements. The listing keeps its unverified source label.
- A CSV can contain up to 1,000 listings and 2 MiB. If a row fails validation, the import returns the offending line and keeps the batch out of the store.

## Refresh limits and failures

The store first matches provider posting IDs scoped to the employer board. It also links canonical listing URLs across sources. When URLs differ, a shared employer requisition ID needs corroboration from the employer, title, location and description. CSV imports accept the optional `requisition_id` column. Distinct IDs on the same ATS board remain separate. Linked sources retain their own records and change history.

Each board counts toward the configured research run's shared HTTP request and elapsed time limits. The connector also caps each board at 1,000 rows and 30 seconds, with a six-second maximum socket timeout and a 12 MiB cap per response. Requests to the same ATS host are paced at a minimum interval of half a second. Lever reads at most 100 jobs per page and checks for overlap and truncation. Greenhouse and Ashby use bulk responses.

The connector retries transient network errors and status codes such as HTTP 503 up to two times as the budget permits. When a provider sends HTTP 429, the connector honors the provider's retry time and may defer the board to a later refresh. Requests use fixed provider HTTPS endpoints, with redirects disabled.

| Failure | What you can check |
| --- | --- |
| Board not found or restricted | Confirm the board slug, public accessibility, and Lever region. |
| Rate limited or unavailable | Wait for the provider's cooldown or refresh at a later time. |
| Invalid response or response limit | Check that the careers board still provides public postings. The connector rejects incomplete or inconsistent snapshots. |
| Shared request or runtime limit | Increase the run budget or configure fewer boards per run. |
| Network error or board timeout | Check connectivity and retry when the provider responds reliably. |
