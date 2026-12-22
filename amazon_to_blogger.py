import asyncio
from collections import OrderedDict
from datetime import datetime, timezone
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.parse
import warnings
from bs4 import BeautifulSoup
from dotenv import load_dotenv
import requests
from telegram import Bot

# g4f optional hai (GitHub Actions par heavy/flaky) — na ho to bhi script chalegi
try:
    from g4f.client import Client
    G4F_AVAILABLE = True
except ImportError:
    G4F_AVAILABLE = False

warnings.filterwarnings("ignore", category=FutureWarning, module="google.generativeai")

try:
    from google import genai as google_genai
    GENAI_NEW_SDK = True
    GEMINI_SDK_AVAILABLE = True
except ImportError:
    GENAI_NEW_SDK = False
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            import google.generativeai as genai
        GEMINI_SDK_AVAILABLE = True
    except ImportError:
        GEMINI_SDK_AVAILABLE = False

load_dotenv()

# Logging Setup
logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
# httpx/httpcore ke logs me Telegram bot token URL me dikh jata hai — unhe chup rakho
for _noisy in ("httpx", "httpcore"):
    logging.getLogger(_noisy).setLevel(logging.WARNING)

# ================= 1. CONFIGURATION & CATEGORIES =================
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")
BUFFER_ACCESS_TOKEN = os.getenv("BUFFER_ACCESS_TOKEN", "").strip()

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL = os.getenv("GEMINI_MODEL") or "gemini-3.6-flash"

# Groq (Gemini ke baad fallback)
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "").strip().strip('"').strip("'")
if GROQ_API_KEY and not GROQ_API_KEY.isascii():
    logging.warning("⚠️ GROQ_API_KEY me galat (non-English) characters hain — .env me asli key (gsk_...) daalein. Groq skip hoga.")
    GROQ_API_KEY = ""
GROQ_MODEL = os.getenv("GROQ_MODEL") or "llama-3.3-70b-versatile"
GROQ_API_URL = "https://api.groq.com/openai/v1/chat/completions"

# TechGlow-India (YouTube video bot) trigger - optional
TECHGLOW_REPO = os.getenv("TECHGLOW_REPO") or "bgsarkariresult/TechGlow-India"
TECHGLOW_WORKFLOW = os.getenv("TECHGLOW_WORKFLOW", "")          # e.g. tech_review.yml
TECHGLOW_GH_TOKEN = os.getenv("TECHGLOW_GH_TOKEN", "")          # GitHub PAT (actions:write)
TECHGLOW_INPUT_NAME = os.getenv("TECHGLOW_INPUT_NAME") or "url"   # workflow_dispatch input ka naam

SITE_BASE_URL = (os.getenv("SITE_BASE_URL") or "https://bgtechlab.github.io/bgtech").rstrip("/")
DEFAULT_FALLBACK_IMAGE = "https://images.unsplash.com/photo-1505740420928-5e560c06d30e?q=80&w=1000&auto=format&fit=crop"

PRODUCTS_JSON_PATH = os.path.join("data", "products.json")

# Git / GitHub Actions settings
GIT_BRANCH = os.getenv("GIT_BRANCH") or "main"
GIT_USER_NAME = os.getenv("GIT_USER_NAME") or "github-actions[bot]"
GIT_USER_EMAIL = os.getenv("GIT_USER_EMAIL") or "41898282+github-actions[bot]@users.noreply.github.com"
PAGES_DEPLOY_WAIT = int(os.getenv("PAGES_DEPLOY_WAIT") or "0")   # seconds; TechGlow trigger se pehle wait

# Category Configuration Dictionary
CATEGORY_CONFIG = OrderedDict([
    ("Mobiles",                {"title": "📱 Latest Smartphones",      "id": "mobiles"}),
    ("TV",                     {"title": "📺 Smart TVs & Displays",    "id": "tvs"}),
    ("Smart TV",               {"title": "📺 Smart TVs & Displays",    "id": "tvs"}),
    ("Audio",                  {"title": "🎧 Audio & Sound",           "id": "headphones"}),
    ("Headphones",             {"title": "🎧 Audio & Sound",           "id": "headphones"}),
    ("Laptops",                {"title": "💻 Laptops",                 "id": "laptops"}),
    ("Printers",               {"title": "🖨️ Printers",                "id": "printers"}),
    ("Smartwatches",           {"title": "⌚ Smartwatches",            "id": "smartwatches"}),
    ("Gadgets",                {"title": "⚙️ Gadgets & Accessories",   "id": "gadgets"}),
    
    # ---- Naye Categories ----
    ("Kitchen",                {"title": "🍳 Kitchen",                 "id": "kitchen"}),
    ("Home & Kitchen",         {"title": "🏠 Home & Kitchen",          "id": "home-kitchen"}),
    ("Accessories",            {"title": "👜 Accessories",             "id": "accessories"}),
    ("For Women",              {"title": "👩 For Women",               "id": "for-women"}),
    ("Women Western",          {"title": "👗 Women Western",           "id": "women-western"}),
    ("Kurti, Saree & Lehenga", {"title": "🥻 Kurti, Saree & Lehenga",  "id": "ethnic-wear"}),
    ("Lingerie",               {"title": "👙 Lingerie",                "id": "lingerie"}),
    ("For Men",                {"title": "👨 For Men",                 "id": "for-men"}),
    ("Men",                    {"title": "👨 Men",                     "id": "men"}),
    ("Travel",                 {"title": "✈️ Travel",                  "id": "travel"}),
    ("Car & Motorbike",        {"title": "🚗 Car & Motorbike",         "id": "car-motorbike"}),
    ("Books",                  {"title": "📚 Books",                   "id": "books"}),
])

client = Client() if G4F_AVAILABLE else None  # g4f fallback client

if GEMINI_SDK_AVAILABLE and GEMINI_API_KEY:
    if not GENAI_NEW_SDK:
        genai.configure(api_key=GEMINI_API_KEY)
elif not GEMINI_SDK_AVAILABLE:
    logging.warning("⚠️ Gemini SDK installed nahi hai. Run: pip install google-genai")
elif not GEMINI_API_KEY:
    logging.warning("⚠️ GEMINI_API_KEY .env mein nahi mili — Gemini skip hoga, g4f fallback use hoga.")

if not GROQ_API_KEY:
    logging.info("ℹ️ GROQ_API_KEY .env mein nahi mili — Groq fallback skip hoga.")

