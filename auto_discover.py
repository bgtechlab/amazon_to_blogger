"""
Auto product discovery: queue.txt खाली हो तो बॉट खुद प्रोडक्ट चुनता है।

1. मौसम/Google Trends के हिसाब से विषय (auto_guide.TOPICS) चुनता है; जिस विषय पर सबसे पुराना
   (या कभी नहीं) पोस्ट हुआ वह पहले।
2. Amazon India की search page से उस विषय के असली प्रोडक्ट (ASIN) निकालता है
   (Sponsored हटाकर, अच्छी rating और ज़्यादा reviews वाले पहले)।
3. [(topic, https://www.amazon.in/dp/ASIN)] लौटाता है -- आगे का काम (scrape, review, EarnKaro link,
   publish) auto_product.py वही करता है जो queue के लिंक के लिए करता है।
"""
import logging
import re
import time
import urllib.parse

import requests
from bs4 import BeautifulSoup

import amazon_to_blogger as bot
import auto_guide

SEARCH_URL = "https://www.amazon.in/s?"
MAX_TOPICS = 4        # एक बार में ज़्यादा से ज़्यादा इतने विषय आज़माए जाएँगे
PER_TOPIC = 4         # हर विषय से इतने उम्मीदवार लिंक
MIN_RATING = 3.8
MIN_REVIEWS = 50
BLOCK_MARKERS = ("robot check", "captcha", "automated access", "enter the characters you see below")


def _num(text):
    digits = re.sub(r"[^0-9]", "", text or "")
    return int(digits) if digits else 0


def parse_search_results(html):
    """Amazon search page से [{'asin','title','rating','reviews'}] -- Sponsored कार्ड हटाकर।"""
    soup = BeautifulSoup(html or "", "html.parser")
    out, seen = [], set()
    for card in soup.select("div[data-asin]"):
        asin = (card.get("data-asin") or "").strip().upper()
        if not re.fullmatch(r"[A-Z0-9]{10}", asin) or asin in seen:
            continue
        classes = " ".join(card.get("class") or [])
        text = card.get_text(" ", strip=True)
        if "AdHolder" in classes or card.select_one(".puis-sponsored-label-text, [aria-label*='Sponsored' i]") \
                or re.search(r"\bSponsored\b", text[:200]):
            continue
        h2 = card.find("h2")
        title = h2.get_text(" ", strip=True) if h2 else ""
        if not title:
            continue
        rating = 0.0
        m = re.search(r"(\d(?:\.\d)?)\s*out of 5", text)
        if m:
            rating = float(m.group(1))
        reviews = 0
        link = card.select_one("a[href*='#customerReviews'], a[aria-label*='ratings' i]")
        if link:
            reviews = _num(link.get("aria-label", "") or link.get_text())
        if not reviews:
            m = re.search(r"\(([\d.,]+[Kk]?)\)", text)
            if m:
                raw = m.group(1)
                reviews = int(float(raw[:-1].replace(",", "")) * 1000) if raw[-1] in "Kk" else _num(raw)
        seen.add(asin)
        out.append({"asin": asin, "title": title, "rating": rating, "reviews": reviews})
    return out


def rank_results(results):
    """अच्छी rating + ज़्यादा reviews वाले पहले। rating/reviews न मिले (parse न हो) तो खराब न मानें, बीच में रखें।"""
    good = [r for r in results
            if (r["rating"] == 0 or r["rating"] >= MIN_RATING) and (r["reviews"] == 0 or r["reviews"] >= MIN_REVIEWS)]
    return sorted(good, key=lambda r: (r["rating"] > 0 and r["reviews"] > 0, r["reviews"]), reverse=True)


def search_products(topic):
    """Amazon India search पर topic खोजकर rank किए नतीजे। ब्लॉक/फेल पर []."""
    session = requests.Session()
    session.headers.update({
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-IN,en;q=0.9,hi;q=0.8",
        "User-Agent": bot._RETRY_USER_AGENTS[1],  # desktop page पर search कार्ड ज़्यादा साफ़ मिलते हैं
    })
    url = SEARCH_URL + urllib.parse.urlencode({"k": topic})
    try:
        res = bot.get_with_backoff(session, url)
    except requests.RequestException as e:
        logging.warning("Search fail (%s): %s", topic, type(e).__name__)
        return []
    if res.status_code >= 400:
        logging.warning("Search HTTP %s (%s)", res.status_code, topic)
        return []
    head = (res.text or "")[:3000].lower()
    if any(mk in head for mk in BLOCK_MARKERS):
        logging.warning("Amazon ने search पर robot-check दिया (%s)", topic)
        return []
    results = rank_results(parse_search_results(res.text))
    logging.info("Search '%s': %s प्रोडक्ट मिले", topic, len(results))
    return results


def topic_order(products, now, trends):
    """मौसम में आने वाले विषय: ट्रेंड वाला पहले, फिर जिस पर सबसे पुराना auto पोस्ट हुआ (या कभी नहीं)।"""
    last = {}
    for p in products:
        t = (p.get("auto_topic") or "").lower()
        if t:
            last[t] = max(last.get(t, ""), p.get("date", ""))
    options = []
    for order, (name, _cat, months, _pts) in enumerate(auto_guide.TOPICS):
        if now.month not in months:
            continue
        hit = any(name.lower() in t for t in trends)
        options.append(((not hit, last.get(name.lower(), ""), months == auto_guide.ALWAYS, order), name))
    return [name for _k, name in sorted(options)]


def discover(products, now, done_keys, failed, max_fails, key_of, trends=None):
    """[(topic, url)] -- अब तक इस्तेमाल/फेल हो चुके प्रोडक्ट छोड़कर। कुछ न मिले तो []."""
    if trends is None:
        trends = auto_guide.trending_terms()
    for i, topic in enumerate(topic_order(products, now, trends)[:MAX_TOPICS]):
        if i:
            time.sleep(4)  # लगातार search से ब्लॉक का खतरा घटता है
        found = []
        for r in search_products(topic):
            url = f"https://www.amazon.in/dp/{r['asin']}"
            k = key_of(url)
            if k in done_keys or failed.get(k, 0) >= max_fails:
                continue
            found.append((topic, url))
            if len(found) >= PER_TOPIC:
                break
        if found:
            logging.info("Auto-pick: '%s' के %s उम्मीदवार", topic, len(found))
            return found
    return []
