"""Daily run: collect from every source, merge with history, write data + health."""
import json
import os
import re
import sys
import traceback
from datetime import datetime, timezone

from .common import session, two_people, classify_type, utilities_flag
from . import lister
from .sources import api_sources, generic, kamernet, marktplaats, email_alerts
from .sources.email_alerts import clean_link, FALLBACK

ROOT = os.path.join(os.path.dirname(__file__), "..")
DATA = os.path.join(ROOT, "docs", "data.json")
CACHE = os.path.join(ROOT, "data", "detail_cache.json")
HISTORY = os.path.join(ROOT, "data", "source_history.json")

SOURCES = {
    "kamernet": kamernet.kamernet,
    "marktplaats": marktplaats.marktplaats,
    "wooniezie": api_sources.wooniezie,
    **generic.SOURCES,
    "email_alerts": email_alerts.email_alerts,
}


def load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def save(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)


def addr_key(l):
    """Street + number, used to match the same home across sites."""
    t = (l.get("address") or l.get("title") or "").lower()
    t = re.sub(r"^(appartement|apartment|studio|huis|house|flat|kamer|room|woning)\s+", "", t)
    m = re.search(r"([a-zà-ÿ][a-zà-ÿ .'-]{2,}?)\s+(\d+)(?:\s*[-/ ]\s*([a-z0-9]{1,4})\b(?!\s*[a-z]{2}\b))?", t)
    if not m:
        pc = re.search(r"\b(\d{4})\s?([a-z]{2})\b", t)
        street = re.match(r"\s*([a-zà-ÿ][a-zà-ÿ .'-]{2,}?)\s*,", t)
        if pc and street:
            return f"{re.sub(r'[^a-z]', '', street.group(1))}|{pc.group(1)}{pc.group(2)}|{l.get('price')}"
        return None
    street = re.sub(r"[^a-z]", "", m.group(1))
    return f"{street}{m.group(2)}{('-' + m.group(3)) if m.group(3) else ''}"


def enrich(l):
    text = " ".join(str(l.get(k) or "") for k in
                    ("title", "description", "features_text", "search_text", "dwelling_type", "price_text"))
    if l.get("bedrooms") is None and l.get("rooms"):
        l["bedrooms"] = max(l["rooms"] - 1, 0)
    l["type"] = l.get("type_hint") or classify_type(l.get("title") or "", f"{l.get('dwelling_type') or ''} {text}")
    if l["type"] == "unknown" and (l.get("bedrooms") or 0) >= 1:
        l["type"] = "apartment"
    tp = two_people(text)
    if tp is None and l.get("two_people_hint") is not None:
        tp = l["two_people_hint"]
    mp = l.get("max_persons_raw")
    if isinstance(mp, (int, str)) and str(mp).isdigit() and int(mp) < 20:
        tp = int(mp) >= 2
    if tp is None and l["type"] in ("apartment", "house") and (l.get("bedrooms") or 0) >= 1:
        tp = "likely"  # 1-bed apartments usually allow a couple unless stated
    l["two_people"] = tp
    if "utilities_included" not in l:
        l["utilities_included"] = utilities_flag(l.get("price_text") or "") if l.get("price_text") else None
        if l["utilities_included"] is None:
            l["utilities_included"] = utilities_flag(text)
    for k in ("search_text", "features_text", "type_hint", "two_people_hint", "first_seen_hint", "alert_source"):
        l.pop(k, None)
    if l.get("description"):
        l["description"] = l["description"][:600]
    lister.classify(l)
    return l


SHARED = re.compile(
    r"gedeelde\s+(keuken|badkamer|douche|toilet|voorzieningen)|shared\s+(kitchen|bathroom|toilet|facilities|house|flat|apartment)"
    r"|huisgenoten|housemates?|flatmates?|roommates?|onzelfstandig|non[- ]self[- ]contained|deelwonen|kamer\s+in\s+(een|studentenhuis)"
    r"|room\s+in\s+(a\s+)?(shared|student)|studentenhuis|student\s+house|hospita", re.I)


def is_shared(l):
    text = " ".join(str(l.get(k) or "") for k in ("title", "description", "features_text", "search_text", "dwelling_type"))
    title = (l.get("title") or "").lower()
    if l.get("type_hint") == "room" or re.match(r"\s*(kamer|room)\b", title):
        return True
    return bool(SHARED.search(text))