# ================= 2. ADVANCED SCRAPER & HELPERS =================
def unshorten_and_resolve_url(url, session):
    """
    Resolve Amazon/Flipkart short links, including Amazon link.amazon -> amzlinks.in.
    Supports HTTP redirects, meta refresh, common JavaScript redirects and encoded URLs.
    If Amazon's mobile hand-off page hides the final URL, recover the ASIN from the
    Amazon-owned short link and use the canonical India product URL as a last resort.
    """
    headers = {
        "User-Agent": "Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Mobile Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9,hi;q=0.8",
    }
    session.headers.update(headers)
    original_host = urllib.parse.urlparse(url).netloc.lower()
    amazon_short_link = original_host == "link.amazon" or original_host.endswith(".link.amazon")

    def normalize_target(target):
        target = (target or "").strip().strip("'\"")
        if target.lower().startswith("intent://"):
            parts = target.split("#Intent;", 1)
            if len(parts) == 2:
                fragment = parts[1]
                fallback = re.search(r"(?:^|;)S\.browser_fallback_url=([^;]+)", fragment)
                if fallback:
                    candidate = fallback.group(1)
                    for _ in range(3):
                        candidate = urllib.parse.unquote(candidate)
                    if candidate.startswith(("https://", "http://")):
                        return candidate
                if re.search(r"(?:^|;)scheme=https(?:;|$)", fragment):
                    return "https://" + parts[0][len("intent://"):]
        return target.replace("\\/", "/").replace("\\u0026", "&").replace("&amp;", "&")

    def find_embedded_destination(html, base_url):
        source = (html or "").replace("\\/", "/").replace("\\u0026", "&").replace("&amp;", "&")
        patterns = [
            r"""(?:window\.)?location(?:\.href)?\s*=\s*["']([^"']+)["']""",
            r"""location\.replace\(\s*["']([^"']+)["']\s*\)""",
            r"""location\.assign\(\s*["']([^"']+)["']\s*\)""",
            r"""(?:window\.)?location\.href\s*=\s*decodeURIComponent\(\s*["']([^"']+)["']\s*\)""",
            r"""["'](?:url|redirect|destination|target|fallback_url)["']\s*:\s*["'](https?[^"']+)["']""",
            r"""https?%3A%2F%2F(?:www%2E)?(?:amazon%2E(?:in|com)|amzn\.to)[^"'<>\\\s]+""",
            r"""https?://(?:www\.)?(?:amazon\.(?:in|com)|amzn\.to)[^"'<>\\\s]*""",
        ]
        for pattern in patterns:
            match = re.search(pattern, source, re.IGNORECASE)
            if not match:
                continue
            candidate = match.group(1) if match.lastindex else match.group(0)
            for _ in range(3):
                candidate = urllib.parse.unquote(candidate)
            candidate = normalize_target(candidate)
            if candidate.startswith(("https://", "http://", "intent://")):
                return urllib.parse.urljoin(base_url, candidate)
        return ""

    current_url = normalize_target(url)
    last_amazon_short_url = current_url
    for _ in range(10):
        current_url = normalize_target(current_url)
        if not current_url.startswith(("http://", "https://")):
            logging.warning("⚠️ Unsupported redirect scheme; cannot fetch.")
            break

        parsed_current = urllib.parse.urlparse(current_url)
        host = (parsed_current.hostname or "").lower()
        if host == "flipkart.com" or host.endswith(".flipkart.com") or host == "amazon.in" or host.endswith(".amazon.in") or host == "amazon.com" or host.endswith(".amazon.com"):
            break
        if host == "amzlinks.in" or host.endswith(".amzlinks.in"):
            amazon_short_link = True
            last_amazon_short_url = current_url

        try:
            logging.info("🔍 Tracing redirect for: %s...", current_url[:100])
            res = session.get(current_url, allow_redirects=False, timeout=20)

            if res.status_code in (301, 302, 303, 307, 308):
                location = res.headers.get("Location", "")
                if location:
                    current_url = normalize_target(urllib.parse.urljoin(current_url, location))
                    continue

            html = res.text or ""
            soup = BeautifulSoup(res.content, "html.parser")

            meta_refresh = soup.find("meta", attrs={"http-equiv": re.compile(r"refresh", re.I)})
            if meta_refresh and meta_refresh.get("content"):
                match = re.search(r"url\s*=\s*['\"]?(.*?)['\"]?$", meta_refresh.get("content"), re.I)
                if match:
                    current_url = normalize_target(urllib.parse.urljoin(current_url, match.group(1).strip()))
                    continue

            embedded = find_embedded_destination(html, current_url)
            if embedded and embedded != current_url:
                current_url = normalize_target(embedded)
                continue

            parsed = urllib.parse.urlparse(current_url)
            qs = urllib.parse.parse_qs(parsed.query)
            nested = qs.get("dl", [None])[0] or qs.get("url", [None])[0] or qs.get("redirect", [None])[0]
            if nested:
                current_url = normalize_target(urllib.parse.urljoin(current_url, urllib.parse.unquote(nested)))
                continue

            if res.status_code >= 400:
                logging.warning("⚠️ Short-link host returned HTTP %s for %s", res.status_code, host)
            break

        except requests.RequestException as exc:
            logging.warning("⚠️ Redirect resolution failed for %s: %s", host, exc)
            break

    current_url = normalize_target(current_url)
    final_host = (urllib.parse.urlparse(current_url).hostname or "").lower()
    asin_match = re.search(r"(?<![A-Z0-9])([B0-9][A-Z0-9]{9})(?![A-Z0-9])", current_url, re.IGNORECASE)
    if not asin_match:
        asin_match = re.search(r"/([B0-9][A-Z0-9]{9})(?:[/?#]|$)", last_amazon_short_url, re.IGNORECASE)

    if final_host == "amzlinks.in" or final_host.endswith(".amzlinks.in"):
        amazon_short_link = True

    if amazon_short_link and asin_match:
        # Preserve a resolved Amazon URL (including its affiliate query) when available.
        if final_host == "amazon.in" or final_host.endswith(".amazon.in") or final_host == "amazon.com" or final_host.endswith(".amazon.com"):
            return current_url
        logging.info("ℹ️ Amazon short-link JS hand-off expose nahi hua; ASIN se canonical Amazon India URL banaya.")
        return f"https://www.amazon.in/dp/{asin_match.group(1).upper()}"

    return current_url

def clean_product_name(raw_title):
    if not raw_title:
        return raw_title

    name = raw_title.strip()

    # Flipkart artifact jaise (P...more) ya (...more)
    name = re.sub(r"\s*\(?\s*p?\.\.\.more\)?", "", name, flags=re.IGNORECASE)

    # Amazon-style suffix: " : Amazon.in : Electronics" ya " - Amazon.in"
    name = re.sub(r"\s*[:\-]\s*Amazon\..*$", "", name, flags=re.IGNORECASE)

    # Flipkart-style suffix: " Online From Flipkart.com", " Online At Best Price..."
    name = re.sub(r"\s+Online\s+(from|at)\s+.*$", "", name, flags=re.IGNORECASE)

    # Leading "Buy " word hatao
    name = re.sub(r"^\s*Buy\s+", "", name, flags=re.IGNORECASE)

    # Comma ya pipe ke baad ka extra detail hatao
    name = re.split(r"[|,]", name)[0].strip()

    # Word-boundary par trim karo SEO title ke liye
    max_len = 70
    if len(name) > max_len:
        trimmed = name[:max_len].rsplit(" ", 1)[0].strip()
        name = trimmed if trimmed else name[:max_len].strip()

    return name.strip()

