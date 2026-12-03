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
    """বুকমেকার মার্জিন (Vig) বাদ দিয়ে আসল True Market Probability বের করে।"""
    imp_a = 1.0 / odds_a
    imp_b = 1.0 / odds_b
    total = imp_a + imp_b
    return round((imp_a / total) * 100.0, 1), round((imp_b / total) * 100.0, 1)


def compute_min_target_odds(model_prob: float) -> float:
    """মডেলের উইন চান্স থেকে +MIN_VALUE_EDGE ধরে ম্যানুয়াল বেটের জন্য ন্যূনতম টার্গেট অডস হিসাব করে।"""
    eff_market_prob = max(15.0, model_prob - MIN_VALUE_EDGE)
    return round(100.0 / eff_market_prob, 2)


def compute_adaptive_par(base_par: int, dew_tag: str) -> int:
    if "High" in dew_tag:
        return base_par + 6
    if "Moderate" in dew_tag:
        return base_par + 3
    return base_par


def compute_dls_projection(runs: int, wickets: int, overs: float, adap_par: int) -> tuple[int, int, int]:
    """DLS Wicket Weight দিয়ে ২০ ওভারের রিভাইজড প্রজেকশন (Low, Mid, High) বের করে।"""
    whole_ov = int(overs)
    balls = (whole_ov * 6) + round((overs - whole_ov) * 10)
    ov_dec = max(1.0, balls / 6.0)
    crr = runs / ov_dec
    rem_ov = max(0.0, 20.0 - ov_dec)

    wicket_weight = max(0.35, 1.0 - (wickets * 0.085))
    proj_mid = round(
        runs + (crr * rem_ov * wicket_weight * 0.55) + (adap_par * (rem_ov / 20.0) * wicket_weight * 0.45)
    )
    return max(runs, proj_mid - 4), proj_mid, proj_mid + 4


