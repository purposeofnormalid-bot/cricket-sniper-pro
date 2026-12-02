import os

# GitHub Secrets থেকে অটোমেটিক লোড হবে
RAPIDAPI_KEY = os.getenv("RAPIDAPI_KEY", "").strip()
ODDS_API_KEY = os.getenv("ODDS_API_KEY", "").strip()
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()

# তোর ৩টি RapidAPI Host
CRICBUZZ_HOST = "cricbuzz-cricket.p.rapidapi.com"
CRICLINE_HOST = "cricket-live-line-advance.p.rapidapi.com"
LIVESCORE_HOST = "livescore6.p.rapidapi.com"

# Gemini Dual-Model Setup (আগে Pro দিয়ে ডিপ অ্যানালাইসিস, লিমিট শেষ হলে Flash ব্যাকআপ)
GEMINI_PRIMARY_MODEL = "gemini-2.5-pro"
GEMINI_FALLBACK_MODEL = "gemini-2.5-flash"

# টাইমজোন ও ডেইলি শিডিউল উইন্ডো (BDT = UTC+6)
LOCAL_TZ = "Asia/Dhaka"
MIDNIGHT_WINDOW_START_MIN = 0   # রাত ১২:০০ AM BDT
MIDNIGHT_WINDOW_END_MIN = 15    # রাত ১২:১৫ AM BDT (GitHub ক্রন সামান্য লেট করলেও যেন মিস না হয়)

# Men's vs Women's আলাদা টস ও প্রি-টস টাইমিং (মিনিটে)
PRE_TOSS_LEAD_MINS = 20         # টসের ঠিক ২০ মিনিট আগে Pre-Toss Blueprint যাবে
MENS_TOSS_BEFORE_START = 30     # Men's টস: ম্যাচ শুরুর ৩০ মিনিট আগে (Pre-Toss = T-50m)
WOMENS_TOSS_BEFORE_START = 45   # Women's / WBBL টস: ম্যাচ শুরুর ৪৫ মিনিট আগে (Pre-Toss = T-65m)

# 3-Gate Sniper Thresholds
MIN_MODEL_PROB = 62.0           # স্নাইপার ফায়ার হতে ন্যূনতম ৬২% উইন চান্স লাগবে
MIN_VALUE_EDGE = 4.5            # মার্কেট অডসের চেয়ে অন্তত +৪.৫% এজ থাকতে হবে
SESSION_PROB_CAP = 78.0         # পাওয়ারপ্লে/সেশন কনফিডেন্স সর্বোচ্চ ৭৮%-এ লক
STATE_FILE = "state.json"
