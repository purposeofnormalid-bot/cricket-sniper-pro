import os

# RapidAPI (Cricbuzz) Auto-Rotation Pool
RAPIDAPI_KEY = os.getenv("RAPIDAPI_KEY", "").strip()
RAPIDAPI_KEY_2 = os.getenv("RAPIDAPI_KEY_2", "").strip()
RAPIDAPI_KEY_3 = os.getenv("RAPIDAPI_KEY_3", "").strip()
RAPIDAPI_KEYS = list(dict.fromkeys(k for k in [RAPIDAPI_KEY, RAPIDAPI_KEY_2, RAPIDAPI_KEY_3] if k))

# CricAPI Auto-Rotation Pool (3 active + 3 future slots ready)
CRICAPI_KEY = os.getenv("CRICAPI_KEY", "").strip()
CRICAPI_KEY_2 = os.getenv("CRICAPI_KEY_2", "").strip()
CRICAPI_KEY_3 = os.getenv("CRICAPI_KEY_3", "").strip()
CRICAPI_KEY_4 = os.getenv("CRICAPI_KEY_4", "").strip()
CRICAPI_KEY_5 = os.getenv("CRICAPI_KEY_5", "").strip()
CRICAPI_KEY_6 = os.getenv("CRICAPI_KEY_6", "").strip()
CRICAPI_KEYS = list(dict.fromkeys(
    k for k in [
        CRICAPI_KEY, CRICAPI_KEY_2, CRICAPI_KEY_3,
        CRICAPI_KEY_4, CRICAPI_KEY_5, CRICAPI_KEY_6
    ] if k
))

# The Odds API Auto-Rotation Pool
ODDS_API_KEY = os.getenv("ODDS_API_KEY", "").strip()
ODDS_API_KEY_2 = os.getenv("ODDS_API_KEY_2", "").strip()
ODDS_API_KEY_3 = os.getenv("ODDS_API_KEY_3", "").strip()
ODDS_API_KEYS = list(dict.fromkeys(k for k in [ODDS_API_KEY, ODDS_API_KEY_2, ODDS_API_KEY_3] if k))

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()

# Active RapidAPI Host
CRICBUZZ_HOST = "cricbuzz-cricket.p.rapidapi.com"

# Gemini Model Config
GEMINI_PRIMARY_MODEL = "gemini-3.0-flash"
GEMINI_FALLBACK_MODEL = "gemini-2.5-flash"

# Timezone (BDT = UTC+6)
LOCAL_TZ = "Asia/Dhaka"

# Men's vs Women's Toss & Pre-Toss Lead Times (minutes)
PRE_TOSS_LEAD_MINS = 20
MENS_TOSS_BEFORE_START = 30
WOMENS_TOSS_BEFORE_START = 45

# Associate Internationals Disabled by Default
INCLUDE_ASSOCIATE_INTL = False

# Major Franchise League Whitelist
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

# Exact Full Franchise Names (no single generic words like 'thunder' or 'titans')
MAJOR_FRANCHISE_TEAMS = [
    "kolkata knight riders", "abu dhabi knight riders", "trinbago knight riders",
    "gulf giants", "desert vipers", "sharjah warriorz", "sharjah warriors",
    "mi emirates", "dubai capitals",
    "perth scorchers", "brisbane heat", "sydney sixers", "sydney thunder",
    "melbourne stars", "melbourne renegades", "adelaide strikers", "hobart hurricanes",
    "chennai super kings", "mumbai indians", "royal challengers", "sunrisers hyderabad",
    "delhi capitals", "rajasthan royals", "gujarat titans", "lucknow super giants",
    "punjab kings", "up warriorz", "gujarat giants",
    "lahore qalandars", "karachi kings", "peshawar zalmi", "quetta gladiators",
    "multan sultans", "islamabad united",
    "guyana amazon warriors", "barbados royals", "st kitts and nevis patriots",
    "saint lucia kings", "antigua & barbuda falcons",
    "fortune barishal", "comilla victorians", "rangpur riders", "sylhet strikers",
    "dhaka capitals", "khulna tigers", "chittagong kings", "durbar rajshahi",
    "paarl royals", "pretoria capitals", "durban's super giants", "joburg super kings",
    "mi cape town", "sunrisers eastern cape",
    "jaffna kings", "colombo strikers", "galle marvels", "kandy falcons", "dambulla sixers",
    "oval invincibles", "trent rockets", "southern brave", "london spirit",
    "manchester originals", "northern superchargers", "birmingham phoenix", "welsh fire"
]

# Blocked Local / Domestic / Club / T10 / 90-Ball Keywords
BLOCKED_KEYWORDS = [
    "syed mushtaq", "softball", "ranji", "vijay hazare", "deodhar",
    "duleep", "irani", "sheffield", "county", "csa 4-day", "quaid-e-azam",
    "super 90", "super90", "pro50", "gelephu", "ncl ",
    "u19", "under 19", "under-19", "warm-up", "practice",
    "ecs ", "t10", "club ", "district", "academy", "premier division"
]

# 3-Gate Sniper Thresholds
MIN_MODEL_PROB = 62.0
MIN_VALUE_EDGE = 4.5
SESSION_PROB_CAP = 78.0
STATE_FILE = "state.json"

# Manual exact BDT time override when CricAPI gives 00:00 UTC (06:00 AM BDT) placeholder
MANUAL_TIME_OVERRIDES = {
    "perth scorchers": "2026-12-05 14:20",
}