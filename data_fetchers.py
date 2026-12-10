import json
import re
import time
from datetime import datetime, timezone
import pytz
import requests
from config import (
    RAPIDAPI_KEYS, CRICAPI_KEYS, ODDS_API_KEYS,
    CRICBUZZ_HOST, LOCAL_TZ,
    MENS_TOSS_BEFORE_START, WOMENS_TOSS_BEFORE_START,
    PRE_TOSS_LEAD_MINS, INCLUDE_ASSOCIATE_INTL,
    MAJOR_LEAGUE_KEYWORDS, MAJOR_FRANCHISE_TEAMS, BLOCKED_KEYWORDS,
    MANUAL_TIME_OVERRIDES
)

BDT = pytz.timezone(LOCAL_TZ)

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

_ACTIVE_RAPID_IDX = 0
_EXHAUSTED_RAPID_KEYS = set()
_ACTIVE_CRICAPI_IDX = 0
_EXHAUSTED_CRICAPI_KEYS = set()
_ACTIVE_ODDS_IDX = 0
_EXHAUSTED_ODDS_KEYS = set()

_ODDS_RUN_CACHE = {"loaded": False, "events": []}
_ESPN_FEED_CACHE = {"loaded": False, "items": [], "ok": False}
_CRICAPI_LIVE_CACHE = {"loaded": False, "matches": [], "hits": None}
_CRICSCORE_CACHE = {"loaded": False, "items": []}
_CB_LOOKUP_CACHE = {"loaded": False, "items": []}
_GEO_CACHE = {}

CORE_INTL_TEAMS = {
    "india", "australia", "england", "south africa", "new zealand",
    "pakistan", "bangladesh", "sri lanka", "west indies", "afghanistan",
    "ireland", "zimbabwe"
}

ASSOCIATE_INTL_TEAMS = {
    "nepal", "italy", "namibia", "uganda", "netherlands", "scotland",
    "uae", "united arab emirates", "oman", "usa", "united states", "canada",
    "hong kong", "png", "papua new guinea", "kenya", "malaysia", "qatar",
    "kuwait", "bahrain", "jersey", "bermuda", "tanzania", "nigeria", "thailand"
}

_FALLBACK_CITY_COORDS = {
    "nelson": (-41.3204, 173.2266),
    "saxton": (-41.3204, 173.2266),
    "bloemfontein": (-29.1173, 26.2089),
    "mangaung": (-29.1173, 26.2089),
    "potchefstroom": (-26.6967, 27.1008),
    "jb marks": (-26.6967, 27.1008),
    "kimberley": (-28.7383, 24.7567),
    "east london": (-33.0056, 27.9089),
    "buffalo park": (-33.0056, 27.9089),
    "benoni": (-26.1885, 28.3208),
    "paarl": (-33.7342, 18.9722),
    "gqeberha": (-33.9665, 25.6104),
    "port elizabeth": (-33.9665, 25.6104),
    "cape town": (-33.9707, 18.4685),
    "johannesburg": (-26.1318, 28.0575),
    "centurion": (-25.8603, 28.1956),
    "durban": (-29.8500, 31.0281),
    "pretoria": (-25.7479, 28.2293),
    "auckland": (-36.8749, 174.7448),
    "wellington": (-41.3002, 174.7803),
    "christchurch": (-43.5295, 172.6203),
    "hamilton": (-37.7867, 175.2747),
    "mount maunganui": (-37.6536, 176.1856),
    "tauranga": (-37.6878, 176.1651),
    "dunedin": (-45.8693, 170.5177),
    "napier": (-39.5019, 176.9125),
    "queenstown": (-45.0241, 168.7420),
    "kirtipur": (27.6789, 85.2869),
    "dominica": (15.3017, -61.3845),
    "roseau": (15.3017, -61.3845),
}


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

    sorted_keys = sorted(
        (k for k in VENUES_DB.keys() if k != "_default"),
        key=len,
        reverse=True
    )
    generic_words = {"oval", "park", "ground", "stadium", "arena", "field"}

    for key in sorted_keys:
        k_low = key.lower().strip()
        if not k_low:
            continue
        if k_low == "oval":
            if any(x in v_low for x in ("kennington", "kia oval", "london")) or v_low in ("oval", "the oval"):
                return VENUES_DB[key]
            continue
        if k_low in generic_words:
            continue
        if k_low in v_low:
            return VENUES_DB[key]

    default_v = dict(VENUES_DB.get("_default", {}))
    default_v["name"] = clean_v if clean_v else "Venue TBA"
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
    if any(k in blob for k in ["odi", "one day", "one-day", "list a", "50-over", "50 over"]):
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


def _has_team_from_set(text_low: str, team_set: set) -> bool:
    for team in team_set:
        if re.search(rf"\b{re.escape(team)}\b", text_low):
            return True
    return False


def is_allowed_tier1_match(series: str, desc: str, match_type: str, source_cat: str, t1: str = "", t2: str = "") -> bool:
    blob = f"{series} {desc} {t1} {t2}".lower()
    teams_blob = f"{t1} {t2}".lower()

    if any(bk in blob for bk in BLOCKED_KEYWORDS):
        return False

    if any(lk in blob for lk in MAJOR_LEAGUE_KEYWORDS):
        return True
    if any(ft in teams_blob for ft in MAJOR_FRANCHISE_TEAMS):
        return True

    if _has_team_from_set(teams_blob, CORE_INTL_TEAMS):
        return True

    if INCLUDE_ASSOCIATE_INTL:
        if _has_team_from_set(teams_blob, ASSOCIATE_INTL_TEAMS):
            return True
        if (match_type or "").lower() == "international" or source_cat == "international":
            return True

    return False


# ==================== ZERO-KEY ESPNCRICINFO PUBLIC FEED ====================

