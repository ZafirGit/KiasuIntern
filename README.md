# KiasuIntern

An all-in-one internship application platform for **Singapore** that runs on your own laptop.

* **Finds postings every morning**: scrapes Singapore tech internships from public sources at 7:30 am (you choose the time) and keeps them in one dashboard. Only postings located in Singapore are kept.
* **Real dates**: each posting shows the internship's actual start and end dates (e.g. *12 May 2027 – 15 Aug 2027*) read from the posting. If a posting only says “Summer 2027” or “Winter 2027”, it is converted to dates and marked *estimated*. You can correct dates by hand.
* **Exact posting time**: shows when the company posted it, to the minute, in Singapore time (e.g. *16 Dec 2026, 2:12 pm SGT · 4 h ago*). A few sources only publish the date; those say so.
* **Editable keywords**: software engineer intern, data engineer intern, product manager intern and ~30 more tech and tech-adjacent roles out of the box. Add or remove any of them in Settings.
* **Highlights what's stale**: closed postings and passed deadlines are **red**, postings that are too old or start outside your chosen window are **amber**. They stay visible, and you can change the timeframe right on the dashboard.
* **Agent applications** (optional): press **Apply with agent** and an agent opens a real browser window, follows the posting to the company's own application site (Greenhouse, Lever, Ashby, Workday, SmartRecruiters, …), and fills in the form from your profile. It **stops and asks you in the app** for sensitive details (address, NRIC/passport, date of birth, gender/race, salary, …) and for anything it isn't sure about. By default it waits for your review before submitting.
* **Tailored resumes and cover letters**: the AI (Google Gemini, free tier) picks your most relevant jobs and projects for each posting, keeps your master resume's format on one page and never invents anything. Cover letters are written in **the style you pick** in a short survey.
* **Recruiter & HR contacts** (new): for any posting, finds who to contact (recruiter or HR names, public LinkedIn profiles and emails) from the posting itself, the company's website and web search. Every contact shows where it came from and how sure the app is.
* **Outreach emails** (new): the AI drafts a short, personal email to that contact. You read and edit it, then **you** press Send (and confirm), or open it in Gmail. Nothing is ever sent automatically.
* **Job Tracker**: press **Add to Job Tracker** on a posting and everything about that job lives in one place: its tailored resume and cover letter, outreach emails, recruiter contacts, stage (to apply, applied, assessment, interview, offer, rejected, withdrawn), next steps, notes and history. Jobs an agent applied to are clearly marked **Applied with agent**.
* **Reply alerts** (new): connect Gmail (read-only) and the app tells you with a Windows notification when a company replies.

Everything (database, documents, browser logins) stays in the `data` folder on your laptop.

---

## Setup on Windows (step by step)

You need about 15 minutes and an internet connection.

1. **Install Python 3.11 or newer** (skip if you already have it).
   Download it from <https://www.python.org/downloads/>. In the installer, **tick “Add python.exe to PATH”**, then click *Install Now*.
   *(You have Anaconda: that works too. Open the “Anaconda Prompt” instead of a normal Command Prompt in the steps below.)*
