import html
import requests
from config import (
    TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID,
    MIN_MODEL_PROB, MIN_VALUE_EDGE, SESSION_PROB_CAP
)

INTL_TARGET_MATCHES = 20
LEAGUE_TARGET_MATCHES = 15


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
    if "Closed Roof" in (dew_tag or ""):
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


def _fmt_badge(fmt: str, is_mens_bbl: bool = False) -> str:
    if is_mens_bbl:
        return "T20 • BBL"
    return "THE HUNDRED" if fmt == "HUNDRED" else fmt


def _match_top_line(m: dict) -> str:
    badge = _fmt_badge(m.get("format", "T20"), bool(m.get("is_mens_bbl")))
    return f"🏏 <b>{esc(m['t1_full'])} vs {esc(m['t2_full'])}</b> <code>({badge})</code>"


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


def _resolve_bucket(m: dict) -> tuple[str, bool, bool]:
    b = m.get("league_bucket")
    if b:
        return b, bool(m.get("is_league", b != "INTL")), bool(m.get("is_mens_bbl", b == "BBL"))
    series_blob = f"{m.get('series') or ''} {m.get('desc') or ''} {m.get('t1_full') or ''} {m.get('t2_full') or ''}".lower()
    womens = bool(m.get("is_womens")) or ("women" in series_blob)
    if any(k in series_blob for k in ("big bash", "bbl", "wbbl")):
        return ("WBBL", True, False) if womens else ("BBL", True, True)
    if any(k in series_blob for k in ("ilt20", "international league t20")):
        return "ILT20", True, False
    if "sa20" in series_blob:
        return "SA20", True, False
    if "bpl" in series_blob or "bangladesh premier" in series_blob:
        return "BPL", True, False
    if any(k in series_blob for k in ("league", "ipl", "wpl", "psl", "cpl", "hundred", "mlc", "lpl", "smash")):
        return "OTHER_LEAGUE", True, False
    return "INTL", False, False


def _short_pick(team: str, tag: str) -> str:
    t = (team or "TBA").strip().replace("-", "")[:4]
    return f"{t} ({tag})"