def evaluate_three_gates(match: dict, center: dict, ai_data: dict, odds_data: dict, weather: dict) -> dict:
    """3-Gate Verification + Manual Odds Check Mode যখন Gate 1 ও 2 পাস করে কিন্তু Odds ফিড থাকে না।"""
    fav_team = ai_data["favored_team"]
    is_t1 = (fav_team == match["t1"])
    toss_winner = center.get("toss_winner", "")
    toss_dec = (center.get("toss_decision") or "").lower()

    gate1_pass = False
    g1_note = "টস ডেটা এখনো ফিডে আপডেট হয়নি।"
    if toss_winner:
        won_toss = (fav_team.lower() in toss_winner.lower()) or (
            (match["t1_full"].lower() in toss_winner.lower()) if is_t1 else (match["t2_full"].lower() in toss_winner.lower())
        )
        if won_toss:
            gate1_pass = True
            g1_note = f"{toss_winner} টস জিতে সঠিক সিদ্ধান্ত ({toss_dec.upper()}) নিয়েছে।"
        elif "bat" in toss_dec and "High" in weather["dew_tag"]:
            gate1_pass = True
            g1_note = f"High Dew-এর রাতে {toss_winner} ভুল করে Bat First নিয়েছে (Stubborn Trap)।"
        elif "bat" in toss_dec and match["chase_pct"] >= 55:
            gate1_pass = True
            g1_note = f"চেজিং-ফ্রেন্ডলি মাঠে ({match['chase_pct']}%) {toss_winner} আগে ব্যাটিং নেওয়ায় {fav_team} চেজিং এজ পেয়েছে।"
        else:
            gate1_pass = False
            g1_note = f"{toss_winner} টস জিতে {toss_dec.upper()} নেওয়ায় ম্যাচ ব্যালেন্সড হয়ে গেছে।"
    else:
        gate1_pass = False

    xi_delta = ai_data["xi_impact_delta"]
    gate2_pass = (xi_delta >= -2.5)
    g2_note = "মূল প্লেয়াররা সবাই খেলছে, কোনো ইনজুরি শক নেই।" if gate2_pass else f"মূল একাদশে বড় ঘাটতি ({xi_delta:+}%)।"

    toss_bonus = 4.0 if gate1_pass else -4.0
    fav_prob = round(min(78.0, max(46.0, ai_data["base_win_prob"] + xi_delta + toss_bonus)), 1)
    t1_model = fav_prob if is_t1 else round(100.0 - fav_prob, 1)
    t2_model = round(100.0 - t1_model, 1)

    min_target_odds = compute_min_target_odds(fav_prob)
    gate3_pass = False
    manual_check = False
    market_prob = None
    decimal_odds = None
    edge = 0.0
    units = 0.0

    if odds_data.get("odds_available") and odds_data.get("t1_odds") and odds_data.get("t2_odds"):
        p1, p2 = devig_odds(odds_data["t1_odds"], odds_data["t2_odds"])
        market_prob = p1 if is_t1 else p2
        decimal_odds = odds_data["t1_odds"] if is_t1 else odds_data["t2_odds"]
        edge = round(fav_prob - market_prob, 1)

        if fav_prob >= MIN_MODEL_PROB and edge >= MIN_VALUE_EDGE:
            gate3_pass = True
            b = decimal_odds - 1.0
            p = fav_prob / 100.0
            kelly = max(0.0, ((b * p) - (1.0 - p)) / max(0.1, b))
            units = round(min(2.5, max(1.0, kelly * 15.0)), 1)
            g3_note = f"Model (<code>{fav_prob}%</code>) মার্কেট অডসের (<code>{market_prob}% @ {decimal_odds}</code>) চেয়ে <code>{edge:+}%</code> এগিয়ে।"
        else:
            g3_note = f"ম্যাচ ক্লোজ বা ভ্যালু এজ কম (Model <code>{fav_prob}%</code> vs Market <code>{market_prob}%</code>; ন্যূনতম দরকার <code>{min_target_odds}+</code>)।"
    else:
        if gate1_pass and gate2_pass and fav_prob >= MIN_MODEL_PROB:
            manual_check = True
            g3_note = f"API-তে লাইভ অডস নেই—ম্যানুয়াল চেক মোড চালু (ন্যূনতম টার্গেট অডস <code>{min_target_odds}+</code>)।"
        else:
            g3_note = "লাইভ অডস ফিড না থাকায় জিরো-গেসিং নিয়মে স্কিপ।"

    all_passed = gate1_pass and gate2_pass and gate3_pass

    # যে গেটটি আসলেই ফেইল করেছে, ঠিক তার সঠিক কারণ দেখানো
    if all_passed:
        why_txt = f"৩টি গেটই পাস করেছে—{g1_note}"
    elif manual_check:
        why_txt = f"Gate 1 ও Gate 2 দুটোই পাস করেছে ({fav_team} {fav_prob}%), কিন্তু API-তে লাইভ অডস না থাকায় ম্যানুয়াল চেক দেওয়া হলো।"
    elif not gate1_pass:
        why_txt = f"Gate 1 (Toss Trigger) মেলেনি—{g1_note} এখন কোনো বেট নেই, সরাসরি 1st Innings Break-এ স্কোর দেখে নতুন কল আসবে।"
    elif not gate2_pass:
        why_txt = f"Gate 2 (Playing XI Shock) ফেইল—{g2_note} মূলধন বাঁচাতে টস বেট স্কিপ করা হলো।"
    else:
        why_txt = f"Gate 3 (Odds Value) ফেইল—মার্কেট অডসে পর্যাপ্ত ভ্যালু এজ (+{MIN_VALUE_EDGE}%) নেই বা মডেল প্রোবাবিলিটি {MIN_MODEL_PROB}%-এর নিচে।"

    return {
        "fired": all_passed,
        "manual_check": manual_check,
        "min_target_odds": min_target_odds,
        "pick": fav_team,
        "fav_prob": fav_prob,
        "t1_model": t1_model,
        "t2_model": t2_model,
        "market_prob": market_prob,
        "decimal_odds": decimal_odds,
        "edge": edge,
        "units": units,
        "g1": gate1_pass,
        "g2": gate2_pass,
        "g3": gate3_pass,
        "g1_note": g1_note,
        "g2_note": g2_note,
        "g3_note": g3_note,
        "why": why_txt,
        "risk": ai_data.get("key_risk", "পাওয়ারপ্লেতে দ্রুত উইকেট হারানো।")
    }


def _format_numbered_points(items: list) -> str:
    out = []
    for i, raw in enumerate(items, 1):
        if ":" in raw:
            head, body = raw.split(":", 1)
            out.append(f"<code>{i}.</code> <b><u>{esc(head.strip())}:</u></b> {esc(body.strip())}")
        else:
            out.append(f"<code>{i}.</code> {esc(raw)}")
    return "\n".join(out)


# ==================== ৭টি প্রিমিয়াম টেলিগ্রাম HTML অ্যালার্ট কার্ড ====================