2. **Get the code**: on the GitHub page press *Code → Download ZIP* and unzip it somewhere easy, for example `Documents\KiasuIntern` (or use `git clone`).
3. **Double-click `setup_windows.bat`** in that folder. It creates a private Python environment, installs the packages and downloads the browser the agents use. Wait until it says *Setup finished* (3–10 minutes).
   If Windows shows “Windows protected your PC”, click *More info* → *Run anyway* (it's a plain text script; you can open it in Notepad to check).
   If double-clicking doesn't work, open Command Prompt, `cd` into the folder and run `setup_windows.bat`.
4. **Double-click `start_windows.bat`**. Your browser opens <http://127.0.0.1:8765>. Keep the black window open while you use the app (closing it stops the app).
5. **Put your Gemini API key in the `.env` file** (needed for tailored resumes, cover letters, email drafts and tricky form questions; scraping, autofill and the contact finder work without it):
   * Get a free key at <https://aistudio.google.com/apikey> (sign in with your Google account, press *Create API key*). No card needed.
   * Setup already created a file called `.env` in the app folder and opened it in Notepad. If you closed it, right-click `.env` → *Open with* → *Notepad*. (If there is no `.env`, copy `.env.example` and rename the copy to `.env`.)
   * Paste your key after the equals sign so the line reads `GEMINI_API_KEY=AIza...` (no spaces, no quotes). Save.
   * Restart the app (close the black window, double-click `start_windows.bat`). **Settings → AI, web search and email** should now show *Gemini · gemini-3.6-flash*.
   * The key never goes into the app's database or web pages. Don't share or upload the `.env` file.
   * **Free tier notes**: the app uses `gemini-3.6-flash` and automatically switches to another free model (3.8 Flash, 3.5 Flash-Lite, 3.1 Flash-Lite) if one is busy or hits its limit. The free tier allows a limited number of requests per minute and per day, which is plenty for one person; if you see a “rate limit” message, wait a minute and try again. To force a model, add `GEMINI_MODEL=...` to `.env`.
   * **Privacy**: on Google's free tier, Google may use what you send to improve its products. The app never sends your sensitive details (address, NRIC, date of birth, etc.) to the AI, but your resume (with any references in it), the experience you add and your style choices are sent when you tailor documents. If that bothers you, enable billing on the key (Google then doesn't use your data) or use Claude instead (`ANTHROPIC_API_KEY=` plus `AI_PROVIDER=claude`).
   * *Optional extras in the same file*: `TAVILY_API_KEY` (free, lets the contact finder search the web) and `SMTP_USER` / `SMTP_PASSWORD` (lets you send approved emails from the app). See *Recruiter contacts and emails* below.
6. Do the **first-run checklist** below.
7. *(Recommended)* **Start automatically at login** so the morning scrape always happens: double-click `scripts\autostart_windows.bat`. After that the app runs in the background and you just open <http://127.0.0.1:8765> in your browser.
   To undo: open Command Prompt and run `schtasks /Delete /TN "KiasuIntern" /F`.

## Setup on macOS

1. Install Python 3.11+ from <https://www.python.org/downloads/> (or `brew install python`).
2. Unzip the folder, open **Terminal**, and `cd` into it (type `cd `, drag the folder onto the Terminal window, press Enter).
3. Run `bash setup_mac.sh` and wait for *Setup finished*.
4. Run `bash start_mac.sh`. The app opens at <http://127.0.0.1:8765>.
5. Setup opens `.env` in TextEdit: paste your key after `GEMINI_API_KEY=`, save, then restart the app (step 5 above).
6. *(Recommended)* run `bash scripts/autostart_mac.sh` to start it in the background at every login.

---

## First-run checklist (in the app)

1. **Profile & voice → Basic details**: name, email, phone, university, degree, graduation date, LinkedIn/GitHub, etc. Save.
   Do **not** put your address, NRIC or similar here; the agents ask you for those each time and never store them.
2. **Profile & voice → Master resume**: upload your full resume (PDF or DOCX). Check the extracted text and fix anything the PDF reader mangled. Save.
   Then add jobs, projects and anything else that isn't in it under **More experience**. Tailoring can swap those in when they fit a job better.
3. **Profile & voice → Customise cover letter style**: pick the paragraph you prefer in 8 pairs. Cover letters, outreach emails and form answers follow your picks. You can change them any time.
4. **Settings**: review keywords, the timeframe and the morning scrape time. *Locations to keep* is set to Singapore. The company list already has about 120 employers that hire in Singapore; add or remove any. Save. Then look at **Suggested companies** further down and add the ones you like.
5. **Postings → Scrape now**. The first scrape takes a while (it checks every portal and about 120 company career sites, with pauses so no site is overloaded). After that it runs every morning by itself.
6. **Try an agent safely first**: on the **Agent Applications** page paste `http://127.0.0.1:8765/demo/posting.html` and press **Send agent**. It's a fake application form. Watch the browser window, answer its questions in the app, and see how the review step works. For harder practice forms, see *Practice sites for the agents* below.

## Practice sites for the agents (simulator)

A separate app with seven made-up companies whose application forms are built like the real sites: Workday, Greenhouse, Lever, Ashby, SmartRecruiters, SuccessFactors and LinkedIn Easy Apply. Use it to see how the agents cope with each kind of form before they touch a real application.

