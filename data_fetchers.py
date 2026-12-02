import json
import time
from datetime import datetime, timezone
import pytz
import requests
from config import (
    RAPIDAPI_KEY, ODDS_API_KEY,
    CRICBUZZ_HOST, CRICLINE_HOST, LIVESCORE_HOST,
    LOCAL_TZ, MENS_TOSS_BEFORE_START, WOMENS_TOSS_BEFORE_START,
    PRE_TOSS_LEAD_MINS
)

BDT = pytz.timezone(LOCAL_TZ)


def load_venues():
    try:
        with open("venues.json", "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {
            "_default": {
                "name": "Standard Cricket Venue",
                "men_par": 168, "women_par": 144,
                "men_chase": 54, "women_chase": 51,
                "pitch": "Balanced T20 Surface",
                "lat": 23.8069, "lon": 90.3636
            }
        }


VENUES_DB = load_venues()


def match_venue(venue_text: str) -> dict:
    v_low = (venue_text or "").lower()
    for key, data in VENUES_DB.items():
        if key != "_default" and key in v_low:
            return data
    default_v = dict(VENUES_DB.get("_default", {}))
    if venue_text:
        default_v["name"] = venue_text
    return default_v


def is_womens_fixture(series: str, desc: str, t1: str, t2: str) -> bool:
    blob = f"{series} {desc} {t1} {t2}".lower()
    keywords = ["women", "wbbl", "wpl", "womens", "women's", "fairbreak", "u19 women"]
    return any(k in blob for k in keywords)


def _rapid_get(host: str, path: str, params: dict = None) -> dict:
    if not RAPIDAPI_KEY:
        return {}
    url = f"https://{host}{path}"
    headers = {
        "x-rapidapi-key": RAPIDAPI_KEY,
        "x-rapidapi-host": host
    }
    try:
        res = requests.get(url, headers=headers, params=params, timeout=15)
        if res.status_code == 200:
            return res.json()
    except Exception as e:
        print(f"[API Warn] {host}{path}: {e}")
    return {}