def clean_image_url(src):
    if not src:
        return ""
    clean_src = re.sub(r"\._SX\d+_|\._SY\d+_|\._AC_UL\d+_|\._UX\d+_|\._.*_.", ".", src)
    clean_src = re.sub(r"/image/\d+/\d+/", "/image/832/832/", clean_src)
    return clean_src

def detect_product_category(title_text):
    """Title aur keywords ke hisaab se sahi category detect karta hai."""
    t = title_text.lower()

    # Tech & Electronics
    if any(w in t for w in ["laptop", "macbook", "notebook", "thinkpad"]):
        return "Laptops"
    elif any(w in t for w in ["phone", "mobile", "5g", "smartphone", "iphone", "samsung galaxy", "redmi", "realme", "oneplus"]):
        return "Mobiles"
    elif any(w in t for w in ["smartwatch", "smart watch", "fitness band", "smart band"]):
        return "Smartwatches"
    elif any(w in t for w in ["earbuds", "headphone", "earphone", "airpods", "tws", "neckband", "headset"]):
        return "Headphones"
    elif any(w in t for w in ["soundbar", "speaker", "bluetooth speaker", "home theatre", "subwoofer", "audio"]):
        return "Audio"
    elif any(w in t for w in [" tv", "television", "smart tv", "led tv", "qled", "oled", "android tv"]):
        return "TV"
    elif any(w in t for w in ["printer", "ink cartridge", "toner"]):
        return "Printers"

    # Books
    elif any(w in t for w in ["paperback", "hardcover", "novel", "book", "edition", "author", "guidebook"]):
        return "Books"

    # Women Fashion & Ethnic Wear
    elif any(w in t for w in ["saree", "kurti", "kurta set", "lehenga", "anarkali", "dupatta", "ethnic"]):
        return "Kurti, Saree & Lehenga"
    elif any(w in t for w in ["bra ", "panty", "lingerie", "nightwear", "nightdress", "sleepwear", "bikini"]):
        return "Lingerie"
    elif any(w in t for w in ["dress", "gown", "top for women", "jeans for women", "skirt", "jumpsuit"]):
        return "Women Western"
    elif any(w in t for w in ["women", "ladies", "girl"]):
        return "For Women"

    # Men Fashion
    elif any(w in t for w in ["men t-shirt", "men shirt", "men jeans", "men trousers", "men blazer", "kurta for men"]):
        return "For Men"
    elif any(w in t for w in [" men", "man", "gents"]):
        return "Men"

    # Kitchen & Home
    elif any(w in t for w in ["mixer grinder", "blender", "cooker", "frypan", "kettle", "gas stove", "chimney", "toaster", "air fryer", "cookware"]):
        return "Kitchen"
    elif any(w in t for w in ["bedsheet", "curtain", "vacuum cleaner", "mop", "home decor", "cushion", "pillow", "mattress", "water purifier"]):
        return "Home & Kitchen"

    # Automotive & Travel
    elif any(w in t for w in ["car ", "motorbike", "helmet", "bike cover", "car vacuum", "dash cam", "car charger", "tyre inflator"]):
        return "Car & Motorbike"
    elif any(w in t for w in ["trolley bag", "luggage", "suitcase", "travel backpack", "duffle bag", "travel organizer"]):
        return "Travel"

    # Accessories & General Gadgets
    elif any(w in t for w in ["handbag", "wallet", "belt", "sunglasses", "backpack", "purse"]):
        return "Accessories"
    elif any(w in t for w in ["charger", "power bank", "cable", "mouse", "keyboard", "usb", "adapter", "stand"]):
        return "Gadgets"

    return "Gadgets"

_RETRY_USER_AGENTS = [
    "Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Mobile Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Safari/605.1.15",
]


def get_with_backoff(session, url, tries=3, timeout=25):
    """GET jo 429/5xx par ruk kar (5s, 15s...) dobara try karta hai aur har baar alag User-Agent lagata hai."""
    import random
    res = None
    for i in range(tries):
        if i:
            session.headers["User-Agent"] = _RETRY_USER_AGENTS[i % len(_RETRY_USER_AGENTS)]
        res = session.get(url, allow_redirects=True, timeout=timeout)
        if res.status_code not in (429, 500, 502, 503, 504):
            return res
        if i < tries - 1:
            wait = 5 * (3 ** i) + random.uniform(0, 3)
            logging.warning("⚠️ HTTP %s — %.0fs ruk kar dobara try (%s/%s)", res.status_code, wait, i + 2, tries)
            time.sleep(wait)
    return res