def _espn_get(url: str, params: dict = None) -> dict:
    try:
        res = requests.get(url, headers=_ESPN_HEADERS, params=params, timeout=12)
        if res.status_code == 200:
            return res.json()
        print(f"[ESPN Status] {url} -> {res.status_code}")
    except Exception as e:
        print(f"[ESPN Warn] {url}: {e}")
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
                    if "toss" in (n.get("text") or "").lower():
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
                                {
                                    "team": c_short,
                                    "team_full": c_full,
                                    "runs": r_val,
                                    "wickets": w_val,
                                    "overs": o_val
                                }
                            ))
                if period_items:
                    period_items.sort(key=lambda x: x[0])
                    innings = [x[1] for x in period_items]
                else:
                    innings.extend(_parse_score_string(competitors[0].get("score", ""), t1, t1_full))
                    innings.extend(_parse_score_string(competitors[1].get("score", ""), t2, t2_full))

                events_by_id[eid] = {
                    "espn_id": eid,
                    "series": series_name,
                    "desc": desc_txt,
                    "format": fmt,
                    "t1": t1,
                    "t2": t2,
                    "t1_full": t1_full,
                    "t2_full": t2_full,
                    "venue": venue_raw,
                    "start_ts": start_ts,
                    "status": status_txt,
                    "state": state_txt,
                    "match_ended": (state_txt == "Complete"),
                    "toss_note": toss_note,
                    "innings": innings
                }

    hs = _espn_get("https://hs-consumer-api.espncricinfo.com/v1/pages/matches/current", {"lang": "en", "latest": "true"})
    if hs:
        for m in hs.get("matches", []):
            eid = str(m.get("objectId") or m.get("scribeId") or "")
            if not eid or eid in events_by_id:
                continue
            teams = m.get("teams") or []
            if len(teams) < 2:
                continue
            tm1 = teams[0].get("team") or {}
            tm2 = teams[1].get("team") or {}
            t1_full = (tm1.get("longName") or tm1.get("name") or "").strip()
            t2_full = (tm2.get("longName") or tm2.get("name") or "").strip()
            t1 = (tm1.get("abbreviation") or _short_code(t1_full)).strip()
            t2 = (tm2.get("abbreviation") or _short_code(t2_full)).strip()

            start_ts = _parse_iso_ts(m.get("startTime") or "")
            s_obj = m.get("series") or {}
            series_name = (s_obj.get("longName") or s_obj.get("name") or "").strip()
            desc_txt = (m.get("title") or "").strip()
            fmt = detect_match_format(m.get("format", ""), series_name, desc_txt)

            st_raw = (m.get("state") or m.get("stage") or "PRE").upper()
            status_txt = m.get("statusText") or "Scheduled"
            state_txt = "Complete" if st_raw in ("POST", "FINISHED") else ("In Progress" if st_raw in ("LIVE", "RUNNING") else "Preview")

            g_obj = m.get("ground") or {}
            town_n = (g_obj.get("town") or {}).get("name", "")
            ctry_n = (g_obj.get("country") or {}).get("name", "")
            venue_raw = ", ".join(p for p in [g_obj.get("name", ""), town_n, ctry_n] if p)

            innings = []
            for idx_t, t_entry in enumerate(teams):
                sc_str = t_entry.get("score") or ""
                ov_str = t_entry.get("scoreInfo") or ""
                if sc_str:
                    comb = f"{sc_str} ({ov_str})" if ov_str else sc_str
                    innings.extend(_parse_score_string(comb, t1 if idx_t == 0 else t2, t1_full if idx_t == 0 else t2_full))

            events_by_id[eid] = {
                "espn_id": eid,
                "series": series_name,
                "desc": desc_txt,
                "format": fmt,
                "t1": t1,
                "t2": t2,
                "t1_full": t1_full,
                "t2_full": t2_full,
                "venue": venue_raw,
                "start_ts": start_ts,
                "status": status_txt,
                "state": state_txt,
                "match_ended": (state_txt == "Complete"),
                "toss_note": status_txt if ("chose to" in status_txt.lower() or "opt to" in status_txt.lower()) else "",
                "innings": innings
            }

    items = list(events_by_id.values())
    _ESPN_FEED_CACHE["loaded"] = True
    _ESPN_FEED_CACHE["items"] = items
    _ESPN_FEED_CACHE["ok"] = bool(sp or hs)
    print(f"[ESPNcricinfo Zero-Key] Loaded {len(items)} live/scheduled matches (ok={_ESPN_FEED_CACHE['ok']}).")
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


