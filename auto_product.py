"""
Auto Product Review (link ki queue se).

Har slot me:
  1. queue.txt ka agla naya link uthata hai (mausam/trend wale topic wale pehle)
  2. product page se jankari nikalkar review banata hai (amazon_to_blogger.process_and_publish)
  3. Buy link ko EarnKaro API se affiliate link me badalta hai (fail ho to asli link hi rehta hai)
  4. queue khali ho ya koi link na bane to us slot me kuch post nahi hota (Telegram par suchna aati hai)

queue.txt ka format (har line me ek link; `#` wali lines ignore):
    https://www.amazon.in/dp/B0XXXXXXXX
    heater | https://www.flipkart.com/....

Website repo (bgtech) ke folder me chalta hai. DRY_RUN=true par kuch publish nahi hota.
"""
import asyncio
import json
import logging
import os
import re
import sys
import time
from datetime import datetime

import requests

import amazon_to_blogger as bot
import auto_discover
import auto_guide

QUEUE_FILE = os.getenv("QUEUE_FILE") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "queue.txt")
STATE_PATH = os.path.join("data", "queue_state.json")  # website repo me; kaun se link fail hue
EARNKARO_URL = "https://ekaro-api.affiliaters.in/api/converter/public"
TRIES = 3        # ek slot me zyada se zyada itne link try honge
MAX_FAILS = 3    # itni baar fail hua link queue se hamesha ke liye skip


def key_of(url):
    """Ek hi product ke alag-alag link ek jaise pehchane jayein (ASIN / Flipkart pid)."""
    m = re.search(r"/(?:dp|gp/product)/([A-Za-z0-9]{10})", url)
    if m:
        return "asin:" + m.group(1).upper()
    m = re.search(r"[?&]pid=([A-Za-z0-9]+)", url)
    if m and "flipkart" in url.lower():
        return "fk:" + m.group(1).upper()
    return url.split("#")[0].rstrip("/").lower()


def parse_queue(text):
    """[(topic, url)] -- duplicate aur `#` wali lines hata kar, queue ke kram me."""
    items, seen = [], set()
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        m = re.search(r"https?://\S+", line)
        if not m:
            continue
        url = m.group(0).rstrip(",;")
        topic = line[:m.start()].replace("|", " ").strip()
        k = key_of(url)
        if k in seen:
            continue
        seen.add(k)
        items.append((topic, url))
    return items


def used_keys(products):
    keys = set()
    for p in products:
        for field in ("source_url", "buy_url"):
            if p.get(field):
                keys.add(key_of(p[field]))
    return keys


def season_rank(topic, now, trends):
    """0 = abhi ke mausam/trend ka topic, 1 = topic nahi diya ya anjaan, 2 = doosre mausam ka."""
    if not topic:
        return 1
    t = topic.lower()
    in_season = [n.lower() for n, _c, months, _p in auto_guide.TOPICS if now.month in months]
    off_season = [n.lower() for n, _c, months, _p in auto_guide.TOPICS if now.month not in months]
    if any(t in tr for tr in trends) or any(t in n or n in t for n in in_season):
        return 0
    if any(t in n or n in t for n in off_season):
        return 2
    return 1


def load_state():
    try:
        with open(STATE_PATH, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data.get("failed"), dict) else {"failed": {}}
    except (OSError, ValueError):
        return {"failed": {}}


def save_state(state):
    os.makedirs("data", exist_ok=True)
    with open(STATE_PATH, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2, ensure_ascii=False)


def earnkaro_link(url, api_key):
    """url ko EarnKaro affiliate link me badalta hai. Fail par None (key kabhi log nahi hoti)."""
    for attempt in range(2):
        try:
            res = requests.post(
                EARNKARO_URL,
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json={"deal": url, "convert_option": "convert_only"},
                timeout=25,
            )
        except requests.RequestException as e:
            logging.warning("EarnKaro request fail: %s", type(e).__name__)
            time.sleep(3)
            continue
        if res.status_code == 200:
            try:
                data = res.json()
            except ValueError:
                data = {}
            found = re.search(r"https?://\S+", str(data.get("data", ""))) if data.get("success") == 1 else None
            if found and found.group(0) != url:
                return found.group(0)
            logging.warning("EarnKaro: link badla nahi / jawab alag tha")
            return None
        logging.warning("EarnKaro HTTP %s: %s", res.status_code, (res.text or "")[:150])
        if res.status_code in (400, 401):  # dobara try se fayda nahi (store nahi / key galat)
            return None
        time.sleep(3)
    return None