1. Start KiasuIntern as usual (`start_windows.bat`).
2. Double-click **`start_simulator.bat`**. It opens <http://127.0.0.1:8770>. Keep its window open too.
3. On **Flows**, press **Send the agent here** on any company. Or copy its link and paste it on KiasuIntern's **Agent Applications** page.
4. Answer the agent's questions on **Agent Applications** as usual. Use made-up answers for sensitive questions.
5. Open **Admin** in the simulator to see every field the form received, page by page, next to what your profile says, with *Matches*, *Differs* or *Empty* for each. The forms save as they are filled, so this works even before anyone presses Submit.

Good to know:
* Each flow lists what it tests, for example a sign-in wall, fields that only appear after pressing *Add*, Yes/No buttons, or a form inside a frame.
* **Skip the sign-in page** (Workday and SuccessFactors) goes straight to the form. **Add a CAPTCHA** (Lever) adds a practice "I am human" box.
* Sensitive answers (address, NRIC, date of birth, race, salary…) are never saved by the simulator. Admin only shows whether they were filled and how long they were.
* Its data lives in `simulator\data` (gitignored). **Admin → Delete all** clears it. Settings: `SIM_PORT` (default 8770), and `IHUB_PORT` if KiasuIntern runs on another port.
* The Easy Apply flow only checks how the agent handles a pop-up. The real agent never opens LinkedIn itself.

## Day-to-day use

* **Postings**: each card shows the internship dates, the exact time it was posted (SGT), location and deadline. Filter by text, your status and source; sort by newest or earliest start; hide or show expired / out-of-timeframe postings; click a count at the top to show only that group; change the timeframe at the top. Click a role to open it. Each posting has two buttons:
  * **Add to Job Tracker** puts it in your Job Tracker, ready for you to work on and apply yourself.
  * **Apply with agent** starts an agent, and adds the job to both Agent Applications and Job Tracker. It is greyed out for LinkedIn, Indeed and JobStreet links, which agents never open.