def _fetch_espn_match_summary(espn_id: str, t1: str, t2: str, t1_full: str, t2_full: str) -> dict:
    data = _espn_get("https://site.api.espn.com/apis/site/v2/sports/cricket/summary", {"event": espn_id})
    if not data:
        return {}

    header = data.get("header") or {}
    comps = header.get("competitions") or []
    comp = comps[0] if comps else {}
    st_obj = (comp.get("status") or {}).get("type") or {}
    st_state = (st_obj.get("state") or "").lower()
    completed = bool(st_obj.get("completed"))
    status_txt = st_obj.get("detail") or st_obj.get("description") or ""
    state_txt = "Complete" if (completed or st_state == "post") else ("In Progress" if st_state == "in" else "Preview")

    raw_fmt = ((comp.get("format") or {}).get("abbreviation") or "")
    fmt = detect_match_format(raw_fmt, header.get("season", {}).get("name", ""), "")

    toss_winner = ""
    toss_decision = ""
    for n in (comp.get("notes") or []):
        ntxt = n.get("text") or ""
        if "toss" in ntxt.lower():
            toss_winner, toss_decision = _extract_toss_from_status(ntxt)
            if toss_winner:
                break
    if not toss_winner and status_txt:
        toss_winner, toss_decision = _extract_toss_from_status(status_txt)

    innings = []
    period_items = []
    competitors = comp.get("competitors") or []
    for idx_c, c_item in enumerate(competitors):
        c_team = c_item.get("team") or {}
        c_full = (c_team.get("displayName") or "").strip()
        c_short = (c_team.get("abbreviation") or "").strip()
        if t1_full and _team_matches(t1_full, c_full):
            c_short, c_full = t1, t1_full
        elif t2_full and _team_matches(t2_full, c_full):
            c_short, c_full = t2, t2_full

        for ls in (c_item.get("linescores") or []):
            if ls.get("runs") is not None or ls.get("value") is not None:
                r_val = int(ls.get("runs") if ls.get("runs") is not None else (ls.get("value") or 0))
                w_val = int(ls.get("wickets") if ls.get("wickets") is not None else 10)
                o_val = float(ls.get("overs") or 0.0)
                if r_val == 0 and w_val == 0:
                    continue
                period_items.append((
                    int(ls.get("period", idx_c + 1) or (idx_c + 1)),
                    {
                        "team": c_short or "BAT",
                        "team_full": c_full or "Team",
                        "runs": r_val,
                        "wickets": w_val,
                        "overs": o_val
                    }
                ))
    if period_items:
        period_items.sort(key=lambda x: x[0])
        innings = [x[1] for x in period_items]

    xi_team1 = []
    xi_team2 = []
    for r_grp in (data.get("rosters") or []):
        r_team = (r_grp.get("team") or {}).get("displayName") or ""
        players = []
        for entry in (r_grp.get("roster") or []):
            ath = entry.get("athlete") or {}
            p_name = ath.get("displayName") or ath.get("fullName")
            if p_name:
                players.append(p_name)
        if players:
            if t1_full and _team_matches(t1_full, r_team):
                xi_team1 = players[:11]
            elif t2_full and _team_matches(t2_full, r_team):
                xi_team2 = players[:11]
            elif not xi_team1:
                xi_team1 = players[:11]
            else:
                xi_team2 = players[:11]

    return {
        "toss_winner": toss_winner,
        "toss_decision": toss_decision,
        "status": status_txt,
        "state": state_txt,
        "match_ended": (state_txt == "Complete"),
        "innings": innings,
        "xi_t1": xi_team1,
        "xi_t2": xi_team2,
        "resolved_format": fmt
    }


# ==================== OPTIONAL MULTI-KEY FALLBACKS (RAPIDAPI / CRICAPI / ODDS) ====================

def _has_active_rapid_key() -> bool:
    return any(k not in _EXHAUSTED_RAPID_KEYS for k in RAPIDAPI_KEYS)


def _rapid_get(host: str, path: str, params: dict = None) -> dict:
    global _ACTIVE_RAPID_IDX
    if not RAPIDAPI_KEYS or not _has_active_rapid_key():
        return {}

    total_keys = len(RAPIDAPI_KEYS)
    for _ in range(total_keys):
        idx = _ACTIVE_RAPID_IDX % total_keys
        key = RAPIDAPI_KEYS[idx]
        if key in _EXHAUSTED_RAPID_KEYS:
            _ACTIVE_RAPID_IDX = (idx + 1) % total_keys
            continue

        key_tag = f"Key#{idx + 1}"
        url = f"https://{host}{path}"
        headers = {
            "x-rapidapi-key": key,
            "x-rapidapi-host": host
        }
        try:
            time.sleep(0.35)
            res = requests.get(url, headers=headers, params=params, timeout=15)
            if res.status_code == 200:
                return res.json()
            print(f"[RapidAPI {key_tag} Status] {host}{path} -> {res.status_code}")
            if res.status_code in (401, 403, 429):
                _EXHAUSTED_RAPID_KEYS.add(key)
                _ACTIVE_RAPID_IDX = (idx + 1) % total_keys
                if _has_active_rapid_key():
                    continue
                return {}
            return {}
        except Exception as e:
            print(f"[RapidAPI {key_tag} Warn] {host}{path}: {e}")
            return {}
    return {}


def _has_active_cricapi_key() -> bool:
    return any(k not in _EXHAUSTED_CRICAPI_KEYS for k in CRICAPI_KEYS)


def _cricapi_get(endpoint: str, params: dict = None) -> dict:
    global _ACTIVE_CRICAPI_IDX
    if not CRICAPI_KEYS or not _has_active_cricapi_key():
        return {}

    total_keys = len(CRICAPI_KEYS)
    for _ in range(total_keys):
        idx = _ACTIVE_CRICAPI_IDX % total_keys
        key = CRICAPI_KEYS[idx]
        if key in _EXHAUSTED_CRICAPI_KEYS:
            _ACTIVE_CRICAPI_IDX = (idx + 1) % total_keys
            continue

        key_tag = f"Key#{idx + 1}"
        url = f"https://api.cricapi.com/v1/{endpoint}"
        q = {"apikey": key}
        if params:
            q.update(params)

        try:
            res = requests.get(url, params=q, timeout=15)
            if res.status_code == 200:
                body = res.json()
                info = body.get("info") or {}
                hits_today = info.get("hitsToday")
                if hits_today is not None:
                    _CRICAPI_LIVE_CACHE["hits"] = f"{key_tag}: {hits_today}/100"

                if body.get("status") == "success":
                    if hits_today is not None and int(hits_today) >= 98 and total_keys > 1:
                        _EXHAUSTED_CRICAPI_KEYS.add(key)
                        _ACTIVE_CRICAPI_IDX = (idx + 1) % total_keys
                    return body

                reason = str(body.get("reason") or "Unknown")
                r_low = reason.lower()
                print(f"[CricAPI {key_tag} Reason] {endpoint}: {reason}")
                if any(w in r_low for w in ["block", "exceed", "limit", "invalid", "apikey", "hit", "inactive", "subscription"]):
                    _EXHAUSTED_CRICAPI_KEYS.add(key)
                    _ACTIVE_CRICAPI_IDX = (idx + 1) % total_keys
                    if _has_active_cricapi_key():
                        continue
                return {}
            else:
                if res.status_code in (401, 403, 429):
                    _EXHAUSTED_CRICAPI_KEYS.add(key)
                    _ACTIVE_CRICAPI_IDX = (idx + 1) % total_keys
                    continue
                return {}
        except Exception as e:
            print(f"[CricAPI {key_tag} Warn] {endpoint}: {e}")
            return {}

    return {}


