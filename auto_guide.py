"""
Auto Buying Guide: mausam aur trend se vishay chunta hai, buying guide banata hai aur
Amazon search link (apne Associates tag ke saath) lagata hai.

Amazon se kuch scrape NAHI hota: na price, na rating, na photo. Cover image khud banti hai.
Website repo (bgtech) ke folder me chalta hai. DRY_RUN=true par kuch publish nahi hota.
"""
import json
import logging
import os
import re
import subprocess
import sys
import time
import urllib.parse
from datetime import datetime, timedelta, timezone

import requests

import amazon_to_blogger as bot

IST = timezone(timedelta(hours=5, minutes=30))
SLOTS = {"s1": (8, 10), "s2": (10, 12), "s3": (12, 14), "s4": (14, 16),
         "s5": (16, 18), "s6": (18, 20), "s7": (20, 22)}  # IST: din me 7 post (har 2 ghante ka ek slot)
REPEAT_GAP_DAYS = 14
TRENDS_URL = "https://trends.google.com/trending/rss?geo=IN"

WINTER, SUMMER, MONSOON, FESTIVE, ALWAYS = {11, 12, 1, 2}, {3, 4, 5, 6}, {7, 8, 9}, {10}, set(range(1, 13))

# (vishay, category, mahine, kharidte waqt kya dekhein)
TOPICS = [
    ("Room Heater", "Home & Kitchen", WINTER, ["Kamre ke size ke hisaab se wattage", "Overheat cut-off aur tip-over protection", "Rod, fan ya oil filled type"]),
    ("Water Geyser", "Home & Kitchen", WINTER, ["Family ke hisaab se litre capacity", "BEE energy label", "Tank warranty aur safety valve"]),
    ("Immersion Water Heater Rod", "Home & Kitchen", WINTER, ["ISI mark", "Auto cut-off", "Shock-proof handle"]),
    ("Electric Blanket", "Home & Kitchen", WINTER, ["Single ya double bed size", "Temperature controller", "Overheat protection"]),
    ("Electric Kettle", "Kitchen", WINTER, ["Capacity", "Stainless steel body", "Auto shut-off"]),
    ("Heating Pad", "Gadgets", WINTER, ["Temperature settings", "Auto off", "Washable cover"]),
    ("Thermal Wear for Men", "For Men", WINTER, ["Fabric", "Sahi size chart", "Wash karne ka tareeka"]),
    ("Thermal Wear for Women", "For Women", WINTER, ["Fabric", "Sahi size chart", "Kapdon ke andar fit"]),
    ("Air Cooler", "Home & Kitchen", SUMMER, ["Kamre ke size ke hisaab se tank capacity", "Air throw", "Pads ka type"]),
    ("Ceiling Fan", "Home & Kitchen", SUMMER, ["Sweep size", "BLDC ya normal motor", "BEE energy label"]),
    ("Table Fan", "Home & Kitchen", SUMMER, ["Speed settings", "Noise", "Oscillation"]),
    ("Refrigerator", "Home & Kitchen", SUMMER, ["Family ke hisaab se capacity", "Single ya double door", "Compressor warranty"]),
    ("Umbrella", "Accessories", MONSOON, ["Size", "Frame ki mazbooti", "Auto open-close"]),
    ("Raincoat", "Accessories", MONSOON, ["Waterproof material", "Size", "Set me pant hai ya nahi"]),
    ("Mosquito Killer Machine", "Home & Kitchen", MONSOON, ["Coverage area", "Bachchon ke liye safety grid", "Safai ka tareeka"]),
    ("Water Purifier", "Home & Kitchen", MONSOON, ["Paani ka TDS", "RO, UV ya UF", "Filter badalne ka kharcha"]),
    ("LED String Lights", "Home & Kitchen", FESTIVE, ["Length", "Indoor ya outdoor rating", "Lighting modes"]),
    ("Air Purifier", "Home & Kitchen", FESTIVE | WINTER, ["Room coverage", "HEPA filter", "Filter ka kharcha"]),
    ("Wireless Earbuds", "Audio", ALWAYS, ["Battery backup", "Call quality", "Water resistance rating"]),
    ("Smartwatch", "Smartwatches", ALWAYS, ["Display", "Battery backup", "Phone se compatibility"]),
    ("Power Bank", "Gadgets", ALWAYS, ["mAh capacity", "Fast charging support", "Output ports"]),
    ("Trimmer for Men", "For Men", ALWAYS, ["Battery backup", "Length settings", "Washable blade"]),
    ("Hair Dryer", "Gadgets", ALWAYS, ["Wattage", "Cool shot", "Foldable handle"]),
    ("Mixer Grinder", "Kitchen", ALWAYS, ["Motor wattage", "Jars ki sankhya", "Service warranty"]),
    ("Air Fryer", "Kitchen", ALWAYS, ["Capacity", "Temperature control", "Safai me aasani"]),
    ("Induction Cooktop", "Kitchen", ALWAYS, ["Wattage", "Preset modes", "Bartan compatibility"]),
    ("Pressure Cooker", "Kitchen", ALWAYS, ["Litre capacity", "Induction base", "ISI mark"]),
    ("Bluetooth Speaker", "Audio", ALWAYS, ["Output watt", "Battery backup", "Water resistance"]),
    ("Office Chair", "Gadgets", ALWAYS, ["Lumbar support", "Height adjustment", "Weight capacity"]),
    ("Steam Iron", "Home & Kitchen", ALWAYS, ["Soleplate", "Wattage", "Auto shut-off"]),
    ("WiFi Router", "Gadgets", ALWAYS, ["Ghar ka size", "Dual band", "Internet plan ki speed"]),
    ("Wireless Mouse", "Accessories", ALWAYS, ["Grip aur size", "Battery life", "Bluetooth ya USB receiver"]),
    ("Laptop Backpack", "Accessories", ALWAYS, ["Laptop size", "Water resistance", "Compartments"]),
    ("Trolley Bag", "Travel", ALWAYS, ["Cabin ya check-in size", "Wheels", "Lock"]),
    ("Car Tyre Inflator", "Car & Motorbike", ALWAYS, ["Auto cut-off", "Cable ki length", "Digital gauge"]),
]


