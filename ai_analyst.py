import json
import re
import requests
from config import (
    GEMINI_API_KEY, GEMINI_PRIMARY_MODEL, GEMINI_FALLBACK_MODEL,
    MIN_MODEL_PROB, MIN_VALUE_EDGE
)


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


def _build_dynamic_fallback(match: dict, weather: dict, center: dict = None, market_flow_str: str = "") -> dict:
    """AI সাময়িকভাবে ডাউন থাকলেও ফিক্সড +14%/68% না দিয়ে ম্যাচের আসল ডেটা থেকে ডায়নামিক হিসাব করে।"""
    t1, t2 = match["t1"], match["t2"]
    t1_full, t2_full = match["t1_full"], match["t2_full"]
    par = int(match.get("par_score", 165))
    chase_pct = int(match.get("chase_pct", 54))
    defend_pct = max(20, 100 - chase_pct)
    dew_tag = weather.get("dew_tag", "Moderate Dew")
    dew_spread = weather.get("dew_spread", 3.5)
    pitch = match.get("pitch", "Balanced T20 Surface")

    # ওপেনিং অডস থাকলে সেখান থেকে ফেভারিট ও বেস প্রোবাবিলিটি নেওয়া
    o1 = match.get("open_t1_odds")
    o2 = match.get("open_t2_odds")
    if o1 and o2 and o1 > 1.01 and o2 > 1.01:
        imp1 = 1.0 / o1
        imp2 = 1.0 / o2
        p1 = round((imp1 / (imp1 + imp2)) * 100.0, 1)
        p2 = round(100.0 - p1, 1)
        if p1 >= p2:
            fav, dog, base_prob = t1, t2, min(68.0, max(53.0, p1))
        else:
            fav, dog, base_prob = t2, t1, min(68.0, max(53.0, p2))
    else:
        fav, dog = t1, t2
        base_prob = round(min(62.0, max(54.0, 52.0 + ((chase_pct - 50) * 0.4))), 1)

    # আসল Chase % ও Dew অনুযায়ী ডায়নামিক টস সুইং
    if "High" in dew_tag:
        fav_swing = max(6, min(12, round((chase_pct - 44) * 0.45) + 3))
        dog_swing = max(3, fav_swing - 4)
        dew_note = f"{dew_spread}°C ডিউ স্প্রেডে ({dew_tag}) ওভার ৮-এর পর বল ভেজা হয়ে স্পিনারদের গ্রিপ কমবে এবং চেজিং সহজ হবে।"
        toss_pref = "Bowl First"
        trap_call = "Bat First"
    elif "Moderate" in dew_tag:
        fav_swing = max(5, min(9, round((chase_pct - 46) * 0.4) + 2))
        dog_swing = max(3, fav_swing - 3)
        dew_note = f"{dew_spread}°C ডিউ স্প্রেডে ({dew_tag}) ২য় ইনিংসের শেষ দিকে হালকা শিশির পড়তে পারে; পেসারদের কাটার কার্যকর হবে।"
        toss_pref = "Bowl First" if chase_pct >= 52 else "Bat First"
        trap_call = "Bat First" if toss_pref == "Bowl First" else "Bowl First"
    else:
        fav_swing = max(3, min(7, abs(chase_pct - 50) // 2 + 3))
        dog_swing = max(2, fav_swing - 2)
        dew_note = f"{dew_spread}°C ডিউ স্প্রেডে ({dew_tag}) আউটফিল্ড শুকনো থাকবে; ২য় ইনিংসেও স্পিনাররা স্বাভাবিক গ্রিপ ও টার্ন পাবে।"
        toss_pref = "Bowl First" if chase_pct >= 55 else "Bat First"
        trap_call = "Bat First" if toss_pref == "Bowl First" else "Bowl First"

    proj_win = round(min(74.0, max(58.0, base_prob + (fav_swing * 0.65))), 1)
    min_req_odds = round(100.0 / max(15.0, (max(MIN_MODEL_PROB, proj_win) - MIN_VALUE_EDGE)), 2)
    flow_line = market_flow_str or f"{t1} বনাম {t2} ওপেনিং মার্কেট স্থিতিশীল; টসের পর লাইভ অডস ভেরিফাই হবে।"

    # স্কোয়াড অডিট (POST_TOSS-এ Playing XI পাওয়া গেলে তা উল্লেখ করবে)
    xi_t1 = (center or {}).get("xi_t1") or []
    xi_t2 = (center or {}).get("xi_t2") or []
    if xi_t1 or xi_t2:
        squad_txt = f"{t1_full} ({len(xi_t1)} প্লেয়ার) ও {t2_full} ({len(xi_t2)} প্লেয়ার)-এর একাদশ ফিডে এসেছে; মূল লাইনআপ ভারসাম্যপূর্ণ।"
    else:
        squad_txt = "দুটো দলই মূল স্কোয়াড নিয়ে মাঠে নামছে; বড় কোনো ইনজুরি শক নেই।"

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
            f"Venue + Pitch Fit: এই মাঠে চেজিং উইন রেট {chase_pct}% এবং গড় পার স্কোর {par}; {pitch}-এ {fav}-এর ব্যাটিং ডেপথ এগিয়ে।",
            f"Condition Read: {dew_note}"
        ],
        "needs_toss_more": [
            f"Bat-1st vs. Chase Split: এই ভেন্যুতে চেজিং উইন রেট {chase_pct}% বনাম ডিফেন্ডিং {defend_pct}%—{dog}-এর জন্য কন্ডিশন পক্ষে থাকা জরুরি।",
            f"Dew & Bowling Impact: {dew_note}",
            f"1st-Innings Par Target: আগে ব্যাট করলে অন্তত {par + 6}–{par + 12} রান না তুললে {dog} চাপে পড়বে।"
        ],
        "trigger_fire": f"যদি {fav} টস জিতে {toss_pref} নেয় (অথবা {dog} {trap_call} নেয়) + XI ফুল স্ট্রেংথ থাকে + অডস {min_req_odds}+ থাকে ➔ {fav} A+ SNIPER ON।",
        "trigger_drop": f"যদি {dog} টস জিতে {toss_pref} নেয় ➔ কন্ডিশন অ্যাডভান্টেজ ওদের হাতে চলে যাবে (Close Match) ➔ NO BET / DROP।",
        "squad_audit": squad_txt,
        "key_risk": f"পাওয়ারপ্লেতে দ্রুত ২–৩ উইকেট হারালে {fav}-এর রান রেট চাপে পড়তে পারে।"
    }


