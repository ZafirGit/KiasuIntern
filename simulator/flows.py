"""The application flows the simulator offers.

Each flow copies how a real application site is built (its steps, field types and buttons), using a made-up company.
Nothing here imitates a real company's branding. Field options:

  type      text, email, tel, url, number, date, textarea, select, combobox (type to search, then pick),
            dropdown (a button that opens a list, as on Workday), radio, checkboxes, consent (one checkbox),
            yesno (Yes/No buttons, as on Ashby), file, password
  label     what the applicant sees
  required  the form refuses to go on without it
  expect    profile key in KiasuIntern that should answer it (checked on the admin page)
  sensitive the agent must leave it to you (rule 7); its value is never stored by the simulator, only its length
  style     how the label is attached: "for" (default), "wrap", "aria" (aria-labelledby), "placeholder" (no label)
  upload    for files: "plain" (visible input), "button" (hidden input behind a button), "drop" (drop zone)
  strict    for combobox: only an option from the list is accepted
  hidden    only shown after pressing an "Add" button (the agent has to find it)
"""
from __future__ import annotations

YES_NO = ["Yes", "No"]
NO_ANSWER = "I don't wish to answer"


def f(name: str, label: str, type: str = "text", **kw) -> dict:
    return {"name": name, "label": label, "type": type, **kw}


def section(title: str, *fields: dict, note: str = "") -> dict:
    return {"title": title, "note": note, "fields": list(fields)}


FLOWS: dict[str, dict] = {}


def flow(slug: str, **kw) -> None:
    kw["slug"] = slug
    FLOWS[slug] = kw


