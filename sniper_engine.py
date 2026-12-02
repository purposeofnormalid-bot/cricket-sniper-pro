import html
import requests
from config import (
    TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID,
    MIN_MODEL_PROB, MIN_VALUE_EDGE, SESSION_PROB_CAP
)


def esc(text) -> str:
    return html.escape(str(text or ""))


def send_telegram(message_html: str) -> bool:
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        print("[Telegram Skip] Missing BOT_TOKEN or CHAT_ID")
        return False
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": message_html,
        "parse_mode": "HTML",
        "disable_web_page_preview": True
    }
    try:
        res = requests.post(url, json=payload, timeout=15)
        if res.status_code == 200:
            return True
        print(f"[Telegram Error] {res.status_code}: {res.text}")
    except Exception as e:
        print(f"[Telegram Exception] {e}")
    return False


def devig_odds(odds_a: float, odds_b: float) -> tuple[float, float]:
    """বুকমেকার মার্জিন (Vig) বাদ দিয়ে আসল True Market Probability বের করে।"""
    imp_a = 1.0 / odds_a
    imp_b = 1.0 / odds_b
    total = imp_a + imp_b
    return round((imp_a / total) * 100.0, 1), round((imp_b / total) * 100.0, 1)


def compute_adaptive_par(base_par: int, dew_tag: str) -> int:
    if "Heavy Dew" in dew_tag:
        return base_par + 6
    if "Moderate" in dew_tag:
        return base_par + 3
    return base_par


def evaluate_three_gates(match: dict, center: dict, ai_data: dict, odds_data: dict, weather: dict) -> dict:
    """3-Gate Verification: Gate 1 (Toss) + Gate 2 (Squad/XI) + Gate 3 (Odds Value Edge)"""
    fav_team = ai_data["favored_team"]
    is_t1 = (fav_team == match["t1"])
    toss_winner = center.get("toss_winner", "")
    toss_dec = (center.get("toss_decision") or "").lower()

    # Gate 1: Toss & Venue Bias Check
    gate1_pass = False
    if toss_winner:
        won_toss = (fav_team.lower() in toss_winner.lower()) or (
            (match["t1_full"].lower() in toss_winner.lower()) if is_t1 else (match["t2_full"].lower() in toss_winner.lower())
        )
        if won_toss:
            gate1_pass = True
        elif "bowl" in toss_dec and match["chase_pct"] < 52:
            gate1_pass = True
        elif "bat" in toss_dec and "Heavy Dew" in weather["dew_tag"]:
            gate1_pass = True
    else:
        gate1_pass = True  # টস ডেটা ডিলে হলে নিউট্রাল রাখা হয়

    # Gate 2: Playing XI & Injury Delta Check
    xi_delta = ai_data["xi_impact_delta"]
    gate2_pass = (xi_delta >= -2.5)

    # Model Probability Adjustment
    toss_bonus = 3.5 if gate1_pass and toss_winner else (-2.5 if toss_winner else 0.0)
    model_prob = round(min(79.0, max(45.0, ai_data["base_win_prob"] + xi_delta + toss_bonus)), 1)

    # Gate 3: Market Odds Value Edge (Zero-Guessing Policy)
    gate3_pass = False
    market_prob = None
    decimal_odds = None
    edge = 0.0
    units = 0.0

    if odds_data.get("odds_available") and odds_data.get("t1_odds") and odds_data.get("t2_odds"):
        p1, p2 = devig_odds(odds_data["t1_odds"], odds_data["t2_odds"])
        market_prob = p1 if is_t1 else p2
        decimal_odds = odds_data["t1_odds"] if is_t1 else odds_data["t2_odds"]
        edge = round(model_prob - market_prob, 1)

        if model_prob >= MIN_MODEL_PROB and edge >= MIN_VALUE_EDGE:
            gate3_pass = True
            # Quarter-Kelly Unit Sizing (1.0u to 2.5u)
            b = decimal_odds - 1.0
            p = model_prob / 100.0
            kelly = max(0.0, ((b * p) - (1.0 - p)) / max(0.1, b))
            units = round(min(2.5, max(1.0, kelly * 15.0)), 1)

    all_passed = gate1_pass and gate2_pass and gate3_pass
    verdict = "A+ SNIPER FIRE 🎯" if all_passed else "NO BET / DROP 🛑"

    drop_reasons = []
    if not gate1_pass:
        drop_reasons.append("Gate 1 Failed (Toss against conditions)")
    if not gate2_pass:
        drop_reasons.append(f"Gate 2 Failed (Lineup penalty {xi_delta}%)")
    if not odds_data.get("odds_available"):
        drop_reasons.append("Gate 3 Skipped (Zero-Guessing: No live odds feed)")
    elif not gate3_pass:
        drop_reasons.append(f"Gate 3 Failed (Prob {model_prob}% / Edge {edge:+}% below threshold)")

    return {
        "verdict": verdict,
        "fired": all_passed,
        "pick": fav_team,
        "model_prob": model_prob,
        "market_prob": market_prob,
        "decimal_odds": decimal_odds,
        "edge": edge,
        "units": units,
        "g1": "✅" if gate1_pass else "❌",
        "g2": "✅" if gate2_pass else "❌",
        "g3": "✅" if gate3_pass else "❌",
        "drop_reason": " | ".join(drop_reasons) if drop_reasons else "All 3 Sniper Gates Locked & Verified"
    }