def _get_cricapi_current_matches(force_refresh: bool = False) -> list:
    if not _has_active_cricapi_key():
        return []
    if _CRICAPI_LIVE_CACHE["loaded"] and not force_refresh:
        return _CRICAPI_LIVE_CACHE["matches"]
    body = _cricapi_get("currentMatches", {"offset": 0})
    items = body.get("data") or []
    _CRICAPI_LIVE_CACHE["loaded"] = True
    _CRICAPI_LIVE_CACHE["matches"] = items if isinstance(items, list) else []
    return _CRICAPI_LIVE_CACHE["matches"]


def _get_cricapi_cricscore(force_refresh: bool = False) -> list:
    if not _has_active_cricapi_key():
        return []
    if _CRICSCORE_CACHE["loaded"] and not force_refresh:
        return _CRICSCORE_CACHE["items"]
    body = _cricapi_get("cricScore")
    items = body.get("data") or []
    _CRICSCORE_CACHE["loaded"] = True
    _CRICSCORE_CACHE["items"] = items if isinstance(items, list) else []
    return _CRICSCORE_CACHE["items"]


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
                    print(f"[Odds API Rotate] {key_tag} low ({rem} left) — next call will use Key#{_ACTIVE_ODDS_IDX + 1}.")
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
        return keys[:6]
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
        data = _odds_get(
            f"sports/{skey}/odds/",
            {"regions": "uk,au", "markets": "h2h", "oddsFormat": "decimal"}
        )
        if isinstance(data, list):
            all_events.extend(data)

    _ODDS_RUN_CACHE["loaded"] = True
    _ODDS_RUN_CACHE["events"] = all_events
    print(f"[Odds API] Loaded {len(all_events)} events across {len(sport_keys)} active cricket keys (Keys={len(ODDS_API_KEYS)}).")
    return all_events


def _squad_tier_tag(name: str) -> str:
    """Separates Senior teams from A-teams, Lions, XI, and U19 squads."""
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

    t_tier = _squad_tier_tag(t_low)
    c_tier = _squad_tier_tag(c_low)
    if t_tier != c_tier:
        return False

    if t_low == c_low:
        return True
    t_toks = _team_tokens(t_low)
    c_toks = _team_tokens(c_low)
    if t_toks and c_toks and (t_toks & c_toks):
        return True
    return False


def _pair_key(t1_full: str, t2_full: str, fmt: str = "") -> tuple:
    k1 = f"{'_'.join(sorted(_team_tokens(t1_full)))}_{_squad_tier_tag(t1_full)}"
    k2 = f"{'_'.join(sorted(_team_tokens(t2_full)))}_{_squad_tier_tag(t2_full)}"
    w_tag = "W" if ("women" in f"{t1_full} {t2_full}".lower()) else "M"
    return tuple(sorted([k1, k2])) + (w_tag, fmt or "ANY")


def _parse_cricapi_ts(cm: dict) -> int:
    dt_str = (cm.get("dateTimeGMT") or "").strip().replace("Z", "").replace(" ", "T")
    if dt_str:
        try:
            dt_utc = datetime.fromisoformat(dt_str).replace(tzinfo=timezone.utc)
            return int(dt_utc.timestamp())
        except Exception:
            pass
    return 0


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


def _resolve_exact_start_ts(
    raw_ts: int,
    cid: str,
    t1_full: str,
    t2_full: str,
    cricscore_by_id: dict,
    opening_events: list
) -> int:
    blob = f"{t1_full} {t2_full}".lower()
    raw_date = datetime.fromtimestamp(raw_ts, tz=timezone.utc).astimezone(BDT).strftime("%Y-%m-%d")
    for kw, dt_str in (MANUAL_TIME_OVERRIDES or {}).items():
        if kw.lower() in blob:
            try:
                dt_local = BDT.localize(datetime.strptime(dt_str.strip(), "%Y-%m-%d %H:%M"))
                if dt_local.strftime("%Y-%m-%d") == raw_date:
                    print(f"[Time Fix] {t1_full} vs {t2_full}: Applied manual time {dt_str} BDT.")
                    return int(dt_local.timestamp())
            except Exception:
                pass

    odds_ts = _find_odds_commence_ts(opening_events, t1_full, t2_full, raw_ts)
    if odds_ts:
        if _is_placeholder_utc_midnight(raw_ts) or abs(odds_ts - raw_ts) >= 900:
            print(f"[Time Fix] {t1_full} vs {t2_full}: Synced exact start time from Odds API.")
            return odds_ts

    if _is_placeholder_utc_midnight(raw_ts) and cid and cid in cricscore_by_id:
        cs_ts = _parse_cricapi_ts(cricscore_by_id[cid])
        if cs_ts and not _is_placeholder_utc_midnight(cs_ts):
            return cs_ts

    return raw_ts


def _is_same_match_window(cand_ts: int, expected_ts: int, fmt: str) -> bool:
    if not cand_ts or not expected_ts:
        return False
    if _is_placeholder_utc_midnight(cand_ts):
        return abs(cand_ts - expected_ts) <= 64800
    max_diff = 86400 if fmt == "TEST" else 14400
    return abs(cand_ts - expected_ts) <= max_diff


def _match_event_odds(events: list, t1_full: str, t2_full: str, expected_start_ts: int = 0) -> tuple:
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
            outcomes = bms[0].get("markets", [{}])[0].get("outcomes", [])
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
                    return o1, o2, o_draw, bms[0].get("title", "TheOddsAPI")
    return None, None, None, "None"


