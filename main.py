import json
import os
import time
from datetime import datetime, timezone
import pytz

from config import LOCAL_TZ, STATE_FILE
from data_fetchers import (
    fetch_todays_matches, fetch_match_center,
    fetch_weather_dew, fetch_market_odds, _pair_key,
    is_allowed_tier1_match
)
from ai_analyst import analyze_match_with_ai
from sniper_engine import (
    devig_odds, evaluate_three_gates, send_telegram,
    format_midnight_radar, format_pre_toss_blueprint,
    format_post_toss_verdict, format_session_alert,
    format_innings_break, format_second_innings_chase,
    format_test_update, format_post_match_audit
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
                    data.setdefault("morning_synced_date", "")
                    ledger = data.setdefault("ledger", {})
                    for k, v in default_ledger.items():
                        ledger.setdefault(k, v)
                    return data
        except Exception:
            pass
    return {
        "daily_synced_date": "",
        "morning_synced_date": "",
        "matches": [],
        "history": {},
        "ledger": default_ledger
    }


def save_state(state: dict):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2, ensure_ascii=False)


def _match_sig(m: dict) -> tuple:
    m_date = m.get("match_date_bdt") or ""
    if not m_date and m.get("start_ts"):
        m_date = datetime.fromtimestamp(m["start_ts"], tz=timezone.utc).astimezone(BDT).strftime("%Y-%m-%d")
    return _pair_key(m.get("t1_full", m.get("t1", "")), m.get("t2_full", m.get("t2", ""))) + (m_date,)


def build_market_flow_summary(m: dict, curr_odds: dict) -> str:
    o1_open = m.get("open_t1_odds")
    o2_open = m.get("open_t2_odds")
    o1_now = curr_odds.get("t1_odds")
    o2_now = curr_odds.get("t2_odds")

    if o1_open and o2_open and o1_now and o2_now:
        op1, op2, _ = devig_odds(o1_open, o2_open, m.get("open_draw_odds"))
        np1, np2, _ = devig_odds(o1_now, o2_now, curr_odds.get("draw_odds"))
        shift1 = round(np1 - op1, 1)
        if shift1 >= 2.0:
            return (
                f"{m['t1']} অডস {o1_open} ➔ {o1_now} (🔥 +{shift1}% Steam — {m['t1']}-এর দিকে বড় টাকা ঢুকছে, ম্যাচ জেতার কনফিডেন্স হাই: {np1}%), "
                f"অন্যদিকে {m['t2']} {o2_open} ➔ {o2_now} ({np2}%, চাপে আছে)।"
            )
        elif shift1 <= -2.0:
            s2 = abs(shift1)
            return (
                f"{m['t2']} অডস {o2_open} ➔ {o2_now} (🔥 +{s2}% Steam — {m['t2']}-এর দিকে বড় টাকা ঢুকছে, ম্যাচ জেতার কনফিডেন্স হাই: {np2}%), "
                f"অন্যদিকে {m['t1']} {o1_open} ➔ {o1_now} ({np1}%, চাপে আছে)।"
            )
        else:
            fav = m['t1'] if np1 >= np2 else m['t2']
            fav_p = max(np1, np2)
            return (
                f"{m['t1']} ({o1_open} ➔ {o1_now}, {np1}%) ও {m['t2']} ({o2_open} ➔ {o2_now}, {np2}%) "
                f"স্থিতিশীল রয়েছে—মার্কেট অনুযায়ী {fav} ({fav_p}%) এগিয়ে।"
            )

    if o1_now and o2_now:
        np1, np2, _ = devig_odds(o1_now, o2_now, curr_odds.get("draw_odds"))
        fav = m['t1'] if np1 >= np2 else m['t2']
        return f"প্রি-টস Match Odds: {m['t1']} @ {o1_now} ({np1}%) vs {m['t2']} @ {o2_now} ({np2}%) — {fav} ফেভারিট।"

    return f"{m['t1']} বনাম {m['t2']} লাইভ অডস ফিড পেন্ডিং; টসের পর ম্যানুয়াল/এক্সচেঞ্জ অডস ভেরিফাই হবে।"


def _max_window_seconds(fmt: str) -> int:
    if fmt == "TEST":
        return 475200
    if fmt == "ODI":
        return 64800
    return 50400


def _carry_over_limit_seconds(fmt: str) -> int:
    if fmt == "TEST":
        return 432000
    if fmt == "ODI":
        return 30600
    return 16200