def scrape_product_details(url):
    logging.info("🔄 Scraping Product: %s...", url[:60])
    data = {
        "title": "",
        "price": "Check Best Price",
        "rating": "",
        "images": [],
        "bullets": "",
        "category": "Gadgets"
    }

    session = requests.Session()
    session.headers.update({
        "User-Agent": "Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Mobile Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
        "Accept-Language": "en-IN,en;q=0.9,hi;q=0.8",
        "Cache-Control": "no-cache",
        "Pragma": "no-cache",
    })

    res_url = unshorten_and_resolve_url(url, session)
    asin_match = re.search(r"/(?:dp|gp/product|gp/aw/d)/([A-Z0-9]{10})", res_url, re.I)
    if not asin_match:
        asin_match = re.search(r"/([B0-9][A-Z0-9]{9})(?:[/?#]|$)", res_url, re.I)
    asin = asin_match.group(1).upper() if asin_match else ""

    candidate_urls = [res_url]
    if asin:
        candidate_urls.extend([
            f"https://www.amazon.in/gp/aw/d/{asin}",
            f"https://www.amazon.in/dp/{asin}?th=1&psc=1",
        ])

    soup = None
    response = None
    seen_urls = set()
    for candidate in candidate_urls:
        if candidate in seen_urls:
            continue
        seen_urls.add(candidate)
        try:
            logging.info("🔎 Amazon product page attempt: %s", candidate[:110])
            attempt = get_with_backoff(session, candidate)
            logging.info("ℹ️ Product page HTTP %s; final host=%s; bytes=%s",
                         attempt.status_code,
                         urllib.parse.urlparse(attempt.url).netloc,
                         len(attempt.content or b""))
            if attempt.status_code >= 400:
                logging.warning("⚠️ Product page returned HTTP %s", attempt.status_code)
                continue

            attempt_soup = BeautifulSoup(attempt.content, "html.parser")
            page_text = attempt_soup.get_text(" ", strip=True).lower()
            page_title = (attempt_soup.title.get_text(" ", strip=True)
                          if attempt_soup.title else "")
            blocked_markers = ("robot check", "captcha", "sorry! something went wrong",
                               "automated access", "enter the characters you see below")
            if any(marker in (page_title + " " + page_text[:2500]).lower()
                   for marker in blocked_markers):
                logging.warning("⚠️ Amazon ne automated/robot-check page diya: %s", page_title[:100])
                continue

            title_candidate = (
                attempt_soup.find("meta", {"property": "og:title"})
                or attempt_soup.find("span", {"id": "productTitle"})
                or attempt_soup.find("h1")
                or attempt_soup.find("meta", {"name": "twitter:title"})
            )
            candidate_title = ""
            if title_candidate:
                candidate_title = (title_candidate.get("content") if title_candidate.name == "meta"
                                   else title_candidate.get_text(" ", strip=True)) or ""
            candidate_title = candidate_title.strip()
            invalid_titles = {"", "amazon.in", "online shopping", "best deal online", "robot check"}
            if candidate_title.lower() not in invalid_titles and "amazon.in" not in candidate_title.lower():
                response, soup = attempt, attempt_soup
                data["title"] = re.sub(r"\\s*[:\\-]\\s*Amazon\\..*$", "", candidate_title, flags=re.I).strip()
                logging.info("✅ Product title extracted from Amazon page.")
                break

            # Product JSON-LD can contain title/image even when normal page markup differs.
            for ld in attempt_soup.find_all("script", type="application/ld+json"):
                try:
                    payload = json.loads(ld.string or ld.get_text() or "{}")
                    entries = payload if isinstance(payload, list) else [payload]
                    for entry in entries:
                        if isinstance(entry, dict) and isinstance(entry.get("@graph"), list):
                            entries.extend(x for x in entry["@graph"] if isinstance(x, dict))
                    for entry in entries:
                        if not isinstance(entry, dict):
                            continue
                        kind = entry.get("@type", [])
                        if isinstance(kind, str):
                            kind = [kind]
                        if any("Product" in str(k) for k in kind):
                            ld_title = (entry.get("name") or "").strip()
                            if ld_title:
                                data["title"] = ld_title
                            ld_image = entry.get("image")
                            if isinstance(ld_image, str):
                                data["images"].append(ld_image)
                            elif isinstance(ld_image, list):
                                data["images"].extend(x for x in ld_image if isinstance(x, str))
                            if data["title"]:
                                response, soup = attempt, attempt_soup
                                logging.info("✅ Product details extracted from JSON-LD metadata.")
                                break
                    if data["title"]:
                        break
                except (ValueError, TypeError):
                    continue
            if data["title"]:
                break
            logging.warning("⚠️ Page loaded, lekin product title markup nahi mila.")
        except requests.RequestException as exc:
            logging.warning("⚠️ Product page request failed (%s): %s",
                            urllib.parse.urlparse(candidate).netloc, exc)

    if response is None or soup is None or not data["title"]:
        logging.error("❌ Amazon product details unavailable after %s attempts. Final URL host=%s; ASIN=%s",
                      len(seen_urls), urllib.parse.urlparse(res_url).netloc, asin or "not found")
        data["title"] = "Best Deal Online"
        data["category"] = detect_product_category(data["title"])
        return data

    # Images: Open Graph, Amazon hiRes/large JSON, JSON-LD and product gallery.
    images = []
    og_img = soup.find("meta", {"property": "og:image"})
    if og_img and og_img.get("content"):
        images.append(clean_image_url(og_img.get("content")))
    for pattern in (
        r'"hiRes":"(https://m.media-amazon.com/images/I/[^"]+)"',
        r'"large":"(https://m.media-amazon.com/images/I/[^"]+)"',
    ):
        for img_url in re.findall(pattern, response.text or ""):
            images.append(clean_image_url(img_url))
    for img in soup.find_all("img"):
        src = img.get("src") or img.get("data-old-hires") or img.get("data-a-dynamic-image", "")
        if src.startswith("{"):
            try:
                src = next(iter(json.loads(src).keys()), "")
            except (ValueError, TypeError):
                src = ""
        if "media-amazon.com/images/I/" in src:
            images.append(clean_image_url(src))
    data["images"] = list(dict.fromkeys(
        x for x in images if x.startswith("https://") and "sprite" not in x.lower()
    ))[:5]

    # Price: page selector, then structured metadata.
    price_elem = soup.find("span", {"class": "a-price-whole"})
    if price_elem:
        digits = re.sub(r"[^0-9]", "", price_elem.get_text())
        if digits:
            data["price"] = f"₹{int(digits):,}"
    if data["price"] == "Check Best Price":
        price_meta = (soup.find("meta", {"itemprop": "price"})
                      or soup.find("meta", {"property": "product:price:amount"}))
        if price_meta and price_meta.get("content"):
            digits = re.sub(r"[^0-9]", "", price_meta["content"])
            if digits:
                data["price"] = f"₹{int(digits):,}"

    bullets = soup.find(id="feature-bullets")
    if bullets:
        data["bullets"] = " | ".join(
            li.get_text(" ", strip=True) for li in bullets.find_all("li")
            if li.get_text(" ", strip=True)
        )[:2500]

    data["category"] = detect_product_category(data["title"])
    return data

# ================= 3. AI CONTENT GENERATOR =================
def call_groq(prompt):
    """Groq API (OpenAI-compatible). Fail hone par "" return karta hai."""
    if not GROQ_API_KEY:
        return ""
    groq_models = list(OrderedDict.fromkeys([GROQ_MODEL, "llama-3.3-70b-versatile", "llama-3.1-8b-instant"]))
    for m_name in groq_models:
        try:
            res = requests.post(
                GROQ_API_URL,
                headers={
                    "Authorization": f"Bearer {GROQ_API_KEY}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": m_name,
                    "messages": [{"role": "user", "content": prompt}],
                    "temperature": 0.7,
                },
                timeout=60,
            )
            if res.status_code != 200:
                logging.warning(f"⚠️ Groq model '{m_name}' status {res.status_code}: {res.text[:150]}")
                continue
            text = res.json()["choices"][0]["message"]["content"] or ""
            if len(text.strip()) > 20:
                logging.info(f"✅ Groq response mila ({m_name})")
                return text
        except Exception as e:
            logging.warning(f"⚠️ Groq model '{m_name}' call error ({e}), next fallback try kar rahe hain...")
            continue
    return ""

