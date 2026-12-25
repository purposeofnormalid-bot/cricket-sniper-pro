import json
import re
import time
from datetime import datetime, timedelta, timezone
import pytz
import requests
from config import (
    RAPIDAPI_KEYS, SCRAPER_RAPIDAPI_KEYS, ODDS_API_KEYS,
    CRICBUZZ_HOST, BEST_CRICBUZZ_HOST, MATCHSTAT_HOST, LOCAL_TZ,
    MENS_TOSS_BEFORE_START, WOMENS_TOSS_BEFORE_START, BBL_TOSS_BEFORE_START,
    PRE_TOSS_LEAD_MINS, INCLUDE_ASSOCIATE_INTL,
    MAJOR_LEAGUE_KEYWORDS, MAJOR_FRANCHISE_TEAMS, BLOCKED_KEYWORDS,
    MANUAL_TIME_OVERRIDES
)

BDT = pytz.timezone(LOCAL_TZ)
ENABLE_CRICAPI = False

_ESPN_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Referer": "https://www.espncricinfo.com/",
    "Origin": "https://www.espncricinfo.com"
}

_ACTIVE_RAPID_IDX = {}
_EXHAUSTED_RAPID_KEYS = {}  # host -> set(keys)
_RAPID_POOL_LOGGED = set()
_ACTIVE_ODDS_IDX = 0
_EXHAUSTED_ODDS_KEYS = set()

_ODDS_RUN_CACHE = {"loaded": False, "events": []}
_MATCHSTAT_EVENTS_CACHE = {"loaded": False, "events": []}
_ESPN_FEED_CACHE = {"loaded": False, "items": [], "ok": False}
_CB_LOOKUP_CACHE = {"loaded": False, "items": []}
_GEO_CACHE = {}

CORE_INTL_TEAMS = {
    "india", "australia", "england", "south africa", "new zealand",
    "pakistan", "bangladesh", "sri lanka", "west indies", "afghanistan",
    "ireland", "zimbabwe"
}

EXTRA_MAJOR_LEAGUES = {
    "international league t20", "ilt20", "sa20", "ipl", "wpl", "bbl",
    "wbbl", "psl", "bpl", "cpl", "the hundred", "major league cricket", "mlc",
    "big bash league", "big bash"
}

EXTRA_FRANCHISE_TEAMS = {
    "sharjah warriorz", "sharjah warriors", "mi emirates", "dubai capitals",
    "gulf giants", "abu dhabi knight riders", "desert vipers",
    "melbourne stars", "melbourne renegades", "sydney sixers", "sydney thunder",
    "brisbane heat", "adelaide strikers", "hobart hurricanes", "perth scorchers"
}

_AU_BOOKMAKER_PREF = (
    "sportsbet", "tab", "ladbrokes_au", "ladbrokes", "betfair_ex_au",
    "neds", "pointsbetau", "unibet", "betr_au"
)

_CLOSED_ROOF_KEYWORDS = (
    "marvel stadium", "docklands", "etihad stadium"
)

_BBL_VENUE_HOME_MAP = [
    (("marvel", "docklands", "geelong", "gmhba"), "melbourne renegades"),
    (("mcg", "melbourne cricket ground"), "melbourne stars"),
    (("scg", "sydney cricket ground", "coffs harbour", "north sydney"), "sydney sixers"),
    (("showground", "engie", "manuka", "canberra", "lavington"), "sydney thunder"),
    (("gabba", "carrara", "gold coast", "heritage bank", "people first"), "brisbane heat"),
    (("adelaide oval", "karen rolton"), "adelaide strikers"),
    (("bellerive", "ninja stadium", "blundstone", "hobart", "launceston", "utas"), "hobart hurricanes"),
    (("optus", "perth stadium", "waca"), "perth scorchers"),
]

_VENUE_TZ_RULES = [
    (("perth", "optus", "waca"), "Australia/Perth"),
    (("adelaide", "karen rolton"), "Australia/Adelaide"),
    (("brisbane", "gabba", "gold coast", "carrara", "cairns", "townsville"), "Australia/Brisbane"),
    (("sydney", "scg", "melbourne", "mcg", "marvel", "docklands", "hobart", "bellerive", "ninja stadium", "canberra", "manuka", "geelong", "launceston", "coffs", "albury"), "Australia/Sydney"),
    (("auckland", "wellington", "christchurch", "hamilton", "mount maunganui", "tauranga", "dunedin", "napier", "nelson", "queenstown", "new zealand"), "Pacific/Auckland"),
    (("dubai", "abu dhabi", "sharjah", "uae"), "Asia/Dubai"),
    (("johannesburg", "cape town", "paarl", "centurion", "pretoria", "durban", "gqeberha", "port elizabeth", "bloemfontein", "mangaung", "kimberley", "benoni", "potchefstroom", "east london", "south africa"), "Africa/Johannesburg"),
    (("dhaka", "chittagong", "chattogram", "sylhet", "mirpur", "khulna", "bangladesh"), "Asia/Dhaka"),
    (("kirtipur", "kathmandu", "pokhara", "nepal"), "Asia/Kathmandu"),
    (("colombo", "dambulla", "kandy", "pallekele", "galle", "hambantota", "sri lanka"), "Asia/Colombo"),
    (("lahore", "karachi", "rawalpindi", "multan", "islamabad", "pakistan"), "Asia/Karachi"),
    (("mumbai", "wankhede", "bengaluru", "bangalore", "ahmedabad", "delhi", "kolkata", "chennai", "hyderabad", "pune", "rajkot", "cuttack", "visakhapatnam", "vizag", "jaipur", "mohali", "lucknow", "nagpur", "indore", "guwahati", "dharamsala", "thiruvananthapuram", "india"), "Asia/Kolkata"),
    (("london", "lord's", "oval", "manchester", "birmingham", "edgbaston", "leeds", "headingley", "nottingham", "trent bridge", "southampton", "bristol", "cardiff", "england"), "Europe/London"),
    (("barbados", "bridgetown", "trinidad", "port of spain", "antigua", "st lucia", "dominica", "roseau", "guyana", "st vincent", "grenada", "st kitts", "west indies"), "America/Barbados"),
    (("jamaica", "kingston"), "America/Jamaica"),
    (("harare", "bulawayo", "zimbabwe"), "Africa/Harare"),
    (("dublin", "belfast", "ireland"), "Europe/Dublin"),
]

_FALLBACK_CITY_COORDS = {
    "nelson": (-41.3204, 173.2266), "saxton": (-41.3204, 173.2266),
    "bloemfontein": (-29.1173, 26.2089), "mangaung": (-29.1173, 26.2089),
    "potchefstroom": (-26.6967, 27.1008), "jb marks": (-26.6967, 27.1008),
    "kimberley": (-28.7383, 24.7567), "east london": (-33.0056, 27.9089),
    "buffalo park": (-33.0056, 27.9089), "benoni": (-26.1885, 28.3208),
    "paarl": (-33.7342, 18.9722), "gqeberha": (-33.9665, 25.6104),
    "port elizabeth": (-33.9665, 25.6104), "cape town": (-33.9707, 18.4685),
    "johannesburg": (-26.1318, 28.0575), "centurion": (-25.8603, 28.1956),
    "durban": (-29.8500, 31.0281), "pretoria": (-25.7479, 28.2293),
    "auckland": (-36.8749, 174.7448), "wellington": (-41.3002, 174.7803),
    "christchurch": (-43.5295, 172.6203), "hamilton": (-37.7867, 175.2747),
    "mount maunganui": (-37.6536, 176.1856), "tauranga": (-37.6878, 176.1651),
    "dunedin": (-45.8693, 170.5177), "napier": (-39.5019, 176.9125),
    "queenstown": (-45.0241, 168.7420), "kirtipur": (27.6789, 85.2869),
    "dominica": (15.3017, -61.3845), "roseau": (15.3017, -61.3845),
    "sharjah": (25.3312, 55.4209), "dubai": (25.0468, 55.2189),
    "abu dhabi": (24.3964, 54.5408),
    "marvel": (-37.8165, 144.9475), "docklands": (-37.8165, 144.9475),
    "geelong": (-38.1580, 144.3547), "launceston": (-41.4259, 147.1389),
    "coffs harbour": (-30.3198, 153.0954), "carrara": (-28.0063, 153.3670),
}


