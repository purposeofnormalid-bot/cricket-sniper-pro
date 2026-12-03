import os

# GitHub Secrets থেকে অটোমেটিক লোড হবে
RAPIDAPI_KEY = os.getenv("RAPIDAPI_KEY", "").strip()
CRICAPI_KEY = os.getenv("CRICAPI_KEY", "").strip()
ODDS_API_KEY = os.getenv("ODDS_API_KEY", "").strip()
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()

# RapidAPI Hosts
CRICBUZZ_HOST = "cricbuzz-cricket.p.rapidapi.com"
CRICLINE_HOST = "cricket-live-line-advance.p.rapidapi.com"
LIVESCORE_HOST = "livescore6.p.rapidapi.com"

# Gemini Dual-Model Setup
GEMINI_PRIMARY_MODEL = "gemini-2.5-pro"
GEMINI_FALLBACK_MODEL = "gemini-2.5-flash"

# টাইমজোন ও ডেইলি শিডিউল উইন্ডো (BDT = UTC+6)
LOCAL_TZ = "Asia/Dhaka"

# Men's vs Women's আলাদা টস ও প্রি-টস টাইমিং (মিনিটে)
PRE_TOSS_LEAD_MINS = 20         # টসের ঠিক ২০ মিনিট আগে Pre-Toss Gameplan যাবে
MENS_TOSS_BEFORE_START = 30     # Men's টস: ম্যাচ শুরুর ৩০ মিনিট আগে (Pre-Toss = T-50m)
WOMENS_TOSS_BEFORE_START = 45   # Women's / WBBL টস: ম্যাচ শুরুর ৪৫ মিনিট আগে (Pre-Toss = T-65m)

# ছোট Associate International (যেমন: Italy vs Nepal, Namibia vs Uganda) চালু/বন্ধ করার সুইচ
INCLUDE_ASSOCIATE_INTL = False

# শুধুমাত্র মেজর ফ্র্যাঞ্চাইজি লিগ Whitelist
MAJOR_LEAGUE_KEYWORDS = [
    "indian premier league", "ipl",
    "women's premier league", "womens premier league", "wpl",
    "big bash", "bbl", "wbbl",
    "bangladesh premier league", "bpl",
    "pakistan super league", "psl",
    "caribbean premier league", "cpl",
    "sa20",
    "international league t20", "ilt20",
    "the hundred",
    "major league cricket", "mlc",
    "lanka premier league", "lpl",
    "super smash"
]

# CricAPI-তে সিরিজের নাম না থাকলে টিমের নাম দেখে মেজর ফ্র্যাঞ্চাইজি চেনার লিস্ট
MAJOR_FRANCHISE_TEAMS = [
    "knight riders", "gulf giants", "desert vipers", "sharjah warriorz",
    "sharjah warriors", "mi emirates", "dubai capitals",
    "scorchers", "brisbane heat", "sixers", "thunder", "melbourne stars",
    "renegades", "strikers", "hurricanes",
    "super kings", "mumbai indians", "royal challengers", "sunrisers",
    "delhi capitals", "rajasthan royals", "gujarat titans", "lucknow super giants",
    "punjab kings", "up warriorz",
    "lahore qalandars", "karachi kings", "peshawar zalmi", "quetta gladiators",
    "multan sultans", "islamabad united",
    "trinbago", "guyana amazon", "barbados royals", "st kitts", "saint lucia", "antigua",
    "fortune barishal", "comilla", "rangpur riders", "sylhet", "dhaka", "khulna", "chittagong", "durbar",
    "paarl royals", "pretoria capitals", "durban's super giants", "joburg super kings", "mi cape town",
    "jaffna kings", "colombo strikers", "galle marvels", "kandy", "dambulla"
]

# শুধুমাত্র লোকাল / ডোমেস্টিক / U19 / ক্লাব / T10 ব্লক লিস্ট (International, Associate ও A-Tours চালু থাকবে)
BLOCKED_KEYWORDS = [
    "syed mushtaq", "softball", "ranji", "vijay hazare", "deodhar",
    "duleep", "irani", "sheffield", "county", "csa 4-day", "quaid-e-azam",
    "u19", "under 19", "under-19", "warm-up", "practice",
    "ecs ", "t10", "club ", "district", "academy", "premier division"
]

# 3-Gate Sniper Thresholds
MIN_MODEL_PROB = 62.0           # স্নাইপার ফায়ার হতে ন্যূনতম ৬২% উইন চান্স লাগবে
MIN_VALUE_EDGE = 4.5            # মার্কেট অডসের চেয়ে অন্তত +৪.৫% এজ থাকতে হবে
SESSION_PROB_CAP = 78.0         # পাওয়ারপ্লে/সেশন কনফিডেন্স সর্বোচ্চ ৭৮%-এ লক
STATE_FILE = "state.json"