def _short_code(full_name: str, team_info: list = None) -> str:
    for ti in (team_info or []):
        if _team_matches(full_name, ti.get("name", "")) and ti.get("shortname"):
            return str(ti["shortname"]).strip()
    words = [w for w in re.findall(r"[A-Za-z]+", full_name) if w.lower() not in {"the", "of"}]
    if len(words) >= 2:
        return "".join(w[0] for w in words[:3]).upper()
    return full_name[:3].upper() if full_name else "TBA"


def _split_cricscore_team(raw: str) -> tuple[str, str]:
    txt = (raw or "").strip()
    m = re.search(r"\[([^\]]+)\]", txt)
    short = m.group(1).strip() if m else ""
    full = re.sub(r"\s*\[[^\]]+\]", "", txt).strip()
    if not short:
        short = _short_code(full)
    return full, short


def _is_relevant_today(start_ts: int, fmt: str, state_txt: str, status_txt: str, today_str: str, now_ts: int) -> bool:
    start_bdt = datetime.fromtimestamp(start_ts, tz=timezone.utc).astimezone(BDT)
    if start_bdt.strftime("%Y-%m-%d") == today_str:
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
    toss_before = WOMENS_TOSS_BEFORE_START if womens else MENS_TOSS_BEFORE_START
    toss_ts = start_ts - (toss_before * 60)
    pre_toss_ts = toss_ts - (PRE_TOSS_LEAD_MINS * 60)

    toss_bdt = datetime.fromtimestamp(toss_ts, tz=timezone.utc).astimezone(BDT)
    pre_toss_bdt = datetime.fromtimestamp(pre_toss_ts, tz=timezone.utc).astimezone(BDT)

    st_low = f"{state_txt} {status_txt}".lower()
    if any(k in st_low for k in ["complete", "result", "won by", "abandon", "no result", "tied", "match drawn"]):
        live_badge = "COMPLETED"
    elif any(k in st_low for k in ["in progress", "live", "toss", "innings break", "stumps", "lunch", "tea", "opt to", "chose to", "elected to"]) or now_ts >= toss_ts:
        live_badge = "LIVE"
    else:
        live_badge = "UPCOMING"

    open_o1, open_o2, open_draw, _ = _match_event_odds(opening_events, t1_full, t2_full, expected_start_ts=start_ts)
    par_val = compute_format_par(venue_obj, fmt, womens)
    chase_val = int(venue_obj["women_chase"] if womens else venue_obj["men_chase"])

    return {
        "match_id": match_id,
        "espn_id": espn_id,
        "cb_id": cb_id,
        "cricapi_id": cricapi_id,
        "series": series or "International / Franchise",
        "desc": desc,
        "format": fmt,
        "is_womens": womens,
        "category": "Women's" if womens else "Men's",
        "live_badge": live_badge,
        "t1": t1,
        "t2": t2,
        "t1_full": t1_full,
        "t2_full": t2_full,
        "venue": venue_obj["name"],
        "par_score": par_val,
        "chase_pct": chase_val,
        "pitch": venue_obj["pitch"],
        "lat": venue_obj["lat"],
        "lon": venue_obj["lon"],
        "start_ts": start_ts,
        "time_tba": _is_placeholder_utc_midnight(start_ts),
        "match_date_bdt": start_bdt.strftime("%Y-%m-%d"),
        "toss_ts": toss_ts,
        "pre_toss_ts": pre_toss_ts,
        "start_bdt": start_bdt.strftime("%I:%M %p"),
        "toss_bdt": toss_bdt.strftime("%I:%M %p"),
        "pre_toss_bdt": pre_toss_bdt.strftime("%I:%M %p"),
        "open_t1_odds": open_o1,
        "open_t2_odds": open_o2,
        "open_draw_odds": open_draw,
        "status": status_txt or "Scheduled",
        "state": state_txt or "Preview",
        "pre_toss_sent": False,
        "post_toss_sent": False,
        "real_toss_confirmed": False,
        "session_sent": False,
        "mid_session_sent": False,
        "innings_sent": False,
        "chase_sent": False,
        "post_match_sent": False,
        "test_innings_notified": 0,
        "test_last_stumps_date": "",
        "test_4th_target_sent": False,
        "sniper_fired": False,
        "sniper_pick": None,
        "sniper_odds": None,
        "sniper_prob": None,
        "sniper_units": 0.0,
        "last_poll_ts": 0,
        "last_inn_count": 0,
        "last_overs": 0.0
    }


def _find_matching_cricapi_by_time(candidates: list, target_ts: int, fmt: str) -> dict:
    for cand in candidates:
        c_ts = _parse_cricapi_ts(cand)
        if _is_same_match_window(c_ts, target_ts, fmt):
            return cand
    return {}


def _get_cricbuzz_lookup_items() -> list:
    if _CB_LOOKUP_CACHE["loaded"]:
        return _CB_LOOKUP_CACHE["items"]
    if not _has_active_rapid_key():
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


