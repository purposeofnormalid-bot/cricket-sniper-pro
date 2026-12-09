import html
import requests
from config import (
    TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID,
    MIN_MODEL_PROB, MIN_VALUE_EDGE, SESSION_PROB_CAP
)


def esc(text) -> str:
    return html.escape(str(text or ""))


def _pretty_team(name: str) -> str:
    txt = (name or "").strip()
    if not txt:
        return ""
    if txt.isupper() and len(txt) <= 5:
        return txt
    words = txt.split()
    out = []
    for w in words:
        if w.upper() in {"XI", "UAE", "USA", "PNG", "A", "W", "SA", "RSA", "NZ", "WI", "SL", "BAN", "IND", "AUS", "ENG", "PAK", "AFG"}:
            out.append(w.upper())
        else:
            out.append(w.capitalize())
    return " ".join(out)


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


def devig_odds(odds_a: float, odds_b: float, odds_draw: float = None) -> tuple[float, float, float]:
    imp_a = 1.0 / odds_a
    imp_b = 1.0 / odds_b
    imp_d = (1.0 / odds_draw) if (odds_draw and odds_draw > 1.01) else 0.0
    total = imp_a + imp_b + imp_d
    return (
        round((imp_a / total) * 100.0, 1),
        round((imp_b / total) * 100.0, 1),
        round((imp_d / total) * 100.0, 1)
    )


def compute_min_target_odds(model_prob: float, target_ev: float = 1.07) -> float:
    return round(target_ev / max(0.15, (model_prob / 100.0)), 2)


def compute_adaptive_par(base_par: int, dew_tag: str, fmt: str = "T20") -> int:
    if fmt == "TEST":
        return base_par
    if fmt == "ODI":
        if "High" in dew_tag:
            return base_par + 12
        if "Moderate" in dew_tag:
            return base_par + 6
        return base_par
    if "High" in dew_tag:
        return base_par + 6
    if "Moderate" in dew_tag:
        return base_par + 3
    return base_par


def _overs_to_balls(overs: float, fmt: str) -> tuple[int, int]:
    if fmt == "ODI":
        whole = int(overs)
        bowled = max(1, (whole * 6) + round((overs - whole) * 10))
        return min(300, bowled), 300
    if fmt == "HUNDRED":
        if overs > 20.0:
            return min(100, max(1, int(overs))), 100
        whole = int(overs)
        bowled = max(1, (whole * 5) + round((overs - whole) * 10))
        return min(100, bowled), 100
    whole = int(overs)
    bowled = max(1, (whole * 6) + round((overs - whole) * 10))
    return min(120, bowled), 120


def compute_dls_projection(runs: int, wickets: int, overs: float, adap_par: int, fmt: str = "T20") -> tuple[int, int, int, str]:
    bowled, total_balls = _overs_to_balls(overs, fmt)
    rem_balls = max(0, total_balls - bowled)

    if wickets >= 10 or rem_balls <= 0:
        return runs, runs, runs, "ইনিংস সম্পন্ন।"

    prog = bowled / total_balls
    rpb = runs / max(1, bowled)
    par_rpb = adap_par / total_balls

    crr_weight = 0.22 + (0.38 * prog)
    par_weight = 1.0 - crr_weight
    blended_rpb = (rpb * crr_weight) + (par_rpb * par_weight)

    wkt_curve = [1.14, 1.10, 1.05, 0.98, 0.89, 0.79, 0.68, 0.56, 0.44, 0.32, 0.0][min(10, max(0, wickets))]
    stage_bonus = max(-0.10, min(0.10, ((prog * 5.5) - wickets) * 0.025))
    eff_mult = max(0.30, min(1.22, wkt_curve + stage_bonus))

    proj_mid = round(runs + (rem_balls * blended_rpb * eff_mult))
    spread = 9 if fmt == "ODI" else 5

    if eff_mult >= 1.08 and rpb < par_rpb:
        accel_note = "🚀 Launchpad Alert: শুরু ধীর হলেও হাতে উইকেট বেশি—ডেথ ওভারে দ্রুত অ্যাক্সিলারেশন সম্ভব।"
    elif eff_mult >= 1.08:
        accel_note = "🔥 High Acceleration: রান রেট ও উইকেট দুটোই শক্ত—শেষ দিকে বড় স্কোরের সম্ভাবনা।"
    elif eff_mult <= 0.86:
        accel_note = "⚠️ Collapse Drag: দ্রুত উইকেট হারানোয় পরের ওভারগুলোতে রান রেট কমার ঝুঁকি।"
    else:
        accel_note = "⚖️ Steady Phase Pace: উইকেট ও রান রেট স্বাভাবিক ছন্দে আছে।"

    return max(runs, proj_mid - spread), max(runs, proj_mid), max(runs, proj_mid + spread), accel_note


def _format_session_fair_line(mid_val: int, margin: int) -> str:
    return f"Fair <code>{mid_val}</code> <i>(App: <code>{mid_val + margin}+</code> UNDER / <code>{max(1, mid_val - margin)}-</code> OVER)</i>"


def _compute_momentum_shift(m: dict, live_team: str, live_prob: float) -> str:
    pre_fav = m.get("pre_toss_fav")
    pre_prob = m.get("pre_toss_prob")
    if not pre_fav or not pre_prob:
        return ""
    if pre_fav == live_team:
        base_for_team = float(pre_prob)
    else:
        base_for_team = round(100.0 - float(pre_prob), 1)
    delta = round(live_prob - base_for_team, 1)
    sign = "+" if delta >= 0 else ""
    arrow = "📈" if delta >= 3.0 else ("📉" if delta <= -3.0 else "➡️")
    return f"{arrow} <b>Momentum Shift ({esc(live_team)}):</b> Pre-Toss <code>{base_for_team}%</code> ➔ Live <code>{live_prob}%</code> (<code>{sign}{delta}%</code>)"


