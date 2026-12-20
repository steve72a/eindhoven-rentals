"""Who is renting the home out: a letting agency, a big institutional landlord, a housing
corporation, a private person, or a paid "search service" platform.

Alert emails and most search pages don't name the advertiser, so this is partly by source:
- Pararius and Funda only publish homes offered through an estate agent (makelaar), so those
  listings are always "agency", even when the owner behind it is a big investor.
- HouseHunting is an agency's own website.
- Wooniezie is social housing from housing corporations.
- Marktplaats shows the advertiser's name, which we classify by name.
- Anything else (Huurwoningen, Kamernet, HousingAnywhere, IamExpat) mixes agencies and private
  landlords; it is "unknown" unless a known name shows up in the text.
"""
import re
from collections import Counter

AGENCY_SOURCES = {"pararius": "via Pararius (agents only)", "funda": "via Funda (agents only)",
                  "househunting": "HouseHunting"}
SOCIAL_SOURCES = {"wooniezie": "housing corporation (Wooniezie)"}

# Big landlords / investors: usually strict income checks (often 3-4x rent), guarantors rarely accepted.
INSTITUTIONAL = re.compile(
    r"\b(vesteda|bouwinvest|bpd|amvest|altera|heimstaden|syntrus|achmea real estate|a\.s\.r\. real estate"
    r"|mn vastgoed|cbre (im|investment)|patrizia|catella|greystar|holland2stay|wonam|the fizz"
    r"|xior|capital value|round hill|kroonenberg|woonfonds)\b", re.I)
SOCIAL = re.compile(r"\b(woonbedrijf|trudo|wooninc|woonstichting|'?t\s?huis|sint joseph|woonpartners)\b", re.I)
# Letting agencies active in Eindhoven (own sites mostly publish on Pararius/Funda too).
AGENCIES = re.compile(
    r"\b(rotsvast|househunting|friendly housing|stoit|interhouse|mvgm|vbo|nvm|vastgoedpro|perfect housing"
    r"|expat rentals|dutch housing|ikwilhuren|van santvoort|van der waerden|verhuurmakelaar|makelaar(s|dij)?"
    r"|real estate|estate agents?|vastgoed(beheer)?|rentals?\b|housing\b|property management)\b", re.I)
# Paid search services that advertise on Marktplaats: you pay to see or reply, not a landlord.
PLATFORMS = re.compile(
    r"\b(snel wonen|woonruimtezoekservice|huurzone|rentfinder|woning-?plein|horesa|huurstunt|directwonen"
    r"|rentola|huurportaal|woonmatch|huurwoningzoeker|kamerplein|rentbird|uprent)\b", re.I)


def _from_name(name):
    if not name:
        return None
    if PLATFORMS.search(name):
        return "platform"
    if SOCIAL.search(name):
        return "social"
    if INSTITUTIONAL.search(name):
        return "institutional"
    if AGENCIES.search(name):
        return "agency"
    return None


def classify(l):
    """Set l['lister'] = {'kind', 'name'?, 'why'} for one listing from one source."""
    src = (l.get("source") or "").split(" ")[0]
    srcs = {src} | {(x.get("source") or "").split(" ")[0] for x in l.get("links") or []}
    agency_src = next((s for s in srcs if s in AGENCY_SOURCES), None)
    name = l.get("advertiser")
    text = " ".join(str(l.get(k) or "") for k in ("title", "description", "notes", "price_text"))
    kind = _from_name(name)
    why = f"advertiser: {name}" if kind else None
    if not kind and src in SOCIAL_SOURCES:
        kind, why = "social", SOCIAL_SOURCES[src]
    if not kind and agency_src:
        kind, why = "agency", AGENCY_SOURCES[agency_src]
    if not kind:
        for k, rx in (("platform", PLATFORMS), ("social", SOCIAL), ("institutional", INSTITUTIONAL)):
            m = rx.search(text)
            if m:
                kind, why = k, f"mentions {m.group(0)}"
                break
    if not kind and src == "marktplaats" and name:
        kind, why = "private", f"advertiser: {name}"
    if kind == "agency":  # an agency listing for a big investor: flag the investor
        m = INSTITUTIONAL.search(text)
        if m:
            kind, why = "institutional", f"mentions {m.group(0)}"
    l["lister"] = {"kind": kind or "unknown", **({"name": name} if name else {}), **({"why": why} if why else {})}
    l.pop("advertiser", None)
    return l


RANK = {"agency": 0, "institutional": 1, "private": 2, "social": 3, "unknown": 4, "platform": 5}


def merge(a, b):
    """Two sources for the same home: keep the most specific answer (agency beats unknown)."""
    if not b:
        return a
    if not a or a.get("kind") == "unknown":
        return b
    if b.get("kind") == "unknown":
        return a
    return a if RANK.get(a["kind"], 9) <= RANK.get(b["kind"], 9) else b


BUILDING = re.compile(r"^(.*?\d+)\b")


def flag_projects(listings, min_units=3):
    """Several units in one building on offer at once = a new-build or investor block.
    Those are usually let for a big landlord, with strict income checks."""
    def building(l):
        pc = re.search(r"\b(56\d{2})\s?([A-Z]{2})\b", l.get("address") or "")
        m = BUILDING.match((l.get("title") or "").replace("Appartement ", "").replace("Apartment ", ""))
        return f"{m.group(1).lower()}|{pc.group(1)}{pc.group(2)}" if pc and m else None
    active = [l for l in listings if l.get("active", True)]
    counts = Counter(b for b in map(building, active) if b)
    for l in active:
        b = building(l)
        lst = l.get("lister") or {}
        if b and counts[b] >= min_units and lst.get("kind") == "agency":
            l["lister"] = {**lst, "project": counts[b]}
