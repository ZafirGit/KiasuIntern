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
