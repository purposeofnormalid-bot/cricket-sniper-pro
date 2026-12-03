import json
import re
import time
from datetime import datetime, timezone
import pytz
import requests
from config import (
    RAPIDAPI_KEY, CRICAPI_KEY, ODDS_API_KEY,
    CRICBUZZ_HOST, CRICLINE_HOST,
    LOCAL_TZ, MENS_TOSS_BEFORE_START, WOMENS_TOSS_BEFORE_START,
    PRE_TOSS_LEAD_MINS, INCLUDE_ASSOCIATE_INTL,
    MAJOR_LEAGUE_KEYWORDS, MAJOR_FRANCHISE_TEAMS, BLOCKED_KEYWORDS
)

BDT = pytz.timezone(LOCAL_TZ)

# একই রানে অযথা বাড়তি কল বাঁচানোর জন্য ইন-মেমোরি ক্যাশ ও রেট-লিমিট ফ্ল্যাগ
_RAPID_BLOCKED = False
_ODDS_RUN_CACHE = {"loaded": False, "events": []}
_CRICAPI_LIVE_CACHE = {"loaded": False, "matches": [], "hits": None}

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
                "pitch": "Balanced T20 Surface",
                "lat": 23.8069, "lon": 90.3636
            }
        }


VENUES_DB = load_venues()


def match_venue(venue_text: str) -> dict:
    clean_v = (venue_text or "").strip()
    v_low = clean_v.lower()
    for key, data in VENUES_DB.items():
        if key != "_default" and key in v_low:
            return data
    default_v = dict(VENUES_DB.get("_default", {}))
    default_v["name"] = clean_v if clean_v else "Venue TBA"
    return default_v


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
    """International, A-Tours, Major Franchises এবং (সুইচ অন থাকলে) Associate International অনুমোদন করে।"""
    blob = f"{series} {desc} {t1} {t2}".lower()

    if any(bk in blob for bk in BLOCKED_KEYWORDS):
        return False

    if any(lk in blob for lk in MAJOR_LEAGUE_KEYWORDS):
        return True

    if any(ft in blob for ft in MAJOR_FRANCHISE_TEAMS):
        return True

    # সিনিয়র বা A-টিম আন্তর্জাতিক ম্যাচ (যেমন: Bangladesh vs South Africa, India A Women vs England A Women)
    if _has_team_from_set(blob, CORE_INTL_TEAMS):
        return True

    # Associate International ম্যাচ (যেমন: Italy vs Nepal, Namibia vs Uganda)
    if INCLUDE_ASSOCIATE_INTL and _has_team_from_set(blob, ASSOCIATE_INTL_TEAMS):
        return True

    m_type = (match_type or "").lower()
    intl_hints = ["tour of", "world cup", "champions trophy", "asia cup", "ashes", "tri-series", "t20i", "odi", "test"]
    if m_type == "international" or source_cat == "international":
        return True
    if any(ih in blob for ih in intl_hints):
        return True

    return False


def _rapid_get(host: str, path: str, params: dict = None) -> dict:
    global _RAPID_BLOCKED
    if not RAPIDAPI_KEY or _RAPID_BLOCKED:
        return {}
    url = f"https://{host}{path}"
    headers = {
        "x-rapidapi-key": RAPIDAPI_KEY,
        "x-rapidapi-host": host
    }
    try:
        time.sleep(0.35)
        res = requests.get(url, headers=headers, params=params, timeout=15)
        if res.status_code == 200:
            return res.json()
        print(f"[RapidAPI Status] {host}{path} -> {res.status_code}")
        if res.status_code in (403, 429) and host == CRICBUZZ_HOST:
            _RAPID_BLOCKED = True
            print("[Hybrid Switch] Cricbuzz RapidAPI quota reached — switching cleanly to CricAPI.")
    except Exception as e:
        print(f"[RapidAPI Warn] {host}{path}: {e}")
    return {}


