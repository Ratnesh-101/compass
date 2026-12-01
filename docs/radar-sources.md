# Radar: India internship sources

Checked on 30 Nov 2026 (every URL fetched that day). The Radar only ingests sources that are public, need no key or login and whose robots.txt or terms do not forbid it.

## In use
| Source | What it gives | How |
|---|---|---|
| SimplifyJobs (GitHub) | Large intern list, filtered to India | nightly ingest with real URL verification |
| Greenhouse, Lever, Ashby company boards | India interns of about 40 companies | `radar_ats.py` |
| Oracle Recruiting Cloud public REST (Honeywell) | about 19 India intern requisitions (Bengaluru, Hyderabad) | `radar_india_extra.py` (`ORACLE_HCM_EMPLOYERS`; add any Oracle-Cloud employer) |
| Amazon Jobs search JSON (`country=IND`) | a few India interns, seasonal (Jan-Mar, Jul-Sep) | `radar_india_extra.py` |
| LFX Mentorship 2027 Term 1 | applications 3 to 16 Feb 2027 (published schedule) | programme record, status Opening Soon |
| ISRO Internship and Student Project Trainee Scheme | always-open scheme, eligibility from the official page | programme record, verified nightly |

## Researched, not added yet (ideas for later)
Digital India Corporation / NeGD internship archive (twice a year, closed on 20 Nov 2026), IASc-INSA-NASI SRFP (2027 deadline was 30 Nov 2026; URL pattern `/fellowship{YYYY}/`), Google Summer of Code public API (2027 not announced yet), Outreachy (next round usually opens in January), IIT Kanpur SURGE (2027 dates expected late January), Keka career JSON (needs a list of tenants), the open-source programme calendar `yashisrani/List-of-OpenSource-Programs` (dates second-hand).

## Rejected
Internshala, LinkedIn, Naukri, Indeed, Glassdoor, Wellfound (terms forbid scraping); AICTE internship portal (listings only via `/api/`, disallowed by robots.txt); PM Internship Scheme and MeitY intern portal (login); Workday job sites (site terms forbid data mining); Google Careers results (robots.txt).