def format_midnight_radar(date_str: str, matches: list, health: dict) -> str:
    h_squad = "✅" if health.get("cricbuzz") else "⚠️"
    health_bar = f"Venue ✅ | Weather ✅ | Squad {h_squad} | Odds ✅ | AI ✅"

    if not matches:
        return (
            f"📅 <b><u>DAILY CRICKET SCHEDULE</u> • <code>{esc(date_str)}</code></b>\n"
            f"Tier-1 Matches: <code>0</code> | Health: {health_bar}\n\n"
            f"😴 <i>আজ কোনো ইন্টারন্যাশনাল সিরিজ বা মেজর ফ্র্যাঞ্চাইজি ম্যাচ নেই।</i>\n\n"
            f"<blockquote>🔒 <i>Zero-Credit Gate Active: অফ-আওয়ারে <code>0</code> ক্রেডিট খরচ হবে।</i></blockquote>"
        )

    lines = [
        f"📅 <b><u>DAILY CRICKET SCHEDULE</u> • <code>{esc(date_str)}</code></b>",
        f"Tier-1 Matches: <code>{len(matches)}</code> | Health: {health_bar}\n"
    ]

    for idx, m in enumerate(matches, 1):
        badge_state = m.get("live_badge", "UPCOMING")
        if badge_state == "LIVE":
            status_pill = "<b><u>🔴 LIVE</u></b>"
        elif badge_state == "COMPLETED":
            status_pill = "<code>✅ COMPLETED</code>"
        else:
            status_pill = "<code>⏳ UPCOMING</code>"

        lines.append(
            f"<b>{idx}. {esc(m['t1_full'])} vs {esc(m['t2_full'])}</b> {status_pill}\n"
            f"🏆 <i>{esc(m['series'])}</i> <code>({esc(m['format'])} • {esc(m['category'])})</code>\n"
            f"🏟️ <i>{esc(m['venue'])}</i>\n"
            f"⏰ Pre-Toss: <code>{m['pre_toss_bdt']}</code> | Toss: <code>{m['toss_bdt']}</code> | Match: <code>{m['start_bdt']} BDT</code>\n"
        )

    lines.append("<blockquote>🔒 <i>Zero-Credit Gate Active: অফ-আওয়ারে <code>0</code> ক্রেডিট খরচ হবে; শুধু নির্ধারিত ম্যাচ উইন্ডোতে বট জাগবে।</i></blockquote>")
    return "\n".join(lines)


def format_pre_toss_blueprint(m: dict, weather: dict, ai: dict) -> str:
    cat_tag = "FRANCHISE" if any(k in m["series"].lower() for k in ["league", "ipl", "wpl", "bbl", "wbbl", "bpl", "psl", "cpl", "sa20", "ilt20", "hundred", "mlc", "lpl", "smash"]) else m["category"].upper()
    te_block = _format_numbered_points(ai["toss_edge"])
    nt_block = _format_numbered_points(ai["needs_toss_more"])
    h_ai = "✅" if ai.get("ai_ok") else "⚠️"

    return (
        f"🪙 <b><u>PRE-TOSS GAMEPLAN</u> • <code>{esc(m['format'])}</code> ({cat_tag})</b>\n"
        f"<b>{esc(m['t1_full'])} vs {esc(m['t2_full'])}</b>\n"
        f"🏟️ <i>{esc(m['venue'])}</i> • Toss: <code>{m['toss_bdt']} BDT</code>\n"
        f"💧 <i>Rain <code>{weather['rain_pct']}%</code> • Dew Spread <code>{weather['dew_spread']}°C</code> ({esc(weather['dew_tag'])}) • {esc(ai['pitch_type'])}</i>\n\n"
        f"🎯 <b><u>TOSS EDGE &amp; MARKET FLOW: {esc(ai['toss_edge_team'])}</u></b>\n"
        f"{te_block}\n\n"
        f"⚖️ <b><u>NEEDS TOSS MORE: {esc(ai['needs_toss_team'])}</u> (<code>Toss-Dependency: HIGH</code>)</b>\n"
        f"{nt_block}\n\n"
        f"<blockquote>⚡ <b><u>3-GATE SNIPER TRIGGER</u> (টসের পর স্নাইপারের শর্ত)</b>\n"
        f"• <b>FIRE:</b> <i>{esc(ai['trigger_fire'])}</i>\n"
        f"• <b>DROP:</b> <i>{esc(ai['trigger_drop'])}</i></blockquote>\n\n"
        f"Health: Venue ✅ | Weather ✅ | Odds Flow ✅ | AI {h_ai}"
    )