def get_sync_cycle_window(now_bdt: datetime = None) -> tuple[str, int, int]:
    """সকাল ৬:১০ AM BDT থেকে পরদিন সকাল ৮:১০ AM BDT পর্যন্ত ২৬-ঘণ্টার রোলিং সাইকেল।"""
    if now_bdt is None:
        now_bdt = datetime.now(BDT)
    base_day = now_bdt.date()
    if (now_bdt.hour < 6) or (now_bdt.hour == 6 and now_bdt.minute < 10):
        base_day = base_day - timedelta(days=1)
    cycle_start_dt = BDT.localize(datetime(base_day.year, base_day.month, base_day.day, 6, 10, 0))
    cycle_start_ts = int(cycle_start_dt.timestamp())
    cycle_end_ts = cycle_start_ts + (26 * 3600)
    return base_day.strftime("%Y-%m-%d"), cycle_start_ts, cycle_end_ts


def load_venues():
    try:
        with open("venues.json", "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {
            "_default": {
                "name": "Venue TBA",
                "men_par": 168, "women_par": 144,
                "men_chase": 54, "women_chase": 51,
                "pitch": "Balanced Surface",
                "lat": 23.8069, "lon": 90.3636
            }
        }


VENUES_DB = load_venues()


def detect_roof_status(venue_name: str) -> str:
    v_low = (venue_name or "").lower()
    if any(k in v_low for k in _CLOSED_ROOF_KEYWORDS):
        return "CLOSED"
    return "OPEN"


def detect_league_bucket(series: str, desc: str, t1_full: str, t2_full: str, womens: bool) -> tuple[str, bool, bool]:
    """রিটার্ন করে: (bucket_name, is_league, is_mens_bbl)"""
    blob = f"{series} {desc} {t1_full} {t2_full}".lower()
    if any(k in blob for k in ("wbbl", "women's big bash", "womens big bash")) or (womens and any(k in blob for k in ("big bash", "bbl"))):
        return "WBBL", True, False
    if any(k in blob for k in ("big bash", "bbl")) or any(
        ft in blob for ft in ("melbourne stars", "melbourne renegades", "sydney sixers", "sydney thunder", "brisbane heat", "adelaide strikers", "hobart hurricanes", "perth scorchers")
    ):
        return ("WBBL", True, False) if womens else ("BBL", True, True)
    if any(k in blob for k in ("international league t20", "ilt20")) or any(
        ft in blob for ft in ("mi emirates", "dubai capitals", "gulf giants", "desert vipers", "sharjah warrior", "abu dhabi knight")
    ):
        return "ILT20", True, False
    if re.search(r"\bsa20\b", blob):
        return "SA20", True, False
    if re.search(r"\bbpl\b", blob) or "bangladesh premier league" in blob:
        return "BPL", True, False
    if re.search(r"\bwpl\b", blob) or "women's premier league" in blob:
        return "WPL", True, False
    if re.search(r"\bipl\b", blob) or "indian premier league" in blob:
        return "IPL", True, False
    if re.search(r"\bpsl\b", blob) or "pakistan super league" in blob:
        return "PSL", True, False
    if re.search(r"\bcpl\b", blob) or "caribbean premier league" in blob:
        return "CPL", True, False
    if "hundred" in blob:
        return "HUNDRED", True, False
    if re.search(r"\bmlc\b", blob) or "major league cricket" in blob:
        return "MLC", True, False
    if any(k in blob for k in ("league", "lpl", "super smash", "smash")):
        return "OTHER_LEAGUE", True, False
    return "INTL", False, False


def detect_true_home_team(venue_name: str, t1: str, t2: str, t1_full: str, t2_full: str, league_bucket: str) -> str:
    """BBL ভেন্যু-টু-হোমটিম ম্যাপিং দিয়ে আসল হোম টিম (Flipper) শনাক্ত করে; না মিললে t1 রিটার্ন করে।"""
    v_low = (venue_name or "").lower()
    if league_bucket in ("BBL", "WBBL"):
        for kws, home_franchise in _BBL_VENUE_HOME_MAP:
            if any(k in v_low for k in kws):
                if home_franchise in (t1_full or "").lower():
                    return t1
                if home_franchise in (t2_full or "").lower():
                    return t2
    return t1


def compute_local_stadium_time(ts: int, venue_name: str, lat: float, lon: float, fmt: str = "T20") -> dict:
    """স্টেডিয়ামের আসল লোকাল টাইম (DST-সহ) ও ডে/ডি-এন/নাইট স্লট বের করে।"""
    v_low = (venue_name or "").lower()
    tz_obj = None
    tz_label = "LOCAL"
    for kws, tz_name in _VENUE_TZ_RULES:
        if any(k in v_low for k in kws):
            try:
                tz_obj = pytz.timezone(tz_name)
                break
            except Exception:
                pass

    if tz_obj is not None:
        dt_loc = datetime.fromtimestamp(ts, tz=timezone.utc).astimezone(tz_obj)
        tz_label = dt_loc.tzname() or "LOCAL"
    else:
        offset_hrs = round(float(lon or 0.0) / 15.0)
        tz_fixed = timezone(timedelta(hours=offset_hrs))
        dt_loc = datetime.fromtimestamp(ts, tz=timezone.utc).astimezone(tz_fixed)
        tz_label = f"UTC{offset_hrs:+d}"

    local_hour = round(dt_loc.hour + (dt_loc.minute / 60.0), 2)
    if (fmt in ("T20", "HUNDRED", "TEST") and local_hour < 16.0) or (fmt == "ODI" and local_hour < 12.0):
        slot = "DAY"
    elif fmt == "ODI":
        slot = "D/N_ODI"
    else:
        slot = "NIGHT_T20"

    return {
        "local_hm": dt_loc.strftime("%I:%M %p"),
        "local_24": dt_loc.strftime("%H:%M"),
        "local_hour": local_hour,
        "local_tz": tz_label,
        "local_slot": slot
    }


def _geocode_venue_coords(clean_v: str) -> tuple[float, float] | None:
    v_low = clean_v.lower()
    if v_low in _GEO_CACHE:
        return _GEO_CACHE[v_low]

    for kw, coords in _FALLBACK_CITY_COORDS.items():
        if kw in v_low:
            _GEO_CACHE[v_low] = coords
            return coords

    parts = [p.strip() for p in clean_v.split(",") if p.strip()]
    queries = []
    if len(parts) >= 2:
        queries.append(parts[1])
        queries.append(parts[-1])
    if parts:
        queries.append(parts[0])

    for q in queries:
        if len(q) < 3:
            continue
        try:
            res = requests.get(
                "https://geocoding-api.open-meteo.com/v1/search",
                params={"name": q, "count": 1, "language": "en", "format": "json"},
                timeout=6
            )
            if res.status_code == 200:
                results = res.json().get("results") or []
                if results:
                    coords = (round(float(results[0]["latitude"]), 4), round(float(results[0]["longitude"]), 4))
                    _GEO_CACHE[v_low] = coords
                    return coords
        except Exception:
            pass

    _GEO_CACHE[v_low] = None
    return None


def match_venue(venue_text: str) -> dict:
    clean_v = (venue_text or "").strip()
    v_low = clean_v.lower()

    sorted_keys = sorted((k for k in VENUES_DB.keys() if k != "_default"), key=len, reverse=True)
    generic_words = {"oval", "park", "ground", "stadium", "arena", "field"}

    for key in sorted_keys:
        k_low = key.lower().strip()
        if not k_low:
            continue
        if k_low == "oval":
            if any(x in v_low for x in ("kennington", "kia oval", "london")) or v_low in ("oval", "the oval"):
                v_copy = dict(VENUES_DB[key])
                v_copy["roof_status"] = detect_roof_status(v_copy.get("name", clean_v))
                return v_copy
            continue
        if k_low in generic_words:
            continue
        if k_low in v_low:
            v_copy = dict(VENUES_DB[key])
            v_copy["roof_status"] = detect_roof_status(v_copy.get("name", clean_v))
            return v_copy

    default_v = dict(VENUES_DB.get("_default", {}))
    default_v["name"] = clean_v if clean_v else "Venue TBA"
    default_v["roof_status"] = detect_roof_status(default_v["name"])
    if clean_v:
        coords = _geocode_venue_coords(clean_v)
        if coords:
            default_v["lat"], default_v["lon"] = coords
    return default_v


def detect_match_format(raw_fmt: str, series: str = "", desc: str = "") -> str:
    blob = f"{raw_fmt} {series} {desc}".lower()
    if "hundred" in blob:
        return "HUNDRED"
    if any(k in blob for k in ["test", "4-day", "four-day", "five-day", "multi day", "multi-day", "first class", "first-class"]):
        return "TEST"
    if any(k in blob for k in ["odi", "one day", "one-day", "list a", "50-over", "50 over", "youth odi"]):
        return "ODI"
    return "T20"