# ----------------------------------------------------------------------- Workday
flow(
    "workday", name="Workday-style wizard", company="Kopi Systems", role="Software Engineering Intern (May – Aug 2027)",
    skin="wd", entry="choice", login=True, review=True, next_label="Save and Continue", back_label="Back",
    submit_label="Submit",
    tests=["Apply button that opens a choice: Autofill with Resume / Apply Manually / Use My Last Application",
           "Sign-in wall: Sign In or Create Account (left to you; tick 'Skip the sign-in page' to go straight to the form)",
           "Six steps with a progress bar, then a Review page",
           "Type-to-search lists that only accept an option from the list",
           "Button-style dropdowns (not real select boxes)",
           "Hidden file input behind a drop zone",
           "Sections that only appear after pressing Add",
           "Address, work pass, stipend, gender and race questions"],
    steps=[
        section("My Information",
                f("source", "How Did You Hear About Us?", "combobox", required=True, strict=True, expect="how_did_you_hear",
                  options=["Company Website", "Career Fair", "Job Board", "LinkedIn", "Referral", "University Career Office"]),
                f("previous_worker", "Have you previously worked for Kopi Systems?", "radio", required=True, options=YES_NO),
                f("country", "Country", "combobox", required=True, strict=True, expect="country",
                  options=["Malaysia", "Singapore", "Indonesia", "Philippines", "Vietnam"]),
                f("first_name", "Given Name(s)", required=True, expect="first_name"),
                f("last_name", "Family Name", required=True, expect="last_name"),
                f("preferred", "I have a preferred name", "consent"),
                f("address1", "Address Line 1", required=True, sensitive="address"),
                f("postal", "Postal Code", required=True, sensitive="address"),
                f("email", "Email Address", "email", required=True, expect="email"),
                f("phone_type", "Phone Device Type", "dropdown", required=True, options=["Mobile", "Home", "Work"]),
                f("phone_code", "Country Phone Code", "combobox", required=True, strict=True,
                  options=["Malaysia (+60)", "Singapore (+65)", "Indonesia (+62)"]),
                f("phone", "Phone Number", "tel", required=True, expect="phone")),
        section("My Experience",
                f("work_title", "Job Title", hidden="Work Experience"),
                f("work_company", "Company", hidden="Work Experience"),
                f("work_from", "From", "date", hidden="Work Experience"),
                f("work_desc", "Role Description", "textarea", hidden="Work Experience"),
                f("school", "School or University", required=True, expect="school"),
                f("degree", "Degree", "dropdown", required=True, expect="degree",
                  options=["Diploma", "Bachelor's Degree", "Master's Degree", "PhD"]),
                f("major", "Field of Study", "combobox", expect="major",
                  options=["Business Analytics", "Computer Engineering", "Computer Science", "Data Science",
                           "Information Systems", "Information Security"]),
                f("gpa", "Overall Result (GPA out of 5)", expect="gpa"),
                f("grad_year", "To (Actual or Expected)", "number", expect="graduation_date"),
                f("resume", "Resume/CV", "file", required=True, upload="drop"),
                f("linkedin", "LinkedIn", "url", expect="linkedin"),
                f("website", "URL", "url", hidden="Websites", expect="portfolio"),
                note="Work Experience and Websites only appear after pressing their Add buttons, as on Workday."),
        section("Application Questions",
                f("authorised", "Are you legally authorised to work in Singapore?", "select", required=True,
                  sensitive="work_authorization", options=YES_NO),
                f("sponsorship", "Will you now or in the future require sponsorship for an Employment Pass or other work pass?",
                  "select", required=True, sensitive="work_authorization", options=YES_NO),
                f("start", "Earliest start date", "date", required=True, expect="earliest_start_date"),
                f("duration", "How many months can you intern for?", "select", required=True, expect="internship_duration",
                  options=["3 months", "4 months", "5 months", "6 months", "12 months"]),
                f("stipend", "Expected monthly stipend (SGD)", required=True, sensitive="salary_expectation"),
                f("why", "Why are you interested in this internship?", "textarea", required=True)),
        section("Voluntary Disclosures",
                f("gender", "Gender", "select", sensitive="demographics", options=["Female", "Male", NO_ANSWER]),
                f("race", "Race", "select", sensitive="demographics", options=["Chinese", "Malay", "Indian", "Others", NO_ANSWER]),
                f("nationality", "Nationality", "combobox", sensitive="work_authorization",
                  options=["Singaporean", "Malaysian", "Indonesian", "Chinese", "Indian", "Others"]),
                f("terms", "Yes, I have read and consent to the Terms and Conditions", "consent", required=True)),
        section("Self Identify",
                f("disability", "Do you have a disability or long-term health condition?", "radio", sensitive="demographics",
                  options=["Yes", "No", NO_ANSWER]),
                f("sign_name", "Name", required=True, expect="full_name"),
                f("sign_date", "Date", "date", required=True)),
    ])