def get_ai_response(prompt):
    # 1) Pehle Gemini try karo (with model fallbacks)
    if GEMINI_SDK_AVAILABLE and GEMINI_API_KEY:
        gemini_candidate_models = list(OrderedDict.fromkeys([GEMINI_MODEL, "gemini-3.8-flash", "gemini-3.6-flash"]))
        for m_name in gemini_candidate_models:
          for attempt in range(3):  # 503/429 (high demand) par thoda ruk kar dobara try
            try:
                if GENAI_NEW_SDK:
                    client_genai = google_genai.Client(api_key=GEMINI_API_KEY)
                    res = client_genai.models.generate_content(
                        model=m_name,
                        contents=prompt
                    )
                    text = getattr(res, "text", "") or ""
                else:
                    model = genai.GenerativeModel(m_name)
                    res = model.generate_content(prompt)
                    text = getattr(res, "text", "") or ""

                if text and len(text.strip()) > 20:
                    return text
                break
            except Exception as e:
                err = str(e)
                if ("503" in err or "429" in err or "UNAVAILABLE" in err) and attempt < 2:
                    wait = 5 * (attempt + 1)
                    logging.warning(f"⚠️ Gemini '{m_name}' busy, {wait}s baad dobara try...")
                    time.sleep(wait)
                    continue
                logging.warning(f"⚠️ Gemini model '{m_name}' call error ({err[:200]}), next fallback try kar rahe hain...")
                break

    # 2) Gemini fail ho to Groq try karo
    groq_text = call_groq(prompt)
    if groq_text:
        return groq_text

    # 3) Groq bhi fail ho to g4f try karo
    if client is None:
        return ""
    models = ["gpt-4o-mini", "gpt-3.5-turbo"]
    for model_name in models:
        try:
            res = client.chat.completions.create(
                model=model_name, 
                messages=[{"role": "user", "content": prompt}]
            )
            content = res.choices[0].message.content
            if content and len(content.strip()) > 20:
                return content
        except Exception:
            continue
    return ""

CATEGORY_FALLBACKS = {
    "Laptops": {
        "specs": {
            "Display": "Full HD / High Resolution Display",
            "Performance": "Latest Gen Processor & High Speed RAM",
            "Storage": "SSD Storage for Fast Boot & App Load",
            "Warranty": "1 Year Brand Warranty",
        },
        "noun": "laptop",
    },
    "Mobiles": {
        "specs": {
            "Display": "High Refresh Rate AMOLED/LCD Display",
            "Performance": "Latest Gen Processor & Fast RAM",
            "Camera": "Multi-Lens Rear Camera Setup",
            "Battery": "Large Battery with Fast Charging",
        },
        "noun": "smartphone",
    },
    "Headphones": {
        "specs": {
            "Driver": "Dynamic Drivers with Crisp Audio",
            "Battery Life": "Long Playback Time on Single Charge",
            "Connectivity": "Bluetooth with Low Latency",
            "Warranty": "1 Year Brand Warranty",
        },
        "noun": "earphones",
    },
    "Audio": {
        "specs": {
            "Output Power": "Powerful Audio Output with Deep Bass",
            "Connectivity": "Bluetooth, AUX, USB & Optical",
            "Sound Modes": "Multiple Equalizer & Bass Modes",
            "Warranty": "1 Year Brand Warranty",
        },
        "noun": "sound system",
    },
    "TV": {
        "specs": {
            "Display": "4K / Full HD Panel with Wide Viewing Angle",
            "Smart OS": "Built-in Popular Streaming Apps",
            "Audio": "Built-in Speakers with Surround Sound",
            "Warranty": "1 Year Brand Warranty",
        },
        "noun": "TV",
    },
    "Smartwatches": {
        "specs": {
            "Display": "Vibrant HD Touch Screen Display",
            "Health Tracking": "Heart Rate, SpO2 & Activity Tracker",
            "Battery Life": "Multi-day Battery Backup",
            "Warranty": "1 Year Brand Warranty",
        },
        "noun": "smartwatch",
    },
    "Printers": {
        "specs": {
            "Print Type": "High Quality Printing Output",
            "Functions": "Print, Scan & Copy Support",
            "Connectivity": "USB & Wireless Connectivity",
            "Warranty": "1 Year Brand Warranty",
        },
        "noun": "printer",
    },
    "Kitchen": {
        "specs": {
            "Material": "Food Grade Durable Material",
            "Efficiency": "Energy & Time Efficient Operation",
            "Safety": "Overload & Heat Protection",
            "Warranty": "Brand Warranty Included",
        },
        "noun": "kitchen appliance",
    },
    "Home & Kitchen": {
        "specs": {
            "Quality": "Premium & Durable Build Quality",
            "Utility": "Designed for Daily Home Convenience",
            "Maintenance": "Easy to Clean & Maintain",
            "Warranty": "Standard Brand Warranty",
        },
        "noun": "home utility product",
    },
    "Accessories": {
        "specs": {
            "Material": "Premium Quality Long Lasting Material",
            "Design": "Modern, Sleek & Ergonomic Design",
            "Usability": "Daily Essential Companion",
            "Durability": "Wear & Tear Resistant",
        },
        "noun": "accessory",
    },
    "Women Western": {
        "specs": {
            "Fabric": "Soft, Breathable & Comfortable Fabric",
            "Fit Type": "Modern Regular / Slim Fit",
            "Occasion": "Casual, Office & Party Wear",
            "Care": "Easy Machine / Hand Wash",
        },
        "noun": "western outfit",
    },
    "Kurti, Saree & Lehenga": {
        "specs": {
            "Fabric": "Rich Traditional Quality Fabric",
            "Work/Pattern": "Elegant Print & Embroidery Work",
            "Occasion": "Festive, Wedding & Party Wear",
            "Care": "Dry Clean / Gentle Wash Recommended",
        },
        "noun": "ethnic wear",
    },
    "Lingerie": {
        "specs": {
            "Fabric": "Ultra Soft & Skin-Friendly Fabric",
            "Comfort": "All-Day Breathable Comfort",
            "Support": "Optimal Fit and Shape",
            "Care": "Gentle Hand Wash",
        },
        "noun": "innerwear",
    },
    "For Women": {
        "specs": {
            "Quality": "High Quality Craftsmanship",
            "Design": "Trendy & Modern Aesthetic",
            "Comfort": "Designed for Maximum Comfort",
            "Versatility": "Suitable for Multiple Occasions",
        },
        "noun": "women's product",
    },
    "For Men": {
        "specs": {
            "Quality": "Durable & Premium Material",
            "Style": "Classic & Contemporary Look",
            "Comfort": "Easy All-Day Wear",
            "Fit": "Perfect Everyday Fit",
        },
        "noun": "men's product",
    },
    "Men": {
        "specs": {
            "Quality": "Premium Quality Finish",
            "Style": "Modern & Smart Fit",
            "Comfort": "Breathable & Comfortable",
            "Care": "Easy Care & Washable",
        },
        "noun": "men's item",
    },
    "Travel": {
        "specs": {
            "Material": "Durable & Scratch Resistant Material",
            "Compartments": "Spacious Multi-Compartment Storage",
            "Portability": "Lightweight & Smooth Mobility",
            "Security": "Sturdy Zippers & Lock Support",
        },
        "noun": "travel gear",
    },
    "Car & Motorbike": {
        "specs": {
            "Compatibility": "Universal / Vehicle Specific Fit",
            "Build": "Heavy Duty Weather Resistant Material",
            "Installation": "Quick & Easy Setup",
            "Safety": "Certified Safe for Vehicles",
        },
        "noun": "auto accessory",
    },
    "Books": {
        "specs": {
            "Format": "Paperback / Hardcover",
            "Language": "English / Hindi",
            "Genre": "Informative & Engaging Content",
            "Print Quality": "Clear Typography & Quality Paper",
        },
        "noun": "book",
    },
    "Gadgets": {
        "specs": {
            "Build Quality": "Durable, Premium Build",
            "Performance": "Reliable Everyday Performance",
            "Connectivity": "Multiple Connectivity Options",
            "Warranty": "1 Year Brand Warranty",
        },
        "noun": "gadget",
    },
}