def _should_skip_poll_cooldown(m: dict, now_ts: int) -> bool:
    elapsed = now_ts - int(m.get("last_poll_ts", 0))
    if not m.get("post_toss_sent") or not m.get("real_toss_confirmed"):
        if m.get("time_tba") and elapsed < 900:
            return True
        return False

    fmt = m.get("format", "T20")
    inn_cnt = int(m.get("last_inn_count", 0))
    last_ov = float(m.get("last_overs", 0.0))

    if fmt == "TEST":
        return elapsed < 2100

    if fmt == "ODI":
        if not m.get("session_sent") and inn_cnt == 1 and 0.1 <= last_ov < 6.0 and elapsed < 480:
            return True
        if m.get("session_sent") and not m.get("mid_session_sent") and inn_cnt == 1 and last_ov < 20.0 and elapsed < 600:
            return True
        if m.get("mid_session_sent") and not m.get("innings_sent") and inn_cnt == 1 and last_ov < 42.0 and elapsed < 600:
            return True
        if m.get("innings_sent") and not m.get("chase_sent") and inn_cnt == 2 and 0.1 <= last_ov < 10.0 and elapsed < 480:
            return True
        if m.get("chase_sent") and not m.get("post_match_sent") and inn_cnt == 2 and last_ov < 38.0 and elapsed < 480:
            return True
        return False

    if not m.get("session_sent") and inn_cnt == 1 and 0.1 <= last_ov < 2.5 and elapsed < 180:
        return True
    if m.get("session_sent") and not m.get("innings_sent") and inn_cnt == 1 and last_ov < 15.0 and elapsed < 240:
        return True
    if m.get("innings_sent") and not m.get("chase_sent") and inn_cnt == 2 and 0.1 <= last_ov < 2.5 and elapsed < 180:
        return True
    if m.get("chase_sent") and not m.get("post_match_sent") and inn_cnt == 2 and last_ov < 12.0 and elapsed < 240:
        return True
    return False


def _format_morning_added_alert(today_str: str, added: list) -> str:
    lines = [f"🆕 SCHEDULE BACKUP SYNC • {today_str}", ""]
    for idx, m in enumerate(added, 1):
        lines.append(f"{idx}. {m['t1_full']} vs {m['t2_full']} ({m['format']} • {m['category']})")
        lines.append(f"🏆 {m['series']}")
        lines.append(f"🏟 {m['venue']}")
        lines.append(f"⏰ Pre-Toss: {m['pre_toss_bdt']} | Toss: {m['toss_bdt']} | Match: {m['start_bdt']} BDT")
        lines.append("")
    lines.append("✅ 00:00 UTC সিঙ্কের পর আজকের মিস হওয়া Tier-1 ম্যাচ শিডিউলে যুক্ত হয়েছে।")
    return "\n".join(lines)