def format_post_toss_verdict(m: dict, center: dict, gate: dict, odds: dict, ai: dict, weather: dict) -> str:
    toss_str = (
        f"{esc(center['toss_winner'])} won &amp; chose to <b><u>{esc(center['toss_decision']).upper()}</u></b>"
        if center.get("toss_winner") else "Toss Delayed / Pending on Feed"
    )
    odds_str = (
        f"{esc(m['t1'])} <code>{odds['t1_odds']}</code> vs {esc(m['t2'])} <code>{odds['t2_odds']}</code>"
        if odds.get("odds_available") else "Feed Pending (Manual Check Ready)"
    )
    adap_par = compute_adaptive_par(m["par_score"], weather["dew_tag"])
    pp_mid = round(adap_par * 0.29)
    ov10_mid = round(adap_par * 0.48)

    g1_tag = "✅ <b>PASSED</b>" if gate["g1"] else "❌ <b>MISSED</b>"
    g2_tag = "✅ <b>PASSED</b>" if gate["g2"] else "❌ <b>FAILED</b>"
    if gate["g3"]:
        g3_tag = "✅ <b>PASSED</b>"
    elif gate["manual_check"]:
        g3_tag = "🟡 <b>MANUAL CHECK</b>"
    else:
        g3_tag = "❌ <b>FAILED</b>"

    if gate["fired"]:
        call_box = (
            f"<blockquote>🎯 <b><u>A+ SNIPER FIRED: {esc(gate['pick']).upper()} WIN @ {gate['decimal_odds']}</u> (<code>{gate['fav_prob']}%</code> | <code>{gate['units']}u</code>)</b>\n"
            f"• <b>Why:</b> <i>{esc(gate['why'])}</i>\n"
            f"• <b>Risk:</b> <i>{esc(gate['risk'])}</i></blockquote>"
        )
        sess_20 = f"Expected <code>{adap_par - 12}–{adap_par - 6}</code> ➔ ✅ <b>BET: UNDER</b> <code>{adap_par - 1.5}</code> (<code>71%</code>)"
    elif gate["manual_check"]:
        call_box = (
            f"<blockquote>🟡 <b><u>MANUAL ODDS CHECK (GATE 1 &amp; 2 PASSED)</u></b>\n"
            f"• <b>App-এ চেক কর:</b> যদি <b><u>{esc(gate['pick']).upper()} WIN @ {gate['min_target_odds']}+</u></b> থাকে ➔ ✅ <b>FIRE (<code>1.0u</code>)</b>\n"
            f"• <b>এর নিচে থাকলে:</b> ⛔ <b>SKIP</b> <i>(ভ্যালু এজ <code>+{MIN_VALUE_EDGE}%</code>-এর কম)</i>\n"
            f"• <b>Model Prob:</b> <code>{gate['fav_prob']}%</code> | <b>Risk:</b> <i>{esc(gate['risk'])}</i></blockquote>"
        )
        sess_20 = f"Expected <code>{adap_par - 5}–{adap_par + 2}</code> ➔ ⛔ <b>SKIP</b> <i>(Close)</i>"
    else:
        call_box = (
            f"<blockquote>⛔ <b><u>A+ SNIPER DROPPED</u> (NO FAKE CALL • <code>0.0u</code>)</b>\n"
            f"• <b>Reason:</b> <i>{esc(gate['why'])}</i></blockquote>"
        )
        sess_20 = f"Expected <code>{adap_par - 3}–{adap_par + 3}</code> ➔ ⛔ <b>SKIP</b> <i>(Close)</i>"

    h_odds = "✅" if odds.get("odds_available") else "🟡"
    h_squad = "✅" if center.get("squad_ready") else "⚠️"
    h_ai = "✅" if ai.get("ai_ok") else "⚠️"

    return (
        f"🪙 <b><u>CONFIRMED TOSS • 3-GATE CHECK</u></b>\n"
        f"<b>{esc(m['t1_full'])} vs {esc(m['t2_full'])}</b> <code>({esc(m['format'])})</code>\n\n"
        f"📢 <b>Toss:</b> {toss_str}\n"
        f"👥 <b>Squad Audit:</b> <i>{esc(ai['squad_audit'])}</i>\n"
        f"📊 <b>Odds:</b> {odds_str} | Model: <code>{gate['t1_model']}%</code> vs <code>{gate['t2_model']}%</code>\n\n"
        f"<b><u>3-GATE VERIFICATION</u></b>\n"
        f"• <b>Gate 1 (Toss Trigger):</b> {g1_tag} — <i>{esc(gate['g1_note'])}</i>\n"
        f"• <b>Gate 2 (Playing XI Shock):</b> {g2_tag} — <i>{esc(gate['g2_note'])}</i>\n"
        f"• <b>Gate 3 (Odds Value):</b> {g3_tag} — {gate['g3_note']}\n\n"
        f"<b><u>1ST INNINGS SESSIONS</u></b>\n"
        f"• <b>6-Over PP:</b> Expected <code>{pp_mid - 2}–{pp_mid + 2}</code> ➔ ⛔ <b>SKIP</b> <i>(Close)</i>\n"
        f"• <b>10-Over:</b> Expected <code>{ov10_mid - 3}–{ov10_mid + 2}</code> ➔ ⛔ <b>SKIP</b> <i>(Close)</i>\n"
        f"• <b>20-Over Total:</b> {sess_20}\n\n"
        f"{call_box}\n\n"
        f"Health: Venue ✅ | Weather ✅ | Squad {h_squad} | Odds {h_odds} | AI {h_ai}"
    )