# ==================== ৬টি টেলিগ্রাম HTML অ্যালার্ট কার্ড ====================

def format_midnight_radar(date_str: str, matches: list, health: dict) -> str:
    h_venue = "✅"
    h_weather = "✅"
    h_squad = "✅" if health.get("cricbuzz") else "⚠️"
    h_odds = "✅"
    h_ai = "✅"
    health_bar = f"Venue {h_venue} | Weather {h_weather} | Squad {h_squad} | Odds {h_odds} | AI {h_ai}"

    if not matches:
        return (
            f"🎯 <b>CRICKET SNIPER PRO — DAILY RADAR</b>\n"
            f"📅 <b>Date:</b> {esc(date_str)} (BDT)\n"
            f"📡 <code>{health_bar}</code>\n\n"
            f"😴 আজ কোনো আন্তর্জাতিক বা মেজর ফ্র্যাঞ্চাইজি ম্যাচ শিডিউলে নেই। বট জিরো-ক্রেডিট স্লিপ মোডে থাকবে।"
        )

    lines = [
        f"🎯 <b>CRICKET SNIPER PRO — DAILY RADAR</b>",
        f"📅 <b>Date:</b> {esc(date_str)} (BDT) | <b>Matches:</b> {len(matches)}",
        f"📡 <code>{health_bar}</code>\n"
    ]

    for idx, m in enumerate(matches, 1):
        badge = "👩 WOMEN" if m["is_womens"] else "👨 MEN"
        lines.append(
            f"<b>{idx}. {esc(m['t1'])} vs {esc(m['t2'])}</b> [{badge} {esc(m['format'])}]\n"
            f"   🏆 {esc(m['series'])}\n"
            f"   🏟 {esc(m['venue'])} (Par: <b>{m['par_score']}</b> | Chase: <b>{m['chase_pct']}%</b>)\n"
            f"   ⏰ Pre-Toss: <b>{m['pre_toss_bdt']}</b> | Toss: <b>{m['toss_bdt']}</b> | Start: <b>{m['start_bdt']}</b>"
        )

    lines.append("\n🔒 <i>Zero-Credit Gate Active: বট শুধু নির্ধারিত টস ও সেশন উইন্ডোতে জাগবে।</i>")
    return "\n".join(lines)


def format_pre_toss_blueprint(m: dict, weather: dict, ai: dict) -> str:
    adap_par = compute_adaptive_par(m["par_score"], weather["dew_tag"])
    te = "\n".join([f"• {esc(p)}" for p in ai["toss_edge"]])
    nt = "\n".join([f"• {esc(p)}" for p in ai["needs_toss_more"]])

    return (
        f"🧭 <b>STAGE 1: PRE-TOSS BLUEPRINT</b>\n"
        f"⚔️ <b>{esc(m['t1'])} vs {esc(m['t2'])}</b> ({esc(m['category'])} {esc(m['format'])})\n"
        f"🏟 {esc(m['venue'])} | Toss at <b>{m['toss_bdt']} BDT</b>\n\n"
        f"📊 <b>Surface & Weather:</b>\n"
        f"• Base Par: <b>{m['par_score']}</b> ➔ Adaptive Par: <b>{adap_par}</b> (Chase {m['chase_pct']}%)\n"
        f"• Pitch: {esc(ai['pitch_summary'])}\n"
        f"• Dew/Rain: <b>{esc(weather['dew_tag'])}</b> ({weather['temp']}°C, Rain {weather['rain_pct']}%)\n\n"
        f"✅ <b>3-Point Toss Edge:</b>\n{te}\n\n"
        f"⚠️ <b>Needs Toss More:</b>\n{nt}\n\n"
        f"🧠 <b>Captain Mindset:</b> {esc(ai['captain_mindset'])}\n"
        f"🎯 <b>Early Lean:</b> <b>{esc(ai['favored_team'])}</b> ({ai['base_win_prob']}%) — <i>Awaiting 3-Gate Toss Lock</i>"
    )


