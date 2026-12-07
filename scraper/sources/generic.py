"""Generic link-harvesting collector for sites without a dedicated parser.

It fetches a listing page, keeps links that look like Eindhoven rental detail
pages, and reads price / m2 from the surrounding card text. Data is thinner
than the dedicated parsers, but it means a new listing on that site still
shows up.
"""
import re
import json
from urllib.parse import urljoin, urlparse
from bs4 import BeautifulSoup
from ..common import get, save_debug, parse_price, parse_int

SKIP = re.compile(r"(contact|vestiging|about|over-ons|blog|news|nieuws|login|register|faq|privacy|"
                  r"cookie|vacature|verhuren|landlord|verhuurder|makelaars?/|real-estate-agent|"
                  r"/makler|/immobilier|search|zoeken\?|\.pdf|\.jpg|mailto:|tel:|#)", re.I)


def _card_text(a):
    node = a
    for _ in range(6):
        if node.parent is None:
            break
        node = node.parent
        txt = node.get_text(" ", strip=True)
        if "€" in txt and len(txt) < 1500:
            return txt
    return a.get_text(" ", strip=True)


def harvest(html, base, href_re, require_eindhoven=True):
    soup = BeautifulSoup(html, "html.parser")
    out, seen = [], set()
    for a in soup.find_all("a", href=True):
        href = urljoin(base, a["href"]).split("#")[0]
        if href in seen or not re.search(href_re, href, re.I) or SKIP.search(urlparse(href).path):
            continue
        card = _card_text(a)
        if require_eindhoven and "eindhoven" not in (href + card).lower():
            continue
        seen.add(href)
        m2 = re.search(r"(\d{2,3})\s*m(²|2)", card)
        price = parse_price(card) if "€" in card else None
        title = a.get_text(" ", strip=True) or urlparse(href).path.rstrip("/").split("/")[-1].replace("-", " ")
        out.append({
            "url": href,
            "id": href,
            "title": title[:120],
            "address": title[:120],
            "price": price,
            "price_text": card[:200],
            "size_m2": int(m2.group(1)) if m2 else None,
            "search_text": card[:1500],
        })
    return out


def make(name, url, href_re, require_eindhoven=True, max_items=300):
    def scrape(s, cache):
        r = get(s, url)
        save_debug(f"{name}.html", f"<!-- status {r.status_code} -->\n" + r.text)
        if r.status_code != 200:
            raise RuntimeError(f"HTTP {r.status_code}")
        return harvest(r.text, url, href_re, require_eindhoven)[:max_items]
    scrape.__name__ = name
    return scrape


# Portals that need a dedicated parser later; for now harvested generically.
SOURCES = {
    "funda": make("funda", "https://www.funda.nl/zoeken/huur?selected_area=%5B%22eindhoven%22%5D&price=%220-1700%22",
                  r"/detail/huur/eindhoven/"),
    "kamernet": make("kamernet", "https://kamernet.nl/en/for-rent/properties-eindhoven?maxRent=17",
                     r"/for-rent/(apartment|studio|room)-eindhoven/"),
    "housinganywhere": make("housinganywhere", "https://housinganywhere.com/s/Eindhoven--Netherlands/apartment-for-rent",
                            r"/room/ut\d+|/(apartment|studio)-for-rent/", require_eindhoven=False),
    "iamexpat": make("iamexpat", "https://www.iamexpat.nl/housing/rentals/eindhoven",
                     r"/housing/rental-properties/eindhoven/(apartment|studio|house)/"),
    "huurzone": make("huurzone", "https://www.huurzone.nl/en/rental-homes/eindhoven",
                     r"/(huurwoning|rental-home|en/rental)s?/.*eindhoven|/eindhoven/.+\d"),
    "marktplaats": make("marktplaats", "https://www.marktplaats.nl/l/huizen-en-kamers/huizen-te-huur/q/eindhoven/",
                        r"/v/huizen-en-kamers/huizen-te-huur/a\d+"),
    # Letting agencies (own websites)
    "rotsvast": make("rotsvast", "https://www.rotsvast.nl/en/rent-an-apartment-in-eindhoven/",
                     r"/huren/.*eindhoven|/rent/.*eindhoven"),
    "househunting": make("househunting", "https://househunting.nl/woningaanbod/?city=Eindhoven",
                         r"/woningaanbod/.+|/woning/.+"),
    "stoit": make("stoit", "https://www.stoit.nl/woningaanbod/", r"eindhoven"),
    "friendlyhousing": make("friendlyhousing", "https://www.friendlyhousing.nl/nl/aanbod", r"/aanbod/.+"),
}