def _process_single_match(m: dict, state: dict, today_str: str, now_ts: int) -> bool:
    changed = False
    fmt = m.get("format", "T20")
    is_test = (fmt == "TEST")
    start_ts = m["start_ts"]
    toss_ts = m["toss_ts"]
    pre_toss_ts = m["pre_toss_ts"]

    # Stage 1: PRE-TOSS
    if not m.get("pre_toss_sent"):
        if (not m.get("time_tba")) and now_ts >= start_ts:
            m["pre_toss_sent"] = True
            changed = True
        elif pre_toss_ts <= now_ts:
            print(f"[Sniper Active] {m['t1']} vs {m['t2']} ({fmt}) -> Stage: PRE_TOSS")
            weather = fetch_weather_dew(m["lat"], m["lon"], start_ts, is_test=is_test)
            odds_now = fetch_market_odds(m["t1_full"], m["t2_full"], include_odds_api=True, expected_start_ts=start_ts)
            if odds_now.get("odds_available"):
                m["pre_toss_t1_odds"] = odds_now["t1_odds"]
                m["pre_toss_t2_odds"] = odds_now["t2_odds"]
                m["pre_toss_draw_odds"] = odds_now.get("draw_odds")
                if not m.get("open_t1_odds"):
                    m["open_t1_odds"] = odds_now["t1_odds"]
                    m["open_t2_odds"] = odds_now["t2_odds"]
                    m["open_draw_odds"] = odds_now.get("draw_odds")
            flow_str = build_market_flow_summary(m, odds_now)
            ai_data = analyze_match_with_ai(m, weather, stage="PRE_TOSS", market_flow_str=flow_str)
            m["pre_toss_fav"] = ai_data["favored_team"]
            m["pre_toss_prob"] = ai_data["base_win_prob"]
            msg = format_pre_toss_blueprint(m, weather, ai_data)
            if send_telegram(msg):
                m["pre_toss_sent"] = True
                changed = True
            if now_ts < toss_ts:
                return changed

    if now_ts < toss_ts:
        return changed

    if _should_skip_poll_cooldown(m, now_ts):
        print(f"[Cooldown Sleep] {m['t1']} vs {m['t2']} ({fmt}) — Overs {m.get('last_overs')}, skipping poll.")
        return changed

    need_real_toss = (not m.get("post_toss_sent")) or (not m.get("real_toss_confirmed"))
    center = fetch_match_center(
        match_id=m["match_id"],
        cb_id=m.get("cb_id", ""),
        cricapi_id=m.get("cricapi_id", ""),
        need_xi=need_real_toss,
        t1=m["t1"],
        t2=m["t2"],
        t1_full=m["t1_full"],
        t2_full=m["t2_full"],
        expected_start_ts=start_ts,
        expected_format=fmt
    )

    if center.get("resolved_cb_id") and not m.get("cb_id"):
        m["cb_id"] = center["resolved_cb_id"]
        changed = True
    res_fmt = center.get("resolved_format")
    if res_fmt in ("TEST", "ODI") and fmt != res_fmt:
        m["format"] = res_fmt
        fmt = res_fmt
        is_test = (fmt == "TEST")
        changed = True

    innings = center.get("innings", [])
    m["last_poll_ts"] = now_ts
    m["last_inn_count"] = len(innings)
    m["last_overs"] = innings[-1]["overs"] if innings else 0.0
    changed = True

    state_low = (center.get("state") or "").lower()
    status_low = (center.get("status") or "").lower()

    is_finished = bool(center.get("match_ended")) or any(
        k in state_low or k in status_low
        for k in ["complete", "won by", "tied", "no result", "abandoned", "match drawn", "postponed", "cancelled", "canceled"]
    )

    if is_finished and now_ts < start_ts and not any(k in status_low for k in ["abandon", "postpon", "cancel"]):
        is_finished = False

    # Final Stage: POST_MATCH
    if is_finished or (now_ts >= start_ts + _max_window_seconds(fmt)):
        if not m.get("post_match_sent"):
            print(f"[Sniper Active] {m['t1']} vs {m['t2']} ({fmt}) -> Stage: POST_MATCH")
            msg = format_post_match_audit(m, center, state["ledger"])
            if send_telegram(msg):
                m["post_match_sent"] = True
                m["post_toss_sent"] = True
                m["real_toss_confirmed"] = True
                changed = True
        return changed

    # Stage 2: CONFIRMED TOSS
    if not center.get("toss_winner") and len(innings) >= 1 and innings[0]["overs"] > 0:
        bat_first = innings[0].get("team_full") or innings[0].get("team") or ""
        if bat_first:
            center["toss_winner"] = bat_first
            center["toss_decision"] = "bat"
            center["toss_inferred"] = True

    has_real_toss = bool(center.get("toss_winner")) or (len(innings) >= 1 and innings[0]["overs"] > 0)
    should_send_toss = (not m.get("post_toss_sent")) or (has_real_toss and not m.get("real_toss_confirmed"))

    if should_send_toss:
        if is_test and now_ts >= (start_ts + 3600) and not has_real_toss:
            m["post_toss_sent"] = True
            m["real_toss_confirmed"] = True
            return True

        if not has_real_toss:
            print(f"[Toss Wait] {m['t1']} vs {m['t2']} ({fmt}) — Waiting for real toss confirmation.")
            return changed

        print(f"[Sniper Active] {m['t1']} vs {m['t2']} ({fmt}) -> Stage: POST_TOSS (real=True)")
        weather = fetch_weather_dew(m["lat"], m["lon"], now_ts, is_test=is_test)
        odds_data = fetch_market_odds(m["t1_full"], m["t2_full"], include_odds_api=True, expected_start_ts=start_ts)

        if not odds_data.get("odds_available"):
            bk_o1 = m.get("pre_toss_t1_odds") or m.get("open_t1_odds")
            bk_o2 = m.get("pre_toss_t2_odds") or m.get("open_t2_odds")
            bk_dr = m.get("pre_toss_draw_odds") or m.get("open_draw_odds")
            if bk_o1 and bk_o2:
                odds_data.update({
                    "odds_available": True,
                    "source": "Pre-Toss Locked",
                    "t1_odds": bk_o1,
                    "t2_odds": bk_o2,
                    "draw_odds": bk_dr
                })

        flow_str = build_market_flow_summary(m, odds_data)
        ai_data = analyze_match_with_ai(m, weather, center=center, stage="POST_TOSS", market_flow_str=flow_str)
        if not m.get("pre_toss_fav"):
            m["pre_toss_fav"] = ai_data["favored_team"]
            m["pre_toss_prob"] = ai_data["base_win_prob"]

        gate = evaluate_three_gates(m, center, ai_data, odds_data, weather)
        msg = format_post_toss_verdict(m, center, gate, odds_data, ai_data, weather)
        if send_telegram(msg):
            m["post_toss_sent"] = True
            m["real_toss_confirmed"] = True
            m["sniper_fired"] = gate["fired"]
            m["sniper_pick"] = gate["pick"]
            m["sniper_odds"] = gate["decimal_odds"]
            m["sniper_prob"] = gate["fav_prob"]
            m["sniper_units"] = gate["units"]
            if gate["fired"]:
                state["ledger"]["fired"] += 1
            elif gate.get("tier") == "DROP":
                state["ledger"]["dropped"] += 1
            changed = True

    # Branch A: TEST MATCH ROUTER
    if is_test:
        completed_inns = max(0, len(innings) - 1)
        if completed_inns > int(m.get("test_innings_notified", 0)):
            weather = fetch_weather_dew(m["lat"], m["lon"], now_ts, is_test=True)
            ev_title = "4TH INNINGS TARGET SET" if completed_inns == 3 else f"INNINGS {completed_inns} COMPLETE • LEAD UPDATE"
            msg = format_test_update(m, center, weather, ev_title)
            if send_telegram(msg):
                m["test_innings_notified"] = completed_inns
                if completed_inns == 3:
                    m["test_4th_target_sent"] = True
                changed = True

        if "stumps" in status_low and m.get("test_last_stumps_date") != today_str:
            weather = fetch_weather_dew(m["lat"], m["lon"], now_ts, is_test=True)
            msg = format_test_update(m, center, weather, f"STUMPS REVIEW ({today_str})")
            if send_telegram(msg):
                m["test_last_stumps_date"] = today_str
                changed = True
        return changed

    # Branch B: ODI ROUTER (50 OVERS)
    if fmt == "ODI":
        if m.get("post_toss_sent") and not m.get("session_sent") and len(innings) >= 1:
            inn1 = innings[0]
            if len(innings) >= 2 or inn1["overs"] > 22.0:
                m["session_sent"] = True
                changed = True
            elif 7.5 <= inn1["overs"] <= 22.0 and (inn1["runs"] > 0 or inn1["wickets"] > 0):
                weather = fetch_weather_dew(m["lat"], m["lon"], now_ts)
                msg = format_session_alert(m, inn1, weather, stage_title="1ST INNINGS POWERPLAY (10 OV)")
                if send_telegram(msg):
                    m["session_sent"] = True
                    changed = True

        if m.get("session_sent") and not m.get("mid_session_sent") and len(innings) >= 1:
            inn1 = innings[0]
            if len(innings) >= 2 or inn1["overs"] > 40.0:
                m["mid_session_sent"] = True
                changed = True
            elif 23.0 <= inn1["overs"] <= 40.0 and (inn1["runs"] > 0 or inn1["wickets"] > 0):
                weather = fetch_weather_dew(m["lat"], m["lon"], now_ts)
                msg = format_session_alert(m, inn1, weather, stage_title="1ST INNINGS MID-REVIEW (25-30 OV)")
                if send_telegram(msg):
                    m["mid_session_sent"] = True
                    changed = True

        if not m.get("innings_sent") and len(innings) >= 1:
            inn1 = innings[0]
            is_break = (
                "innings break" in state_low
                or (len(innings) == 2 and innings[1]["overs"] <= 38.0)
                or (len(innings) == 1 and (inn1["overs"] >= 48.0 or inn1["wickets"] == 10))
            )
            if is_break and inn1["runs"] > 0:
                weather = fetch_weather_dew(m["lat"], m["lon"], now_ts)
                odds_data = fetch_market_odds(m["t1_full"], m["t2_full"], include_odds_api=True, expected_start_ts=start_ts)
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
                    changed = True

        if m.get("innings_sent") and not m.get("chase_sent") and len(innings) == 2:
            inn1, inn2 = innings[0], innings[1]
            if inn2["overs"] > 38.0:
                m["chase_sent"] = True
                changed = True
            elif 12.0 <= inn2["overs"] <= 38.0 and (inn2["runs"] > 0 or inn2["wickets"] > 0):
                weather = fetch_weather_dew(m["lat"], m["lon"], now_ts)
                msg = format_second_innings_chase(m, inn1, inn2, weather)
                if send_telegram(msg):
                    m["chase_sent"] = True
                    changed = True
        return changed

    # Branch C: T20 & THE HUNDRED ROUTER (3.5 Ov Fast Trigger)
    if m.get("post_toss_sent") and not m.get("session_sent") and len(innings) >= 1:
        inn1 = innings[0]
        pp_min = 3.0 if fmt == "HUNDRED" else 3.5
        if len(innings) >= 2 or inn1["overs"] > 18.5:
            m["session_sent"] = True
            changed = True
        elif pp_min <= inn1["overs"] <= 18.5 and (inn1["runs"] > 0 or inn1["wickets"] > 0):
            weather = fetch_weather_dew(m["lat"], m["lon"], now_ts)
            ttl = "1ST INNINGS 25-BALL PP REVIEW" if fmt == "HUNDRED" else "1ST INNINGS POWERPLAY REVIEW"
            msg = format_session_alert(m, inn1, weather, stage_title=ttl)
            if send_telegram(msg):
                m["session_sent"] = True
                changed = True

    if not m.get("innings_sent") and len(innings) >= 1:
        inn1 = innings[0]
        is_break = (
            "innings break" in state_low
            or (len(innings) == 2 and innings[1]["overs"] <= 18.5)
            or (len(innings) == 1 and (inn1["overs"] >= 19.0 or inn1["wickets"] == 10))
        )
        if is_break and inn1["runs"] > 0:
            weather = fetch_weather_dew(m["lat"], m["lon"], now_ts)
            odds_data = fetch_market_odds(m["t1_full"], m["t2_full"], include_odds_api=True, expected_start_ts=start_ts)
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
                changed = True

    if m.get("innings_sent") and not m.get("chase_sent") and len(innings) == 2:
        inn1, inn2 = innings[0], innings[1]
        if inn2["overs"] > 18.5:
            m["chase_sent"] = True
            changed = True
        elif 3.5 <= inn2["overs"] <= 18.5 and (inn2["runs"] > 0 or inn2["wickets"] > 0):
            weather = fetch_weather_dew(m["lat"], m["lon"], now_ts)
            msg = format_second_innings_chase(m, inn1, inn2, weather)
            if send_telegram(msg):
                m["chase_sent"] = True
                changed = True

    return changed


