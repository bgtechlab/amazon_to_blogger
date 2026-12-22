"""
Auto product discovery: queue.txt खाली हो तो बॉट खुद प्रोडक्ट चुनता है (Amazon और Flipkart से)।

1. मौसम/Google Trends के हिसाब से विषय (auto_guide.TOPICS) चुनता है; जिस विषय पर सबसे पुराना
   (या कभी नहीं) पोस्ट हुआ वह पहले।
2. Store की search page से उस विषय के प्रोडक्ट निकालता है (Sponsored हटाकर, अच्छी rating व ज़्यादा reviews वाले पहले):
   - Amazon India: search पेज से ASIN -> https://www.amazon.in/dp/ASIN (प्रोडक्ट पेज बाद में खुलता है)।
   - Flipkart: search पेज से ही नाम/कीमत/फोटो मिल जाते हैं, क्योंकि Flipkart का प्रोडक्ट पेज GitHub runner को
     429 देता है। इसलिए Flipkart के लिए product dict यहीं बनकर आगे जाता है (दोबारा scrape नहीं होता)।
3. [(topic, url, product_ya_None)] लौटाता है। आगे का काम (review, affiliate link, publish) auto_product.py करता है।

Meesho GitHub runner को 403 "Access Denied" देता है, इसलिए यहाँ शामिल नहीं (README देखें)।
"""
import logging
import re
import time
import urllib.parse

import requests
from bs4 import BeautifulSoup

import amazon_to_blogger as bot
import auto_guide

AMAZON_SEARCH_URL = "https://www.amazon.in/s?"
FLIPKART_SEARCH_URL = "https://www.flipkart.com/search?"
STORES = ("amazon", "flipkart")
MAX_TOPICS = 4        # एक store पर ज़्यादा से ज़्यादा इतने विषय आज़माए जाएँगे
PER_TOPIC = 4         # हर विषय से इतने उम्मीदवार लिंक
MIN_RATING = 3.8
MIN_REVIEWS = 50
BLOCK_MARKERS = ("robot check", "captcha", "automated access", "enter the characters you see below")
_blocked = {"amazon": False, "flipkart": False}  # एक बार ब्लॉक मिले तो इस run में उस store की search दोबारा नहीं


def _num(text):
    digits = re.sub(r"[^0-9]", "", text or "")
    return int(digits) if digits else 0


def _reviews_from_text(raw):
    raw = raw.strip()
    if raw[-1:] in "KkLl":
        mult = 1000 if raw[-1] in "Kk" else 100000
        return int(float(raw[:-1].replace(",", "")) * mult)
    return _num(raw)


# ---------------- Amazon ----------------
def parse_search_results(html):
    """Amazon search page से [{'asin','title','rating','reviews'}] -- Sponsored कार्ड हटाकर।"""
    soup = BeautifulSoup(html or "", "html.parser")
    out, seen = [], set()
    cards = soup.select("div[data-asin]")
    stats = {"cards": len(cards), "no_asin": 0, "sponsored": 0, "no_title": 0}
    for card in cards:
        asin = (card.get("data-asin") or "").strip().upper()
        if not re.fullmatch(r"[A-Z0-9]{10}", asin) or asin in seen:
            stats["no_asin"] += 1
            continue
        classes = " ".join(card.get("class") or [])
        text = card.get_text(" ", strip=True)
        if "AdHolder" in classes or card.select_one(".puis-sponsored-label-text, [aria-label*='Sponsored' i]") \
                or re.search(r"\bSponsored\b", text[:200]):
            stats["sponsored"] += 1
            continue
        h2 = card.find("h2")
        title = h2.get_text(" ", strip=True) if h2 else ""
        if not title:
            stats["no_title"] += 1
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
                reviews = _reviews_from_text(m.group(1))
        seen.add(asin)
        out.append({"store": "amazon", "asin": asin, "title": title, "rating": rating, "reviews": reviews,
                    "url": f"https://www.amazon.in/dp/{asin}", "product": None})
    parse_search_results.last_stats = stats
    return out


def rank_results(results):
    """अच्छी rating + ज़्यादा reviews वाले पहले। rating/reviews न मिले (parse न हो) तो खराब न मानें, बीच में रखें।"""
    good = [r for r in results
            if (r["rating"] == 0 or r["rating"] >= MIN_RATING) and (r["reviews"] == 0 or r["reviews"] >= MIN_REVIEWS)]
    return sorted(good, key=lambda r: (r["rating"] > 0 and r["reviews"] > 0, r["reviews"]), reverse=True)


def _get_search(store, url, ua_index):
    session = requests.Session()
    session.headers.update({
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-IN,en;q=0.9,hi;q=0.8",
        "User-Agent": bot._RETRY_USER_AGENTS[ua_index],
    })
    try:
        res = bot.get_with_backoff(session, url, tries=1)
    except requests.RequestException as e:
        logging.warning("%s search fail: %s", store, type(e).__name__)
        _blocked[store] = True
        return None
    if res.status_code >= 400:
        logging.warning("%s search HTTP %s", store, res.status_code)
        _blocked[store] = True
        return None
    if any(mk in (res.text or "")[:3000].lower() for mk in BLOCK_MARKERS):
        logging.warning("%s ने search पर robot-check दिया", store)
        _blocked[store] = True
        return None
    return res