def _build_toss_lab_block(m: dict, weather: dict, ai: dict, flip_stats: dict = None) -> str:
    fmt = m.get("format", "T20")
    bucket, is_league, is_mens_bbl = _resolve_bucket(m)
    m["league_bucket"] = bucket
    m["is_league"] = is_league
    m["is_mens_bbl"] = is_mens_bbl
    m["toss_lab_is_league"] = is_league

    edge_team = (ai.get("toss_edge_team") or m.get("t1") or "T1").strip()
    needs_team = (ai.get("needs_toss_team") or m.get("t2") or "T2").strip()
    t1 = (m.get("t1") or "T1").strip()
    t2 = (m.get("t2") or "T2").strip()
    true_home = (m.get("true_home_team") or t1).strip()
    away_team = t2 if _is_same_team(true_home, t1, m) else t1

    spread = float(weather.get("dew_spread", 3.5) or 3.5)
    dew_tag = weather.get("dew_tag", "Moderate Dew")
    wind_kmh = float(weather.get("wind_kmh", 0.0) or 0.0)
    chase_pct = int(m.get("chase_pct", 54))
    if fmt == "TEST":
        dyn_swing = 4.5 if weather.get("test_rain_days", 0) <= 1 else 2.5
    else:
        dew_factor = 3.5 if "High" in dew_tag else (1.5 if "Moderate" in dew_tag else 0.0)
        dyn_swing = round(max(1.5, min(8.5, abs(chase_pct - 50) * 0.35 + dew_factor)), 1)

    m["toss_lab_dew"] = spread
    m["toss_lab_swing"] = dyn_swing
    m["toss_lab_wind"] = wind_kmh

    # ==================== ENGINE A: INTERNATIONAL (LOCAL-TIME RULE) ====================
    if not is_league:
        local_slot = m.get("local_slot") or ("DAY" if fmt == "TEST" else "D/N_ODI" if fmt == "ODI" else "DAY")
        local_hm = m.get("local_toss_hm") or m.get("toss_bdt") or "TBA"
        local_tz = m.get("local_tz") or "LOCAL"
        slot_lbl = "☀️ DAY" if local_slot == "DAY" else ("🌇 D/N ODI" if local_slot == "D/N_ODI" else "🌙 NIGHT T20")

        m1_swg_pick = needs_team if dyn_swing < 4.0 else edge_team
        m["toss_lab_raw_pick"] = needs_team
        m["toss_lab_is_watch"] = False

        if local_slot in ("DAY", "D/N_ODI"):
            stars_lbl = "⭐⭐⭐⭐⭐ DAY Active" if local_slot == "DAY" else "⭐⭐⭐⭐ D/N ODI Active"
            m["toss_lab_pick"] = needs_team
            m["toss_lab_cat"] = "INTL_DAY" if local_slot == "DAY" else "INTL_DN_ODI"
            m["toss_lab_stars"] = stars_lbl
            m["toss_lab_tier"] = "A+" if local_slot == "DAY" else "STD"
            m["multi_rule_picks"] = {
                "R1_LOCAL": needs_team,
                "R2_SWING": m1_swg_pick
            }
            pick_cell = _short_pick(needs_team, "Need")
            verdict_line = f"🎯 TOSS PICK: {needs_team} (Need) • [{stars_lbl}]"
        else:
            stars_lbl = "⛔ SKIP (Night T20)"
            m["toss_lab_pick"] = "SKIP"
            m["toss_lab_cat"] = "INTL_NIGHT_SKIP"
            m["toss_lab_stars"] = stars_lbl
            m["toss_lab_tier"] = "SKIP"
            m["multi_rule_picks"] = {
                "R1_LOCAL": "SKIP",
                "R2_SWING": m1_swg_pick
            }
            pick_cell = "SKIP (Night)"
            verdict_line = "⛔ STATUS: SKIP (Night T20 — No Verified Edge)"

        bdr = "+------------+-------------+-------------+"

        def _r(c1, c2, c3):
            return f"| {c1:<10} |{c2:^13}|{c3:^13}|"

        tbl = [
            "🧪 TOSS LAB • [INTL • LOCAL-TIME RULE]",
            bdr,
            _r("Check", "Data", "Result"),
            bdr,
            _r("Local Time", f"{local_hm[:8]}", slot_lbl[:11]),
            _r("R1 Local", local_slot, pick_cell),
            _r("R2 SwgRef", f"+{dyn_swing:.1f}%", _short_pick(m1_swg_pick, "Ref")),
            bdr,
            verdict_line
        ]
        pre_box = f"<pre>{esc(chr(10).join(tbl))}</pre>"
        notes = (
            f"• <b>R1 Local-Time ({esc(local_hm)} {esc(local_tz)}):</b> {esc(slot_lbl)} ➔ "
            + (f"<b>{esc(needs_team)} (Need)</b>" if local_slot != "NIGHT_T20" else "<b>⛔ SKIP</b>")
            + f"\n• <b>R2 Ref (Old Swing +{dyn_swing:.1f}%):</b> <code>{esc(m1_swg_pick)}</code> <i>(প্যারালাল লগ)</i>"
        )
        rules_box = (
            "<blockquote expandable>📖 <b>INTL LOCAL-TIME RULE (LOCKED 0/20 FRESH TEST)</b>\n"
            "• <b>☀️ DAY / 🌇 D-N ODI:</b> Need টিম পিক (ঐতিহাসিক ১৭/১৯ = ৮৯.৫%)\n"
            "• <b>🌙 NIGHT T20 (≥৪:৩০ PM লোকাল):</b> অটো ⛔ SKIP (কোনো এজ নেই)</blockquote>"
        )
        return f"{pre_box}\n{notes}\n{rules_box}"

    # ==================== ENGINE B & C: LEAGUES (MULTI-RULE PARALLEL ENGINE) ====================
    r1_m1 = needs_team if spread < 8.0 else edge_team
    r1_m2 = needs_team if dyn_swing < 2.0 else edge_team
    is_ds = _is_same_team(r1_m1, r1_m2, m)

    if is_ds and (spread < 8.0 or spread >= 12.0):
        r1_mode = "⭐ A+"
        r1_tier = "A+"
        r1_pick = r1_m1
        r1_tag = "Low-Dew DS" if spread < 8.0 else "Dry-Air DS"
    elif not is_ds:
        r1_mode = "3★ Split"
        r1_tier = "SPLIT"
        r1_pick = r1_m1
        r1_tag = "Split M1"
    else:
        r1_mode = "⛔ SKIP"
        r1_tier = "SKIP"
        r1_pick = "SKIP"
        r1_tag = "8-11.9°C"

    r2_home_pick = true_home

    if is_mens_bbl:
        # Men's BBL: 3 Parallel Rules — R1 (A+ DewSync), R2 (True Home Flipper), R3 (BBL Rev-Dew <10°C T1 / >=10°C T2)
        r3_pick = true_home if spread < 10.0 else away_team
        r3_label = "R3 RevDew"
        r3_data = f"{spread:.1f}°C"
        r3_desc = f"Dew {spread:.1f}°C ({'<10°C ➔ Home' if spread < 10.0 else '≥10°C ➔ Away'})"
        m["multi_rule_picks"] = {
            "R1_APLUS": r1_pick,
            "R1_RAW": r1_m1,
            "R2_HOME": r2_home_pick,
            "R3_REVDEW": r3_pick
        }
        active_votes = [p for p in (r1_m1, r2_home_pick, r3_pick) if p]
        t1_votes = sum(1 for p in active_votes if _is_same_team(p, true_home, m))
        t2_votes = len(active_votes) - t1_votes
        if t1_votes == 3:
            consensus_pick = true_home
            verdict_line = f"🟢 BBL FULL SYNC (3/3): {true_home} [TEST]"
        elif t2_votes == 3:
            consensus_pick = away_team
            verdict_line = f"🟢 BBL FULL SYNC (3/3): {away_team} [TEST]"
        else:
            consensus_pick = true_home if t1_votes >= t2_votes else away_team
            verdict_line = f"🟡 BBL SPLIT (2/3 ➔ {consensus_pick}) [TEST]"

        m["toss_lab_pick"] = consensus_pick
        m["toss_lab_raw_pick"] = r1_m1
        m["toss_lab_cat"] = f"BBL_{r1_tier}"
        m["toss_lab_stars"] = f"🧪 BBL 3-Rule ({r1_mode})"
        m["toss_lab_tier"] = "A+" if (t1_votes == 3 or t2_votes == 3) else "TEST"
        m["toss_lab_is_watch"] = False

        header_lbl = "🧪 TOSS LAB • [MEN'S BBL • 3-RULE ENGINE]"
        r3_mode = "🧪 TEST"
    else:
        # Other Leagues (ILT20, SA20, BPL, WBBL, IPL): R1 A+ DewSync stays PRIMARY, R2 Home & R3 Swing passive
        r3_pick = r1_m2
        r3_label = "R3 M2Swg"
        r3_data = f"+{dyn_swing:.1f}%"
        r3_desc = f"M2 Swing +{dyn_swing:.1f}% ➔ {r3_pick}"
        m["multi_rule_picks"] = {
            "R1_APLUS": r1_pick,
            "R1_RAW": r1_m1,
            "R2_HOME": r2_home_pick,
            "R3_SWING": r3_pick
        }
        m["toss_lab_pick"] = r1_pick
        m["toss_lab_raw_pick"] = r1_m1
        m["toss_lab_cat"] = f"{bucket}_{r1_tier}"
        m["toss_lab_stars"] = f"{r1_mode} ({r1_tag})"
        m["toss_lab_tier"] = r1_tier
        m["toss_lab_is_watch"] = False

        header_lbl = f"🧪 TOSS LAB • [{bucket} • MULTI-RULE]"
        verdict_line = (
            f"🎯 PRIMARY ({r1_mode}): {r1_pick} ({r1_tag})"
            if r1_pick != "SKIP"
            else f"⛔ PRIMARY SKIP ({r1_tag}) | R2 Home: {r2_home_pick}"
        )
        r3_mode = "📊 LOG"

    bdr = "+-----------+----------+-----------+---------+"

    def _lr(c1, c2, c3, c4):
        return f"| {c1:<9} |{c2:^10}|{c3:^11}|{c4:^9}|"

    r1_disp = _short_pick(r1_pick, "A+") if r1_tier == "A+" else ("SKIP" if r1_pick == "SKIP" else _short_pick(r1_pick, "M1"))
    tbl = [
        header_lbl,
        bdr,
        _lr("Rule", "Data", "Pick", "Mode"),
        bdr,
        _lr("R1 DewSnc", f"{spread:.1f}°C", r1_disp, r1_mode[:7]),
        _lr("R2 Home", "Flipper", _short_pick(r2_home_pick, "Hm"), "🧪 TEST"),
        _lr(r3_label, r3_data, _short_pick(r3_pick, "T3"), r3_mode[:7]),
        bdr,
        verdict_line
    ]
    pre_box = f"<pre>{esc(chr(10).join(tbl))}</pre>"

    fs = flip_stats or {}
    h_st = fs.get(true_home, [0, 0])
    a_st = fs.get(away_team, [0, 0])
    streak_note = (
        f"\n• <b>Flip Streaks:</b> {esc(true_home)} <code>{h_st[0]}/{h_st[1]}</code> vs {esc(away_team)} <code>{a_st[0]}/{a_st[1]}</code>"
        if (h_st[1] > 0 or a_st[1] > 0) else ""
    )

    notes = (
        f"• <b>R1 (A+ DewSync):</b> Dew <code>{spread:.1f}°C</code> + Swg <code>+{dyn_swing:.1f}%</code> ➔ <b>{esc(r1_pick)}</b> (<i>{esc(r1_tag)}</i>)\n"
        f"• <b>R2 (Home Flipper):</b> <b>{esc(true_home)}</b> vs Caller <b>{esc(away_team)}</b>\n"
        f"• <b>{esc(r3_label)}:</b> {esc(r3_desc)} ➔ <b>{esc(r3_pick)}</b>{streak_note}"
    )

    if is_mens_bbl:
        rules_box = (
            "<blockquote expandable>📖 <b>MEN'S BBL ISOLATED 3-RULE TEST (0/15)</b>\n"
            "• <b>R1 (A+ DewSync):</b> পুরোনো Dew 8°C + Swg 2% সিঙ্ক (অন্যান্য লিগে A+, BBL-এ কম্পেয়ার)\n"
            "• <b>R2 (Home Flipper):</b> ভেন্যু-ভিত্তিক আসল হোম টিম (Bat Flipper)\n"
            "• <b>R3 (BBL Rev-Dew):</b> Dew &lt;10°C ➔ Home, Dew ≥10°C ➔ Away (এক্সপেরিমেন্টাল টেস্ট)\n"
            "• <b>Isolation:</b> BBL ডেটা আলাদা বাকেটে সেভ হবে—অন্য লিগ বা ইন্টারন্যাশনালে কোনো ইফেক্ট পড়বে না।</blockquote>"
        )
    else:
        rules_box = (
            f"<blockquote expandable>📖 <b>{esc(bucket)} ISOLATED BUCKET RULES (0/15)</b>\n"
            "• <b>R1 Primary (A+ DewSync):</b> Dew &lt;8°C Need, ≥8°C Edge (Double Sync &lt;8 বা ≥12°C = ⭐ A+)\n"
            "• <b>R2 &amp; R3:</b> হোম টিম ও M2 Swing প্যারালালে লগ হচ্ছে আলাদা বাকেটে।</blockquote>"
        )
    return f"{pre_box}\n{notes}\n{rules_box}"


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

        loc_extra = f" | Local: <code>{m['local_toss_hm']} {m.get('local_tz', '')}</code>" if m.get("local_toss_hm") else ""
        time_line = (
            "⏰ <code>Time TBA on Feed (Auto-Watch Active)</code>"
            if m.get("time_tba")
            else f"⏰ Pre-Toss: <code>{m['pre_toss_bdt']}</code> | Toss: <code>{m['toss_bdt']}</code> | Match: <code>{m['start_bdt']} BDT</code>{loc_extra}"
        )

        lines.append(
            f"<b>{idx}. {esc(m['t1_full'])} vs {esc(m['t2_full'])}</b> {status_pill}\n"
            f"🏆 <i>{esc(m['series'])}</i> <code>({_fmt_badge(m['format'], bool(m.get('is_mens_bbl')))} • {esc(m['category'])})</code>\n"
            f"🏟️ <i>{esc(m['venue'])}</i>\n"
            f"{time_line}\n"
        )

    lines.append("<blockquote>🔒 <i>Zero-Credit Gate + Isolated Bucket Engine (INTL Local-Time • BBL 3-Rule • Other Leagues) Active।</i></blockquote>")
    return "\n".join(lines)