def format_session_alert(m: dict, inn1: dict, weather: dict) -> str:
    adap_par = compute_adaptive_par(m["par_score"], weather["dew_tag"])
    low_p, mid_p, high_p = compute_dls_projection(inn1["runs"], inn1["wickets"], inn1["overs"], adap_par)
    whole_ov = int(inn1["overs"])
    balls = (whole_ov * 6) + round((inn1["overs"] - whole_ov) * 10)
    crr = round(inn1["runs"] / max(1.0, balls / 6.0), 2)

    gap = adap_par - mid_p
    if gap >= 8:
        conf = min(SESSION_PROB_CAP, round(63.0 + (gap * 0.7), 1))
        call_txt = f"✅ <b><u>BET: UNDER {adap_par - 1.5}</u></b> (<code>{conf}%</code>)"
    elif gap <= -8:
        conf = min(SESSION_PROB_CAP, round(63.0 + (abs(gap) * 0.7), 1))
        call_txt = f"✅ <b><u>BET: OVER {adap_par + 1.5}</u></b> (<code>{conf}%</code>)"
    else:
        call_txt = "⛔ <b>SKIP</b> <i>(Close to Par)</i>"

    bat_team = inn1["team"]
    if m.get("sniper_fired") and m.get("sniper_pick"):
        pick = m["sniper_pick"]
        pick_is_batting = (pick.lower() in bat_team.lower()) or (bat_team.lower() in pick.lower())
        on_track = (mid_p >= adap_par - 3) if pick_is_batting else (mid_p <= adap_par + 3)
        if on_track:
            status_box = (
                f"<blockquote>📈 <b><u>Sniper Status: ON TRACK ✅</u></b> — <i>{esc(bat_team)} <code>{inn1['wickets']}</code> উইকেট হারানোয় প্রজেক্টেড স্কোর (<code>{mid_p}</code>) ভেন্যু পার (<code>{adap_par}</code>)-এর সাথে সামঞ্জস্যপূর্ণ। <b>{esc(pick)}</b> শক্ত অবস্থানে আছে।</i></blockquote>"
            )
        else:
            status_box = (
                f"<blockquote>⚠️ <b><u>Sniper Status: BEHIND PAR ⚠️</u></b> — <i>প্রজেক্টেড স্কোর (<code>{mid_p}</code>) প্রত্যাশার চেয়ে ভিন্ন পথে যাচ্ছে; <b>{esc(pick)}</b>-এর ওপর চাপ বাড়ছে।</i></blockquote>"
            )
    else:
        status_box = (
            f"<blockquote>👀 <b><u>Sniper Status: WATCHING FOR BREAK SNIPER</u></b> — <i>প্রজেক্টেড স্কোর (<code>{mid_p}</code> vs Par <code>{adap_par}</code>) দেখে 1st Innings Break-এ সেকেন্ড চান্স ও ম্যানুয়াল অডস চেক করা হবে।</i></blockquote>"
        )

    return (
        f"⚡ <b><u>1ST INNINGS POWERPLAY REVIEW</u> (<code>{inn1['overs']} OV</code>)</b>\n"
        f"🏏 <b>{esc(bat_team)}:</b> <code>{inn1['runs']}/{inn1['wickets']}</code> <code>(CRR {crr})</code>\n\n"
        f"<b><u>REVISED 1ST INNINGS (20 OV)</u></b>\n"
        f"• <b>Final Total:</b> Expected <code>{low_p}–{high_p}</code> ➔ {call_txt}\n\n"
        f"{status_box}"
    )