def slugify(name):
    return "guide-" + re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def amazon_link(name, tag):
    return "https://www.amazon.in/s?" + urllib.parse.urlencode({"k": name, "tag": tag})


def trending_terms():
    """Google Trends (India) ke aaj ke searches. Fail ho to khali -- tab sirf mausam se chalega."""
    try:
        xml = requests.get(TRENDS_URL, timeout=20).text
        return [t.lower() for t in re.findall(r"<title>(.*?)</title>", xml, re.S)]
    except requests.RequestException as e:
        logging.warning("Trends nahi mile: %s", e)
        return []


def pick_topic(products, today, trends):
    last = {p["id"]: p.get("date", "") for p in products if p.get("guide")}
    cutoff = (today - timedelta(days=REPEAT_GAP_DAYS)).strftime("%Y-%m-%d")
    options = []
    for order, (name, category, months, points) in enumerate(TOPICS):
        used = last.get(slugify(name), "")
        if today.month not in months or used > cutoff:
            continue
        hit = any(name.lower() in t for t in trends)
        # pehle trend wala, fir jo sabse purana (ya kabhi nahi) post hua, fir mausami
        options.append(((not hit, used, months == ALWAYS, order), (name, category, points)))
    return min(options)[1] if options else None


BAD_TEXT = re.compile(r"₹|\brs\.?\s*\d|rupee|⭐|★|out of 5|\d\.\d\s*star|hum(ne)?\s+test|we tested|<script|<a\s|<img|href=", re.I)


def guide_html(name, points):
    prompt = (
        f"Write a short Hinglish (Roman script) buying guide in HTML for '{name}' for Indian buyers. "
        f"Cover these points: {', '.join(points)}. Use only <h3>, <p>, <ul>, <li>. "
        "Do NOT mention any brand, product model, price, rating, discount, or claim that anything was tested. No links."
    )
    text = (bot.get_ai_response(prompt) or "").strip()
    text = re.sub(r"^```(?:html)?\s*|\s*```$", "", text).strip()
    if len(text) < 400 or "<p" not in text or BAD_TEXT.search(text):
        items = "".join(f"<li>{p}</li>" for p in points)
        text = (f"<p>{name} kharidne se pehle apni zaroorat aur budget tay karein, fir neeche di gayi baatein check karein.</p>"
                f"<h3>Kharidte waqt kya dekhein</h3><ul>{items}</ul>"
                "<p>Order karne se pehle seller, warranty aur return policy zaroor padhein.</p>")
    return text + "<p><em>Is page ke Amazon links affiliate links hain. Unse kharidne par humein commission mil sakta hai; aapke liye keemat nahi badhti.</em></p>"


