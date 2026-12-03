import json
import re
import time
from datetime import datetime, timezone
import pytz
import requests
from config import (
    RAPIDAPI_KEY, ODDS_API_KEY,
    CRICBUZZ_HOST, CRICLINE_HOST,
    LOCAL_TZ, MENS_TOSS_BEFORE_START, WOMENS_TOSS_BEFORE_START,
    PRE_TOSS_LEAD_MINS, MAJOR_LEAGUE_KEYWORDS, BLOCKED_KEYWORDS
)

BDT = pytz.timezone(LOCAL_TZ)

# একই রানে বারবার Odds API ক্রেডিট নষ্ট না করার জন্য ইন-মেমোরি ক্যাশ
_ODDS_RUN_CACHE = {"loaded": False, "events": []}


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


def is_allowed_tier1_match(series: str, desc: str, match_type: str, source_cat: str) -> bool:
    """শুধুমাত্র সিনিয়র International / Bilateral Series এবং Major Franchise Leagues অনুমোদন করে।"""
    blob = f"{series} {desc}".lower()

    if any(bk in blob for bk in BLOCKED_KEYWORDS):
        return False

    if any(lk in blob for lk in MAJOR_LEAGUE_KEYWORDS):
        return True

    m_type = (match_type or "").lower()
    intl_hints = ["tour of", "world cup", "champions trophy", "asia cup", "ashes", "tri-series", "t20i", "odi", "test"]
    if m_type == "international" or source_cat == "international":
        return True
    if any(ih in blob for ih in intl_hints):
        return True

    return False


def _rapid_get(host: str, path: str, params: dict = None) -> dict:
    if not RAPIDAPI_KEY:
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
        print(f"[API Status] {host}{path} -> {res.status_code}")
    except Exception as e:
        print(f"[API Warn] {host}{path}: {e}")
    return {}


def _get_active_cricket_sport_keys() -> list:
    """The Odds API-তে ০ ক্রেডিটে বর্তমানে অ্যাক্টিভ সব ক্রিকেট লিগের key লিস্ট আনে।"""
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
        print(f"[Odds Sports Status] {res.status_code}")
    except Exception as e:
        print(f"[Odds Sports Warn] {e}")
    return []


def fetch_all_opening_odds(force_refresh: bool = False) -> list:
    """অ্যাক্টিভ ক্রিকেট লিগগুলো থেকে আসল ডেসিমাল অডস আনে এবং রানের মধ্যে ক্যাশ করে রাখে।"""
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
    stop = {"women", "womens", "women's", "men", "mens", "cricket", "team", "club", "xi", "the", "a", "w"}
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


def _fetch_active_series_matches() -> list:
    """WBBL, WPL, BBL, ILT20-র মতো অ্যাক্টিভ মেজর লিগগুলোর পুরো ফিক্সচার আনে।"""
    extra = []
    for cat in ["league", "women"]:
        s_list = _rapid_get(CRICBUZZ_HOST, f"/series/v1/{cat}")
        for proto in s_list.get("seriesMapProto", []):
            for s in proto.get("series", []):
                sid = s.get("id")
                sname = s.get("name", "")
                if not sid or not sname:
                    continue
                if not is_allowed_tier1_match(sname, "", "", cat):
                    continue

                det = _rapid_get(CRICBUZZ_HOST, f"/series/v1/{sid}")
                for md in det.get("matchDetails", []):
                    mmap = md.get("matchDetailsMap", {})
                    for m in mmap.get("match", []):
                        info = m.get("matchInfo", {})
                        if info:
                            if not info.get("seriesName"):
                                info["seriesName"] = sname
                            extra.append((info, "", cat))
    return extra


def fetch_todays_matches() -> tuple[list, dict]:
    """শুধুমাত্র Cricbuzz-এর আসল UTC->BDT সময় ধরে আজকের Tier-1 ম্যাচ ফেচ করে।"""
    health = {"cricbuzz": False, "backup": True}
    now_bdt = datetime.now(BDT)
    today_str = now_bdt.strftime("%Y-%m-%d")
    now_ts = int(time.time())

    raw_matches = []

    for endpoint in ["/matches/v1/live", "/matches/v1/upcoming"]:
        data = _rapid_get(CRICBUZZ_HOST, endpoint)
        if data:
            health["cricbuzz"] = True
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
                        raw_matches.append((info, m_type, ""))

    for cat in ["all", "international", "league", "women"]:
        s_data = _rapid_get(CRICBUZZ_HOST, f"/schedule/v1/{cat}")
        if s_data:
            health["cricbuzz"] = True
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
                        raw_matches.append((info, "", "" if cat == "all" else cat))

    raw_matches.extend(_fetch_active_series_matches())

    opening_events = fetch_all_opening_odds()
    seen_ids = set()
    seen_team_pairs = set()
    todays_list = []

    for info, m_type, source_cat in raw_matches:
        mid = str(info.get("matchId", ""))
        if not mid or mid in seen_ids:
            continue

        start_ms = info.get("startDate")
        if not start_ms:
            continue
        start_ts = int(int(start_ms) / 1000)
        start_bdt = datetime.fromtimestamp(start_ts, tz=timezone.utc).astimezone(BDT)
        match_date_str = start_bdt.strftime("%Y-%m-%d")

        if match_date_str != today_str:
            continue

        series = info.get("seriesName", "")
        desc = info.get("matchDesc", "")

        if not is_allowed_tier1_match(series, desc, m_type, source_cat):
            continue

        t1 = info.get("team1", {}).get("teamSName") or info.get("team1", {}).get("teamName", "Team A")
        t2 = info.get("team2", {}).get("teamSName") or info.get("team2", {}).get("teamName", "Team B")
        t1_full = info.get("team1", {}).get("teamName", t1)
        t2_full = info.get("team2", {}).get("teamName", t2)

        pair_key = tuple(sorted([t1_full.lower()[:6], t2_full.lower()[:6]]))
        if pair_key in seen_team_pairs:
            continue
        seen_ids.add(mid)
        seen_team_pairs.add(pair_key)

        state_str = (info.get("state") or "").lower()
        m_format = info.get("matchFormat", "T20")
        venue_raw = info.get("venueInfo", {}).get("ground", "")
        city_raw = info.get("venueInfo", {}).get("city", "")
        venue_obj = match_venue(f"{venue_raw} {city_raw}".strip())

        womens = is_womens_fixture(series, desc, t1_full, t2_full) or (source_cat == "women")
        toss_before = WOMENS_TOSS_BEFORE_START if womens else MENS_TOSS_BEFORE_START
        toss_ts = start_ts - (toss_before * 60)
        pre_toss_ts = toss_ts - (PRE_TOSS_LEAD_MINS * 60)

        toss_bdt = datetime.fromtimestamp(toss_ts, tz=timezone.utc).astimezone(BDT)
        pre_toss_bdt = datetime.fromtimestamp(pre_toss_ts, tz=timezone.utc).astimezone(BDT)

        if any(k in state_str for k in ["complete", "won", "abandon"]):
            live_badge = "COMPLETED"
        elif state_str in ["in progress", "toss", "innings break"] or now_ts >= toss_ts:
            live_badge = "LIVE"
        else:
            live_badge = "UPCOMING"

        open_o1, open_o2, _ = _match_event_odds(opening_events, t1_full, t2_full)

        todays_list.append({
            "match_id": mid,
            "series": series,
            "desc": desc,
            "format": m_format,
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
            "status": info.get("status", "Scheduled"),
            "state": info.get("state", "Preview"),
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
            "sniper_units": 0.0
        })

    todays_list.sort(key=lambda x: x["start_ts"])
    return todays_list, health