def format_innings_break(m: dict, inn1: dict, odds: dict, weather: dict) -> tuple[str, dict]:
    actual_runs = inn1["runs"]
    target = actual_runs + 1
    rrr = round(target / 20.0, 2)

    adap_venue_par = compute_adaptive_par(m["par_score"], weather["dew_tag"])
    blended_par = round((0.45 * actual_runs) + (0.55 * adap_venue_par))

    bat1_short = inn1["team"].lower()
    if bat1_short in m["t1"].lower() or m["t1"].lower() in bat1_short:
        defending_team, chasing_team = m["t1"], m["t2"]
    else:
        defending_team, chasing_team = m["t2"], m["t1"]

    par_gap = blended_par - target
    dew_boost = 4.5 if "High" in weather["dew_tag"] else (2.0 if "Moderate" in weather["dew_tag"] else 0.0)
    chase_prob = round(min(79.0, max(21.0, 50.0 + (par_gap * 1.45) + dew_boost)), 1)
    defend_prob = round(100.0 - chase_prob, 1)

    if chase_prob >= defend_prob:
        break_pick, break_prob = chasing_team, chase_prob
        reason_txt = f"টার্গেট (<code>{target}</code>) Adaptive Par (<code>{blended_par}</code>)-এর চেয়ে <code>{max(0, blended_par - target)}</code> রান কম, সাথে ২য় ইনিংসে {esc(weather['dew_tag'])}।"
        risk_txt = f"প্রথম ৩ ওভারেই {esc(chasing_team)}-এর টপ-অর্ডার ধসে যাওয়া।"
    else:
        break_pick, break_prob = defending_team, defend_prob
        reason_txt = f"বোর্ডে বিশাল টার্গেট (<code>{target}</code>) যা Adaptive Par (<code>{blended_par}</code>)-এর চেয়ে <code>{target - blended_par}</code> রান বেশি।"
        risk_txt = f"পাওয়ারপ্লেতে {esc(chasing_team)} উইকেট না হারিয়ে <code>65+</code> তুলে ফেলা।"

    pp2_mid = round(max(42, min(58, (target / 20.0) * 6.0)))
    ov10_2_mid = round(max(72, min(96, (target / 20.0) * 10.0)))
    ov10_call = f"✅ <b>BET: OVER</b> <code>{ov10_2_mid - 3.5}</code> (<code>70%</code>)" if target >= 165 else "⛔ <b>SKIP</b> <i>(Close)</i>"

    odds_str = (
        f"{esc(m['t1'])} <code>{odds['t1_odds']}</code> vs {esc(m['t2'])} <code>{odds['t2_odds']}</code>"
        if odds.get("odds_available") else "Feed Pending (Manual Check Ready)"
    )

    break_update = {"new_fire": False, "pick": break_pick, "prob": break_prob, "odds": None, "units": 0.0}
    min_break_odds = compute_min_target_odds(break_prob)

    if m.get("sniper_fired"):
        if m.get("sniper_pick") == break_pick:
            winner_line = f"✅ <b><u>CONFIRMED: {esc(break_pick)} WIN</u></b> (<code>{break_prob}%</code>)"
            box_html = (
                f"<blockquote>🎯 <b><u>A+ SNIPER LOCKED: {esc(break_pick).upper()} WIN</u> (<code>{break_prob}%</code>)</b>\n"
                f"• <b>Why:</b> <i>{reason_txt}</i>\n"
                f"• <b>Risk:</b> <i>{risk_txt}</i></blockquote>"
            )
        else:
            winner_line = f"⚠️ <b><u>HEDGE / RISK ALERT:</u></b> {esc(break_pick)} Ahead (<code>{break_prob}%</code>)"
            box_html = (
                f"<blockquote>⚠️ <b><u>SNIPER WARNING:</u></b> <i>১ম ইনিংসের স্কোরের পর সমীকরণ ঘুরে গেছে ({reason_txt})। নতুন এন্ট্রি এড়িয়ে চলো।</i></blockquote>"
            )
    else:
        pick_odds = (odds["t1_odds"] if break_pick == m["t1"] else odds["t2_odds"]) if odds.get("odds_available") else None
        if break_prob >= 64.0 and pick_odds and pick_odds >= min_break_odds:
            break_update.update({"new_fire": True, "odds": pick_odds, "units": 1.0})
            winner_line = f"✅ <b><u>BREAK SNIPER FIRED: {esc(break_pick)} WIN @ {pick_odds}</u></b> (<code>{break_prob}%</code>)"
            box_html = (
                f"<blockquote>🎯 <b><u>2ND-CHANCE BREAK SNIPER LOCKED: {esc(break_pick).upper()} WIN @ {pick_odds}</u> (<code>{break_prob}%</code> | <code>1.0u</code>)</b>\n"
                f"• <b>Why:</b> <i>১ম ইনিংসের স্কোরে বড় সুযোগ তৈরি হয়েছে—{reason_txt}</i>\n"
                f"• <b>Risk:</b> <i>{risk_txt}</i></blockquote>"
            )
        elif break_prob >= 64.0 and not odds.get("odds_available"):
            winner_line = f"🟡 <b><u>MANUAL BREAK CHECK: {esc(break_pick)}</u></b> (<code>{break_prob}%</code>)"
            box_html = (
                f"<blockquote>🟡 <b><u>2ND-CHANCE MANUAL ODDS CHECK</u></b>\n"
                f"• <b>App-এ চেক কর:</b> যদি <b><u>{esc(break_pick).upper()} WIN @ {min_break_odds}+</u></b> থাকে ➔ ✅ <b>FIRE (<code>1.0u</code>)</b>\n"
                f"• <b>এর নিচে থাকলে:</b> ⛔ <b>SKIP</b>\n"
                f"• <b>Why:</b> <i>{reason_txt}</i></blockquote>"
            )
        else:
            winner_line = f"⚖️ <b>LEAN: {esc(break_pick)}</b> (<code>{break_prob}%</code>) — <i>No New Bet</i>"
            box_html = (
                f"<blockquote>⛔ <b><u>NO BREAK BET</u> (<code>0.0u</code>):</b> <i>{reason_txt} তবে ভ্যালু এজ পর্যাপ্ত না থাকায় মূলধন সুরক্ষিত রাখা হলো।</i></blockquote>"
            )

    h_odds = "✅" if odds.get("odds_available") else "🟡"
    msg = (
        f"🌗 <b><u>1ST INNINGS BREAK • DIRECT CALL</u></b>\n"
        f"<b>{esc(defending_team)} <code>{actual_runs}/{inn1['wickets']}</code> (<code>{inn1['overs']} ov</code>)</b>\n"
        f"Target: <b><u>{esc(chasing_team)} need {target} in 20 ov</u></b> <code>(RRR {rrr})</code>\n\n"
        f"🏟️ <b>Pitch &amp; Dew:</b> Adaptive Par <code>{blended_par}</code> • <i>Dew Spread <code>{weather['dew_spread']}°C</code> ({esc(weather['dew_tag'])})</i>\n"
        f"📊 <b>Odds:</b> {odds_str}\n\n"
        f"<b><u>DIRECT CALLS (2nd Innings)</u></b>\n"
        f"• <b>Match Winner:</b> {winner_line}\n"
        f"• <b>6-Over PP:</b> Expected <code>{pp2_mid - 2}–{pp2_mid + 2}</code> ➔ ⛔ <b>SKIP</b> <i>(Close)</i>\n"
        f"• <b>10-Over:</b> Expected <code>{ov10_2_mid - 3}–{ov10_2_mid + 2}</code> ➔ {ov10_call}\n\n"
        f"{box_html}\n\n"
        f"Health: Weather ✅ | Squad ✅ | Odds {h_odds}"
    )
    return msg, break_update


