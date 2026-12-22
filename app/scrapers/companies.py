"""Companies whose own career sites are checked: tech employers with jobs in Singapore.

Checked on 20 Dec 2026 by asking each site for its Singapore openings. Edit the list on the Settings page.
A name that no longer exists just shows an error in the scrape log.

How to write an entry:
  greenhouse / lever / ashby / smartrecruiters / workable: the name in the job-board address,
      e.g. "stripe" from boards.greenhouse.io/stripe
  workday: "<company>.<wdN>/<site>" from https://<company>.<wdN>.myworkdayjobs.com/<site>
  successfactors: the career site's address, e.g. "groupcareers.singtel.com"
"""

SEED_COMPANIES = {
    "greenhouse": [
        "govtech",                                                    # GovTech Singapore
        "adyen", "agoda", "airbnb", "akunacapital", "ambiqmicroinc", "amperesand", "anthropic", "asana", "bitgo",
        "braze", "cloudflare", "coinbase", "databricks", "datadog", "dropbox", "drweng", "dvtrading", "elastic",
        "figma", "fireblocks", "gitlab", "gravitonresearchcapital", "hubspotjobs", "intrinsicrobotics", "janestreet",
        "jumptrading", "moloco", "mongodb", "mwinternshipprogram", "okta", "okx", "optiverprivate", "pinterest",
        "point72", "quberesearchandtechnologies", "reddit", "riotgames", "ripple", "rubrik", "schonfeld",
        "sitimecorporation", "squarepointcapital", "stripe", "tanium", "thunes", "towerresearchcapital", "trustbank",
        "twilio", "veeamsoftware", "virtu", "wehrtyou", "workato", "worldquant",
    ],
    "lever": [
        "csit",                                                       # Centre for Strategic Infocomm Technologies
        "crypto", "kpler", "lalamove", "ninjavan", "nium", "palantir", "shopback-2", "sonarsource", "veeva", "xsolla",
    ],
    "ashby": [
        "airwallex", "cognition", "cohere", "deepgram", "elevenlabs", "flagright.com", "harvey", "hoyoverse", "illumio",
        "inferact", "k-id", "kong", "langchain", "linear", "mistral.ai", "notion", "openai", "sierra", "snowflake",
        "uipath", "yotta",
    ],
    "smartrecruiters": [
        "BoschGroup", "Canva", "Continental", "DeliveryHero", "Experian", "Freshworks", "Grab", "NCS3", "NielsenIQ",
        "RenesasElectronics", "Ubisoft2", "WesternDigital", "Wise",
    ],
    "workday": [
        "intel.wd1/External", "micron.wd1/External", "nvidia.wd5/NVIDIAExternalCareerSite", "ocbc.wd102/External",
        "rakuten.wd1/RakutenAsia", "razer.wd3/Careers", "redhat.wd5/jobs", "salesforce.wd12/Futureforce_Internships",
        "visa.wd5/Visa_Early_Careers",
    ],
    "successfactors": [
        "careers-public-healthtech-jobs.synapxe.sg", "careers.a-star.edu.sg", "careers.cpf.gov.sg", "careers.nus.edu.sg",
        "careers.sats.com.sg", "careers.singaporeair.com", "careers.smrt.com.sg", "careers.starhub.com",
        "careers.stengg.com", "groupcareers.singtel.com", "seagatecareers.com",
    ],
    "workable": ["redairship", "youtrip"],
}

