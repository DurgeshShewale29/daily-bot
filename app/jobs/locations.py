"""Location filter for discovered jobs: India, Japan, US, UK."""

import re


def _word_regex(terms: tuple[str, ...]) -> re.Pattern[str]:
    """Match any term as a whole word, so "usa" does not hit "Lusaka"."""
    alternatives = "|".join(re.escape(t) for t in sorted(terms, key=len, reverse=True))
    return re.compile(rf"(?<![a-z0-9])(?:{alternatives})(?![a-z0-9])", re.IGNORECASE)


# Country names, short codes, and major cities as they appear in ATS location strings.
_ALLOWED = _word_regex(
    (
        # India
        "india", "bengaluru", "bangalore", "hyderabad", "pune", "mumbai", "delhi",
        "new delhi", "gurgaon", "gurugram", "noida", "chennai", "kolkata",
        "ahmedabad", "kochi",
        # Japan
        "japan", "tokyo", "osaka", "yokohama", "kyoto", "fukuoka",
        # United Kingdom
        "united kingdom", "england", "scotland", "wales", "london", "manchester",
        "edinburgh", "bristol", "belfast", "uk", "u.k.", "gb",
        # United States
        "united states", "usa", "us", "u.s.", "new york", "nyc", "san francisco",
        "bay area", "seattle", "austin", "boston", "chicago", "los angeles",
        "denver", "atlanta", "washington", "san jose", "mountain view", "palo alto",
        "sunnyvale", "san diego", "california", "texas", "massachusetts", "colorado",
        "illinois", "virginia",
    )
)

# Explicit country names. When one of these is present, a city name that also exists
# elsewhere (London, Ontario) is not enough on its own.
_ALLOWED_COUNTRY = _word_regex(
    ("india", "japan", "united kingdom", "england", "scotland", "wales", "uk",
     "u.k.", "united states", "usa", "us", "u.s.")
)

# Places that share a name with an allowed city or code, or that are common in
# postings and clearly outside the four regions.
_OTHER_REGIONS = _word_regex(
    (
        "canada", "ontario", "quebec", "british columbia", "toronto", "vancouver",
        "montreal", "germany", "france", "ireland", "australia", "singapore",
        "brazil", "mexico", "poland", "spain", "netherlands", "israel", "uae",
        "dubai", "china", "hong kong", "korea", "taiwan", "indonesia",
        "philippines", "vietnam", "new zealand", "sweden", "switzerland", "italy",
    )
)

# US state codes after a comma ("Menlo Park, CA"). Case-sensitive on purpose, and
# limited to codes that are not also common country codes (no DE, IL, CO, ID, AR).
# "IN" is kept: it is Indiana or India, and both are allowed.
_US_STATE_SUFFIX = re.compile(
    r",\s*(?:CA|NY|WA|TX|MA|VA|NC|GA|NJ|OH|PA|OR|FL|MN|MI|UT|MD|AZ|CT|DC|WI|TN|IN)\b"
)

# Locations with no region in them. These pass, since the posting does not
# restrict itself to another country.
_GENERIC = {"remote", "anywhere", "worldwide", "global", "hybrid", "multiple locations"}

_SEGMENT_SPLIT = re.compile(r"[|;/]")


def is_location_matching(location: str) -> bool:
    """Return True if the location is in India, Japan, the US or the UK, or names no region.

    A posting with several locations passes if any one of them qualifies.
    "Remote - Germany" and "London, Ontario, Canada" return False. A bare "Remote"
    or an empty location returns True, because the posting does not say which
    countries it excludes.
    """
    text = (location or "").strip()
    if not text:
        return True

    for segment in _SEGMENT_SPLIT.split(text):
        segment = segment.strip()
        if not segment:
            continue
        low = segment.lower()
        if low in _GENERIC:
            return True
        if not (_ALLOWED.search(low) or _US_STATE_SUFFIX.search(segment)):
            continue
        if _OTHER_REGIONS.search(low) and not _ALLOWED_COUNTRY.search(low):
            continue
        return True
    return False