def fetch_todays_matches() -> tuple[list, dict]:
    now_bdt = datetime.now(BDT)
    today_str = now_bdt.strftime("%Y-%m-%d")
    now_ts = int(time.time())

    espn_items = _get_espn_events(force_refresh=True)
    espn_ok = _ESPN_FEED_CACHE["ok"]

    cricbuzz_ok = False
    cricapi_ok = False
    cricapi_by_id = {}
    cricapi_by_pair_list = {}
    cricscore_items = []
    cricscore_by_id = {}

    if _has_active_cricapi_key():
        cur_list = _get_cricapi_current_matches(force_refresh=True)
        cricscore_items = _get_cricapi_cricscore(force_refresh=True)
        cricscore_by_id = {str(cs.get("id")): cs for cs in cricscore_items if cs.get("id")}
        if cur_list or cricscore_items:
            cricapi_ok = True
        for cm in list(cur_list):
            cid = str(cm.get("id") or "")
            if cid and cid not in cricapi_by_id:
                cricapi_by_id[cid] = cm
                teams = cm.get("teams") or []
                if len(teams) >= 2:
                    fmt_c = detect_match_format(cm.get("matchType", ""), cm.get("name", ""))
                    pk = _pair_key(teams[0], teams[1], fmt_c)
                    cricapi_by_pair_list.setdefault(pk, []).append(cm)

    opening_events = fetch_all_opening_odds()
    seen_match_keys = set()
    todays_list = []

    for ev in espn_items:
        eid = str(ev.get("espn_id") or "")
        start_ts = int(ev.get("start_ts") or 0)
        if not eid or not start_ts:
            continue

        t1 = ev["t1"]
        t2 = ev["t2"]
        t1_full = ev["t1_full"]
        t2_full = ev["t2_full"]
        series = ev.get("series", "")
        desc = ev.get("desc", "")
        fmt = ev.get("format", "T20")
        state_txt = ev.get("state", "Preview")
        status_txt = ev.get("status", "Scheduled")

        if not _is_relevant_today(start_ts, fmt, state_txt, status_txt, today_str, now_ts):
            continue
        if not is_allowed_tier1_match(series, desc, "", "", t1_full, t2_full):
            continue

        pk = _pair_key(t1_full, t2_full, fmt)
        linked_ca = _find_matching_cricapi_by_time(cricapi_by_pair_list.get(pk, []), start_ts, fmt)
        cid = str(linked_ca.get("id") or "")
        start_ts = _resolve_exact_start_ts(start_ts, cid, t1_full, t2_full, cricscore_by_id, opening_events)

        if not _is_relevant_today(start_ts, fmt, state_txt, status_txt, today_str, now_ts):
            continue

        date_key = pk + (datetime.fromtimestamp(start_ts, tz=timezone.utc).astimezone(BDT).strftime("%Y-%m-%d"),)
        if date_key in seen_match_keys:
            continue
        seen_match_keys.add(date_key)

        womens = is_womens_fixture(series, desc, t1_full, t2_full)
        todays_list.append(_build_match_record(
            match_id=f"espn_{eid}",
            espn_id=eid,
            cb_id="",
            cricapi_id=cid,
            series=series,
            desc=desc,
            fmt=fmt,
            womens=womens,
            t1=t1,
            t2=t2,
            t1_full=t1_full,
            t2_full=t2_full,
            venue_raw=ev.get("venue", ""),
            start_ts=start_ts,
            status_txt=status_txt,
            state_txt=state_txt,
            opening_events=opening_events,
            now_ts=now_ts
        ))

    if _has_active_rapid_key():
        for endpoint in ["/matches/v1/live", "/matches/v1/upcoming"]:
            data = _rapid_get(CRICBUZZ_HOST, endpoint)
            if data:
                cricbuzz_ok = True
            for tm in data.get("typeMatches", []):
                m_type = tm.get("matchType", "")
                for sm in tm.get("seriesMatches", []):
                    wrapper = sm.get("seriesAdWrapper") or sm
                    s_name = wrapper.get("seriesName", "")
                    for m in wrapper.get("matches", []):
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
                        if not _is_relevant_today(start_ts, fmt, state_txt, status_txt, today_str, now_ts):
                            continue
                        t1 = info.get("team1", {}).get("teamSName") or info.get("team1", {}).get("teamName", "Team A")
                        t2 = info.get("team2", {}).get("teamSName") or info.get("team2", {}).get("teamName", "Team B")
                        t1_full = info.get("team1", {}).get("teamName", t1)
                        t2_full = info.get("team2", {}).get("teamName", t2)
                        if not is_allowed_tier1_match(series, desc, m_type, "", t1_full, t2_full):
                            continue
                        pk = _pair_key(t1_full, t2_full, fmt)
                        date_key = pk + (datetime.fromtimestamp(start_ts, tz=timezone.utc).astimezone(BDT).strftime("%Y-%m-%d"),)
                        if date_key in seen_match_keys:
                            continue
                        seen_match_keys.add(date_key)
                        v_info = info.get("venueInfo") or {}
                        venue_raw = ", ".join(p for p in [v_info.get("ground", ""), v_info.get("city", "")] if p)
                        womens = is_womens_fixture(series, desc, t1_full, t2_full)
                        todays_list.append(_build_match_record(
                            match_id=mid, cb_id=mid, cricapi_id="",
                            series=series, desc=desc, fmt=fmt, womens=womens,
                            t1=t1, t2=t2, t1_full=t1_full, t2_full=t2_full,
                            venue_raw=venue_raw, start_ts=start_ts,
                            status_txt=status_txt, state_txt=state_txt,
                            opening_events=opening_events, now_ts=now_ts
                        ))

    for cs in cricscore_items:
        cid = str(cs.get("id") or "")
        start_ts = _parse_cricapi_ts(cs)
        if not cid or not start_ts:
            continue
        t1_full, t1 = _split_cricscore_team(cs.get("t1", ""))
        t2_full, t2 = _split_cricscore_team(cs.get("t2", ""))
        if not t1_full or not t2_full:
            continue
        series_name = (cs.get("series") or "").strip()
        fmt = detect_match_format(cs.get("matchType", ""), series_name)
        ms = (cs.get("ms") or "").lower()
        state_txt = "Complete" if ms == "result" else ("In Progress" if ms == "live" else "Preview")
        status_txt = cs.get("status", "Scheduled")
        if not _is_relevant_today(start_ts, fmt, state_txt, status_txt, today_str, now_ts):
            continue
        if not is_allowed_tier1_match(series_name, "", "", "", t1_full, t2_full):
            continue
        start_ts = _resolve_exact_start_ts(start_ts, cid, t1_full, t2_full, cricscore_by_id, opening_events)
        pk = _pair_key(t1_full, t2_full, fmt)
        date_key = pk + (datetime.fromtimestamp(start_ts, tz=timezone.utc).astimezone(BDT).strftime("%Y-%m-%d"),)
        if date_key in seen_match_keys:
            continue
        seen_match_keys.add(date_key)
        womens = is_womens_fixture(series_name, "", t1_full, t2_full)
        todays_list.append(_build_match_record(
            match_id=cid, cb_id="", cricapi_id=cid,
            series=series_name or f"{fmt} Series", desc=series_name, fmt=fmt, womens=womens,
            t1=t1, t2=t2, t1_full=t1_full, t2_full=t2_full,
            venue_raw="", start_ts=start_ts,
            status_txt=status_txt, state_txt=state_txt,
            opening_events=opening_events, now_ts=now_ts
        ))

    todays_list.sort(key=lambda x: x["start_ts"])
    health = {
        "cricbuzz": bool(espn_ok or cricbuzz_ok or cricapi_ok),
        "cricapi": bool(espn_ok or cricapi_ok),
        "backup": True
    }
    print(f"[Zero-Key Schedule] Found {len(todays_list)} matches (ESPN={espn_ok}, Cricbuzz={cricbuzz_ok}, CricAPI={cricapi_ok}).")
    return todays_list, health


