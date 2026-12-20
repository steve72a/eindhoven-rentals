"""Read listing alert emails (Pararius, Huurwoningen, Funda, ...) from a Gmail inbox.

Needs repository secrets GMAIL_USER and GMAIL_APP_PASSWORD. Every alert email
from the last DAYS days is parsed; listings are matched across runs by URL, so
re-reading the same email is harmless.
"""
import email
import hashlib
import imaplib
import os
import re
import unicodedata
from datetime import datetime, timedelta
from email.header import decode_header, make_header
from email.utils import parsedate_to_datetime
from urllib.parse import urlparse, parse_qs, unquote

from bs4 import BeautifulSoup
from ..common import save_debug, parse_price

DAYS = 21

# Which sender -> source name, and what a listing link looks like on that site
SITES = {
    "pararius": r"pararius\.(com|nl)/[a-z-]+-(for-rent|te-huur|zu-vermieten|a-louer)/eindhoven/",
    "huurwoningen": r"huurwoningen\.(nl|com)/(huren|[a-z-]+)/eindhoven/",
    "funda": r"funda\.nl/(en/)?detail/huur/eindhoven/",
    "kamernet": r"kamernet\.nl/.*for-rent/.*-eindhoven/",
    "holland2stay": r"holland2stay\.com/residences/",
    "wooniezie": r"wooniezie\.nl/aanbod/",
}
# Public search pages, used when a tracking link can't be resolved. Alert-email tracking links
# carry the alerts account's auto-login, so they must never be published.
FALLBACK = {
    "pararius": "https://www.pararius.nl/huurwoningen/eindhoven",
    "huurwoningen": "https://www.huurwoningen.nl/in/eindhoven/",
    "funda": "https://www.funda.nl/zoeken/huur?selected_area=%5B%22eindhoven%22%5D",
    "kamernet": "https://kamernet.nl/en/for-rent/properties-eindhoven",
    "holland2stay": "https://www.holland2stay.com/residences?city=Eindhoven",
    "wooniezie": "https://www.wooniezie.nl/aanbod/nu-te-huur",
}
TRACKING = re.compile(r"/ls/click|sendgrid|mandrillapp|list-manage|/wf/click|[?&](upn|token|login|auth)=", re.I)
POSTCODE = re.compile(r"\b56\d{2}\s?[A-Z]{2}\b")  # Eindhoven postcodes
SENSITIVE = re.compile(r"unsubscribe|afmeld|uitschrijv|abmeld|account|settings|instelling|login|token|profile", re.I)


def _decode(h):
    try:
        return str(make_header(decode_header(h or "")))
    except Exception:
        return h or ""


def _html_of(msg):
    html, text = None, None
    for part in msg.walk():
        ct = part.get_content_type()
        if ct in ("text/html", "text/plain") and not part.get_filename():
            payload = part.get_payload(decode=True)
            if payload is None:
                continue
            body = payload.decode(part.get_content_charset() or "utf-8", "replace")
            if ct == "text/html" and html is None:
                html = body
            elif ct == "text/plain" and text is None:
                text = body
    return html, text


def _embedded(href):
    """A real URL carried in a query parameter (redirect=..., url=...), if any."""
    for vals in parse_qs(urlparse(href).query).values():
        for v in vals:
            v = unquote(v)
            if v.startswith("http"):
                return v
    return None


def _unwrap(href, resolver):
    """Return the real listing URL behind tracking links when we can."""
    return _embedded(href) or resolver(href)


def clean_link(url, src):
    """Plain listing URL with no query/fragment; a public search page if it is still a tracking link."""
    if not url:
        return url
    if TRACKING.search(url):
        return FALLBACK.get(src, url.split("?")[0] if not re.search(r"/ls/click", url) else "")
    return url


PHOTO_ID = re.compile(r"casco-media[^'\"\s)]*/listings/api/media/([0-9a-f]{8})-[0-9a-f-]{27}", re.I)
PARARIUS_TYPE = {"studio": "studio", "huis": "huis", "house": "huis", "woning": "huis", "kamer": "kamer", "room": "kamer"}


