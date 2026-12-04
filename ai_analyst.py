import json
import re
import requests
from config import (
    GEMINI_API_KEY, GEMINI_PRIMARY_MODEL, GEMINI_FALLBACK_MODEL,
    MIN_MODEL_PROB, MIN_VALUE_EDGE
)

_DISCOVERED_MODELS_CACHE = None


def _extract_json_block(text: str) -> dict:
    if not text:
        return {}
    cleaned = re.sub(r"```(?:json)?", "", text, flags=re.IGNORECASE).replace("```", "").strip()
    try:
        data = json.loads(cleaned)
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    m = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
    if m:
        try:
            data = json.loads(m.group(0))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {}


def _discover_active_gemini_models() -> list:
    """Google API থেকে সরাসরি বর্তমানে চালু থাকা generateContent মডেলগুলো অটো-খুঁজে বের করে।"""
    global _DISCOVERED_MODELS_CACHE
    if _DISCOVERED_MODELS_CACHE is not None:
        return _DISCOVERED_MODELS_CACHE

    discovered = []
    try:
        url = f"https://generativelanguage.googleapis.com/v1beta/models?key={GEMINI_API_KEY}"
        res = requests.get(url, timeout=15)
        if res.status_code == 200:
            models = res.json().get("models") or []
            flash_list = []
            pro_list = []
            for m in models:
                methods = m.get("supportedGenerationMethods") or []
                name = (m.get("name") or "").replace("models/", "")
                if "generateContent" not in methods or "gemini" not in name.lower():
                    continue
                if any(bad in name.lower() for bad in ["embedding", "aqa", "vision", "imagen", "tts", "audio"]):
                    continue
                if "flash" in name.lower():
                    flash_list.append(name)
                elif "pro" in name.lower():
                    pro_list.append(name)
            # নতুন ভার্সন (3.x -> 2.5 -> 2.0) আগে রাখার জন্য রিভার্স সর্ট
            flash_list.sort(reverse=True)
            pro_list.sort(reverse=True)
            discovered = flash_list[:4] + pro_list[:2]
            print(f"[AI Discovery] Active models found: {discovered}")
    except Exception as e:
        print(f"[AI Discovery Warn] {e}")

    _DISCOVERED_MODELS_CACHE = discovered
    return discovered


def _call_gemini_rest(prompt: str) -> tuple[dict, str]:
    """Gemini 3.0 + Auto-Model Discovery চেইন (আর কখনো 404 এররে আটকাবে না)।"""
    if not GEMINI_API_KEY:
        return {}, "Missing GEMINI_API_KEY"

    seed_models = [
        GEMINI_PRIMARY_MODEL,
        "gemini-3.0-flash",
        "gemini-3.0-flash-preview",
        GEMINI_FALLBACK_MODEL
    ]
    models_to_try = []
    for m_name in seed_models:
        if m_name and m_name not in models_to_try:
            models_to_try.append(m_name)

    def _try_list(mlist: list) -> tuple[dict, str]:
        last_err = "No models tried"
        for model_name in mlist:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={GEMINI_API_KEY}"
            payload = {
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {
                    "temperature": 0.3,
                    "responseMimeType": "application/json"
                }
            }
            try:
                res = requests.post(url, json=payload, timeout=25)
                if res.status_code == 200:
                    body = res.json()
                    cands = body.get("candidates") or []
                    if cands:
                        parts = (cands[0].get("content") or {}).get("parts") or []
                        raw_text = "".join(p.get("text", "") for p in parts)
                        parsed = _extract_json_block(raw_text)
                        if parsed:
                            print(f"[AI Success] Model: {model_name}")
                            return parsed, model_name
                    last_err = f"{model_name}: Empty/Unparseable JSON"
                else:
                    err_snippet = res.text[:160].replace("\n", " ")
                    last_err = f"{model_name} HTTP {res.status_code}: {err_snippet}"
                    print(f"[AI Retry] {last_err}")
            except Exception as e:
                last_err = f"{model_name} Exception: {e}"
                print(f"[AI Retry] {last_err}")
        return {}, last_err

    parsed, info = _try_list(models_to_try)
    if parsed:
        return parsed, info

    # প্রাইমারি মডেলগুলো ফেইল করলে Google-এর লাইভ মডেল লিস্ট থেকে অটো-ডিসকভার করে ট্রাই করবে
    extra = [m for m in _discover_active_gemini_models() if m not in models_to_try]
    if extra:
        return _try_list(extra)
    return {}, info


