import os

# GitHub Secrets থেকে অটোমেটিক লোড হবে
RAPIDAPI_KEY = os.getenv("RAPIDAPI_KEY", "").strip()
CRICAPI_KEY = os.getenv("CRICAPI_KEY", "").strip()
CRICAPI_KEY_2 = os.getenv("CRICAPI_KEY_2", "").strip()
CRICAPI_KEY_3 = os.getenv("CRICAPI_KEY_3", "").strip()

# অটো-রোটেশন পুল (যে কয়টি কী সেট করা আছে সেগুলোই সিরিয়াল অনুযায়ী ঘুরবে)
CRICAPI_KEYS = list(dict.fromkeys(k for k in [CRICAPI_KEY, CRICAPI_KEY_2, CRICAPI_KEY_3] if k))

ODDS_API_KEY = os.getenv("ODDS_API_KEY", "").strip()
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()

# Active RapidAPI Host
CRICBUZZ_HOST = "cricbuzz-cricket.p.rapidapi.com"

# Gemini 3.0 মডেল সেটআপ
GEMINI_PRIMARY_MODEL = "gemini-3.0-flash"
GEMINI_FALLBACK_MODEL = "gemini-2.5-flash"

# টাইমজোন (BDT = UTC+6)
LOCAL_TZ = "Asia/Dhaka"

# Men's vs Women's টস ও প্রি-টস টাইমিং (মিনিটে)
PRE_TOSS_LEAD_MINS = 20
MENS_TOSS_BEFORE_START = 30
WOMENS_TOSS_BEFORE_START = 45

# ছোট Associate ম্যাচ বন্ধ রাখা হলো; চাইলে True করা যাবে
INCLUDE_ASSOCIATE_INTL = False

# মেজর ফ্র্যাঞ্চাইজি লিগ Whitelist
MAJOR_LEAGUE_KEYWORDS = [
    "indian premier league", "ipl",
    "women's premier league", "womens premier league", "wpl",
    "big bash", "bbl", "wbbl",
    "bangladesh premier league", "bpl",
    "pakistan super league", "psl",
    "caribbean premier league", "cpl",
    "sa20",
    "international league t20", "ilt20",
    "the hundred", "hundred men", "hundred women",
    "major league cricket", "mlc",
    "lanka premier league", "lpl",
    "super smash"
]

# মেজর ফ্র্যাঞ্চাইজি টিম লিস্ট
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
    "jaffna kings", "colombo strikers", "galle marvels", "kandy", "dambulla",
    "oval invincibles", "trent rockets", "southern brave", "london spirit",
    "manchester originals", "northern superchargers", "birmingham phoenix", "welsh fire"
]

# লোকাল / ডোমেস্টিক / U19 / ক্লাব / T10 ব্লক লিস্ট
BLOCKED_KEYWORDS = [
    "syed mushtaq", "softball", "ranji", "vijay hazare", "deodhar",
    "duleep", "irani", "sheffield", "county", "csa 4-day", "quaid-e-azam",
    "u19", "under 19", "under-19", "warm-up", "practice",
    "ecs ", "t10", "club ", "district", "academy", "premier division"
]

# 3-Gate Sniper Thresholds
MIN_MODEL_PROB = 62.0
MIN_VALUE_EDGE = 4.5
SESSION_PROB_CAP = 78.0
STATE_FILE = "state.json"