def _slug(text):
    t = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", t).strip("-")


def _photo_id(a):
    """Listing id from the card's photo URL: Pararius/Huurwoningen use its first 8 hex chars in listing URLs."""
    node = a
    for _ in range(12):
        node = node.parent
        if node is None:
            return None
        if len(node.get_text(" ", strip=True)) > 600:
            return None
        ids = {m.lower() for m in PHOTO_ID.findall(str(node))}
        if len(ids) > 1:
            return None  # reached a block with several listings: not this card
        if ids:
            return ids.pop()
    return None


def _direct_url(src, pid, street, kind):
    """Rebuild the public listing URL (the tracking links are blocked for servers and carry a login)."""
    if not pid or not street:
        return None
    if src == "huurwoningen":
        return f"https://www.huurwoningen.nl/huren/eindhoven/{pid}/{_slug(street)}/"
    if src == "pararius":
        t = PARARIUS_TYPE.get((kind or "").lower(), "appartement")
        return f"https://www.pararius.nl/{t}-te-huur/eindhoven/{pid}/{_slug(street)}"
    return None


def _sanitize(html):
    """Public repo: strip emails, tokens and every query string, in links AND in visible text."""
    html = re.sub(r"[\w.+-]+@[\w-]+\.[\w.]+", "[email]", html)
    html = re.sub(r"(https?://[^\s\"'<>?]+)\?[^\s\"'<>]*", r"\1", html)
    html = re.sub(r"(token|code|key|hash|sig|signature|auth)[=:][^\s\"'<>&]+", r"\1=[redacted]", html, flags=re.I)
    html = re.sub(r'href="[^"]*"', lambda m: 'href="[redacted]"' if SENSITIVE.search(m.group(0))
                  else re.sub(r"\?[^\"]*", "", m.group(0)), html)
    return html


def _source_for(sender, subject):
    s = f"{sender} {subject}".lower()
    for name in SITES:
        if name in s:
            return name
    return None