def _cricapi_get(endpoint: str, params: dict = None) -> dict:
    if not CRICAPI_KEY:
        return {}
    url = f"https://api.cricapi.com/v1/{endpoint}"
    q = {"apikey": CRICAPI_KEY}
    if params:
        q.update(params)
    try:
        res = requests.get(url, params=q, timeout=15)
        if res.status_code == 200:
            body = res.json()
            info = body.get("info") or {}
            if info.get("hitsToday") is not None:
                _CRICAPI_LIVE_CACHE["hits"] = info.get("hitsToday")
            if body.get("status") == "success":
                return body
            print(f"[CricAPI Reason] {endpoint}: {body.get('reason', 'Unknown')}")
        else:
            print(f"[CricAPI Status] {endpoint} -> {res.status_code}")
    except Exception as e:
        print(f"[CricAPI Warn] {endpoint}: {e}")
    return {}


def _get_cricapi_current_matches(force_refresh: bool = False) -> list:
    """প্রতি সাইকেলে মাত্র ১ হিটে সব লাইভ ম্যাচের স্কোর ও স্ট্যাটাস আনে।"""
    if not CRICAPI_KEY:
        return []
    if _CRICAPI_LIVE_CACHE["loaded"] and not force_refresh:
        return _CRICAPI_LIVE_CACHE["matches"]
    body = _cricapi_get("currentMatches", {"offset": 0})
    items = body.get("data") or []
    _CRICAPI_LIVE_CACHE["loaded"] = True
    _CRICAPI_LIVE_CACHE["matches"] = items if isinstance(items, list) else []
    print(f"[CricAPI Live] Loaded {len(_CRICAPI_LIVE_CACHE['matches'])} current matches (Hits Today: {_CRICAPI_LIVE_CACHE['hits']}).")
    return _CRICAPI_LIVE_CACHE["matches"]


def _get_active_cricket_sport_keys() -> list:
    if not ODDS_API_KEY:
        return []
    try:
        url = f"https://api.the-odds-api.com/v4/sports/?apiKey={ODDS_API_KEY}"
        res = requests.get(url, timeout=12)
        if res.status_code == 200 and isinstance(res.json(), list):
            keys = [
                s["key"] for s in res.json()
                if s.get("active") and (
                    "cricket" in (s.get("key") or "").lower()
                    or "cricket" in (s.get("group") or "").lower()
                )
            ]
            return keys[:6]
    except Exception as e:
        print(f"[Odds Sports Warn] {e}")
    return []


def fetch_all_opening_odds(force_refresh: bool = False) -> list:
    if not ODDS_API_KEY:
        return []
    if _ODDS_RUN_CACHE["loaded"] and not force_refresh:
        return _ODDS_RUN_CACHE["events"]

    all_events = []
    sport_keys = _get_active_cricket_sport_keys()
    for skey in sport_keys:
        try:
            url = (
                f"https://api.the-odds-api.com/v4/sports/{skey}/odds/"
                f"?apiKey={ODDS_API_KEY}&regions=uk,au&markets=h2h&oddsFormat=decimal"
            )
            res = requests.get(url, timeout=12)
            if res.status_code == 200 and isinstance(res.json(), list):
                all_events.extend(res.json())
        except Exception as e:
            print(f"[Odds Fetch Warn] {skey}: {e}")

    _ODDS_RUN_CACHE["loaded"] = True
    _ODDS_RUN_CACHE["events"] = all_events
    print(f"[Odds API] Loaded {len(all_events)} events across {len(sport_keys)} active cricket keys.")
    return all_events


def _team_tokens(name: str) -> set:
    stop = {"women", "womens", "women's", "men", "mens", "cricket", "team", "club", "xi", "the", "a", "w", "inning", "innings"}
    words = re.findall(r"[a-z]+", (name or "").lower())
    return {w for w in words if len(w) >= 3 and w not in stop}


