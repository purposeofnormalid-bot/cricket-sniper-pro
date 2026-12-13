import os

# RapidAPI Pool 1–8 (Cricbuzz + Matchstat 18-Bookmaker Odds)
RAPIDAPI_KEYS = list(dict.fromkeys(
    os.getenv(k, "").strip()
    for k in [
        "RAPIDAPI_KEY", "RAPIDAPI_KEY_2", "RAPIDAPI_KEY_3", "RAPIDAPI_KEY_4",
        "RAPIDAPI_KEY_5", "RAPIDAPI_KEY_6", "RAPIDAPI_KEY_7", "RAPIDAPI_KEY_8"
    ]
    if os.getenv(k, "").strip()
))

# RapidAPI Pool 9–10 (Best Cricbuzz Scraper - 1000/mo each)
SCRAPER_RAPIDAPI_KEYS = list(dict.fromkeys(
    os.getenv(k, "").strip()
    for k in ["RAPIDAPI_KEY_9", "RAPIDAPI_KEY_10"]
    if os.getenv(k, "").strip()
))

# CricAPI Auto-Rotation Pool
CRICAPI_KEYS = list(dict.fromkeys(
    os.getenv(k, "").strip()
    for k in [
        "CRICAPI_KEY", "CRICAPI_KEY_2", "CRICAPI_KEY_3",
        "CRICAPI_KEY_4", "CRICAPI_KEY_5", "CRICAPI_KEY_6"
    ]
    if os.getenv(k, "").strip()
))

# The Odds API Auto-Rotation Pool
ODDS_API_KEYS = list(dict.fromkeys(
    os.getenv(k, "").strip()
    for k in ["ODDS_API_KEY", "ODDS_API_KEY_2", "ODDS_API_KEY_3"]
    if os.getenv(k, "").strip()
))

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()

# Active RapidAPI Hosts
CRICBUZZ_HOST = "cricbuzz-cricket.p.rapidapi.com"
BEST_CRICBUZZ_HOST = "best-cricbuzz-scraper-free-1000-calls.p.rapidapi.com"
MATCHSTAT_HOST = "cricket-api-data-live-scores-stats-odds-predictions.p.rapidapi.com"

# Gemini Model Config
GEMINI_PRIMARY_MODEL = "gemini-3.0-flash"
GEMINI_FALLBACK_MODEL = "gemini-2.5-flash"

# Timezone (BDT = UTC+6)
LOCAL_TZ = "Asia/Dhaka"

# Men's vs Women's Toss & Pre-Toss Lead Times (minutes)
PRE_TOSS_LEAD_MINS = 20
MENS_TOSS_BEFORE_START = 30
WOMENS_TOSS_BEFORE_START = 45
BBL_TOSS_BEFORE_START = 45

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

# Exact Full Franchise Names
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

# Blocked Local / Domestic / Club / T10 / A-Team / Postponed Keywords
BLOCKED_KEYWORDS = [
    "syed mushtaq", "softball", "ranji", "vijay hazare", "deodhar",
    "duleep", "irani", "sheffield", "county", "csa 4-day", "quaid-e-azam",
    "super 90", "super90", "pro50", "gelephu", "ncl ",
    "u19", "under 19", "under-19", "warm-up", "practice",
    "ecs ", "t10", "club ", "district", "academy", "premier division",
    "postponed", "cancelled", "canceled",
    "india a", "england lions", "england a", "south africa a",
    "australia a", "new zealand a", "pakistan a", "pakistan shaheens",
    "bangladesh a", "west indies a", "sri lanka a", "emerging"
]

# 3-Gate Sniper Thresholds
MIN_MODEL_PROB = 62.0
MIN_VALUE_EDGE = 4.5
SESSION_PROB_CAP = 78.0
STATE_FILE = "state.json"

# Manual exact BDT time override
MANUAL_TIME_OVERRIDES = {
    "perth scorchers": "2026-12-05 14:20",
}