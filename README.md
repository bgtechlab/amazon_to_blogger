# amazon_to_blogger

## queue.txt वाला ऑटो सिस्टम
1. `queue.txt` में Amazon/Flipkart प्रोडक्ट के लिंक डालिए (हर लाइन में एक)। चाहें तो `heater | लिंक` लिख सकते हैं।
2. Workflow **queue.txt se product review** हर slot (सुबह/शाम) में अगला नया लिंक लेकर रिव्यू बनाता है।
3. Buy लिंक EarnKaro API से बदल जाता है। बदलना फेल हो तो असली लिंक के साथ रिव्यू बनता है और Telegram पर सूचना आती है।
4. लिंक न चले (2 बार फेल) या queue खाली हो तो उस slot में कोई पोस्ट नहीं बनती, बस Telegram पर सूचना आती है। (Buying Guide बंद है।)

## ज़रूरी सेटिंग (Settings → Secrets and variables → Actions)
- Secret `EARNKARO_API_KEY` — EarnKaro Developer API key
- Secret `BGTECH_PAT`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `GEMINI_API_KEY`, `GROQ_API_KEY`, `BUFFER_ACCESS_TOKEN`, `TECHGLOW_GH_TOKEN`
- Variable `AMAZON_TAG` (Buying Guide के लिए), `SITE_BASE_URL`, `TECHGLOW_WORKFLOW`

## टेस्ट
Actions → workflow → Run workflow → `dry_run` चालू। लॉग में अगला लिंक, पेज का नाम/कीमत और EarnKaro लिंक दिखेगा; कुछ publish नहीं होगा।