def build_generic_fallback(short_name, product_data):
    category = product_data.get("category", "Gadgets")
    fallback = CATEGORY_FALLBACKS.get(category, CATEGORY_FALLBACKS["Gadgets"])
    noun = fallback["noun"]

    price = product_data.get("price", "Check Best Price")
    price_phrase = price if price != "Check Best Price" else "iske price range"

    return {
        "pros": [
            f"Solid build and value for money {noun}",
            "Reliable performance & quality finish",
            "Stylish, modern and practical design",
            "Easy to use in day-to-day life",
        ],
        "cons": [
            "Stock limited during sale periods",
            "Delivery might take extra time in remote areas",
        ],
        "specs": fallback["specs"],
        "review_html": (
            f"<h3>Overview</h3><p>Agar aap {price_phrase} mein ek behtareen {noun} "
            f"dhoondh rahe hain, toh {short_name} ek strong option hai. Isme aapko "
            f"quality aur value for money ka accha balance milta hai.</p>"
            f"<h3>Key Features & Performance</h3><p>Is {noun} mein practical features "
            f"aur high durability milti hai jo daily use ke liye kaafi behtar hai.</p>"
            f"<h3>Final Verdict</h3><p>Apne price segment ke hisaab se ye {noun} ek "
            f"worth-buying deal sabit hoti hai.</p>"
        ),
    }

def generate_product_json_content(short_name, product_data):
    category = product_data.get("category", "Gadgets")
    prompt = f"""
    Act as a professional Indian product reviewer & SEO content writer. 
    Write a detailed, engaging, and SEO-optimized review in natural Hinglish for:
    
    Product Name: {short_name}
    Category: {category}
    Full Title: {product_data['title']}
    Price: {product_data['price']}
    Features: {product_data['bullets']}

    REQUIREMENTS:
    1. 'review_html' MUST be at least 350-450 words with rich headings (<h3>), <p>, <ul>, <li>, <strong> tags.
    2. Write in conversational Hinglish style relevant to {category} (e.g. build quality, design, value for money, performance).
    3. Breakdown specs into 4 relevant key categories for {category}.
    4. Provide 4 solid Pros and 2 realistic Cons.

    OUTPUT ONLY VALID JSON (NO MARKDOWN CODE WRAPPERS):
    {{
        "pros": ["Point 1", "Point 2", "Point 3", "Point 4"],
        "cons": ["Point 1", "Point 2"],
        "specs": {{
            "Key Feature 1": "Details",
            "Key Feature 2": "Details",
            "Key Feature 3": "Details",
            "Key Feature 4": "Details"
        }},
        "review_html": "<h3>Overview & First Impressions</h3><p>Analysis...</p><h3>Key Features & Usage Experience</h3><p>Details...</p><h3>Value for Money & Verdict</h3><p>Verdict...</p>"
    }}
    """
    raw_ai = get_ai_response(prompt)

    if not raw_ai:
        logging.warning("⚠️ AI se response nahi mila — category fallback use ho raha hai.")
        return build_generic_fallback(short_name, product_data)

    json_match = re.search(r"\{.*\}", raw_ai, re.DOTALL)
    clean_json_str = json_match.group(0) if json_match else ""

    try:
        parsed = json.loads(clean_json_str)
        if not parsed.get("review_html") or not parsed.get("specs"):
            raise ValueError("Incomplete AI JSON")
        return parsed
    except Exception as e:
        logging.error(f"⚠️ Failed to parse AI JSON: {e}")
        return build_generic_fallback(short_name, product_data)

def trigger_techglow_workflow(page_url):
    """TechGlow-India repo ka GitHub Actions workflow chalata hai (review page -> YouTube video)."""
    if not (TECHGLOW_GH_TOKEN and TECHGLOW_WORKFLOW):
        logging.info("ℹ️ TECHGLOW_GH_TOKEN / TECHGLOW_WORKFLOW set nahi hai — TechGlow trigger skip.")
        return
    api = f"https://api.github.com/repos/{TECHGLOW_REPO}/actions/workflows/{TECHGLOW_WORKFLOW}/dispatches"
    try:
        res = requests.post(
            api,
            headers={
                "Authorization": f"Bearer {TECHGLOW_GH_TOKEN}",
                "Accept": "application/vnd.github+json",
            },
            json={"ref": "main", "inputs": {TECHGLOW_INPUT_NAME: page_url}},
            timeout=20,
        )
        if res.status_code == 204:
            logging.info("🎬 TechGlow-India workflow trigger ho gaya!")
        else:
            logging.warning(f"⚠️ TechGlow trigger failed {res.status_code}: {res.text[:200]}")
    except Exception as e:
        logging.error(f"⚠️ TechGlow trigger error: {e}")

# ================= 4. JSON DATA MANAGER =================
def save_to_products_json(product_entry):
    os.makedirs("data", exist_ok=True)
    products = []
    
    if os.path.exists(PRODUCTS_JSON_PATH):
        try:
            with open(PRODUCTS_JSON_PATH, "r", encoding="utf-8") as f:
                products = json.load(f)
        except Exception:
            products = []

    existing_index = next((i for i, p in enumerate(products) if p["id"] == product_entry["id"]), None)
    if existing_index is not None:
        products[existing_index] = product_entry
    else:
        products.insert(0, product_entry)

    with open(PRODUCTS_JSON_PATH, "w", encoding="utf-8") as f:
        json.dump(products, f, indent=2, ensure_ascii=False)
        
    logging.info(f"✅ Product saved to {PRODUCTS_JSON_PATH}")

# ================= 5. GIT HELPERS =================
def _git_exe():
    exe = os.getenv("GIT_EXE") or shutil.which("git")
    if exe:
        return exe
    win = r"C:\Program Files\Git\cmd\git.exe"
    return win if os.path.exists(win) else "git"

def _git(*args, check=True):
    # list-args, shell=False: product name me quotes/special chars hon tab bhi safe
    return subprocess.run([_git_exe(), *args], check=check)

