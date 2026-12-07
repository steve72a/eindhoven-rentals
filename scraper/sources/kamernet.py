"""Kamernet: listings are embedded in the Next.js __NEXT_DATA__ blob."""
import json
import re
from ..common import get, save_debug

BASE = "https://kamernet.nl/en/for-rent/properties-eindhoven"
TYPES = {1: "room", 2: "apartment", 4: "studio"}
FURN = {1: "Uncarpeted", 2: "Unfurnished", 3: "Furnished", 4: "Furnished"}


def _page(s, params, debug_name=None):
    r = get(s, BASE, params=params)
    if debug_name:
        save_debug(debug_name, f"<!-- status {r.status_code} -->\n" + r.text)
    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code}")
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', r.text, re.S)
    if not m:
        raise RuntimeError("no __NEXT_DATA__")
    resp = json.loads(m.group(1))["props"]["pageProps"]["targetPageProps"]["findListingsResponse"]
    return resp.get("listings") or [], resp.get("total") or 0


def _all(s, extra, debug_name=None):
    out, page = [], 1
    while True:
        items, total = _page(s, {"maxRent": 17, "pageNo": page, **extra}, debug_name if page == 1 else None)
        out.extend(items)
        if not items or len(out) >= total or page >= 15:
            return out
        page += 1


def kamernet(s, cache):
    private = {"isKitchenPrivate": "true", "isBathroomPrivate": "true", "isToiletPrivate": "true"}
    listings = _all(s, private, "kamernet.html")
    two_ok = set()
    try:
        two_ok = {l["listingId"] for l in _all(s, {**private, "suitableForNumberOfPersons": 2})}
    except Exception:
        pass
    if len(two_ok) >= len(listings):  # filter ignored by the site; don't trust it
        two_ok = set()
    out = []
    for l in listings:
        if (l.get("city") or "").lower() != "eindhoven":
            continue
        t = TYPES.get(l.get("listingType"), "unknown")
        if t == "room":
            continue
        lid = l["listingId"]
        url = f"https://kamernet.nl/en/for-rent/{t}-eindhoven/{l.get('streetSlug')}/{t}-{lid}"
        out.append({
            "url": url,
            "id": str(lid),
            "title": f"{t.title()} {l.get('street')}",
            "address": f"{l.get('street')}, Eindhoven",
            "price": l.get("totalRentalPrice"),
            "price_text": "incl. utilities" if l.get("utilitiesIncluded") else "excl. utilities",
            "utilities_included": bool(l.get("utilitiesIncluded")),
            "size_m2": l.get("surfaceArea"),
            "type_hint": t,
            "furnished": FURN.get(l.get("furnishingId")),
            "available": (l.get("availabilityStartDate") or "")[:10] or None,
            "two_people_hint": True if lid in two_ok else None,
            "notes": "Kamernet: paid membership needed to reply." if not l.get("isReactForFree") else None,
        })
    return out
