"""Read-only check of the alert inbox: prints dates and counts only (no addresses, subjects or links)."""
import email
import imaplib
import json
import os
import re
from collections import Counter
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime, parseaddr

from bs4 import BeautifulSoup
from .sources.email_alerts import _decode, _html_of, _source_for, POSTCODE

known = {m.replace(" ", "") for m in POSTCODE.findall(open("docs/data.json", encoding="utf-8").read())}
M = imaplib.IMAP4_SSL("imap.gmail.com")
M.login(os.environ["GMAIL_USER"].strip(), re.sub(r"\s+", "", os.environ["GMAIL_APP_PASSWORD"]))
since = (datetime.utcnow() - timedelta(days=14)).strftime("%d-%b-%Y")
for label, box in (("inbox", "INBOX"), ("spam", '"[Gmail]/Spam"')):
    typ, _ = M.select(box, readonly=True)
    if typ != "OK":
        print(label, "not readable")
        continue
    _, ids = M.search(None, f'(SINCE "{since}")')
    nums = ids[0].split()
    other = Counter()
    print(f"== {label}: {len(nums)} mails in 14 days")
    for num in nums:
        _, data = M.fetch(num, "(BODY.PEEK[])")
        msg = email.message_from_bytes(data[0][1])
        sender = _decode(msg.get("From"))
        src = _source_for(sender, _decode(msg.get("Subject")))
        try:
            when = parsedate_to_datetime(msg.get("Date")).strftime("%m-%d %H:%M%z")
        except Exception:
            when = "?"
        if not src:
            other[when[:5]] += 1
            continue
        html, text = _html_of(msg)
        t = BeautifulSoup(html or text or "", "html.parser").get_text(" ", strip=True)
        pcs = {p.replace(" ", "") for p in POSTCODE.findall(t)}
        print(f"{when} {src} postcodes={len(pcs)} not_on_site={len(pcs - known)} prices={t.count('€')} eindhoven={t.lower().count('eindhoven')}")
    print("unrecognised senders per day:", dict(other))
M.logout()