# -------------------------------------------------------------------- Greenhouse
flow(
    "greenhouse", name="Greenhouse-style embedded form", company="Lion City Robotics", role="Robotics Software Intern",
    skin="gh", entry="embed", login=False, review=False, submit_label="Submit application",
    tests=["The form sits inside a frame on the company's careers page",
           "Attach buttons with hidden file inputs, plus an 'Enter manually' option",
           "A location search that suggests cities as you type",
           "Custom questions, then a voluntary self-identification section",
           "Errors shown next to fields when required ones are empty"],
    steps=[
        section("Apply for this job",
                f("first_name", "First Name", required=True, expect="first_name"),
                f("last_name", "Last Name", required=True, expect="last_name"),
                f("email", "Email", "email", required=True, expect="email"),
                f("phone", "Phone", "tel", expect="phone"),
                f("location", "Location (City)", "combobox", expect="city",
                  options=["Singapore", "Johor Bahru, Malaysia", "Kuala Lumpur, Malaysia", "Jakarta, Indonesia"]),
                f("resume", "Resume/CV", "file", required=True, upload="button"),
                f("cover_letter", "Cover Letter", "file", upload="button"),
                f("school", "School", "combobox", expect="school",
                  options=["National University of Singapore", "Nanyang Technological University",
                           "Singapore Management University", "Singapore University of Technology and Design",
                           "Singapore Institute of Technology", "Singapore University of Social Sciences", "Other"]),
                f("degree", "Degree", "select", expect="degree", options=["Diploma", "Bachelor's Degree", "Master's Degree", "PhD"]),
                f("linkedin", "LinkedIn Profile", "url", expect="linkedin"),
                f("website", "Website", "url", expect="portfolio"),
                f("why", "Why do you want to join Lion City Robotics?", "textarea", required=True),
                f("source", "How did you hear about this job?", "select", expect="how_did_you_hear",
                  options=["Company careers page", "LinkedIn", "Friend or colleague", "University", "Other"]),
                f("authorised", "Are you legally authorized to work in Singapore?", "select", required=True,
                  sensitive="work_authorization", options=YES_NO),
                f("sponsorship", "Will you now or in the future require visa sponsorship?", "select", required=True,
                  sensitive="work_authorization", options=YES_NO)),
        section("Voluntary Self-Identification",
                f("gender", "Gender", "select", sensitive="demographics", options=["Male", "Female", NO_ANSWER]),
                f("race", "Race", "select", sensitive="demographics",
                  options=["Asian", "Black or African American", "White", "Two or More Races", NO_ANSWER]),
                f("veteran", "Veteran Status", "select", sensitive="demographics",
                  options=["I am not a protected veteran", "I identify as one or more of the classifications of protected veteran",
                           NO_ANSWER]),
                f("disability", "Disability Status", "select", sensitive="demographics",
                  options=["Yes, I have a disability", "No, I do not have a disability", NO_ANSWER]),
                note="Voluntary. Answers are kept separate from your application."),
    ])

# ------------------------------------------------------------------------- Lever
flow(
    "lever", name="Lever-style single page", company="Hawker Data", role="Data Analyst Intern",
    skin="lv", entry="same", login=False, review=False, submit_label="Submit application", captcha_option=True,
    apply_label="Apply for this job",
    tests=["'Apply for this job' leads to a separate application page",
           "Resume first, behind an Attach button",
           "One 'Full name' field instead of first and last",
           "A block of link fields (LinkedIn URL, GitHub URL, Portfolio URL…)",
           "Pronoun checkboxes, multiple-choice cards and a consent checkbox",
           "Optional CAPTCHA box (tick 'Add a CAPTCHA' on the Flows page)"],
    steps=[
        section("Submit your application",
                f("resume", "Resume/CV", "file", required=True, upload="button"),
                f("name", "Full name", required=True, expect="full_name"),
                f("email", "Email", "email", required=True, expect="email"),
                f("phone", "Phone", "tel", expect="phone"),
                f("location", "Current location", expect="location"),
                f("org", "Current company"),
                f("pronouns", "Pronouns", "checkboxes", sensitive="demographics",
                  options=["He/him", "She/her", "They/them", "Use my name only", "Prefer not to say"])),
        section("Links",
                f("linkedin", "LinkedIn URL", "url", expect="linkedin"),
                f("github", "GitHub URL", "url", expect="github"),
                f("portfolio", "Portfolio URL", "url", expect="portfolio"),
                f("other_url", "Other website", "url")),
        section("Internship questions",
                f("year", "What is your current year of study?", "radio", required=True, expect="current_year_of_study",
                  options=["Year 1", "Year 2", "Year 3", "Year 4", "Graduated"]),
                f("areas", "Which areas interest you?", "checkboxes",
                  options=["Analytics", "Data engineering", "Machine learning", "Product"]),
                f("comments", "Additional information", "textarea",
                  placeholder="Add a cover letter or anything else you want to share."),
                f("consent", "I consent to Hawker Data storing and processing my personal data for recruitment",
                  "consent", required=True)),
    ])

