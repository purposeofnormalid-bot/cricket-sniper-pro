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

    # ==================== ১. ডেইলি শিডিউল সিঙ্ক + অসমাপ্ত ম্যাচ ক্যারি-ওভার ====================
    if state.get("daily_synced_date") != today_str:
        prev_date = state.get("daily_synced_date")
        prev_matches = state.get("matches", [])
        if prev_date and prev_matches:
            state.setdefault("history", {})[prev_date] = prev_matches
            keys = sorted(state["history"].keys())
            if len(keys) > 30:
                for old_k in keys[:-30]:
                    del state["history"][old_k]

        # যতক্ষণ না ম্যাচ শেষ হচ্ছে (১৪ ঘণ্টা পর্যন্ত ডিলে হলেও), আগের দিনের ম্যাচ ব্যাকগ্রাউন্ডে চালু থাকবে
        carry_over = [
            old_m for old_m in prev_matches
            if not old_m.get("post_match_sent") and (now_ts - old_m.get("start_ts", 0)) <= 50400
        ]

        todays_matches, health = fetch_todays_matches()
        seen_ids = {m["match_id"] for m in carry_over}
        merged_matches = list(carry_over)
        for tm in todays_matches:
            if tm["match_id"] not in seen_ids:
                merged_matches.append(tm)
                seen_ids.add(tm["match_id"])

        state["daily_synced_date"] = today_str
        state["matches"] = merged_matches
        radar_msg = format_midnight_radar(today_str, todays_matches, health)
        send_telegram(radar_msg)
        state_changed = True
        print(f"[Daily Sync] Synced {len(todays_matches)} new + {len(carry_over)} active carry-over matches.")

    # ==================== ২. ZERO-CREDIT LOCAL GATE (মাল্টি-ম্যাচ ও ডিলে-প্রুফ) ====================
    matches = state.get("matches", [])
    if not matches:
        if state_changed:
            save_state(state)
        print("[Zero-Credit Sleep] No Tier-1 matches scheduled today. 0 API calls used.")
        return

    active_matches = []
    for m in matches:
        if m.get("post_match_sent"):
            continue
        # প্রি-টস থেকে শুরু করে ম্যাচ একদম শেষ না হওয়া পর্যন্ত (সর্বোচ্চ ১৪ ঘণ্টা) মনিটরিং চালু থাকবে
        if m["pre_toss_ts"] <= now_ts <= m["start_ts"] + 50400:
            active_matches.append(m)

    if not active_matches:
        if state_changed:
            save_state(state)
        print(f"[Zero-Credit Sleep] {now_bdt.strftime('%I:%M %p BDT')} — No match in active window. 0 API calls used.")
        return

    # ==================== ৩. প্যারালাল স্নাইপার এক্সিকিউশন (প্রতিটি ম্যাচ স্বাধীনভাবে চলবে) ====================
    for m in active_matches:
        start_ts = m["start_ts"]
        toss_ts = m["toss_ts"]
        pre_toss_ts = m["pre_toss_ts"]

        # ধাপ ১: PRE-TOSS (টসের আগে বা ডিলে চলাকালীন একবারই পাঠাবে)
        if not m.get("pre_toss_sent") and (pre_toss_ts <= now_ts < start_ts + 14400):
            print(f"[Sniper Active] {m['t1']} vs {m['t2']} -> Stage: PRE_TOSS")
            weather = fetch_weather_dew(m["lat"], m["lon"], start_ts)
            odds_now = fetch_market_odds(m["t1_full"], m["t2_full"], include_odds_api=True)
            flow_str = build_market_flow_summary(m, odds_now)
            ai_data = analyze_match_with_ai(m, weather, stage="PRE_TOSS", market_flow_str=flow_str)
            msg = format_pre_toss_blueprint(m, weather, ai_data)
            if send_telegram(msg):
                m["pre_toss_sent"] = True
                state_changed = True
            if now_ts < toss_ts:
                continue

        if now_ts < toss_ts:
            continue

        # টস সময় পার হলে প্রতি সাইকেলে একবারই স্কোরকার্ড ও স্ট্যাটাস আনবে
        center = fetch_match_center(m["match_id"])
        state_low = (center.get("state") or "").lower()
        status_low = (center.get("status") or "").lower()
        innings = center.get("innings", [])

        is_finished = any(
            k in state_low or k in status_low
            for k in ["complete", "won by", "tied", "no result", "abandoned"]
        )

        # ম্যাচ অফিশিয়ালি শেষ বা পরিত্যক্ত হলেই কেবল POST_MATCH পাঠাবে
        if is_finished or (now_ts >= start_ts + 50400):
            if not m.get("post_match_sent"):
                print(f"[Sniper Active] {m['t1']} vs {m['t2']} -> Stage: POST_MATCH")
                msg = format_post_match_audit(m, center, state["ledger"])
                if send_telegram(msg):
                    m["post_match_sent"] = True
                    state_changed = True
            continue

        # ধাপ ২: CONFIRMED TOSS (যতক্ষণ না টস হচ্ছে বা ম্যাচ পরিত্যক্ত হচ্ছে, ততক্ষণ অপেক্ষা করবে)
        if not m.get("post_toss_sent"):
            toss_ready = bool(center.get("toss_winner")) or (len(innings) >= 1 and innings[0]["overs"] > 0)
            if not toss_ready:
                print(f"[Rain/Delay Wait] {m['t1']} vs {m['t2']} — Waiting for toss ({center.get('status') or 'Delayed'}).")
                continue

            print(f"[Sniper Active] {m['t1']} vs {m['t2']} -> Stage: POST_TOSS")
            weather = fetch_weather_dew(m["lat"], m["lon"], now_ts)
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

        # ধাপ ৩: POWERPLAY / SESSION REVIEW (ঘড়ি নয়, আসল ওভার 4.5–15.0 দেখেই পাঠাবে)
        if m.get("post_toss_sent") and not m.get("session_sent") and len(innings) >= 1:
            inn1 = innings[0]
            if len(innings) >= 2 or inn1["overs"] > 15.0:
                m["session_sent"] = True
                state_changed = True
            elif 4.5 <= inn1["overs"] <= 15.0 and (inn1["runs"] > 0 or inn1["wickets"] > 0):
                print(f"[Sniper Active] {m['t1']} vs {m['t2']} -> Stage: SESSION_PP ({inn1['overs']} ov)")
                weather = fetch_weather_dew(m["lat"], m["lon"], now_ts)
                msg = format_session_alert(m, inn1, weather)
                if send_telegram(msg):
                    m["session_sent"] = True
                    state_changed = True

        # ধাপ ৪: 1ST INNINGS BREAK (১ম ইনিংস শেষ হওয়ার সাথে সাথেই পাঠাবে, যত ডিলেই হোক)
        if not m.get("innings_sent") and len(innings) >= 1:
            inn1 = innings[0]
            if len(innings) == 2 and innings[1]["overs"] > 8.0:
                m["innings_sent"] = True
                state_changed = True
            else:
                is_break = (
                    "innings break" in state_low
                    or (len(innings) == 2 and innings[1]["overs"] <= 8.0)
                    or (len(innings) == 1 and (inn1["overs"] >= 19.5 or inn1["wickets"] == 10))
                )
                if is_break and inn1["runs"] > 0:
                    print(f"[Sniper Active] {m['t1']} vs {m['t2']} -> Stage: INNINGS_BREAK")
                    weather = fetch_weather_dew(m["lat"], m["lon"], now_ts)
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

    if state_changed:
        save_state(state)
        print("[State Saved] Updated state.json ledger.")


if __name__ == "__main__":
    run()