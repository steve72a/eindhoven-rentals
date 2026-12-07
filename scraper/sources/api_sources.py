"""Sources that expose JSON: Wooniezie (ZIG portal) and Holland2Stay (GraphQL)."""
from ..common import get, save_debug, parse_int


def wooniezie(s, cache):
    url = "https://www.wooniezie.nl/portal/object/frontend/getallobjects/format/json"
    r = get(s, url, headers={"Accept": "application/json", "X-Requested-With": "XMLHttpRequest"})
    save_debug("wooniezie.json", f"status {r.status_code}\n" + r.text)
    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code}")
    data = r.json()
    items = data.get("result", data if isinstance(data, list) else [])
    out = []
    for o in items:
        city = (o.get("city") or {}).get("name") if isinstance(o.get("city"), dict) else o.get("city")
        if not city or "eindhoven" not in str(city).lower():
            continue
        rent_buy = str((o.get("rentBuy") or "")).lower()
        if rent_buy and "huur" not in rent_buy and "rent" not in rent_buy:
            continue
        if (o.get("dwellingType") or {}).get("categorie") not in (None, "woning"):
            continue  # parking, storage, business
        label = ((o.get("actionLabel") or {}).get("localizedLabel") or "").lower()
        if "deelwonen" in label or "senior" in label or "55+" in label or (o.get("aantalMedebewoners") or 0) > 0:
            continue  # shared housing / seniors-only: not for this search
        oid = o.get("id")
        key = o.get("urlKey") or str(oid)
        street = f"{o.get('street','')} {o.get('houseNumber','')}{o.get('houseNumberAddition') or ''}".strip()
        dtype = o.get("dwellingType") or {}
        model = (o.get("model") or {}).get("modelCategorie") or {}
        rooms = (o.get("sleepingRoom") or {}).get("amountOfRooms")
        out.append({
            "url": f"https://www.wooniezie.nl/aanbod/nu-te-huur/te-huur/details/{key}",
            "id": str(oid),
            "title": street,
            "address": f"{street}, {o.get('postalcode','')} Eindhoven",
            "price": parse_int(o.get("totalRent") or o.get("netRent")),
            "price_text": f"total rent €{o.get('totalRent')} (net €{o.get('netRent')}), excl. utilities",
            "utilities_included": False,
            "size_m2": parse_int(o.get("areaDwelling")),
            "bedrooms": parse_int(rooms),
            "dwelling_type": dtype.get("localizedName") or dtype.get("categorie"),
            "available": o.get("availableFromDate") or o.get("availableFrom") or None,
            "description": (o.get("description") or "")[:2000],
            "notes": "Wooniezie social/regulated housing, allocated by "
                     + {"inschrijfduur": "registration time", "loting": "LOTTERY (anyone registered can win)",
                        "direct": "first come first served"}.get(model.get("code"), model.get("code") or "?")
                     + f". Closes {o.get('closingDate','?')[:16]}. Registration required."
                     + (f" Label: {(o.get('actionLabel') or {}).get('localizedLabel')}." if (o.get('actionLabel') or {}).get('localizedLabel') else ""),
        })
    return out


H2S_QUERY = """
query($page:Int){ products(filter:{city:{in:["29"]}, available_to_book:{in:["179","336"]}},
  pageSize:100, currentPage:$page){
  total_count
  items{ name sku url_key city basic_rent living_area no_of_rooms
         maximum_number_of_persons available_startdate finishing
         price_range{ maximum_price{ final_price{ value } } } } } }
"""
H2S_MIN = """
query($page:Int){ products(filter:{city:{in:["29"]}, available_to_book:{in:["179","336"]}},
  pageSize:100, currentPage:$page){ total_count
  items{ name sku url_key price_range{ maximum_price{ final_price{ value } } } } } }
"""


def holland2stay(s, cache):
    r = None
    for url, q in [(u, q) for u in ("https://www.holland2stay.com/graphql/", "https://api.holland2stay.com/graphql/")
                   for q in (H2S_QUERY, H2S_MIN)]:
        try:
            r = s.post(url, json={"query": q, "variables": {"page": 1}}, timeout=30,
                   headers={"Content-Type": "application/json", "Accept": "application/json"})
        except Exception:
            continue
        save_debug("holland2stay.json", f"{url} status {r.status_code}\n" + r.text)
        try:
            if r.status_code == 200 and not r.json().get("errors"):
                break
        except ValueError:
            continue
    else:
        raise RuntimeError(f"HTTP {r.status_code if r is not None else 'n/a'}")
    items = r.json()["data"]["products"]["items"]
    out = []
    for p in items:
        price = p.get("basic_rent") or (((p.get("price_range") or {}).get("maximum_price") or {}).get("final_price") or {}).get("value")
        persons = p.get("maximum_number_of_persons")
        out.append({
            "url": f"https://www.holland2stay.com/residences/{p['url_key']}.html",
            "id": p.get("sku") or p["url_key"],
            "title": p.get("name"),
            "address": f"{p.get('name')}, Eindhoven",
            "price": parse_int(price),
            "price_text": f"€{price} (Holland2Stay: check if utilities incl.)",
            "size_m2": parse_int(p.get("living_area")),
            "rooms": parse_int(p.get("no_of_rooms")),
            "max_persons_raw": persons,
            "available": p.get("available_startdate"),
            "furnished": "Furnished" if p.get("finishing") else None,
            "notes": "Holland2Stay: book fast, registration required.",
        })
    return out
