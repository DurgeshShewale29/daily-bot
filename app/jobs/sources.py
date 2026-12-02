"""Target company boards configuration for Greenhouse and Lever."""

import json
from pathlib import Path

CONFIG_FILE = Path("data/target_companies.json")

# Boards checked against the live public APIs on 2026-11-26 with the final role and
# location filters: each returned HTTP 200 and kept at least one engineering role in
# India, Japan, the US or the UK. Postings change daily, so this will drift. Boards
# tried and dropped: slugs that returned 404 (Postman, Swiggy, Flipkart, Atlassian
# and others), and Instacart and Groww, which kept zero roles.
# Both APIs allow automated access: Greenhouse's robots.txt only disallows /embed/,
# and Lever's allows all with a 1 second crawl delay (see fetcher.py).
DEFAULT_GREENHOUSE_BOARDS: list[str] = [
    "anthropic",
    "databricks",
    "stripe",
    "cloudflare",
    "coinbase",
    "zscaler",
    "rubrik",
    "figma",
    "mongodb",
    "pinterest",
    "scaleai",
    "datadog",
    "samsara",
    "roblox",
    "vercel",
    "brex",
    "gitlab",
    "deliveroo",
    "paypay",
    "toast",
    "affirm",
    "netskope",
    "robinhood",
    "twitch",
    "epicgames",
    "tailscale",
    "twilio",
    "okta",
    "reddit",
    "chime",
    "elastic",
    "gusto",
    "airbnb",
    "mixpanel",
    "discord",
    "lyft",
    "dropbox",
    "duolingo",
    "fivetran",
    # India-based companies
    "inmobi",
    "razorpaysoftwareprivatelimited",
]

DEFAULT_LEVER_SITES: list[str] = [
    "palantir",
    "spotify",
    # India-based companies
    "paytm",
    "zeta",
    "meesho",
    "cred",
]


def get_target_boards() -> tuple[list[str], list[str]]:
    """Return (greenhouse_boards, lever_sites) from config file or defaults."""
    if CONFIG_FILE.is_file():
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                gh = data.get("greenhouse", DEFAULT_GREENHOUSE_BOARDS)
                lever = data.get("lever", DEFAULT_LEVER_SITES)
                return gh, lever
        except Exception:
            pass
    return DEFAULT_GREENHOUSE_BOARDS, DEFAULT_LEVER_SITES