def compute_format_par(venue_obj: dict, fmt: str, womens: bool) -> int:
    base_t20 = int(venue_obj.get("women_par", 144) if womens else venue_obj.get("men_par", 168))
    pitch_low = (venue_obj.get("pitch") or "").lower()

    if fmt == "HUNDRED":
        return round(base_t20 * 0.85)
    if fmt == "ODI":
        return round(base_t20 * 1.62)
    if fmt == "TEST":
        base_test = 275 if womens else 335
        if any(k in pitch_low for k in ["flat", "batting", "road"]):
            base_test += 25
        elif any(k in pitch_low for k in ["spin", "slow", "green", "seam"]):
            base_test -= 20
        return base_test
    return base_t20


def is_womens_fixture(series: str, desc: str, t1: str, t2: str) -> bool:
    blob = f"{series} {desc} {t1} {t2}".lower()
    keywords = ["women", "wbbl", "wpl", "womens", "women's", "fairbreak"]
    return any(k in blob for k in keywords)


def _is_exact_core_intl_team(team_name: str) -> bool:
    s = (team_name or "").lower().strip()
    if not s:
        return False
    s = re.sub(r"\b(women'?s?|men'?s?)\b", "", s)
    s = re.sub(r"[\-\s]+w$", "", s)
    s = re.sub(r"[^a-z\s]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s in CORE_INTL_TEAMS


def _matches_league_kw(blob: str, kw: str) -> bool:
    if len(kw) <= 5:
        return bool(re.search(rf"\b{re.escape(kw)}\b", blob))
    return kw in blob


def is_allowed_tier1_match(series: str, desc: str, match_type: str, source_cat: str, t1: str = "", t2: str = "") -> bool:
    blob = f"{series} {desc} {source_cat} {t1} {t2}".lower()
    teams_blob = f"{t1} {t2}".lower()

    if any(bk in blob for bk in BLOCKED_KEYWORDS):
        return False

    all_leagues = set(MAJOR_LEAGUE_KEYWORDS) | EXTRA_MAJOR_LEAGUES
    all_franchises = set(MAJOR_FRANCHISE_TEAMS) | EXTRA_FRANCHISE_TEAMS

    if any(_matches_league_kw(blob, lk) for lk in all_leagues):
        return True
    if any(ft in teams_blob for ft in all_franchises):
        return True
    if _is_exact_core_intl_team(t1) or _is_exact_core_intl_team(t2):
        return True
    return False


# ==================== ZERO-KEY ESPNCRICINFO PUBLIC FEED ====================

def _espn_get(url: str, params: dict = None) -> dict:
    try:
        res = requests.get(url, headers=_ESPN_HEADERS, params=params, timeout=10)
        if res.status_code == 200:
            return res.json()
    except Exception:
        pass
    return {}


def _parse_iso_ts(iso_str: str) -> int:
    if not iso_str:
        return 0
    try:
        clean = iso_str.strip().replace("Z", "+00:00")
        return int(datetime.fromisoformat(clean).timestamp())
    except Exception:
        return 0


def _parse_score_string(s_txt: str, short_t: str, full_t: str) -> list:
    if not s_txt:
        return []
    out = []
    for part in str(s_txt).split("&"):
        part = part.strip()
        m = re.search(r"(\d+)(?:/(\d+))?(?:\s*\(([\d.]+))?", part)
        if m:
            runs_v = int(m.group(1))
            wkts_v = int(m.group(2)) if m.group(2) is not None else 10
            ovs_v = float(m.group(3)) if m.group(3) else 0.0
            if runs_v == 0 and wkts_v == 0 and ovs_v == 0.0:
                continue
            out.append({
                "team": short_t,
                "team_full": full_t,
                "runs": runs_v,
                "wickets": wkts_v,
                "overs": ovs_v
            })
    return out


def _get_espn_events(force_refresh: bool = False) -> list:
    if _ESPN_FEED_CACHE["loaded"] and not force_refresh:
        return _ESPN_FEED_CACHE["items"]

    events_by_id = {}
    sp = _espn_get("https://site.api.espn.com/apis/site/v2/sports/cricket/scorepanel")
    if sp:
        for grp in sp.get("scores", []):
            leagues = grp.get("leagues") or []
            lg_name = leagues[0].get("name", "") if leagues else ""
            for ev in grp.get("events", []):
                eid = str(ev.get("id") or "")
                if not eid:
                    continue
                comps = ev.get("competitions") or []
                comp = comps[0] if comps else {}
                competitors = comp.get("competitors") or []
                if len(competitors) < 2:
                    continue

                t1_obj = competitors[0].get("team") or {}
                t2_obj = competitors[1].get("team") or {}
                t1_full = (t1_obj.get("displayName") or t1_obj.get("name") or "").strip()
                t2_full = (t2_obj.get("displayName") or t2_obj.get("name") or "").strip()
                t1 = (t1_obj.get("abbreviation") or _short_code(t1_full)).strip()
                t2 = (t2_obj.get("abbreviation") or _short_code(t2_full)).strip()

                start_ts = _parse_iso_ts(ev.get("date") or comp.get("date") or "")
                st_obj = (comp.get("status") or {}).get("type") or {}
                st_state = (st_obj.get("state") or "pre").lower()
                completed = bool(st_obj.get("completed"))
                status_txt = st_obj.get("detail") or st_obj.get("description") or "Scheduled"
                state_txt = "Complete" if (completed or st_state == "post") else ("In Progress" if st_state == "in" else "Preview")

                v_obj = comp.get("venue") or {}
                addr = v_obj.get("address") or {}
                venue_raw = ", ".join(p for p in [v_obj.get("fullName", ""), addr.get("city", ""), addr.get("country", "")] if p)

                raw_fmt = ((comp.get("format") or {}).get("abbreviation") or "")
                series_name = lg_name or ((ev.get("season") or {}).get("name") or "")
                desc_txt = ev.get("name") or ""
                fmt = detect_match_format(raw_fmt, series_name, desc_txt)

                toss_note = ""
                for n in (comp.get("notes") or []):
                    n_txt = (n.get("text") or "").lower()
                    if "toss" in n_txt or "bat flip" in n_txt:
                        toss_note = n.get("text", "")
                        break

                innings = []
                period_items = []
                for idx_c, c_item in enumerate(competitors):
                    c_team = c_item.get("team") or {}
                    c_short = (c_team.get("abbreviation") or (t1 if idx_c == 0 else t2)).strip()
                    c_full = (c_team.get("displayName") or (t1_full if idx_c == 0 else t2_full)).strip()
                    for ls in (c_item.get("linescores") or []):
                        if ls.get("runs") is not None or ls.get("value") is not None:
                            r_val = int(ls.get("runs") if ls.get("runs") is not None else (ls.get("value") or 0))
                            w_val = int(ls.get("wickets") if ls.get("wickets") is not None else 10)
                            o_val = float(ls.get("overs") or 0.0)
                            if r_val == 0 and w_val == 0:
                                continue
                            period_items.append((
                                int(ls.get("period", idx_c + 1) or (idx_c + 1)),
                                {"team": c_short, "team_full": c_full, "runs": r_val, "wickets": w_val, "overs": o_val}
                            ))
                if period_items:
                    period_items.sort(key=lambda x: x[0])
                    innings = [x[1] for x in period_items]
                else:
                    innings.extend(_parse_score_string(competitors[0].get("score", ""), t1, t1_full))
                    innings.extend(_parse_score_string(competitors[1].get("score", ""), t2, t2_full))

                if fmt == "T20" and any(inn.get("overs", 0.0) > 20.0 for inn in innings):
                    fmt = "ODI"

                events_by_id[eid] = {
                    "espn_id": eid,
                    "series": series_name,
                    "desc": desc_txt,
                    "format": fmt,
                    "t1": t1, "t2": t2,
                    "t1_full": t1_full, "t2_full": t2_full,
                    "venue": venue_raw,
                    "start_ts": start_ts,
                    "status": status_txt,
                    "state": state_txt,
                    "match_ended": (state_txt == "Complete"),
                    "toss_note": toss_note,
                    "innings": innings
                }

    items = list(events_by_id.values())
    _ESPN_FEED_CACHE["loaded"] = True
    _ESPN_FEED_CACHE["items"] = items
    _ESPN_FEED_CACHE["ok"] = bool(sp)
    print(f"[ESPNcricinfo] Loaded {len(items)} live/scheduled matches (ok={_ESPN_FEED_CACHE['ok']}).")
    return items


def _find_espn_event(espn_id: str, t1: str, t2: str, t1_full: str, t2_full: str, expected_start_ts: int = 0) -> dict:
    events = _get_espn_events()
    if espn_id:
        for ev in events:
            if str(ev.get("espn_id")) == str(espn_id):
                return ev

    if not (t1_full or t1) or not (t2_full or t2):
        return {}

    w_target = is_womens_fixture("", "", t1_full, t2_full)
    for ev in events:
        if is_womens_fixture(ev.get("series", ""), ev.get("desc", ""), ev.get("t1_full", ""), ev.get("t2_full", "")) != w_target:
            continue
        m1 = (_team_matches(t1_full, ev["t1_full"]) or _team_matches(t1, ev["t1"])) and (
            _team_matches(t2_full, ev["t2_full"]) or _team_matches(t2, ev["t2"])
        )
        m2 = (_team_matches(t1_full, ev["t2_full"]) or _team_matches(t1, ev["t2"])) and (
            _team_matches(t2_full, ev["t1_full"]) or _team_matches(t2, ev["t1"])
        )
        if not (m1 or m2):
            continue
        if expected_start_ts and ev.get("start_ts"):
            if abs(ev["start_ts"] - expected_start_ts) > 172800:
                continue
        return ev
    return {}


# ==================== MULTI-KEY RAPIDAPI ROTATION ENGINE ====================

def _pool_for_host(host: str) -> list:
    if host == BEST_CRICBUZZ_HOST:
        return SCRAPER_RAPIDAPI_KEYS or RAPIDAPI_KEYS
    return RAPIDAPI_KEYS


def _has_active_rapid_key(host: str = CRICBUZZ_HOST) -> bool:
    pool = _pool_for_host(host)
    exhausted = _EXHAUSTED_RAPID_KEYS.get(host, set())
    return any(k not in exhausted for k in pool)


def _rapid_get(host: str, path: str, params: dict = None) -> dict:
    pool = _pool_for_host(host)
    if host not in _RAPID_POOL_LOGGED:
        _RAPID_POOL_LOGGED.add(host)
        print(f"[RapidAPI Pool] {host.split('.')[0][:10]}: {len(pool)} unique key(s) loaded.")
    if not pool or not _has_active_rapid_key(host):
        return {}

    exhausted = _EXHAUSTED_RAPID_KEYS.setdefault(host, set())
    cur_idx = _ACTIVE_RAPID_IDX.get(host, 0)
    total_keys = len(pool)

    for _ in range(total_keys):
        idx = cur_idx % total_keys
        key = pool[idx]
        if key in exhausted:
            cur_idx = (idx + 1) % total_keys
            continue

        key_tag = f"{host.split('.')[0][:10]}#Key{idx + 1}"
        url = f"https://{host}{path}"
        headers = {"x-rapidapi-key": key, "x-rapidapi-host": host}
        try:
            time.sleep(1.2)
            res = requests.get(url, headers=headers, params=params, timeout=12)
            if res.status_code == 429:
                time.sleep(2.2)
                res = requests.get(url, headers=headers, params=params, timeout=12)
            if res.status_code == 200:
                _ACTIVE_RAPID_IDX[host] = idx
                return res.json()
            print(f"[RapidAPI {key_tag} Status] {path} -> {res.status_code}")
            if res.status_code in (401, 403, 429):
                exhausted.add(key)
                cur_idx = (idx + 1) % total_keys
                _ACTIVE_RAPID_IDX[host] = cur_idx
                if _has_active_rapid_key(host):
                    continue
                return {}
            return {}
        except Exception as e:
            print(f"[RapidAPI {key_tag} Warn] {path}: {e}")
            return {}
    return {}


def _get_cricbuzz_lookup_items() -> list:
    if _CB_LOOKUP_CACHE["loaded"]:
        return _CB_LOOKUP_CACHE["items"]
    if not _has_active_rapid_key(CRICBUZZ_HOST):
        _CB_LOOKUP_CACHE["loaded"] = True
        return []

    found = []
    seen = set()
    for ep in ["/matches/v1/live", "/matches/v1/recent", "/matches/v1/upcoming"]:
        data = _rapid_get(CRICBUZZ_HOST, ep)
        for tm in data.get("typeMatches", []):
            for sm in tm.get("seriesMatches", []):
                wrapper = sm.get("seriesAdWrapper") or sm
                s_name = wrapper.get("seriesName", "")
                for m in wrapper.get("matches", []):
                    info = m.get("matchInfo") or {}
                    mid = str(info.get("matchId") or "")
                    if mid and mid not in seen:
                        seen.add(mid)
                        if not info.get("seriesName"):
                            info["seriesName"] = s_name
                        found.append(info)

    _CB_LOOKUP_CACHE["loaded"] = True
    _CB_LOOKUP_CACHE["items"] = found
    return found


def _find_cricbuzz_match_info(t1: str, t2: str, t1_full: str, t2_full: str, expected_start_ts: int = 0) -> dict:
    w_target = is_womens_fixture("", "", t1_full, t2_full)
    for info in _get_cricbuzz_lookup_items():
        cb_t1_f = info.get("team1", {}).get("teamName", "")
        cb_t2_f = info.get("team2", {}).get("teamName", "")
        cb_t1_s = info.get("team1", {}).get("teamSName", "")
        cb_t2_s = info.get("team2", {}).get("teamSName", "")
        cb_blob = f"{info.get('seriesName', '')} {info.get('matchDesc', '')} {cb_t1_f} {cb_t2_f}"

        if is_womens_fixture(cb_blob, "", cb_t1_f, cb_t2_f) != w_target:
            continue

        m1 = (_team_matches(t1_full, cb_t1_f) or _team_matches(t1, cb_t1_s)) and (
            _team_matches(t2_full, cb_t2_f) or _team_matches(t2, cb_t2_s)
        )
        m2 = (_team_matches(t1_full, cb_t2_f) or _team_matches(t1, cb_t2_s)) and (
            _team_matches(t2_full, cb_t1_f) or _team_matches(t2, cb_t1_s)
        )
        if not (m1 or m2):
            continue

        start_ms = info.get("startDate")
        if expected_start_ts and start_ms:
            cb_ts = int(int(start_ms) / 1000)
            if abs(cb_ts - expected_start_ts) > 172800:
                continue
        return info
    return {}


def _parse_cricbuzz_scard(scard: dict, t1: str, t2: str, t1_full: str, t2_full: str) -> list:
    innings_data = []
    for inn in (scard.get("scoreCard") or []):
        bat_team = inn.get("batTeamDetails") or {}
        sd = inn.get("scoreDetails") or {}
        b_full = (bat_team.get("batTeamName") or "").strip()
        b_short = (bat_team.get("batTeamShortName") or "").strip()
        if t1_full and _team_matches(t1_full, b_full):
            b_short, b_full = t1, t1_full
        elif t2_full and _team_matches(t2_full, b_full):
            b_short, b_full = t2, t2_full

        runs = int(sd.get("runs", 0) or 0)
        wkts = int(sd.get("wickets", 0) or 0)
        overs = float(sd.get("overs", 0.0) or 0.0)
        if runs == 0 and wkts == 0 and overs == 0.0:
            continue
        innings_data.append({
            "team": b_short or "BAT",
            "team_full": b_full or "Team",
            "runs": runs, "wickets": wkts, "overs": overs
        })
    return innings_data


def _extract_cricbuzz_xi_and_captains(info: dict, t1_full: str, t2_full: str) -> tuple[list, list, str, str]:
    xi_t1, xi_t2 = [], []
    cap_t1, cap_t2 = "", ""
    m_info = info.get("matchInfo") or info
    for key_t in ("team1", "team2"):
        t_obj = m_info.get(key_t) or {}
        t_name = t_obj.get("name") or t_obj.get("teamName") or ""
        p_details = t_obj.get("playerDetails") or []
        players = [
            p.get("name") or p.get("fullName")
            for p in p_details
            if (p.get("name") or p.get("fullName")) and not p.get("substitute")
        ]
        cap = ""
        for p in p_details:
            if p.get("captain"):
                cap = (p.get("name") or p.get("fullName") or "").strip()
                break
        if players or cap:
            if t1_full and _team_matches(t1_full, t_name):
                xi_t1 = players[:11]
                cap_t1 = cap
            elif t2_full and _team_matches(t2_full, t_name):
                xi_t2 = players[:11]
                cap_t2 = cap
            elif not xi_t1:
                xi_t1 = players[:11]
                cap_t1 = cap
            else:
                xi_t2 = players[:11]
                cap_t2 = cap
    return xi_t1, xi_t2, cap_t1, cap_t2


# ==================== MATCHSTAT 18-BOOKMAKER ODDS ENGINE ====================

def _fetch_matchstat_events() -> list:
    if _MATCHSTAT_EVENTS_CACHE["loaded"]:
        return _MATCHSTAT_EVENTS_CACHE["events"]
    if not _has_active_rapid_key(MATCHSTAT_HOST):
        _MATCHSTAT_EVENTS_CACHE["loaded"] = True
        return []

    today_str = datetime.now(BDT).strftime("%Y-%m-%d")
    events = []
    for path in [f"/api/v1/matches/date/{today_str}", "/api/v1/matches/live"]:
        data = _rapid_get(MATCHSTAT_HOST, path)
        if isinstance(data, dict):
            ev_list = data.get("events") or data.get("matches") or data.get("data") or []
            if isinstance(ev_list, list):
                events.extend(ev_list)
        elif isinstance(data, list):
            events.extend(data)

    _MATCHSTAT_EVENTS_CACHE["loaded"] = True
    _MATCHSTAT_EVENTS_CACHE["events"] = events
    print(f"[Matchstat] Cached {len(events)} cricket events for 18-bookmaker odds.")
    return events


def _parse_frac_or_dec(val) -> float | None:
    if val is None:
        return None
    try:
        s = str(val).strip()
        if "/" in s:
            num, den = s.split("/", 1)
            return round(1.0 + (float(num) / float(den)), 2)
        f = float(s)
        return round(f, 2) if f > 1.01 else None
    except Exception:
        return None


def _fetch_matchstat_odds(t1_full: str, t2_full: str) -> dict:
    events = _fetch_matchstat_events()
    target_eid = None
    swapped = False

    for ev in events:
        h_obj = ev.get("homeTeam") or ev.get("home") or {}
        a_obj = ev.get("awayTeam") or ev.get("away") or {}
        h_name = h_obj.get("name") if isinstance(h_obj, dict) else str(h_obj)
        a_name = a_obj.get("name") if isinstance(a_obj, dict) else str(a_obj)
        if _team_matches(t1_full, h_name) and _team_matches(t2_full, a_name):
            target_eid = str(ev.get("id") or ev.get("eventId") or "")
            swapped = False
            break
        if _team_matches(t1_full, a_name) and _team_matches(t2_full, h_name):
            target_eid = str(ev.get("id") or ev.get("eventId") or "")
            swapped = True
            break

    if not target_eid:
        return {}

    odds_resp = _rapid_get(MATCHSTAT_HOST, f"/api/v1/event/{target_eid}/odds")
    markets = odds_resp.get("markets") or []
    for mkt in markets:
        m_name = (mkt.get("marketName") or "").lower()
        if any(k in m_name for k in ["full time", "winner", "1x2", "match"]):
            choices = mkt.get("choices") or []
            o_home, o_away, o_draw = None, None, None
            for ch in choices:
                c_name = (ch.get("name") or "").strip().lower()
                val = _parse_frac_or_dec(ch.get("decimalValue") or ch.get("fractionalValue") or ch.get("odds"))
                if not val:
                    continue
                if c_name in ("1", "home") or _team_matches(t1_full, c_name):
                    o_home = val
                elif c_name in ("2", "away") or _team_matches(t2_full, c_name):
                    o_away = val
                elif c_name in ("x", "draw"):
                    o_draw = val
            if o_home and o_away:
                t1_o, t2_o = (o_away, o_home) if swapped else (o_home, o_away)
                return {
                    "odds_available": True,
                    "source": "Matchstat (18 Books)",
                    "t1_odds": t1_o,
                    "t2_odds": t2_o,
                    "draw_odds": o_draw
                }
    return {}


# ==================== THE ODDS API (AU PRIORITY FOR BBL) ====================

def _has_active_odds_key() -> bool:
    return any(k not in _EXHAUSTED_ODDS_KEYS for k in ODDS_API_KEYS)


def _odds_get(path: str, extra_params: dict = None):
    global _ACTIVE_ODDS_IDX
    if not ODDS_API_KEYS or not _has_active_odds_key():
        return None

    total_keys = len(ODDS_API_KEYS)
    for _ in range(total_keys):
        idx = _ACTIVE_ODDS_IDX % total_keys
        key = ODDS_API_KEYS[idx]
        if key in _EXHAUSTED_ODDS_KEYS:
            _ACTIVE_ODDS_IDX = (idx + 1) % total_keys
            continue

        key_tag = f"Key#{idx + 1}"
        url = f"https://api.the-odds-api.com/v4/{path}"
        q = {"apiKey": key}
        if extra_params:
            q.update(extra_params)

        try:
            res = requests.get(url, params=q, timeout=12)
            if res.status_code == 200:
                rem = res.headers.get("x-requests-remaining")
                if rem is not None and rem.isdigit() and int(rem) <= 5 and total_keys > 1:
                    _EXHAUSTED_ODDS_KEYS.add(key)
                    _ACTIVE_ODDS_IDX = (idx + 1) % total_keys
                return res.json()
            print(f"[Odds API {key_tag} Status] {path} -> {res.status_code}")
            if res.status_code in (401, 403, 429):
                _EXHAUSTED_ODDS_KEYS.add(key)
                _ACTIVE_ODDS_IDX = (idx + 1) % total_keys
                if _has_active_odds_key():
                    continue
                return None
            return None
        except Exception as e:
            print(f"[Odds API {key_tag} Warn] {path}: {e}")
            return None
    return None


def _get_active_cricket_sport_keys() -> list:
    if not _has_active_odds_key():
        return []
    data = _odds_get("sports/")
    if isinstance(data, list):
        keys = [
            s["key"] for s in data
            if s.get("active") and (
                "cricket" in (s.get("key") or "").lower()
                or "cricket" in (s.get("group") or "").lower()
            )
        ]
        def _prio(k: str) -> int:
            kl = k.lower()
            if "big_bash" in kl or "bbl" in kl:
                return 0
            if any(x in kl for x in ("international", "t20", "odi", "test")):
                return 1
            return 2
        keys.sort(key=_prio)
        return keys[:10]
    return []


def fetch_all_opening_odds(force_refresh: bool = False) -> list:
    if not _has_active_odds_key():
        return []
    if _ODDS_RUN_CACHE["loaded"] and not force_refresh:
        return _ODDS_RUN_CACHE["events"]

    all_events = []
    sport_keys = _get_active_cricket_sport_keys()
    for skey in sport_keys:
        if not _has_active_odds_key():
            break
        reg = "au,uk" if ("big_bash" in skey.lower() or "bbl" in skey.lower()) else "uk,au"
        data = _odds_get(
            f"sports/{skey}/odds/",
            {"regions": reg, "markets": "h2h", "oddsFormat": "decimal"}
        )
        if isinstance(data, list):
            all_events.extend(data)

    _ODDS_RUN_CACHE["loaded"] = True
    _ODDS_RUN_CACHE["events"] = all_events
    print(f"[Odds API] Loaded {len(all_events)} events across {len(sport_keys)} active cricket keys.")
    return all_events


def _squad_tier_tag(name: str) -> str:
    low = (name or "").lower()
    if re.search(r"\b(a|lions)\b", low) or low.endswith("-a"):
        return "A"
    if re.search(r"\bxi\b", low) or low.endswith("-xi"):
        return "XI"
    if re.search(r"\bu19\b|under[- ]?19", low):
        return "U19"
    return "SENIOR"


def _team_tokens(name: str) -> set:
    stop = {"women", "womens", "women's", "men", "mens", "cricket", "team", "club", "xi", "the", "a", "w", "inning", "innings", "lions"}
    words = re.findall(r"[a-z]+", (name or "").lower())
    return {w for w in words if len(w) >= 3 and w not in stop}


def _team_matches(target_full: str, candidate: str) -> bool:
    t_low = (target_full or "").lower().strip()
    c_low = (candidate or "").lower().strip()
    if not t_low or not c_low:
        return False
    if _squad_tier_tag(t_low) != _squad_tier_tag(c_low):
        return False
    if t_low == c_low:
        return True
    t_toks = _team_tokens(t_low)
    c_toks = _team_tokens(c_low)
    return bool(t_toks and c_toks and (t_toks & c_toks))


def _pair_key(t1_full: str, t2_full: str, fmt: str = "") -> tuple:
    k1 = f"{'_'.join(sorted(_team_tokens(t1_full)))}_{_squad_tier_tag(t1_full)}"
    k2 = f"{'_'.join(sorted(_team_tokens(t2_full)))}_{_squad_tier_tag(t2_full)}"
    w_tag = "W" if ("women" in f"{t1_full} {t2_full}".lower()) else "M"
    return tuple(sorted([k1, k2])) + (w_tag,)


def _is_placeholder_utc_midnight(ts: int) -> bool:
    return bool(ts and (ts % 86400) == 0)


def _find_odds_commence_ts(events: list, t1_full: str, t2_full: str, ref_ts: int) -> int:
    for ev in events:
        home = ev.get("home_team") or ""
        away = ev.get("away_team") or ""
        t1_ok = _team_matches(t1_full, home) or _team_matches(t1_full, away)
        t2_ok = _team_matches(t2_full, home) or _team_matches(t2_full, away)
        if not (t1_ok and t2_ok):
            continue
        ct = ev.get("commence_time")
        if ct:
            try:
                ev_ts = int(datetime.fromisoformat(ct.replace("Z", "+00:00")).timestamp())
                if not ref_ts or abs(ev_ts - ref_ts) <= 64800:
                    return ev_ts
            except Exception:
                pass
    return 0


def _resolve_exact_start_ts(raw_ts: int, t1_full: str, t2_full: str, opening_events: list) -> int:
    blob = f"{t1_full} {t2_full}".lower()
    raw_date = datetime.fromtimestamp(raw_ts, tz=timezone.utc).astimezone(BDT).strftime("%Y-%m-%d")
    for kw, dt_str in (MANUAL_TIME_OVERRIDES or {}).items():
        if kw.lower() in blob:
            try:
                dt_local = BDT.localize(datetime.strptime(dt_str.strip(), "%Y-%m-%d %H:%M"))
                if dt_local.strftime("%Y-%m-%d") == raw_date:
                    return int(dt_local.timestamp())
            except Exception:
                pass

    odds_ts = _find_odds_commence_ts(opening_events, t1_full, t2_full, raw_ts)
    if odds_ts:
        if _is_placeholder_utc_midnight(raw_ts) or abs(odds_ts - raw_ts) >= 900:
            return odds_ts
    return raw_ts


def _pick_best_bookmaker(bms: list, prefer_au: bool = False) -> dict:
    if not bms:
        return {}
    if prefer_au:
        for pref in _AU_BOOKMAKER_PREF:
            for bm in bms:
                bk = (bm.get("key") or bm.get("title") or "").lower()
                if pref in bk:
                    return bm
    return bms[0]


def _match_event_odds(events: list, t1_full: str, t2_full: str, expected_start_ts: int = 0, prefer_au: bool = False) -> tuple:
    for ev in events:
        home = ev.get("home_team") or ""
        away = ev.get("away_team") or ""
        t1_ok = _team_matches(t1_full, home) or _team_matches(t1_full, away)
        t2_ok = _team_matches(t2_full, home) or _team_matches(t2_full, away)
        if not (t1_ok and t2_ok):
            continue

        if expected_start_ts and ev.get("commence_time"):
            try:
                ev_ts = int(datetime.fromisoformat(ev["commence_time"].replace("Z", "+00:00")).timestamp())
                if abs(ev_ts - expected_start_ts) > 86400:
                    continue
            except Exception:
                pass

        bms = ev.get("bookmakers", [])
        if bms:
            ev_skey = (ev.get("sport_key") or "").lower()
            use_au = prefer_au or ("big_bash" in ev_skey) or ("bbl" in ev_skey)
            chosen_bm = _pick_best_bookmaker(bms, prefer_au=use_au)
            outcomes = chosen_bm.get("markets", [{}])[0].get("outcomes", [])
            if len(outcomes) >= 2:
                o1, o2, o_draw = None, None, None
                for o in outcomes:
                    oname = o.get("name", "")
                    oprice = float(o.get("price", 0) or 0)
                    if "draw" in oname.lower() or "tie" in oname.lower():
                        o_draw = round(oprice, 2) if oprice > 1.01 else None
                    elif _team_matches(t1_full, oname) and o1 is None:
                        o1 = round(oprice, 2)
                    elif _team_matches(t2_full, oname) and o2 is None:
                        o2 = round(oprice, 2)
                if o1 and o2 and o1 > 1.01 and o2 > 1.01:
                    title = chosen_bm.get("title", "TheOddsAPI")
                    if use_au and "au" not in title.lower():
                        title = f"{title} AU"
                    return o1, o2, o_draw, title
    return None, None, None, "None"


def _short_code(full_name: str) -> str:
    words = [w for w in re.findall(r"[A-Za-z]+", full_name) if w.lower() not in {"the", "of"}]
    if len(words) >= 2:
        return "".join(w[0] for w in words[:3]).upper()
    return full_name[:3].upper() if full_name else "TBA"


def _is_relevant_in_window(start_ts: int, fmt: str, state_txt: str, status_txt: str, win_start_ts: int, win_end_ts: int, now_ts: int) -> bool:
    if (win_start_ts - 7200) <= start_ts <= win_end_ts:
        return True
    if fmt == "TEST":
        st_low = f"{state_txt} {status_txt}".lower()
        ended = any(k in st_low for k in ["complete", "result", "won by", "drawn", "draw", "abandon"])
        if not ended and 0 <= (now_ts - start_ts) <= 432000:
            return True
    return False


def _build_match_record(
    match_id: str, cb_id: str, cricapi_id: str,
    series: str, desc: str, fmt: str, womens: bool,
    t1: str, t2: str, t1_full: str, t2_full: str,
    venue_raw: str, start_ts: int, status_txt: str, state_txt: str,
    opening_events: list, now_ts: int, espn_id: str = ""
) -> dict:
    venue_obj = match_venue(venue_raw)
    start_bdt = datetime.fromtimestamp(start_ts, tz=timezone.utc).astimezone(BDT)
    league_bucket, is_league, is_mens_bbl = detect_league_bucket(series, desc, t1_full, t2_full, womens)
    toss_before = WOMENS_TOSS_BEFORE_START if womens else (BBL_TOSS_BEFORE_START if is_mens_bbl else MENS_TOSS_BEFORE_START)
    toss_ts = start_ts - (toss_before * 60)
    pre_toss_ts = toss_ts - (PRE_TOSS_LEAD_MINS * 60)

    toss_bdt = datetime.fromtimestamp(toss_ts, tz=timezone.utc).astimezone(BDT)
    pre_toss_bdt = datetime.fromtimestamp(pre_toss_ts, tz=timezone.utc).astimezone(BDT)

    local_meta = compute_local_stadium_time(toss_ts, venue_obj["name"], venue_obj["lat"], venue_obj["lon"], fmt)
    roof_status = venue_obj.get("roof_status") or detect_roof_status(venue_obj["name"])
    true_home = detect_true_home_team(venue_obj["name"], t1, t2, t1_full, t2_full, league_bucket)

    st_low = f"{state_txt} {status_txt}".lower()
    if any(k in st_low for k in ["complete", "result", "won by", "abandon", "no result", "tied", "match drawn"]):
        live_badge = "COMPLETED"
    elif any(k in st_low for k in ["in progress", "live", "toss", "bat flip", "innings break", "stumps", "lunch", "tea", "opt to", "chose to", "elected to"]) or now_ts >= toss_ts:
        live_badge = "LIVE"
    else:
        live_badge = "UPCOMING"

    already_underway = (live_badge == "LIVE" and now_ts >= (start_ts + 1800))

    open_o1, open_o2, open_draw, _ = _match_event_odds(
        opening_events, t1_full, t2_full, expected_start_ts=start_ts, prefer_au=(league_bucket in ("BBL", "WBBL"))
    )
    par_val = compute_format_par(venue_obj, fmt, womens)
    chase_val = int(venue_obj["women_chase"] if womens else venue_obj["men_chase"])

    return {
        "match_id": match_id, "espn_id": espn_id, "cb_id": cb_id, "cricapi_id": cricapi_id,
        "series": series or "International / Franchise", "desc": desc, "format": fmt,
        "league_bucket": league_bucket, "is_league": is_league, "is_mens_bbl": is_mens_bbl,
        "is_womens": womens, "category": "Women's" if womens else "Men's",
        "live_badge": live_badge,
        "t1": t1, "t2": t2, "t1_full": t1_full, "t2_full": t2_full,
        "true_home_team": true_home,
        "venue": venue_obj["name"], "roof_status": roof_status,
        "par_score": par_val, "chase_pct": chase_val,
        "pitch": venue_obj["pitch"], "lat": venue_obj["lat"], "lon": venue_obj["lon"],
        "start_ts": start_ts, "time_tba": _is_placeholder_utc_midnight(start_ts),
        "match_date_bdt": start_bdt.strftime("%Y-%m-%d"),
        "toss_ts": toss_ts, "pre_toss_ts": pre_toss_ts,
        "start_bdt": start_bdt.strftime("%I:%M %p"),
        "toss_bdt": toss_bdt.strftime("%I:%M %p"),
        "pre_toss_bdt": pre_toss_bdt.strftime("%I:%M %p"),
        "local_toss_hm": local_meta["local_hm"],
        "local_toss_24": local_meta["local_24"],
        "local_toss_hour": local_meta["local_hour"],
        "local_tz": local_meta["local_tz"],
        "local_slot": local_meta["local_slot"],
        "open_t1_odds": open_o1, "open_t2_odds": open_o2, "open_draw_odds": open_draw,
        "status": status_txt or "Scheduled", "state": state_txt or "Preview",
        "pre_toss_sent": already_underway, "post_toss_sent": already_underway,
        "real_toss_confirmed": already_underway,
        "session_sent": False, "mid_session_sent": False,
        "innings_sent": False, "chase_sent": False, "post_match_sent": False,
        "test_innings_notified": 0, "test_last_stumps_date": "", "test_4th_target_sent": False,
        "sniper_fired": False, "sniper_pick": None, "sniper_odds": None,
        "sniper_prob": None, "sniper_units": 0.0,
        "last_poll_ts": 0, "last_inn_count": 0, "last_overs": 0.0
    }


def fetch_todays_matches() -> tuple[list, dict]:
    now_bdt = datetime.now(BDT)
    cycle_date, win_start_ts, win_end_ts = get_sync_cycle_window(now_bdt)
    now_ts = int(time.time())

    espn_items = _get_espn_events(force_refresh=True)
    espn_ok = _ESPN_FEED_CACHE["ok"]
    cricbuzz_ok = False

    opening_events = fetch_all_opening_odds()
    seen_match_keys = set()
    todays_list = []

    # 1. Cricbuzz Primary for Schedule + ESPN Venue/Time Cross-Check
    if _has_active_rapid_key(CRICBUZZ_HOST):
        for endpoint in ["/matches/v1/live", "/matches/v1/upcoming"]:
            data = _rapid_get(CRICBUZZ_HOST, endpoint)
            cb_raw_cnt = 0
            if data:
                cricbuzz_ok = True
            for tm in data.get("typeMatches", []):
                m_type = tm.get("matchType", "")
                for sm in tm.get("seriesMatches", []):
                    wrapper = sm.get("seriesAdWrapper") or sm
                    s_name = wrapper.get("seriesName", "")
                    for m in wrapper.get("matches", []):
                        cb_raw_cnt += 1
                        info = m.get("matchInfo", {})
                        mid = str(info.get("matchId", ""))
                        start_ms = info.get("startDate")
                        if not mid or not start_ms:
                            continue
                        start_ts = int(int(start_ms) / 1000)
                        series = info.get("seriesName", "") or s_name
                        desc = info.get("matchDesc", "")
                        fmt = detect_match_format(info.get("matchFormat", ""), series, desc)
                        state_txt = info.get("state", "Preview")
                        status_txt = info.get("status", "Scheduled")
                        if not _is_relevant_in_window(start_ts, fmt, state_txt, status_txt, win_start_ts, win_end_ts, now_ts):
                            continue
                        t1 = info.get("team1", {}).get("teamSName") or info.get("team1", {}).get("teamName", "Team A")
                        t2 = info.get("team2", {}).get("teamSName") or info.get("team2", {}).get("teamName", "Team B")
                        t1_full = info.get("team1", {}).get("teamName", t1)
                        t2_full = info.get("team2", {}).get("teamName", t2)
                        if not is_allowed_tier1_match(series, desc, m_type, status_txt, t1_full, t2_full):
                            continue

                        espn_match = _find_espn_event("", t1, t2, t1_full, t2_full, start_ts)
                        v_info = info.get("venueInfo") or {}
                        cb_venue = ", ".join(p for p in [v_info.get("ground", ""), v_info.get("city", "")] if p)
                        espn_venue = (espn_match.get("venue") or "").strip() if espn_match else ""
                        if espn_venue:
                            if cb_venue and cb_venue.lower() != espn_venue.lower():
                                print(f"[Venue Cross-Check] {t1} vs {t2}: Cricbuzz='{cb_venue}' -> ESPN='{espn_venue}'")
                            venue_raw = espn_venue
                        else:
                            venue_raw = cb_venue

                        if _is_placeholder_utc_midnight(start_ts) and espn_match and espn_match.get("start_ts") and not _is_placeholder_utc_midnight(espn_match["start_ts"]):
                            start_ts = espn_match["start_ts"]
                        start_ts = _resolve_exact_start_ts(start_ts, t1_full, t2_full, opening_events)
                        if not _is_relevant_in_window(start_ts, fmt, state_txt, status_txt, win_start_ts, win_end_ts, now_ts):
                            continue

                        pk = _pair_key(t1_full, t2_full, fmt)
                        date_key = pk + (datetime.fromtimestamp(start_ts, tz=timezone.utc).astimezone(BDT).strftime("%Y-%m-%d"),)
                        if date_key in seen_match_keys:
                            continue
                        seen_match_keys.add(date_key)

                        womens = is_womens_fixture(series, desc, t1_full, t2_full)
                        todays_list.append(_build_match_record(
                            match_id=mid, cb_id=mid, cricapi_id="",
                            espn_id=str(espn_match.get("espn_id") or "") if espn_match else "",
                            series=series, desc=desc, fmt=fmt, womens=womens,
                            t1=t1, t2=t2, t1_full=t1_full, t2_full=t2_full,
                            venue_raw=venue_raw, start_ts=start_ts,
                            status_txt=status_txt, state_txt=state_txt,
                            opening_events=opening_events, now_ts=now_ts
                        ))
            print(f"[Cricbuzz {endpoint}] Raw matches: {cb_raw_cnt}")

    # 2. ESPN Public Fill-in (Free Unlimited)
    for ev in espn_items:
        eid = str(ev.get("espn_id") or "")
        start_ts = int(ev.get("start_ts") or 0)
        if not eid or not start_ts:
            continue
        t1, t2 = ev["t1"], ev["t2"]
        t1_full, t2_full = ev["t1_full"], ev["t2_full"]
        series, desc = ev.get("series", ""), ev.get("desc", "")
        fmt = ev.get("format", "T20")
        state_txt, status_txt = ev.get("state", "Preview"), ev.get("status", "Scheduled")

        if not _is_relevant_in_window(start_ts, fmt, state_txt, status_txt, win_start_ts, win_end_ts, now_ts):
            continue
        if not is_allowed_tier1_match(series, desc, "", status_txt, t1_full, t2_full):
            continue
        start_ts = _resolve_exact_start_ts(start_ts, t1_full, t2_full, opening_events)
        if not _is_relevant_in_window(start_ts, fmt, state_txt, status_txt, win_start_ts, win_end_ts, now_ts):
            continue

        pk = _pair_key(t1_full, t2_full, fmt)
        date_key = pk + (datetime.fromtimestamp(start_ts, tz=timezone.utc).astimezone(BDT).strftime("%Y-%m-%d"),)
        if date_key in seen_match_keys:
            continue
        seen_match_keys.add(date_key)

        womens = is_womens_fixture(series, desc, t1_full, t2_full)
        todays_list.append(_build_match_record(
            match_id=f"espn_{eid}", espn_id=eid, cb_id="", cricapi_id="",
            series=series, desc=desc, fmt=fmt, womens=womens,
            t1=t1, t2=t2, t1_full=t1_full, t2_full=t2_full,
            venue_raw=ev.get("venue", ""), start_ts=start_ts,
            status_txt=status_txt, state_txt=state_txt,
            opening_events=opening_events, now_ts=now_ts
        ))

    todays_list.sort(key=lambda x: x["start_ts"])
    health = {
        "cricbuzz": bool(espn_ok or cricbuzz_ok),
        "cricapi": bool(espn_ok),
        "backup": bool(cricbuzz_ok)
    }
    print(f"[Hybrid Schedule • {cycle_date}] Found {len(todays_list)} matches in 26h window (Cricbuzz={cricbuzz_ok}, ESPN={espn_ok}).")
    return todays_list, health


def _extract_toss_from_status(status: str) -> tuple[str, str]:
    if not status:
        return "", ""
    m_toss = re.search(
        r"(.+?)\s+(?:won the (?:toss|bat flip) and\s+)?(?:opt|opted|chose|elected)\s+to\s+(bat|bowl|field)",
        status, re.IGNORECASE
    )
    if m_toss:
        winner = re.sub(r"\s*,\s*$", "", m_toss.group(1)).strip()
        dec = m_toss.group(2).strip().lower()
        return winner, ("bowl" if dec == "field" else dec)
    return "", ""


def fetch_match_center(
    match_id: str, cb_id: str = "", cricapi_id: str = "",
    need_xi: bool = False, t1: str = "", t2: str = "",
    t1_full: str = "", t2_full: str = "",
    expected_start_ts: int = 0, expected_format: str = "T20"
) -> dict:
    now_ts = int(time.time())
    toss_winner, toss_decision, status, state = "", "", "", ""
    innings_data, xi_team1, xi_team2 = [], [], []
    cap_t1, cap_t2 = "", ""
    match_ended = False
    resolved_format = expected_format

    raw_espn_id = match_id.replace("espn_", "") if str(match_id).startswith("espn_") else ""
    espn_ev = _find_espn_event(raw_espn_id, t1, t2, t1_full, t2_full, expected_start_ts)
    if espn_ev:
        status = espn_ev.get("status") or status
        state = espn_ev.get("state") or state
        match_ended = bool(espn_ev.get("match_ended"))
        if espn_ev.get("format") in ("TEST", "ODI"):
            resolved_format = espn_ev["format"]
        if espn_ev.get("innings"):
            innings_data = espn_ev["innings"]
        if espn_ev.get("toss_note"):
            toss_winner, toss_decision = _extract_toss_from_status(espn_ev["toss_note"])
        if not toss_winner and status:
            toss_winner, toss_decision = _extract_toss_from_status(status)

    has_valid_overs = bool(innings_data and any(inn.get("overs", 0.0) > 0 for inn in innings_data))
    effective_cb_id = cb_id or (match_id if str(match_id).isdigit() else "")
    need_cricbuzz = (need_xi and (not toss_winner or not xi_team1)) or (not has_valid_overs and now_ts >= expected_start_ts)

    if need_cricbuzz and _has_active_rapid_key(CRICBUZZ_HOST):
        if not effective_cb_id:
            cb_info = _find_cricbuzz_match_info(t1, t2, t1_full, t2_full, expected_start_ts)
            if cb_info:
                effective_cb_id = str(cb_info.get("matchId") or "")

        if effective_cb_id:
            if need_xi or not toss_winner:
                info = _rapid_get(CRICBUZZ_HOST, f"/mcenter/v1/{effective_cb_id}")
                if info:
                    mheader = info.get("matchHeader") or info.get("matchInfo") or {}
                    toss_res = mheader.get("tossResults") or info.get("tossResults") or {}
                    if toss_res.get("tossWinnerName"):
                        toss_winner = toss_res.get("tossWinnerName", "")
                        toss_decision = (toss_res.get("decision") or "").lower()
                    if mheader.get("status") or info.get("status"):
                        status = mheader.get("status") or info.get("status")
                    if mheader.get("state") or info.get("state"):
                        state = mheader.get("state") or info.get("state")
                        if "complete" in state.lower():
                            match_ended = True
                    cb_xi1, cb_xi2, c1, c2 = _extract_cricbuzz_xi_and_captains(info, t1_full, t2_full)
                    if cb_xi1:
                        xi_team1 = cb_xi1
                    if cb_xi2:
                        xi_team2 = cb_xi2
                    if c1:
                        cap_t1 = c1
                    if c2:
                        cap_t2 = c2

            if (not has_valid_overs) and now_ts >= expected_start_ts:
                scard = _rapid_get(CRICBUZZ_HOST, f"/mcenter/v1/{effective_cb_id}/scard")
                if scard:
                    cb_inns = _parse_cricbuzz_scard(scard, t1, t2, t1_full, t2_full)
                    if cb_inns:
                        innings_data = cb_inns
                    if scard.get("status"):
                        status = scard["status"]
                    if scard.get("isMatchComplete"):
                        match_ended = True
                        state = "Complete"

    if resolved_format == "T20" and any(inn.get("overs", 0.0) > 20.0 for inn in innings_data):
        resolved_format = "ODI"

    if not toss_winner and status:
        toss_winner, toss_decision = _extract_toss_from_status(status)

    return {
        "toss_winner": toss_winner, "toss_decision": toss_decision,
        "status": status, "state": state, "match_ended": match_ended,
        "innings": innings_data, "xi_t1": xi_team1, "xi_t2": xi_team2,
        "captain_t1": cap_t1, "captain_t2": cap_t2,
        "squad_ready": bool(toss_winner or xi_team1 or innings_data),
        "resolved_cb_id": effective_cb_id, "resolved_format": resolved_format
    }


def fetch_weather_dew(lat: float, lon: float, target_ts: int, is_test: bool = False, roof_status: str = "OPEN") -> dict:
    days = 5 if is_test else 2
    url = (
        f"https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}"
        f"&hourly=temperature_2m,relative_humidity_2m,dew_point_2m,precipitation_probability,wind_speed_10m,wind_gusts_10m"
        f"&forecast_days={days}&timezone=UTC"
    )
    for attempt in range(3):
        try:
            res = requests.get(url, timeout=12)
            if res.status_code == 200:
                hourly = res.json().get("hourly", {})
                times = hourly.get("time", [])
                rains = hourly.get("precipitation_probability", [])
                winds = hourly.get("wind_speed_10m", [])
                gusts = hourly.get("wind_gusts_10m", [])
                target_hour = datetime.fromtimestamp(target_ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:00")
                idx = times.index(target_hour) if target_hour in times else 0
                temp = hourly["temperature_2m"][idx]
                hum = hourly["relative_humidity_2m"][idx]
                dew = hourly["dew_point_2m"][idx]
                rain = rains[idx] if idx < len(rains) else 0
                wind_kmh = round(float(winds[idx]), 1) if idx < len(winds) and winds[idx] is not None else 0.0
                gust_kmh = round(float(gusts[idx]), 1) if idx < len(gusts) and gusts[idx] is not None else 0.0
                spread = round(max(0.5, temp - dew), 1)

                if roof_status == "CLOSED":
                    dew_tag = "Low Dew (Closed Roof)"
                    wind_kmh = 0.0
                    gust_kmh = 0.0
                    rain = 0
                elif spread <= 2.5 and hum >= 75:
                    dew_tag = "High Dew"
                elif spread <= 4.5:
                    dew_tag = "Moderate Dew"
                else:
                    dew_tag = "Low Dew"

                rain_days = 0
                if is_test and rains:
                    for d in range(min(5, len(rains) // 24)):
                        day_slice = rains[d * 24:(d + 1) * 24]
                        if day_slice and max(day_slice) >= 55:
                            rain_days += 1

                return {
                    "ok": True, "temp": temp, "humidity": hum, "dew_point": dew,
                    "dew_spread": spread, "rain_pct": rain, "dew_tag": dew_tag,
                    "wind_kmh": wind_kmh, "gust_kmh": gust_kmh,
                    "roof_status": roof_status, "test_rain_days": rain_days
                }
        except Exception as e:
            print(f"[Weather Warn] Attempt {attempt + 1}: {e}")
        if attempt < 2:
            time.sleep(2.0)

    return {
        "ok": False, "temp": 26, "humidity": 65, "dew_point": 18.5,
        "dew_spread": 3.5, "rain_pct": 0,
        "dew_tag": "Low Dew (Closed Roof)" if roof_status == "CLOSED" else "Moderate Dew",
        "wind_kmh": 0.0, "gust_kmh": 0.0, "roof_status": roof_status, "test_rain_days": 0
    }


def fetch_market_odds(t1_full: str, t2_full: str, include_odds_api: bool = True, expected_start_ts: int = 0, prefer_au: bool = False) -> dict:
    result = {
        "odds_available": False, "source": "None",
        "t1_odds": None, "t2_odds": None, "draw_odds": None
    }

    # 1. Primary: The Odds API
    if include_odds_api:
        events = fetch_all_opening_odds()
        o1, o2, o_draw, src = _match_event_odds(
            events, t1_full, t2_full, expected_start_ts=expected_start_ts, prefer_au=prefer_au
        )
        if o1 and o2:
            result.update({
                "odds_available": True, "source": src,
                "t1_odds": o1, "t2_odds": o2, "draw_odds": o_draw
            })
            return result

    # 2. Backup: Matchstat 18-Bookmaker Odds
    ms_odds = _fetch_matchstat_odds(t1_full, t2_full)
    if ms_odds.get("odds_available"):
        result.update(ms_odds)

    return result