def fetch_todays_matches() -> tuple[list, dict]:
    """আজকের BDT তারিখের সব Men's ও Women's ম্যাচ ফেচ করে এবং স্টেল ম্যাচ বাদ দেয়।"""
    health = {"cricbuzz": False, "backup": False}
    now_bdt = datetime.now(BDT)
    today_str = now_bdt.strftime("%Y-%m-%d")
    now_ts = int(time.time())

    raw_matches = []
    for endpoint in ["/matches/v1/live", "/matches/v1/upcoming"]:
        data = _rapid_get(CRICBUZZ_HOST, endpoint)
        if data:
            health["cricbuzz"] = True
        for tm in data.get("typeMatches", []):
            for sm in tm.get("seriesMatches", []):
                wrapper = sm.get("seriesAdWrapper") or sm
                for m in wrapper.get("matches", []):
                    info = m.get("matchInfo", {})
                    if info:
                        raw_matches.append((info, m.get("matchScore", {})))

    seen_ids = set()
    todays_list = []

    for info, score in raw_matches:
        mid = str(info.get("matchId", ""))
        if not mid or mid in seen_ids:
            continue
        seen_ids.add(mid)

        start_ms = info.get("startDate")
        if not start_ms:
            continue
        start_ts = int(int(start_ms) / 1000)
        start_bdt = datetime.fromtimestamp(start_ts, tz=timezone.utc).astimezone(BDT)
        match_date_str = start_bdt.strftime("%Y-%m-%d")
        state_str = (info.get("state") or "").lower()

        # স্ট্রিক্ট BDT ডেট লক: আজকের ম্যাচ অথবা গত ৫ ঘণ্টার মধ্যে শুরু হওয়া লাইভ ম্যাচ
        is_today = (match_date_str == today_str)
        is_recent_live = (state_str in ["in progress", "toss", "innings break"] and (now_ts - start_ts) <= 18000)
        if not (is_today or is_recent_live):
            continue

        t1 = info.get("team1", {}).get("teamSName") or info.get("team1", {}).get("teamName", "Team A")
        t2 = info.get("team2", {}).get("teamSName") or info.get("team2", {}).get("teamName", "Team B")
        t1_full = info.get("team1", {}).get("teamName", t1)
        t2_full = info.get("team2", {}).get("teamName", t2)
        series = info.get("seriesName", "")
        desc = info.get("matchDesc", "")
        m_format = info.get("matchFormat", "T20")
        venue_raw = info.get("venueInfo", {}).get("ground", "")
        city_raw = info.get("venueInfo", {}).get("city", "")
        venue_obj = match_venue(f"{venue_raw} {city_raw}")

        womens = is_womens_fixture(series, desc, t1_full, t2_full)
        toss_before = WOMENS_TOSS_BEFORE_START if womens else MENS_TOSS_BEFORE_START
        toss_ts = start_ts - (toss_before * 60)
        pre_toss_ts = toss_ts - (PRE_TOSS_LEAD_MINS * 60)

        toss_bdt = datetime.fromtimestamp(toss_ts, tz=timezone.utc).astimezone(BDT)
        pre_toss_bdt = datetime.fromtimestamp(pre_toss_ts, tz=timezone.utc).astimezone(BDT)

        todays_list.append({
            "match_id": mid,
            "series": series,
            "desc": desc,
            "format": m_format,
            "is_womens": womens,
            "category": "Women's" if womens else "Men's",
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
            "status": info.get("status", "Scheduled"),
            "state": info.get("state", "Preview"),
            "pre_toss_sent": False,
            "post_toss_sent": False,
            "session_sent": False,
            "innings_sent": False,
            "post_match_sent": False,
            "sniper_pick": None,
            "sniper_verdict": None
        })

    # Cricbuzz ব্যর্থ হলে LiveScore ব্যাকআপ চেক
    if not todays_list:
        ls_data = _rapid_get(LIVESCORE_HOST, "/matches/v2/list-live", {"Category": "cricket"})
        if ls_data:
            health["backup"] = True

    todays_list.sort(key=lambda x: x["start_ts"])
    return todays_list, health


def fetch_match_center(match_id: str) -> dict:
    """টস রেজাল্ট, লাইভ স্কোরকার্ড এবং কনফার্মড Playing XI আনে।"""
    info = _rapid_get(CRICBUZZ_HOST, f"/mcenter/v1/{match_id}")
    scard = _rapid_get(CRICBUZZ_HOST, f"/mcenter/v1/{match_id}/scard")

    toss_winner = ""
    toss_decision = ""
    toss_res = info.get("tossResults", {})
    if toss_res:
        toss_winner = toss_res.get("tossWinnerName", "")
        toss_decision = toss_res.get("decision", "")

    status = info.get("status") or scard.get("status", "")
    state = info.get("state") or scard.get("state", "")

    innings_data = []
    xi_team1 = []
    xi_team2 = []

    for idx, inn in enumerate(scard.get("scoreCard", [])):
        bat_team = inn.get("batTeamDetails", {}).get("batTeamShortName", "")
        score_det = inn.get("scoreDetails", {})
        runs = score_det.get("runs", 0)
        wkts = score_det.get("wickets", 0)
        overs = score_det.get("overs", 0.0)
        innings_data.append({
            "team": bat_team,
            "runs": runs,
            "wickets": wkts,
            "overs": overs
        })
        batsmen = inn.get("batTeamDetails", {}).get("batsmenData", {})
        names = [b.get("batName") for b in batsmen.values() if b.get("batName")]
        if idx == 0 and names:
            xi_team1 = names
        elif idx == 1 and names:
            xi_team2 = names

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
    """Open-Meteo ফ্রি API থেকে ম্যাচের সময়ের তাপমাত্রা, আর্দ্রতা, বৃষ্টি ও Dew Point আনে।"""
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
            spread = round(temp - dew, 1)

            if spread <= 2.5 and hum >= 75:
                dew_tag = "Heavy Dew Expected (Chase Boost)"
            elif spread <= 4.5:
                dew_tag = "Moderate Evening Dew"
            else:
                dew_tag = "Low Dew / Dry Outfield"

            return {
                "ok": True,
                "temp": temp,
                "humidity": hum,
                "dew_point": dew,
                "rain_pct": rain,
                "dew_tag": dew_tag
            }
    except Exception as e:
        print(f"[Weather Warn] {e}")

    return {
        "ok": False,
        "temp": 26,
        "humidity": 65,
        "dew_point": 19,
        "rain_pct": 10,
        "dew_tag": "Standard Conditions"
    }


