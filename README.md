# amazon_to_blogger

## queue.txt वाला ऑटो सिस्टम
1. `queue.txt` में Amazon/Flipkart प्रोडक्ट के लिंक डालिए (हर लाइन में एक)। चाहें तो `heater | लिंक` लिख सकते हैं।
2. Workflow **queue.txt se product review** हर slot (सुबह/शाम) में अगला नया लिंक लेकर रिव्यू बनाता है।
3. Buy लिंक EarnKaro API से बदल जाता है। बदलना फेल हो तो असली लिंक के साथ रिव्यू बनता है और Telegram पर सूचना आती है।
4. **queue खाली हो तो बॉट खुद प्रोडक्ट चुनता है** (`auto_discover.py`): मौसम/Google Trends के हिसाब से विषय चुनकर Amazon India search से अच्छी rating व ज़्यादा reviews वाला नया प्रोडक्ट लेता है, फिर वही रिव्यू + EarnKaro लिंक + publish। Telegram पर बताता है कि कौन सा प्रोडक्ट चुना।
5. Amazon/Flipkart का 429 (block) आए तो स्क्रैपर 5s/15s रुककर, अलग User-Agent से 3 बार कोशिश करता है। कोई लिंक 3 बार फेल हो तभी हमेशा के लिए छूटता है।
6. auto-pick भी न चले (Amazon ने रोका) तो उस slot में पोस्ट नहीं बनती, बस Telegram पर सूचना आती है।

## ज़रूरी सेटिंग (Settings → Secrets and variables → Actions)
- Secret `EARNKARO_API_KEY` — EarnKaro Developer API key
- Secret `BGTECH_PAT`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `GEMINI_API_KEY`, `GROQ_API_KEY`, `BUFFER_ACCESS_TOKEN`, `TECHGLOW_GH_TOKEN`
- Variable `AMAZON_TAG` (Buying Guide के लिए), `SITE_BASE_URL`, `TECHGLOW_WORKFLOW`

## टेस्ट
Actions → workflow → Run workflow → `dry_run` चालू। लॉग में अगला लिंक, पेज का नाम/कीमत और EarnKaro लिंक दिखेगा; कुछ publish नहीं होगा।
