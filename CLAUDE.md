# KiasuIntern

A local web app for finding and applying to Singapore tech internships. It has a daily scraper, a dashboard, a Job Tracker that holds everything about each job (tailored resume and cover letter, outreach emails, contacts, status, Gmail reply alerts), and optional browser agents that fill application forms. It runs only on the owner's laptop (Windows, with Anaconda installed). Nothing is hosted.

`README.md` is the user-facing setup guide. Keep it in sync when behaviour or setup changes.

## Stack

- Python 3.11+, FastAPI + uvicorn, Jinja2 templates + vanilla JS (`static/app.js`, `static/app.css`), no build step.
- SQLite in WAL mode (`data/hub.db`), one connection per call (`app/db.py`). New columns are added through the `MIGRATIONS` dict in `init_db`, never by hand.
- APScheduler runs the daily scrape (default 07:30 local time) and a catch-up run at startup.
- Playwright (sync API) runs the agents, with one persistent browser profile per worker (3 workers).
- httpx, BeautifulSoup, pypdf, python-docx, python-dotenv.
- AI goes through `app/llm.py` only:
  - Google Gemini (`google-genai`) is the default.
  - Anthropic (`anthropic`) is an optional alternative, selected with `AI_PROVIDER=claude`.
- App URL: http://127.0.0.1:8765.

## Run it on Windows (Anaconda)

Run these from the project root in an Anaconda Prompt or PowerShell:

```bat
:: one-time setup (creates .venv, installs packages and Chromium, creates .env from .env.example)
setup_windows.bat

:: start the app (opens the browser)
start_windows.bat
:: or, without opening a browser:
.venv\Scripts\python run.py --no-browser

:: one scrape from the command line
.venv\Scripts\python scrape_once.py

:: self-tests (each must print "all tests passed")
.venv\Scripts\python tests\test_core.py
.venv\Scripts\python tests\test_tracker.py
.venv\Scripts\python tests\test_boards.py
.venv\Scripts\python tests\test_companies.py
.venv\Scripts\python tests\test_resume.py
```

To set up by hand, `python -m venv .venv` works with the Anaconda Python. Then run `.venv\Scripts\pip install -r requirements.txt` and `.venv\Scripts\python -m playwright install chromium`.

Environment overrides:
- `IHUB_PORT` and `IHUB_HOST`
- `IHUB_DATA_DIR`: point it at a temporary folder when testing so the real `data/` is left alone
- `IHUB_BROWSER_PATH`

To check the agents safely, send one to the demo form `http://127.0.0.1:8765/demo/posting.html` (served from `tests/mock_site/`). Never test against a real company's application.

The simulator is a separate app for harder agent tests: `.venv\Scripts\python -m simulator.run` (or `start_simulator.bat`), at http://127.0.0.1:8770.
- It has seven made-up companies whose forms follow Workday, Greenhouse, Lever, Ashby, SmartRecruiters, SuccessFactors and LinkedIn Easy Apply (flows are data in `simulator/flows.py`). Admin compares every field with the KiasuIntern profile from `/api/profile`.
- It stores only the length of sensitive answers, never the value (rule 7). Data goes in `simulator/data` (`SIM_DATA_DIR` overrides it); `SIM_PORT` sets the port and `IHUB_PORT` points it at KiasuIntern.
- Never copy a real site's branding or a real company's name into a flow.

Windows auto-start: `scripts\autostart_windows.bat` creates a Task Scheduler entry ("KiasuIntern") that runs `pythonw run.py --no-browser` at logon. The log goes to `data\server.log`. The `.bat` files must keep CRLF line endings.

## Layout

