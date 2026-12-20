"""Marktplaats: search results carry a schema.org ItemList in JSON-LD."""
import json
import re
from bs4 import BeautifulSoup
from ..common import get, save_debug


def _sellers(html):
    """Advertiser name per ad id, from the result cards (the JSON-LD doesn't carry it)."""
    out = {}
    for li in BeautifulSoup(html, "html.parser").select("li.hz-Listing"):
        name = li.select_one(".hz-Listing-seller-name-new, [class*=seller-name]")
        ad = re.search(r"/a(\d{6,})-", str(li))
        if name and ad and name.get_text(strip=True):
            out[ad.group(1)] = name.get_text(strip=True)[:80]
    return out

BASE = "https://www.marktplaats.nl/l/huizen-en-kamers/huizen-te-huur/q/eindhoven/"


def marktplaats(s, cache):
    out, seen = [], set()
    for page in range(1, 8):
        url = BASE if page == 1 else f"{BASE}p/{page}/"
        r = get(s, url)
        if page == 1:
            save_debug("marktplaats.html", f"<!-- status {r.status_code} -->\n" + r.text)
        if r.status_code != 200:
            if page == 1:
                raise RuntimeError(f"HTTP {r.status_code}")
            break
        items = []
        try:
            sellers = _sellers(r.text)
        except Exception:
            sellers = {}
        for m in re.finditer(r'<script type="application/ld\+json"[^>]*>(.*?)</script>', r.text, re.S):
            try:
                d = json.loads(m.group(1))
            except ValueError:
                continue
            if isinstance(d, dict) and d.get("@type") == "ItemList":
                items = [e["item"] for e in d.get("itemListElement", []) if "item" in e]
        new = 0
        for it in items:
            name = it.get("name") or ""
            u = "https://www.marktplaats.nl" + it.get("url", "")
            if u in seen:
                continue
            seen.add(u)
            new += 1
            low = (name + " " + u).lower()
            if "eindhoven" not in low or re.search(r"gevonden|gezocht|zoek|ruil", low):
                continue
            price = (it.get("offers") or {}).get("price")
            desc = it.get("description") or ""
            paid = bool(re.search(r"Op onze website vindt u|meer foto's bekijken", desc))
            m2 = re.search(r"(\d+)\s*m²", name)
            ad_id = u.split("/a")[-1].split("-")[0]
            out.append({
                "url": u,
                "id": ad_id,
                "advertiser": sellers.get(ad_id),
                "title": name,
                "address": name,
                "price": round(price / 100) if price else None,
                "price_text": "",
                "size_m2": int(m2.group(1)) if m2 else None,
                "rooms": int(it["numberOfRooms"]) if str(it.get("numberOfRooms", "")).isdigit() else None,
                "description": it.get("description"),
                "notes": ("Ad for a PAID platform (e.g. Woning-plein, ~€25/month to reply). Search the street on "
                          "Pararius/Funda or the agency's own site first, where replying is free."
                          if paid else "Marktplaats: never pay anything before a viewing."),
            })
        if not new:
            break
    return out
