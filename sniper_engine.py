import html
import requests
from config import (
    TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID,
    MIN_MODEL_PROB, MIN_VALUE_EDGE, SESSION_PROB_CAP
)

OOS_TARGET_MATCHES = 30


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
    if len(message_html) > 4050:
        message_html = message_html[:4000] + "\n<i>...(truncated)</i>"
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
    min_b_plus_odds = compute_min_target_odds(fav_prob, target_ev=1.035)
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
        elif gate1_pass and gate2_pass and ev_pct >= 3.5 and decimal_odds >= 1.40 and steam_delta >= 0:
            gate3_pass = True
            tier = "B+"
            units = 0.5
            g3_note = f"Standard Value Edge (B+)—Model <code>{fav_prob}%</code> vs Market <code>{market_prob}% @ {decimal_odds}</code> (EV <code>+{ev_pct}%</code>)।"
        elif gate1_soft and gate2_pass and ev_pct >= 9.0 and decimal_odds >= 1.45 and steam_delta >= 0:
            gate3_pass = True
            tier = "B+"
            units = 0.5
            g3_note = f"নিউট্রাল পিচে মার্কেট ওভার-রিঅ্যাকশন ভ্যালু—Model <code>{fav_prob}% @ {decimal_odds}</code> (EV <code>+{ev_pct}%</code>)।"
        elif gate2_pass and decimal_odds <= 1.38 and fav_prob >= 70.0:
            dip_entry = True
            tier = "DIP"
            g3_note = f"হেভি ফেভারিট অডস খুব কম (<code>@{decimal_odds}</code>, EV <code>{ev_pct:+}%</code>)—প্রি-ম্যাচ এড়িয়ে লাইভ ডিপ টার্গেট <code>{dip_target_odds}+</code>।"
        else:
            steam_warn = " (উল্টোদিকে ভারী Drift সনাক্ত)" if steam_delta < 0 else ""
            g3_note = f"EV অপর্যাপ্ত (Model <code>{fav_prob}%</code> vs Market <code>{market_prob}% @ {decimal_odds}</code>, EV <code>{ev_pct:+}%</code>; B+ দরকার <code>{min_b_plus_odds}+</code> / A+ <code>{min_target_odds}+</code>){steam_warn}।"
    else:
        if gate1_pass and gate2_pass and fav_prob >= 54.0:
            manual_check = True
            tier = "MANUAL"
            g3_note = f"API-তে লাইভ অডস নেই—ম্যানুয়াল চেক চালু (B+ <code>0.5u</code> @ <code>{min_b_plus_odds}+</code> | A+ <code>1.0u</code> @ <code>{min_target_odds}+</code>)।"
        else:
            g3_note = "লাইভ অডস ফিড নেই এবং টস/প্রোবাবিলিটি শর্ত অপূর্ণ থাকায় স্কিপ।"

    fired = tier in ("A+", "B+")

    if tier == "A+":
        why_txt = f"৩টি গেট ও হাই EV (+{ev_pct}%) পাস করেছে—{g1_note}"
    elif tier == "B+":
        why_txt = f"ভ্যালু এজ (EV +{ev_pct}%) সনাক্ত হওয়ায় 0.5u স্ট্যান্ডার্ড B+ স্নাইপার অন করা হয়েছে।"
    elif tier == "MANUAL":
        why_txt = f"Gate 1 ও Gate 2 পাস করেছে ({fav_team} {fav_prob}%), তাই অ্যাপে চেক করার জন্য ম্যানুয়াল B+/A+ টার্গেট অডস দেওয়া হলো।"
    elif tier == "DIP":
        why_txt = f"{fav_team} ({fav_prob}%) শক্তিশালী হলেও প্রি-ম্যাচ অডস (@{decimal_odds}) খুব কম। লাইভে শুরুতে ১–২ উইকেট পড়ে অডস {dip_target_odds}+ হলে এন্ট্রি নেওয়ার প্ল্যান।"
    elif not gate1_pass and not gate1_soft:
        next_step = "ইনিংস শেষে বা Stumps-এ" if fmt == "TEST" else "1st Innings Break-এ"
        why_txt = f"Gate 1 (Toss Trigger) ফেইল—{g1_note} এখন কোনো বেট নেই, সরাসরি {next_step} নতুন কল আসবে।"
    elif not gate2_pass:
        why_txt = f"Gate 2 (Playing XI Shock) ফেইল—{g2_note} মূলধন বাঁচাতে স্কিপ।"
    else:
        why_txt = f"Gate 3 (EV Value) ফেইল—মার্কেট অডসে পর্যাপ্ত ভ্যালু নেই (EV {ev_pct:+}%, B+ দরকার {min_b_plus_odds}+ / A+ {min_target_odds}+)।"

    return {
        "fired": fired, "tier": tier, "manual_check": manual_check,
        "dip_entry": dip_entry, "dip_target_odds": dip_target_odds,
        "min_target_odds": min_target_odds, "min_b_plus_odds": min_b_plus_odds,
        "pick": fav_team,
        "fav_prob": fav_prob, "t1_model": t1_model, "t2_model": t2_model,
        "draw_model": draw_model, "market_prob": market_prob,
        "decimal_odds": decimal_odds, "edge": edge, "ev_pct": ev_pct,
        "steam_pct": steam_pct, "units": units,
        "g1": gate1_pass, "g1_soft": gate1_soft, "g2": gate2_pass, "g3": gate3_pass,
        "g1_note": g1_note, "g2_note": g2_note, "g3_note": g3_note,
        "why": why_txt, "risk": ai_data.get("key_risk", "শুরুতে দ্রুত উইকেট হারানো।")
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


def _is_same_team(a: str, b: str, m: dict) -> bool:
    a_l, b_l = (a or "").strip().lower(), (b or "").strip().lower()
    if not a_l or not b_l:
        return False
    if a_l == b_l:
        return True
    t1_set = {(m.get("t1") or "").lower(), (m.get("t1_full") or "").lower()}
    t2_set = {(m.get("t2") or "").lower(), (m.get("t2_full") or "").lower()}
    if (a_l in t1_set and b_l in t1_set) or (a_l in t2_set and b_l in t2_set):
        return True
    if (m.get("t1_full") and m["t1_full"].lower() in a_l and b_l in t1_set) or (
        m.get("t1_full") and m["t1_full"].lower() in b_l and a_l in t1_set
    ):
        return True
    if (m.get("t2_full") and m["t2_full"].lower() in a_l and b_l in t2_set) or (
        m.get("t2_full") and m["t2_full"].lower() in b_l and a_l in t2_set
    ):
        return True
    return False


def _lab_pick_str(team: str, side: str) -> str:
    tag_map = {"EDGE": "Edge", "NEED": "Need"}
    tag = tag_map.get(side, "Pick")
    t = (team or "TBA").strip().replace("-", "")[:4]
    return f"{t} ({tag})"


def _build_toss_lab_block(m: dict, weather: dict, ai: dict) -> str:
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

    spread = float(weather.get("dew_spread", 3.5) or 3.5)
    dew_tag = weather.get("dew_tag", "Moderate Dew")
    chase_pct = int(m.get("chase_pct", 54))
    if fmt == "TEST":
        dyn_swing = 4.5 if weather.get("test_rain_days", 0) <= 1 else 2.5
    else:
        dew_factor = 3.5 if "High" in dew_tag else (1.5 if "Moderate" in dew_tag else 0.0)
        dyn_swing = round(max(1.5, min(8.5, abs(chase_pct - 50) * 0.35 + dew_factor)), 1)

    m["toss_lab_is_league"] = is_league
    m["toss_lab_dew"] = spread
    m["toss_lab_swing"] = dyn_swing

    border = "+--------+---------+-------------+"

    def _row(c1: str, c2: str, c3: str) -> str:
        return f"| {c1:<6} |{c2:^9}|{c3:^13}|"

    if is_league:
        lab_header = "🧪 TOSS LAB • [LEAGUE • 4-RULE STAR]"
        m1_label, m1_data = "M1 Dew", f"{spread:.1f}°C"
        if spread < 8.0:
            m1_side, m1_team = "NEED", needs_team
            r1_txt = f"• <b>M1 Dew:</b> ৮°C-এর কম ➔ <b>{esc(m1_team)} (Need)</b>"
        else:
            m1_side, m1_team = "EDGE", edge_team
            r1_txt = f"• <b>M1 Dew:</b> ৮°C বা বেশি ➔ <b>{esc(m1_team)} (Edge)</b>"

        m2_label, m2_data = "M2 Swg", f"+{dyn_swing:.1f}%"
        if dyn_swing < 2.0:
            m2_side, m2_team = "NEED", needs_team
            r2_txt = f"• <b>M2 Swg:</b> ২%-এর কম ➔ <b>{esc(m2_team)} (Need)</b>"
        else:
            m2_side, m2_team = "EDGE", edge_team
            r2_txt = f"• <b>M2 Swg:</b> ২% বা বেশি ➔ <b>{esc(m2_team)} (Edge)</b>"

        m1_pick = _lab_pick_str(m1_team, m1_side)
        m2_pick = _lab_pick_str(m2_team, m2_side)
        is_ds = _is_same_team(m1_team, m2_team, m)

        m["toss_lab_raw_pick"] = m1_team
        m["toss_lab_is_watch"] = False

        if is_ds and spread < 8.0:
            stars_lbl = "⭐⭐⭐⭐⭐ A+ Low-Dew DS"
            m["toss_lab_pick"] = m1_team
            m["toss_lab_cat"] = "LG_C1"
            m["toss_lab_stars"] = stars_lbl
            m["toss_lab_tier"] = "A+"
            sync_line = f"STATUS ➔ {stars_lbl}: {m1_team}"
        elif is_ds and spread >= 12.0:
            stars_lbl = "⭐⭐⭐⭐⭐ A+ Dry-Air DS"
            m["toss_lab_pick"] = m1_team
            m["toss_lab_cat"] = "LG_C2"
            m["toss_lab_stars"] = stars_lbl
            m["toss_lab_tier"] = "A+"
            sync_line = f"STATUS ➔ {stars_lbl}: {m1_team}"
        elif not is_ds:
            stars_lbl = "⭐⭐⭐ Split (Low Stake)"
            m["toss_lab_pick"] = m1_team
            m["toss_lab_cat"] = "LG_C3"
            m["toss_lab_stars"] = stars_lbl
            m["toss_lab_tier"] = "SPLIT"
            sync_line = f"STATUS ➔ {stars_lbl}: {m1_team} (M1)"
        else:
            stars_lbl = "⛔ SKIP (Transition 8-11.9°C)"
            m["toss_lab_pick"] = "SKIP"
            m["toss_lab_cat"] = "LG_C4_SKIP"
            m["toss_lab_stars"] = stars_lbl
            m["toss_lab_tier"] = "SKIP"
            sync_line = f"STATUS ➔ {stars_lbl}"

        table_lines = [
            lab_header, border, _row("Method", "Data", "Pick"), border,
            _row(m1_label, m1_data, m1_pick), _row(m2_label, m2_data, m2_pick),
            border, sync_line
        ]
        pre_box = f"<pre>{esc(chr(10).join(table_lines))}</pre>"
        reasons_block = f"{r1_txt}\n{r2_txt}"
    else:
        lab_header = "🧪 TOSS LAB • [INTL TEST • 5-RULE STAR]" if fmt == "TEST" else "🧪 TOSS LAB • [INTL • 5-RULE STAR]"
        odds_available = bool(
            (m.get("pre_toss_t1_odds") and m.get("pre_toss_t2_odds"))
            or (m.get("open_t1_odds") and m.get("open_t2_odds"))
        )
        odds_tag = "Verified" if odds_available else "Pending"

        if dyn_swing < 4.0:
            m1_side, m1_team = "NEED", needs_team
            side_lbl = "Need"
            rule_txt = f"• <b>M1 Swg:</b> ৪%-এর কম ➔ <b>{esc(m1_team)} (Need)</b> | Dew: <code>{spread:.1f}°C</code> | Odds: <code>{odds_tag}</code>"
        else:
            m1_side, m1_team = "EDGE", edge_team
            side_lbl = "Edge"
            rule_txt = f"• <b>M1 Swg:</b> ৪% বা বেশি ➔ <b>{esc(m1_team)} (Edge)</b> | Dew: <code>{spread:.1f}°C</code> | Odds: <code>{odds_tag}</code>"

        m["toss_lab_raw_pick"] = m1_team
        m["toss_lab_is_watch"] = False

        if dyn_swing >= 2.5 and (fmt != "TEST" or odds_available):
            stars_lbl = "⭐⭐⭐⭐⭐ A+ Core"
            m["toss_lab_pick"] = m1_team
            m["toss_lab_cat"] = "INTL_C1"
            m["toss_lab_stars"] = stars_lbl
            m["toss_lab_tier"] = "A+"
            m1_pick = _lab_pick_str(m1_team, m1_side)
            tier_line = f"STATUS ➔ {stars_lbl}: {m1_team} ({side_lbl})"
        elif fmt == "TEST" and not odds_available:
            stars_lbl = "⛔ SKIP (No-Odds TEST)"
            m["toss_lab_pick"] = "SKIP"
            m["toss_lab_cat"] = "INTL_C5_SKIP"
            m["toss_lab_stars"] = stars_lbl
            m["toss_lab_tier"] = "SKIP"
            m1_pick = "SKIP (TEST)"
            tier_line = f"STATUS ➔ {stars_lbl}"
        elif odds_available:
            stars_lbl = "⭐⭐⭐⭐ Odds Verified"
            m["toss_lab_pick"] = m1_team
            m["toss_lab_cat"] = "INTL_C2"
            m["toss_lab_stars"] = stars_lbl
            m["toss_lab_tier"] = "STD"
            m1_pick = _lab_pick_str(m1_team, m1_side)
            tier_line = f"STATUS ➔ {stars_lbl}: {m1_team} ({side_lbl})"
        elif dyn_swing >= 1.9:
            stars_lbl = "⭐⭐⭐ Mid-Swing"
            m["toss_lab_pick"] = m1_team
            m["toss_lab_cat"] = "INTL_C3"
            m["toss_lab_stars"] = stars_lbl
            m["toss_lab_tier"] = "STD"
            m1_pick = _lab_pick_str(m1_team, m1_side)
            tier_line = f"STATUS ➔ {stars_lbl}: {m1_team} ({side_lbl})"
        elif spread >= 8.0:
            stars_lbl = "⭐⭐ Dry-Need (Watch)"
            m["toss_lab_pick"] = m1_team
            m["toss_lab_cat"] = "INTL_C4_WATCH"
            m["toss_lab_stars"] = stars_lbl
            m["toss_lab_tier"] = "WATCH"
            m["toss_lab_is_watch"] = True
            m1_pick = _lab_pick_str(m1_team, m1_side)
            tier_line = f"STATUS ➔ {stars_lbl}: {m1_team} ({side_lbl})"
        else:
            stars_lbl = "⛔ SKIP (Low-Swg & Dew<8°C)"
            m["toss_lab_pick"] = "SKIP"
            m["toss_lab_cat"] = "INTL_C5_SKIP"
            m["toss_lab_stars"] = stars_lbl
            m["toss_lab_tier"] = "SKIP"
            m1_pick = "SKIP (50/50)"
            tier_line = f"STATUS ➔ {stars_lbl}"

        table_lines = [
            lab_header, border, _row("Method", "Data", "Pick"), border,
            _row("M1 Swg", f"+{dyn_swing:.1f}%", m1_pick),
            border, tier_line
        ]
        pre_box = f"<pre>{esc(chr(10).join(table_lines))}</pre>"
        reasons_block = rule_txt

    rules_box = (
        "<blockquote expandable>📖 <b>TOSS LAB 9-RULE STAR SYSTEM (LOCKED FOR 30 GAMES)</b>\n"
        "• <b>INTL (M1 Swg: &lt;4% Need, ≥4% Edge):</b> 5★ A+ Core (Swg≥2.5% LO/Odds) | 4★ Odds Ver. | 3★ Mid-Swg (1.9–2.4%) | 2★ Watch (Dew≥8°C) | ⛔ SKIP (No-Odds TEST বা ≤1.8% &amp; Dew&lt;8°C)\n"
        "• <b>LEAGUE (M1 Dew 8°C | M2 Swg 2%):</b> 5★ Low-Dew DS (&lt;8°C) | 5★ Dry-Air DS (≥12°C) | 3★ Split (Low Stake) | ⛔ SKIP (DS 8–11.9°C)</blockquote>"
    )
    return f"{pre_box}\n{reasons_block}\n{rules_box}"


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
    m["had_live_odds"] = bool(odds.get("odds_available"))
    m["had_xi_at_toss"] = bool(center.get("xi_t1") or center.get("xi_t2"))

    if t_win:
        m["actual_toss_winner"] = t_win
        m["actual_toss_decision"] = (center.get("toss_decision") or "").upper()
        if center.get("toss_inferred"):
            toss_str = f"{esc(t_win)} batting first <i>(Auto-Confirmed from Live Play)</i>"
        else:
            toss_str = f"{esc(t_win)} won &amp; chose to <b><u>{esc(center['toss_decision']).upper()}</u></b>"
    else:
        toss_str = "Toss Delayed / Pending on Feed"

    audit_line = ""
    if t_win:
        parts = []
        lab_pick = m.get("toss_lab_pick") or ""
        raw_pick = m.get("toss_lab_raw_pick") or lab_pick
        stars_tag = m.get("toss_lab_stars") or ""

        if lab_pick == "SKIP":
            would_hit = _is_same_team(t_win, raw_pick, m) if raw_pick and raw_pick != "SKIP" else False
            m["toss_lab_outcome"] = "SKIP_WOULD_HIT" if would_hit else "SKIP_SAVED"
            skip_note = "🛡️ Saved Loss" if not would_hit else "⚪ Would-be Hit"
            parts.append(f"🧪 <b>Toss Lab:</b> ⛔ SKIP ({skip_note})")
        elif lab_pick:
            lab_ok = _is_same_team(t_win, lab_pick, m)
            if m.get("toss_lab_is_watch"):
                m["toss_lab_outcome"] = "WATCH_HIT" if lab_ok else "WATCH_MISS"
                parts.append(f"🧪 <b>Watch ({esc(lab_pick)}):</b> {'✅ HIT' if lab_ok else '❌ MISS'}")
            else:
                m["toss_lab_outcome"] = "HIT" if lab_ok else "MISS"
                parts.append(f"🧪 <b>Toss Lab ({esc(lab_pick)}):</b> {'✅ HIT' if lab_ok else '❌ MISS'}")

        fav_target = ai.get("favored_team") or m.get("pre_toss_fav") or ""
        if fav_target:
            fav_ok = _is_same_team(t_win, fav_target, m)
            parts.append(f"🎯 <b>Match Fav ({esc(fav_target)}):</b> {'✅ HIT' if fav_ok else '❌ MISS'}")

        if parts:
            star_prefix = f" [{esc(stars_tag)}]" if stars_tag else ""
            audit_line = f"\n" + " | ".join(parts) + star_prefix

    if fmt == "TEST":
        return (
            f"{_match_top_line(m)}\n"
            f"🪙 <b><u>TEST MATCH • CONFIRMED TOSS</u></b>\n"
            f"━━━━━━━━━━━━━━━━━━\n"
            f"📢 <b>Toss:</b> {toss_str}{audit_line}\n"
            f"🏟️ <i>{esc(m['venue'])}</i> • 5-Day Rain Risk: <code>{weather.get('test_rain_days', 0)}/5</code> days\n\n"
            f"<blockquote>📊 <i>টেস্ট ম্যাচে শুধু টস ও ইনিংস/স্টাম্পস আপডেট চালু থাকবে।</i></blockquote>"
        )

    if odds.get("odds_available"):
        src_lbl = odds.get("source", "Live")
        odds_str = f"{esc(m['t1'])} <code>{odds['t1_odds']}</code> vs {esc(m['t2'])} <code>{odds['t2_odds']}</code> <i>({esc(src_lbl)})</i>"
        if abs(gate.get("steam_pct", 0.0)) >= 1.5:
            st_lbl = f"🔥 +{gate['steam_pct']}% Steam" if gate["steam_pct"] > 0 else f"📉 {gate['steam_pct']}% Drift"
            odds_str += f" ({st_lbl})"
    else:
        odds_str = "Feed Pending (Manual Check Ready)"

    model_str = f"<code>{gate['t1_model']}%</code> vs <code>{gate['t2_model']}%</code>"
    adap_par = compute_adaptive_par(m["par_score"], weather["dew_tag"], fmt)

    g1_tag = "✅ <b>PASSED</b>" if gate["g1"] else ("🟡 <b>NEUTRAL</b>" if gate.get("g1_soft") else "❌ <b>MISSED</b>")
    g2_tag = "✅ <b>PASSED</b>" if gate["g2"] else "❌ <b>FAILED</b>"
    g3_tag = "✅ <b>PASSED</b>" if gate["g3"] else ("🟡 <b>MANUAL CHECK</b>" if gate["manual_check"] else ("🔵 <b>DIP WATCH</b>" if gate.get("dip_entry") else "❌ <b>FAILED</b>"))

    if fmt == "ODI":
        pp10, mid25 = round(adap_par * 0.19), round(adap_par * 0.46)
        u_margin = 10
        sess_tbl = (
            f"Session | Fair | UNDER | OVER\n"
            f"--------+------+-------+------\n"
            f"10 Ov   | {pp10:<4} | {pp10+4:<4}+ | {pp10-4:<4}-\n"
            f"25 Ov   | {mid25:<4} | {mid25+7:<4}+ | {mid25-7:<4}-\n"
            f"50 Ov   | {adap_par:<4} | {adap_par+u_margin:<4}+ | {adap_par-u_margin:<4}-"
        )
    elif fmt == "HUNDRED":
        pp25, mid50 = round(adap_par * 0.26), round(adap_par * 0.49)
        u_margin = 6
        sess_tbl = (
            f"Session  | Fair | UNDER | OVER\n"
            f"---------+------+-------+------\n"
            f"25 Balls | {pp25:<4} | {pp25+3:<4}+ | {pp25-3:<4}-\n"
            f"50 Balls | {mid50:<4} | {mid50+4:<4}+ | {mid50-4:<4}-\n"
            f"100 Ball | {adap_par:<4} | {adap_par+u_margin:<4}+ | {adap_par-u_margin:<4}-"
        )
    else:
        pp6, ov10 = round(adap_par * 0.29), round(adap_par * 0.48)
        u_margin = 7
        sess_tbl = (
            f"Session | Fair | UNDER | OVER\n"
            f"--------+------+-------+------\n"
            f"06 Ov   | {pp6:<4} | {pp6+4:<4}+ | {pp6-4:<4}-\n"
            f"10 Ov   | {ov10:<4} | {ov10+5:<4}+ | {ov10-5:<4}-\n"
            f"20 Ov   | {adap_par:<4} | {adap_par+u_margin:<4}+ | {adap_par-u_margin:<4}-"
        )

    m["pre_session_fair"] = adap_par
    m["pre_session_under"] = adap_par + u_margin
    m["pre_session_over"] = max(1, adap_par - u_margin)

    session_block = (
        f"📈 <b><u>1ST INNINGS SESSION RADAR</u></b> <i>(Model Math • Conf: 58%)</i>\n"
        f"<pre>{sess_tbl}</pre>\n"
        f"<i>নোট: অ্যাপের লাইন টার্গেটের ভেতর থাকলে ভ্যালু আছে; ৩.৫+ ওভারে হাই-সিওরিটি (৭০–৭৮%) আপডেট আসবে।</i>"
    )

    tier = gate.get("tier", "DROP")
    if tier == "A+":
        call_box = (
            f"<blockquote>🎯 <b><u>A+ SNIPER FIRED (HIGH SURETY): {esc(gate['pick']).upper()} WIN @ {gate['decimal_odds']}</u></b>\n"
            f"• <b>Stats:</b> Model <code>{gate['fav_prob']}%</code> | EV <code>+{gate['ev_pct']}%</code> | Stake <code>{gate['units']}u</code>\n"
            f"• <b>Why:</b> <i>{esc(gate['why'])}</i>\n"
            f"• <b>Risk:</b> <i>{esc(gate['risk'])}</i></blockquote>"
        )
    elif tier == "B+":
        call_box = (
            f"<blockquote>🟢 <b><u>B+ VALUE SNIPER: {esc(gate['pick']).upper()} WIN @ {gate['decimal_odds']}</u> (<code>{gate['fav_prob']}%</code> | EV <code>+{gate['ev_pct']}%</code> | <code>{gate['units']}u</code>)</b>\n"
            f"• <b>Why:</b> <i>{esc(gate['why'])}</i></blockquote>"
        )
    elif tier == "MANUAL":
        b_odds = gate.get("min_b_plus_odds", gate["min_target_odds"])
        a_odds = gate["min_target_odds"]
        call_box = (
            f"<blockquote>🟡 <b><u>MANUAL ODDS CHECK (GATE 1 &amp; 2 PASSED)</u></b>\n"
            f"• <b>B+ Standard (<code>0.5u</code>):</b> App-এ <b><u>{esc(gate['pick']).upper()} WIN @ {b_odds}+</u></b> থাকলে (EV +3.5%+)\n"
            f"• <b>A+ Sniper (<code>1.0u</code>):</b> App-এ <b><u>{esc(gate['pick']).upper()} WIN @ {a_odds}+</u></b> থাকলে (EV +7.0%+)\n"
            f"• <b>এর নিচে থাকলে:</b> ⛔ <b>SKIP</b></blockquote>"
        )
    elif tier == "DIP":
        call_box = (
            f"<blockquote>🔵 <b><u>HEAVY FAVORITE • LIVE DIP-ENTRY PLAN</u> (<code>0.0u</code> Pre-Match)</b>\n"
            f"• <b>Live Target:</b> পাওয়ারপ্লেতে উইকেট পড়ে অডস <b><u>{gate['dip_target_odds']}+</u></b> হলে ➔ ✅ <b>DIP ENTRY (<code>1.0u</code>)</b></blockquote>"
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
        f"🪙 <b><u>CONFIRMED TOSS • MATCH SNIPER</u></b>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"📢 <b>Toss:</b> {toss_str}{audit_line}\n"
        f"👥 <b>Squad Audit:</b> <i>{esc(ai['squad_audit'])}</i>\n"
        f"📊 <b>Odds:</b> {odds_str} | Model: {model_str}\n\n"
        f"🛡️ <b><u>3-GATE VERIFICATION</u></b>\n"
        f"• <b>Gate 1 (Toss):</b> {g1_tag} — <i>{esc(gate['g1_note'])}</i>\n"
        f"• <b>Gate 2 (Squad):</b> {g2_tag} — <i>{esc(gate['g2_note'])}</i>\n"
        f"• <b>Gate 3 (Odds/EV):</b> {g3_tag} — {gate['g3_note']}\n\n"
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
    bet_call = "SKIP"
    bet_line = None
    bet_conf = 0.0
    if gap >= gap_thr:
        bet_conf = min(SESSION_PROB_CAP, round(63.0 + (gap * (0.4 if fmt == "ODI" else 0.7)), 1))
        bet_call = "UNDER"
        bet_line = round(adap_par - 1.5, 1)
        call_txt = f"✅ <b><u>BET: UNDER {bet_line}</u></b> (<code>{bet_conf}%</code>)"
    elif gap <= -gap_thr:
        bet_conf = min(SESSION_PROB_CAP, round(63.0 + (abs(gap) * (0.4 if fmt == "ODI" else 0.7)), 1))
        bet_call = "OVER"
        bet_line = round(adap_par + 1.5, 1)
        call_txt = f"✅ <b><u>BET: OVER {bet_line}</u></b> (<code>{bet_conf}%</code>)"
    else:
        call_txt = "⛔ <b>SKIP</b> <i>(Close to Par)</i>"

    m.setdefault("session_bets", []).append({
        "stage": stage_title,
        "overs": inn1["overs"],
        "call": bet_call,
        "line": bet_line,
        "conf": bet_conf,
        "proj_mid": mid_p,
        "adap_par": adap_par
    })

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

    m["inn1_actual_runs"] = actual_runs
    m["inn1_actual_wkts"] = inn1["wickets"]
    m["inn1_actual_overs"] = inn1["overs"]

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
        m["chase_fav_team"] = chasing_team
        session_call = f"✅ <b><u>CHASE FAVORED: {esc(chasing_team)}</u></b> (<code>{chase_prob}%</code>)"
    elif defend_prob >= 64.0:
        m["chase_fav_team"] = defending_team
        session_call = f"✅ <b><u>DEFEND FAVORED: {esc(defending_team)}</u></b> (<code>{defend_prob}%</code>)"
    else:
        m["chase_fav_team"] = ""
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


def _detect_winner_code(m: dict, status: str) -> str:
    st_low = (status or "").lower()
    if "won" not in st_low:
        return ""
    if m["t1_full"].lower() in st_low or (len(m["t1"]) >= 3 and m["t1"].lower() in st_low):
        if m["t2_full"].lower() not in st_low:
            return m["t1"]
    if m["t2_full"].lower() in st_low or (len(m["t2"]) >= 3 and m["t2"].lower() in st_low):
        return m["t2"]
    return ""


def format_post_match_audit(m: dict, center: dict, ledger: dict) -> str:
    status = center.get("status") or m.get("status", "Match Completed")
    innings = center.get("innings", [])
    score_parts = [f"<b>{esc(inn['team'])}:</b> <code>{inn['runs']}/{inn['wickets']} ({inn['overs']})</code>" for inn in innings]
    score_line = " | ".join(score_parts) if score_parts else "Scorecard Finalized"

    if innings and not m.get("inn1_actual_runs") and innings[0].get("runs", 0) > 0:
        m["inn1_actual_runs"] = innings[0]["runs"]
        m["inn1_actual_wkts"] = innings[0]["wickets"]
        m["inn1_actual_overs"] = innings[0]["overs"]

    m["final_status"] = status
    winner_code = _detect_winner_code(m, status)
    m["actual_winner"] = winner_code
    if winner_code and m.get("pre_toss_fav"):
        m["match_fav_won"] = _is_same_team(winner_code, m["pre_toss_fav"], m)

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
            m["sniper_outcome"] = "WON"
            m["sniper_profit"] = profit
            call_line = f"<code>1.</code> <b><u>{esc(pick).upper()} WIN @ {odds}</u> (<code>{prob}%</code>)</b> ➔ ✅ <b>WON (<code>+{profit:.2f}u</code>)</b>"
        elif "won" in st_low or "draw" in st_low:
            ledger["losses"] += 1
            ledger["net_units"] = round(ledger["net_units"] - units, 2)
            m["sniper_outcome"] = "LOST"
            m["sniper_profit"] = round(-units, 2)
            call_line = f"<code>1.</code> <b><u>{esc(pick).upper()} WIN @ {odds}</u> (<code>{prob}%</code>)</b> ➔ ❌ <b>LOST (<code>-{units:.2f}u</code>)</b>"
        else:
            m["sniper_outcome"] = "VOID"
            m["sniper_profit"] = 0.0
            call_line = f"<code>1.</code> <b>{esc(pick).upper()} WIN @ <code>{odds}</code></b> ➔ ⚪ <b>VOID / NO RESULT (<code>0.00u</code>)</b>"
    else:
        m["sniper_outcome"] = "NONE"
        m["sniper_profit"] = 0.0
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


# ==================== FRESH 0/30 OOS TRACKER & 5:55 AM DAILY RECAP ====================

def ensure_oos_tracker(state: dict) -> dict:
    oos = state.setdefault("oos_tracker", {})
    defaults = {
        "target": OOS_TARGET_MATCHES,
        "played_hits": 0,
        "played_total": 0,
        "intl_hits": 0,
        "intl_total": 0,
        "league_hits": 0,
        "league_total": 0,
        "a_plus_hits": 0,
        "a_plus_total": 0,
        "watch_hits": 0,
        "watch_total": 0,
        "skip_saved": 0,
        "skip_would_hit": 0,
        "session_bet_hits": 0,
        "session_bet_total": 0,
        "by_cat": {},
        "counted_toss_ids": [],
        "counted_session_ids": []
    }
    for k, v in defaults.items():
        oos.setdefault(k, v)
    return oos


def update_oos_toss_tracker(state: dict, m: dict) -> bool:
    outcome = m.get("toss_lab_outcome")
    mid = str(m.get("match_id") or "")
    if not outcome or not mid:
        return False
    oos = ensure_oos_tracker(state)
    if mid in oos["counted_toss_ids"]:
        return False

    cat = m.get("toss_lab_cat") or "UNKNOWN"
    is_league = bool(m.get("toss_lab_is_league"))
    is_a_plus = (m.get("toss_lab_tier") == "A+")

    oos["by_cat"].setdefault(cat, [0, 0])
    oos["by_cat"][cat][1] += 1

    if outcome in ("HIT", "MISS"):
        hit_i = 1 if outcome == "HIT" else 0
        oos["by_cat"][cat][0] += hit_i
        oos["played_total"] += 1
        oos["played_hits"] += hit_i
        if is_league:
            oos["league_total"] += 1
            oos["league_hits"] += hit_i
        else:
            oos["intl_total"] += 1
            oos["intl_hits"] += hit_i
        if is_a_plus:
            oos["a_plus_total"] += 1
            oos["a_plus_hits"] += hit_i
    elif outcome in ("WATCH_HIT", "WATCH_MISS"):
        hit_i = 1 if outcome == "WATCH_HIT" else 0
        oos["by_cat"][cat][0] += hit_i
        oos["watch_total"] += 1
        oos["watch_hits"] += hit_i
    elif outcome == "SKIP_SAVED":
        oos["skip_saved"] += 1
    elif outcome == "SKIP_WOULD_HIT":
        oos["by_cat"][cat][0] += 1
        oos["skip_would_hit"] += 1

    oos["counted_toss_ids"].append(mid)
    if len(oos["counted_toss_ids"]) > 150:
        oos["counted_toss_ids"] = oos["counted_toss_ids"][-150:]
    return True


def update_oos_session_tracker(state: dict, m: dict) -> bool:
    actual_runs = m.get("inn1_actual_runs")
    mid = str(m.get("match_id") or "")
    if actual_runs is None or m.get("format") == "TEST" or not mid:
        return False
    oos = ensure_oos_tracker(state)
    if mid in oos["counted_session_ids"]:
        return False

    bets = [b for b in (m.get("session_bets") or []) if b.get("call") in ("UNDER", "OVER") and b.get("line") is not None]
    if not bets:
        return False

    changed = False
    for b in bets:
        hit = (actual_runs < float(b["line"])) if b["call"] == "UNDER" else (actual_runs > float(b["line"]))
        oos["session_bet_total"] += 1
        if hit:
            oos["session_bet_hits"] += 1
        changed = True

    oos["counted_session_ids"].append(mid)
    if len(oos["counted_session_ids"]) > 150:
        oos["counted_session_ids"] = oos["counted_session_ids"][-150:]
    return changed


def build_daily_audit_data(cycle_date: str, matches: list) -> dict:
    toss_rows = []
    played_h = played_t = 0
    watch_h = watch_t = 0
    skip_saved = skip_would = 0
    intl_cnt = league_cnt = 0

    fav_h = fav_t = 0
    sniper_fired = sniper_w = sniper_l = manual_cnt = dip_cnt = drop_cnt = 0
    day_net_u = 0.0

    session_rows = []
    sbet_h = sbet_t = 0
    fair_errors = []
    fair_in_band = fair_total = 0
    chase_h = chase_t = 0
    no_odds_cnt = no_xi_cnt = 0

    for m in matches:
        is_lg = bool(m.get("toss_lab_is_league"))
        if is_lg:
            league_cnt += 1
        else:
            intl_cnt += 1

        if m.get("post_toss_sent"):
            if not m.get("had_live_odds"):
                no_odds_cnt += 1
            if not m.get("had_xi_at_toss"):
                no_xi_cnt += 1

        t_out = m.get("toss_lab_outcome")
        if t_out:
            pick = m.get("toss_lab_pick") or ""
            raw_pick = m.get("toss_lab_raw_pick") or pick
            act_toss = m.get("actual_toss_winner") or ""
            stars = m.get("toss_lab_stars") or m.get("toss_lab_tier") or ""
            if t_out in ("HIT", "MISS"):
                played_t += 1
                if t_out == "HIT":
                    played_h += 1
            elif t_out in ("WATCH_HIT", "WATCH_MISS"):
                watch_t += 1
                if t_out == "WATCH_HIT":
                    watch_h += 1
            elif t_out == "SKIP_SAVED":
                skip_saved += 1
            elif t_out == "SKIP_WOULD_HIT":
                skip_would += 1

            toss_rows.append({
                "match": f"{m['t1']} vs {m['t2']} ({m.get('format', 'T20')})",
                "stars": stars,
                "pick": pick,
                "raw_pick": raw_pick,
                "actual": act_toss,
                "outcome": t_out,
                "is_league": is_lg,
                "dew": m.get("toss_lab_dew"),
                "swing": m.get("toss_lab_swing")
            })

        if m.get("match_fav_won") is not None:
            fav_t += 1
            if m["match_fav_won"]:
                fav_h += 1

        stier = m.get("sniper_tier") or ("A+" if m.get("sniper_fired") else "DROP")
        if m.get("sniper_fired"):
            sniper_fired += 1
            sout = m.get("sniper_outcome")
            if sout == "WON":
                sniper_w += 1
            elif sout == "LOST":
                sniper_l += 1
            day_net_u = round(day_net_u + float(m.get("sniper_profit") or 0.0), 2)
        elif stier == "MANUAL":
            manual_cnt += 1
        elif stier == "DIP":
            dip_cnt += 1
        elif m.get("post_toss_sent") and m.get("format") != "TEST":
            drop_cnt += 1

        actual_runs = m.get("inn1_actual_runs")
        if actual_runs is not None and m.get("format") != "TEST":
            pre_fair = m.get("pre_session_fair")
            pre_u = m.get("pre_session_under")
            pre_o = m.get("pre_session_over")
            err = (actual_runs - pre_fair) if pre_fair else None
            in_band = None
            if pre_fair and pre_u and pre_o:
                fair_total += 1
                fair_errors.append(abs(err))
                in_band = (pre_o <= actual_runs <= pre_u)
                if in_band:
                    fair_in_band += 1

            bets_eval = []
            for b in (m.get("session_bets") or []):
                if b.get("call") in ("UNDER", "OVER") and b.get("line") is not None:
                    b_hit = (actual_runs < float(b["line"])) if b["call"] == "UNDER" else (actual_runs > float(b["line"]))
                    sbet_t += 1
                    if b_hit:
                        sbet_h += 1
                    bets_eval.append({
                        "stage": b.get("stage", "PP"),
                        "call": b["call"],
                        "line": b["line"],
                        "hit": b_hit
                    })

            session_rows.append({
                "match": f"{m['t1']} vs {m['t2']}",
                "fmt": m.get("format", "T20"),
                "venue": m.get("venue", ""),
                "actual": actual_runs,
                "fair": pre_fair,
                "under": pre_u,
                "over": pre_o,
                "err": err,
                "in_band": in_band,
                "bets": bets_eval
            })

        if m.get("chase_fav_team") and m.get("actual_winner"):
            chase_t += 1
            if _is_same_team(m["chase_fav_team"], m["actual_winner"], m):
                chase_h += 1

    avg_err = round(sum(fair_errors) / len(fair_errors), 1) if fair_errors else 0.0
    return {
        "cycle_date": cycle_date,
        "total_matches": len(matches),
        "intl_cnt": intl_cnt,
        "league_cnt": league_cnt,
        "toss_rows": toss_rows,
        "played_h": played_h,
        "played_t": played_t,
        "watch_h": watch_h,
        "watch_t": watch_t,
        "skip_saved": skip_saved,
        "skip_would": skip_would,
        "fav_h": fav_h,
        "fav_t": fav_t,
        "sniper_fired": sniper_fired,
        "sniper_w": sniper_w,
        "sniper_l": sniper_l,
        "day_net_u": day_net_u,
        "manual_cnt": manual_cnt,
        "dip_cnt": dip_cnt,
        "drop_cnt": drop_cnt,
        "session_rows": session_rows,
        "sbet_h": sbet_h,
        "sbet_t": sbet_t,
        "fair_in_band": fair_in_band,
        "fair_total": fair_total,
        "avg_err": avg_err,
        "chase_h": chase_h,
        "chase_t": chase_t,
        "no_odds_cnt": no_odds_cnt,
        "no_xi_cnt": no_xi_cnt
    }


def format_daily_audit_summary(audit: dict, oos: dict, executive_note: str = "") -> str:
    cdate = audit["cycle_date"]
    tot_m = audit["total_matches"]
    lines = [
        f"📊 <b><u>DAILY AUDIT SUMMARY</u> • <code>{esc(cdate)}</code></b>",
        f"Cycle: <code>06:10 AM ➔ 05:55 AM BDT</code> | Matches: <code>{tot_m}</code> <i>(Intl: {audit['intl_cnt']} • League: {audit['league_cnt']})</i>\n"
    ]

    # 1. Toss Lab
    p_acc = round((audit["played_h"] / audit["played_t"]) * 100.0, 1) if audit["played_t"] else 0.0
    lines.append(f"🪙 <b><u>1. TOSS LAB SCORECARD</u></b> <i>(Played: <code>{audit['played_h']}/{audit['played_t']}</code> • <code>{p_acc}%</code>)</i>")
    if audit["toss_rows"]:
        for r in audit["toss_rows"]:
            out = r["outcome"]
            if out == "HIT":
                badge = "✅ HIT"
                detail = f"Pick: <b>{esc(r['pick'])}</b> | Act: {esc(r['actual'])}"
            elif out == "MISS":
                badge = "❌ MISS"
                detail = f"Pick: <b>{esc(r['pick'])}</b> | Act: {esc(r['actual'])}"
            elif out == "WATCH_HIT":
                badge = "✅ WATCH HIT"
                detail = f"Watch: <b>{esc(r['pick'])}</b> | Act: {esc(r['actual'])}"
            elif out == "WATCH_MISS":
                badge = "❌ WATCH MISS"
                detail = f"Watch: <b>{esc(r['pick'])}</b> | Act: {esc(r['actual'])}"
            elif out == "SKIP_SAVED":
                badge = "🛡️ SAVED LOSS"
                detail = f"Skipped ({esc(r['raw_pick'])}) | Act: {esc(r['actual'])}"
            else:
                badge = "⚪ SKIP (Would Hit)"
                detail = f"Skipped ({esc(r['raw_pick'])}) | Act: {esc(r['actual'])}"
            lines.append(f"• {esc(r['match'])} <code>[{esc(r['stars'])}]</code> ➔ {detail} <b>{badge}</b>")
    else:
        lines.append("• <i>এই সাইকেলে কোনো সেটেলড টস রেকর্ড হয়নি।</i>")

    # 2. Match Winner & Sniper
    fav_pct = round((audit["fav_h"] / audit["fav_t"]) * 100.0, 1) if audit["fav_t"] else 0.0
    net_s = "+" if audit["day_net_u"] >= 0 else ""
    lines.append(
        f"\n🎯 <b><u>2. MATCH WINNER &amp; SNIPER AUDIT</u></b>\n"
        f"• <b>Pre-Toss Match Fav:</b> <code>{audit['fav_h']}/{audit['fav_t']}</code> (<code>{fav_pct}%</code>)\n"
        f"• <b>Sniper Fired:</b> <code>{audit['sniper_fired']}</code> | Record: <code>{audit['sniper_w']}W - {audit['sniper_l']}L</code> (<code>{net_s}{audit['day_net_u']:.2f}u</code>)\n"
        f"• <b>Manual Checks:</b> <code>{audit['manual_cnt']}</code> | <b>Dip Watch:</b> <code>{audit['dip_cnt']}</code> | <b>Dropped:</b> <code>{audit['drop_cnt']}</code>"
    )

    # 3. 1st Innings Session & Bet UNDER/OVER Audit
    sb_pct = round((audit["sbet_h"] / audit["sbet_t"]) * 100.0, 1) if audit["sbet_t"] else 0.0
    lines.append(f"\n🏏 <b><u>3. 1ST INNINGS BET UNDER/OVER &amp; SESSION AUDIT</u></b>")
    if audit["session_rows"]:
        for sr in audit["session_rows"]:
            ov_tag = "50 Ov" if sr["fmt"] == "ODI" else ("100B" if sr["fmt"] == "HUNDRED" else "20 Ov")
            bet_parts = []
            for b in sr["bets"]:
                b_icon = "✅ HIT" if b["hit"] else "❌ MISS"
                bet_parts.append(f"BET {b['call']} {b['line']} {b_icon}")
            if bet_parts:
                bet_str = " | ".join(bet_parts)
                err_str = f" (Fair {sr['fair']}, {sr['err']:+d})" if sr["fair"] is not None else ""
                lines.append(f"• {esc(sr['match'])} ({ov_tag}): <b>{bet_str}</b> ➔ Actual: <code>{sr['actual']}</code>{err_str}")
            elif sr["fair"] is not None:
                band_icon = "✅ Band" if sr["in_band"] else "❌ Out"
                lines.append(
                    f"• {esc(sr['match'])} ({ov_tag}): Fair <code>{sr['fair']}</code> "
                    f"(U <code>{sr['under']}+</code> / O <code>{sr['over']}-</code>) ➔ Actual: <code>{sr['actual']}</code> ({band_icon} • <code>{sr['err']:+d}</code>)"
                )
        lines.append(
            f"• <b>Direct Bet Calls:</b> <code>{audit['sbet_h']}/{audit['sbet_t']}</code> (<code>{sb_pct}%</code>) | "
            f"<b>Fair Band:</b> <code>{audit['fair_in_band']}/{audit['fair_total']}</code> | "
            f"<b>Avg Error:</b> <code>±{audit['avg_err']}</code> runs"
        )
    else:
        lines.append("• <i>কোনো লিমিটেড-ওভার ১ম ইনিংস স্কোর সেটেল হয়নি।</i>")

    if audit["chase_t"]:
        c_pct = round((audit["chase_h"] / audit["chase_t"]) * 100.0, 1)
        lines.append(f"• <b>2nd Inn Chase Read:</b> <code>{audit['chase_h']}/{audit['chase_t']}</code> (<code>{c_pct}%</code>)")

    # 4. Fresh 0/30 Out-of-Sample Tracker
    oos_p_t = int(oos.get("played_total", 0))
    oos_p_h = int(oos.get("played_hits", 0))
    oos_p_acc = round((oos_p_h / oos_p_t) * 100.0, 1) if oos_p_t else 0.0
    oos_a_t = int(oos.get("a_plus_total", 0))
    oos_a_h = int(oos.get("a_plus_hits", 0))
    oos_a_acc = round((oos_a_h / oos_a_t) * 100.0, 1) if oos_a_t else 0.0
    oos_sb_t = int(oos.get("session_bet_total", 0))
    oos_sb_h = int(oos.get("session_bet_hits", 0))
    oos_sb_acc = round((oos_sb_h / oos_sb_t) * 100.0, 1) if oos_sb_t else 0.0
    target_n = int(oos.get("target", OOS_TARGET_MATCHES))

    lines.append(
        f"\n📈 <b><u>FRESH OUT-OF-SAMPLE TRACKER</u> (<code>{oos_p_t} / {target_n}</code> Matches)</b>\n"
        f"• <b>Played Toss Lab:</b> <code>{oos_p_h}/{oos_p_t}</code> (<code>{oos_p_acc}%</code>) | "
        f"<b>5★ A+ Only:</b> <code>{oos_a_h}/{oos_a_t}</code> (<code>{oos_a_acc}%</code>)\n"
        f"• <b>2★ Watch:</b> <code>{oos.get('watch_hits', 0)}/{oos.get('watch_total', 0)}</code> | "
        f"<b>⛔ SKIP Saved:</b> <code>{oos.get('skip_saved', 0)}</code> Losses (Would Hit: <code>{oos.get('skip_would_hit', 0)}</code>)\n"
        f"• <b>Session Bet UNDER/OVER:</b> <code>{oos_sb_h}/{oos_sb_t}</code> (<code>{oos_sb_acc}%</code>)"
    )

    if executive_note:
        lines.append(f"\n<blockquote>📝 <b><u>AI EXECUTIVE NOTE:</u></b>\n<i>{esc(executive_note)}</i></blockquote>")

    return "\n".join(lines)


def format_ai_improvement_brief(cycle_date: str, brief: dict, oos: dict) -> str:
    oos_p_t = int(oos.get("played_total", 0))
    target_n = int(oos.get("target", OOS_TARGET_MATCHES))
    rem = max(0, target_n - oos_p_t)
    h_ai = "✅" if brief.get("ai_ok") else "⚠️"

    return (
        f"🧠 <b><u>AI DAILY IMPROVEMENT BRIEF</u> • <code>{esc(cycle_date)}</code></b>\n"
        f"<i>(30-Match Master Review অটো-লগ • Progress: <code>{oos_p_t}/{target_n}</code> • বাকি <code>{rem}</code> ম্যাচ)</i>\n\n"
        f"🪙 <b><u>1. TOSS LAB IMPROVEMENT (Rules &amp; Stars)</u></b>\n"
        f"• {esc(brief.get('toss_improvement', 'পর্যাপ্ত নতুন টস ডেটা নেই।'))}\n\n"
        f"🎯 <b><u>2. MATCH WINNER &amp; SNIPER (Odds &amp; EV)</u></b>\n"
        f"• {esc(brief.get('match_sniper_improvement', 'মার্কেট অডস ও EV লগ করা হয়েছে।'))}\n\n"
        f"🏏 <b><u>3. SESSION BET UNDER/OVER &amp; BATTING PAR</u></b>\n"
        f"• {esc(brief.get('session_bet_improvement', 'সেশন ও পিচ পার স্কোর স্বাভাবিক আছে।'))}\n\n"
        f"⚙️ <b><u>4. CODE &amp; API HEALTH DIAGNOSTIC</u></b>\n"
        f"• {esc(brief.get('code_api_diagnostic', 'API ও শিডিউল সিস্টেম স্বাভাবিক চলেছে।'))}\n\n"
        f"<blockquote>📌 <b><u>VERDICT FOR TOMORROW:</u></b> <i>{esc(brief.get('verdict', 'রুল লক রেখে আরও নতুন ম্যাচের ডেটা সংগ্রহ চালু রাখো।'))}</i></blockquote>\n"
        f"Brief Engine: AI {h_ai}"
    )