def fetch_market_odds(t1_full: str, t2_full: str, match_id: str) -> dict:
    """প্রথমে The Odds API এবং পরে CricLine Advance থেকে আসল মার্কেট অডস ও সেশন লাইন আনে।"""
    result = {
        "odds_available": False,
        "source": "None",
        "t1_odds": None,
        "t2_odds": None,
        "session_6ov_line": None
    }

    # ১. The Odds API (UK/AU বুকমেকার ও Betfair এক্সচেঞ্জ অডস)
    if ODDS_API_KEY:
        try:
            url = (
                f"https://api.the-odds-api.com/v4/sports/cricket/odds/"
                f"?apiKey={ODDS_API_KEY}&regions=uk,au&markets=h2h&oddsFormat=decimal"
            )
            res = requests.get(url, timeout=12)
            if res.status_code == 200:
                for ev in res.json():
                    home = (ev.get("home_team") or "").lower()
                    away = (ev.get("away_team") or "").lower()
                    if (t1_full.lower()[:5] in home or t1_full.lower()[:5] in away) and (
                        t2_full.lower()[:5] in home or t2_full.lower()[:5] in away
                    ):
                        bms = ev.get("bookmakers", [])
                        if bms:
                            outcomes = bms[0].get("markets", [{}])[0].get("outcomes", [])
                            if len(outcomes) >= 2:
                                o_map = {o["name"].lower(): float(o["price"]) for o in outcomes}
                                o1 = next((v for k, v in o_map.items() if t1_full.lower()[:5] in k), None)
                                o2 = next((v for k, v in o_map.items() if t2_full.lower()[:5] in k), None)
                                if o1 and o2 and o1 > 1.01 and o2 > 1.01:
                                    result.update({
                                        "odds_available": True,
                                        "source": bms[0].get("title", "TheOddsAPI"),
                                        "t1_odds": o1,
                                        "t2_odds": o2
                                    })
                                    break
        except Exception as e:
            print(f"[OddsAPI Warn] {e}")

    # ২. CricLine Advance (সেশন লাইন ও লাইভ এক্সচেঞ্জ রেট ব্যাকআপ)
    cl_data = _rapid_get(CRICLINE_HOST, "/live-matches")
    if isinstance(cl_data, dict):
        items = cl_data.get("data") or cl_data.get("matches") or []
        if isinstance(items, list):
            for item in items:
                blob = json.dumps(item).lower()
                if t1_full.lower()[:5] in blob and t2_full.lower()[:5] in blob:
                    s_over = item.get("s_ovr") or item.get("session_over")
                    s_max = item.get("s_max") or item.get("session_run")
                    if s_over and str(s_over) == "6" and s_max:
                        try:
                            result["session_6ov_line"] = float(s_max)
                        except Exception:
                            pass
                    if not result["odds_available"]:
                        min_r = item.get("min_rate")
                        fav = (item.get("fav_team") or "").lower()
                        if min_r and fav:
                            try:
                                dec_fav = round(1.0 + (float(min_r) / 100.0), 2)
                                dec_dog = round(1.0 / max(0.05, (1.0 - (1.0 / dec_fav) - 0.03)), 2)
                                if t1_full.lower()[:4] in fav:
                                    result.update({"odds_available": True, "source": "CricLine", "t1_odds": dec_fav, "t2_odds": dec_dog})
                                elif t2_full.lower()[:4] in fav:
                                    result.update({"odds_available": True, "source": "CricLine", "t1_odds": dec_dog, "t2_odds": dec_fav})
                            except Exception:
                                pass
                    break

    return result