def amazon_tagged(url):
    """Amazon लिंक पर अपना Associates tag (AMAZON_TAG) लगाता है -- EarnKaro Amazon लिंक नहीं बदलता। tag न हो तो None."""
    tag = os.getenv("AMAZON_TAG", "").strip()
    host = re.sub(r"^https?://", "", url).split("/")[0].lower()
    if not tag or not (host == "amazon.in" or host.endswith(".amazon.in")):
        return None
    m = re.search(r"/(?:dp|gp/product)/([A-Za-z0-9]{10})", url)
    return f"https://www.amazon.in/dp/{m.group(1).upper()}?tag={tag}" if m else None


def affiliate_link(url, api_key):
    """Amazon -> अपना Associates tag; बाकी (Flipkart आदि) -> EarnKaro API।"""
    return amazon_tagged(url) or earnkaro_link(url, api_key)


def saved_this_slot(url, slot_key):
    try:
        with open(bot.PRODUCTS_JSON_PATH, encoding="utf-8") as f:
            return any(p.get("source_url") == url and p.get("auto_slot") == slot_key for p in json.load(f))
    except (OSError, ValueError):
        return False


def skip_slot():
    """Buying Guide band hai: queue se product na bane to is slot me kuch post nahi hota."""
    print("Is slot me koi post nahi hui.")
    return 0