def _team_matches(target_full: str, candidate: str) -> bool:
    t_low = (target_full or "").lower().strip()
    c_low = (candidate or "").lower().strip()
    if not t_low or not c_low:
        return False
    if t_low in c_low or c_low in t_low:
        return True
    t_toks = _team_tokens(t_low)
    c_toks = _team_tokens(c_low)
    if t_toks and c_toks and (t_toks & c_toks):
        return True
    return False


def _pair_key(t1_full: str, t2_full: str) -> tuple:
    k1 = "_".join(sorted(_team_tokens(t1_full))) or t1_full.lower()[:6]
    k2 = "_".join(sorted(_team_tokens(t2_full))) or t2_full.lower()[:6]
    w_tag = "W" if ("women" in f"{t1_full} {t2_full}".lower()) else "M"
    return tuple(sorted([k1, k2])) + (w_tag,)


def _match_event_odds(events: list, t1_full: str, t2_full: str) -> tuple:
    for ev in events:
        home = ev.get("home_team") or ""
        away = ev.get("away_team") or ""
        t1_ok = _team_matches(t1_full, home) or _team_matches(t1_full, away)
        t2_ok = _team_matches(t2_full, home) or _team_matches(t2_full, away)
        if t1_ok and t2_ok:
            bms = ev.get("bookmakers", [])
            if bms:
                outcomes = bms[0].get("markets", [{}])[0].get("outcomes", [])
                if len(outcomes) >= 2:
                    o1, o2 = None, None
                    for o in outcomes:
                        oname = o.get("name", "")
                        oprice = float(o.get("price", 0) or 0)
                        if _team_matches(t1_full, oname) and o1 is None:
                            o1 = oprice
                        elif _team_matches(t2_full, oname) and o2 is None:
                            o2 = oprice
                    if o1 and o2 and o1 > 1.01 and o2 > 1.01:
                        return round(o1, 2), round(o2, 2), bms[0].get("title", "TheOddsAPI")
    return None, None, "None"


def _parse_cricapi_ts(cm: dict) -> int:
    dt_str = (cm.get("dateTimeGMT") or "").strip().replace("Z", "")
    if dt_str:
        try:
            dt_utc = datetime.fromisoformat(dt_str).replace(tzinfo=timezone.utc)
            return int(dt_utc.timestamp())
        except Exception:
            pass
    return 0


def _short_code(full_name: str, team_info: list) -> str:
    for ti in (team_info or []):
        if _team_matches(full_name, ti.get("name", "")) and ti.get("shortname"):
            return str(ti["shortname"]).strip()
    words = [w for w in re.findall(r"[A-Za-z]+", full_name) if w.lower() not in {"the", "of"}]
    if len(words) >= 2:
        return "".join(w[0] for w in words[:3]).upper()
    return full_name[:3].upper() if full_name else "TBA"