def evaluate_three_gates(match: dict, center: dict, ai_data: dict, odds_data: dict, weather: dict) -> dict:
    fmt = match.get("format", "T20")
    fav_team = ai_data["favored_team"]
    is_t1 = (fav_team == match["t1"])
    toss_winner_raw = center.get("toss_winner", "")
    toss_winner = _pretty_team(toss_winner_raw)
    toss_dec = (center.get("toss_decision") or "").lower()

    dew_tag = weather.get("dew_tag", "Moderate Dew")
    chase_pct = int(match.get("chase_pct", 54))

    if fmt == "TEST":
        dyn_swing = 4.5 if weather.get("test_rain_days", 0) <= 1 else 2.5
        high_bias = True
    else:
        dew_factor = 3.5 if "High" in dew_tag else (1.5 if "Moderate" in dew_tag else 0.0)
        dyn_swing = round(max(1.5, min(8.5, abs(chase_pct - 50) * 0.35 + dew_factor)), 1)
        high_bias = ("High" in dew_tag) or (chase_pct >= 58) or (chase_pct <= 42)

    base_prob = float(ai_data["base_win_prob"])
    is_heavy_fav = (base_prob >= 72.0)

    gate1_pass = False
    gate1_soft = False
    g1_note = "টস ডেটা এখনো ফিডে আপডেট হয়নি।"
    toss_delta = 0.0

    if toss_winner:
        won_toss = (fav_team.lower() in toss_winner.lower()) or (
            (match["t1_full"].lower() in toss_winner.lower()) if is_t1 else (match["t2_full"].lower() in toss_winner.lower())
        )
        if fmt == "TEST":
            rain_days = int(weather.get("test_rain_days", 0))
            if rain_days >= 3:
                gate1_pass = False
                toss_delta = -3.0
                g1_note = f"৫ দিনে {rain_days} দিন ভারী বৃষ্টির শঙ্কা (Draw Risk বেশি) — টেস্ট বেট ঝুঁকিপূর্ণ।"
            elif won_toss:
                gate1_pass = True
                toss_delta = dyn_swing
                g1_note = f"{toss_winner} টস জিতে কন্ডিশন অনুযায়ী {toss_dec.upper()} নিয়েছে (+{dyn_swing}%)।"
            else:
                gate1_pass = False
                toss_delta = -dyn_swing
                g1_note = f"{toss_winner} টস জিতে {toss_dec.upper()} নেওয়ায় Day 1-এর টস-এজ ওদের দিকে গেছে (-{dyn_swing}%)।"
        else:
            if won_toss:
                gate1_pass = True
                toss_delta = round(dyn_swing * (0.65 if is_heavy_fav else 1.0), 1)
                g1_note = f"{toss_winner} টস জিতে সঠিক সিদ্ধান্ত ({toss_dec.upper()}) নিয়েছে (+{toss_delta}%)।"
            elif "bat" in toss_dec and "High" in dew_tag:
                gate1_pass = True
                toss_delta = dyn_swing
                g1_note = f"High Dew-এর রাতে {toss_winner} ভুল করে Bat First নিয়েছে—{fav_team} চেজিং ট্র্যাপ এজ পেয়েছে (+{toss_delta}%)।"
            elif "bat" in toss_dec and chase_pct >= 55:
                gate1_pass = True
                toss_delta = dyn_swing
                g1_note = f"চেজিং-ফ্রেন্ডলি মাঠে ({chase_pct}%) {toss_winner} আগে ব্যাটিং নেওয়ায় {fav_team} চেজিং এজ পেয়েছে (+{toss_delta}%)।"
            else:
                toss_delta = -round(dyn_swing * (0.65 if is_heavy_fav else 1.0), 1)
                if not high_bias:
                    gate1_soft = True
                    if is_heavy_fav:
                        g1_note = f"{toss_winner} টস জিতে {toss_dec.upper()} নেওয়ায় ফেভারিটের প্রি-টস টস-এজ কিছুটা কমেছে ({toss_delta}%), তবে পিচ নিউট্রাল।"
                    else:
                        g1_note = f"{toss_winner} টস জিতে {toss_dec.upper()} নিয়েছে ({toss_delta}%)—পিচ নিউট্রাল হওয়ায় বড় EV ভ্যালু থাকলে B+ চেক চালু থাকবে।"
                else:
                    g1_note = f"হাই-বায়াস পিচে {toss_winner} টস জিতে {toss_dec.upper()} নেওয়ায় কন্ডিশন অ্যাডভান্টেজ ওদের হাতে গেছে ({toss_delta}%)।"

    xi_delta = float(ai_data.get("xi_impact_delta", 0.0))
    gate2_pass = (xi_delta >= -2.5)
    g2_note = "মূল প্লেয়াররা সবাই খেলছে, কোনো ইনজুরি শক নেই।" if gate2_pass else f"মূল একাদশে বড় ঘাটতি ({xi_delta:+}%)।"

    steam_pct = 0.0
    steam_delta = 0.0
    open_o1, open_o2 = match.get("open_t1_odds"), match.get("open_t2_odds")
    now_o1, now_o2 = odds_data.get("t1_odds"), odds_data.get("t2_odds")
    if open_o1 and open_o2 and now_o1 and now_o2:
        op1, op2, _ = devig_odds(open_o1, open_o2, match.get("open_draw_odds"))
        np1, np2, _ = devig_odds(now_o1, now_o2, odds_data.get("draw_odds"))
        steam_pct = round((np1 - op1) if is_t1 else (np2 - op2), 1)
        if steam_pct >= 2.5:
            steam_delta = 1.5
        elif steam_pct <= -3.5:
            steam_delta = -2.0

    draw_model = 0.0
    if fmt == "TEST":
        draw_model = round(min(38.0, max(12.0, 14.0 + (weather.get("test_rain_days", 0) * 7.5))), 1)
        rem_prob = max(20.0, 100.0 - draw_model)
        fav_prob = round(min(rem_prob - 8.0, max(38.0, base_prob + xi_delta + toss_delta + steam_delta)), 1)
        dog_prob = round(max(8.0, rem_prob - fav_prob), 1)
        t1_model, t2_model = (fav_prob, dog_prob) if is_t1 else (dog_prob, fav_prob)
    else:
        fav_prob = round(min(92.0, max(44.0, base_prob + xi_delta + toss_delta + steam_delta)), 1)
        t1_model = fav_prob if is_t1 else round(100.0 - fav_prob, 1)
        t2_model = round(100.0 - t1_model, 1)

    min_target_odds = compute_min_target_odds(fav_prob, target_ev=1.07)
    dip_target_odds = round(max(1.38, compute_min_target_odds(fav_prob, target_ev=1.06)), 2)

    gate3_pass = False
    manual_check = False
    dip_entry = False
    tier = "DROP"
    market_prob = None
    decimal_odds = None
    edge = 0.0
    ev_pct = 0.0
    units = 0.0

    if odds_data.get("odds_available") and now_o1 and now_o2:
        p1, p2, _ = devig_odds(now_o1, now_o2, odds_data.get("draw_odds"))
        market_prob = p1 if is_t1 else p2
        decimal_odds = now_o1 if is_t1 else now_o2
        edge = round(fav_prob - market_prob, 1)
        ev_pct = round(((fav_prob / 100.0) * decimal_odds - 1.0) * 100.0, 1)

        b = max(0.08, decimal_odds - 1.0)
        p = fav_prob / 100.0
        kelly_u = round(min(2.0, max(0.75, (((b * p) - (1.0 - p)) / b) * 12.0)), 2)

        if gate1_pass and gate2_pass and (ev_pct >= 7.0 or (edge >= MIN_VALUE_EDGE and fav_prob >= MIN_MODEL_PROB)) and steam_delta >= 0:
            gate3_pass = True
            tier = "A+"
            units = max(1.0, kelly_u)
            g3_note = f"Model <code>{fav_prob}%</code> vs Market <code>{market_prob}% @ {decimal_odds}</code> | Edge <code>{edge:+}%</code> | EV <code>+{ev_pct}%</code>।"
        elif gate1_soft and gate2_pass and ev_pct >= 9.0 and decimal_odds >= 1.45 and steam_delta >= 0:
            gate3_pass = True
            tier = "B+"
            units = min(1.0, max(0.75, round(kelly_u * 0.7, 2)))
            g3_note = f"নিউট্রাল পিচে মার্কেট ওভার-রিঅ্যাকশন ভ্যালু—Model <code>{fav_prob}% @ {decimal_odds}</code> (EV <code>+{ev_pct}%</code>)।"
        elif gate2_pass and decimal_odds <= 1.38 and fav_prob >= 70.0:
            dip_entry = True
            tier = "DIP"
            g3_note = f"হেভি ফেভারিট অডস খুব কম (<code>@{decimal_odds}</code>, EV <code>{ev_pct:+}%</code>)—প্রি-ম্যাচ এড়িয়ে লাইভ ডিপ টার্গেট <code>{dip_target_odds}+</code>।"
        else:
            steam_warn = " (উল্টোদিকে ভারী Drift সনাক্ত)" if steam_delta < 0 else ""
            g3_note = f"EV অপর্যাপ্ত (Model <code>{fav_prob}%</code> vs Market <code>{market_prob}% @ {decimal_odds}</code>, EV <code>{ev_pct:+}%</code>; দরকার <code>{min_target_odds}+</code>){steam_warn}।"
    else:
        if gate1_pass and gate2_pass and fav_prob >= (55.0 if fmt == "TEST" else 58.0):
            manual_check = True
            tier = "MANUAL"
            g3_note = f"API-তে লাইভ অডস নেই—ম্যানুয়াল চেক চালু (App-এ ন্যূনতম টার্গেট অডস <code>{min_target_odds}+</code>)।"
        else:
            g3_note = "লাইভ অডস ফিড নেই এবং টস/প্রোবাবিলিটি শর্ত অপূর্ণ থাকায় স্কিপ।"

    fired = tier in ("A+", "B+")

    if tier == "A+":
        why_txt = f"৩টি গেট ও EV (+{ev_pct}%) পাস করেছে—{g1_note}"
    elif tier == "B+":
        why_txt = f"নিউট্রাল পিচে মার্কেট ওভার-রিঅ্যাক্ট করায় বড় ভ্যালু এজ (EV +{ev_pct}%) তৈরি হয়েছে।"
    elif tier == "MANUAL":
        why_txt = f"Gate 1 ও Gate 2 পাস করেছে ({fav_team} {fav_prob}%), তাই অ্যাপে চেক করার জন্য ম্যানুয়াল টার্গেট অডস দেওয়া হলো।"
    elif tier == "DIP":
        why_txt = f"{fav_team} ({fav_prob}%) শক্তিশালী হলেও প্রি-ম্যাচ অডস (@{decimal_odds}) খুব কম। লাইভে শুরুতে ১–২ উইকেট পড়ে অডস {dip_target_odds}+ হলে এন্ট্রি নেওয়ার প্ল্যান।"
    elif not gate1_pass and not gate1_soft:
        next_step = "ইনিংস শেষে বা Stumps-এ" if fmt == "TEST" else "1st Innings Break-এ"
        why_txt = f"Gate 1 (Toss Trigger) ফেইল—{g1_note} এখন কোনো বেট নেই, সরাসরি {next_step} নতুন কল আসবে।"
    elif not gate2_pass:
        why_txt = f"Gate 2 (Playing XI Shock) ফেইল—{g2_note} মূলধন বাঁচাতে স্কিপ।"
    else:
        why_txt = f"Gate 3 (EV Value) ফেইল—মার্কেট অডসে পর্যাপ্ত ভ্যালু নেই (EV {ev_pct:+}%, ন্যূনতম দরকার {min_target_odds}+)।"

    return {
        "fired": fired,
        "tier": tier,
        "manual_check": manual_check,
        "dip_entry": dip_entry,
        "dip_target_odds": dip_target_odds,
        "min_target_odds": min_target_odds,
        "pick": fav_team,
        "fav_prob": fav_prob,
        "t1_model": t1_model,
        "t2_model": t2_model,
        "draw_model": draw_model,
        "market_prob": market_prob,
        "decimal_odds": decimal_odds,
        "edge": edge,
        "ev_pct": ev_pct,
        "steam_pct": steam_pct,
        "units": units,
        "g1": gate1_pass,
        "g1_soft": gate1_soft,
        "g2": gate2_pass,
        "g3": gate3_pass,
        "g1_note": g1_note,
        "g2_note": g2_note,
        "g3_note": g3_note,
        "why": why_txt,
        "risk": ai_data.get("key_risk", "শুরুতে দ্রুত উইকেট হারানো।")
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


def _fmt_badge(fmt: str) -> str:
    return "THE HUNDRED" if fmt == "HUNDRED" else fmt


def _match_top_line(m: dict) -> str:
    return f"🏏 <b>{esc(m['t1_full'])} vs {esc(m['t2_full'])}</b> <code>({_fmt_badge(m.get('format', 'T20'))})</code>"


# ==================== TOSS LAB HELPERS (ASCII BOX + HOME DETECTION) ====================

_COUNTRY_VENUES = [
    ("namibia", ("namibia", "windhoek")),
    ("oman", ("oman", "muscat", "al amerat")),
    ("nepal", ("nepal", "kirtipur", "tribhuvan", "kathmandu", "mulpani", "pokhara")),
    ("pakistan", ("pakistan", "lahore", "gaddafi", "karachi", "rawalpindi", "multan", "faisalabad", "peshawar", "quetta", "islamabad", "niaz stadium")),
    ("south africa", ("south africa", "cape town", "newlands", "paarl", "boland", "johannesburg", "wanderers", "centurion", "supersport", "durban", "kingsmead", "gqeberha", "port elizabeth", "st george's park", "st georges park", "bloemfontein", "mangaung", "east london", "buffalo park", "potchefstroom", "benoni", "kimberley", "pretoria")),
    ("west indies", ("west indies", "dominica", "roseau", "windsor park", "barbados", "bridgetown", "kensington oval", "trinidad", "port of spain", "tarouba", "brian lara", "queen's park", "jamaica", "kingston", "sabina park", "guyana", "providence", "georgetown", "antigua", "north sound", "sir vivian", "st lucia", "gros islet", "daren sammy", "grenada", "st vincent", "kingstown", "arnos vale", "st kitts", "basseterre", "warner park")),
    ("india", ("india", "mumbai", "wankhede", "pune", "delhi", "kolkata", "eden gardens", "chennai", "chepauk", "bengaluru", "bangalore", "chinnaswamy", "hyderabad", "uppal", "ahmedabad", "narendra modi", "mohali", "chandigarh", "dharamsala", "lucknow", "jaipur", "guwahati", "indore", "nagpur", "rajkot", "ranchi", "visakhapatnam", "thiruvananthapuram", "cuttack", "kanpur", "vadodara", "navi mumbai", "dy patil", "brabourne", "raipur", "mullanpur")),
    ("australia", ("australia", "melbourne", "mcg", "sydney", "scg", "perth", "optus", "waca", "brisbane", "gabba", "adelaide", "hobart", "bellerive", "canberra", "manuka", "geelong", "gold coast", "carrara", "cairns", "darwin", "townsville", "launceston", "north sydney")),
    ("england", ("england", "wales", "london", "lord's", "lords", "oval", "birmingham", "edgbaston", "manchester", "old trafford", "leeds", "headingley", "nottingham", "trent bridge", "southampton", "rose bowl", "utilita", "cardiff", "sophia gardens", "bristol", "chester-le-street", "durham", "taunton", "chelmsford", "hove", "derby", "leicester", "worcester", "northampton", "canterbury")),
    ("new zealand", ("new zealand", "auckland", "eden park", "wellington", "basin reserve", "sky stadium", "christchurch", "hagley", "hamilton", "seddon", "mount maunganui", "bay oval", "napier", "mclean park", "dunedin", "university oval", "nelson", "saxton", "queenstown", "tauranga")),
    ("bangladesh", ("bangladesh", "dhaka", "mirpur", "shere bangla", "chattogram", "chittagong", "zahur ahmed", "sylhet", "khulna", "fatullah", "bogura", "cox's bazar")),
    ("sri lanka", ("sri lanka", "colombo", "premadasa", "ssc", "p sara", "kandy", "pallekele", "galle", "hambantota", "dambulla", "rangiri")),
    ("zimbabwe", ("zimbabwe", "harare", "bulawayo", "queens sports")),
    ("ireland", ("ireland", "dublin", "malahide", "clontarf", "belfast", "stormont")),
    ("scotland", ("scotland", "edinburgh", "grange", "aberdeen", "dundee", "glasgow")),
    ("netherlands", ("netherlands", "amstelveen", "rotterdam", "the hague", "voorburg", "utrecht", "deventer")),
    ("uae", ("uae", "united arab emirates", "dubai", "abu dhabi", "sheikh zayed", "sharjah", "ajman")),
    ("usa", ("usa", "united states", "dallas", "grand prairie", "new york", "nassau", "lauderhill", "florida", "morrisville", "houston", "los angeles")),
    ("canada", ("canada", "toronto", "king city", "maple leaf", "vancouver", "montreal")),
]

_COUNTRY_SHORT_CODES = {
    "india": {"ind", "ina", "ind-a", "indw", "ind-w"},
    "south africa": {"rsa", "rsaw", "rsa-w", "sa", "sa-a", "saw", "sa-w"},
    "australia": {"aus", "ausw", "aus-w", "aus-a"},
    "england": {"eng", "engw", "eng-w", "eaw", "engl"},
    "new zealand": {"nz", "nzw", "nz-w", "nz-a"},
    "pakistan": {"pak", "pakw", "pak-w", "pak-a"},
    "bangladesh": {"ban", "banw", "ban-w", "ban-a"},
    "sri lanka": {"sl", "slw", "sl-w", "sl-a"},
    "west indies": {"wi", "wiw", "wi-w", "wi-a"},
    "nepal": {"nep", "nepw", "nep-w", "nep-a"},
    "zimbabwe": {"zim", "zimw", "zim-w", "zim-a"},
    "ireland": {"ire", "irew", "ire-w", "ire-a"},
    "scotland": {"sco", "scow", "sco-w"},
    "netherlands": {"ned", "nedw", "ned-w"},
    "uae": {"uae", "uaew", "uae-w"},
    "oman": {"oma", "omn"},
    "usa": {"usa", "usaw", "usa-w"},
    "canada": {"can", "canw"},
    "namibia": {"nam", "namw"},
}


def _team_matches_country(short_code: str, full_name: str, country: str) -> bool:
    f_low = (full_name or "").strip().lower()
    s_low = (short_code or "").strip().lower()
    if country in f_low:
        return True
    if country == "uae" and "united arab emirates" in f_low:
        return True
    if country == "usa" and "united states" in f_low:
        return True
    return s_low in _COUNTRY_SHORT_CODES.get(country, set())


def _is_same_team(a: str, b: str, m: dict) -> bool:
    a_l, b_l = (a or "").strip().lower(), (b or "").strip().lower()
    if not a_l or not b_l:
        return False
    if a_l == b_l:
        return True
    t1_set = {(m.get("t1") or "").lower(), (m.get("t1_full") or "").lower()}
    t2_set = {(m.get("t2") or "").lower(), (m.get("t2_full") or "").lower()}
    return (a_l in t1_set and b_l in t1_set) or (a_l in t2_set and b_l in t2_set)


def _detect_home_team(m: dict, edge_team: str, needs_team: str) -> str | None:
    venue = (m.get("venue") or "").lower()
    if not venue:
        return None
    host_country = None
    for country, keywords in _COUNTRY_VENUES:
        if any(k in venue for k in keywords):
            host_country = country
            break
    if not host_country:
        return None

    t1_is_home = _team_matches_country(m.get("t1", ""), m.get("t1_full", ""), host_country)
    t2_is_home = _team_matches_country(m.get("t2", ""), m.get("t2_full", ""), host_country)
    if t1_is_home == t2_is_home:
        return None

    raw_home = m.get("t1") if t1_is_home else m.get("t2")
    if _is_same_team(raw_home, edge_team, m):
        return edge_team
    if _is_same_team(raw_home, needs_team, m):
        return needs_team
    return raw_home


def _lab_pick_str(team: str, side: str) -> str:
    tag_map = {"EDGE": "Edge", "NEED": "Need", "HOME": "Home"}
    tag = tag_map.get(side, "Pick")
    t = (team or "TBA").strip().replace("-", "")[:4]
    return f"{t} ({tag})"


def _build_toss_lab_block(m: dict, weather: dict, ai: dict) -> str:
    """
    Toss Lab (ASCII Box Format, 34-char width for clean mobile rendering):
    - [LEAGUE]: M1 Dew (Lead, 8.0°C cutoff) + M2 Swing (Support, 2.0% cutoff)
    - [INTL]:   M1 Swing (Lead, 4.0% cutoff) + M2 Home Team (Support, Neutral fallback)
    """
    fmt = m.get("format", "T20")
    series_blob = f"{m.get('series') or ''} {m.get('desc') or ''}".lower()
    is_league = any(
        k in series_blob for k in [
            "league", "ipl", "wpl", "bbl", "wbbl", "bpl", "psl",
            "cpl", "sa20", "ilt20", "hundred", "mlc", "lpl", "smash"
        ]
    )

    edge_team = (ai.get("toss_edge_team") or m.get("t1") or "T1").strip()
    needs_team = (ai.get("needs_toss_team") or m.get("t2") or "T2").strip()

    # Shared Swing Calculation
    dew_tag = weather.get("dew_tag", "Moderate Dew")
    chase_pct = int(m.get("chase_pct", 54))
    if fmt == "TEST":
        dyn_swing = 4.5 if weather.get("test_rain_days", 0) <= 1 else 2.5
    else:
        dew_factor = 3.5 if "High" in dew_tag else (1.5 if "Moderate" in dew_tag else 0.0)
        dyn_swing = round(max(1.5, min(8.5, abs(chase_pct - 50) * 0.35 + dew_factor)), 1)

    if is_league:
        lab_header = "🧪 TOSS LAB • [LEAGUE]"
        spread = float(weather.get("dew_spread", 3.5) or 3.5)
        m1_label = "M1 Dew"
        m1_data = f"{spread:.1f}°C"
        if spread < 8.0:
            m1_side, m1_team = "NEED", needs_team
        else:
            m1_side, m1_team = "EDGE", edge_team

        m2_label = "M2 Swg"
        m2_data = f"+{dyn_swing:.1f}%"
        if dyn_swing < 2.0:
            m2_side, m2_team = "NEED", needs_team
        else:
            m2_side, m2_team = "EDGE", edge_team

        m1_pick = _lab_pick_str(m1_team, m1_side)
        m2_pick = _lab_pick_str(m2_team, m2_side)

        if _is_same_team(m1_team, m2_team, m):
            sync_line = f"SYNC ➔ 🟢 DOUBLE SYNC: {m1_team}"
        else:
            sync_line = f"SYNC ➔ 🟡 SPLIT • Lead: {m1_team}"
    else:
        lab_header = "🧪 TOSS LAB • [INTL • TEST]" if fmt == "TEST" else "🧪 TOSS LAB • [INTL]"
        m1_label = "M1 Swg"
        m1_data = f"+{dyn_swing:.1f}%"
        if dyn_swing < 4.0:
            m1_side, m1_team = "NEED", needs_team
        else:
            m1_side, m1_team = "EDGE", edge_team
        m1_pick = _lab_pick_str(m1_team, m1_side)

        m2_label = "M2 Hom"
        home_team = _detect_home_team(m, edge_team, needs_team)
        if home_team:
            m2_data = "Home"
            m2_pick = _lab_pick_str(home_team, "HOME")
            if _is_same_team(m1_team, home_team, m):
                sync_line = f"SYNC ➔ 🟢 DOUBLE SYNC: {m1_team}"
            else:
                sync_line = f"SYNC ➔ 🟡 SPLIT • Lead: {m1_team}"
        else:
            m2_data = "Neutral"
            m2_pick = "N/A"
            sync_line = f"SYNC ➔ 🔵 M1 LEAD: {m1_team}"

    border = "+--------+---------+-------------+"

    def _row(c1: str, c2: str, c3: str) -> str:
        return f"| {c1:<6} |{c2:^9}|{c3:^13}|"

    table_lines = [
        lab_header,
        border,
        _row("Method", "Data", "Pick"),
        border,
        _row(m1_label, m1_data, m1_pick),
        _row(m2_label, m2_data, m2_pick),
        border,
        sync_line
    ]
    pre_box = f"<pre>{esc(chr(10).join(table_lines))}</pre>"
    rules_box = (
        "<blockquote expandable>📖 <b>ᴛᴏss ʟᴀʙ ʀᴜʟᴇs (LEAGUE vs INTL)</b>\n"
        "• <b>League:</b> M1 Dew (8°C কম Need, 8°C+ Edge) | M2 Swing (2% কম Need, 2%+ Edge)\n"
        "• <b>Intl:</b> M1 Swing (4% কম Need, 4%+ Edge) | M2 Home Team\n"
        "• <b>Lead:</b> দুটো এক হলে Double Sync; আলাদা হলে সবসময় M1 লিড করবে।</blockquote>"
    )
    return f"{pre_box}\n{rules_box}"


# ==================== ৮টি প্রো-লেভেল টেলিগ্রাম HTML অ্যালার্ট কার্ড ====================

def format_midnight_radar(date_str: str, matches: list, health: dict) -> str:
    h_squad = "✅" if health.get("cricbuzz") else "⚠️"
    health_bar = f"Venue ✅ | Weather ✅ | Squad {h_squad} | Odds ✅ | AI ✅"

    if not matches:
        return (
            f"📅 <b><u>DAILY CRICKET SCHEDULE</u> • <code>{esc(date_str)}</code></b>\n"
            f"Tier-1 Matches: <code>0</code> | Health: {health_bar}\n\n"
            f"😴 <i>আজ কোনো ইন্টারন্যাশনাল সিরিজ বা মেজর ফ্র্যাঞ্চাইজি ম্যাচ নেই।</i>\n\n"
            f"<blockquote>🔒 <i>Zero-Credit Gate Active: অফ-আওয়ারে <code>0</code> ক্রেডিট খরচ হবে।</i></blockquote>"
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

        time_line = (
            "⏰ <code>Time TBA on Feed (Auto-Watch Active)</code>"
            if m.get("time_tba")
            else f"⏰ Pre-Toss: <code>{m['pre_toss_bdt']}</code> | Toss: <code>{m['toss_bdt']}</code> | Match: <code>{m['start_bdt']} BDT</code>"
        )

        lines.append(
            f"<b>{idx}. {esc(m['t1_full'])} vs {esc(m['t2_full'])}</b> {status_pill}\n"
            f"🏆 <i>{esc(m['series'])}</i> <code>({_fmt_badge(m['format'])} • {esc(m['category'])})</code>\n"
            f"🏟️ <i>{esc(m['venue'])}</i>\n"
            f"{time_line}\n"
        )

    lines.append("<blockquote>🔒 <i>Zero-Credit Gate + 4-Format Router Active: T20, The Hundred, ODI ও Test আলাদা লজিকে ট্র্যাক হবে।</i></blockquote>")
    return "\n".join(lines)


def format_pre_toss_blueprint(m: dict, weather: dict, ai: dict) -> str:
    fmt = m.get("format", "T20")
    cat_tag = "FRANCHISE" if any(k in m["series"].lower() for k in ["league", "ipl", "wpl", "bbl", "wbbl", "bpl", "psl", "cpl", "sa20", "ilt20", "hundred", "mlc", "lpl", "smash"]) else m["category"].upper()
    te_block = _format_numbered_points(ai["toss_edge"])
    nt_block = _format_numbered_points(ai["needs_toss_more"])
    h_ai = "✅" if ai.get("ai_ok") else "⚠️"
    toss_lab_block = _build_toss_lab_block(m, weather, ai)

    if fmt == "TEST":
        w_line = f"💧 <i>Day-1 Rain <code>{weather['rain_pct']}%</code> • 5-Day Rain: <code>{weather.get('test_rain_days', 0)}/5</code> days • 1st Inn Par <code>{m['par_score']}</code> • {esc(ai['pitch_type'])}</i>"
    else:
        w_line = f"💧 <i>Rain <code>{weather['rain_pct']}%</code> • Dew Spread <code>{weather['dew_spread']}°C</code> ({esc(weather['dew_tag'])}) • Par <code>{m['par_score']}</code> • {esc(ai['pitch_type'])}</i>"

    return (
        f"{_match_top_line(m)}\n"
        f"🪙 <b><u>PRE-TOSS GAMEPLAN</u> • ({cat_tag})</b>\n"
        f"🏟️ <i>{esc(m['venue'])}</i> • Toss: <code>{m['toss_bdt']} BDT</code>\n"
        f"{w_line}\n\n"
        f"🎯 <b><u>TOSS EDGE &amp; MARKET FLOW: {esc(ai['toss_edge_team'])}</u></b>\n"
        f"{te_block}\n\n"
        f"⚖️ <b><u>NEEDS TOSS MORE: {esc(ai['needs_toss_team'])}</u></b>\n"
        f"{nt_block}\n\n"
        f"<blockquote>⚡ <b><u>3-GATE SNIPER TRIGGER</u> (টসের পর স্নাইপারের শর্ত)</b>\n"
        f"• <b>FIRE:</b> <i>{esc(ai['trigger_fire'])}</i>\n"
        f"• <b>DROP:</b> <i>{esc(ai['trigger_drop'])}</i></blockquote>\n\n"
        f"{toss_lab_block}\n\n"
        f"Health: Venue ✅ | Weather ✅ | Odds Flow ✅ | AI {h_ai}"
    )


def format_post_toss_verdict(m: dict, center: dict, gate: dict, odds: dict, ai: dict, weather: dict) -> str:
    fmt = m.get("format", "T20")
    t_win = _pretty_team(center.get("toss_winner", ""))
    toss_str = (
        f"{esc(t_win)} won &amp; chose to <b><u>{esc(center['toss_decision']).upper()}</u></b>"
        if t_win else "Toss Delayed / Pending on Feed"
    )

    if odds.get("odds_available"):
        odds_str = f"{esc(m['t1'])} <code>{odds['t1_odds']}</code> vs {esc(m['t2'])} <code>{odds['t2_odds']}</code>"
        if fmt == "TEST" and odds.get("draw_odds"):
            odds_str += f" | Draw <code>{odds['draw_odds']}</code>"
        if abs(gate.get("steam_pct", 0.0)) >= 1.5:
            st_lbl = f"🔥 +{gate['steam_pct']}% Steam" if gate["steam_pct"] > 0 else f"📉 {gate['steam_pct']}% Drift"
            odds_str += f" ({st_lbl})"
    else:
        odds_str = "Feed Pending (Manual Check Ready)"

    model_str = f"<code>{gate['t1_model']}%</code> vs <code>{gate['t2_model']}%</code>"
    if fmt == "TEST" and gate.get("draw_model"):
        model_str += f" | Draw <code>{gate['draw_model']}%</code>"

    adap_par = compute_adaptive_par(m["par_score"], weather["dew_tag"], fmt)

    if gate["g1"]:
        g1_tag = "✅ <b>PASSED</b>"
    elif gate.get("g1_soft"):
        g1_tag = "🟡 <b>NEUTRAL / SOFT</b>"
    else:
        g1_tag = "❌ <b>MISSED</b>"

    g2_tag = "✅ <b>PASSED</b>" if gate["g2"] else "❌ <b>FAILED</b>"
    if gate["g3"]:
        g3_tag = "✅ <b>PASSED</b>"
    elif gate["manual_check"]:
        g3_tag = "🟡 <b>MANUAL CHECK</b>"
    elif gate.get("dip_entry"):
        g3_tag = "🔵 <b>DIP-ENTRY WATCH</b>"
    else:
        g3_tag = "❌ <b>FAILED</b>"

    if fmt == "TEST":
        session_block = (
            f"<b><u>TEST MATCH BENCHMARKS (DAY 1)</u></b>\n"
            f"• <b>1st Innings Par:</b> Expected <code>{adap_par - 15}–{adap_par + 15}</code>\n"
            f"• <b>5-Day Rain/Draw Risk:</b> <code>{weather.get('test_rain_days', 0)}/5</code> rainy days (Draw <code>{gate['draw_model']}%</code>)\n"
            f"• <b>Next Alerts:</b> প্রতি ইনিংস শেষে Lead Update ও দিন শেষে Stumps Review।"
        )
    elif fmt == "ODI":
        pp10 = round(adap_par * 0.19)
        mid25 = round(adap_par * 0.46)
        session_block = (
            f"<b><u>1ST INNINGS ODI SESSION FAIR-LINES (50 OV)</u></b>\n"
            f"• <b>10-Over PP:</b> {_format_session_fair_line(pp10, 4)}\n"
            f"• <b>25-Over Mid:</b> {_format_session_fair_line(mid25, 7)}\n"
            f"• <b>50-Over Total:</b> {_format_session_fair_line(adap_par, 10)}"
        )
    elif fmt == "HUNDRED":
        pp25 = round(adap_par * 0.26)
        mid50 = round(adap_par * 0.49)
        session_block = (
            f"<b><u>1ST INNINGS HUNDRED SESSION FAIR-LINES (100 BALLS)</u></b>\n"
            f"• <b>25-Ball PP:</b> {_format_session_fair_line(pp25, 3)}\n"
            f"• <b>50-Ball Mid:</b> {_format_session_fair_line(mid50, 4)}\n"
            f"• <b>100-Ball Total:</b> {_format_session_fair_line(adap_par, 6)}"
        )
    else:
        pp6 = round(adap_par * 0.29)
        ov10 = round(adap_par * 0.48)
        session_block = (
            f"<b><u>1ST INNINGS T20 SESSION FAIR-LINES (20 OV)</u></b>\n"
            f"• <b>6-Over PP:</b> {_format_session_fair_line(pp6, 4)}\n"
            f"• <b>10-Over:</b> {_format_session_fair_line(ov10, 5)}\n"
            f"• <b>20-Over Total:</b> {_format_session_fair_line(adap_par, 7)}"
        )

    tier = gate.get("tier", "DROP")
    if tier == "A+":
        call_box = (
            f"<blockquote>🎯 <b><u>A+ SNIPER FIRED: {esc(gate['pick']).upper()} WIN @ {gate['decimal_odds']}</u> (<code>{gate['fav_prob']}%</code> | EV <code>+{gate['ev_pct']}%</code> | <code>{gate['units']}u</code>)</b>\n"
            f"• <b>Why:</b> <i>{esc(gate['why'])}</i>\n"
            f"• <b>Risk:</b> <i>{esc(gate['risk'])}</i></blockquote>"
        )
    elif tier == "B+":
        call_box = (
            f"<blockquote>🟢 <b><u>B+ VALUE SNIPER: {esc(gate['pick']).upper()} WIN @ {gate['decimal_odds']}</u> (<code>{gate['fav_prob']}%</code> | EV <code>+{gate['ev_pct']}%</code> | <code>{gate['units']}u</code>)</b>\n"
            f"• <b>Why:</b> <i>{esc(gate['why'])}</i>\n"
            f"• <b>Risk:</b> <i>{esc(gate['risk'])}</i></blockquote>"
        )
    elif tier == "MANUAL":
        call_box = (
            f"<blockquote>🟡 <b><u>MANUAL ODDS CHECK (GATE 1 &amp; 2 PASSED)</u></b>\n"
            f"• <b>App-এ চেক কর:</b> যদি <b><u>{esc(gate['pick']).upper()} WIN @ {gate['min_target_odds']}+</u></b> থাকে ➔ ✅ <b>FIRE (<code>1.0u</code>)</b>\n"
            f"• <b>এর নিচে থাকলে:</b> ⛔ <b>SKIP</b> <i>(EV <code>+7%</code>-এর কম)</i>\n"
            f"• <b>Model Prob:</b> <code>{gate['fav_prob']}%</code> | <b>Risk:</b> <i>{esc(gate['risk'])}</i></blockquote>"
        )
    elif tier == "DIP":
        call_box = (
            f"<blockquote>🔵 <b><u>HEAVY FAVORITE • LIVE DIP-ENTRY PLAN</u> (<code>0.0u</code> Pre-Match)</b>\n"
            f"• <b>Pre-Match Skip:</b> <b>{esc(gate['pick']).upper()}</b> <code>@{gate['decimal_odds']}</code>-এ কোনো ভ্যালু নেই।\n"
            f"• <b>Live Entry Target:</b> খেলা শুরুর পর পাওয়ারপ্লেতে উইকেট পড়ে অডস <b><u>{gate['dip_target_odds']}+</u></b> হলে ➔ ✅ <b>DIP ENTRY (<code>1.0u</code>)</b>\n"
            f"• <b>Model Prob:</b> <code>{gate['fav_prob']}%</code></blockquote>"
        )
    else:
        call_box = (
            f"<blockquote>⛔ <b><u>A+ SNIPER DROPPED</u> (NO FAKE CALL • <code>0.0u</code>)</b>\n"
            f"• <b>Reason:</b> <i>{esc(gate['why'])}</i></blockquote>"
        )

    h_odds = "✅" if odds.get("odds_available") else "🟡"
    h_squad = "✅" if center.get("squad_ready") else "⚠️"
    h_ai = "✅" if ai.get("ai_ok") else "⚠️"

    return (
        f"{_match_top_line(m)}\n"
        f"🪙 <b><u>CONFIRMED TOSS • 3-GATE CHECK</u></b>\n\n"
        f"📢 <b>Toss:</b> {toss_str}\n"
        f"👥 <b>Squad Audit:</b> <i>{esc(ai['squad_audit'])}</i>\n"
        f"📊 <b>Match Winner Odds:</b> {odds_str} | Model: {model_str}\n\n"
        f"<b><u>3-GATE VERIFICATION</u></b>\n"
        f"• <b>Gate 1 (Toss Trigger):</b> {g1_tag} — <i>{esc(gate['g1_note'])}</i>\n"
        f"• <b>Gate 2 (Playing XI Shock):</b> {g2_tag} — <i>{esc(gate['g2_note'])}</i>\n"
        f"• <b>Gate 3 (EV &amp; Odds):</b> {g3_tag} — {gate['g3_note']}\n\n"
        f"{session_block}\n\n"
        f"{call_box}\n\n"
        f"Health: Venue ✅ | Weather ✅ | Squad {h_squad} | Odds {h_odds} | AI {h_ai}"
    )


def format_session_alert(m: dict, inn1: dict, weather: dict, stage_title: str = "1ST INNINGS POWERPLAY REVIEW") -> str:
    fmt = m.get("format", "T20")
    adap_par = compute_adaptive_par(m["par_score"], weather["dew_tag"], fmt)
    low_p, mid_p, high_p, accel_note = compute_dls_projection(inn1["runs"], inn1["wickets"], inn1["overs"], adap_par, fmt)
    bowled, _ = _overs_to_balls(inn1["overs"], fmt)

    if fmt == "HUNDRED":
        rate_lbl = f"{round((inn1['runs'] / max(1, bowled)) * 100.0, 1)} SR"
        prog_lbl = f"{bowled} BALLS"
        end_lbl = "100 BALLS"
        gap_thr, fair_m = 7, 5
    elif fmt == "ODI":
        rate_lbl = f"CRR {round((inn1['runs'] / max(1, bowled)) * 6.0, 2)}"
        prog_lbl = f"{inn1['overs']} OV"
        end_lbl = "50 OV"
        gap_thr, fair_m = 15, 9
    else:
        rate_lbl = f"CRR {round((inn1['runs'] / max(1, bowled)) * 6.0, 2)}"
        prog_lbl = f"{inn1['overs']} OV"
        end_lbl = "20 OV"
        gap_thr, fair_m = 8, 6

    gap = adap_par - mid_p
    if gap >= gap_thr:
        conf = min(SESSION_PROB_CAP, round(63.0 + (gap * (0.4 if fmt == "ODI" else 0.7)), 1))
        call_txt = f"✅ <b><u>BET: UNDER {adap_par - 1.5}</u></b> (<code>{conf}%</code>)"
    elif gap <= -gap_thr:
        conf = min(SESSION_PROB_CAP, round(63.0 + (abs(gap) * (0.4 if fmt == "ODI" else 0.7)), 1))
        call_txt = f"✅ <b><u>BET: OVER {adap_par + 1.5}</u></b> (<code>{conf}%</code>)"
    else:
        call_txt = "⛔ <b>SKIP</b> <i>(Close to Par)</i>"

    bat_team = inn1["team"]
    bat_code = m["t1"] if (bat_team.lower() in m["t1"].lower() or m["t1"].lower() in bat_team.lower()) else m["t2"]
    slope = 0.65 if fmt == "ODI" else 1.25
    live_bat_prob = round(min(84.0, max(16.0, 50.0 + ((mid_p - adap_par) * slope))), 1)
    mom_line = _compute_momentum_shift(m, bat_code, live_bat_prob)
    mom_block = f"{mom_line}\n" if mom_line else ""

    if m.get("sniper_fired") and m.get("sniper_pick"):
        pick = m["sniper_pick"]
        pick_is_batting = (pick.lower() in bat_team.lower()) or (bat_team.lower() in pick.lower())
        on_track = (mid_p >= adap_par - 5) if pick_is_batting else (mid_p <= adap_par + 5)
        if on_track:
            status_box = f"<blockquote>📈 <b><u>Sniper Status: ON TRACK ✅</u></b> — <i>অ্যাক্সিলারেশন ধরে প্রজেক্টেড স্কোর (<code>{mid_p}</code> vs Par <code>{adap_par}</code>) <b>{esc(pick)}</b>-এর পক্ষেই আছে।</i></blockquote>"
        else:
            status_box = f"<blockquote>⚠️ <b><u>Sniper Status: BEHIND PAR ⚠️</u></b> — <i>প্রজেক্টেড স্কোর (<code>{mid_p}</code>) প্রত্যাশার চেয়ে ভিন্ন দিকে যাচ্ছে; <b>{esc(pick)}</b> চাপে আছে।</i></blockquote>"
    else:
        status_box = f"<blockquote>👀 <b><u>Sniper Status: WATCHING FOR BREAK SNIPER</u></b> — <i>প্রজেক্টেড স্কোর (<code>{mid_p}</code> vs Par <code>{adap_par}</code>) দেখে 1st Innings Break-এ সেকেন্ড চান্স ও ম্যানুয়াল অডস চেক করা হবে।</i></blockquote>"

    return (
        f"{_match_top_line(m)}\n"
        f"⚡ <b><u>{esc(stage_title)}</u> (<code>{prog_lbl}</code>)</b>\n"
        f"📊 <b>{esc(bat_team)}:</b> <code>{inn1['runs']}/{inn1['wickets']}</code> <code>({rate_lbl})</code> | Wickets in Hand: <code>{10 - inn1['wickets']}</code>\n"
        f"{mom_block}\n"
        f"<b><u>REVISED 1ST INNINGS ({end_lbl})</u></b>\n"
        f"• <b>Final Total:</b> Expected <code>{low_p}–{high_p}</code> ➔ {call_txt}\n"
        f"• <b>Session Line:</b> {_format_session_fair_line(mid_p, fair_m)}\n"
        f"• <b>Phase Read:</b> <i>{esc(accel_note)}</i>\n\n"
        f"{status_box}"
    )


def format_innings_break(m: dict, inn1: dict, odds: dict, weather: dict) -> tuple[str, dict]:
    fmt = m.get("format", "T20")
    actual_runs = inn1["runs"]
    target = actual_runs + 1

    if fmt == "HUNDRED":
        target_str = f"{target} in 100 balls"
        rrr_lbl = f"RPB {round(target / 100.0, 2)}"
        slope = 1.55
    elif fmt == "ODI":
        target_str = f"{target} in 50 ov"
        rrr_lbl = f"RRR {round(target / 50.0, 2)}"
        slope = 0.72
    else:
        target_str = f"{target} in 20 ov"
        rrr_lbl = f"RRR {round(target / 20.0, 2)}"
        slope = 1.45

    adap_venue_par = compute_adaptive_par(m["par_score"], weather["dew_tag"], fmt)
    blended_par = round((0.45 * actual_runs) + (0.55 * adap_venue_par))

    bat1_short = inn1["team"].lower()
    if bat1_short in m["t1"].lower() or m["t1"].lower() in bat1_short:
        defending_team, chasing_team = m["t1"], m["t2"]
    else:
        defending_team, chasing_team = m["t2"], m["t1"]

    par_gap = blended_par - target
    dew_boost = 4.5 if "High" in weather["dew_tag"] else (2.0 if "Moderate" in weather["dew_tag"] else 0.0)
    chase_prob = round(min(82.0, max(18.0, 50.0 + (par_gap * slope) + dew_boost)), 1)
    defend_prob = round(100.0 - chase_prob, 1)

    if chase_prob >= defend_prob:
        break_pick, break_prob = chasing_team, chase_prob
        reason_txt = f"টার্গেট (<code>{target}</code>) Adaptive Par (<code>{blended_par}</code>)-এর চেয়ে <code>{max(0, blended_par - target)}</code> রান কম, সাথে ২য় ইনিংসে {esc(weather['dew_tag'])}।"
        risk_txt = f"পাওয়ারপ্লেতে {esc(chasing_team)}-এর টপ-অর্ডার ধসে যাওয়া।"
    else:
        break_pick, break_prob = defending_team, defend_prob
        reason_txt = f"বোর্ডে বড় টার্গেট (<code>{target}</code>) যা Adaptive Par (<code>{blended_par}</code>)-এর চেয়ে <code>{target - blended_par}</code> রান বেশি।"
        risk_txt = f"শুরুতে {esc(chasing_team)} উইকেট না হারিয়ে দ্রুত রান তুলে ফেলা।"

    odds_str = (
        f"{esc(m['t1'])} <code>{odds['t1_odds']}</code> vs {esc(m['t2'])} <code>{odds['t2_odds']}</code>"
        if odds.get("odds_available") else "Feed Pending (Manual Check Ready)"
    )

    mom_line = _compute_momentum_shift(m, break_pick, break_prob)
    mom_block = f"{mom_line}\n" if mom_line else ""

    break_update = {"new_fire": False, "pick": break_pick, "prob": break_prob, "odds": None, "units": 0.0}
    min_break_odds = compute_min_target_odds(break_prob, target_ev=1.07)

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
            box_html = f"<blockquote>⚠️ <b><u>SNIPER WARNING:</u></b> <i>১ম ইনিংসের পর সমীকরণ ঘুরে গেছে ({reason_txt})। নতুন এন্ট্রি এড়িয়ে চলো।</i></blockquote>"
    else:
        pick_odds = (odds["t1_odds"] if break_pick == m["t1"] else odds["t2_odds"]) if odds.get("odds_available") else None
        if break_prob >= 62.0 and pick_odds and pick_odds >= min_break_odds:
            ev_b = round(((break_prob / 100.0) * pick_odds - 1.0) * 100.0, 1)
            break_update.update({"new_fire": True, "odds": pick_odds, "units": 1.0})
            winner_line = f"✅ <b><u>BREAK SNIPER FIRED: {esc(break_pick)} WIN @ {pick_odds}</u></b> (<code>{break_prob}%</code> | EV <code>+{ev_b}%</code>)"
            box_html = (
                f"<blockquote>🎯 <b><u>2ND-CHANCE BREAK SNIPER LOCKED: {esc(break_pick).upper()} WIN @ {pick_odds}</u> (<code>{break_prob}%</code> | <code>1.0u</code>)</b>\n"
                f"• <b>Why:</b> <i>{reason_txt}</i>\n"
                f"• <b>Risk:</b> <i>{risk_txt}</i></blockquote>"
            )
        elif break_prob >= 62.0 and not odds.get("odds_available"):
            winner_line = f"🟡 <b><u>MANUAL BREAK CHECK: {esc(break_pick)}</u></b> (<code>{break_prob}%</code>)"
            box_html = (
                f"<blockquote>🟡 <b><u>2ND-CHANCE MANUAL ODDS CHECK</u></b>\n"
                f"• <b>App-এ চেক কর:</b> যদি <b><u>{esc(break_pick).upper()} WIN @ {min_break_odds}+</u></b> থাকে ➔ ✅ <b>FIRE (<code>1.0u</code>)</b>\n"
                f"• <b>এর নিচে থাকলে:</b> ⛔ <b>SKIP</b>\n"
                f"• <b>Why:</b> <i>{reason_txt}</i></blockquote>"
            )
        else:
            winner_line = f"⚖️ <b>LEAN: {esc(break_pick)}</b> (<code>{break_prob}%</code>) — <i>No New Bet</i>"
            box_html = f"<blockquote>⛔ <b><u>NO BREAK BET</u> (<code>0.0u</code>):</b> <i>{reason_txt} তবে পর্যাপ্ত EV ভ্যালু না থাকায় স্কিপ করা হলো।</i></blockquote>"

    pp2_mid = round(target * (0.20 if fmt == "ODI" else (0.27 if fmt == "HUNDRED" else 0.30)))
    pp2_lbl = "10-Over PP" if fmt == "ODI" else ("25-Ball PP" if fmt == "HUNDRED" else "6-Over PP")

    h_odds = "✅" if odds.get("odds_available") else "🟡"
    msg = (
        f"{_match_top_line(m)}\n"
        f"🌗 <b><u>1ST INNINGS BREAK • DIRECT CALL</u></b>\n"
        f"<b>{esc(defending_team)} <code>{actual_runs}/{inn1['wickets']}</code> (<code>{inn1['overs']} ov</code>)</b>\n"
        f"Target: <b><u>{esc(chasing_team)} need {target_str}</u></b> <code>({rrr_lbl})</code>\n\n"
        f"🏟️ <b>Pitch &amp; Dew:</b> Adaptive Par <code>{blended_par}</code> • <i>Dew Spread <code>{weather['dew_spread']}°C</code> ({esc(weather['dew_tag'])})</i>\n"
        f"📊 <b>Match Winner Odds:</b> {odds_str}\n"
        f"{mom_block}\n"
        f"<b><u>DIRECT CALLS (2nd Innings)</u></b>\n"
        f"• <b>Match Winner:</b> {winner_line}\n"
        f"• <b>2nd Inn {pp2_lbl}:</b> {_format_session_fair_line(pp2_mid, 4)}\n\n"
        f"{box_html}\n\n"
        f"Health: Weather ✅ | Squad ✅ | Odds {h_odds}"
    )
    return msg, break_update


def format_second_innings_chase(m: dict, inn1: dict, inn2: dict, weather: dict) -> str:
    fmt = m.get("format", "T20")
    target = inn1["runs"] + 1
    runs_now = inn2["runs"]
    wkts_now = inn2["wickets"]
    bowled, total_balls = _overs_to_balls(inn2["overs"], fmt)
    balls_rem = max(1, total_balls - bowled)
    runs_needed = max(0, target - runs_now)

    crr = round((runs_now / max(1, bowled)) * 6.0, 2)
    rrr = round((runs_needed / balls_rem) * 6.0, 2)

    chasing_team = inn2["team"]
    defending_team = inn1["team"]

    prog = bowled / total_balls
    wkt_surplus = (prog * 5.0) - wkts_now
    launchpad_bonus = max(-8.0, min(8.0, wkt_surplus * 2.4))

    rate_weight = 5.0 if fmt == "ODI" else 6.0
    rate_edge = (crr - rrr) * rate_weight
    wkt_penalty = wkts_now * 4.5
    dew_bonus = 4.0 if "High" in weather["dew_tag"] else 0.0
    chase_prob = round(min(90.0, max(10.0, 54.0 + rate_edge - wkt_penalty + launchpad_bonus + dew_bonus)), 1)
    defend_prob = round(100.0 - chase_prob, 1)

    if chase_prob >= 64.0:
        session_call = f"✅ <b><u>CHASE FAVORED: {esc(chasing_team)}</u></b> (<code>{chase_prob}%</code>)"
    elif defend_prob >= 64.0:
        session_call = f"✅ <b><u>DEFEND FAVORED: {esc(defending_team)}</u></b> (<code>{defend_prob}%</code>)"
    else:
        session_call = f"⚖️ <b>TIGHT CHASE:</b> {esc(chasing_team)} <code>{chase_prob}%</code> vs {esc(defending_team)} <code>{defend_prob}%</code>"

    chase_code = m["t1"] if (chasing_team.lower() in m["t1"].lower() or m["t1"].lower() in chasing_team.lower()) else m["t2"]
    mom_line = _compute_momentum_shift(m, chase_code, chase_prob)
    mom_block = f"{mom_line}\n" if mom_line else ""

    if launchpad_bonus >= 3.5 and crr < rrr:
        pace_note = "🚀 হাতে যথেষ্ট উইকেট থাকায় শেষ ওভারে অ্যাক্সিলারেশন করে চেজ ধরার ভালো সুযোগ আছে।"
    elif wkts_now >= 4:
        pace_note = "⚠️ মিডল অর্ডার চাপে—আর ১–২ উইকেট পড়লেই চেজ থেমে যেতে পারে।"
    else:
        pace_note = "⚖️ চেজিং গতি ও উইকেট ব্যালেন্সড আছে।"

    if m.get("sniper_fired") and m.get("sniper_pick"):
        pick = m["sniper_pick"]
        pick_chasing = (pick.lower() in chasing_team.lower()) or (chasing_team.lower() in pick.lower())
        live_pick_prob = chase_prob if pick_chasing else defend_prob
        if live_pick_prob >= 55.0:
            box_html = f"<blockquote>📈 <b><u>2ND-INNINGS SNIPER STATUS: ON TRACK ✅</u></b> — <i><b>{esc(pick)}</b> এখন <code>{live_pick_prob}%</code> চান্সে এগিয়ে (CRR <code>{crr}</code> vs RRR <code>{rrr}</code>)।</i></blockquote>"
        else:
            box_html = f"<blockquote>⚠️ <b><u>2ND-INNINGS SNIPER ALERT ⚠️</u></b> — <i>সমীকরণ চাপে পড়েছে (CRR <code>{crr}</code> vs RRR <code>{rrr}</code>); <b>{esc(pick)}</b>-এর চান্স কমে <code>{live_pick_prob}%</code>।</i></blockquote>"
    else:
        box_html = f"<blockquote>📊 <b><u>LIVE CHASE PULSE</u>:</b> <i>{esc(chasing_team)}-এর জয়ের জন্য শেষ <code>{balls_rem}</code> বলে <code>{runs_needed}</code> রান দরকার (RRR <code>{rrr}</code>)।</i></blockquote>"

    prog_lbl = f"{bowled} BALLS" if fmt == "HUNDRED" else f"{inn2['overs']} OV"
    return (
        f"{_match_top_line(m)}\n"
        f"🔥 <b><u>2ND INNINGS CHASE RADAR</u> (<code>{prog_lbl}</code>)</b>\n"
        f"📊 <b>{esc(chasing_team)}:</b> <code>{runs_now}/{wkts_now}</code> | Target: <code>{target}</code>\n"
        f"📉 <b>Equation:</b> Need <code>{runs_needed}</code> off <code>{balls_rem}</code> balls <code>(CRR {crr} | RRR {rrr})</code>\n"
        f"{mom_block}\n"
        f"<b><u>2ND INNINGS LIVE READ</u></b>\n"
        f"• <b>Momentum:</b> {session_call}\n"
        f"• <b>Wickets in Hand:</b> <code>{10 - wkts_now}</code> wickets | <i>{esc(pace_note)}</i>\n\n"
        f"{box_html}"
    )


def format_test_update(m: dict, center: dict, weather: dict, event_title: str) -> str:
    innings = center.get("innings", [])
    status = center.get("status") or "Test Match In Progress"
    score_lines = [
        f"• <b>Inn {i} ({esc(inn['team'])}):</b> <code>{inn['runs']}/{inn['wickets']} ({inn['overs']} ov)</code>"
        for i, inn in enumerate(innings, 1)
    ]
    scores_block = "\n".join(score_lines) if score_lines else "<i>Scorecard updating...</i>"

    lead_note = f"<i>{esc(status)}</i>"
    if len(innings) == 2:
        diff = innings[1]["runs"] - innings[0]["runs"]
        if diff >= 0:
            lead_note = f"<b>{esc(innings[1]['team'])}</b> এগিয়ে আছে <code>+{diff}</code> রানে।"
        else:
            lead_note = f"<b>{esc(innings[0]['team'])}</b> এগিয়ে আছে <code>+{abs(diff)}</code> রানে।"
    elif len(innings) >= 3:
        t_a = innings[0]["team"]
        sum_a = sum(inn["runs"] for inn in innings if inn["team"] == t_a)
        sum_b = sum(inn["runs"] for inn in innings if inn["team"] != t_a)
        if len(innings) == 3:
            target_est = max(1, (sum_a - sum_b) + 1) if innings[2]["team"] == t_a else max(1, (sum_b - sum_a) + 1)
            lead_note = f"বর্তমান লিড/সম্ভাব্য টার্গেট: <code>{target_est}</code> রান ({esc(status)})।"
        else:
            chasing = innings[3]["team"]
            chasing_tot = sum_a if chasing == t_a else sum_b
            opp_tot = sum_b if chasing == t_a else sum_a
            need = max(0, (opp_tot - chasing_tot) + 1)
            lead_note = f"🎯 <b>4th Innings Chase:</b> <b>{esc(chasing)}</b>-এর জয়ের জন্য আরও <code>{need}</code> রান দরকার (হাতে <code>{10 - innings[3]['wickets']}</code> উইকেট)।"

    return (
        f"{_match_top_line(m)}\n"
        f"🏟️ <b><u>TEST MATCH • {esc(event_title)}</u></b>\n"
        f"<i>{esc(m['venue'])}</i> • 5-Day Rain Risk: <code>{weather.get('test_rain_days', 0)}/5</code> days\n\n"
        f"<b><u>INNINGS SCORECARD</u></b>\n"
        f"{scores_block}\n\n"
        f"<blockquote>📊 <b><u>MATCH PULSE:</u></b> {lead_note}</blockquote>"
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
        elif "won" in st_low or "draw" in st_low:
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
        f"{_match_top_line(m)}\n"
        f"🏁 <b><u>MATCH ENDED • A+ SNIPER REVIEW</u></b>\n"
        f"🏆 <b>Result:</b> <i>{esc(status)}</i>\n"
        f"📊 {score_line}\n\n"
        f"<b><u>SNIPER CALLS</u></b>\n"
        f"{call_line}\n\n"
        f"<blockquote>📈 <b><u>RECORD:</u></b> <code>{ledger['wins']}W - {ledger['losses']}L</code> | <b>Accuracy:</b> <code>{acc}%</code> | <b>Net:</b> <code>{net_sign}{ledger['net_units']:.2f}u</code> <i>(Capital Saved on <code>{ledger['dropped']}</code> Dropped Games)</i></blockquote>"
    )