# Names shown for career sites whose pages don't say the company's name clearly.
DISPLAY_NAMES = {
    "careers-public-healthtech-jobs.synapxe.sg": "Synapxe", "careers.a-star.edu.sg": "A*STAR", "careers.cpf.gov.sg": "CPF Board",
    "careers.nus.edu.sg": "National University of Singapore", "careers.sats.com.sg": "SATS", "careers.singaporeair.com": "Singapore Airlines",
    "careers.smrt.com.sg": "SMRT", "careers.starhub.com": "StarHub", "careers.stengg.com": "ST Engineering",
    "groupcareers.singtel.com": "Singtel", "seagatecareers.com": "Seagate",
    "csit": "CSIT", "shopback-2": "ShopBack", "crypto": "Crypto.com", "ninjavan": "Ninja Van", "mistral.ai": "Mistral AI",
    "openai": "OpenAI", "elevenlabs": "ElevenLabs", "hoyoverse": "HoYoverse", "k-id": "k-ID", "langchain": "LangChain",
    "uipath": "UiPath", "youtrip": "YouTrip", "flagright.com": "Flagright", "sonarsource": "Sonar",
    "intel": "Intel", "micron": "Micron", "nvidia": "NVIDIA", "ocbc": "OCBC", "rakuten": "Rakuten Asia", "razer": "Razer",
    "redhat": "Red Hat", "salesforce": "Salesforce", "visa": "Visa",
}

# Employers that hire tech interns in Singapore but whose own sites can't be read by this app (they ask automated
# visitors to stay out, or only work in a real browser). Shown in Settings as links to open yourself. Their roles
# also reach the app through MyCareersFuture, InternSG and your job-alert emails.
CHECK_YOURSELF = [
    ("DBS", "https://dbs.wd3.myworkdayjobs.com/DBS_Careers"),
    ("ByteDance", "https://jobs.bytedance.com/en"),
    ("TikTok", "https://lifeattiktok.com"),
    ("Shopee", "https://careers.shopee.sg/jobs"),
    ("Garena", "https://careers.garena.com/global/careers"),
    ("Trip.com", "https://careers.trip.com"),
    ("Google", "https://www.google.com/about/careers/applications/jobs/results/?location=Singapore&employment_type=INTERN"),
    ("Microsoft", "https://jobs.careers.microsoft.com"),
    ("Apple", "https://jobs.apple.com"),
    ("Thales", "https://thales.wd3.myworkdayjobs.com/Careers"),
    ("HTX internships", "https://www.htx.gov.sg/join-us/internships"),
    ("GovTech internships", "https://govtechinternships.tech.gov.sg/apply"),
]