def _build_dynamic_fallback(match: dict, weather: dict, center: dict = None, market_flow_str: str = "") -> dict:
    """AI সাময়িকভাবে ডাউন থাকলেও ফরম্যাট (T20/HUNDRED/ODI/TEST) ও আসল ডেটা অনুযায়ী ডায়নামিক বিশ্লেষণ দেয়।"""
    t1, t2 = match["t1"], match["t2"]
    t1_full, t2_full = match["t1_full"], match["t2_full"]
    fmt = match.get("format", "T20")
    par = int(match.get("par_score", 168))
    chase_pct = int(match.get("chase_pct", 54))
    defend_pct = max(20, 100 - chase_pct)
    dew_tag = weather.get("dew_tag", "Moderate Dew")
    dew_spread = weather.get("dew_spread", 3.5)
    pitch = match.get("pitch", "Balanced Surface")

    o1 = match.get("open_t1_odds")
    o2 = match.get("open_t2_odds")
    o_draw = match.get("open_draw_odds")

    if o1 and o2 and o1 > 1.01 and o2 > 1.01:
        imp1, imp2 = 1.0 / o1, 1.0 / o2
        imp_d = (1.0 / o_draw) if (fmt == "TEST" and o_draw and o_draw > 1.01) else 0.0
        tot = imp1 + imp2 + imp_d
        p1 = round((imp1 / tot) * 100.0, 1)
        p2 = round((imp2 / tot) * 100.0, 1)
        if p1 >= p2:
            fav, dog, base_prob = t1, t2, min(68.0, max(48.0 if fmt == "TEST" else 53.0, p1))
        else:
            fav, dog, base_prob = t2, t1, min(68.0, max(48.0 if fmt == "TEST" else 53.0, p2))
    else:
        fav, dog = t1, t2
        base_prob = 52.0 if fmt == "TEST" else round(min(62.0, max(54.0, 52.0 + ((chase_pct - 50) * 0.4))), 1)

    xi_t1 = (center or {}).get("xi_t1") or []
    xi_t2 = (center or {}).get("xi_t2") or []
    squad_txt = (
        f"{t1_full} ({len(xi_t1)}) ও {t2_full} ({len(xi_t2)})-এর প্লেয়িং একাদশ আপডেট হয়েছে; মূল লাইনআপ ব্যালেন্সড।"
        if (xi_t1 or xi_t2)
        else "দুটো দলই মূল স্কোয়াড নিয়ে মাঠে নামছে; বড় কোনো ইনজুরি শক নেই।"
    )
    flow_line = market_flow_str or f"{t1} বনাম {t2} ওপেনিং মার্কেট স্থিতিশীল; টসের পর লাইভ অডস ভেরিফাই হবে।"

    # টেস্ট ম্যাচের জন্য আলাদা ৫-দিনের ব্যাকআপ লজিক
    if fmt == "TEST":
        rain_days = int(weather.get("test_rain_days", 0))
        toss_pref = "Bat First" if any(k in pitch.lower() for k in ["spin", "slow", "flat", "batting"]) else "Bowl First"
        trap_call = "Bowl First" if toss_pref == "Bat First" else "Bat First"
        min_req = round(100.0 / max(15.0, (max(56.0, base_prob + 4.0) - MIN_VALUE_EDGE)), 2)
        rain_note = (
            f"৫ দিনে {rain_days} দিন বৃষ্টির ঝুঁকি থাকায় Draw হওয়ার সম্ভাবনা বেশি।"
            if rain_days >= 2
            else f"৫ দিনের আবহাওয়া পরিষ্কার ({rain_days} দিন হালকা বৃষ্টির শঙ্কা), তাই ফলাফল আসার সম্ভাবনা উজ্জ্বল।"
        )
        return {
            "ai_ok": False,
            "favored_team": fav,
            "base_win_prob": base_prob,
            "xi_impact_delta": 0.0,
            "pitch_type": pitch,
            "toss_edge_team": fav,
            "needs_toss_team": dog,
            "toss_edge": [
                f"Market Flow: {flow_line}",
                f"5-Day Pitch & Toss Call: {pitch} পিচে {fav} টস জিতে {toss_pref} নিলে প্রথম ইনিংসে বড় লিডের ভিত্তি গড়তে পারবে।",
                f"1st Innings Par Benchmark: এই মাঠে টেস্টের ১ম ইনিংসের গড় পার স্কোর {par}; ৪র্থ ইনিংসে ব্যাটিং কঠিন হবে।",
                f"Weather & Draw Radar: {rain_note}"
            ],
            "needs_toss_more": [
                f"4th Innings Pressure: টেস্টে পরে ব্যাট করলে {dog}-এর টপ অর্ডার টার্ন ও বাউন্সে চাপে পড়তে পারে।",
                f"1st Innings Floor: আগে ব্যাট করে অন্তত {par}+ রান না তুললে ফলো-অন বা লিডের চাপ বাড়বে।",
                f"Rain Factor: {rain_note}"
            ],
            "trigger_fire": f"যদি {fav} টস জিতে {toss_pref} নেয় + XI ফুল স্ট্রেংথ থাকে + ভারী বৃষ্টি না থাকে + অডস {min_req}+ হয় ➔ {fav} TEST SNIPER ON।",
            "trigger_drop": f"যদি {dog} টস জিতে {toss_pref} নেয় বা ৫ দিনে ২+ দিন ভারী বৃষ্টির শঙ্কা থাকে ➔ NO BET / DROP।",
            "squad_audit": squad_txt,
            "key_risk": "সকালের সেশনে নতুন বলে দ্রুত ৩–৪ উইকেট পড়ে যাওয়া বা বৃষ্টির কারণে ওভার নষ্ট হওয়া।"
        }

    # T20 / HUNDRED / ODI ব্যাকআপ লজিক
    fmt_lbl = "১০০-বল" if fmt == "HUNDRED" else ("৫০-ওভার ODI" if fmt == "ODI" else "২০-ওভার T20")
    par_margin = 18 if fmt == "ODI" else 8

    if "High" in dew_tag:
        fav_swing = max(6, min(11, round((chase_pct - 44) * 0.4) + 3))
        dog_swing = max(3, fav_swing - 3)
        dew_note = f"{dew_spread}°C ডিউ স্প্রেডে ({dew_tag}) ২য় ইনিংসে বল ভেজা হয়ে স্পিনারদের গ্রিপ কমবে এবং চেজিং সহজ হবে।"
        toss_pref, trap_call = "Bowl First", "Bat First"
    elif "Moderate" in dew_tag:
        fav_swing = max(4, min(8, round((chase_pct - 46) * 0.35) + 2))
        dog_swing = max(2, fav_swing - 2)
        dew_note = f"{dew_spread}°C ডিউ স্প্রেডে ({dew_tag}) ২য় ইনিংসের শেষ দিকে হালকা শিশির পড়তে পারে; পেসারদের কাটার কার্যকর হবে।"
        toss_pref = "Bowl First" if chase_pct >= 52 else "Bat First"
        trap_call = "Bat First" if toss_pref == "Bowl First" else "Bowl First"
    else:
        fav_swing = max(3, min(6, abs(chase_pct - 50) // 2 + 2))
        dog_swing = max(2, fav_swing - 1)
        dew_note = f"{dew_spread}°C ডিউ স্প্রেডে ({dew_tag}) আউটফিল্ড শুকনো থাকবে; ২য় ইনিংসেও স্পিনাররা স্বাভাবিক গ্রিপ ও টার্ন পাবে।"
        toss_pref = "Bowl First" if chase_pct >= 55 else "Bat First"
        trap_call = "Bat First" if toss_pref == "Bowl First" else "Bowl First"

    proj_win = round(min(74.0, max(58.0, base_prob + (fav_swing * 0.65))), 1)
    min_req_odds = round(100.0 / max(15.0, (max(MIN_MODEL_PROB, proj_win) - MIN_VALUE_EDGE)), 2)

    return {
        "ai_ok": False,
        "favored_team": fav,
        "base_win_prob": base_prob,
        "xi_impact_delta": 0.0,
        "pitch_type": pitch,
        "toss_edge_team": fav,
        "needs_toss_team": dog,
        "toss_edge": [
            f"Market Flow: {flow_line}",
            f"Asymmetric Toss Swing: {fav} টস জিতে {toss_pref} নিলে উইন চান্স +{fav_swing}% বেড়ে প্রায় {proj_win}% হতে পারে, যেখানে {dog} জিতলে সুইং +{dog_swing}%।",
            f"Venue + {fmt_lbl} Fit: এই মাঠে চেজিং উইন রেট {chase_pct}% এবং {fmt_lbl} গড় পার স্কোর {par}; {pitch}-এ {fav}-এর ব্যাটিং ডেপথ এগিয়ে।",
            f"Condition Read: {dew_note}"
        ],
        "needs_toss_more": [
            f"Bat-1st vs. Chase Split: এই ভেন্যুতে চেজিং উইন রেট {chase_pct}% বনাম ডিফেন্ডিং {defend_pct}%—{dog}-এর জন্য কন্ডিশন পক্ষে থাকা জরুরি।",
            f"Dew & Bowling Impact: {dew_note}",
            f"1st-Innings Par Target: {fmt_lbl} ম্যাচে আগে ব্যাট করে অন্তত {par + par_margin // 2}–{par + par_margin} রান না তুললে {dog} চাপে পড়বে।"
        ],
        "trigger_fire": f"যদি {fav} টস জিতে {toss_pref} নেয় (অথবা {dog} {trap_call} নেয়) + XI ফুল স্ট্রেংথ থাকে + অডস {min_req_odds}+ থাকে ➔ {fav} A+ SNIPER ON।",
        "trigger_drop": f"যদি {dog} টস জিতে {toss_pref} নেয় ➔ কন্ডিশন অ্যাডভান্টেজ ওদের হাতে চলে যাবে (Close Match) ➔ NO BET / DROP।",
        "squad_audit": squad_txt,
        "key_risk": f"শুরুর পাওয়ারপ্লেতে দ্রুত ২–৩ উইকেট হারালে {fav}-এর রান রেট চাপে পড়তে পারে।"
    }


def analyze_match_with_ai(match: dict, weather: dict, center: dict = None, stage: str = "PRE_TOSS", market_flow_str: str = "") -> dict:
    fallback = _build_dynamic_fallback(match, weather, center=center, market_flow_str=market_flow_str)

    t1, t2 = match["t1"], match["t2"]
    fmt = match.get("format", "T20")
    xi_info = ""
    if center:
        xi_t1 = ", ".join((center.get("xi_t1") or [])[:11]) or "Not listed yet"
        xi_t2 = ", ".join((center.get("xi_t2") or [])[:11]) or "Not listed yet"
        xi_info = (
            f"Toss Winner: {center.get('toss_winner') or 'Pending'} | "
            f"Decision: {center.get('toss_decision') or 'Pending'}\n"
            f"{t1} Playing XI: {xi_t1}\n"
            f"{t2} Playing XI: {xi_t2}\n"
        )

    format_rules = {
        "T20": "This is a 20-over T20 match. Focus on Powerplay (6 ov), Dew impact in 2nd innings, Death bowling, and T20 par score.",
        "HUNDRED": "This is a 100-ball (The Hundred) match. Refer to 25-ball Powerplay, 50-ball midpoint, and 100-ball par score — NEVER refer to 20 overs.",
        "ODI": "This is a 50-over ODI match. Focus on 10-over Powerplay, Middle Overs (11-40) spin/strike rotation, and realistic 50-over par score (~240-300). NEVER use T20 scores.",
        "TEST": f"This is a 5-day TEST match. Focus on Day 1 pitch movement, 1st innings par (~{match['par_score']}), 4th innings deterioration, and Draw risk (5-day rain days: {weather.get('test_rain_days', 0)})."
    }.get(fmt, "Analyze according to the exact match format.")

    odds_line = f"{t1} @ {match.get('open_t1_odds') or 'N/A'} vs {t2} @ {match.get('open_t2_odds') or 'N/A'}"
    if fmt == "TEST" and match.get("open_draw_odds"):
        odds_line += f" | Draw @ {match['open_draw_odds']}"

    prompt = f"""
You are an elite quantitative cricket analyst. Analyze this match and return ONLY valid JSON matching the exact schema below. Write all explanatory text in natural, concise Bengali (keep cricket terms like Powerplay, Dew, Bowl First, Bat First, Chase, Par Score, Playing XI, Draw in English).

FORMAT RULE:
- {format_rules}

CRITICAL ACCURACY RULES:
- Match Dew commentary strictly to Dew Tag ({weather['dew_tag']}, Spread {weather['dew_spread']}°C). If Low Dew, NEVER mention wet ball or spinners losing grip.
- Factor in genuine team strength, squad depth, and format suitability to pick the true "favored_team". Do NOT blindly default to Team 1.
- "favored_team", "toss_edge_team", and "needs_toss_team" MUST be exact short codes: either "{t1}" or "{t2}".

MATCH CONTEXT ({stage}):
- Fixture: {match['t1_full']} ({t1}) vs {match['t2_full']} ({t2})
- Series: {match['series']} ({fmt} • {match['category']})
- Venue: {match['venue']} | Pitch: {match['pitch']} | Format Par: {match['par_score']} | Chase Win%: {match['chase_pct']}%
- Weather: Temp {weather['temp']}°C | Humidity {weather['humidity']}% | Rain {weather['rain_pct']}% | Dew Spread {weather['dew_spread']}°C ({weather['dew_tag']})
- Opening Odds: {odds_line}
- Market Flow: {market_flow_str or 'N/A'}
{xi_info}

RETURN EXACT JSON SCHEMA:
{{
  "favored_team": "{t1} or {t2}",
  "base_win_prob": 58.0,
  "xi_impact_delta": 0.0,
  "pitch_type": "Short English pitch summary",
  "toss_edge_team": "{t1} or {t2}",
  "needs_toss_team": "{t1} or {t2}",
  "toss_edge": [
    "Market Flow: ...",
    "Asymmetric Toss Swing: ...",
    "Venue + Format Fit: ...",
    "Condition & Form Read: ..."
  ],
  "needs_toss_more": [
    "Bat-1st vs. Chase Split: ...",
    "Dew / Pitch Impact: ...",
    "1st-Innings Par Target: ..."
  ],
  "trigger_fire": "One concise Bengali trigger condition with realistic minimum odds",
  "trigger_drop": "One concise Bengali drop condition",
  "squad_audit": "One concise Bengali sentence evaluating Playing XI strength/absences",
  "key_risk": "One concise Bengali sentence on the biggest upset risk"
}}
""".strip()

    parsed, info = _call_gemini_rest(prompt)
    if not parsed:
        print(f"[AI Fallback Used] Reason: {info}")
        return fallback

    result = dict(fallback)
    result["ai_ok"] = True

    valid_teams = {t1, t2}
    if parsed.get("favored_team") in valid_teams:
        result["favored_team"] = parsed["favored_team"]
    if parsed.get("toss_edge_team") in valid_teams:
        result["toss_edge_team"] = parsed["toss_edge_team"]
    if parsed.get("needs_toss_team") in valid_teams:
        result["needs_toss_team"] = parsed["needs_toss_team"]

    try:
        bp = float(parsed.get("base_win_prob", result["base_win_prob"]))
        min_bp = 42.0 if fmt == "TEST" else 50.0
        result["base_win_prob"] = round(min(76.0, max(min_bp, bp)), 1)
    except Exception:
        pass

    try:
        xd = float(parsed.get("xi_impact_delta", 0.0))
        result["xi_impact_delta"] = round(min(5.0, max(-10.0, xd)), 1)
    except Exception:
        pass

    for str_key in ["pitch_type", "trigger_fire", "trigger_drop", "squad_audit", "key_risk"]:
        val = parsed.get(str_key)
        if isinstance(val, str) and len(val.strip()) > 3:
            result[str_key] = val.strip()

    if isinstance(parsed.get("toss_edge"), list) and len(parsed["toss_edge"]) >= 2:
        result["toss_edge"] = [str(x).strip() for x in parsed["toss_edge"][:4] if str(x).strip()]
    if isinstance(parsed.get("needs_toss_more"), list) and len(parsed["needs_toss_more"]) >= 2:
        result["needs_toss_more"] = [str(x).strip() for x in parsed["needs_toss_more"][:3] if str(x).strip()]

    return result