def _build_match_record(
    match_id: str, cb_id: str, cricapi_id: str,
    series: str, desc: str, m_format: str, womens: bool,
    t1: str, t2: str, t1_full: str, t2_full: str,
    venue_raw: str, start_ts: int, status_txt: str, state_txt: str,
    opening_events: list, now_ts: int
) -> dict:
    venue_obj = match_venue(venue_raw)
    start_bdt = datetime.fromtimestamp(start_ts, tz=timezone.utc).astimezone(BDT)
    toss_before = WOMENS_TOSS_BEFORE_START if womens else MENS_TOSS_BEFORE_START
    toss_ts = start_ts - (toss_before * 60)
    pre_toss_ts = toss_ts - (PRE_TOSS_LEAD_MINS * 60)

    toss_bdt = datetime.fromtimestamp(toss_ts, tz=timezone.utc).astimezone(BDT)
    pre_toss_bdt = datetime.fromtimestamp(pre_toss_ts, tz=timezone.utc).astimezone(BDT)

    st_low = f"{state_txt} {status_txt}".lower()
    if any(k in st_low for k in ["complete", "won by", "abandon", "no result", "tied"]):
        live_badge = "COMPLETED"
    elif any(k in st_low for k in ["in progress", "toss", "innings break", "opt to", "chose to"]) or now_ts >= toss_ts:
        live_badge = "LIVE"
    else:
        live_badge = "UPCOMING"

    open_o1, open_o2, _ = _match_event_odds(opening_events, t1_full, t2_full)

    return {
        "match_id": match_id,
        "cb_id": cb_id,
        "cricapi_id": cricapi_id,
        "series": series or "International / Franchise",
        "desc": desc,
        "format": (m_format or "T20").upper(),
        "is_womens": womens,
        "category": "Women's" if womens else "Men's",
        "live_badge": live_badge,
        "t1": t1,
        "t2": t2,
        "t1_full": t1_full,
        "t2_full": t2_full,
        "venue": venue_obj["name"],
        "par_score": venue_obj["women_par"] if womens else venue_obj["men_par"],
        "chase_pct": venue_obj["women_chase"] if womens else venue_obj["men_chase"],
        "pitch": venue_obj["pitch"],
        "lat": venue_obj["lat"],
        "lon": venue_obj["lon"],
        "start_ts": start_ts,
        "toss_ts": toss_ts,
        "pre_toss_ts": pre_toss_ts,
        "start_bdt": start_bdt.strftime("%I:%M %p"),
        "toss_bdt": toss_bdt.strftime("%I:%M %p"),
        "pre_toss_bdt": pre_toss_bdt.strftime("%I:%M %p"),
        "open_t1_odds": open_o1,
        "open_t2_odds": open_o2,
        "status": status_txt or "Scheduled",
        "state": state_txt or "Preview",
        "pre_toss_sent": False,
        "post_toss_sent": False,
        "session_sent": False,
        "innings_sent": False,
        "chase_sent": False,
        "post_match_sent": False,
        "sniper_fired": False,
        "sniper_pick": None,
        "sniper_odds": None,
        "sniper_prob": None,
        "sniper_units": 0.0,
        "last_poll_ts": 0,
        "last_inn_count": 0,
        "last_overs": 0.0
    }