def git_commit_and_push(message):
    """Changes commit karke GIT_BRANCH par push karta hai. Success par True."""
    try:
        if os.getenv("GITHUB_ACTIONS") == "true":
            _git("config", "user.name", GIT_USER_NAME)
            _git("config", "user.email", GIT_USER_EMAIL)

        _git("add", "-A")
        _git("reset", "-q", "--", ".env", check=False)  # galti se .env commit na ho

        if _git("diff", "--cached", "--quiet", check=False).returncode == 0:
            logging.info("ℹ️ Koi naya change nahi mila — commit/push skip.")
            return True

        _git("commit", "-m", message)

        pull = _git("pull", "origin", GIT_BRANCH, "--rebase", check=False)
        if pull.returncode != 0:
            logging.error("⚠️ git pull --rebase me conflict aaya — rebase abort kar diya, manually check karein.")
            _git("rebase", "--abort", check=False)
            return False

        _git("push", "origin", f"HEAD:{GIT_BRANCH}")
        return True
    except Exception as e:
        logging.error(f"⚠️ Git push failed: {e}")
        return False


# ================= 5.5 BUFFER SOCIAL PUBLISHER =================
def get_buffer_channels():
    """Buffer account se connected Facebook, Instagram aur Pinterest channels leta hai."""
    if not BUFFER_ACCESS_TOKEN:
        logging.warning("⚠️ BUFFER_ACCESS_TOKEN missing — social posting skip.")
        return []

    api_url = "https://api.buffer.com"
    headers = {
        "Authorization": f"Bearer {BUFFER_ACCESS_TOKEN}",
        "Content-Type": "application/json",
    }
    try:
        org_query = "query { account { organizations { id name } } }"
        org_res = requests.post(api_url, json={"query": org_query}, headers=headers, timeout=20)
        org_res.raise_for_status()
        org_data = org_res.json()
        if org_data.get("errors"):
            raise RuntimeError(str(org_data["errors"])[:400])
        orgs = org_data.get("data", {}).get("account", {}).get("organizations", [])
        if not orgs:
            logging.error("❌ Buffer account mein organization nahi mili.")
            return []

        org_id = orgs[0]["id"]
        channel_query = """
        query GetChannels($input: ChannelsInput!) {
          channels(input: $input) {
            id service name
            metadata {
              ... on PinterestMetadata {
                boards { serviceId name }
              }
            }
          }
        }
        """
        channel_res = requests.post(
            api_url,
            json={"query": channel_query, "variables": {"input": {"organizationId": org_id}}},
            headers=headers,
            timeout=20,
        )
        channel_res.raise_for_status()
        channel_data = channel_res.json()
        if channel_data.get("errors"):
            raise RuntimeError(str(channel_data["errors"])[:400])

        supported = {"facebook", "instagram", "pinterest"}
        channels = []
        for channel in channel_data.get("data", {}).get("channels", []):
            service = (channel.get("service") or "").lower()
            if service not in supported:
                continue
            boards = (channel.get("metadata") or {}).get("boards") or []
            board_id = boards[0].get("serviceId") if boards else None
            if service == "pinterest" and not board_id:
                logging.warning("⚠️ Pinterest channel %s skip: Buffer mein board nahi mila.", channel.get("name", ""))
                continue
            channels.append({
                "id": channel["id"],
                "service": service,
                "name": channel.get("name") or service,
                "board_id": board_id,
            })
        for channel in channels:
            logging.info("📱 Buffer channel: %s (%s)", channel["name"], channel["service"])
        return channels
    except Exception as exc:
        logging.error("❌ Buffer channels fetch failed: %s", exc)
        return []


def send_product_post_to_buffer(image_url, title, caption, buy_url):
    """Ek hi product image aur caption ko FB, Instagram aur Pinterest ke Buffer queues mein bhejta hai."""
    if not BUFFER_ACCESS_TOKEN:
        logging.warning("⚠️ BUFFER_ACCESS_TOKEN missing — Buffer post nahi bheji.")
        return False
    if not image_url or not image_url.startswith(("https://", "http://")):
        logging.error("❌ Buffer post skip: valid public product image URL nahi mili.")
        return False

    channels = get_buffer_channels()
    if not channels:
        logging.error("❌ Buffer par Facebook/Instagram/Pinterest channels nahi mile.")
        return False

    api_url = "https://api.buffer.com"
    headers = {
        "Authorization": f"Bearer {BUFFER_ACCESS_TOKEN}",
        "Content-Type": "application/json",
    }
    mutation = """
    mutation CreatePost($input: CreatePostInput!) {
      createPost(input: $input) {
        ... on PostActionSuccess { post { id } }
        ... on MutationError { message }
      }
    }
    """

    all_ok = True
    for channel in channels:
        service = channel["service"]
        metadata = {}
        if service == "facebook":
            metadata = {"facebook": {"type": "post"}}
        elif service == "instagram":
            metadata = {"instagram": {"type": "post", "shouldShareToFeed": True}}
        elif service == "pinterest":
            metadata = {
                "pinterest": {
                    "boardServiceId": channel["board_id"],
                    "title": (title or "Product Deal")[:100],
                    "url": buy_url,
                }
            }

        variables = {
            "input": {
                "channelId": channel["id"],
                "text": caption,
                "mode": "addToQueue",
                "schedulingType": "automatic",
                "assets": [{"image": {"url": image_url}}],
                "metadata": metadata,
            }
        }
        try:
            response = requests.post(
                api_url,
                json={"query": mutation, "variables": variables},
                headers=headers,
                timeout=30,
            )
            response.raise_for_status()
            payload = response.json()
            if payload.get("errors"):
                raise RuntimeError(str(payload["errors"])[:500])
            result = payload.get("data", {}).get("createPost", {})
            post_id = result.get("post", {}).get("id")
            if post_id:
                logging.info("✅ Buffer queue mein add: %s (%s), post ID=%s", channel["name"], service, post_id)
            else:
                all_ok = False
                logging.error("❌ Buffer %s (%s): %s", channel["name"], service, result.get("message") or payload)
        except Exception as exc:
            all_ok = False
            logging.error("❌ Buffer post failed for %s (%s): %s", channel["name"], service, exc)
    return all_ok