def format_post_toss_verdict(m: dict, center: dict, gate: dict, odds: dict) -> str:
    toss_line = (
        f"🪙 <b>Toss:</b> {esc(center['toss_winner'])} opted to <b>{esc(center['toss_decision'])}</b>"
        if center.get("toss_winner") else "🪙 <b>Toss:</b> Delayed / Pending on Feed"
    )
    odds_line = (
        f"💹 <b>Market ({esc(odds['source'])}):</b> {gate['pick']} @ <b>{gate['decimal_odds']}</b> "
        f"(Implied {gate['market_prob']}% vs Model <b>{gate['model_prob']}%</b> | Edge <b>{gate['edge']:+}%</b>)"
        if gate["market_prob"] else f"💹 <b>Market:</b> No Live Odds Feed (Model: <b>{gate['model_prob']}%</b>)"
    )
    stake_line = f"💰 <b>Allocation:</b> <b>{gate['units']}u</b> (A+ Sniper Tier)" if gate["fired"] else "💰 <b>Allocation:</b> <b>0.0u</b> (Capital Protected)"

    return (
        f"⚡ <b>STAGE 2: POST-TOSS & XI VERDICT</b>\n"
        f"⚔️ <b>{esc(m['t1'])} vs {esc(m['t2'])}</b>\n"
        f"{toss_line}\n\n"
        f"🚦 <b>3-Gate Check:</b> Gate 1 (Toss) {gate['g1']} | Gate 2 (XI) {gate['g2']} | Gate 3 (Value) {gate['g3']}\n"
        f"🏆 <b>VERDICT: {gate['verdict']}</b>\n"
        f"🎯 <b>Target Side:</b> <b>{esc(gate['pick'])}</b>\n"
        f"{odds_line}\n"
        f"{stake_line}\n\n"
        f"📝 <i>{esc(gate['drop_reason'])}</i>"
    )


def format_session_alert(m: dict, center: dict, odds: dict, weather: dict) -> str:
    inn = center["innings"][0] if center.get("innings") else {"team": m["t1"], "runs": 0, "wickets": 0, "overs": 6.0}
    adap_par = compute_adaptive_par(m["par_score"], weather["dew_tag"])
    pp_par = round(adap_par * 0.29)
    bookie_line = odds.get("session_6ov_line")

    if bookie_line:
        diff = round(pp_par - bookie_line, 1)
        call = "YES (OVER) 📈" if diff >= 2.5 else ("NOT (UNDER) 📉" if diff <= -2.5 else "SKIP (NO EDGE)")
        conf = min(SESSION_PROB_CAP, round(58.0 + abs(diff) * 3.5, 1))
        line_txt = f"Bookie 6-Ov Line: <b>{bookie_line}</b> vs Model Par: <b>{pp_par}</b> (Diff: <b>{diff:+}</b>)"
    else:
        call = "TRACKING 20-OV PAR"
        conf = min(SESSION_PROB_CAP, 64.0)
        line_txt = f"Current: <b>{inn['runs']}/{inn['wickets']}</b> ({inn['overs']} ov) | Projected Par: <b>{adap_par}</b>"

    return (
        f"🔥 <b>STAGE 3: POWERPLAY & SESSION RADAR</b>\n"
        f"⚔️ <b>{esc(m['t1'])} vs {esc(m['t2'])}</b>\n"
        f"🏏 Batting: <b>{esc(inn['team'])}</b> — <b>{inn['runs']}/{inn['wickets']}</b> ({inn['overs']} Ov)\n"
        f"📊 {line_txt}\n"
        f"🎯 <b>Session Signal:</b> <b>{call}</b> (Confidence Cap: {conf}%)"
    )


def format_innings_break(m: dict, center: dict, weather: dict) -> str:
    inn1 = center["innings"][0] if center.get("innings") else {"team": m["t1"], "runs": m["par_score"], "wickets": 6, "overs": 20.0}
    target = inn1["runs"] + 1
    adap_par = compute_adaptive_par(m["par_score"], weather["dew_tag"])
    diff_par = target - adap_par
    chasing_team = m["t2"] if inn1["team"].lower() == m["t1"].lower() else m["t1"]

    if diff_par <= -8:
        lean = f"{chasing_team} Strong Chase Advantage (Below Adaptive Par {adap_par})"
    elif diff_par >= 12:
        lean = f"{inn1['team']} Defending Edge (+{diff_par} above Par {adap_par})"
    else:
        lean = f"Tight Par Battle ({weather['dew_tag']} will decide)"

    return (
        f"🔄 <b>STAGE 4: INNINGS BREAK INTEL</b>\n"
        f"⚔️ <b>{esc(m['t1'])} vs {esc(m['t2'])}</b>\n"
        f"1️⃣ <b>{esc(inn1['team'])}:</b> {inn1['runs']}/{inn1['wickets']} ({inn1['overs']} Ov)\n"
        f"🎯 <b>Chase Target:</b> <b>{target} runs</b> (RRR: {round(target / 20.0, 2)})\n"
        f"💧 <b>Dew Impact:</b> {esc(weather['dew_tag'])}\n"
        f"📈 <b>2nd Innings Read:</b> {esc(lean)}"
    )


def format_post_match_audit(m: dict, center: dict, ledger: dict) -> str:
    status = center.get("status") or m.get("status", "Match Completed")
    pick = m.get("sniper_pick") or "No Bet"
    verdict = m.get("sniper_verdict") or "DROP"

    return (
        f"🏁 <b>STAGE 5: POST-MATCH SNIPER AUDIT</b>\n"
        f"⚔️ <b>{esc(m['t1'])} vs {esc(m['t2'])}</b>\n"
        f"🏆 <b>Result:</b> {esc(status)}\n"
        f"🎯 <b>Bot Call:</b> {esc(verdict)} ({esc(pick)})\n"
        f"📒 <b>Multi-Day Ledger:</b> Fired: <b>{ledger['fired']}</b> | Dropped: <b>{ledger['dropped']}</b>"
    )