def format_second_innings_chase(m: dict, inn1: dict, inn2: dict, weather: dict) -> str:
    """২য় ইনিংসের পাওয়ারপ্লে ও মিডল ওভারের লাইভ চেজ সেশন এবং রিভাইজড প্রোবাবিলিটি কার্ড।"""
    target = inn1["runs"] + 1
    runs_now = inn2["runs"]
    wkts_now = inn2["wickets"]
    overs_now = inn2["overs"]

    whole_ov = int(overs_now)
    balls_bowled = max(1, (whole_ov * 6) + round((overs_now - whole_ov) * 10))
    balls_rem = max(1, 120 - balls_bowled)
    runs_needed = max(0, target - runs_now)

    crr = round((runs_now / balls_bowled) * 6.0, 2)
    rrr = round((runs_needed / balls_rem) * 6.0, 2)

    chasing_team = inn2["team"]
    defending_team = inn1["team"]

    rate_edge = (crr - rrr) * 6.5
    wkt_penalty = wkts_now * 5.2
    dew_bonus = 4.0 if "High" in weather["dew_tag"] else 0.0
    chase_prob = round(min(88.0, max(12.0, 56.0 + rate_edge - wkt_penalty + dew_bonus)), 1)
    defend_prob = round(100.0 - chase_prob, 1)

    if chase_prob >= 64.0:
        session_call = f"✅ <b><u>CHASE FAVORED: {esc(chasing_team)}</u></b> (<code>{chase_prob}%</code>)"
    elif defend_prob >= 64.0:
        session_call = f"✅ <b><u>DEFEND FAVORED: {esc(defending_team)}</u></b> (<code>{defend_prob}%</code>)"
    else:
        session_call = f"⚖️ <b>TIGHT CHASE:</b> {esc(chasing_team)} <code>{chase_prob}%</code> vs {esc(defending_team)} <code>{defend_prob}%</code>"

    if m.get("sniper_fired") and m.get("sniper_pick"):
        pick = m["sniper_pick"]
        pick_chasing = (pick.lower() in chasing_team.lower()) or (chasing_team.lower() in pick.lower())
        live_pick_prob = chase_prob if pick_chasing else defend_prob
        if live_pick_prob >= 55.0:
            box_html = (
                f"<blockquote>📈 <b><u>2ND-INNINGS SNIPER STATUS: ON TRACK ✅</u></b> — <i><b>{esc(pick)}</b> এখন <code>{live_pick_prob}%</code> উইন প্রোবাবিলিটিতে এগিয়ে আছে (CRR <code>{crr}</code> vs RRR <code>{rrr}</code>)।</i></blockquote>"
            )
        else:
            box_html = (
                f"<blockquote>⚠️ <b><u>2ND-INNINGS SNIPER ALERT ⚠️</u></b> — <i>চেজিং সমীকরণ চাপে পড়েছে (CRR <code>{crr}</code> vs RRR <code>{rrr}</code>); <b>{esc(pick)}</b>-এর উইন চান্স কমে <code>{live_pick_prob}%</code>।</i></blockquote>"
            )
    else:
        box_html = (
            f"<blockquote>📊 <b><u>LIVE CHASE PULSE</u>:</b> <i>{esc(chasing_team)}-এর জয়ের জন্য শেষ <code>{balls_rem}</code> বলে <code>{runs_needed}</code> রান দরকার (RRR <code>{rrr}</code>)।</i></blockquote>"
        )

    return (
        f"🔥 <b><u>2ND INNINGS CHASE RADAR</u> (<code>{overs_now} OV</code>)</b>\n"
        f"🏏 <b>{esc(chasing_team)}:</b> <code>{runs_now}/{wkts_now}</code> | Target: <code>{target}</code>\n"
        f"📉 <b>Equation:</b> Need <code>{runs_needed}</code> off <code>{balls_rem}</code> balls <code>(CRR {crr} | RRR {rrr})</code>\n\n"
        f"<b><u>2ND INNINGS LIVE READ</u></b>\n"
        f"• <b>Momentum:</b> {session_call}\n"
        f"• <b>Wickets in Hand:</b> <code>{10 - wkts_now}</code> wickets remaining\n\n"
        f"{box_html}"
    )


