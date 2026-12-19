"""
Auto Product Review: mausam aur trend se vishay chunta hai, Amazon search se ASLI product
dhoondhta hai (apne Associates tag ke saath) aur uska review banakar publish karta hai.

Agar Amazon search block kare ya koi product na mile, to purani tarah Buying Guide bana deta hai
(auto_guide.py), taaki din ka slot khali na jaye.

Website repo (bgtech) ke folder me chalta hai. DRY_RUN=true par kuch publish nahi hota.
"""
import asyncio
import json
import logging
import os
import re
import sys
import urllib.parse
from datetime import datetime, timedelta

import requests
from bs4 import BeautifulSoup

import amazon_to_blogger as bot
import auto_guide

REPEAT_GAP_DAYS = 14
TRIES = 4  # ek slot me zyada se zyada itne product try karenge
BLOCKED = ("robot check", "captcha", "automated access", "enter the characters you see below")
DESKTOP_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Mobile Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-IN,en;q=0.9,hi;q=0.8",
}


def pick_topic(products, today, trends):
    """Pehle trend wala, fir jo sabse purana (ya kabhi nahi) hua, fir mausami -- guide jaisa hi."""
    last = {}
    for p in products:
        if p.get("auto_topic"):
            last[p["auto_topic"]] = max(last.get(p["auto_topic"], ""), p.get("date", ""))
    cutoff = (today - timedelta(days=REPEAT_GAP_DAYS)).strftime("%Y-%m-%d")
    options = []
    for order, (name, category, months, _points) in enumerate(auto_guide.TOPICS):
        used = last.get(name, "")
        if today.month not in months or used > cutoff:
            continue
        hit = any(name.lower() in t for t in trends)
        options.append(((not hit, used, months == auto_guide.ALWAYS, order), name))
    return min(options)[1] if options else None


def parse_search(html):
    """Search page se (asin, title) ki list, sponsored result chhodkar.
    Pehle desktop layout (data-asin wale result div), na mile to kisi bhi /dp/ASIN link se."""
    soup = BeautifulSoup(html, "html.parser")
    found, seen = [], set()
    for div in soup.select("div[data-asin]"):
        asin = (div.get("data-asin") or "").strip().upper()
        if not re.fullmatch(r"[A-Z0-9]{10}", asin) or asin in seen:
            continue
        classes = " ".join(div.get("class", []))
        if "AdHolder" in classes or "sponsored" in div.get_text(" ", strip=True).lower()[:200]:
            continue
        h2 = div.find("h2")
        seen.add(asin)
        found.append((asin, h2.get_text(" ", strip=True) if h2 else ""))
    if found:
        return found
    for a in soup.find_all("a", href=True):
        m = re.search(r"/dp/([A-Z0-9]{10})", a["href"])
        if not m or m.group(1) in seen or "sspa" in a["href"] or "/slredirect" in a["href"]:
            continue
        seen.add(m.group(1))
        found.append((m.group(1), a.get_text(" ", strip=True)))
    return found


def search_products(topic, tag):
    url = "https://www.amazon.in/s?" + urllib.parse.urlencode({"k": topic})
    for label, ua in (("mobile", HEADERS["User-Agent"]), ("desktop", DESKTOP_UA)):
        try:
            res = requests.get(url, headers={**HEADERS, "User-Agent": ua}, timeout=25)
        except requests.RequestException as e:
            logging.warning("Amazon search fail (%s): %s", label, type(e).__name__)
            continue
        soup = BeautifulSoup(res.text, "html.parser")
        title = soup.title.get_text(" ", strip=True)[:90] if soup.title else ""
        head = res.text[:3000].lower()
        found = parse_search(res.text)
        logging.info("Amazon search [%s]: HTTP %s, %s bytes, title=%r, data-asin divs=%s, products=%s",
                     label, res.status_code, len(res.text), title,
                     len(soup.select("div[data-asin]")), len(found))
        if res.status_code >= 400 or any(m in head for m in BLOCKED) or not found:
            continue
        return found
    return []


def used_asins(products):
    return {m.upper() for p in products
            for m in re.findall(r"/(?:dp|gp/product)/([A-Za-z0-9]{10})", p.get("buy_url", ""))}


def main():
    dry_run = os.getenv("DRY_RUN", "true").lower() != "false"
    tag = os.getenv("AMAZON_TAG", "").strip()
    now = datetime.now(auto_guide.IST)
    today = now.strftime("%Y-%m-%d")
    slot = next((n for n, (a, b) in auto_guide.SLOTS.items() if a <= now.hour < b), None)

    with open(bot.PRODUCTS_JSON_PATH, encoding="utf-8") as f:
        products = json.load(f)

    if not dry_run:
        if not re.fullmatch(r"[A-Za-z0-9_-]+-21", tag):
            print("AMAZON_TAG set nahi hai (jaise yourname-21) -- kuch publish nahi hoga.")
            return 0
        slot_key = f"{today} {slot}"
        if not slot or any(p.get("guide_slot") == slot_key or p.get("auto_slot") == slot_key for p in products):
            print(f"Kuch nahi karna: slot={slot}")
            return 0

    topic = pick_topic(products, now, auto_guide.trending_terms())
    if not topic:
        print("Is mahine ke saare vishay haal me ho chuke hain -- guide try karte hain.")
        return fallback_guide()
    print(f"Vishay: {topic}")

    taken = used_asins(products)
    candidates = [(a, t) for a, t in search_products(topic, tag) if a not in taken][:TRIES]
    print("Candidates:", [f"{a} {t[:40]}" for a, t in candidates])
    if not candidates:
        print("Amazon se product nahi mila -- guide banate hain.")
        return fallback_guide()
    if dry_run:
        print("DRY RUN: kuch publish nahi hua.")
        return 0

    extra = {"auto_topic": topic, "auto_slot": f"{today} {slot}"}
    for asin, title in candidates:
        url = f"https://www.amazon.in/dp/{asin}?tag={tag}"
        try:
            ok = asyncio.run(bot.process_and_publish(url, extra=extra))
        except Exception as e:  # ek product ki galti se poora slot na jaye
            logging.error("Product fail (%s): %s", asin, type(e).__name__)
            ok = False
        if ok:
            return 0
        logging.warning("Ye product nahi bana (%s), agla try kar rahe hain", asin)
    auto_guide.notify(f"⚠️ {topic}: {len(candidates)} product try hue, koi nahi bana -- guide banate hain.")
    return fallback_guide()


def fallback_guide():
    auto_guide.main()
    return 0


if __name__ == "__main__":
    sys.exit(main())
