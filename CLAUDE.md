# Internship Hub

A local web app for finding and applying to Singapore tech internships. It has a daily scraper, a dashboard, browser agents that fill application forms, resume and cover-letter tailoring, a recruiter contact finder and outreach email drafts. It runs only on the owner's laptop (Windows, with Anaconda installed). Nothing is hosted.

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

:: self-tests (must print "all tests passed")
.venv\Scripts\python tests\test_core.py
```

To set up by hand, `python -m venv .venv` works with the Anaconda Python. Then run `.venv\Scripts\pip install -r requirements.txt` and `.venv\Scripts\python -m playwright install chromium`.

Environment overrides:
- `IHUB_PORT` and `IHUB_HOST`
- `IHUB_DATA_DIR`: point it at a temporary folder when testing so the real `data/` is left alone
- `IHUB_BROWSER_PATH`

To check the agents safely, send one to the demo form `http://127.0.0.1:8765/demo/posting.html` (served from `tests/mock_site/`). Never test against a real company's application.

Windows auto-start: `scripts\autostart_windows.bat` creates a Task Scheduler entry ("Internship Hub") that runs `pythonw run.py --no-browser` at logon. The log goes to `data\server.log`. The `.bat` files must keep CRLF line endings.

## Layout

```
app/
  main.py          FastAPI routes (pages + /api/*), lifespan, scheduler
  config.py        paths, host/port, loads .env
  db.py            schema, migrations, query helpers
  settings.py      default settings/profile (keywords, timeframe, sources, sensitive categories)
  matching.py      keyword matching, Singapore location filter, internship period parsing, expired/out-of-timeframe status
  scrapers/        sources.py (MyCareersFuture, Greenhouse, Lever, Ashby, SmartRecruiters, SimplifyJobs), companies.py seeds, pipeline in __init__.py
  documents.py     job descriptions, resume tailoring, cover letters, voice profile, DOCX/PDF export
  llm.py           provider dispatch: Gemini (default, model fallbacks) or Claude
  contacts.py      recruiter/HR contact finder
  outreach.py      email drafts, Gmail/mailto links, SMTP send
  agent/           browser.py (launch), fields.py (form extraction, sensitive-field rules), runner.py (agent queue and flow)
templates/         Jinja pages: jobs, job, agents, contacts, emails, profile, settings, base
static/            app.js (API helpers, SGT date formatting), app.css
tests/             test_core.py and mock_site/ (demo posting + application form)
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
5. **API keys and secrets live only in `.env`** (`GEMINI_API_KEY`, optional `GEMINI_MODEL`, `ANTHROPIC_API_KEY`, `AI_PROVIDER`, `TAVILY_API_KEY`, `BRAVE_API_KEY`, `SMTP_*`).
   - Never add a key field to the UI.
   - Never store keys in the DB.
   - Never return keys from the API.
   - Never commit `.env`.
6. **No scraping of LinkedIn, Indeed, Glassdoor or JobStreet** (their terms forbid it). The contact finder uses only:
   - the posting
   - the company's own website
   - search-API results (titles and snippets)

   For LinkedIn it gives manual search links the user opens themselves.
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

## Not yet tested (verify on the owner's laptop)

The app was built in a sandbox whose network blocked these services, so they have never run for real:
- Live responses from MyCareersFuture, Greenhouse, Lever, Ashby and SmartRecruiters. Only the SimplifyJobs feed was reached. Check **Settings → Recent scrapes** for errors after the first scrape. The MCF request body (`POST /v2/search`) is the most likely to need adjusting.
- Real Gemini calls (no key in the sandbox): JSON-schema output, `thinking_level` config, and the model-fallback and error handling in `app/llm.py`.
- Tavily/Brave web search, and fetching real company websites in `app/contacts.py`.
- SMTP sending through Gmail with an app password (`app/outreach.py`).
- Playwright's bundled Chromium. The sandbox used system Chrome (`channel="chrome"`), and the code falls back to chrome/msedge.
- Windows-specific paths: `setup_windows.bat`, `start_windows.bat`, the auto-start Task Scheduler script, and the Proactor event-loop fix in `agent/browser.py`.
- Agents on real ATS sites (Workday, Greenhouse, Lever, etc.). They were only exercised on `tests/mock_site`.