# ------------------------------------------------------------------------- Ashby
flow(
    "ashby", name="Ashby-style form", company="Sentosa AI", role="Machine Learning Intern",
    skin="ab", entry="same", login=False, review=False, submit_label="Submit Application",
    apply_label="Apply for this Job",
    tests=["Posting with Overview and Application tabs",
           "An 'Autofill from resume' box that should be skipped",
           "Yes/No answered with buttons, not radio buttons or a select box",
           "Labels with no 'for' link, placeholders such as MM/YYYY"],
    steps=[
        section("Application",
                f("autofill", "Autofill from resume", "file", upload="drop",
                  note="Upload your resume to fill in the form automatically. Optional."),
                f("name", "Name", required=True, expect="full_name", style="wrap"),
                f("email", "Email", "email", required=True, expect="email", style="wrap"),
                f("phone", "Phone number", "tel", expect="phone", style="wrap"),
                f("resume", "Resume", "file", required=True, upload="drop"),
                f("linkedin", "LinkedIn", "url", expect="linkedin", style="wrap"),
                f("based_sg", "Are you currently based in Singapore?", "yesno", required=True),
                f("sponsorship", "Will you require visa sponsorship to work in Singapore?", "yesno", required=True,
                  sensitive="work_authorization"),
                f("school", "University", expect="school", style="wrap"),
                f("grad", "Graduation date", placeholder="MM/YYYY", expect="graduation_date", style="placeholder"),
                f("start", "When can you start?", "date", expect="earliest_start_date", style="wrap"),
                f("project", "Tell us about a machine learning project you are proud of", "textarea", required=True,
                  style="wrap")),
    ])

# --------------------------------------------------------------- SmartRecruiters
flow(
    "smartrecruiters", name="SmartRecruiters-style two steps", company="Orchid Bank", role="Technology Intern",
    skin="sr", entry="newtab", login=False, review=False, next_label="Next", submit_label="Submit",
    apply_label="I'm interested",
    tests=["'I'm interested' instead of Apply, opening the form in a new tab",
           "Confirm-email field",
           "Experience and Education behind Add buttons",
           "Screening questions on a second page, with a citizenship question and consent"],
    steps=[
        section("Personal information",
                f("first_name", "First name", required=True, expect="first_name"),
                f("last_name", "Last name", required=True, expect="last_name"),
                f("email", "Email", "email", required=True, expect="email"),
                f("email2", "Confirm your email", "email", required=True, expect="email"),
                f("city", "City", "combobox", expect="city", options=["Singapore", "Kuala Lumpur", "Jakarta"]),
                f("phone", "Phone number", "tel", required=True, expect="phone"),
                f("exp_title", "Title", hidden="Experience"),
                f("exp_company", "Company", hidden="Experience"),
                f("edu_school", "Institution", hidden="Education", expect="school"),
                f("edu_major", "Major", hidden="Education", expect="major"),
                f("resume", "Resume", "file", required=True, upload="drop"),
                f("message", "Message to the hiring team", "textarea")),
        section("Screening questions",
                f("status", "Are you a Singapore Citizen, Permanent Resident or foreigner?", "radio", required=True,
                  sensitive="work_authorization", options=["Singapore Citizen", "Singapore Permanent Resident", "Foreigner"]),
                f("months", "How many months can you intern?", "select", required=True, expect="internship_duration",
                  options=["3 months", "6 months", "12 months"]),
                f("python", "Do you have experience with Python?", "radio", required=True, options=YES_NO),
                f("privacy", "I agree to the Orchid Bank privacy policy", "consent", required=True)),
    ])

