"""Read-only check of the alert inbox: prints public listing facts for homes that did not reach the site."""
import email
import imaplib
import os
import re
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime

import requests
from bs4 import BeautifulSoup
from . import run
from .sources import email_alerts as ea

site = {m.replace(" ", "") for m in ea.POSTCODE.findall(open("docs/data.json", encoding="utf-8").read())}
ea.save_debug = lambda *a: None
items = ea.email_alerts(requests.Session(), {})
parsed = {}
for i in items:
    parsed.setdefault(ea.POSTCODE.search(i["address"]).group(0).replace(" ", ""), []).append(i)
M = imaplib.IMAP4_SSL("imap.gmail.com")
M.login(os.environ["GMAIL_USER"].strip(), re.sub(r"\s+", "", os.environ["GMAIL_APP_PASSWORD"]))
M.select("INBOX", readonly=True)
since = (datetime.utcnow() - timedelta(days=14)).strftime("%d-%b-%Y")
_, ids = M.search(None, f'(SINCE "{since}")')
done = set()
print("== start")
for num in ids[0].split():
    _, data = M.fetch(num, "(BODY.PEEK[])")
    msg = email.message_from_bytes(data[0][1])
    src = ea._source_for(ea._decode(msg.get("From")), ea._decode(msg.get("Subject")))
    if not src:
        continue
    when = parsedate_to_datetime(msg.get("Date")).strftime("%m-%d")
    html, text = ea._html_of(msg)
    t = BeautifulSoup(html or text or "", "html.parser").get_text(" ", strip=True)
    counts = re.findall(r"\b(\d{1,3}|alle|all|meer|more)\s+(nieuwe|new|andere|other|meer|more|woningen|huurwoningen|resultaten|results|properties|homes)\b", t, re.I)
    links = sum(bool(re.search(r"(bekijk|toon|view|see|show) (alle|all|meer|more)", a.get_text(" ", strip=True), re.I))
                for a in BeautifulSoup(html or "", "html.parser").find_all("a"))
    print(when, src, "cards", len(re.findall(r"€", t)), "count phrases", counts[:4], "view-all links", links)
    for m in ea.POSTCODE.finditer(t):
        pc = m.group(0).replace(" ", "")
        if pc in site or (src, pc) in done:
            continue
        done.add((src, pc))
        ps = parsed.get(pc, [])
        price = re.search(r"€\s*[\d.,]+", t[m.start():m.start() + 200])
        why = [("dropped as shared/room" if run.is_shared(i) else "kept") + f" {i['title']} {i['price']}" for i in ps] or "NOT PARSED"
        print("   missing", pc, price and price.group(0), why)
M.logout()
