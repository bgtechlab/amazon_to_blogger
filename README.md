# amazon_to_blogger — ऑटो प्रोडक्ट रिव्यू बॉट

यह repo (`bgtechlab/amazon_to_blogger`) **सिर्फ़ कोड + workflows** रखता है। रिव्यू पेज असल में दूसरे repo
**`bgtechlab/bgtech`** (वेबसाइट) में बनते और push होते हैं। हर workflow दोनों repo checkout करता है:

```
bot/   = यह repo (amazon_to_blogger)       <- कोड यहाँ से चलता है
site/  = bgtechlab/bgtech (वेबसाइट)         <- स्क्रिप्ट इसी folder के अंदर चलती है (cwd = site/)
```

स्क्रिप्ट `site/` में `data/products.json` में एंट्री जोड़ती है → `build.py` से HTML पेज बनाती है → `git push` से
bgtech में डालती है → (चाहें तो) Buffer/Telegram पर सूचना भेजती है।

---

## 1. रोज़ क्या होता है (पूरा flow)

`.github/workflows/auto-guide.yml` ("Auto Product Review") हर 30 मिनट पर (IST 7:47–21:47) चलता है और
`auto_product.py` बुलाता है। दिन में **7 slot** हैं (IST, हर 2 घंटे का एक): 8-10, 10-12, 12-14, 14-16, 16-18, 18-20, 20-22
(`auto_guide.SLOTS`)। हर slot में **एक** पोस्ट बनती है; slot में पहले ही पोस्ट हो चुकी हो तो कुछ नहीं होता।

1. `queue.txt` में कोई नया लिंक हो तो वही लिया जाता है (मौसम/ट्रेंड वाले topic पहले)।
2. **queue खाली हो तो बॉट खुद प्रोडक्ट चुनता है** (`auto_discover.py`):
   - विषय: `auto_guide.TOPICS` में से इस महीने के मौसम वाले; Google Trends वाला पहले, फिर जिस पर सबसे पुराना पोस्ट हुआ।
   - Store बारी-बारी: slot 1 Amazon, slot 2 Flipkart, slot 3 Amazon … (`PREFER_STORE` से बदल सकते हैं)।
     पसंदीदा store ब्लॉक/खाली निकले तो दूसरा store आज़माया जाता है।
   - अच्छी rating (≥3.8) और ज़्यादा reviews वाले, Sponsored/Ad हटाकर।
3. प्रोडक्ट की जानकारी: Amazon का प्रोडक्ट पेज scrape होता है; **Flipkart की जानकारी search पेज से ही आती है** (नीचे वजह)।
4. AI (Gemini → Groq → g4f) से रिव्यू बनता है, फोटो/कीमत लगती है।
5. Buy लिंक affiliate बनता है (नीचे §4), `build.py` से पेज बनते हैं, bgtech में push होता है।
6. Telegram पर सूचना: कौन सा प्रोडक्ट चुना, कोई दिक्कत, queue कम बचना आदि।

अगर कोई प्रोडक्ट न मिले/बन पाए तो उस slot में पोस्ट नहीं बनती, workflow फेल **नहीं** होता, बस Telegram पर सूचना आती है।
(Buying Guide वाला पुराना तरीका बंद है; कोड `auto_guide.py` में है।)

---

## 2. फ़ाइलों का नक्शा

| फ़ाइल | काम |
|---|---|
| `auto_product.py` | मुख्य बॉट: queue पढ़ना, slot जाँचना, discovery बुलाना, affiliate लिंक, publish, Telegram सूचना |
| `auto_discover.py` | **खुद प्रोडक्ट चुनना**: Amazon/Flipkart search पेज parse करना, rank करना, topic चुनना |
| `amazon_to_blogger.py` | रिव्यू बनाना (`process_and_publish`), Amazon प्रोडक्ट पेज scrape, AI कॉल, git push, 429/5xx retry (`get_with_backoff`) |
| `auto_guide.py` | `SLOTS` (7 slot), `TOPICS` (विषय + मौसम), Telegram `notify`, पुराना Buying Guide |
| `build.py` | `data/products.json` से HTML पेज बनाता है (वेबसाइट repo में चलता है) |
| `queue.txt` | हाथ से डाले प्रोडक्ट लिंक (हर लाइन में एक; `विषय \| लिंक` भी चलता है) |
| `tools/probe_stores.py` | निदान: GitHub runner से Amazon/Flipkart/Meesho खुलते हैं या नहीं |
| `.github/workflows/auto-guide.yml` | शेड्यूल्ड ऑटो पोस्ट (+ हाथ से dry-run) |
| `.github/workflows/amazon_to_blogger.yml` | "Add Product Review": आप लिंक देकर हाथ से रिव्यू बनवाएँ (workflow_dispatch / repository_dispatch) |
| `.github/workflows/store-probe.yml` | "Store probe": store reachability की जाँच (कुछ publish नहीं होता) |
| `.github/workflows/static.yml`, `buffer-integration-check.yml` | Pages deploy; syntax जाँच |

