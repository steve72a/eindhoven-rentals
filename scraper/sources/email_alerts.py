"""Read listing alert emails (Pararius, Huurwoningen, Funda, ...) from a Gmail inbox.

Needs repository secrets GMAIL_USER and GMAIL_APP_PASSWORD. Every alert email
from the last DAYS days is parsed; listings are matched across runs by URL, so
re-reading the same email is harmless.
"""
import email
import imaplib
import os
import re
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


def _unwrap(href, resolver):
    """Return the real listing URL behind tracking links when we can."""
    q = parse_qs(urlparse(href).query)
    for k in ("url", "u", "redirect", "target", "destination", "link"):
        if k in q and q[k][0].startswith("http"):
            return unquote(q[k][0])
    return resolver(href)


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

    def resolver(url):
        if url in resolved:
            return resolved[url]
        target = url
        try:
            for _ in range(4):
                r = s.get(target, allow_redirects=False, timeout=15, stream=True)
                r.close()
                loc = r.headers.get("Location")
                if not loc or r.status_code not in (301, 302, 303, 307, 308):
                    break
                target = loc if loc.startswith("http") else requests_join(target, loc)
                if any(re.search(p, target) for p in SITES.values()):
                    break
        except Exception:
            pass
        resolved[url] = target.split("?")[0]
        return resolved[url]

    M = imaplib.IMAP4_SSL("imap.gmail.com")
    M.login(user, pw)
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
            if not href.startswith("http") or SENSITIVE.search(href):
                continue
            url = href if re.search(SITES[src], href) else _unwrap(href, resolver)
            url = url.split("?")[0].split("#")[0]
            link_log.append(f"{src}\t{href.split('?')[0][:80]}\t->\t{url[:120]}")
            if not re.search(SITES[src], url) or url in seen:
                continue
            seen.add(url)
            # the listing "card" = nearest ancestor that mentions a price
            card, node = a.get_text(" ", strip=True), a
            for _ in range(8):
                node = node.parent
                if node is None:
                    break
                t = node.get_text(" ", strip=True)
                if "€" in t:
                    card = t
                    break
            if len(card) > 600:  # ancestor spans several listings: fall back to the link text
                card = a.get_text(" ", strip=True) or card[:300]
            m2 = re.search(r"(\d{2,3})\s*m(²|2)", card)
            rooms = re.search(r"(\d+)\s*(kamers?|rooms?)", card, re.I)
            slug = urlparse(url).path.rstrip("/").split("/")[-1].replace("-", " ")
            title = a.get_text(" ", strip=True) or slug
            out.append({
                "url": url,
                "id": url,
                "title": title[:120] if len(title) > 3 else slug,
                "address": f"{title[:120]}, Eindhoven",
                "price": parse_price(card) if "€" in card else None,
                "price_text": card[:200],
                "size_m2": int(m2.group(1)) if m2 else None,
                "rooms": int(rooms.group(1)) if rooms else None,
                "search_text": card,
                "alert_source": src,
                "first_seen_hint": when,
                "notes": f"From {src} email alert.",
            })
    M.logout()
    save_debug("email_links.txt", "\n".join(l for l in link_log if not SENSITIVE.search(l))[:50000])
    for l in out:
        l["source"] = l["alert_source"]
    return out


def requests_join(base, loc):
    from urllib.parse import urljoin
    return urljoin(base, loc)