def _call_gemini_rest(prompt: str) -> tuple[dict, str]:
    """সরাসরি Gemini REST API কল করে (কোনো SDK ভার্সন এরর ছাড়াই)।"""
    if not GEMINI_API_KEY:
        return {}, "Missing GEMINI_API_KEY"

    # ফ্রি-টিয়ার ফ্রেন্ডলি ফ্ল্যাশ মডেল আগে রেখে সিরিয়ালি ফলব্যাক চেইন
    candidates = [
        GEMINI_FALLBACK_MODEL,
        "gemini-2.5-flash",
        "gemini-2.0-flash",
        "gemini-1.5-flash",
        GEMINI_PRIMARY_MODEL
    ]
    models_to_try = []
    for m_name in candidates:
        if m_name and m_name not in models_to_try:
            models_to_try.append(m_name)

    last_err = "No models tried"
    for model_name in models_to_try:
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


def analyze_match_with_ai(match: dict, weather: dict, center: dict = None, stage: str = "PRE_TOSS", market_flow_str: str = "") -> dict:
    fallback = _build_dynamic_fallback(match, weather, center=center, market_flow_str=market_flow_str)

    t1, t2 = match["t1"], match["t2"]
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

    prompt = f"""
You are a sharp quantitative cricket betting analyst. Analyze this match and return ONLY valid JSON matching the exact schema below. Write all explanatory text in natural, concise Bengali (keep cricket terms like Powerplay, Dew, Bowl First, Bat First, Chase, Par Score, Playing XI in English).

CRITICAL ACCURACY RULES:
- Match Dew commentary strictly to the provided Dew Tag ({weather['dew_tag']}, Spread {weather['dew_spread']}°C). If Low Dew, NEVER mention wet ball or spinners losing grip.
- Calculate realistic, match-specific percentages based on team strength, venue chase rate ({match['chase_pct']}%), par score ({match['par_score']}), and opening odds. Do NOT reuse generic numbers.
- "favored_team", "toss_edge_team", and "needs_toss_team" MUST be exact short codes: either "{t1}" or "{t2}".

MATCH CONTEXT ({stage}):
- Fixture: {match['t1_full']} ({t1}) vs {match['t2_full']} ({t2})
- Series: {match['series']} ({match['format']} • {match['category']})
- Venue: {match['venue']} | Pitch: {match['pitch']} | Venue Par: {match['par_score']} | Chase Win%: {match['chase_pct']}%
- Weather: Temp {weather['temp']}°C | Humidity {weather['humidity']}% | Rain {weather['rain_pct']}% | Dew Spread {weather['dew_spread']}°C ({weather['dew_tag']})
- Opening Odds: {t1} @ {match.get('open_t1_odds') or 'N/A'} vs {t2} @ {match.get('open_t2_odds') or 'N/A'}
- Market Flow: {market_flow_str or 'N/A'}
{xi_info}

RETURN EXACT JSON SCHEMA:
{{
  "favored_team": "{t1} or {t2}",
  "base_win_prob": 56.5,
  "xi_impact_delta": 0.0,
  "pitch_type": "Short English pitch summary (e.g. Batting-Friendly / Spin-Assist)",
  "toss_edge_team": "{t1} or {t2}",
  "needs_toss_team": "{t1} or {t2}",
  "toss_edge": [
    "Market Flow: ...",
    "Asymmetric Toss Swing: ...",
    "Venue + Pitch + Phase Fit: ...",
    "Condition & Captain Read: ..."
  ],
  "needs_toss_more": [
    "Bat-1st vs. Chase Split: ...",
    "Dew & Bowling Impact: ...",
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

    # AI-র পাওয়া ডেটা ভ্যালিডেট করে পরিষ্কারভাবে মার্জ করা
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
        result["base_win_prob"] = round(min(74.0, max(50.0, bp)), 1)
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