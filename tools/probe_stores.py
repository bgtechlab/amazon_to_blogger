"""निदान: GitHub runner से Amazon / Flipkart / Meesho के search और product पेज खुलते हैं या नहीं।
कोई secret नहीं छपता। चलाने के लिए: Actions -> Store probe -> Run workflow।"""
import re
import sys
import time

import requests
from bs4 import BeautifulSoup

UAS = {
    "mobile": "Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Mobile Safari/537.36",
    "desktop": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
}
Q = "pressure cooker"
TARGETS = [
    # (नाम, url, regex)
    ("amazon-search", f"https://www.amazon.in/s?k={Q.replace(' ', '+')}", r"data-asin=\"[A-Z0-9]{10}\""),
    ("flipkart-search", f"https://www.flipkart.com/search?q={Q.replace(' ', '%20')}", r"/p/itm[a-z0-9]+"),
    ("flipkart-search-api", f"https://www.flipkart.com/search?q={Q.replace(' ', '%20')}&otracker=search&marketplace=FLIPKART", r"/p/itm[a-z0-9]+"),
    ("meesho-search", f"https://www.meesho.com/search?q={Q.replace(' ', '%20')}", r"/p/[a-z0-9]+"),
    ("meesho-home", "https://www.meesho.com/", r"/p/[a-z0-9]+"),
]


def probe(name, url, pattern, ua_name):
    s = requests.Session()
    s.headers.update({"User-Agent": UAS[ua_name], "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
                      "Accept-Language": "en-IN,en;q=0.9"})
    try:
        r = s.get(url, timeout=25, allow_redirects=True)
    except requests.RequestException as e:
        print(f"[{name}/{ua_name}] ERROR {type(e).__name__}")
        return None
    t = BeautifulSoup(r.text or "", "html.parser").title
    hits = re.findall(pattern, r.text or "")
    nextdata = "__NEXT_DATA__" in (r.text or "")
    print(f"[{name}/{ua_name}] HTTP {r.status_code} bytes={len(r.content)} title={(t.get_text(' ', strip=True)[:70] if t else '')!r} "
          f"matches={len(hits)} unique={len(set(hits))} next_data={nextdata} final={r.url[:90]}")
    return r


def dump_flipkart_card():
    """Flipkart search पेज के पहले 2 प्रोडक्ट कार्ड का HTML (छोटा) -- parser बनाने के लिए।"""
    s = requests.Session()
    s.headers.update({"User-Agent": UAS["desktop"], "Accept-Language": "en-IN,en;q=0.9"})
    r = s.get("https://www.flipkart.com/search?q=pressure%20cooker", timeout=25)
    soup = BeautifulSoup(r.text, "html.parser")
    seen = 0
    for a in soup.find_all("a", href=re.compile(r"/p/itm")):
        card = a
        for _ in range(4):  # ऊपर के 4 parent तक
            if card.parent is not None:
                card = card.parent
        html = re.sub(r"\s+", " ", str(card))
        print("FKCARD-START")
        print(html[:2500])
        print("FKCARD-END")
        seen += 1
        if seen >= 2:
            break


def main():
    dump_flipkart_card()
    sample = {}
    for name, url, pat in TARGETS:
        for ua in ("desktop", "mobile"):
            r = probe(name, url, pat, ua)
            if r is not None and r.status_code == 200:
                links = re.findall(r'href="(/[^"]*?/p/[^"]+)"', r.text or "")
                if links and name not in sample:
                    host = "https://www.flipkart.com" if "flipkart" in name else "https://www.meesho.com"
                    sample[name] = host + links[0].replace("&amp;", "&")
            time.sleep(3)
    for name, url in sample.items():
        print("sample product:", name, url[:120])
        for ua in ("desktop", "mobile"):
            probe(name + "-product", url, r"og:title", ua)
            time.sleep(3)


if __name__ == "__main__":
    sys.exit(main())
