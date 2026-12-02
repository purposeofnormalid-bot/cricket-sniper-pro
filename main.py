import json
import os
import time
from datetime import datetime
import pytz

from config import LOCAL_TZ, STATE_FILE
from data_fetchers import (
    fetch_todays_matches, fetch_match_center,
    fetch_weather_dew, fetch_market_odds
)
from ai_analyst import analyze_match_with_ai
from sniper_engine import (
    evaluate_three_gates, send_telegram,
    format_midnight_radar, format_pre_toss_blueprint,
    format_post_toss_verdict, format_session_alert,
    format_innings_break, format_post_match_audit
)

BDT = pytz.timezone(LOCAL_TZ)


def load_state() -> dict:
    default_ledger = {
        "fired": 0,
        "wins": 0,
        "losses": 0,
        "dropped": 0,
        "net_units": 0.0
    }
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict) and "matches" in data:
                    ledger = data.setdefault("ledger", {})
                    for k, v in default_ledger.items():
                        ledger.setdefault(k, v)
                    return data
        except Exception:
            pass
    return {
        "daily_synced_date": "",
        "matches": [],
        "history": {},
        "ledger": default_ledger
    }


def save_state(state: dict):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2, ensure_ascii=False)


def build_market_flow_summary(m: dict, curr_odds: dict) -> str:
    """Opening Odds vs Pre-Toss Odds মিলিয়ে STEAM / DRIFT বের করে।"""
    o1_open = m.get("open_t1_odds")
    o2_open = m.get("open_t2_odds")
    o1_now = curr_odds.get("t1_odds")
    o2_now = curr_odds.get("t2_odds")

    if o1_open and o2_open and o1_now and o2_now:
        diff1 = round(o1_now - o1_open, 2)
        if diff1 <= -0.04:
            return (
                f"{m['t1']} ওপেনিং অডস {o1_open} থেকে কমে {o1_now} হয়েছে 🔥 STEAM (স্মার্ট মানি প্রি-টসে {m['t1']}-এ ঢুকছে), "
                f"অন্যদিকে {m['t2']} {o2_open} থেকে বেড়ে {o2_now} 📉 DRIFT।"
            )
        elif diff1 >= 0.04:
            return (
                f"{m['t2']} ওপেনিং অডস {o2_open} থেকে কমে {o2_now} হয়েছে 🔥 STEAM (স্মার্ট মানি প্রি-টসে {m['t2']}-এ ঢুকছে), "
                f"অন্যদিকে {m['t1']} {o1_open} থেকে বেড়ে {o1_now} 📉 DRIFT।"
            )
        else:
            return f"{m['t1']} ({o1_open} ➔ {o1_now}) ও {m['t2']} ({o2_open} ➔ {o2_now}) ওপেনিং লাইনে স্থিতিশীল রয়েছে (STABLE)।"

    if o1_now and o2_now:
        return f"বর্তমান প্রি-টস মার্কেট অডস {m['t1']} @ {o1_now} vs {m['t2']} @ {o2_now}; টসের পর লাইভ মুভমেন্ট লক হবে।"

    return f"{m['t1']} ওপেনিং লাইন স্থিতিশীল; টসের পর এক্সচেঞ্জ অডস ভেরিফাই করা হবে।"