def fetch_match_center(match_id: str) -> dict:
    """matchHeader, Scorecard এবং Live Feed থেকে টস রেজাল্ট, Playing XI ও লাইভ স্কোর আনে।"""
    info = _rapid_get(CRICBUZZ_HOST, f"/mcenter/v1/{match_id}")
    scard = _rapid_get(CRICBUZZ_HOST, f"/mcenter/v1/{match_id}/scard")

    mheader = scard.get("matchHeader") or info.get("matchHeader") or {}
    toss_res = mheader.get("tossResults") or info.get("tossResults") or {}

    toss_winner = toss_res.get("tossWinnerName", "")
    toss_decision = toss_res.get("decision", "")

    status = mheader.get("status") or scard.get("status") or info.get("status", "")
    state = mheader.get("state") or scard.get("state") or info.get("state", "")

    if not toss_winner or not status:
        live_feed = _rapid_get(CRICBUZZ_HOST, "/matches/v1/live")
        for tm in live_feed.get("typeMatches", []):
            for sm in tm.get("seriesMatches", []):
                wrapper = sm.get("seriesAdWrapper") or sm
                for m in wrapper.get("matches", []):
                    minfo = m.get("matchInfo", {})
                    if str(minfo.get("matchId", "")) == str(match_id):
                        if not status:
                            status = minfo.get("status", "")
                        if not state:
                            state = minfo.get("state", "")
                        t_r = minfo.get("tossResults", {})
                        if t_r and not toss_winner:
                            toss_winner = t_r.get("tossWinnerName", "")
                            toss_decision = t_r.get("decision", "")

    if not toss_winner and status:
        m_toss = re.search(r"(.+?)\s+(?:opt|opted|chose|elected)\s+to\s+(bat|bowl)", status, re.IGNORECASE)
        if m_toss:
            toss_winner = m_toss.group(1).strip()
            toss_decision = m_toss.group(2).strip().lower()

    innings_data = []
    xi_team1 = []
    xi_team2 = []

    for idx, inn in enumerate(scard.get("scoreCard", [])):
        bat_det = inn.get("batTeamDetails", {})
        bat_team = bat_det.get("batTeamShortName", "")
        bat_full = bat_det.get("batTeamName", bat_team)
        score_det = inn.get("scoreDetails", {})
        runs = int(score_det.get("runs", 0) or 0)
        wkts = int(score_det.get("wickets", 0) or 0)
        overs = float(score_det.get("overs", 0.0) or 0.0)
        innings_data.append({
            "team": bat_team,
            "team_full": bat_full,
            "runs": runs,
            "wickets": wkts,
            "overs": overs
        })
        batsmen = bat_det.get("batsmenData", {})
        names = [b.get("batName") for b in batsmen.values() if b.get("batName")]
        if idx == 0 and names:
            xi_team1 = names
        elif idx == 1 and names:
            xi_team2 = names

    t1_info = mheader.get("team1") or info.get("team1") or {}
    t2_info = mheader.get("team2") or info.get("team2") or {}
    if not xi_team1 and t1_info.get("playerDetails"):
        xi_team1 = [p.get("name") for p in t1_info["playerDetails"] if not p.get("substitute") and p.get("name")]
    if not xi_team2 and t2_info.get("playerDetails"):
        xi_team2 = [p.get("name") for p in t2_info["playerDetails"] if not p.get("substitute") and p.get("name")]

    return {
        "toss_winner": toss_winner,
        "toss_decision": toss_decision,
        "status": status,
        "state": state,
        "innings": innings_data,
        "xi_t1": xi_team1,
        "xi_t2": xi_team2,
        "squad_ready": bool(toss_winner or xi_team1)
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