# Suggested companies, waiting for approval in Settings: (system, name in the address, company, Singapore internships in
# tech roles, all Singapore openings in tech roles, example). Each board was read on this day; the numbers are from then.
SUGGESTED_ON = "2026-12-22"
SUGGESTED = [
    ("smartrecruiters", "Aumovio", "Aumovio", 6, 6, "Resilient AI Engineering Intern [IDA:00055]"),
    ("ashby", "GoVenti", "Venti Technologies", 5, 6, "Full-Stack Software Engineer Intern"),
    ("workable", "prismplus", "PRISM+", 4, 6, "Data Analyst Intern"),
    ("workable", "activate-interactive-pte-ltd", "Activate Interactive", 3, 44, "Data Science Intern - IN26008"),
    ("smartrecruiters", "LVMH2", "LVMH", 3, 3, "Business Finance Analyst Intern"),
    ("greenhouse", "temus", "Temus", 2, 18, "Business Analyst Intern (Jan - May 2027)"),
    ("successfactors", "careers.sgx.com", "SGX", 2, 11, "Intern - Software Engineering (Spring 2027, Jan to Jun 2027)"),
    ("ashby", "simular", "Simular", 2, 7, "Software Engineer Intern"),
    ("successfactors", "careers.nets.com.sg", "NETS", 2, 4, "Software Developer Intern"),
    ("greenhouse", "dymonasiacapitalsingaporepteltd", "Dymon Asia", 1, 4, "Quantitative Engineering & Data Internship — Systematic Futures"),
    ("workable", "infosys-singaporeand-australia", "Infosys", 1, 3, "Data Analyst (Internship)"),
    ("ashby", "Plaud", "Plaud", 1, 3, "Applied AI Engineer Intern SG"),
    ("smartrecruiters", "Wavestone1", "Wavestone", 1, 2, "Management Consultant - Internship (IT Advisory/Cybersecurity)"),
    ("ashby", "blocktech", "BlockTech", 1, 1, "Software Engineer | Internship | Summer '27"),
    ("workable", "rapsodo", "Rapsodo", 1, 1, "IT Intern (IT Operations & Cybersecurity)"),
    ("greenhouse", "straitsx", "StraitsX", 1, 1, "Software Engineer Intern - Card Issuing Team"),
    ("greenhouse", "binance", "Binance", 0, 37, "AI Agent  Engineer"),
    ("greenhouse", "avepoint", "AvePoint", 0, 35, "AI Engineer (Managed Services)"),
    ("workable", "assurity-trusted-solutions", "Assurity Trusted Solutions", 0, 27, "AI Engineer - Cybersecurity Products"),
    ("ashby", "bjakcareer", "BJAK", 0, 26, "Full Stack Software Engineer - AI Finance Agent"),
    ("ashby", "doit", "Doit", 0, 17, "Engineering Manager - AI-Native Email App"),
    ("workable", "xtremax-pte-ltd", "Xtremax", 0, 14, "Business Analyst (Public Sector)"),
    ("ashby", "actcareers", "Act", 0, 12, "Android Software Engineer"),
    ("greenhouse", "reolink", "Reolink", 0, 8, "ASR AI Engineer (Speech Language)"),
    ("greenhouse", "encora10", "Coforge", 0, 6, "Business Analyst"),
    ("smartrecruiters", "SAPITBusinessSysteme", "SAP", 0, 6, "Platform Engineer – Data Loop"),
    ("greenhouse", "simplifynext", "SimplifyNext", 0, 6, "AI Engineer"),
    ("ashby", "thoughtworks", "Thoughtworks", 0, 5, "Lead Data Engineer"),
    ("greenhouse", "asm", "ASM", 0, 3, "Business Analytics Specialist"),
    ("ashby", "clickhouse", "ClickHouse", 0, 3, "Database Reliability Engineer - Core Team"),
    ("lever", "coins", "Coins.ph", 0, 3, "Product Manager - Compliance (SG)"),
    ("lever", "GoToGroup", "GoTo Group", 0, 3, "Data Scientist - Computer Vision & AI"),
    ("ashby", "hud", "HUD", 0, 3, "Research Engineer, Synthetic Data"),
    ("greenhouse", "metabittechnologyllc", "Metabit", 0, 3, "Market Data Connectivity Engineer - 27 New Grad"),
    ("smartrecruiters", "PartnersGroupAG", "Partners Group", 0, 3, "Data Engineer"),
    ("smartrecruiters", "SopraSteria1", "Sopra Steria", 0, 3, "Cybersecurity Incident Response Specialist - SOC / CSIRT"),
    ("ashby", "allium", "Allium", 0, 2, "Blockchain Data Wizard, Analyst or Scientist"),
    ("ashby", "artafinance", "Arta Finance", 0, 2, "Backend / Systems Agentic Engineer"),
    ("ashby", "cantina", "Cantina", 0, 2, "Machine Learning Engineer"),
    ("ashby", "exa", "Exa", 0, 2, "Software Engineer, Backend"),
    ("ashby", "generalrobotics", "General Robotics", 0, 2, "Robotics Engineer - Singapore: AI Specialist"),
    ("greenhouse", "neteasegames", "NetEase Games", 0, 2, "SG Campus Recruitment - Data Analyst"),
    ("ashby", "padlet", "Padlet", 0, 2, "Software Engineer – Mobile"),
    ("ashby", "phoenixai", "PhoenixData AI", 0, 2, "Database Support Engineer (Singapore)"),
    ("smartrecruiters", "Sia", "Sia", 0, 2, "Cybersecurity Consultant - GRC"),
    ("smartrecruiters", "AbbVie", "AbbVie", 0, 1, "Data Integration Engineer"),
    ("smartrecruiters", "CarousellGroup", "Carousell", 0, 1, "Data Scientist II"),
    ("smartrecruiters", "evooq", "Evooq", 0, 1, "AI Engineer"),
    ("ashby", "mobbin.com", "Mobbin", 0, 1, "Software Engineer"),
    ("ashby", "PaveBank", "Pave Bank", 0, 1, "Product Manager"),
]