def format_pre_toss_blueprint(m: dict, weather: dict, ai: dict, flip_stats: dict = None) -> str:
    fmt = m.get("format", "T20")
    bucket, is_league, is_mens_bbl = _resolve_bucket(m)
    cat_tag = "MEN'S BBL" if is_mens_bbl else (bucket if is_league else m["category"].upper())
    te_block = _format_numbered_points(ai["toss_edge"])
    nt_block = _format_numbered_points(ai["needs_toss_more"])
    h_ai = "✅" if ai.get("ai_ok") else "⚠️"
    toss_lab_block = _build_toss_lab_block(m, weather, ai, flip_stats=flip_stats)

    local_slot = m.get("local_slot") or ""
    slot_icon = "☀️ DAY" if local_slot == "DAY" else ("🌇 D/N" if local_slot == "D/N_ODI" else "🌙 NIGHT")
    loc_str = f" <i>({esc(m.get('local_toss_hm', ''))} {esc(m.get('local_tz', ''))} • {slot_icon})</i>" if m.get("local_toss_hm") else ""

    wind_kmh = float(weather.get("wind_kmh", 0.0) or 0.0)
    roof_st = weather.get("roof_status") or m.get("roof_status") or "OPEN"
    wind_roof_str = f" • 💨 Wind <code>{wind_kmh} km/h</code> • Roof: <code>{esc(roof_st)}</code>"

    if fmt == "TEST":
        w_line = f"💧 <i>Day-1 Rain <code>{weather['rain_pct']}%</code> • 5-Day Rain: <code>{weather.get('test_rain_days', 0)}/5</code> days{wind_roof_str} • 1st Inn Par <code>{m['par_score']}</code> • {esc(ai['pitch_type'])}</i>"
    else:
        w_line = f"💧 <i>Rain <code>{weather['rain_pct']}%</code> • Dew Spread <code>{weather['dew_spread']}°C</code> ({esc(weather['dew_tag'])}){wind_roof_str} • Par <code>{m['par_score']}</code> • {esc(ai['pitch_type'])}</i>"

    bbl_meta_line = ""
    if is_mens_bbl:
        true_home = m.get("true_home_team") or m["t1"]
        away_t = m["t2"] if _is_same_team(true_home, m["t1"], m) else m["t1"]
        bbl_meta_line = (
            f"\n🧢 <b>Bat-Flip Meta:</b> Home Flipper <code>{esc(true_home)}</code> vs Away Caller <code>{esc(away_t)}</code> • "
            f"<i>4-Ov PP + 2-Ov Surge Active</i>"
        )

    return (
        f"{_match_top_line(m)}\n"
        f"🪙 <b><u>PRE-TOSS GAMEPLAN</u> • ({esc(cat_tag)})</b>\n"
        f"🏟️ <i>{esc(m['venue'])}</i> • Toss: <code>{m['toss_bdt']} BDT</code>{loc_str}\n"
        f"{w_line}{bbl_meta_line}\n\n"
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
    bucket, is_league, is_mens_bbl = _resolve_bucket(m)
    t_win = _pretty_team(center.get("toss_winner", ""))
    is_inferred = bool(center.get("toss_inferred"))

    m["had_live_odds"] = bool(odds.get("odds_available"))
    m["had_xi_at_toss"] = bool(center.get("xi_t1") or center.get("xi_t2"))
    m["toss_verified"] = bool(t_win and not is_inferred)
    m["toss_inferred"] = is_inferred
    if center.get("captain_t1"):
        m["captain_t1"] = center["captain_t1"]
    if center.get("captain_t2"):
        m["captain_t2"] = center["captain_t2"]

    if t_win:
        m["actual_toss_winner"] = t_win
        m["actual_toss_decision"] = (center.get("toss_decision") or "").upper()
        if is_inferred:
            toss_str = f"{esc(t_win)} batting first <i>(Auto-Inferred from Live Play — Toss Unverified)</i>"
        else:
            verb = "won Bat-Flip" if is_mens_bbl else "won"
            toss_str = f"{esc(t_win)} {verb} &amp; chose to <b><u>{esc(center['toss_decision']).upper()}</u></b> (✅ Feed Verified)"
    else:
        toss_str = "Toss Delayed / Pending on Feed"

    audit_line = ""
    if t_win:
        if is_inferred:
            m["toss_lab_outcome"] = "UNVERIFIED"
            m["multi_rule_outcomes"] = {}
            audit_line = "\n🧪 <b>Toss Audit:</b> ⚪ <b>UNVERIFIED</b> <i>(Inferred from Batting — Not Counted in Stats)</i>"
        else:
            parts = []
            lab_pick = m.get("toss_lab_pick") or ""
            raw_pick = m.get("toss_lab_raw_pick") or lab_pick
            stars_tag = m.get("toss_lab_stars") or ""

            mr_picks = m.get("multi_rule_picks") or {}
            mr_out = {}
            mr_tags = []
            for rk, rp in mr_picks.items():
                if rk == "R1_RAW" or not rp:
                    continue
                if rp == "SKIP":
                    raw_r = mr_picks.get("R1_RAW") or raw_pick
                    wh = _is_same_team(t_win, raw_r, m) if raw_r and raw_r != "SKIP" else False
                    mr_out[rk] = "SKIP_WOULD_HIT" if wh else "SKIP_SAVED"
                    mr_tags.append(f"{rk.split('_')[0]}:⛔{'🛡️' if not wh else '⚪'}")
                else:
                    ok = _is_same_team(t_win, rp, m)
                    mr_out[rk] = "HIT" if ok else "MISS"
                    mr_tags.append(f"{rk.split('_')[0]}:{'✅' if ok else '❌'}")
            m["multi_rule_outcomes"] = mr_out

            if lab_pick == "SKIP":
                would_hit = _is_same_team(t_win, raw_pick, m) if raw_pick and raw_pick != "SKIP" else False
                m["toss_lab_outcome"] = "SKIP_WOULD_HIT" if would_hit else "SKIP_SAVED"
                skip_note = "🛡️ Saved Loss" if not would_hit else "⚪ Would-be Hit"
                parts.append(f"🧪 <b>Toss Lab:</b> ⛔ SKIP ({skip_note})")
            elif lab_pick:
                lab_ok = _is_same_team(t_win, lab_pick, m)
                m["toss_lab_outcome"] = "HIT" if lab_ok else "MISS"
                parts.append(f"🧪 <b>Toss Lab ({esc(lab_pick)}):</b> {'✅ HIT' if lab_ok else '❌ MISS'}")

            fav_target = ai.get("favored_team") or m.get("pre_toss_fav") or ""
            if fav_target:
                fav_ok = _is_same_team(t_win, fav_target, m)
                parts.append(f"🎯 <b>Match Fav ({esc(fav_target)}):</b> {'✅ HIT' if fav_ok else '❌ MISS'}")

            if parts:
                star_prefix = f" [{esc(stars_tag)}]" if stars_tag else ""
                audit_line = "\n" + " | ".join(parts) + star_prefix
            if mr_tags:
                audit_line += f"\n📊 <b>Rule Audit ({esc(bucket)}):</b> " + " | ".join(mr_tags)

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
        sess_note = "নোট: অ্যাপের লাইন টার্গেটের ভেতর থাকলে ভ্যালু আছে; ৭.৫+ ওভারে হাই-সিওরিটি আপডেট আসবে।"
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
        sess_note = "নোট: অ্যাপের লাইন টার্গেটের ভেতর থাকলে ভ্যালু আছে; ১৫+ বলে হাই-সিওরিটি আপডেট আসবে।"
    elif is_mens_bbl:
        pp4, ov10 = round(adap_par * 0.20), round(adap_par * 0.47)
        u_margin = 7
        sess_tbl = (
            f"Session  | Fair | UNDER | OVER\n"
            f"---------+------+-------+------\n"
            f"04 Ov PP | {pp4:<4} | {pp4+4:<4}+ | {pp4-4:<4}-\n"
            f"10 Ov    | {ov10:<4} | {ov10+5:<4}+ | {ov10-5:<4}-\n"
            f"20 Ov    | {adap_par:<4} | {adap_par+u_margin:<4}+ | {adap_par-u_margin:<4}-"
        )
        sess_note = "নোট (BBL Rules): ৪ ওভার PP + ২ ওভার Power Surge ধরে ক্যালকুলেটেড; ৩.৫+ ওভারে হাই-সিওরিটি কল আসবে।"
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
        sess_note = "নোট: অ্যাপের লাইন টার্গেটের ভেতর থাকলে ভ্যালু আছে; ৩.৫+ ওভারে হাই-সিওরিটি (৭০–৭৮%) আপডেট আসবে।"

    m["pre_session_fair"] = adap_par
    m["pre_session_under"] = adap_par + u_margin
    m["pre_session_over"] = max(1, adap_par - u_margin)

    radar_hdr = "1ST INNINGS BBL SESSION RADAR" if is_mens_bbl else "1ST INNINGS SESSION RADAR"
    session_block = (
        f"📈 <b><u>{radar_hdr}</u></b> <i>(Model Math • Conf: 58%)</i>\n"
        f"<pre>{sess_tbl}</pre>\n"
        f"<i>{sess_note}</i>"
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
    hdr_lbl = "CONFIRMED BAT-FLIP • MATCH SNIPER" if is_mens_bbl else "CONFIRMED TOSS • MATCH SNIPER"
    toss_lbl = "Bat-Flip" if is_mens_bbl else "Toss"

    return (
        f"{_match_top_line(m)}\n"
        f"🪙 <b><u>{hdr_lbl}</u></b>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"📢 <b>{toss_lbl}:</b> {toss_str}{audit_line}\n"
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
    is_mens_bbl = bool(m.get("is_mens_bbl"))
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

    if is_mens_bbl and inn1["overs"] <= 10.0:
        accel_note += " (মনে রেখো: ১০ ওভার পর ২-ওভার Power Surge বাকি আছে!)"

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

    if fmt == "ODI":
        pp2_mid, pp2_lbl = round(target * 0.20), "10-Over PP"
    elif fmt == "HUNDRED":
        pp2_mid, pp2_lbl = round(target * 0.27), "25-Ball PP"
    elif m.get("is_mens_bbl"):
        pp2_mid, pp2_lbl = round(target * 0.21), "4-Over PP (BBL)"
    else:
        pp2_mid, pp2_lbl = round(target * 0.30), "6-Over PP"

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
        call_line = "<i>No Sniper Fired — Capital Protected</i>"

    sess_lines = []
    act_r = m.get("inn1_actual_runs")
    if act_r is not None and m.get("format") != "TEST":
        pf = m.get("pre_session_fair")
        if pf is not None:
            err = act_r - pf
            sess_lines.append(f"• <b>1st Inn Par Audit:</b> Fair <code>{pf}</code> ➔ Actual <code>{act_r}</code> (<code>{err:+d}</code>)")
        for b in (m.get("session_bets") or []):
            if b.get("call") in ("UNDER", "OVER") and b.get("line") is not None:
                hit = (act_r < float(b["line"])) if b["call"] == "UNDER" else (act_r > float(b["line"]))
                sess_lines.append(f"• <b>Live Bet:</b> <code>BET {b['call']} {b['line']}</code> ➔ {'✅ HIT' if hit else '❌ MISS'}")

    bucket, _, is_mens_bbl = _resolve_bucket(m)
    t_out = m.get("toss_lab_outcome") or ""
    if t_out == "UNVERIFIED":
        toss_audit_txt = "• <b>Toss Data:</b> ⚪ Unverified (Inferred — Excluded from Stats)"
    elif t_out:
        t_lbl = "Bat-Flip" if is_mens_bbl else "Toss"
        mr_out = m.get("multi_rule_outcomes") or {}
        mr_str = " | ".join(
            f"{k.split('_')[0]}:{'✅' if v=='HIT' else ('❌' if v=='MISS' else '⛔')}"
            for k, v in mr_out.items()
        )
        toss_audit_txt = f"• <b>{t_lbl} ({esc(bucket)}):</b> Winner <code>{esc(m.get('actual_toss_winner', 'TBA'))}</code> | {mr_str or esc(t_out)}"
    else:
        toss_audit_txt = ""

    extra_block = ""
    if sess_lines or toss_audit_txt:
        extra_items = sess_lines + ([toss_audit_txt] if toss_audit_txt else [])
        extra_block = "\n\n<b><u>SESSION &amp; TOSS AUDIT</u></b>\n" + "\n".join(extra_items)

    m["telemetry_snapshot"] = {
        "bucket": bucket,
        "venue": m.get("venue"),
        "roof_status": m.get("roof_status", "OPEN"),
        "local_slot": m.get("local_slot"),
        "dew_spread": m.get("toss_lab_dew"),
        "wind_kmh": m.get("toss_lab_wind"),
        "true_home": m.get("true_home_team"),
        "toss_verified": bool(m.get("toss_verified")),
        "toss_winner": m.get("actual_toss_winner"),
        "multi_rule_outcomes": m.get("multi_rule_outcomes") or {},
        "inn1_actual": act_r,
        "pre_fair": m.get("pre_session_fair"),
        "sniper_outcome": m.get("sniper_outcome")
    }

    total_settled = ledger["wins"] + ledger["losses"]
    acc = round((ledger["wins"] / total_settled) * 100.0, 1) if total_settled > 0 else 100.0
    net_sign = "+" if ledger["net_units"] >= 0 else ""

    return (
        f"{_match_top_line(m)}\n"
        f"🏁 <b><u>MATCH ENDED • FULL SYSTEM AUDIT</u></b>\n"
        f"🏆 <b>Result:</b> <i>{esc(status)}</i>\n"
        f"📊 {score_line}\n\n"
        f"<b><u>SNIPER CALLS</u></b>\n"
        f"{call_line}{extra_block}\n\n"
        f"<blockquote>📈 <b><u>RECORD:</u></b> <code>{ledger['wins']}W - {ledger['losses']}L</code> | <b>Accuracy:</b> <code>{acc}%</code> | <b>Net:</b> <code>{net_sign}{ledger['net_units']:.2f}u</code> <i>(Capital Saved on <code>{ledger['dropped']}</code> Dropped Games)</i></blockquote>"
    )


# ==================== ISOLATED BUCKET TRACKERS & 5:55 AM DAILY RECAP ====================

def ensure_oos_tracker(state: dict) -> dict:
    oos = state.setdefault("oos_tracker", {})
    defaults = {
        "target": INTL_TARGET_MATCHES,
        "played_hits": 0,
        "played_total": 0,
        "session_bet_hits": 0,
        "session_bet_total": 0,
        "counted_toss_ids": [],
        "counted_session_ids": []
    }
    for k, v in defaults.items():
        oos.setdefault(k, v)
    state.setdefault("bucket_trackers", {})
    state.setdefault("team_flip_stats", {})
    return oos


def _ensure_bucket(state: dict, bucket: str) -> dict:
    bt = state.setdefault("bucket_trackers", {})
    target = INTL_TARGET_MATCHES if bucket == "INTL" else LEAGUE_TARGET_MATCHES
    b = bt.setdefault(bucket, {
        "target": target,
        "verified_matches": 0,
        "primary_hits": 0,
        "primary_total": 0,
        "skip_saved": 0,
        "skip_would_hit": 0,
        "rules": {}
    })
    b.setdefault("rules", {})
    return b


def update_oos_toss_tracker(state: dict, m: dict) -> bool:
    """Verified বাস্তব টস হলেই আলাদা বাকেট (INTL / BBL / Other Leagues) ও টিম ফ্লিপ স্ট্রিক আপডেট করে।"""
    outcome = m.get("toss_lab_outcome")
    mid = str(m.get("match_id") or "")
    if not outcome or outcome == "UNVERIFIED" or not m.get("toss_verified") or not mid:
        return False

    oos = ensure_oos_tracker(state)
    if mid in oos["counted_toss_ids"]:
        return False

    bucket, _, _ = _resolve_bucket(m)
    b = _ensure_bucket(state, bucket)
    b["verified_matches"] += 1

    if outcome in ("HIT", "MISS"):
        h = 1 if outcome == "HIT" else 0
        b["primary_total"] += 1
        b["primary_hits"] += h
        oos["played_total"] += 1
        oos["played_hits"] += h
    elif outcome == "SKIP_SAVED":
        b["skip_saved"] += 1
    elif outcome == "SKIP_WOULD_HIT":
        b["skip_would_hit"] += 1

    for rk, rv in (m.get("multi_rule_outcomes") or {}).items():
        if rv in ("HIT", "MISS"):
            b["rules"].setdefault(rk, [0, 0])
            b["rules"][rk][1] += 1
            if rv == "HIT":
                b["rules"][rk][0] += 1

    t1, t2 = m.get("t1"), m.get("t2")
    act = m.get("actual_toss_winner") or ""
    if t1 and t2 and act:
        tfs = state.setdefault("team_flip_stats", {})
        for tc in (t1, t2):
            tfs.setdefault(tc, [0, 0])
            tfs[tc][1] += 1
            if _is_same_team(act, tc, m):
                tfs[tc][0] += 1

    oos["counted_toss_ids"].append(mid)
    if len(oos["counted_toss_ids"]) > 200:
        oos["counted_toss_ids"] = oos["counted_toss_ids"][-200:]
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
    if len(oos["counted_session_ids"]) > 200:
        oos["counted_session_ids"] = oos["counted_session_ids"][-200:]
    return changed


def build_daily_audit_data(cycle_date: str, matches: list) -> dict:
    toss_rows = []
    played_h = played_t = 0
    skip_saved = skip_would = unverified_cnt = 0
    intl_cnt = league_cnt = 0
    bucket_counts = {}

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
        bucket, is_lg, _ = _resolve_bucket(m)
        bucket_counts[bucket] = bucket_counts.get(bucket, 0) + 1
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
            if t_out == "UNVERIFIED":
                unverified_cnt += 1
            elif t_out in ("HIT", "MISS"):
                played_t += 1
                if t_out == "HIT":
                    played_h += 1
            elif t_out == "SKIP_SAVED":
                skip_saved += 1
            elif t_out == "SKIP_WOULD_HIT":
                skip_would += 1

            toss_rows.append({
                "bucket": bucket,
                "match": f"{m['t1']} vs {m['t2']} ({m.get('format', 'T20')})",
                "local_slot": m.get("local_slot", ""),
                "pick": m.get("toss_lab_pick") or "",
                "raw_pick": m.get("toss_lab_raw_pick") or "",
                "actual": m.get("actual_toss_winner") or "",
                "outcome": t_out,
                "multi_rule_outcomes": m.get("multi_rule_outcomes") or {},
                "dew": m.get("toss_lab_dew"),
                "wind": m.get("toss_lab_wind")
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
                "bucket": bucket,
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
        "bucket_counts": bucket_counts,
        "toss_rows": toss_rows,
        "played_h": played_h,
        "played_t": played_t,
        "watch_h": 0,
        "watch_t": 0,
        "skip_saved": skip_saved,
        "skip_would": skip_would,
        "unverified_cnt": unverified_cnt,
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


def format_daily_audit_summary(audit: dict, oos: dict, bucket_trackers: dict = None, executive_note: str = "") -> str:
    cdate = audit["cycle_date"]
    tot_m = audit["total_matches"]
    b_str = " • ".join(f"{k}: {v}" for k, v in (audit.get("bucket_counts") or {}).items()) or "None"
    lines = [
        f"📊 <b><u>DAILY AUDIT SUMMARY</u> • <code>{esc(cdate)}</code></b>",
        f"Cycle: <code>06:10 AM ➔ 05:55 AM BDT</code> | Matches: <code>{tot_m}</code> <i>({esc(b_str)})</i>\n"
    ]

    p_acc = round((audit["played_h"] / audit["played_t"]) * 100.0, 1) if audit["played_t"] else 0.0
    lines.append(f"🪙 <b><u>1. TOSS &amp; BAT-FLIP SCORECARD</u></b> <i>(Verified Played: <code>{audit['played_h']}/{audit['played_t']}</code> • <code>{p_acc}%</code>)</i>")
    if audit["toss_rows"]:
        for r in audit["toss_rows"]:
            out = r["outcome"]
            b_tag = r["bucket"]
            mr = r.get("multi_rule_outcomes") or {}
            mr_txt = " | ".join(f"{k.split('_')[0]}:{'✅' if v=='HIT' else ('❌' if v=='MISS' else '⛔')}" for k, v in mr.items())
            if out == "UNVERIFIED":
                lines.append(f"• [{esc(b_tag)}] {esc(r['match'])} ➔ ⚪ <b>UNVERIFIED (Inferred)</b>")
            elif out == "SKIP_SAVED":
                lines.append(f"• [{esc(b_tag)}] {esc(r['match'])} ➔ ⛔ SKIP <b>🛡️ SAVED LOSS</b> (Act: {esc(r['actual'])})")
            elif out == "SKIP_WOULD_HIT":
                lines.append(f"• [{esc(b_tag)}] {esc(r['match'])} ➔ ⛔ SKIP <b>⚪ Would Hit</b> (Act: {esc(r['actual'])})")
            else:
                icon = "✅ HIT" if out == "HIT" else "❌ MISS"
                extra = f" [{mr_txt}]" if mr_txt else ""
                lines.append(f"• [{esc(b_tag)}] {esc(r['match'])} ➔ Pick: <b>{esc(r['pick'])}</b> | Act: {esc(r['actual'])} <b>{icon}</b>{extra}")
    else:
        lines.append("• <i>এই সাইকেলে কোনো ভেরিফায়েড টস রেকর্ড হয়নি।</i>")

    fav_pct = round((audit["fav_h"] / audit["fav_t"]) * 100.0, 1) if audit["fav_t"] else 0.0
    net_s = "+" if audit["day_net_u"] >= 0 else ""
    lines.append(
        f"\n🎯 <b><u>2. MATCH WINNER &amp; SNIPER AUDIT</u></b>\n"
        f"• <b>Pre-Toss Match Fav:</b> <code>{audit['fav_h']}/{audit['fav_t']}</code> (<code>{fav_pct}%</code>)\n"
        f"• <b>Sniper Fired:</b> <code>{audit['sniper_fired']}</code> | Record: <code>{audit['sniper_w']}W - {audit['sniper_l']}L</code> (<code>{net_s}{audit['day_net_u']:.2f}u</code>)\n"
        f"• <b>Manual Checks:</b> <code>{audit['manual_cnt']}</code> | <b>Dip Watch:</b> <code>{audit['dip_cnt']}</code> | <b>Dropped:</b> <code>{audit['drop_cnt']}</code>"
    )

    sb_pct = round((audit["sbet_h"] / audit["sbet_t"]) * 100.0, 1) if audit["sbet_t"] else 0.0
    lines.append(f"\n🏏 <b><u>3. 1ST INNINGS BET UNDER/OVER &amp; SESSION AUDIT</u></b>")
    if audit["session_rows"]:
        for sr in audit["session_rows"]:
            ov_tag = "50 Ov" if sr["fmt"] == "ODI" else ("100B" if sr["fmt"] == "HUNDRED" else "20 Ov")
            bet_parts = [f"BET {b['call']} {b['line']} {'✅ HIT' if b['hit'] else '❌ MISS'}" for b in sr["bets"]]
            if bet_parts:
                err_str = f" (Fair {sr['fair']}, {sr['err']:+d})" if sr["fair"] is not None else ""
                lines.append(f"• {esc(sr['match'])} ({ov_tag}): <b>{' | '.join(bet_parts)}</b> ➔ Actual: <code>{sr['actual']}</code>{err_str}")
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

    bt = bucket_trackers or {}
    lines.append(f"\n📈 <b><u>ISOLATED BUCKET TEST TRACKERS</u></b>")
    if bt:
        for bname in sorted(bt.keys()):
            bd = bt[bname]
            pt, ph = bd.get("primary_total", 0), bd.get("primary_hits", 0)
            p_pct = round((ph / pt) * 100.0, 1) if pt else 0.0
            r_parts = []
            for rk, (rh, rt) in sorted((bd.get("rules") or {}).items()):
                rp = round((rh / rt) * 100.0, 1) if rt else 0.0
                r_parts.append(f"{rk.split('_')[0]}: <code>{rh}/{rt}</code> ({rp}%)")
            r_line = (" | " + " • ".join(r_parts)) if r_parts else ""
            lines.append(
                f"• <b>{esc(bname)}</b> (<code>{bd.get('verified_matches', 0)}/{bd.get('target', 15)}</code>): "
                f"Primary <code>{ph}/{pt}</code> (<code>{p_pct}%</code>) | SKIP Saved <code>{bd.get('skip_saved', 0)}</code>{r_line}"
            )
    else:
        lines.append("• <i>ফ্রেশ বাকেট কাউন্টার সবে শুরু হয়েছে।</i>")

    oos_sb_t = int(oos.get("session_bet_total", 0))
    oos_sb_h = int(oos.get("session_bet_hits", 0))
    oos_sb_acc = round((oos_sb_h / oos_sb_t) * 100.0, 1) if oos_sb_t else 0.0
    lines.append(f"• <b>Cumulative Session UNDER/OVER:</b> <code>{oos_sb_h}/{oos_sb_t}</code> (<code>{oos_sb_acc}%</code>)")

    if executive_note:
        lines.append(f"\n<blockquote>📝 <b><u>AI EXECUTIVE NOTE:</u></b>\n<i>{esc(executive_note)}</i></blockquote>")

    return "\n".join(lines)


def format_ai_improvement_brief(cycle_date: str, brief: dict, oos: dict, bucket_trackers: dict = None) -> str:
    bt = bucket_trackers or {}
    intl_p = (bt.get("INTL") or {}).get("verified_matches", 0)
    bbl_p = (bt.get("BBL") or {}).get("verified_matches", 0)
    h_ai = "✅" if brief.get("ai_ok") else "⚠️"

    return (
        f"🧠 <b><u>AI DAILY IMPROVEMENT BRIEF</u> • <code>{esc(cycle_date)}</code></b>\n"
        f"<i>(Isolated Master Review অটো-লগ • INTL: <code>{intl_p}/{INTL_TARGET_MATCHES}</code> • BBL: <code>{bbl_p}/{LEAGUE_TARGET_MATCHES}</code>)</i>\n\n"
        f"🪙 <b><u>1. TOSS &amp; BBL BAT-FLIP IMPROVEMENT</u></b>\n"
        f"• {esc(brief.get('toss_improvement', 'পর্যাপ্ত নতুন টস ডেটা নেই।'))}\n\n"
        f"🎯 <b><u>2. MATCH WINNER &amp; SNIPER (AU Odds &amp; EV)</u></b>\n"
        f"• {esc(brief.get('match_sniper_improvement', 'মার্কেট অডস ও EV লগ করা হয়েছে।'))}\n\n"
        f"🏏 <b><u>3. SESSION BET UNDER/OVER &amp; BATTING PAR</u></b>\n"
        f"• {esc(brief.get('session_bet_improvement', 'সেশন ও পিচ পার স্কোর স্বাভাবিক আছে।'))}\n\n"
        f"⚙️ <b><u>4. CODE, WIND/ROOF &amp; API DIAGNOSTIC</u></b>\n"
        f"• {esc(brief.get('code_api_diagnostic', 'API ও শিডিউল সিস্টেম স্বাভাবিক চলেছে।'))}\n\n"
        f"<blockquote>📌 <b><u>VERDICT FOR TOMORROW:</u></b> <i>{esc(brief.get('verdict', 'রুল লক রেখে আরও নতুন ম্যাচের ডেটা সংগ্রহ চালু রাখো।'))}</i></blockquote>\n"
        f"Brief Engine: AI {h_ai}"
    )