def fetch_todays_matches() -> tuple[list, dict]:
    """স্মার্ট হাইব্রিড সিঙ্ক: Cricbuzz (সর্বোচ্চ ৪ কল) + CricAPI (২ হিট) একসাথে মার্জ ও ব্যাকআপ।"""
    cricbuzz_ok = False
    cricapi_ok = False
    now_bdt = datetime.now(BDT)
    today_str = now_bdt.strftime("%Y-%m-%d")
    now_ts = int(time.time())

    # ১. CricAPI থেকে আজকের সব ম্যাচ আগে লোড করা (মাত্র ২ হিট, কখনো ৪২৯ হবে না)
    cricapi_items = []
    if CRICAPI_KEY:
        cur_list = _get_cricapi_current_matches(force_refresh=True)
        sched_body = _cricapi_get("matches", {"offset": 0})
        sched_list = sched_body.get("data") or []
        if cur_list or sched_list:
            cricapi_ok = True
        seen_cid = set()
        for cm in list(cur_list) + list(sched_list):
            cid = str(cm.get("id") or "")
            if cid and cid not in seen_cid:
                seen_cid.add(cid)
                cricapi_items.append(cm)

    # টিম পেয়ার অনুযায়ী CricAPI ম্যাপ তৈরি যাতে Cricbuzz ম্যাচের সাথে cricapi_id জোড়া যায়
    cricapi_by_pair = {}
    for cm in cricapi_items:
        teams = cm.get("teams") or []
        if len(teams) >= 2:
            pk = _pair_key(teams[0], teams[1])
            cricapi_by_pair[pk] = cm

    # ২. Cricbuzz থেকে হালকা শিডিউল ফেচ (সর্বোচ্চ ৪ কল — ভারী সিরিজ লুপ পুরোপুরি বাদ)
    raw_cb = []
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
                    if info:
                        if not info.get("seriesName"):
                            info["seriesName"] = s_name
                        raw_cb.append((info, m_type, ""))

    for cat in ["international", "league"]:
        s_data = _rapid_get(CRICBUZZ_HOST, f"/schedule/v1/{cat}")
        if s_data:
            cricbuzz_ok = True
        for sched in s_data.get("matchScheduleMap", []):
            wrapper = sched.get("scheduleAdWrapper")
            if not wrapper:
                continue
            for item in wrapper.get("matchScheduleList", []):
                s_name = item.get("seriesName", "")
                for info in item.get("matchInfo", []):
                    if info:
                        if not info.get("seriesName"):
                            info["seriesName"] = s_name
                        raw_cb.append((info, "", cat))

    opening_events = fetch_all_opening_odds()
    seen_ids = set()
    seen_pairs = set()
    todays_list = []

    # ৩. আগে Cricbuzz-এর হাই-কোয়ালিটি (ভেন্যুসহ) ম্যাচগুলো যোগ করা
    for info, m_type, source_cat in raw_cb:
        mid = str(info.get("matchId", ""))
        if not mid or mid in seen_ids:
            continue

        start_ms = info.get("startDate")
        if not start_ms:
            continue
        start_ts = int(int(start_ms) / 1000)
        start_bdt = datetime.fromtimestamp(start_ts, tz=timezone.utc).astimezone(BDT)
        if start_bdt.strftime("%Y-%m-%d") != today_str:
            continue

        series = info.get("seriesName", "")
        desc = info.get("matchDesc", "")
        t1 = info.get("team1", {}).get("teamSName") or info.get("team1", {}).get("teamName", "Team A")
        t2 = info.get("team2", {}).get("teamSName") or info.get("team2", {}).get("teamName", "Team B")
        t1_full = info.get("team1", {}).get("teamName", t1)
        t2_full = info.get("team2", {}).get("teamName", t2)

        if not is_allowed_tier1_match(series, desc, m_type, source_cat, t1_full, t2_full):
            continue

        pk = _pair_key(t1_full, t2_full)
        if pk in seen_pairs:
            continue
        seen_ids.add(mid)
        seen_pairs.add(pk)

        linked_ca = cricapi_by_pair.get(pk) or {}
        cid = str(linked_ca.get("id") or "")

        venue_raw = f"{info.get('venueInfo', {}).get('ground', '')} {info.get('venueInfo', {}).get('city', '')}".strip()
        if not venue_raw and linked_ca.get("venue"):
            venue_raw = linked_ca.get("venue", "")

        womens = is_womens_fixture(series, desc, t1_full, t2_full) or (source_cat == "women")
        rec = _build_match_record(
            match_id=mid, cb_id=mid, cricapi_id=cid,
            series=series, desc=desc, m_format=info.get("matchFormat", "T20"), womens=womens,
            t1=t1, t2=t2, t1_full=t1_full, t2_full=t2_full,
            venue_raw=venue_raw, start_ts=start_ts,
            status_txt=info.get("status", "Scheduled"), state_txt=info.get("state", "Preview"),
            opening_events=opening_events, now_ts=now_ts
        )
        todays_list.append(rec)

    # ৪. Cricbuzz-এ ৪২৯ হলে বা কোনো ম্যাচ বাদ পড়লে CricAPI থেকে মার্জ করে নেওয়া
    for cm in cricapi_items:
        cid = str(cm.get("id") or "")
        teams = cm.get("teams") or []
        if not cid or len(teams) < 2:
            continue

        start_ts = _parse_cricapi_ts(cm)
        if not start_ts:
            continue
        start_bdt = datetime.fromtimestamp(start_ts, tz=timezone.utc).astimezone(BDT)
        if start_bdt.strftime("%Y-%m-%d") != today_str:
            continue

        t1_full, t2_full = teams[0], teams[1]
        name_txt = cm.get("name", "")
        m_format = (cm.get("matchType") or "T20").upper()
        if m_format not in ("T20", "ODI", "TEST"):
            m_format = "T20"

        if not is_allowed_tier1_match(name_txt, "", "", "", t1_full, t2_full):
            continue

        pk = _pair_key(t1_full, t2_full)
        if pk in seen_pairs:
            continue
        seen_pairs.add(pk)

        t1 = _short_code(t1_full, cm.get("teamInfo"))
        t2 = _short_code(t2_full, cm.get("teamInfo"))
        womens = is_womens_fixture(name_txt, "", t1_full, t2_full)

        venue_raw = (cm.get("venue") or "").strip()
        series_lbl = name_txt.split(",")[-1].strip() if "," in name_txt else f"{m_format} Series"
        if any(ft in f"{t1_full} {t2_full}".lower() for ft in MAJOR_FRANCHISE_TEAMS):
            series_lbl = f"Franchise League ({series_lbl})"
        elif _has_team_from_set(f"{t1_full} {t2_full}".lower(), CORE_INTL_TEAMS | ASSOCIATE_INTL_TEAMS):
            series_lbl = f"International ({series_lbl})"

        state_txt = "Complete" if cm.get("matchEnded") else ("In Progress" if cm.get("matchStarted") else "Preview")
        rec = _build_match_record(
            match_id=cid, cb_id="", cricapi_id=cid,
            series=series_lbl, desc=name_txt, m_format=m_format, womens=womens,
            t1=t1, t2=t2, t1_full=t1_full, t2_full=t2_full,
            venue_raw=venue_raw, start_ts=start_ts,
            status_txt=cm.get("status", "Scheduled"), state_txt=state_txt,
            opening_events=opening_events, now_ts=now_ts
        )
        todays_list.append(rec)

    todays_list.sort(key=lambda x: x["start_ts"])
    health = {
        "cricbuzz": bool(cricbuzz_ok or cricapi_ok),
        "cricapi": cricapi_ok,
        "backup": True
    }
    print(f"[Hybrid Schedule] Found {len(todays_list)} matches (Cricbuzz={cricbuzz_ok}, CricAPI={cricapi_ok}).")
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