```
app/
  main.py          FastAPI routes (pages + /api/*), lifespan, scheduler
  config.py        paths, host/port, loads .env
  db.py            schema, migrations, query helpers
  settings.py      default settings/profile (keywords, timeframe, sources, sensitive categories)
  matching.py      keyword matching, Singapore location filter, internship period parsing, expired/out-of-timeframe status
  scrapers/        portals.py (MyCareersFuture, INTERNSG, Careers@Gov, gradsingapore), email_alerts.py (LinkedIn/Indeed/JobStreet alert emails),
                   jobboards.py (opt-in LinkedIn + Indeed via python-jobspy; shared pacing, status and block handling),
                   jobstreet.py (opt-in JobStreet search; all page parsing in parse_results()),
                   sources.py (Greenhouse, Lever, Ashby, SmartRecruiters + the SCRAPERS list), career_sites.py (Workday, SuccessFactors, Workable, Amazon),
                   companies.py (career sites to check, 50 suggested ones, links to check by hand), common.py, pipeline in __init__.py,
                   coverage.py (last result per company, table board_status), discover.py (finds companies from stored postings with one web
                   search each; table company_suggestions; nothing joins the scrape until the owner approves it in Settings)
  applications.py  Job Tracker; for a linked posting the status and notes live in jobs.app_status and jobs.notes (always change the status with set_job_status)
  gmail.py         read-only Gmail: OAuth sign-in, reply matching and rule-based sorting (no AI). The sign-in token is in .env
  notify.py        Windows notifications
  documents.py     job descriptions, resume tailoring (with the experience_bank table), cover letters, form answers, DOCX/PDF export
  resume_check.py  checks a tailored resume against the master: only jobs, projects and a summary may change, no new numbers; puts back missing sections
  letter_style.py  the cover letter style survey (made-up paragraph pairs) and how the AI should read the picks; used by letters, form answers and emails
  llm.py           provider dispatch: Gemini (default, model fallbacks) or Claude
  contacts.py      recruiter/HR contact finder
  outreach.py      email drafts, Gmail/mailto links, SMTP send
  agent/           browser.py (launch), fields.py (form extraction, sensitive-field rules), runner.py (agent queue and flow)
templates/         Jinja pages: jobs, job, tracker (list), tracked_job (one job, with tabs), agents, contacts, emails, profile, settings, base
static/            app.js (API helpers, SGT date formatting, status labels, agent badge), outreach.js (contacts and emails, shared by three pages), app.css
tests/             test_core.py, test_tracker.py (Gmail and web pages are faked), test_boards.py (job boards, faked), test_companies.py (coverage and suggestions, faked), test_resume.py (tailoring, experience bank, style survey; AI faked) and mock_site/ (demo posting + application form)
simulator/         separate practice app: app.py (FastAPI, port 8770), flows.py (the flows), templates/, static/
scripts/           Windows/macOS auto-start and scheduled-scrape helpers
data/              runtime only (db, uploads, outputs, screenshots, browser profiles); gitignored
.env               secrets; gitignored; template in .env.example
```

## The owner's standing rules (do not change without asking)

1. **Singapore only.** The default `locations` setting is `["Singapore"]`, and postings outside it are dropped at scrape time and on rematch.
2. **Real internship dates in Singapore format** (for example "12 May 2027 – 15 Aug 2027"). Never show season labels such as "Summer 2027".
   - When a posting gives only a season, convert it to dates and mark them estimated:
     - Summer: 1 May – 31 Aug
     - Fall/Autumn: 1 Sep – 31 Dec
     - Winter: 1 Jan – 30 Apr
     - Spring: 1 Jan – 31 May
   - The user can edit dates by hand.
3. **Exact posted time in SGT** (Asia/Singapore, en-SG format), for example "16 Dec 2026, 2:12 pm SGT · 4 h ago". Keep the full timestamps that sources provide. Date-only sources show "(source gives no time)".
4. **Gemini is the default AI.** The owner is on the free Google AI Studio tier and won't pay for the Anthropic Console.
   - Default model is `gemini-3.6-flash`, falling back to `gemini-3.8-flash`, `gemini-3.5-flash-lite` and `gemini-3.1-flash-lite` on 404/429/5xx.
   - The free tier has no Google Search grounding.
5. **API keys and secrets live only in `.env`** (`GEMINI_API_KEY`, optional `GEMINI_MODEL`, `ANTHROPIC_API_KEY`, `AI_PROVIDER`, `TAVILY_API_KEY`, `BRAVE_API_KEY`, `SMTP_*`, `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GMAIL_REFRESH_TOKEN`).
   - Never add a key field to the UI.
   - Never store keys in the DB.
   - Never return keys from the API.
   - Never commit `.env`.