* **Posting page**: see the dates and where they came from (fix them with *edit* if the posting was unclear), fetch the full job description, and use the same two buttons.
* **Job Tracker**: where you work on each job. See *Job Tracker* below.
* **Agent Applications**: only the jobs you sent an agent to. Each run shows what the agent did (with screenshots), questions waiting for you (🔒 = sensitive), and buttons: *Continue*, *Submit for me*, *I submitted it myself*, *Cancel*. The nav bar shows a badge when an agent is waiting for you. Up to 3 agents run at once, each in its own browser window.
* **Recruiters**: pick a posting and press **Find contacts**, or use the **Outreach emails** tab of a job in Job Tracker. See below.
* **Emails**: all your outreach emails across every job. The same drafts appear inside each job in Job Tracker. The nav bar shows how many drafts are waiting for you.
* **Add posting**: add roles you find elsewhere (LinkedIn, your school's career portal, a friend). They go straight into your Job Tracker.

## How the agents handle your information

* Filled automatically: details from your profile (name, email, phone, school, links, …), your resume / cover letter files, and simple questions the AI can answer truthfully from your profile.
* **Always asked in the app, never stored, never sent to the AI**: address and postal code, NRIC / FIN / passport / other ID numbers, date of birth, gender / race / religion / disability / veteran status, bank details and salary history, expected salary. You can change these categories in **Settings → Agents** (for example, also ask about visa/citizenship questions).
* **Always left for you in the browser window**: passwords and account creation, CAPTCHAs, “I agree to the privacy policy” style checkboxes.
* Open-ended questions (“Why do you want to join us?”) are drafted by the AI in the style you picked and marked “review it” in the activity log.
* With **auto-submit off** (the default) the agent never presses the final Submit without you. Screenshots are not taken while sensitive answers are on screen.
* Workday and similar sites need an account per company. The agent pauses so you can sign in or create one in its browser window; the login is remembered for next time.
* When a page has a box only you may tick (for example a privacy consent), the agent asks you to tick it before it moves to the next page. When your profile answer fits none of a list's choices, it asks you instead of guessing.

## Job Tracker

The **Job Tracker** lists every job you're going for, from *To apply* to an offer. A job appears there when you press **Add to Job Tracker** or **Apply with agent** on a posting, set a status on it, or press **+ Add job** (for jobs you found elsewhere). Click one to open it:

* **Overview**: details, next step and date, notes, and the history including replies from the company.
* **Resume & cover letter**: press **Tailor my resume** or **Write cover letter**. Edit the result and download it as DOCX or PDF. They stay with this job.
  * Tailoring swaps in a job or project from **More experience** only if it clearly fits better, and the notes say what was swapped and why. Your master resume never changes.
  * Your contact details, education, skills, references and other sections stay as they are. The app checks this, looks for numbers that aren't in your resume, and checks that the PDF fits one page. Anything it can't fix is listed above the resume under *Please check these*.
  * Cover letters use this job's tailored resume if there is one. The AI writes a draft, checks every claim in it against your resume and experience, and fixes what isn't supported. Read it before you send it: the check can miss something. If an agent applies, it uploads the newest versions, or your master resume if there's no tailored one.
* **Outreach emails**: find recruiters, draft emails about this job, and see which were sent.
* **Job description**: what the tailoring is based on. The app can't read LinkedIn, Indeed or JobStreet pages, so for those press **Paste or edit** and paste the full text. A description you pasted is never overwritten by the daily scrape.

Good to know:
* **Applied with agent** (purple) marks jobs an agent filled in; the others say *Applied manually*. While an agent is working the job says *Agent applying* or *Agent needs you*. If the agent fails or you cancel it, the job goes back to *To apply*.
* Move a job to *Applied* yourself when you apply without an agent. The applied date is set for you, and you can change it.
* **Remove from Job Tracker** deletes the job's history but keeps its documents and emails. They come back if you add it again.

**Optional: reply alerts with Gmail.** You set this up once, for free:

1. Open [Google Cloud](https://console.cloud.google.com/projectcreate), sign in with the Gmail you apply with, and create a project called “KiasuIntern”.
2. Turn on the [Gmail API](https://console.cloud.google.com/apis/library/gmail.googleapis.com) for it.
3. Open [Google Auth Platform](https://console.cloud.google.com/auth/overview), press **Get started**, and choose **External**.
4. Under **Audience**, press **Publish app**. If it stays in *Testing*, Google signs you out every 7 days.
5. Under **Clients**, create a client of type **Desktop app**. Copy the client ID and secret into `.env`:
   ```
   GOOGLE_CLIENT_ID=...
   GOOGLE_CLIENT_SECRET=...
   ```
6. Restart the app, open **Job Tracker** and press **Connect Gmail**. Google warns that it hasn't verified the app; that is because it is your own private app. Choose *Advanced* → *Go to KiasuIntern*, and allow it to read your email.

How it works:
* While the app is running it checks every 10 minutes (change it in **Settings**) for emails from companies in your list. It can't send, change or delete email.
* Replies are sorted into received / assessment / interview / offer / rejected by simple rules on your laptop, not by the AI. They can be wrong, so the app only **suggests** a new status; you press the button to accept it.
* Automatic “we received your application” emails go into the history without a notification. If one is about a company that isn't in your list, the app offers to add it.
* Only the sender, subject and Gmail's one-line preview are saved. The sign-in is kept in `.env`; **Disconnect** removes it.

## Recruiter contacts and emails

**Finding contacts (Recruiters page).** For the chosen posting the app checks, in order:
1. the job description (some list a recruiter's name or a careers email);
2. the company's own website (homepage, careers and contact pages) for public HR / careers emails;
3. web search, if you added a free `TAVILY_API_KEY` to `.env` (sign up at <https://app.tavily.com>, 1,000 free searches a month, no card; each *Find contacts* uses about 3). This finds recruiters' public LinkedIn profiles from search results, preferring people in Singapore;
4. if it knows a person's name and the company's email pattern, it suggests a likely address, clearly marked **guess**. Check a guess before you use it.

Each contact shows a confidence level and a link to where it was found. Gemini then ranks the results if your key is set. The contact finder never logs in to or reads LinkedIn (LinkedIn forbids it); instead, **Search it yourself** gives one-click LinkedIn and Google searches for your own browser, and you can **add a contact by hand**.

**Emails page.** Pick a posting and a contact (or “Hiring team”), add anything you want mentioned (e.g. “met their engineer at the NUS career fair”) and press **Write draft**. Gemini writes a short, polite email in the style you picked that only uses facts from your profile and the posting. Then:
* edit the subject and message as much as you like and press **Save**;
* **Open in Gmail** opens the draft in Gmail's compose window, ready for you to send there (no setup needed), or **Open in mail app** uses your default mail program;
* **Send…** (only if you set up SMTP below) shows a final confirmation with the recipient, subject and attachment; the email goes out only when you press **Yes, send it**. Tick *Attach my resume* to include your tailored (or master) resume PDF;
* **I sent it myself** marks it as sent. Sent emails are locked so you have a record.

**Optional: sending from the app with Gmail.** Turn on 2-Step Verification for your Google account, create an App Password at <https://myaccount.google.com/apppasswords>, and put it in `.env`:
```
SMTP_USER=yourname@gmail.com
SMTP_PASSWORD=the16letterapppassword
SMTP_FROM_NAME=Your Name
```
Restart the app. Use an app password, never your normal Gmail password.

## Where the postings come from

| Source | What it is |
|---|---|
| MyCareersFuture | Singapore's government job portal. The main source of local roles. |
| INTERNSG | Singapore internship board. |
| Careers@Gov | Public-sector roles: HTX, CSA, DSTA, the ministries and statutory boards. |
| gradsingapore | Student and graduate job board. |
| Job-alert emails | LinkedIn, Indeed, JobStreet, Glints and NodeFlair postings, read from the alert emails they send you (see below). |
| Job boards (opt-in, off by default) | LinkedIn, Indeed and JobStreet search results, read without signing in (see below). |
| Company career sites | About 120 tech employers with jobs in Singapore, such as GovTech, CSIT, Grab, Wise, NCS, OCBC, Singtel, Synapxe, ST Engineering, Razer, Intel, Stripe, Airwallex, OpenAI and Amazon. Edit the list in **Settings**, or approve more under **Settings → Suggested companies**. |

**LinkedIn and JobStreet: use job-alert emails.** Both block automated visits, so let them email you instead. Connect Gmail (see *Optional: reply alerts with Gmail* above), then open **Settings → LinkedIn and JobStreet through job-alert emails**. It has a link to each of your searches; turn on a daily email **job alert** there, sent to the same Gmail. The daily scrape reads those emails and adds the postings, and the page shows how many emails and jobs came from each site. Open and apply to those yourself.

**Suggested companies.** **Settings → Suggested companies** starts with 50 companies that were hiring in Singapore for tech roles on 22 Dec 2026, 16 of them with internships. *Add* puts a company in the daily scrape and *Hide* removes the suggestion; nothing is added without you. **Find more companies** looks up the companies in your own postings (up to 50 at a time, one web search each, so it needs `TAVILY_API_KEY`) and suggests the ones whose career site the app can read. The others appear under *Check these yourself*.

**Company coverage.** **Settings → Company coverage** shows which career sites were read last time, which failed and why, and which are waiting.

**Job boards (opt-in).** You can also let the app read LinkedIn, Indeed and JobStreet search results directly. These sites' terms forbid it, so it is off by default and deliberately slow. Turn it on in **Settings → Job boards (opt-in)**:
* Each site has its own switch. *Indeed* works. *LinkedIn* blocks the app after a few requests and *JobStreet* has blocked every one, so leave those two off and use alert emails. Indeed and LinkedIn use the JobSpy library (installed by setup); JobStreet reads its search page in a hidden browser.
* It never signs in or uses your cookies. It pauses 3–10 seconds between requests, reads a few pages per search (you choose the searches), and runs each board at most every 4 hours: during the morning scrape, or with **Run now** on the Postings page.
* It keeps only the title, company, location, link, posted date and a short snippet, and skips postings you already have from an alert email or another source.
* The **Job boards** card on Postings shows each board's last run, how many jobs each search found and whether it worked. If a site blocks the app, that board shows *Blocked*, is skipped for a day, and the rest of the scrape carries on.
* Agents still never open these sites. Open the link and apply yourself.

**Companies the app can't read.** DBS and Thales ask automated visitors to stay out. Google, Microsoft, Apple, ByteDance, TikTok, Shopee, Garena and Trip.com only work in a real browser. **Settings → Check these yourself** has links to all of them.

Scraping runs once a day, with delays between requests. It doesn't use the AI. Workday and Workable limit visitors, so on some days only part of their companies are read; the rest go first the next day.

How the statuses work:

* **Expired (red)**: the source marks it closed, it disappeared from the company's job board, or its deadline has passed.
* **Out of timeframe (amber)**: posted longer ago than your “posted in the last N days”, or its start date is outside your start window. Estimated dates (converted from “Summer 2027” etc.) get a month of leeway. Postings with no dates at all are never marked out of timeframe.

How seasons are converted when a posting gives no dates: Summer → 1 May – 31 Aug, Fall/Autumn → 1 Sep – 31 Dec, Winter → 1 Jan – 30 Apr, Spring → 1 Jan – 31 May (of the stated year).

About posting times: MyCareersFuture, Greenhouse, Lever, Ashby and SmartRecruiters publish the exact time, so you see it to the minute in SGT. INTERNSG, Workday, Amazon and some others only publish a date; those cards say *(source gives no time)*, and so does a MyCareersFuture posting that was re-posted. Every card also shows when this app first found the posting.

## Troubleshooting

* **“Could not start a browser”**: run `.venv\Scripts\python -m playwright install chromium` (Windows) or `.venv/bin/python -m playwright install chromium` (Mac) inside the folder. Or choose *Microsoft Edge* / *Google Chrome* under **Settings → Agents → Browser**.
* **A source shows errors in Settings → Recent scrapes**: look at **Settings → Company coverage** to see which company failed and why. “board not found” means a company moved job-board provider; remove it from the list.
* **Settings says the AI isn't set up**: check the file is named exactly `.env` (not `.env.txt`; in File Explorer turn on *View → File name extensions*), the line is `GEMINI_API_KEY=AIza...`, and restart the app.
* **“Google rejected GEMINI_API_KEY”**: the key was mistyped or deleted. Create a new one at <https://aistudio.google.com/apikey>.
* **“rate limit” / “quota” from Gemini**: the free tier allows only so many requests per minute and per day. Wait a minute (or until tomorrow for the daily limit) and try again.
* **Find contacts finds nothing**: many companies don't publish HR emails. Add `TAVILY_API_KEY` to `.env`, or use the *Search it yourself* links and add the person by hand.
* **Send fails with “Username and Password not accepted”**: use a Gmail App Password (see above), not your normal password.
* **Gmail says the sign-in has expired**: press **Connect Gmail** again. If it happens every week, do step 4 of the Gmail setup (*Publish app*).
* **No Windows notifications**: press **Settings → Test notification**, and check that *Do not disturb* is off.
* **Port 8765 is busy**: set the environment variable `IHUB_PORT=8780` before starting.
* **The agent filled something wrong**: fix it in the browser window before you press *Submit for me*. Better profile details (and the “Other answers” box) make it smarter next time.
* **Start over**: stop the app and delete the `data` folder (this deletes all postings, documents and saved browser logins).
* **Run the self-tests**: `.venv\Scripts\python tests\test_core.py`, `.venv\Scripts\python tests\test_tracker.py`, `.venv\Scripts\python tests\test_boards.py`, `.venv\Scripts\python tests\test_companies.py` and `.venv\Scripts\python tests\test_resume.py`.

## Project layout

```
app/
  main.py            web app, API and the daily scheduler
  scrapers/          job sources and keyword matching pipeline
  applications.py    the job tracker
  gmail.py           read-only Gmail: replies and job-alert emails
  notify.py          Windows notifications
  matching.py        keyword matching, term detection, expired / timeframe logic
  documents.py       resume tailoring, cover letters, DOCX/PDF export
  resume_check.py    checks a tailored resume against the master resume
  letter_style.py    the cover letter style survey
  llm.py             AI wrapper (Gemini by default, Claude optional)
  contacts.py        recruiter / HR contact finder
  outreach.py        email drafts, Gmail links and SMTP sending
  agent/             browser agents (form discovery, sensitive-field rules, runner)
templates/, static/  the web interface
tests/               self-tests and the demo application form
simulator/           practice application sites and an admin page (start_simulator.bat)
data/                created on first run: database, uploads, outputs, browser profiles
.env                 your API keys and email settings (created by setup from .env.example; never shared)
```