def run():
    now_bdt = datetime.now(BDT)
    today_str = now_bdt.strftime("%Y-%m-%d")
    now_ts = int(time.time())
    state = load_state()
    state_changed = False

    # Auto-clean any previously queued non-Tier-1/domestic matches
    raw_matches = state.get("matches", [])
    cleaned_matches = []
    for m in raw_matches:
        if (not m.get("pre_toss_sent")) and (not is_allowed_tier1_match(
            m.get("series", ""), m.get("desc", ""), "", m.get("status", ""),
            m.get("t1_full", ""), m.get("t2_full", "")
        )):
            print(f"[Auto-Clean] Removed non-Tier-1 match: {m.get('t1_full')} vs {m.get('t2_full')}")
            state_changed = True
            continue
        cleaned_matches.append(m)
    state["matches"] = cleaned_matches

    # ==================== 1. DAILY MIDNIGHT SYNC (DATE-AWARE & DUPLICATE-FREE) ====================
    if state.get("daily_synced_date") != today_str:
        prev_date = state.get("daily_synced_date")
        prev_matches = state.get("matches", [])
        if prev_date and prev_matches:
            state.setdefault("history", {})[prev_date] = prev_matches
            keys = sorted(state["history"].keys())
            if len(keys) > 30:
                for old_k in keys[:-30]:
                    del state["history"][old_k]

        carry_over = []
        seen_carry_sigs = set()
        for old_m in prev_matches:
            if old_m.get("post_match_sent"):
                continue
            fmt_old = old_m.get("format", "T20")
            if 0 <= (now_ts - old_m.get("start_ts", 0)) <= _carry_over_limit_seconds(fmt_old):
                sig = _match_sig(old_m)
                if sig in seen_carry_sigs:
                    continue
                seen_carry_sigs.add(sig)
                old_m["live_badge"] = "LIVE"
                if now_ts >= (old_m.get("start_ts", 0) + 1800):
                    old_m["pre_toss_sent"] = True
                    old_m["post_toss_sent"] = True
                    old_m["real_toss_confirmed"] = True
                carry_over.append(old_m)

        todays_matches, health = fetch_todays_matches()

        seen_ids = {m["match_id"] for m in carry_over}
        seen_sigs = {_match_sig(m) for m in carry_over}

        merged_matches = list(carry_over)
        for tm in todays_matches:
            sig = _match_sig(tm)
            if tm["match_id"] not in seen_ids and sig not in seen_sigs:
                merged_matches.append(tm)
                seen_ids.add(tm["match_id"])
                seen_sigs.add(sig)

        display_ids = set()
        display_sigs = set()
        display_matches = []
        for cm in carry_over:
            sig = _match_sig(cm)
            if cm.get("format") == "TEST" and cm["match_id"] not in display_ids and sig not in display_sigs:
                display_matches.append(cm)
                display_ids.add(cm["match_id"])
                display_sigs.add(sig)
        for tm in todays_matches:
            sig = _match_sig(tm)
            if tm["match_id"] not in display_ids and sig not in display_sigs:
                display_matches.append(tm)
                display_ids.add(tm["match_id"])
                display_sigs.add(sig)
        display_matches.sort(key=lambda x: x["start_ts"])

        state["daily_synced_date"] = today_str
        state["morning_synced_date"] = ""
        state["matches"] = merged_matches
        radar_msg = format_midnight_radar(today_str, display_matches, health)
        send_telegram(radar_msg)
        state_changed = True
        print(f"[Daily Sync] Displayed {len(display_matches)} today matches ({len(carry_over)} carry-over).")

    # ==================== 1B. 6:00 AM BDT (00:00 UTC) BACKUP SYNC ====================
    elif now_bdt.hour >= 6 and state.get("morning_synced_date") != today_str:
        fresh_matches, _ = fetch_todays_matches()
        existing_matches = state.get("matches", [])
        seen_ids = {m["match_id"] for m in existing_matches}
        seen_sigs = {_match_sig(m) for m in existing_matches}

        added = []
        for fm in fresh_matches:
            sig = _match_sig(fm)
            if fm["match_id"] not in seen_ids and sig not in seen_sigs:
                existing_matches.append(fm)
                added.append(fm)
                seen_ids.add(fm["match_id"])
                seen_sigs.add(sig)

        state["morning_synced_date"] = today_str
        if added:
            existing_matches.sort(key=lambda x: x["start_ts"])
            state["matches"] = existing_matches
            send_telegram(_format_morning_added_alert(today_str, added))
            print(f"[Backup Sync] Added {len(added)} missed Tier-1 match(es).")
        else:
            print("[Backup Sync] All Tier-1 matches already synced.")
        state_changed = True

    # ==================== 2. ZERO-CREDIT LOCAL GATE ====================
    matches = state.get("matches", [])
    if not matches:
        if state_changed:
            save_state(state)
        print("[Zero-Credit Sleep] No matches scheduled today. 0 API calls used.")
        return

    active_matches = []
    for m in matches:
        if m.get("post_match_sent"):
            continue
        fmt = m.get("format", "T20")
        if m["pre_toss_ts"] <= now_ts <= m["start_ts"] + _max_window_seconds(fmt):
            active_matches.append(m)

    if not active_matches:
        if state_changed:
            save_state(state)
        print(f"[Zero-Credit Sleep] {now_bdt.strftime('%I:%M %p BDT')} — No match in active window. 0 API calls used.")
        return

    # ==================== 3. ISOLATED MULTI-MATCH EXECUTION ====================
    for m in active_matches:
        try:
            if _process_single_match(m, state, today_str, now_ts):
                state_changed = True
        except Exception as e:
            print(f"[Match Error] {m.get('t1')} vs {m.get('t2')}: {e}")

    if state_changed:
        save_state(state)
        print("[State Saved] Updated state.json ledger.")


if __name__ == "__main__":
    run()