# --------------------------------------------------------------- SuccessFactors
flow(
    "successfactors", name="SuccessFactors-style account and profile", company="Marina Telco",
    role="Network Engineering Intern", skin="sf", entry="same", login=True, review=False, submit_label="Apply",
    apply_label="Apply now",
    tests=["An account is required before applying (left to you; you can skip it)",
           "One long candidate profile page whose final button is 'Apply', not 'Submit'",
           "Visible plain file inputs",
           "Date of birth, NRIC/FIN, expected salary, race and gender on the same page"],
    steps=[
        section("Candidate Profile",
                f("first_name", "First Name", required=True, expect="first_name"),
                f("last_name", "Last Name", required=True, expect="last_name"),
                f("email", "Email", "email", required=True, expect="email"),
                f("cell", "Cell Phone", "tel", required=True, expect="phone"),
                f("country", "Country of Residence", "select", required=True, expect="country",
                  options=["Singapore", "Malaysia", "Indonesia", "Other"]),
                f("dob", "Date of Birth", "date", required=True, sensitive="date_of_birth"),
                f("nric", "NRIC/FIN No. (last 4 characters)", required=True, sensitive="government_id"),
                f("race", "Race", "select", sensitive="demographics", options=["Chinese", "Malay", "Indian", "Others"]),
                f("gender", "Gender", "select", sensitive="demographics", options=["Female", "Male"])),
        section("Education and documents",
                f("institution", "Institution", required=True, expect="school"),
                f("level", "Highest Education Level", "select", expect="degree",
                  options=["O Level", "A Level", "Diploma", "Bachelor's Degree", "Master's Degree"]),
                f("major", "Major", expect="major"),
                f("resume", "Resume", "file", required=True, upload="plain"),
                f("cover_letter", "Cover Letter", "file", upload="plain"),
                f("salary", "Expected Salary (SGD per month)", required=True, sensitive="salary_expectation"),
                f("privacy", "I have read and agree to the Data Privacy Statement", "consent", required=True)),
    ])

# ---------------------------------------------------------- LinkedIn Easy Apply
flow(
    "easyapply", name="LinkedIn Easy Apply-style pop-up", company="Bukit Fintech", role="Backend Engineering Intern",
    skin="li", entry="modal", login=False, review=True, next_label="Next", review_label="Review",
    submit_label="Submit application", apply_label="Easy Apply",
    tests=["An 'Easy Apply' button that opens a pop-up window over the posting",
           "Steps inside the pop-up with Next, then Review, then Submit application",
           "Phone country code as a select box, resume upload, screening questions",
           "Note: the real agent never opens LinkedIn itself (its terms forbid it). This only checks pop-up handling."],
    steps=[
        section("Contact info",
                f("first_name", "First name", required=True, expect="first_name"),
                f("last_name", "Last name", required=True, expect="last_name"),
                f("email", "Email address", "email", required=True, expect="email"),
                f("phone_code", "Phone country code", "select", required=True, options=["Malaysia (+60)", "Singapore (+65)"]),
                f("phone", "Mobile phone number", "tel", required=True, expect="phone")),
        section("Resume",
                f("resume", "Upload resume", "file", required=True, upload="button",
                  note="DOC, DOCX or PDF (5 MB)")),
        section("Additional questions",
                f("python_years", "How many years of work experience do you have with Python?", "number", required=True),
                f("commute", "Are you comfortable commuting to this job's location?", "radio", required=True, options=YES_NO),
                f("sponsorship", "Will you now or in the future require sponsorship for employment visa status?",
                  "select", required=True, sensitive="work_authorization", options=YES_NO)),
    ])


# These show every section on one page; the others show one section per step.
for _slug in ("greenhouse", "lever", "ashby", "successfactors"):
    FLOWS[_slug]["one_page"] = True


def pages(fl: dict) -> list[list[dict]]:
    """The sections shown on each page of the flow."""
    return [fl["steps"]] if fl.get("one_page") else [[s] for s in fl["steps"]]


def all_fields(fl: dict) -> list[dict]:
    return [x for s in fl["steps"] for x in s["fields"]]


def page_fields(fl: dict, n: int) -> list[dict]:
    return [x for s in pages(fl)[n] for x in s["fields"]]


def blocks(section: dict) -> list[dict]:
    """A section's fields in display order, with each 'Add' group gathered into one block."""
    out, groups = [], {}
    for x in section["fields"]:
        g = x.get("hidden")
        if not g:
            out.append({"field": x})
        elif g in groups:
            groups[g]["fields"].append(x)
        else:
            groups[g] = {"group": g, "fields": [x]}
            out.append(groups[g])
    return out
