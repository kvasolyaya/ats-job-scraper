# ATS scraper

Pulls every open job, with full description, from the public job-board APIs of Greenhouse, Lever, Ashby and Workable for the companies in `companies.csv`, then sorts them into filter buckets. It does not make the apply/maybe/skip call; run the vet-job-posting rules on the output for that.

Run (Python 3.8+, no installs): `python3 ats_scraper.py`
Output: `out/ats-jobs-YYYY-MM-DD.csv` (bucket, reason, seen_before, company, title, location, workplace, comp, url, ats, posted, description) and `out/summary-YYYY-MM-DD.md` (count per bucket, total and new vs job-alerts/seen-jobs.csv).

Add a company: one line in companies.csv. The slug is the part after the ATS domain in the careers URL:
- job-boards.greenhouse.io/**planetlabs** (EU boards work too)
- jobs.lever.co/**kinsta**
- jobs.ashbyhq.com/**oyster**
- apply.workable.com/**slug**

Buckets: priority_germany_berlin, europe_remote, location_unclear, gtm_engineer_maybe, commission_only (her call), europe_onsite_other, german_or_dach, excluded_industry, excluded_company, outside_europe. Off-target titles are counted, not written.

None of these APIs can search across companies, so the company list is the input. Custom career pages (Scilife, Workday) are not covered.