def make_cover(name, path):
    """Apni khud ki cover image (Amazon ya kisi aur ki photo nahi)."""
    from PIL import Image, ImageDraw, ImageFont

    def font(size):
        try:
            return ImageFont.truetype("DejaVuSans-Bold.ttf", size)
        except OSError:
            return ImageFont.load_default(size)

    img = Image.new("RGB", (1080, 1080), "#0F172A")
    d = ImageDraw.Draw(img)
    d.rectangle((60, 60, 1020, 1020), outline="#F59E0B", width=8)
    lines, line = [], ""
    for word in name.split():
        trial = f"{line} {word}".strip()
        if line and d.textlength(trial, font=font(96)) > 860:
            lines.append(line)
            line = word
        else:
            line = trial
    lines.append(line)
    y = 540 - len(lines) * 62
    for text in lines:
        d.text((540, y), text, font=font(96), fill="white", anchor="ma")
        y += 124
    d.text((540, 190), "BUYING GUIDE", font=font(60), fill="#F59E0B", anchor="ma")
    d.text((540, 890), "BG ProductCheck", font=font(44), fill="#CBD5E1", anchor="ma")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    img.save(path, "JPEG", quality=90)


def wait_live(url):
    for _ in range(40):
        try:
            if requests.get(url, timeout=15).status_code == 200:
                return True
        except requests.RequestException:
            pass
        time.sleep(15)
    return False


def notify(text):
    if not (bot.TELEGRAM_BOT_TOKEN and bot.TELEGRAM_CHAT_ID):
        return
    try:
        requests.post(f"https://api.telegram.org/bot{bot.TELEGRAM_BOT_TOKEN}/sendMessage",
                      data={"chat_id": bot.TELEGRAM_CHAT_ID, "text": text}, timeout=20)
    except requests.RequestException as e:
        logging.warning("Telegram fail: %s", type(e).__name__)


def main():
    dry_run = os.getenv("DRY_RUN", "true").lower() != "false"
    tag = os.getenv("AMAZON_TAG", "").strip()
    now = datetime.now(IST)
    today = now.strftime("%Y-%m-%d")
    slot = next((n for n, (a, b) in SLOTS.items() if a <= now.hour < b), None)

    with open(bot.PRODUCTS_JSON_PATH, encoding="utf-8") as f:
        products = json.load(f)

    if not dry_run:
        if not re.fullmatch(r"[A-Za-z0-9_-]+-21", tag):
            print("AMAZON_TAG set nahi hai (jaise yourname-21) -- kuch publish nahi hoga.")
            return
        if not slot or any(p.get("guide_slot") == f"{today} {slot}" for p in products):
            print(f"Kuch nahi karna: slot={slot}")
            return

    picked = pick_topic(products, now, trending_terms())
    if not picked:
        print("Is mahine ke saare vishay haal me post ho chuke hain.")
        return
    name, category, points = picked
    slug = slugify(name)
    buy_url = amazon_link(name, tag or "TAG-21")
    image_url = f"{bot.SITE_BASE_URL}/images/guides/{slug}.jpg"
    page_url = f"{bot.SITE_BASE_URL}/products/{slug}/"
    print(f"Vishay: {name} | {category}\nLink: {buy_url}")

    make_cover(name, os.path.join("images", "guides", f"{slug}.jpg"))
    entry = {
        "id": slug, "guide": True, "guide_slot": f"{today} {slot}",
        "title": f"{name} Buying Guide ({now.year})", "short_name": name, "category": category,
        "price": "Buying Guide", "rating": "", "image": image_url, "images": [image_url],
        "buy_url": buy_url, "pros": [], "cons": [], "specs": {},
        "review_html": guide_html(name, points), "date": today,
    }
    bot.save_to_products_json(entry)
    subprocess.run([sys.executable, "build.py"], check=True)

    if dry_run:
        print(f"Tag set hai: {bool(tag)}")
        print("DRY RUN: page ban gaya, push/post kuch nahi hua.")
        return

    if not bot.git_commit_and_push(f"Auto buying guide: {name}"):
        notify(f"❌ Buying guide push nahi hui: {name}")
        raise SystemExit(1)
    if not wait_live(image_url):
        notify(f"⚠️ Guide page abhi live nahi hua, social post skip:\n{page_url}")
        return
    notify(f"🛍️ Nayi Buying Guide: {name}\n{page_url}\n\nAmazon (affiliate): {buy_url}")
    suffix = f"\n\n#ad Amazon: {buy_url}\nGuide: {page_url}"
    caption = f"{name} kharidne se pehle ye baatein dekhein 👇"[: max(0, 495 - len(suffix))] + suffix
    if not bot.send_product_post_to_buffer(image_url, f"{name} Buying Guide", caption[:500], buy_url):
        notify(f"⚠️ Buffer par social post nahi gayi: {name}")


if __name__ == "__main__":
    main()