def format_post_match_audit(m: dict, center: dict, ledger: dict) -> str:
    status = center.get("status") or m.get("status", "Match Completed")
    innings = center.get("innings", [])
    score_parts = [f"<b>{esc(inn['team'])}:</b> <code>{inn['runs']}/{inn['wickets']} ({inn['overs']})</code>" for inn in innings]
    score_line = " | ".join(score_parts) if score_parts else "Scorecard Finalized"

    if m.get("sniper_fired") and m.get("sniper_pick"):
        pick = m["sniper_pick"]
        pick_full = m["t1_full"] if pick == m["t1"] else m["t2_full"]
        odds = m.get("sniper_odds") or 1.65
        units = m.get("sniper_units") or 1.0
        prob = m.get("sniper_prob") or 65.0
        st_low = status.lower()

        if "won" in st_low and (pick.lower() in st_low or pick_full.lower() in st_low):
            profit = round((odds - 1.0) * units, 2)
            ledger["wins"] += 1
            ledger["net_units"] = round(ledger["net_units"] + profit, 2)
            call_line = f"<code>1.</code> <b><u>{esc(pick).upper()} WIN @ {odds}</u> (<code>{prob}%</code>)</b> ➔ ✅ <b>WON (<code>+{profit:.2f}u</code>)</b>"
        elif "won" in st_low:
            ledger["losses"] += 1
            ledger["net_units"] = round(ledger["net_units"] - units, 2)
            call_line = f"<code>1.</code> <b><u>{esc(pick).upper()} WIN @ {odds}</u> (<code>{prob}%</code>)</b> ➔ ❌ <b>LOST (<code>-{units:.2f}u</code>)</b>"
        else:
            call_line = f"<code>1.</code> <b>{esc(pick).upper()} WIN @ <code>{odds}</code></b> ➔ ⚪ <b>VOID / NO RESULT (<code>0.00u</code>)</b>"
    else:
        call_line = "<i>No A+ Sniper Fired — Capital Protected on Drop</i>"

    total_settled = ledger["wins"] + ledger["losses"]
    acc = round((ledger["wins"] / total_settled) * 100.0, 1) if total_settled > 0 else 100.0
    net_sign = "+" if ledger["net_units"] >= 0 else ""

    return (
        f"🏁 <b><u>MATCH ENDED • A+ SNIPER REVIEW</u></b>\n"
        f"<b>{esc(m['t1_full'])} vs {esc(m['t2_full'])}</b>\n"
        f"🏆 <b>Result:</b> <i>{esc(status)}</i>\n"
        f"📊 {score_line}\n\n"
        f"<b><u>SNIPER CALLS</u></b>\n"
        f"{call_line}\n\n"
        f"<blockquote>📈 <b><u>RECORD:</u></b> <code>{ledger['wins']}W - {ledger['losses']}L</code> | <b>Accuracy:</b> <code>{acc}%</code> | <b>Net:</b> <code>{net_sign}{ledger['net_units']:.2f}u</code> <i>(Capital Saved on <code>{ledger['dropped']}</code> Dropped Games)</i></blockquote>"
    )