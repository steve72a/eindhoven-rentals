"""Pararius and Huurwoningen.nl share the same listing markup."""
import re
from urllib.parse import urljoin
from bs4 import BeautifulSoup
from ..common import get, parse_price, parse_int, save_debug

MAX_PAGES = 15


def _text(el):
    return el.get_text(" ", strip=True) if el else ""


def parse_search(html, base):
    soup = BeautifulSoup(html, "html.parser")
    out = []
    for item in soup.select("section.listing-search-item"):
        a = item.select_one("a.listing-search-item__link--title") or item.select_one("h2 a, a[href]")
        if not a or not a.get("href"):
            continue
        url = urljoin(base, a["href"].split("?")[0])
        title = _text(a)
        sub = _text(item.select_one(".listing-search-item__sub-title"))
        price_txt = _text(item.select_one(".listing-search-item__price"))
        size = _text(item.select_one(".illustrated-features__item--surface-area"))
        rooms = _text(item.select_one(".illustrated-features__item--number-of-rooms"))
        interior = _text(item.select_one(".illustrated-features__item--interior"))
        agent = _text(item.select_one(".listing-search-item__info a, .listing-search-item__info"))
        out.append({
            "url": url,
            "id": url.rstrip("/").split("/")[-2] if url.count("/") > 4 else url,
            "title": title,
            "address": f"{title}, {sub}".strip(", "),
            "price": parse_price(price_txt),
            "price_text": price_txt,
            "size_m2": parse_int(size),
            "rooms": parse_int(rooms),
            "furnished": interior or None,
            "agent": agent or None,
            "search_text": _text(item),
        })
    return out


def parse_detail(html):
    soup = BeautifulSoup(html, "html.parser")
    feats = {}
    for dt in soup.select("dt.listing-features__term"):
        dd = dt.find_next_sibling("dd")
        feats[_text(dt).lower()] = _text(dd)
    desc = _text(soup.select_one(".listing-detail-description__additional")) or _text(
        soup.select_one(".listing-detail-description"))
    return feats, desc


def scrape(s, name, first_url, page_url_fmt, base, detail_cache):
    listings = []
    seen = set()
    for page in range(1, MAX_PAGES + 1):
        url = first_url if page == 1 else page_url_fmt.format(page=page)
        r = get(s, url)
        if page == 1:
            save_debug(f"{name}_search.html", f"<!-- status {r.status_code} -->\n" + r.text)
        if r.status_code != 200:
            if page == 1:
                raise RuntimeError(f"HTTP {r.status_code} on {url}")
            break
        items = parse_search(r.text, base)
        new = [i for i in items if i["url"] not in seen]
        if not new:
            break
        for i in new:
            seen.add(i["url"])
        listings.extend(new)
    # Details only for listings we have not seen before (cached across runs)
    debug_saved = False
    for l in listings:
        cached = detail_cache.get(l["url"])
        if cached is None:
            try:
                r = get(s, l["url"])
                if not debug_saved:
                    save_debug(f"{name}_detail.html", r.text)
                    debug_saved = True
                if r.status_code == 200:
                    feats, desc = parse_detail(r.text)
                    cached = {"features": feats, "description": desc[:4000]}
                    detail_cache[l["url"]] = cached
            except Exception as e:  # noqa
                cached = None
        if cached:
            f = cached["features"]
            l["description"] = cached["description"]
            l["features_text"] = " | ".join(f"{k}: {v}" for k, v in f.items())
            for k, v in f.items():
                if "bedroom" in k or "slaapkamer" in k:
                    l["bedrooms"] = parse_int(v)
                if k in ("rental price", "huurprijs", "rent price") or "price" in k or "prijs" in k:
                    l["price_text"] = f"{l.get('price_text','')} | {k}: {v}"
                if "available" in k or "beschikbaar" in k or "aanvaarding" in k:
                    l["available"] = v
                if "type" in k and ("dwelling" in k or "woning" in k or "house" in k or "property" in k):
                    l["dwelling_type"] = v
    return listings


def pararius(s, cache):
    base = "https://www.pararius.com"
    return scrape(
        s, "pararius",
        f"{base}/apartments/eindhoven/0-1700",
        f"{base}/apartments/eindhoven/0-1700/page-{{page}}",
        base, cache,
    )


def huurwoningen(s, cache):
    base = "https://www.huurwoningen.nl"
    return scrape(
        s, "huurwoningen",
        f"{base}/in/eindhoven/?price=0-1700",
        f"{base}/in/eindhoven/?price=0-1700&page={{page}}",
        base, cache,
    )