def main():
    dry_run = os.getenv("DRY_RUN", "true").lower() != "false"
    ek_key = os.getenv("EARNKARO_API_KEY", "").strip()
    now = datetime.now(auto_guide.IST)
    today = now.strftime("%Y-%m-%d")
    slot = next((n for n, (a, b) in auto_guide.SLOTS.items() if a <= now.hour < b), None)
    slot_key = f"{today} {slot}"
    slot_index = list(auto_guide.SLOTS).index(slot) if slot else 0  # store बारी-बारी: Amazon, Flipkart, Amazon...
    prefer_store = os.getenv("PREFER_STORE", "").strip().lower()  # test के लिए: amazon / flipkart; खाली = बारी-बारी
    if prefer_store not in auto_discover.STORES:
        prefer_store = auto_discover.STORES[slot_index % len(auto_discover.STORES)]

    with open(bot.PRODUCTS_JSON_PATH, encoding="utf-8") as f:
        products = json.load(f)

    if not dry_run and (not slot or any(slot_key in (p.get("guide_slot"), p.get("auto_slot")) for p in products)):
        print(f"Kuch nahi karna: slot={slot}")
        return 0

    try:
        with open(QUEUE_FILE, encoding="utf-8") as f:
            queue = parse_queue(f.read())
    except OSError:
        queue = []
    state = load_state()
    done = used_keys(products)
    pending = [(t, u, None) for t, u in queue
               if key_of(u) not in done and state["failed"].get(key_of(u), 0) < MAX_FAILS]
    print(f"Queue: {len(queue)} link, baaki (naye): {len(pending)}")

    discovered = False
    if not pending:
        # queue khali: bot mausam/trend ke hisaab se khud product chunta hai (Amazon search se)
        print("Queue me naya link nahi -- khud product chun rahe hain.")
        try:
            pending = auto_discover.discover(products, now, done, state["failed"], MAX_FAILS, key_of,
                                             prefer=prefer_store)
        except Exception as e:  # discovery ki galti se workflow fail na ho
            logging.error("Auto discovery fail: %s", type(e).__name__)
            pending = []
        discovered = bool(pending)
        if not pending:
            print("Auto-pick se bhi koi product nahi mila -- kuch post nahi hoga.")
            if not dry_run and slot == next(iter(auto_guide.SLOTS)):
                auto_guide.notify("📭 queue.txt खाली है और auto-pick को भी कोई प्रोडक्ट नहीं मिला (Amazon ने रोका हो सकता है) — आज कोई पोस्ट नहीं बनी। कुछ लिंक queue.txt में डाल दीजिए।")
            return skip_slot()
        print(f"Auto-pick: {len(pending)} उम्मीदवार, topic: {pending[0][0]}")

    if any(t for t, _u, _p in pending):
        trends = auto_guide.trending_terms()
        pending.sort(key=lambda it: season_rank(it[0], now, trends))  # sort stable hai: queue ka kram bana rehta hai

    if dry_run:
        topic, url, prefetched = pending[0]
        print(f"DRY RUN -- agla link: {url}" + (f" (topic: {topic})" if topic else ""))
        try:
            product = prefetched or bot.scrape_product_details(url)
            print("Page:", (product or {}).get("title", "")[:80], "|", (product or {}).get("price"),
                  "|", len((product or {}).get("images") or []), "photo")
        except Exception as e:
            print("Page scrape fail:", type(e).__name__)
        if amazon_tagged(url):
            print("Amazon affiliate link:", amazon_tagged(url))
        elif ek_key:
            print("EarnKaro link:", earnkaro_link(url, ek_key))
        else:
            print("EARNKARO_API_KEY set nahi hai.")
        print("DRY RUN: kuch publish nahi hua.")
        return 0

    if not ek_key:
        print("EARNKARO_API_KEY set nahi hai -- queue ka link use nahi kiya.")
        auto_guide.notify("⚠️ GitHub Secret EARNKARO_API_KEY सेट नहीं है, इसलिए queue का लिंक इस्तेमाल नहीं हुआ। Secret डाल दीजिए।")
        return skip_slot()

    ek_failed = []

    def affiliate(u):
        link = affiliate_link(u, ek_key)
        if not link:
            ek_failed.append(u)
        return link

    for topic, url, prefetched in pending[:TRIES]:
        extra = {"auto_slot": slot_key, "source_url": url}
        if topic:
            extra["auto_topic"] = topic
        try:
            ok = asyncio.run(bot.process_and_publish(url, extra=extra, affiliate_fn=affiliate, product=prefetched))
        except Exception as e:  # ek link ki galti se poora slot na jaye
            logging.error("Link fail (%s): %s", url, type(e).__name__)
            ok = False
        if ok:
            if ek_failed:
                auto_guide.notify(f"⚠️ Affiliate लिंक नहीं बन पाया, रिव्यू असली लिंक के साथ बना:\n{url}")
            left = len(pending) - 1
            if discovered:
                auto_guide.notify(f"🤖 queue खाली थी, इसलिए बॉट ने खुद प्रोडक्ट चुनकर रिव्यू बनाया ({topic}):\n{url}")
            elif left <= 2:
                auto_guide.notify(f"📭 queue.txt में सिर्फ़ {left} नया लिंक बचा है — और लिंक जोड़ दीजिए।")
            return 0
        if saved_this_slot(url, slot_key):
            # review ban gaya par push/publish adhura raha: link ko fail na gino, agla slot dobara try karega
            auto_guide.notify(f"❌ रिव्यू बना पर GitHub पर push नहीं हुआ:\n{url}")
            return 1
        k = key_of(url)
        state["failed"][k] = state["failed"].get(k, 0) + 1
        save_state(state)
        auto_guide.notify(f"⚠️ ये लिंक नहीं बन पाया (प्रोडक्ट पेज नहीं खुला, {state['failed'][k]}/{MAX_FAILS}):\n{url}")
    auto_guide.notify(f"⚠️ इस slot में कोई पोस्ट नहीं बनी: queue के {len(pending[:TRIES])} लिंक नहीं चले।")
    return skip_slot()


if __name__ == "__main__":
    sys.exit(main())