def _extract_toss_from_status(status: str) -> tuple[str, str]:
    if not status:
        return "", ""
    m_toss = re.search(r"(.+?)\s+(?:opt|opted|chose|elected)\s+to\s+(bat|bowl)", status, re.IGNORECASE)
    if m_toss:
        return m_toss.group(1).strip(), m_toss.group(2).strip().lower()
    return "", ""


def fetch_match_center(
    match_id: str,
    cb_id: str = "",
    cricapi_id: str = "",
    need_xi: bool = False,
    t1: str = "",
    t2: str = "",
    t1_full: str = "",
    t2_full: str = ""
) -> dict:
    """স্মার্ট হাইব্রিড সেন্টার: লাইভ স্কোরের জন্য CricAPI (০ RapidAPI কল), আর টস/XI-এর জন্য Cricbuzz + CricAPI।"""
    toss_winner = ""
    toss_decision = ""
    status = ""
    state = ""
    innings_data = []
    xi_team1 = []
    xi_team2 = []
    match_ended = False

    # ১. CricAPI থেকে লাইভ স্কোর ও স্ট্যাটাস নেওয়া (সব ম্যাচের জন্য সাইকেলে মাত্র ১ হিট)
    ca_match = None
    if CRICAPI_KEY:
        cur_matches = _get_cricapi_current_matches()
        for cm in cur_matches:
            if cricapi_id and str(cm.get("id")) == str(cricapi_id):
                ca_match = cm
                break
        if not ca_match and t1_full and t2_full:
            for cm in cur_matches:
                teams = cm.get("teams") or []
                if len(teams) >= 2 and (
                    (_team_matches(t1_full, teams[0]) and _team_matches(t2_full, teams[1]))
                    or (_team_matches(t1_full, teams[1]) and _team_matches(t2_full, teams[0]))
                ):
                    ca_match = cm
                    cricapi_id = str(cm.get("id") or "")
                    break

    if ca_match:
        status = ca_match.get("status", "")
        match_ended = bool(ca_match.get("matchEnded"))
        state = "Complete" if match_ended else ("In Progress" if ca_match.get("matchStarted") else "Preview")
        innings_data = _parse_cricapi_innings(ca_match, t1, t2, t1_full, t2_full)
        toss_winner, toss_decision = _extract_toss_from_status(status)

    # ২. টসের সময় হলে CricAPI match_info থেকে অফিশিয়াল টস নেওয়া (যদি স্ট্যাটাসে না থাকে)
    if need_xi and not toss_winner and cricapi_id and CRICAPI_KEY:
        mi = (_cricapi_get("match_info", {"id": cricapi_id}) or {}).get("data") or {}
        if mi:
            toss_winner = mi.get("tossWinner") or toss_winner
            toss_decision = (mi.get("tossChoice") or toss_decision).lower()
            if not status:
                status = mi.get("status", "")
            if not innings_data and mi.get("score"):
                innings_data = _parse_cricapi_innings(mi, t1, t2, t1_full, t2_full)
            if mi.get("matchEnded"):
                match_ended = True
                state = "Complete"

    # ৩. Cricbuzz ব্যবহার করবে শুধু (ক) টসের সময় Playing XI নিতে অথবা (খ) CricAPI-তে ম্যাচ না পাওয়া গেলে
    effective_cb_id = cb_id or (match_id if str(match_id).isdigit() else "")
    need_cricbuzz = bool(effective_cb_id) and (not _RAPID_BLOCKED) and (
        need_xi or (not ca_match)
    )

    if need_cricbuzz:
        info = _rapid_get(CRICBUZZ_HOST, f"/mcenter/v1/{effective_cb_id}")
        mheader = info.get("matchHeader") or {}
        toss_res = mheader.get("tossResults") or info.get("tossResults") or {}

        if not toss_winner:
            toss_winner = toss_res.get("tossWinnerName", "")
            toss_decision = (toss_res.get("decision") or "").lower()
        if not status:
            status = mheader.get("status") or info.get("status", "")
        if not state:
            state = mheader.get("state") or info.get("state", "")

        t1_info = mheader.get("team1") or info.get("team1") or {}
        t2_info = mheader.get("team2") or info.get("team2") or {}
        if t1_info.get("playerDetails"):
            xi_team1 = [p.get("name") for p in t1_info["playerDetails"] if not p.get("substitute") and p.get("name")]
        if t2_info.get("playerDetails"):
            xi_team2 = [p.get("name") for p in t2_info["playerDetails"] if not p.get("substitute") and p.get("name")]

        # শুধু CricAPI-তে স্কোর না পেলেই কেবল Cricbuzz-এর /scard কল করবে (ক্রেডিট সেভ)
        if not innings_data and not need_xi:
            scard = _rapid_get(CRICBUZZ_HOST, f"/mcenter/v1/{effective_cb_id}/scard")
            sh = scard.get("matchHeader") or {}
            status = sh.get("status") or scard.get("status") or status
            state = sh.get("state") or scard.get("state") or state
            for inn in scard.get("scoreCard", []):
                bat_det = inn.get("batTeamDetails", {})
                score_det = inn.get("scoreDetails", {})
                innings_data.append({
                    "team": bat_det.get("batTeamShortName", ""),
                    "team_full": bat_det.get("batTeamName", ""),
                    "runs": int(score_det.get("runs", 0) or 0),
                    "wickets": int(score_det.get("wickets", 0) or 0),
                    "overs": float(score_det.get("overs", 0.0) or 0.0)
                })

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
        "squad_ready": bool(toss_winner or xi_team1 or innings_data)
    }