6. **Job boards (LinkedIn, Indeed, JobStreet) are opt-in, logged-out and slow.** The owner chose this for personal use on 21 Dec 2026, knowing these sites' terms forbid scraping.
   - Sources `indeed_search`, `linkedin_search` (both through python-jobspy) and `jobstreet_web` are off by default and switched on in Settings. On 22 Dec 2026 the owner chose to keep only Indeed on: LinkedIn and JobStreet block the app, so their jobs come from alert emails and the companies' own sites. Their postings use the source labels `linkedin_search`, `indeed_search` and `jobstreet_search`, and the same ids as the alert emails (`linkedin:<id>`), so the two merge.
   - Logged-out only: never credentials, cookies, proxies or CAPTCHA workarounds. A block (403/429/999 or a CAPTCHA page) marks the source "blocked", it is skipped for 24 h and the rest of the run carries on.
   - A random 3–10 s pause between requests, a low page cap per search, and each source runs at most every 4 hours.
   - Store only title, company, location, link, posted date and a description snippet (at most 500 characters).
   - Glassdoor is never scraped. Postings from Glints and NodeFlair still come only from their alert emails.
   - Agents and description fetching still never open these sites (`documents.no_automation`): the user applies through the link.
   - The contact finder uses only the posting, the company's own website and search-API results (titles and snippets). For LinkedIn it gives manual search links the user opens themselves.
7. **Agents never fill sensitive fields.** These are address, NRIC/FIN/passport and other IDs, date of birth, demographics, bank details and salary history, and expected salary (see `sensitive_categories`).
   - The agent asks the user in the app instead.
   - Answers are kept in memory only: never written to the DB, never sent to the AI, and no screenshots are taken while they are on the page.
   - Passwords, account creation, CAPTCHAs and consent checkboxes are left to the user.
8. **Agents stop before the final Submit** by default (`auto_submit` False). They wait for the user's review.
9. **Emails are drafts only.** The AI drafts and the user edits.
   - Sending needs an explicit click plus a confirmation dialog: `POST /api/emails/{id}/send` requires `{"confirm": true}`.
   - "Open in Gmail" and mailto are the no-setup paths.
   - Never add automatic, scheduled or bulk sending.
   - Sent emails are read-only.
10. **Keep existing workflows unchanged** when adding features. Extend them; don't redesign them unless asked.
11. **Design:** a polished sidebar + card layout. Keep new pages consistent with it.
12. **Job Tracker is the main place for a job; the agent is an optional feature.** Everything about applying for a job (resume, cover letter, contacts, emails, notes, status) goes inside its Job Tracker page, not on the posting page.
    - *Add to Job Tracker* starts no agent. *Apply with agent* adds the job to Agent Applications and Job Tracker.
    - The status `saved` is shown as "To apply" and is the tracker's first stage. Any status except `new` and `ignored` means the job is in the tracker.
    - `applications.via_agent` drives the "Applied with agent" badge. Set it only when an agent's application is submitted. A failed or cancelled agent puts the job back to "To apply".

## Not yet tested (verify on the owner's laptop)

The app was built in a sandbox whose network blocked these services, so they have never run for real:
- Job boards (rule 6), tried for real on 21 Dec 2026 with one search and one page each:
  - LinkedIn and Indeed through python-jobspy worked (10 and 19 results).
  - JobStreet returned 403 to plain HTTP (the page and the old `/api/jobsearch/v5` API) and to headless Chromium, so it shows "blocked". Its results are embedded in the search page as `window.SEEK_APOLLO_DATA` (GraphQL `jobSearchV7`); `parse_results()` was written against that shape but has only been run on test data. Do not add browser disguises or other workarounds for the block.
- Workday sites other than OCBC. Workday answered "slow down" (429) during testing. All other sources were scraped for real on 20 Dec 2026.
- Gmail: the Google sign-in, real replies, and the layout of real job-alert emails. Only tested with made-up messages (`tests/test_tracker.py`).
- Gemini's main models for resumes and letters. On 22 Dec 2026 `gemini-3.6-flash` and `gemini-3.8-flash` were overloaded (503 or no answer), so tailoring and letters were only tried for real on the flash-lite fallbacks. Resumes were good; letters sometimes overstated a detail, which is why `cover_letter` fact-checks each draft and lists what is left under "Please check".
- Brave web search, and fetching real company websites in `app/contacts.py`. (Tavily and `discover.py` were used for real on 22 Dec 2026.)
- Workable with more than two companies: it answered "slow down" (429) on 22 Dec 2026 after many checks, so `scrape_workable` stops and resumes like Workday.
- SMTP sending through Gmail with an app password (`app/outreach.py`).
- Windows scripts: `setup_windows.bat`, `start_windows.bat` and the auto-start Task Scheduler script. (The app, the agents on the demo form and the notifications do run on Windows.)
- Agents on real ATS sites (Workday, Greenhouse, Lever, etc.). They were only exercised on `tests/mock_site` and the simulator's look-alike flows (21 Dec 2026: every flow reached Submit or stopped only for sign-in or a consent box).