---

## 3. Store-wise स्थिति (GitHub runner से, 22 दिसंबर 2026 की जाँच)

| Store | Search पेज | प्रोडक्ट पेज | बॉट क्या करता है |
|---|---|---|---|
| **Amazon India** | ✅ खुलता है (कभी-कभी 503) | ✅ खुलता है | search से ASIN → प्रोडक्ट पेज scrape |
| **Flipkart** | ✅ खुलता है (~39 प्रोडक्ट) | ❌ **HTTP 429** (लगभग हमेशा) | search पेज के कार्ड से नाम/कीमत/फोटो लेता है, प्रोडक्ट पेज नहीं खोलता |
| **Meesho** | ❌ **403 Access Denied** | ❌ | अभी शामिल नहीं (नीचे देखें) |

- **Flipkart queue लिंक** (हाथ से डाला हुआ) का प्रोडक्ट पेज खोलना पड़ता है, इसलिए वह 429 पर फेल हो सकता है।
  Flipkart के लिए बेहतर है कि बॉट को खुद चुनने दें (auto-pick)।
- **Meesho:** GitHub के IP को पूरी साइट पर 403 मिलता है, इसलिए यहाँ से उसका डेटा नहीं मिल सकता। रास्ते: (1) घर के PC/फोन पर
  *GitHub self-hosted runner* (घर का IP), (2) पैसे वाली scraping/proxy सर्विस, (3) Meesho/EarnKaro का आधिकारिक product feed।
  affiliate लिंक के लिए EarnKaro Meesho को सपोर्ट करता है, यानी `affiliate_link()` का non-Amazon रास्ता वहाँ काम करेगा; दिक्कत सिर्फ़
  प्रोडक्ट की जानकारी (नाम/कीमत/फोटो) पाने में है।
- ब्लॉक IP पर निर्भर है और बदलता रहता है। कुछ नया आज़माने से पहले **Store probe** चलाकर देख लें।

---

## 4. Affiliate लिंक कैसे बनते हैं

`auto_product.affiliate_link(url)`:
- **Amazon** (`amazon.in`) → अपना Associates tag: `https://www.amazon.in/dp/<ASIN>?tag=<AMAZON_TAG>`.
  **EarnKaro Amazon लिंक नहीं बदलता** (लॉग में "link badla nahi / jawab alag tha" आता है) — इसलिए यह अलग रखा है।
- **बाकी (Flipkart, Meesho आदि)** → EarnKaro API (`POST https://ekaro-api.affiliaters.in/api/converter/public`,
  Bearer `EARNKARO_API_KEY`, body `{"deal": url, "convert_option": "convert_only"}`)। Flipkart पर जाँचा हुआ: `fktr.in/...` लौटता है।
- कोई भी बदलना फेल हो तो असली लिंक के साथ रिव्यू बनता है और Telegram पर सूचना आती है।

---

## 5. ज़रूरी सेटिंग (Settings → Secrets and variables → Actions)

Secrets: `BGTECH_PAT` (bgtech में push), `EARNKARO_API_KEY`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `GEMINI_API_KEY`,
`GROQ_API_KEY`, `BUFFER_ACCESS_TOKEN`, `TECHGLOW_GH_TOKEN`.
Variables: `AMAZON_TAG` (अभी `techglowind0d-21`), `SITE_BASE_URL`, `TECHGLOW_WORKFLOW`.

---

## 6. टेस्ट कैसे करें (कुछ publish नहीं होता)

- **ऑटो-पिक dry-run:** Actions → *Auto Product Review* → Run workflow → `dry_run` चालू, `store` = auto/amazon/flipkart।
  लॉग में दिखेगा: `Auto-pick (...)`, अगला लिंक, `Page: नाम | कीमत | फोटो`, और affiliate लिंक।
  (`auto_product.py`/`auto_discover.py`/`auto_guide.py`/`amazon_to_blogger.py` या इसी workflow में बदलाव push करने पर भी dry-run अपने-आप चलता है।)
