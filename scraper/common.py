"""Shared helpers: HTTP session, text parsing, occupancy detection."""
import os
import re
import time
import random
import requests

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

DEBUG_DIR = os.path.join(os.path.dirname(__file__), "..", "debug")


def session():
    s = requests.Session()
    s.headers.update({
        "User-Agent": UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "nl-NL,nl;q=0.9,en;q=0.8",
    })
    return s


def get(s, url, **kw):
    """Polite GET: small random delay, one retry."""
    time.sleep(random.uniform(1.0, 2.5))
    kw.setdefault("timeout", 30)
    r = s.get(url, **kw)
    if r.status_code in (429, 503):
        time.sleep(10)
        r = s.get(url, **kw)
    return r


def save_debug(name, text):
    os.makedirs(DEBUG_DIR, exist_ok=True)
    with open(os.path.join(DEBUG_DIR, name), "w", encoding="utf-8") as f:
        f.write(text[:400000])


def parse_price(text):
    """'€ 1.250 per maand' / '€1,250 per month' -> 1250"""
    if text is None:
        return None
    if isinstance(text, (int, float)):
        return int(text)
    t = text.replace("\xa0", " ")
    m = re.search(r"€\s*([\d.,]+)", t) or re.search(r"([\d][\d.,]{2,})", t)
    if not m:
        return None
    num = m.group(1)
    num = re.sub(r"[.,](\d{2})$", "", num)  # drop cents
    num = re.sub(r"[.,]", "", num)
    try:
        return int(num)
    except ValueError:
        return None


def parse_int(text):
    if text is None:
        return None
    if isinstance(text, (int, float)):
        return int(text)
    m = re.search(r"(\d+)", str(text))
    return int(m.group(1)) if m else None


def utilities_flag(text):
    """True = utilities included, False = excluded, None = unknown."""
    if not text:
        return None
    t = text.lower()
    if re.search(r"\b(incl\.?|inclusief|inclusive|including)\b", t) and re.search(
        r"(g/w/[el]|gw[el]|g/w|energie|energy|utilities|service|servicekosten|all[- ]in|bills)", t
    ):
        return True
    if re.search(r"all[- ]in", t):
        return True
    if re.search(r"\b(excl\.?|exclusief|exclusive|excluding)\b", t):
        return False
    return None


NEG_2P = [
    r"\b(max(imaal|imum|\.)?\s*)?(1|één|een|one)\s*(persoon|person|occupant|bewoner)\b(?!\s*of)",
    r"\bgeschikt\s+voor\s+(1|één|een)\s+persoon",
    r"\bsuitable\s+for\s+(1|one)\s+person",
    r"\b(single|alleenstaande)s?\s+(only|occupancy|gezocht)",
    r"\bonly\s+(for\s+)?(1|one|a single)\s+(person|tenant)",
    r"\bno\s+couples\b",
    r"\bgeen\s+(stellen|koppels|samenwonenden)\b",
    r"\bniet\s+geschikt\s+voor\s+(stellen|koppels|2\s+personen|twee\s+personen)",
    r"\bnot\s+suitable\s+for\s+(couples|2\s+people|two\s+people)",
]
POS_2P = [
    r"\b(2|twee|two)\s*(personen|persons|people|pers\.?|bewoners|occupants|tenants)\b",
    r"\bmax(imaal|imum|\.)?\s*(2|twee|two)\b",
    r"\b(stel|koppel|couple|samenwonenden|duo)s?\b",
    r"\bsharing\s+(is\s+)?(allowed|possible|permitted)",
    r"\bdelen\s+(is\s+)?toegestaan",
    r"\bsuitable\s+for\s+(2|two|a couple)",
]


def two_people(text, bedrooms=None):
    """Return True / False / None (unclear)."""
    if not text:
        text = ""
    t = text.lower()
    neg = any(re.search(p, t) for p in NEG_2P)
    pos = any(re.search(p, t) for p in POS_2P)
    if pos and not neg:
        return True
    if neg and not pos:
        return False
    if neg and pos:
        return None
    return None


def classify_type(title="", text="", rooms=None, bedrooms=None):
    t = f"{title} {text}".lower()
    tl = re.sub(r"\d+\s*(slaap)?(kamers?|rooms?|bedrooms?)", "", title.lower())
    if re.search(r"\b(kamer|room)\b", tl) and not re.search(r"appartement|apartment|studio|woonhuis|huis|house", tl):
        return "room"
    if "studio" in t[:300] or "studio" in title.lower():
        return "studio"
    if re.search(r"\b(huis|house|eengezinswoning|tussenwoning|hoekwoning|woonhuis)\b", title.lower()):
        return "house"
    if re.search(r"appartement|apartment|flat|penthouse|maisonnette|bovenwoning|benedenwoning", t[:500]):
        return "apartment"
    return "unknown"
