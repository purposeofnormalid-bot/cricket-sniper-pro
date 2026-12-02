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
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict) and "matches" in data:
                    return data
        except Exception:
            pass
    return {
        "daily_synced_date": "",
        "matches": [],
        "history": {},
        "ledger": {"fired": 0, "dropped": 0}
    }


def save_state(state: dict):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2, ensure_ascii=False)


def run():
    now_bdt = datetime.now(BDT)
    today_str = now_bdt.strftime("%Y-%m-%d")
    now_ts = int(time.time())
    state = load_state()
    state_changed = False

    # ==================== ১. ডেইলি শিডিউল সিঙ্ক (১২:০২ AM BDT বা দিনের প্রথম রান) ====================
    if state.get("daily_synced_date") != today_str:
        prev_date = state.get("daily_synced_date")
        if prev_date and state.get("matches"):
            state.setdefault("history", {})[prev_date] = state["matches"]
            # শেষ ৩০ দিনের হিস্ট্রি সংরক্ষণ করবে যাতে state.json কখনো ছোট হয়ে মুছে না যায়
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
        print(f"[Daily Sync] Synced {len(todays_matches)} matches for {today_str} BDT.")
        return

    # ==================== ২. ZERO-CREDIT LOCAL GATE ====================
    matches = state.get("matches", [])
    if not matches:
        print("[Zero-Credit Sleep] No matches scheduled today.")
        return

    active_tasks = []
    for m in matches:
        start_ts = m["start_ts"]
        toss_ts = m["toss_ts"]
        pre_toss_ts = m["pre_toss_ts"]

        if not m.get("pre_toss_sent") and (pre_toss_ts <= now_ts < toss_ts):
            active_tasks.append((m, "PRE_TOSS"))
        elif not m.get("post_toss_sent") and (toss_ts <= now_ts <= start_ts + 900):
            active_tasks.append((m, "POST_TOSS"))
        elif not m.get("session_sent") and (start_ts + 1200 <= now_ts <= start_ts + 3300):
            active_tasks.append((m, "SESSION_PP"))
        elif not m.get("innings_sent") and (start_ts + 4500 <= now_ts <= start_ts + 6900):
            active_tasks.append((m, "INNINGS_BREAK"))
        elif not m.get("post_match_sent") and (now_ts >= start_ts + 10800):
            active_tasks.append((m, "POST_MATCH"))

    if not active_tasks:
        print(f"[Zero-Credit Sleep] {now_bdt.strftime('%I:%M %p BDT')} — No match in active window. 0 API calls used.")
        return

    # ==================== ৩. স্নাইপার অ্যালার্ট এক্সিকিউশন ====================
    for m, stage in active_tasks:
        print(f"[Sniper Active] {m['t1']} vs {m['t2']} -> Stage: {stage}")
        weather = fetch_weather_dew(m["lat"], m["lon"], m["start_ts"])

        if stage == "PRE_TOSS":
            ai_data = analyze_match_with_ai(m, weather, stage="PRE_TOSS")
            msg = format_pre_toss_blueprint(m, weather, ai_data)
            if send_telegram(msg):
                m["pre_toss_sent"] = True
                state_changed = True

        elif stage == "POST_TOSS":
            center = fetch_match_center(m["match_id"])
            ai_data = analyze_match_with_ai(m, weather, center=center, stage="POST_TOSS")
            odds_data = fetch_market_odds(m["t1_full"], m["t2_full"], m["match_id"])
            gate = evaluate_three_gates(m, center, ai_data, odds_data, weather)

            msg = format_post_toss_verdict(m, center, gate, odds_data)
            if send_telegram(msg):
                m["post_toss_sent"] = True
                m["sniper_pick"] = gate["pick"]
                m["sniper_verdict"] = gate["verdict"]
                if gate["fired"]:
                    state["ledger"]["fired"] += 1
                else:
                    state["ledger"]["dropped"] += 1
                state_changed = True

        elif stage == "SESSION_PP":
            center = fetch_match_center(m["match_id"])
            odds_data = fetch_market_odds(m["t1_full"], m["t2_full"], m["match_id"])
            msg = format_session_alert(m, center, odds_data, weather)
            if send_telegram(msg):
                m["session_sent"] = True
                state_changed = True

        elif stage == "INNINGS_BREAK":
            center = fetch_match_center(m["match_id"])
            if len(center.get("innings", [])) >= 1:
                msg = format_innings_break(m, center, weather)
                if send_telegram(msg):
                    m["innings_sent"] = True
                    state_changed = True

        elif stage == "POST_MATCH":
            center = fetch_match_center(m["match_id"])
            state_low = (center.get("state") or "").lower()
            if "complete" in state_low or "result" in state_low or now_ts >= m["start_ts"] + 16200:
                msg = format_post_match_audit(m, center, state["ledger"])
                if send_telegram(msg):
                    m["post_match_sent"] = True
                    state_changed = True

    if state_changed:
        save_state(state)
        print("[State Saved] Updated state.json ledger.")


if __name__ == "__main__":
    run()