def _parse_cricapi_innings(cm: dict, t1: str, t2: str, t1_full: str, t2_full: str) -> list:
    innings_data = []
    for sc in (cm.get("score") or []):
        inn_label = sc.get("inning", "")
        clean_team = re.sub(r"\s+inning.*$", "", inn_label, flags=re.IGNORECASE).strip()
        if t1_full and _team_matches(t1_full, clean_team):
            short_t, full_t = t1, t1_full
        elif t2_full and _team_matches(t2_full, clean_team):
            short_t, full_t = t2, t2_full
        else:
            short_t, full_t = (clean_team[:4].upper() if clean_team else "BAT"), (clean_team or "Team")

        innings_data.append({
            "team": short_t,
            "team_full": full_t,
            "runs": int(sc.get("r", 0) or 0),
            "wickets": int(sc.get("w", 0) or 0),
            "overs": float(sc.get("o", 0.0) or 0.0)
        })
    return innings_data


def _parse_cricscore_innings(cs: dict, t1: str, t2: str, t1_full: str, t2_full: str) -> list:
    innings_data = []
    for s_txt, short_t, full_t in [(cs.get("t1s", ""), t1, t1_full), (cs.get("t2s", ""), t2, t2_full)]:
        if not s_txt:
            continue
        m = re.search(r"(\d+)(?:/(\d+))?\s*\(([\d.]+)", str(s_txt))
        if m:
            innings_data.append({
                "team": short_t,
                "team_full": full_t,
                "runs": int(m.group(1)),
                "wickets": int(m.group(2)) if m.group(2) is not None else 10,
                "overs": float(m.group(3))
            })
    return innings_data


def _extract_toss_from_status(status: str) -> tuple[str, str]:
    if not status:
        return "", ""
    m_toss = re.search(
        r"(.+?)\s+(?:won the toss and\s+)?(?:opt|opted|chose|elected)\s+to\s+(bat|bowl|field)",
        status,
        re.IGNORECASE
    )
    if m_toss:
        winner = re.sub(r"\s*,\s*$", "", m_toss.group(1)).strip()
        dec = m_toss.group(2).strip().lower()
        if dec == "field":
            dec = "bowl"
        return winner, dec
    return "", ""


