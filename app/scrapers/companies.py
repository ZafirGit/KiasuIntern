"""Starter list of tech companies on public ATS job boards.

These are board slugs, e.g. https://boards-api.greenhouse.io/v1/boards/<slug>/jobs.
You can edit the list on the Settings page. With auto-discovery on, companies that
show up in the internship feeds are added automatically, so this list does not need
to be complete. A slug that no longer exists simply shows an error in the scrape log.
"""

SEED_COMPANIES = {
    "greenhouse": [
        "stripe", "airbnb", "databricks", "figma", "robinhood", "coinbase", "discord",
        "dropbox", "pinterest", "reddit", "gitlab", "cloudflare", "datadog", "mongodb",
        "okta", "twilio", "asana", "instacart", "lyft", "roblox", "affirm", "anthropic",
        "scaleai", "samsara", "duolingo", "chime", "gusto", "brex",
    ],
    "lever": [
        "palantir", "spotify", "binance", "plaid", "kraken", "whoop",
    ],
    "ashby": [
        "ramp", "notion", "openai", "linear", "deel", "perplexity", "cohere",
    ],
    "smartrecruiters": [
        "Visa", "ServiceNow", "Canva", "Grab",
    ],
}