def name_of(l):
    return "email_alerts" if l.get("notes", "") and "email alert" in (l.get("notes") or "") else l.get("source")


def main(only=None):
    now = datetime.now(timezone.utc).isoformat(timespec="minutes")
    old = load(DATA, {"listings": []})
    prev = {l["key"]: l for l in old.get("listings", [])}
    cache = load(CACHE, {})
    hist = load(HISTORY, {})
    s = session()

    health, fresh = {}, []
    for name, fn in SOURCES.items():
        if only and name not in only:
            continue
        try:
            items = fn(s, cache)
            for i in items:
                i.setdefault("source", name)
            fresh.extend(items)
            counts = hist.setdefault(name, [])
            counts.append(len(items))
            del counts[:-14]
            avg = sum(counts[:-1]) / max(len(counts) - 1, 1) if len(counts) > 1 else None
            status = "ok"
            if len(items) == 0:
                status = "empty"
            elif avg and len(items) < 0.5 * avg:
                status = "dropped"
            health[name] = {"status": status, "count": len(items), "avg": round(avg, 1) if avg else None}
        except Exception as e:
            traceback.print_exc()
            health[name] = {"status": "error", "count": 0, "error": str(e)[:200]}
        print(f"{name}: {health[name]}", flush=True)

    # Private homes only: drop rooms and anything with shared facilities
    fresh = [l for l in fresh if not is_shared(l)]

    # Merge sources by address
    merged = {}
    for l in fresh:
        l = enrich(l)
        ak = addr_key(l)
        key = ak or l["url"]
        if key in merged:
            m = merged[key]
            if l["url"] not in [x["url"] for x in m["links"]]:
                m["links"].append({"source": l["source"], "url": l["url"]})
            for k, v in l.items():
                if m.get(k) in (None, "", "unknown") and v not in (None, ""):
                    m[k] = v
            m["lister"] = lister.merge(m.get("lister"), l.get("lister"))
            if m.get("two_people") in (None, "likely") and l.get("two_people") in (True, False):
                m["two_people"] = l["two_people"]
        else:
            if name_of(l) == "email_alerts":
                l["via_email"] = True
            l["key"] = key
            l["links"] = [{"source": l["source"], "url": l["url"]}]
            merged[key] = l

    # Carry first_seen; keep listings from failed sources (so an outage doesn't hide them)
    failed = {n for n, h in health.items() if h["status"] in ("error", "empty")}
    for key, l in merged.items():
        p = prev.get(key)
        l["first_seen"] = p["first_seen"] if p else (l.get("first_seen_hint") or now)
        l["last_seen"] = now
        l["active"] = True
    for key, p in prev.items():
        if key in merged or p.get("type") == "room" or is_shared(p):
            continue
        src = "email_alerts" if p.get("via_email") else p.get("source")
        if src in failed or (only and src not in only):
            p["stale"] = True
            merged[key] = p
        elif p.get("active"):
            p["active"] = False
            p["gone_since"] = now
            merged[key] = p
        elif p.get("gone_since", now) > _days_ago(14):
            merged[key] = p

    # Safety net: no alert-email tracking link (auto-login) may reach the public page
    for l in merged.values():
        for x in l.get("links") or []:
            x["url"] = clean_link(x["url"], x.get("source")) or x["url"]
            if x["url"] in FALLBACK.values() and "(search)" not in (x.get("source") or ""):
                x["source"] = f'{x.get("source")} (search)'
        l["links"] = [x for x in l.get("links") or [] if x["url"]]
        if l.get("url"):
            l["url"] = clean_link(l["url"], l.get("source")) or (l["links"][0]["url"] if l["links"] else "")

    for l in merged.values():
        if not l.get("lister"):  # carried over from an earlier run
            lister.classify(l)
    lister.flag_projects(list(merged.values()))

    listings = sorted(merged.values(), key=lambda x: x.get("first_seen", ""), reverse=True)
    save(DATA, {"updated": now, "health": health, "listings": listings})
    save(CACHE, cache)
    save(HISTORY, hist)
    print(f"Total merged listings: {len(listings)} (active {sum(1 for l in listings if l.get('active'))})")


def _days_ago(n):
    from datetime import timedelta
    return (datetime.now(timezone.utc) - timedelta(days=n)).isoformat(timespec="minutes")


if __name__ == "__main__":
    main(sys.argv[1:] or None)
