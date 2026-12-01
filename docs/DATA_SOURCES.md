# Job data sources

## Search across job sites

The Overview search uses the terms entered in that field. Dealls and Loker.id receive role or skill keywords. Loker.id can also receive a supported city. The app follows pagination on Dealls, Loker.id and Karirhub within each source's time limit. Karirhub matches role terms against the titles and employers on its recent domestic vacancy cards. Results retain the partner attribution on each card, including Glints TapLoker or Kalibrr Indonesia when present. [Loker.id](https://www.loker.id/) · [Karirhub domestic vacancies](https://karirhub.kemnaker.go.id/lowongan-dalam-negeri/lowongan)

SmartRecruiters searches published postings from Grab, Cermati.com, Carousell Group, Bosch Group, NielsenIQ and Devoteam. The search also fetches the public boards of GoTo Group, Xendit, aCommerce and StraitsX and matches their listings locally. These boards require no source setup for Overview search. A supported Indonesian city or country term such as Jakarta or Indonesia narrows employer postings to Indonesia. Otherwise the employer search covers the locations available on those boards. City, remote and hybrid filters require evidence in the listing data. Check the source listing for cross-border eligibility. [SmartRecruiters public Posting API](https://developers.smartrecruiters.com/reference/v1listpostings)

Overview web discovery sends the query to the FreeSerp web search API by default, which supplies at most 100 candidates per query. If `JOBINTEL_BRAVE_SEARCH_KEY` is set, Brave Search is used instead and may charge for requests. Search results are leads, and public listing pages are checked for structured job data where accessible. A page status indicates when a listing is unavailable or its data cannot be retrieved. Providers may restrict access, impose page limits or time out. [FreeSerp API](https://freeserp.ai/docs.php) · [Brave Search API](https://api-dashboard.search.brave.com/app/documentation/web-search)

Search results show source links and available previews. Open the listing to verify that it is current and review the employer, compensation and requirements before saving it to Job Explorer. The saved CV and profile stay on the computer.

## Public discovery feeds

Public discovery fetches jobs from multiple employers without API keys or employer board slugs. Arbeitnow and Jobicy receive fixed feed requests and pagination parameters. Himalayas and Get on Board receive up to two public occupation labels chosen locally. The CV document, contact details and free-form CV text stay on the computer.

| Source | Coverage | Refresh behavior |
| --- | --- | --- |
| [Get on Board](https://www.getonbrd.com/) | Searchable openings across employers, including on-site, hybrid and remote roles in Latin America. | Up to two first pages per run, using conditional revalidation. The opportunity views hide listings after 24 hours without source confirmation. Tracked applications retain a reference. [Public API](https://www.getonbrd.com/api-doc) |
| [Himalayas](https://himalayas.app/jobs) | International remote roles. Listings retain the publisher's location restrictions, pay period and expiry date when supplied. | Each run checks the first results page for up to two public occupation titles, or the newest page when there is no recognized title. The client revalidates against the provider when cached response validators are available. [API documentation](https://himalayas.app/docs/remote-jobs-api) |
| [Arbeitnow](https://www.arbeitnow.com/) | Recent vacancies across multiple industries in Europe, including remote listings. Job pages may be on regional Arbeitnow sites. | Up to two pages per refresh. The workspace reuses the snapshot for one hour. [API documentation](https://www.arbeitnow.com/blog/job-board-api) and [terms](https://www.arbeitnow.com/terms/). |
| [Jobicy](https://jobicy.com/) | Recent remote roles across multiple industries. Some specify eligible regions or countries in the source listing. | Up to three pages of 100 listings from a seven-day publication window. The workspace reuses the snapshot for 30 minutes. Apply links open Jobicy. [API documentation and fair use](https://jobicy.com/jobs-rss-feed). |

Coverage varies over time. A job's disappearance from a bounded feed or from Jobicy's publication window leaves its current availability unknown. Review the provider listing before applying. Arbeitnow's remote flag identifies remote listings. When the flag is false, the distinction between on-site and hybrid work remains unknown. Jobicy's geographic labels can include broad regions, so the app retains them for review. Feed descriptions may omit salary, work authorization, and eligibility requirements.

## Indonesia job discovery

Open **Search Preferences → Sources and import → Find jobs in Indonesia**. **Add Indonesia employer boards** enables automatic refresh of the following official public employers' boards. The dashboard and CLI use the same settings, request limits, and preferences. The boards cover multiple countries. Set **Target locations** to `Indonesia` and any city names you want to match, such as `Jakarta, Tangerang, Surabaya`. Some listings use a city name alone.

| Employer | Public board |
| --- | --- |
| GoTo Group | [Lever](https://jobs.lever.co/GoToGroup) |
| Xendit | [Greenhouse](https://job-boards.greenhouse.io/xendit) |
| aCommerce | [Greenhouse](https://job-boards.greenhouse.io/acommerce) |
| StraitsX | [Greenhouse](https://job-boards.greenhouse.io/straitsx) |

The same panel links to candidate searches at [LinkedIn Jobs](https://www.linkedin.com/jobs/search/?location=Indonesia), [Jobstreet](https://id.jobstreet.com/jobs), [Glints](https://glints.com/id/en/opportunities/jobs/explore), [Kalibrr](https://www.kalibrr.id/home/all-jobs), [Karirhub Kemnaker](https://karirhub.kemnaker.go.id/lowongan-dalam-negeri/lowongan), [Indeed Indonesia](https://id.indeed.com/), and [Loker.id](https://www.loker.id/). Save a vacancy you find with **Add one job manually** or **Import CSV**. For LinkedIn, Jobstreet, Glints and Kalibrr, save the page as HTML and use **Add listings from saved job-board pages** on Overview to add vacancies to the current results. LinkedIn's documented partner API publishes jobs. Jobstreet requires permission for automated collection. No public read API for Glints or Kalibrr was verified. [LinkedIn Job Posting API](https://learn.microsoft.com/en-us/linkedin/talent/job-postings/api/overview) · [Jobstreet website terms](https://id.jobstreet.com/terms/en) · [Kalibrr Indonesia site migration](https://jobseekerkit.kalibrr.com/post/jobseekers-user-guide-mengakses-kalibrr-id-september-2026)

## Employer boards

**Occupation vocabulary.** Outbound keyword searches use entries from the O*NET 30.0 Database, developed by the U.S. Department of Labor, Employment and Training Administration, and used under CC BY 4.0. The bundled `reported_titles.txt` contains the distinct reported job titles, sorted, with codes and survey metadata removed. The vocabulary selects search terms only. Local matching can also use titles, skills and phrases outside this vocabulary. [O*NET source file](https://www.onetcenter.org/dl_files/database/db_30_0_text/Sample%20of%20Reported%20Titles.txt) · [License](https://creativecommons.org/licenses/by/4.0/)

For direct coverage of a specific employer, add the board slug from its public ATS careers page under **Search Preferences**. The board requests contain the configured slug and provider-side pagination or display options.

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

Board and public-feed requests count toward the configured research run's shared HTTP request and elapsed time limits. An unexpired public-feed snapshot is served from the workspace cache without a request. The connector caps each board at 1,000 rows and each feed or board refresh at 30 seconds, with a six-second maximum socket timeout and a 12 MiB cap per response. Requests to the same ATS host are paced at a minimum interval of half a second. Jobicy requests are at least one second apart. Lever reads at most 100 jobs per page and checks for overlap and truncation. Greenhouse and Ashby use bulk responses.

The connector retries transient network errors and status codes such as HTTP 503 up to two times as the budget permits. When a provider sends HTTP 429, the connector honors the provider's retry time and may defer the board to a later refresh. Requests use fixed provider HTTPS endpoints, with redirects disabled.

| Failure | What you can check |
| --- | --- |
| Board not found or restricted | Confirm the board slug, public accessibility, and Lever region. |
| Rate limited or unavailable | Wait for the provider's cooldown or refresh at a later time. |
| Invalid response or response limit | Check that the careers board still provides public postings. The connector rejects incomplete or inconsistent snapshots. |
| Shared request or runtime limit | Increase the run budget or configure fewer boards per run. |
| Network error or board timeout | Check connectivity and retry when the provider responds reliably. |