def run():
    now_bdt = datetime.now(BDT)
    today_str = now_bdt.strftime("%Y-%m-%d")
    now_ts = int(time.time())
    state = load_state()
    state_changed = False

    # ==================== ১. ডেইলি শিডিউল সিঙ্ক (১২:০২ AM BDT বা নতুন দিন শুরু হলে) ====================
    if state.get("daily_synced_date") != today_str:
        prev_date = state.get("daily_synced_date")
        if prev_date and state.get("matches"):
            state.setdefault("history", {})[prev_date] = state["matches"]
            keys = sorted(state["history"].keys())
            if len(keys) > 30:
                for old_k in keys[:-30]:
                    del state["history"][old_k]

        todays_matches, health = fetch_todays_matches()
        state["daily_synced_date"] = today_str
        state["matches"] = todays_matches
        radar_msg = format_midnight_radar(today_str, todays_matches, health)
        send_telegram(radar_msg)
        save_state(state)
        print(f"[Daily Sync] Synced {len(todays_matches)} Tier-1 matches for {today_str} BDT.")
        return

    # ==================== ২. ZERO-CREDIT LOCAL GATE ====================
    matches = state.get("matches", [])
    if not matches:
        print("[Zero-Credit Sleep] No Tier-1 matches scheduled today. 0 API calls used.")
        return

    active_tasks = []
    for m in matches:
        start_ts = m["start_ts"]
        toss_ts = m["toss_ts"]
        pre_toss_ts = m["pre_toss_ts"]

        if not m.get("pre_toss_sent") and (pre_toss_ts <= now_ts < toss_ts):
            active_tasks.append((m, "PRE_TOSS"))
        elif not m.get("post_toss_sent") and (toss_ts <= now_ts <= start_ts + 3600):
            active_tasks.append((m, "POST_TOSS"))
        elif not m.get("session_sent") and (start_ts + 900 <= now_ts <= start_ts + 5400):
            active_tasks.append((m, "SESSION_PP"))
        elif not m.get("innings_sent") and (start_ts + 3600 <= now_ts <= start_ts + 9000):
            active_tasks.append((m, "INNINGS_BREAK"))
        elif not m.get("post_match_sent") and (now_ts >= start_ts + 7200):
            active_tasks.append((m, "POST_MATCH"))

    if not active_tasks:
        print(f"[Zero-Credit Sleep] {now_bdt.strftime('%I:%M %p BDT')} — No match in active window. 0 API calls used.")
        return

    # ==================== ৩. স্নাইপার অ্যালার্ট এক্সিকিউশন ====================
    for m, stage in active_tasks:
        print(f"[Sniper Check] {m['t1']} vs {m['t2']} -> Stage: {stage}")

        if stage == "PRE_TOSS":
            weather = fetch_weather_dew(m["lat"], m["lon"], m["start_ts"])
            odds_now = fetch_market_odds(m["t1_full"], m["t2_full"], include_odds_api=True)
            flow_str = build_market_flow_summary(m, odds_now)
            ai_data = analyze_match_with_ai(m, weather, stage="PRE_TOSS", market_flow_str=flow_str)
            msg = format_pre_toss_blueprint(m, weather, ai_data)
            if send_telegram(msg):
                m["pre_toss_sent"] = True
                state_changed = True

        elif stage == "POST_TOSS":
            center = fetch_match_center(m["match_id"])
            if not center.get("toss_winner") and now_ts < (m["start_ts"] + 600):
                print(f"[Wait Toss] {m['t1']} vs {m['t2']} toss not published yet.")
                continue

            weather = fetch_weather_dew(m["lat"], m["lon"], m["start_ts"])
            ai_data = analyze_match_with_ai(m, weather, center=center, stage="POST_TOSS")
            odds_data = fetch_market_odds(m["t1_full"], m["t2_full"], include_odds_api=True)
            gate = evaluate_three_gates(m, center, ai_data, odds_data, weather)

            msg = format_post_toss_verdict(m, center, gate, odds_data, ai_data, weather)
            if send_telegram(msg):
                m["post_toss_sent"] = True
                m["sniper_fired"] = gate["fired"]
                m["sniper_pick"] = gate["pick"]
                m["sniper_odds"] = gate["decimal_odds"]
                m["sniper_prob"] = gate["fav_prob"]
                m["sniper_units"] = gate["units"]
                if gate["fired"]:
                    state["ledger"]["fired"] += 1
                else:
                    state["ledger"]["dropped"] += 1
                state_changed = True

        elif stage == "SESSION_PP":
            center = fetch_match_center(m["match_id"])
            innings = center.get("innings", [])
            if not innings:
                continue
            inn1 = innings[0]
            if 4.5 <= inn1["overs"] <= 12.0 and (inn1["runs"] > 0 or inn1["wickets"] > 0):
                weather = fetch_weather_dew(m["lat"], m["lon"], m["start_ts"])
                msg = format_session_alert(m, inn1, weather)
                if send_telegram(msg):
                    m["session_sent"] = True
                    state_changed = True

        elif stage == "INNINGS_BREAK":
            center = fetch_match_center(m["match_id"])
            innings = center.get("innings", [])
            if not innings:
                continue
            inn1 = innings[0]
            state_low = (center.get("state") or "").lower()
            is_break = (
                "innings break" in state_low
                or (len(innings) == 2 and innings[1]["overs"] <= 3.0)
                or (len(innings) == 1 and (inn1["overs"] >= 19.5 or inn1["wickets"] == 10))
            )
            if is_break and inn1["runs"] > 0:
                weather = fetch_weather_dew(m["lat"], m["lon"], m["start_ts"])
                odds_data = fetch_market_odds(m["t1_full"], m["t2_full"], include_odds_api=True)
                msg, break_up = format_innings_break(m, inn1, odds_data, weather)
                if send_telegram(msg):
                    m["innings_sent"] = True
                    if break_up["new_fire"]:
                        m["sniper_fired"] = True
                        m["sniper_pick"] = break_up["pick"]
                        m["sniper_odds"] = break_up["odds"]
                        m["sniper_prob"] = break_up["prob"]
                        m["sniper_units"] = break_up["units"]
                        state["ledger"]["fired"] += 1
                        state["ledger"]["dropped"] = max(0, state["ledger"]["dropped"] - 1)
                    state_changed = True

        elif stage == "POST_MATCH":
            center = fetch_match_center(m["match_id"])
            state_low = (center.get("state") or "").lower()
            status_low = (center.get("status") or "").lower()
            is_finished = any(
                k in state_low or k in status_low
                for k in ["complete", "won by", "tied", "no result", "abandoned"]
            )
            if is_finished or (now_ts >= m["start_ts"] + 28800):
                msg = format_post_match_audit(m, center, state["ledger"])
                if send_telegram(msg):
                    m["post_match_sent"] = True
                    state_changed = True

    if state_changed:
        save_state(state)
        print("[State Saved] Updated state.json ledger.")


if __name__ == "__main__":
    run()