def email_alerts(s, cache):
    user, pw = os.environ.get("GMAIL_USER"), os.environ.get("GMAIL_APP_PASSWORD")
    if not user or not pw:
        raise RuntimeError("GMAIL_USER / GMAIL_APP_PASSWORD secrets not set yet")

    resolved = cache.setdefault("_redirects", {})
    resolved_status = {}

    # Old cache entries were keyed by the raw tracking URL (which logs you in): drop them.
    for k in [k for k in resolved if k.startswith("http")]:
        del resolved[k]

    def resolver(url):
        ck = hashlib.sha256(url.encode()).hexdigest()[:24]
        if ck in resolved:
            return resolved[ck]
        target, found = url, None
        try:
            # Stop as soon as a listing URL shows up, so we never follow it into an auto-login.
            for _ in range(6):
                r = s.get(target, allow_redirects=False, timeout=15, stream=True)
                r.close()
                resolved_status[url] = r.status_code
                loc = r.headers.get("Location")
                if not loc or r.status_code not in (301, 302, 303, 307, 308):
                    break
                target = loc if loc.startswith("http") else requests_join(target, loc)
                for cand in (target, _embedded(target) or ""):
                    if any(re.search(p, cand) for p in SITES.values()):
                        found = cand.split("?")[0].split("#")[0]
                        break
                if found:
                    break
        except Exception as e:
            resolved_status[url] = type(e).__name__
        if found:
            resolved[ck] = found  # cache successes only, so a failed lookup is retried next run
        return found or url

    # App passwords are shown as "abcd efgh ijkl mnop"; stray spaces/newlines in the secret break LOGIN.
    user, pw = user.strip(), re.sub(r"\s+", "", pw)
    for attempt in range(2):
        M = imaplib.IMAP4_SSL("imap.gmail.com")
        try:
            M.login(user, pw)
            break
        except imaplib.IMAP4.error:
            M.shutdown()
            if attempt:
                raise
            import time
            time.sleep(20)  # Gmail sometimes rejects a login once; retry before giving up
    M.select("INBOX", readonly=True)
    since = (datetime.utcnow() - timedelta(days=DAYS)).strftime("%d-%b-%Y")
    _, ids = M.search(None, f'(SINCE "{since}")')
    out, seen, link_log = [], set(), []
    for num in ids[0].split()[-400:]:
        _, data = M.fetch(num, "(RFC822)")
        msg = email.message_from_bytes(data[0][1])
        sender, subject = _decode(msg.get("From")), _decode(msg.get("Subject"))
        src = _source_for(sender, subject)
        if not src:
            continue
        try:
            when = parsedate_to_datetime(msg.get("Date")).isoformat(timespec="minutes")
        except Exception:
            when = None
        html, text = _html_of(msg)
        if not html and text:
            html = "<pre>" + re.sub(r"(https?://\S+)", r'<a href="\1">\1</a>', text) + "</pre>"
        if not html:
            continue
        # keep the newest email per source as a (sanitized) sample
        save_debug(f"email_{src}.html", f"<!-- subject: {subject} -->\n" + _sanitize(html))
        soup = BeautifulSoup(html, "html.parser")
        for a in soup.find_all("a", href=True):
            href = a["href"].strip()
            name = a.get_text(" ", strip=True)
            if not href.startswith("http") or SENSITIVE.search(href) or len(name) < 3:
                continue
            # the listing "card" = nearest small ancestor with a postcode and a price
            card, node = "", a
            for _ in range(8):
                node = node.parent
                if node is None:
                    break
                t = node.get_text(" ", strip=True)
                if len(t) > 500:
                    break
                if "€" in t and POSTCODE.search(t):
                    card = t
                    break
            if not card:
                continue
            kind = re.search(r"\b(Appartement|Apartment|Studio|Huis|House|Kamer|Room|Woning)\b", card, re.I)
            direct = None if re.search(SITES[src], href) else _direct_url(src, _photo_id(a), name, kind and kind.group(1))
            url = href if re.search(SITES[src], href) else (direct or _unwrap(href, resolver))
            if re.search(SITES[src], url):
                url = url.split("?")[0].split("#")[0]
            else:
                url = clean_link(href, src)  # never publish the tracking link itself
            link_log.append(f"{src}\t{href.split('?')[0][:60]}\t->\t{url.split('?')[0][:120]}\t{resolved_status.get(href, '')}")
            pc = POSTCODE.search(card)
            m2 = re.search(r"(\d{2,3})\s*m(²|2)", card)
            rooms = re.search(r"(\d+)\s*(kamers?|rooms?)", card, re.I)
            hood = re.search(r"Eindhoven\s*\(([^)]+)\)", card)
            if "eindhoven" not in card.lower():
                continue
            price = parse_price(card)
            dedup = f"{src}|{name.lower()}|{pc.group(0).replace(' ', '').upper()}|{price}"
            if dedup in seen:
                continue
            seen.add(dedup)
            out.append({
                "url": url,
                "id": dedup,
                "title": f"{kind.group(1).title() + ' ' if kind else ''}{name}",
                "address": f"{name}, {pc.group(0)} Eindhoven" + (f" ({hood.group(1)})" if hood else ""),
                "price": price,
                "price_text": card[:200],
                "size_m2": int(m2.group(1)) if m2 else None,
                "rooms": int(rooms.group(1)) if rooms else None,
                "furnished": "Furnished" if re.search(r"gemeubileerd|furnished", card, re.I) else
                             ("Upholstered" if re.search(r"gestoffeerd|upholstered", card, re.I) else None),
                "search_text": card,
                "alert_source": src,
                "first_seen_hint": when,
                "notes": f"From {src} email alert (utilities usually excluded)." + ("" if re.search(SITES[src], url) else f" Direct link not found: search {name} on {src}."),
            })
    M.logout()
    save_debug("email_links.txt", "\n".join(l for l in link_log if not SENSITIVE.search(l))[:50000])
    for l in out:
        l["source"] = l["alert_source"]
    return out


def requests_join(base, loc):
    from urllib.parse import urljoin
    return urljoin(base, loc)