- **Store probe:** Actions → *Store probe (diagnostic)* → Run workflow। हर store के लिए HTTP status, पेज का आकार, मिले प्रोडक्ट गिनकर दिखाता है।
- **असली पोस्ट:** *Auto Product Review* में `dry_run` बंद करके चलाएँ (slot में पहले से पोस्ट हो चुकी हो तो वह slot छोड़ देता है)।
- **हाथ से रिव्यू:** *Add Product Review* में लिंक (space/comma से अलग) दें।

---

## 7. दिक्कत आए तो (लक्षण → कारण → क्या करें)

| लॉग में | मतलब | क्या करें |
|---|---|---|
| `Product page HTTP 429` (Flipkart प्रोडक्ट पेज) | Flipkart ने runner का IP रोका | बॉट को auto-pick करने दें (search पेज से डेटा आता है); queue में Flipkart लिंक कम रखें |
| `Amazon search HTTP 503` / `robot-check` | Amazon ने उस वक्त रोका | अगली बार फिर चलेगा; बॉट उसी run में दूसरे store पर जाता है |
| `Search ... : 0 प्रोडक्ट मिले (parse=0)` + `page diag` | पेज की बनावट बदली या ब्लॉक पेज | `parse_search_results` / `parse_flipkart_results` के selector जाँचें; `tools/probe_stores.py` से नमूना HTML देखें |
| `Auto-pick से भी कोई product नहीं मिला` | दोनों store रुके या सारे प्रोडक्ट इस्तेमाल हो चुके | queue.txt में लिंक डालें; थोड़ी देर बाद फिर |
| `EarnKaro: link badla nahi` | Amazon लिंक पर EarnKaro बेकार है (सामान्य) | कुछ नहीं; Amazon पर अपना tag लगता है |
| `Gemini ... 429 RESOURCE_EXHAUSTED` | free plan की quota | रिव्यू के लिए Groq fallback चलता है; ज़रूरत हो तो नया key/billing |
| `Push fail hua` | bgtech में git push नहीं गया | `BGTECH_PAT` की मियाद/अनुमति जाँचें; वही slot अगली बार दोबारा कोशिश करेगा |

कोई लिंक `MAX_FAILS` (=3) बार फेल हो तो वह हमेशा के लिए छोड़ दिया जाता है (`data/queue_state.json`, वेबसाइट repo में)।

---

## 8. आगे काम करने वाले (इंसान या AI) के लिए नोट्स

- Python 3.12; निर्भरता `requirements.txt`। स्क्रिप्टें **bgtech के folder में** चलती हैं, इसलिए `data/`, `build.py` वही हैं।
- `auto_product.main()` का क्रम: slot जाँच → queue पढ़ना → (खाली हो तो) `auto_discover.discover()` → हर उम्मीदवार पर `bot.process_and_publish(url, extra, affiliate_fn, product=prefetched)`।
- discovery के नतीजे `(topic, url, product_ya_None)` हैं; `product` भरा हो तो प्रोडक्ट पेज दोबारा scrape **नहीं** होता (Flipkart के लिए ज़रूरी)।
- नया store जोड़ना हो: `auto_discover.py` में `parse_<store>_results` + `<store>_search` लिखें, `SEARCHERS` और `STORES` में जोड़ें,
  `auto_product.key_of()` में उसके लिंक की पहचान (ASIN/pid जैसी) जोड़ें, फिर पहले Store probe से देखें कि runner से खुलता है।
- **Gemini की Google Search grounding free plan में 429 (quota 0) देती है**, इसलिए Gemini से प्रोडक्ट ढूँढवाने का रास्ता छोड़ा गया है।
- Slot बदलने हों तो `auto_guide.SLOTS` और cron (`auto-guide.yml`, UTC में) दोनों साथ बदलें।
- `main` पर कोई भी push लगभग हर कोड फ़ाइल के लिए dry-run चला देता है (`auto-guide.yml` का `push` trigger); असली publish तभी होगा जब `dry_run` बंद हो या schedule चले।
- नियम: secrets कभी log/commit में न छापें।

## 9. बदलाव का इतिहास (संक्षेप)

- 21 दिसंबर 2026: 429/5xx पर retry+backoff; queue खाली होने पर खुद प्रोडक्ट चुनना (Amazon); Amazon पर अपना Associates tag।
- 22 दिसंबर 2026: Flipkart की auto-pick (search पेज से डेटा); दिन में 7 slot; Amazon/Flipkart बारी-बारी; Store probe; यह README।
  Meesho: GitHub से 403, इसलिए बाकी।