def amazon_search(topic):
    res = _get_search("amazon", AMAZON_SEARCH_URL + urllib.parse.urlencode({"k": topic}), 1)
    if res is None:
        return []
    parsed = parse_search_results(res.text)
    results = rank_results(parsed)
    logging.info("Amazon search '%s': %s प्रोडक्ट मिले (parse=%s, %s)", topic, len(results), len(parsed),
                 getattr(parse_search_results, "last_stats", {}))
    if not parsed:  # निदान: पेज असल में क्या था (कोई secret नहीं छपता)
        t = BeautifulSoup(res.text or "", "html.parser").title
        logging.info("Amazon page diag: status=%s bytes=%s title=%r", res.status_code, len(res.content or b""),
                     (t.get_text(" ", strip=True)[:80] if t else ""))
    return results


# ---------------- Flipkart ----------------
def parse_flipkart_results(html):
    """Flipkart search page से कार्ड: नाम (img alt), फोटो, कीमत, rating। प्रोडक्ट पेज खोलने की ज़रूरत नहीं।"""
    soup = BeautifulSoup(html or "", "html.parser")
    out, seen = [], set()
    for card in soup.select("div[data-id]"):
        a = card.find("a", href=re.compile(r"/p/itm"))
        if not a:
            continue
        href = (a.get("href") or "").replace("&amp;", "&")
        pid_m = re.search(r"[?&]pid=([A-Za-z0-9]+)", href)
        if not pid_m:
            continue
        pid = pid_m.group(1).upper()
        if pid in seen:
            continue
        img = card.find("img", alt=True)
        title = (img.get("alt") or "").strip() if img else ""
        src = (img.get("src") or "") if img else ""
        if not title or not src.startswith("https://"):
            continue
        text = card.get_text(" ", strip=True)
        if re.search(r"(?:^|\s)Ad(?:\s|$)", text[-40:]):  # Flipkart का "Ad" (sponsored) लेबल
            continue
        prices = [int(x.replace(",", "")) for x in re.findall(r"₹\s?([\d,]+)", text)]
        price = min(prices[:2]) if prices else 0  # पहले दो में से कम = बिक्री की कीमत (दूसरा कटा हुआ MRP)
        rating = 0.0
        m = re.search(r"(?<![\d.])([1-5]\.\d)(?!\d)", text)
        if m:
            rating = float(m.group(1))
        reviews = 0
        m = re.search(r"\(([\d.,]+[KkLl]?)\)", text)
        if m:
            reviews = _reviews_from_text(m.group(1))
        seen.add(pid)
        url = "https://www.flipkart.com" + href.split("?")[0] + f"?pid={pid}"
        product = {
            "title": title,
            "price": f"₹{price:,}" if price else "Check Best Price",
            "rating": "",
            "images": [src],
            "bullets": "",
            "category": bot.detect_product_category(title),
        }
        out.append({"store": "flipkart", "asin": pid, "title": title, "rating": rating, "reviews": reviews,
                    "url": url, "product": product})
    return out


def flipkart_search(topic):
    res = _get_search("flipkart", FLIPKART_SEARCH_URL + urllib.parse.urlencode({"q": topic}), 1)
    if res is None:
        return []
    parsed = parse_flipkart_results(res.text)
    results = rank_results(parsed)
    logging.info("Flipkart search '%s': %s प्रोडक्ट मिले (parse=%s)", topic, len(results), len(parsed))
    return results


SEARCHERS = {"amazon": amazon_search, "flipkart": flipkart_search}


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


def discover(products, now, done_keys, failed, max_fails, key_of, trends=None, prefer="amazon"):
    """[(topic, url, product_ya_None)] -- अब तक इस्तेमाल/फेल हो चुके प्रोडक्ट छोड़कर। कुछ न मिले तो []।

    `prefer` वाला store पहले आज़माया जाता है; वहाँ कुछ न मिले (ब्लॉक/खाली) तो दूसरा store।
    """
    if trends is None:
        trends = auto_guide.trending_terms()
    topics = topic_order(products, now, trends)[:MAX_TOPICS]
    stores = [prefer] + [s for s in STORES if s != prefer]
    for store in stores:
        for i, topic in enumerate(topics):
            if _blocked[store]:
                break
            if i:
                time.sleep(4)  # लगातार search से ब्लॉक का खतरा घटता है
            found = []
            for r in SEARCHERS[store](topic):
                k = key_of(r["url"])
                if k in done_keys or failed.get(k, 0) >= max_fails:
                    continue
                found.append((topic, r["url"], r["product"]))
                if len(found) >= PER_TOPIC:
                    break
            if found:
                logging.info("Auto-pick (%s): '%s' के %s उम्मीदवार", store, topic, len(found))
                return found
    return []