# ================= 6. MAIN PROCESS =================
async def process_and_publish(buy_url, extra=None, affiliate_fn=None, product=None):
    # product pehle se mila ho (jaise Flipkart search listing se) to product page dobara scrape nahi hota
    product = product or scrape_product_details(buy_url)
    blocked_titles = {"", "Best Deal Online", "Amazon.in", "Online Shopping", "Flipkart store 2", "Robot Check"}
    if not product or product.get("title", "").strip() in blocked_titles:
        logging.error("❌ Product scraping failed (store ne block kiya ho sakta hai) — skip kar rahe hain.")
        return False

    # Scrape asli link par hua; sabko dikhne wala (Buy) link affiliate_fn se badal sakta hai.
    # Convert fail ho to asli link hi rehta hai.
    shop_url = (affiliate_fn(buy_url) if affiliate_fn else None) or buy_url

    short_name = clean_product_name(product['title'])
    slug = re.sub(r'[^a-z0-9]+', '-', short_name.lower()).strip('-')

    ai_data = generate_product_json_content(short_name, product)

    page_url = f"{SITE_BASE_URL}/products/{slug}/"

    main_image = product["images"][0] if product.get("images") else DEFAULT_FALLBACK_IMAGE

    current_year = datetime.now(timezone.utc).year

    product_entry = {
        "id": slug,
        "title": f"{short_name} Review ({current_year})",
        "short_name": short_name,
        "category": product["category"],
        "price": product["price"],
        "rating": product["rating"],
        "image": main_image,
        "images": product["images"],
        "buy_url": shop_url,
        "pros": ai_data.get("pros", []),
        "cons": ai_data.get("cons", []),
        "specs": ai_data.get("specs", {}),
        "review_html": ai_data.get("review_html", ""),
        "date": datetime.now(timezone.utc).strftime("%Y-%m-%d")
    }
    if extra:
        product_entry.update(extra)

    # 1. Save JSON
    save_to_products_json(product_entry)

    # 2. Build HTML Pages Automatically
    if os.path.exists("build.py"):
        try:
            logging.info("🔨 Generating Static HTML Pages (Running build.py)...")
            subprocess.run([sys.executable, "build.py"], check=True)
            logging.info("✅ Static Pages Built!")
        except Exception as e:
            logging.error(f"⚠️ build.py execution failed: {e}")

    # 3. AUTO-PUSH TO GITHUB
    logging.info("🚀 Pushing changes to GitHub automatically...")
    push_ok = git_commit_and_push(f"Auto-add product: {short_name}")
    if push_ok:
        logging.info("✅ GitHub Push Successful!")
    else:
        logging.error("❌ Push fail hua — site update nahi hui.")

    # 3b. TechGlow-India video workflow (optional)
    if push_ok:
        if PAGES_DEPLOY_WAIT > 0:
            logging.info(f"⏳ Pages live hone ka {PAGES_DEPLOY_WAIT}s wait...")
            time.sleep(PAGES_DEPLOY_WAIT)
        trigger_techglow_workflow(page_url)
    else:
        logging.warning("⚠️ Push fail hua, isliye TechGlow trigger skip kiya (page abhi live nahi hai).")

    # 4. Telegram Post
    tg_caption = (
        f"🔥 <b>New Review Alert!</b>\n\n"
        f"📦 <b>{short_name}</b>\n"
        f"🏷️ <b>Category:</b> {product['category']}\n"
        f"💰 <b>Price:</b> {product['price']}\n\n"
        f"📖 <b>Read Review:</b>\n{page_url}\n\n"
        f"🛒 <b>Buy on Store:</b>\n{shop_url}"
    )
    try:
        if TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID:
            async with Bot(token=TELEGRAM_BOT_TOKEN) as tg_bot:
                await tg_bot.send_photo(
                    chat_id=TELEGRAM_CHAT_ID,
                    photo=main_image,
                    caption=tg_caption,
                    parse_mode="HTML"
                )
                logging.info("🎉 Telegram Notification Sent!")
    except Exception as e:
        logging.error(f"⚠️ Telegram Error: {e}")

    # 5. Buffer social posts (same image + same caption on all three platforms)
    category_tag = product["category"].replace(" ", "").replace("&", "")
    social_prompt = f"""
    Write one attractive social media caption for Instagram, Facebook & Pinterest for:
    Product: {short_name}
    Category: {product['category']}
    Price: {product['price']}

    Keep it engaging with relevant emojis, a clear value point, and hashtags.
    Do not invent product specifications or claims.
    """

    social_caption = get_ai_response(social_prompt)
    if not social_caption or len(social_caption.strip()) < 20:
        clean_tag = re.sub(r'[^a-zA-Z0-9]', '', short_name)
        social_caption = (
            f"Check out the deal on {short_name}! ✨ "
            f"Check the latest price: {product['price']}."
            f"\n\n#BestDeals #{category_tag} #{clean_tag} #OnlineShopping"
        )

    # Pinterest ki 500-character limit ke andar same caption teeno platforms par rakho.
    link_suffix = f"\n\n🛒 Buy here: {shop_url}\n📖 Read review: {page_url}"
    pinterest_safe_limit = 480  # 20 characters ka safety margin
    caption_budget = max(0, pinterest_safe_limit - len(link_suffix))
    base_caption = social_caption.strip()
    if len(base_caption) > caption_budget:
        base_caption = base_caption[:caption_budget].rsplit(" ", 1)[0].rstrip()
    shared_caption = f"{base_caption}{link_suffix}"
    if len(shared_caption) > 500:
        # Bahut lamba affiliate/review URL ho to bhi hard limit enforce karo.
        shared_caption = shared_caption[:500].rstrip()

    if BUFFER_ACCESS_TOKEN:
        buffer_ok = send_product_post_to_buffer(
            image_url=main_image,
            title=short_name,
            caption=shared_caption,
            buy_url=shop_url,
        )
        if buffer_ok:
            logging.info("🎉 Same product image + caption Facebook, Instagram aur Pinterest ke Buffer queues mein add ho gaye.")
        else:
            logging.warning("⚠️ Buffer par ek ya zyada social posts add nahi ho payi.")
    else:
        logging.warning("⚠️ BUFFER_ACCESS_TOKEN GitHub Secret abhi set nahi hai — social posting skip hui.")

    return push_ok

# ================= 7. EXECUTION =================
def get_input_urls():
    """Links ka source: command-line args > PRODUCT_URLS env (GitHub Actions) > input() (local terminal)."""
    raw = " ".join(sys.argv[1:]).strip() or os.getenv("PRODUCT_URLS", "").strip()
    if not raw and sys.stdin.isatty():
        raw = input("\nProduct Links (Space/Comma se alag karein): ").strip()
    return [u.strip() for u in re.split(r"[\s,]+", raw) if u.strip().startswith("http")]

async def main():
    urls_list = get_input_urls()

    if not urls_list:
        logging.error("❌ Koi valid link nahi mila!")
        return 1

    failed = 0
    for index, url in enumerate(urls_list):
        logging.info(f"\n--- [Processing Link {index+1}/{len(urls_list)}] ---")
        if not await process_and_publish(url):
            failed += 1
        await asyncio.sleep(2)

    if failed:
        logging.error(f"❌ {failed}/{len(urls_list)} link fail hue.")
        return 1

    logging.info("\n✨ Process Complete! Sub kuch automatic GitHub par push ho chuka hai.")
    return 0

if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