def fetch_match_center(
    match_id: str,
    cb_id: str = "",
    cricapi_id: str = "",
    need_xi: bool = False,
    t1: str = "",
    t2: str = "",
    t1_full: str = "",
    t2_full: str = "",
    expected_start_ts: int = 0,
    expected_format: str = "T20"
) -> dict:
    now_ts = int(time.time())
    toss_winner = ""
    toss_decision = ""
    status = ""
    state = ""
    innings_data = []
    xi_team1 = []
    xi_team2 = []
    match_ended = False
    resolved_format = expected_format

    if not need_xi and expected_start_ts and now_ts < (expected_start_ts + 180):
        return {
            "toss_winner": "",
            "toss_decision": "",
            "status": "Waiting for first ball",
            "state": "Preview",
            "match_ended": False,
            "innings": [],
            "xi_t1": [],
            "xi_t2": [],
            "squad_ready": False,
            "resolved_cb_id": cb_id,
            "resolved_format": resolved_format
        }

    raw_espn_id = match_id.replace("espn_", "") if str(match_id).startswith("espn_") else ""
    espn_ev = _find_espn_event(raw_espn_id, t1, t2, t1_full, t2_full, expected_start_ts)
    if espn_ev:
        raw_espn_id = str(espn_ev.get("espn_id") or raw_espn_id)
        status = espn_ev.get("status") or status
        state = espn_ev.get("state") or state
        match_ended = bool(espn_ev.get("match_ended"))
        if espn_ev.get("format") == "TEST":
            resolved_format = "TEST"
        if espn_ev.get("innings"):
            innings_data = espn_ev["innings"]
        if espn_ev.get("toss_note"):
            toss_winner, toss_decision = _extract_toss_from_status(espn_ev["toss_note"])
        if not toss_winner and status:
            toss_winner, toss_decision = _extract_toss_from_status(status)

    if raw_espn_id and (need_xi or not innings_data or not toss_winner or match_ended):
        espn_sum = _fetch_espn_match_summary(raw_espn_id, t1, t2, t1_full, t2_full)
        if espn_sum:
            if espn_sum.get("toss_winner"):
                toss_winner = espn_sum["toss_winner"]
                toss_decision = espn_sum["toss_decision"]
            if espn_sum.get("status"):
                status = espn_sum["status"]
            if espn_sum.get("state"):
                state = espn_sum["state"]
            if espn_sum.get("match_ended"):
                match_ended = True
            if espn_sum.get("resolved_format") == "TEST":
                resolved_format = "TEST"
            if espn_sum.get("innings"):
                innings_data = espn_sum["innings"]
            if espn_sum.get("xi_t1"):
                xi_team1 = espn_sum["xi_t1"]
            if espn_sum.get("xi_t2"):
                xi_team2 = espn_sum["xi_t2"]

    if (not innings_data or not toss_winner) and _has_active_cricapi_key():
        ca_match = None
        cur_matches = _get_cricapi_current_matches()
        if cricapi_id:
            for cm in cur_matches:
                if str(cm.get("id")) == str(cricapi_id):
                    ca_match = cm
                    break
        if ca_match:
            status = ca_match.get("status") or status
            if ca_match.get("matchEnded"):
                match_ended = True
                state = "Complete"
            if not innings_data:
                innings_data = _parse_cricapi_innings(ca_match, t1, t2, t1_full, t2_full)
            if not toss_winner:
                toss_winner, toss_decision = _extract_toss_from_status(status)

        if not innings_data and not match_ended:
            for cs in _get_cricapi_cricscore():
                matched = False
                if cricapi_id and str(cs.get("id")) == str(cricapi_id):
                    matched = True
                elif expected_start_ts and t1_full and t2_full:
                    ct1, _ = _split_cricscore_team(cs.get("t1", ""))
                    ct2, _ = _split_cricscore_team(cs.get("t2", ""))
                    if (
                        (_team_matches(t1_full, ct1) and _team_matches(t2_full, ct2))
                        or (_team_matches(t1_full, ct2) and _team_matches(t2_full, ct1))
                    ) and _is_same_match_window(_parse_cricapi_ts(cs), expected_start_ts, expected_format):
                        matched = True
                if matched:
                    status = cs.get("status") or status
                    if (cs.get("ms") or "").lower() == "result":
                        match_ended = True
                        state = "Complete"
                    if not innings_data:
                        innings_data = _parse_cricscore_innings(cs, t1, t2, t1_full, t2_full)
                    if not toss_winner:
                        toss_winner, toss_decision = _extract_toss_from_status(status)
                    break

    effective_cb_id = cb_id or (match_id if str(match_id).isdigit() else "")
    if (not innings_data or not toss_winner) and _has_active_rapid_key():
        if not effective_cb_id:
            cb_info = _find_cricbuzz_match_info(t1, t2, t1_full, t2_full, expected_start_ts)
            if cb_info:
                effective_cb_id = str(cb_info.get("matchId") or "")
        if effective_cb_id:
            info = _rapid_get(CRICBUZZ_HOST, f"/mcenter/v1/{effective_cb_id}")
            mheader = info.get("matchHeader") or {}
            toss_res = mheader.get("tossResults") or info.get("tossResults") or {}
            if not toss_winner and toss_res.get("tossWinnerName"):
                toss_winner = toss_res.get("tossWinnerName", "")
                toss_decision = (toss_res.get("decision") or "").lower()
            if mheader.get("status") or info.get("status"):
                status = mheader.get("status") or info.get("status")
            if mheader.get("state") or info.get("state"):
                state = mheader.get("state") or info.get("state")
                if "complete" in state.lower():
                    match_ended = True

    if not toss_winner and status:
        toss_winner, toss_decision = _extract_toss_from_status(status)

    return {
        "toss_winner": toss_winner,
        "toss_decision": toss_decision,
        "status": status,
        "state": state,
        "match_ended": match_ended,
        "innings": innings_data,
        "xi_t1": xi_team1,
        "xi_t2": xi_team2,
        "squad_ready": bool(toss_winner or xi_team1 or innings_data),
        "resolved_cb_id": effective_cb_id,
        "resolved_format": resolved_format
    }


def fetch_weather_dew(lat: float, lon: float, target_ts: int, is_test: bool = False) -> dict:
    days = 5 if is_test else 2
    url = (
        f"https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}"
        f"&hourly=temperature_2m,relative_humidity_2m,dew_point_2m,precipitation_probability"
        f"&forecast_days={days}&timezone=UTC"
    )
    try:
        res = requests.get(url, timeout=12)
        if res.status_code == 200:
            hourly = res.json().get("hourly", {})
            times = hourly.get("time", [])
            rains = hourly.get("precipitation_probability", [])
            target_hour = datetime.fromtimestamp(target_ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:00")
            idx = times.index(target_hour) if target_hour in times else 0
            temp = hourly["temperature_2m"][idx]
            hum = hourly["relative_humidity_2m"][idx]
            dew = hourly["dew_point_2m"][idx]
            rain = rains[idx] if idx < len(rains) else 0
            spread = round(max(0.5, temp - dew), 1)

            if spread <= 2.5 and hum >= 75:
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
                "ok": True,
                "temp": temp,
                "humidity": hum,
                "dew_point": dew,
                "dew_spread": spread,
                "rain_pct": rain,
                "dew_tag": dew_tag,
                "test_rain_days": rain_days
            }
    except Exception as e:
        print(f"[Weather Warn] {e}")

    return {
        "ok": False,
        "temp": 26,
        "humidity": 65,
        "dew_point": 18.5,
        "dew_spread": 3.5,
        "rain_pct": 0,
        "dew_tag": "Moderate Dew",
        "test_rain_days": 0
    }


def fetch_market_odds(t1_full: str, t2_full: str, include_odds_api: bool = True, expected_start_ts: int = 0) -> dict:
    result = {
        "odds_available": False,
        "source": "None",
        "t1_odds": None,
        "t2_odds": None,
        "draw_odds": None
    }

    if include_odds_api:
        events = fetch_all_opening_odds()
        o1, o2, o_draw, src = _match_event_odds(events, t1_full, t2_full, expected_start_ts=expected_start_ts)
        if o1 and o2:
            result.update({
                "odds_available": True,
                "source": src,
                "t1_odds": o1,
                "t2_odds": o2,
                "draw_odds": o_draw
            })

    return result