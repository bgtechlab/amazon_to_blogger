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
                raw = m.group(1)
                reviews = int(float(raw[:-1].replace(",", "")) * 1000) if raw[-1] in "Kk" else _num(raw)
        seen.add(asin)
        out.append({"asin": asin, "title": title, "rating": rating, "reviews": reviews})
    parse_search_results.last_stats = stats
    return out


def rank_results(results):
    """अच्छी rating + ज़्यादा reviews वाले पहले। rating/reviews न मिले (parse न हो) तो खराब न मानें, बीच में रखें।"""
    good = [r for r in results
            if (r["rating"] == 0 or r["rating"] >= MIN_RATING) and (r["reviews"] == 0 or r["reviews"] >= MIN_REVIEWS)]
    return sorted(good, key=lambda r: (r["rating"] > 0 and r["reviews"] > 0, r["reviews"]), reverse=True)


_gemini_search_blocked = False  # free-tier में grounding quota 0 हो सकता है: एक बार 429 मिले तो आगे कोशिश नहीं
_amazon_search_blocked = False  # एक बार ब्लॉक मिले तो इस run में बाकी विषयों पर Amazon search दोबारा नहीं
ASIN_RE = re.compile(r"/(?:dp|gp/product)/([A-Za-z0-9]{10})(?:[/?#\"'\s)]|$)")


def amazon_search(topic):
    """Amazon India search पर topic खोजकर rank किए नतीजे। ब्लॉक/फेल पर [] (और आगे के लिए flag)."""
    global _amazon_search_blocked
    session = requests.Session()
    session.headers.update({
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-IN,en;q=0.9,hi;q=0.8",
        "User-Agent": bot._RETRY_USER_AGENTS[1],  # desktop page पर search कार्ड ज़्यादा साफ़ मिलते हैं
    })
    url = SEARCH_URL + urllib.parse.urlencode({"k": topic})
    try:
        res = bot.get_with_backoff(session, url, tries=1)
    except requests.RequestException as e:
        logging.warning("Search fail (%s): %s", topic, type(e).__name__)
        _amazon_search_blocked = True
        return []
    if res.status_code >= 400:
        logging.warning("Amazon search HTTP %s (%s) -- Gemini से ढूँढेंगे", res.status_code, topic)
        _amazon_search_blocked = True
        return []
    head = (res.text or "")[:3000].lower()
    if any(mk in head for mk in BLOCK_MARKERS):
        logging.warning("Amazon ने search पर robot-check दिया (%s)", topic)
        _amazon_search_blocked = True
        return []
    parsed = parse_search_results(res.text)
    results = rank_results(parsed)
    logging.info("Amazon search '%s': %s प्रोडक्ट मिले (parse=%s, %s)", topic, len(results), len(parsed),
                 getattr(parse_search_results, "last_stats", {}))
    if not parsed:  # निदान: पेज असल में क्या था (कोई secret नहीं छपता)
        t = BeautifulSoup(res.text or "", "html.parser").title
        logging.info("Amazon page diag: status=%s bytes=%s title=%r s-search-result=%s",
                     res.status_code, len(res.content or b""), (t.get_text(" ", strip=True)[:80] if t else ""),
                     (res.text or "").count("s-search-result"))
    return results


def _asin_from_uri(uri):
    """Gemini के grounding link (redirect) को खोलकर असली Amazon ASIN निकालता है। न मिले तो ''."""
    try:
        m = ASIN_RE.search(uri)
        if m and "amazon." in uri:
            return m.group(1).upper()
        res = requests.get(uri, allow_redirects=False, timeout=15,
                           headers={"User-Agent": bot._RETRY_USER_AGENTS[1]})
        loc = res.headers.get("Location", "")
        if "amazon." in loc:
            m = ASIN_RE.search(loc)
            if m:
                return m.group(1).upper()
    except requests.RequestException:
        pass
    return ""


def gemini_search_products(topic):
    """Gemini + Google Search से Amazon.in के असली प्रोडक्ट पेज ढूँढता है (Amazon की search page नहीं खुलती)।

    पहले grounding के असली search-result links (verified), फिर जवाब के text में लिखे /dp/ लिंक।
    ग़लत ASIN हुआ तो आगे scrape में फेल होकर अपने-आप अगला उम्मीदवार चुना जाता है।
    """
    global _gemini_search_blocked
    if _gemini_search_blocked or not bot.GEMINI_API_KEY or not bot.GENAI_NEW_SDK:
        return []
    try:
        from google.genai import types
    except ImportError:
        return []
    prompt = (
        f"Use Google Search to find popular, well-reviewed '{topic}' products sold on Amazon.in (India). "
        "List 8 different products. For each, give its Amazon.in product page URL in the form "
        "https://www.amazon.in/dp/<ASIN> exactly as seen in search results. Do not guess or invent ASINs."
    )
    client = bot.google_genai.Client(api_key=bot.GEMINI_API_KEY)
    config = types.GenerateContentConfig(tools=[types.Tool(google_search=types.GoogleSearch())])
    for model in dict.fromkeys([bot.GEMINI_MODEL, "gemini-3.8-flash", "gemini-3.6-flash"]):
        res = None
        for attempt in range(2):
            try:
                res = client.models.generate_content(model=model, contents=prompt, config=config)
                break
            except Exception as e:
                err = str(e)
                logging.warning("Gemini search '%s' error: %s", model, err[:160])
                if "RESOURCE_EXHAUSTED" in err:
                    _gemini_search_blocked = True
                    return []
                if ("503" in err or "429" in err or "UNAVAILABLE" in err) and attempt == 0:
                    time.sleep(6)
                    continue
                break
        if res is None:
            continue
        asins = []
        for cand in (getattr(res, "candidates", None) or []):
            gm = getattr(cand, "grounding_metadata", None)
            for ch in (getattr(gm, "grounding_chunks", None) or []):
                uri = getattr(getattr(ch, "web", None), "uri", "") or ""
                a = _asin_from_uri(uri) if uri else ""
                if a and a not in asins:
                    asins.append(a)
        verified = len(asins)
        for a in re.findall(r"amazon\.in/(?:[\w-]+/)?(?:dp|gp/product)/([A-Za-z0-9]{10})", getattr(res, "text", "") or ""):
            if a.upper() not in asins:
                asins.append(a.upper())
        logging.info("Gemini search '%s': %s ASIN (%s verified)", topic, len(asins), verified)
        if asins:
            return [{"asin": a, "title": "", "rating": 0.0, "reviews": 0} for a in asins]
    return []


def search_products(topic):
    """पहले Amazon search, वह ब्लॉक हो तो Gemini + Google Search।"""
    results = [] if _amazon_search_blocked else amazon_search(topic)
    return results or gemini_search_products(topic)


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