def fetch_weather_dew(lat: float, lon: float, target_ts: int) -> dict:
    """Open-Meteo ফ্রি API থেকে তাপমাত্রা, আর্দ্রতা, বৃষ্টি, Dew Point এবং Dew Spread আনে।"""
    url = (
        f"https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}"
        f"&hourly=temperature_2m,relative_humidity_2m,dew_point_2m,precipitation_probability"
        f"&forecast_days=2&timezone=UTC"
    )
    try:
        res = requests.get(url, timeout=12)
        if res.status_code == 200:
            hourly = res.json().get("hourly", {})
            times = hourly.get("time", [])
            target_hour = datetime.fromtimestamp(target_ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:00")
            idx = times.index(target_hour) if target_hour in times else 0
            temp = hourly["temperature_2m"][idx]
            hum = hourly["relative_humidity_2m"][idx]
            dew = hourly["dew_point_2m"][idx]
            rain = hourly["precipitation_probability"][idx]
            spread = round(max(0.5, temp - dew), 1)

            if spread <= 2.5 and hum >= 75:
                dew_tag = "High Dew"
            elif spread <= 4.5:
                dew_tag = "Moderate Dew"
            else:
                dew_tag = "Low Dew"

            return {
                "ok": True,
                "temp": temp,
                "humidity": hum,
                "dew_point": dew,
                "dew_spread": spread,
                "rain_pct": rain,
                "dew_tag": dew_tag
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
        "dew_tag": "Moderate Dew"
    }


def fetch_market_odds(t1_full: str, t2_full: str, include_odds_api: bool = True) -> dict:
    """The Odds API ও CricLine Advance থেকে লাইভ অডস এবং সেশন লাইন আনে।"""
    result = {
        "odds_available": False,
        "source": "None",
        "t1_odds": None,
        "t2_odds": None,
        "session_6ov_line": None,
        "session_10ov_line": None,
        "lambi_20ov_line": None
    }

    if include_odds_api:
        events = fetch_all_opening_odds()
        o1, o2, src = _match_event_odds(events, t1_full, t2_full)
        if o1 and o2:
            result.update({
                "odds_available": True,
                "source": src,
                "t1_odds": o1,
                "t2_odds": o2
            })

    if not _RAPID_BLOCKED:
        cl_data = _rapid_get(CRICLINE_HOST, "/live-matches")
        if isinstance(cl_data, dict):
            items = cl_data.get("data") or cl_data.get("matches") or []
            if isinstance(items, list):
                for item in items:
                    blob = json.dumps(item).lower()
                    if _team_matches(t1_full, blob) and _team_matches(t2_full, blob):
                        s_over = str(item.get("s_ovr") or item.get("session_over") or "")
                        s_max = item.get("s_max") or item.get("session_run")
                        if s_max:
                            try:
                                val = float(s_max)
                                if s_over == "6":
                                    result["session_6ov_line"] = val
                                elif s_over == "10":
                                    result["session_10ov_line"] = val
                                elif s_over == "20":
                                    result["lambi_20ov_line"] = val
                            except Exception:
                                pass
                        if not result["odds_available"]:
                            min_r = item.get("min_rate")
                            fav = (item.get("fav_team") or "").lower()
                            if min_r and fav:
                                try:
                                    dec_fav = round(1.0 + (float(min_r) / 100.0), 2)
                                    dec_dog = round(1.0 / max(0.05, (1.0 - (1.0 / dec_fav) - 0.03)), 2)
                                    if _team_matches(t1_full, fav):
                                        result.update({"odds_available": True, "source": "CricLine", "t1_odds": dec_fav, "t2_odds": dec_dog})
                                    elif _team_matches(t2_full, fav):
                                        result.update({"odds_available": True, "source": "CricLine", "t1_odds": dec_dog, "t2_odds": dec_fav})
                                except Exception:
                                    pass
                        break

    return result