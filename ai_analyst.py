import json
import os
import re
import time
import requests
from config import GEMINI_API_KEY, MIN_MODEL_PROB, MIN_VALUE_EDGE

_DISCOVERED_MODELS_CACHE = None
_FOREIGN_SCRIPT_RE = re.compile(
    r"[\u0400-\u04FF\u0370-\u03FF\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF\u0900-\u097F\u4E00-\u9FFF]+"
)


def _clean_bn_text(text: str) -> str:
    if not text:
        return ""
    cleaned = _FOREIGN_SCRIPT_RE.sub("", str(text))
    return re.sub(r"\s{2,}", " ", cleaned).strip()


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

    decoder = json.JSONDecoder()
    best_obj = {}
    for m in re.finditer(r"\{", cleaned):
        try:
            obj, _ = decoder.raw_decode(cleaned, m.start())
            if isinstance(obj, dict):
                if "favored_team" in obj or "executive_note" in obj:
                    return obj
                if len(obj) > len(best_obj):
                    best_obj = obj
        except Exception:
            continue
    return best_obj


def _extract_gemini_text(body: dict) -> str:
    cands = body.get("candidates") or []
    if not cands:
        return ""
    parts = (cands[0].get("content") or {}).get("parts") or []
    answer_parts = [p.get("text", "") for p in parts if not p.get("thought") and p.get("text")]
    if answer_parts:
        return "\n".join(answer_parts)
    return "\n".join(p.get("text", "") for p in parts if p.get("text"))


def _discover_active_gemini_models() -> list:
    global _DISCOVERED_MODELS_CACHE
    if _DISCOVERED_MODELS_CACHE is not None:
        return _DISCOVERED_MODELS_CACHE

    discovered = []
    banned = (
        "omni", "pro", "customtools", "embedding", "aqa", "vision",
        "imagen", "tts", "audio", "robotics", "computer-use", "veo", "learnlm", "gemma"
    )
    try:
        url = f"https://generativelanguage.googleapis.com/v1beta/models?key={GEMINI_API_KEY}"
        res = requests.get(url, timeout=15)
        if res.status_code == 200:
            models = res.json().get("models") or []
            flash_list, lite_list = [], []
            for m in models:
                methods = m.get("supportedGenerationMethods") or []
                name = (m.get("name") or "").replace("models/", "")
                n_low = name.lower()
                if "generateContent" not in methods or "gemini" not in n_low or "flash" not in n_low:
                    continue
                if any(b in n_low for b in banned):
                    continue
                if "lite" in n_low:
                    lite_list.append(name)
                else:
                    flash_list.append(name)
            flash_list.sort(reverse=True)
            lite_list.sort(reverse=True)
            discovered = (flash_list + lite_list)[:8]
            print(f"[AI Discovery] Free-tier Flash models: {discovered}")
    except Exception as e:
        print(f"[AI Discovery Warn] {e}")

    _DISCOVERED_MODELS_CACHE = discovered
    return discovered


def _call_gemini_rest(prompt: str) -> tuple[dict, str]:
    if not GEMINI_API_KEY:
        return {}, "Missing GEMINI_API_KEY"

    seed_models = [
        "gemini-2.5-flash",
        "gemini-2.5-flash-lite",
        "gemini-2.0-flash",
        "gemini-2.0-flash-lite",
        "gemini-flash-latest",
        "gemini-flash-lite-latest"
    ]
    extra = [m for m in _discover_active_gemini_models() if m not in seed_models]
    models_to_try = seed_models + extra

    last_err = "No models tried"
    for model_name in models_to_try:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={GEMINI_API_KEY}"
        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": 0.25,
                "maxOutputTokens": 2048,
                "responseMimeType": "application/json"
            }
        }
        try:
            res = requests.post(url, json=payload, timeout=25)
            if res.status_code == 200:
                raw_text = _extract_gemini_text(res.json())
                parsed = _extract_json_block(raw_text)
                if parsed:
                    print(f"[AI Success] Gemini Model: {model_name}")
                    return parsed, model_name
                last_err = f"{model_name} HTTP 200 ParseFail: {raw_text[:160].replace(chr(10), ' ')}"
                print(f"[AI Parse Warn] {last_err}")
            else:
                last_err = f"{model_name} HTTP {res.status_code}: {res.text[:160].replace(chr(10), ' ')}"
                print(f"[AI Retry] {last_err}")
                if res.status_code in (429, 503):
                    time.sleep(1.2)
        except Exception as e:
            last_err = f"{model_name} Exception: {e}"
            print(f"[AI Retry] {last_err}")

    return {}, last_err


def _call_groq_backup(prompt: str) -> tuple[dict, str]:
    groq_key = os.getenv("GROQ_API_KEY", "").strip()
    if not groq_key:
        return {}, "GROQ_API_KEY not set"

    url = "https://api.groq.com/openai/v1/chat/completions"
    headers = {"Authorization": f"Bearer {groq_key}", "Content-Type": "application/json"}
    payload = {
        "model": "llama-3.3-70b-versatile",
        "messages": [
            {"role": "system", "content": "Return ONLY valid JSON matching the requested schema."},
            {"role": "user", "content": prompt}
        ],
        "temperature": 0.25,
        "max_tokens": 1800,
        "response_format": {"type": "json_object"}
    }
    try:
        res = requests.post(url, headers=headers, json=payload, timeout=25)
        if res.status_code == 200:
            content = ((res.json().get("choices") or [{}])[0].get("message") or {}).get("content", "")
            parsed = _extract_json_block(content)
            if parsed:
                print("[AI Success] Backup Engine: Groq llama-3.3-70b-versatile")
                return parsed, "groq/llama-3.3-70b-versatile"
            return {}, f"Groq ParseFail: {content[:140]}"
        return {}, f"Groq HTTP {res.status_code}: {res.text[:140]}"
    except Exception as e:
        return {}, f"Groq Exception: {e}"


def compute_pre_toss_math(match: dict, weather: dict) -> dict:
    """মার্কেট অডস, Chase % ও Dew Spread থেকে ডায়নামিক টস সুইং ও EV টার্গেট অডস ক্যালকুলেট করে।"""
    t1, t2 = match["t1"], match["t2"]
    fmt = match.get("format", "T20")
    chase_pct = int(match.get("chase_pct", 54))
    dew_tag = weather.get("dew_tag", "Moderate Dew")
    pitch_low = (match.get("pitch") or "").lower()

    o1 = match.get("pre_toss_t1_odds") or match.get("open_t1_odds")
    o2 = match.get("pre_toss_t2_odds") or match.get("open_t2_odds")
    o_draw = match.get("pre_toss_draw_odds") or match.get("open_draw_odds")

    has_market = bool(o1 and o2 and o1 > 1.01 and o2 > 1.01)
    market_p1, market_p2, market_draw = None, None, 0.0
    if has_market:
        imp1, imp2 = 1.0 / o1, 1.0 / o2
        imp_d = (1.0 / o_draw) if (fmt == "TEST" and o_draw and o_draw > 1.01) else 0.0
        tot = imp1 + imp2 + imp_d
        market_p1 = round((imp1 / tot) * 100.0, 1)
        market_p2 = round((imp2 / tot) * 100.0, 1)
        market_draw = round((imp_d / tot) * 100.0, 1)
        if market_p1 >= market_p2:
            fav, dog, base_prob, fav_odds = t1, t2, market_p1, o1
        else:
            fav, dog, base_prob, fav_odds = t2, t1, market_p2, o2
    else:
        fav, dog, fav_odds = t1, t2, None
        base_prob = 52.0 if fmt == "TEST" else round(min(60.0, max(53.0, 52.0 + (chase_pct - 50) * 0.35)), 1)

    dog_base = round(max(8.0, (100.0 - market_draw) - base_prob), 1)

    if fmt == "TEST":
        toss_pref = "Bat First" if any(k in pitch_low for k in ["spin", "slow", "flat", "batting"]) else "Bowl First"
        trap_call = "Bowl First" if toss_pref == "Bat First" else "Bat First"
        raw_swing = 4.5 if weather.get("test_rain_days", 0) <= 1 else 2.5
        high_bias = True
    else:
        dew_factor = 3.5 if "High" in dew_tag else (1.5 if "Moderate" in dew_tag else 0.0)
        venue_bias = abs(chase_pct - 50) * 0.35
        raw_swing = round(max(1.5, min(9.0, venue_bias + dew_factor)), 1)
        if "High" in dew_tag or chase_pct >= 53:
            toss_pref, trap_call = "Bowl First", "Bat First"
        else:
            toss_pref, trap_call = "Bat First", "Bowl First"
        high_bias = ("High" in dew_tag) or (chase_pct >= 58) or (chase_pct <= 42)

    if base_prob >= 72.0:
        fav_swing = round(max(1.5, raw_swing * 0.65), 1)
        dog_swing = round(max(2.5, raw_swing * 1.15), 1)
    else:
        fav_swing = round(raw_swing, 1)
        dog_swing = round(max(1.5, raw_swing * 0.78), 1)

    max_cap = 91.0 if fmt != "TEST" else max(60.0, 92.0 - market_draw)
    fav_proj = round(min(max_cap, base_prob + fav_swing), 1)
    dog_proj = round(min(84.0, dog_base + dog_swing), 1)

    is_heavy_fav = bool((fav_odds and fav_odds <= 1.38) or base_prob >= 72.0)
    is_one_sided = bool((fav_odds and fav_odds <= 1.55) or base_prob >= 62.0)

    min_target_odds = round(1.07 / max(0.20, (fav_proj / 100.0)), 2)
    min_b_plus_odds = round(1.035 / max(0.20, (fav_proj / 100.0)), 2)
    dip_target_odds = round(max(1.38, (1.06 / max(0.20, (base_prob / 100.0)))), 2)

    return {
        "has_market": has_market,
        "market_p1": market_p1,
        "market_p2": market_p2,
        "market_draw": market_draw,
        "fav": fav,
        "dog": dog,
        "base_prob": base_prob,
        "dog_base": dog_base,
        "fav_odds": fav_odds,
        "fav_swing": fav_swing,
        "dog_swing": dog_swing,
        "fav_proj": fav_proj,
        "dog_proj": dog_proj,
        "toss_pref": toss_pref,
        "trap_call": trap_call,
        "high_bias": high_bias,
        "is_heavy_fav": is_heavy_fav,
        "is_one_sided": is_one_sided,
        "min_target_odds": min_target_odds,
        "min_b_plus_odds": min_b_plus_odds,
        "dip_target_odds": dip_target_odds
    }


def _build_synced_triggers(fav: str, dog: str, mm: dict, fmt: str) -> tuple[str, str]:
    toss_pref = mm["toss_pref"]
    trap_call = mm["trap_call"]
    min_odds = mm["min_target_odds"]
    b_odds = mm["min_b_plus_odds"]
    dip_odds = mm["dip_target_odds"]

    if fmt == "TEST":
        fire = f"যদি {fav} টস জিতে {toss_pref} নেয় + XI ফুল স্ট্রেংথ + ৫ দিনে বৃষ্টির শঙ্কা কম + Match Odds {min_odds}+ থাকে ➔ {fav} TEST SNIPER ON।"
        drop = f"যদি {dog} টস জিতে {toss_pref} নেয় বা ৩+ দিন ভারী বৃষ্টির শঙ্কা থাকে ➔ NO BET / DROP।"
        return fire, drop

    if mm["is_heavy_fav"]:
        fire = (
            f"{fav} হেভি ফেভারিট ({mm['base_prob']}%)—প্রি-ম্যাচ অডসে ভ্যালু কম। "
            f"যদি {fav} টস জিতে {toss_pref} নেয় + Match Odds {b_odds}+ (B+) বা {min_odds}+ (A+) থাকে ➔ SNIPER ON; "
            f"নইলে লাইভ ম্যাচে শুরুতে উইকেট পড়ে অডস {dip_odds}+ এ উঠলে Dip-Entry।"
        )
    else:
        fire = (
            f"যদি {fav} টস জিতে {toss_pref} নেয় (অথবা {dog} {trap_call} নেয়) + XI ফুল স্ট্রেংথ + "
            f"Match Odds {b_odds}+ (B+ 0.5u) বা {min_odds}+ (A+ 1.0u) থাকে ➔ {fav} SNIPER ON।"
        )

    if mm["high_bias"]:
        drop = f"যদি {dog} টস জিতে {toss_pref} নেয় (হাই-বায়াস পিচ) অথবা অডস {b_odds}-এর নিচে নামে ➔ HARD DROP।"
    else:
        drop = f"যদি {dog} টস জিতে {toss_pref} নেয় এবং মার্কেটে বাড়তি অডস (EV +9%) না পাওয়া যায়, বা বড় XI শক থাকে ➔ DROP।"
    return fire, drop


def _build_dynamic_fallback(match: dict, weather: dict, mm: dict, center: dict = None, market_flow_str: str = "") -> dict:
    t1, t2 = match["t1"], match["t2"]
    t1_full, t2_full = match["t1_full"], match["t2_full"]
    fmt = match.get("format", "T20")
    par = int(match.get("par_score", 168))
    chase_pct = int(match.get("chase_pct", 54))
    defend_pct = max(20, 100 - chase_pct)
    dew_tag = weather.get("dew_tag", "Moderate Dew")
    dew_spread = weather.get("dew_spread", 3.5)
    wind_kmh = float(weather.get("wind_kmh", 0.0) or 0.0)
    roof_st = weather.get("roof_status") or match.get("roof_status") or "OPEN"
    pitch = match.get("pitch", "Balanced Surface")

    fav, dog = mm["fav"], mm["dog"]
    toss_pref = mm["toss_pref"]
    xi_t1 = (center or {}).get("xi_t1") or []
    xi_t2 = (center or {}).get("xi_t2") or []
    squad_txt = (
        f"{t1_full} ({len(xi_t1)}) ও {t2_full} ({len(xi_t2)})-এর একাদশ আপডেট হয়েছে; মূল লাইনআপ ভারসাম্যপূর্ণ।"
        if (xi_t1 or xi_t2)
        else "দুটো দলই মূল স্কোয়াড নিয়ে মাঠে নামছে; বড় কোনো ইনজুরি শক নেই।"
    )
    flow_line = market_flow_str or f"{t1} বনাম {t2} ওপেনিং মার্কেট স্থিতিশীল; টসের পর লাইভ অডস ভেরিফাই হবে।"
    fire_txt, drop_txt = _build_synced_triggers(fav, dog, mm, fmt)

    if fmt == "TEST":
        rain_days = int(weather.get("test_rain_days", 0))
        rain_note = (
            f"৫ দিনে {rain_days} দিন বৃষ্টির ঝুঁকি থাকায় Draw হওয়ার সম্ভাবনা বেশি।"
            if rain_days >= 2
            else f"৫ দিনের আবহাওয়া পরিষ্কার ({rain_days} দিন হালকা বৃষ্টির শঙ্কা), তাই ফলাফল আসার সম্ভাবনা উজ্জ্বল।"
        )
        return {
            "ai_ok": False,
            "favored_team": fav,
            "base_win_prob": mm["base_prob"],
            "xi_impact_delta": 0.0,
            "pitch_type": pitch,
            "toss_edge_team": fav,
            "needs_toss_team": dog,
            "toss_edge": [
                f"Market Flow: {flow_line}",
                f"Asymmetric Toss Swing: {fav} টস জিতে {toss_pref} নিলে উইন চান্স +{mm['fav_swing']}% বেড়ে {mm['fav_proj']}% হবে, যেখানে {dog} জিতলে সুইং +{mm['dog_swing']}% ({mm['dog_proj']}%)।",
                f"Venue + Test Fit: {pitch} পিচে ১ম ইনিংসের গড় পার স্কোর {par}; ৪র্থ ইনিংসে ব্যাটিং কঠিন হবে।",
                f"Weather & Draw Radar: {rain_note}"
            ],
            "needs_toss_more": [
                f"4th Innings Pressure: পরে ব্যাট করতে হলে {dog}-এর টপ অর্ডার টার্ন ও অসমান বাউন্সে চাপে পড়বে।",
                f"1st Innings Floor: আগে ব্যাট করে অন্তত {par}+ রান না তুললে লিডের চাপ বাড়বে।",
                f"Rain & Draw Factor: {rain_note}"
            ],
            "trigger_fire": fire_txt,
            "trigger_drop": drop_txt,
            "squad_audit": squad_txt,
            "key_risk": "সকালের সেশনে নতুন বলে দ্রুত ৩–৪ উইকেট হারানো বা বৃষ্টিতে ওভার নষ্ট হওয়া।",
            "math_meta": mm
        }

    fmt_lbl = "BBL T20 (4-Ov PP + Surge)" if match.get("is_mens_bbl") else ("১০০-বল" if fmt == "HUNDRED" else ("৫০-ওভার ODI" if fmt == "ODI" else "২০-ওভার T20"))
    par_margin = 18 if fmt == "ODI" else 8

    if roof_st == "CLOSED":
        dew_note = "Closed Roof ইনডোর স্টেডিয়াম—বাতাস বা শিশিরের কোনো প্রভাব থাকবে না, পিচ পুরো ৪০ ওভার সমান থাকবে।"
    elif "High" in dew_tag:
        dew_note = f"{dew_spread}°C ডিউ স্প্রেড ({dew_tag}) ও {wind_kmh} km/h বাতাসে ২য় ইনিংসে বল ভেজা হয়ে চেজিং সহজ হবে।"
    elif "Moderate" in dew_tag:
        dew_note = f"{dew_spread}°C ডিউ স্প্রেড ({dew_tag}) ও {wind_kmh} km/h বাতাসে ২য় ইনিংসের শেষ দিকে হালকা শিশির পড়তে পারে।"
    else:
        dew_note = f"{dew_spread}°C ডিউ স্প্রেড ({dew_tag}) ও {wind_kmh} km/h বাতাসে আউটফিল্ড শুকনো থাকবে; ২য় ইনিংসেও স্পিনাররা স্বাভাবিক গ্রিপ পাবে।"

    return {
        "ai_ok": False,
        "favored_team": fav,
        "base_win_prob": mm["base_prob"],
        "xi_impact_delta": 0.0,
        "pitch_type": pitch,
        "toss_edge_team": fav,
        "needs_toss_team": dog,
        "toss_edge": [
            f"Market Flow: {flow_line}",
            f"Asymmetric Toss Swing: {fav} টস জিতে {toss_pref} নিলে উইন চান্স +{mm['fav_swing']}% বেড়ে {mm['fav_proj']}% হবে, যেখানে {dog} জিতলে সুইং +{mm['dog_swing']}% ({mm['dog_proj']}%)।",
            f"Venue + {fmt_lbl} Fit: এই মাঠে চেজিং উইন রেট {chase_pct}% এবং গড় পার স্কোর {par}; {pitch}-এ {fav}-এর ম্যাচআপ এগিয়ে।",
            f"Condition Read: {dew_note}"
        ],
        "needs_toss_more": [
            f"Bat-1st vs. Chase Split: এই মাঠে চেজিং {chase_pct}% বনাম ডিফেন্ডিং {defend_pct}%—{dog}-এর জয়ের সম্ভাবনা বাঁচাতে পছন্দের ইনিংস পাওয়া জরুরি।",
            f"Dew & Pitch Impact: {dew_note}",
            f"1st-Innings Par Target: {fmt_lbl} ম্যাচে আগে ব্যাট করলে অন্তত {par + par_margin // 2}–{par + par_margin} রান না তুললে {dog} চাপে পড়বে।"
        ],
        "trigger_fire": fire_txt,
        "trigger_drop": drop_txt,
        "squad_audit": squad_txt,
        "key_risk": f"শুরুর পাওয়ারপ্লেতে দ্রুত ২–৩ উইকেট হারালে {fav}-এর রান রেট চাপে পড়তে পারে।",
        "math_meta": mm
    }


def analyze_match_with_ai(match: dict, weather: dict, center: dict = None, stage: str = "PRE_TOSS", market_flow_str: str = "") -> dict:
    mm = compute_pre_toss_math(match, weather)
    fallback = _build_dynamic_fallback(match, weather, mm, center=center, market_flow_str=market_flow_str)

    t1, t2 = match["t1"], match["t2"]
    fmt = match.get("format", "T20")
    is_mens_bbl = bool(match.get("is_mens_bbl"))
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

    if is_mens_bbl:
        fmt_rule_txt = "Men's Big Bash League (BBL) 20-over match. Uses Bat Flip (not coin), 4-over opening Powerplay + 2-over Power Surge after over 10, and optional Designated Batter/Fielder."
    else:
        fmt_rule_txt = {
            "T20": "20-over T20 match. Focus on 6-over Powerplay, Dew impact, Death bowling, and T20 par score.",
            "HUNDRED": "100-ball (The Hundred) match. Refer to 25-ball Powerplay, 50-ball midpoint, 100-ball par — NEVER mention 20 overs.",
            "ODI": "50-over ODI match. Focus on 10-over Powerplay, Middle Overs (11-40) spin/strike rotation, and 50-over par score.",
            "TEST": f"5-day TEST match. Focus on Day 1 pitch, 1st innings par (~{match['par_score']}), 4th innings wear, and Draw risk ({weather.get('test_rain_days', 0)}/5 rainy days)."
        }.get(fmt, "Analyze strictly by format.")

    needs_toss_rule = (
        f'Because {mm["fav"]} is a strong favorite ({mm["base_prob"]}%), {mm["fav"]} is relatively Toss-Proof. You MUST set "needs_toss_team" to the underdog "{mm["dog"]}" and explain why {mm["dog"]} desperately needs the toss to stay alive.'
        if mm["is_one_sided"]
        else f'This is a close match ({mm["base_prob"]}% vs {mm["dog_base"]}%). Pick whichever team ({t1} or {t2}) suffers more if forced to play against their preferred Bat-1st/Chase strength as "needs_toss_team" (it may be the same or opposite team as toss_edge_team, with clear tactical proof).'
    )

    wind_kmh = weather.get("wind_kmh", 0.0)
    roof_st = weather.get("roof_status") or match.get("roof_status") or "OPEN"

    prompt = f"""
You are an elite quantitative cricket betting analyst writing for a sharp Bangladeshi bettor.
Return ONLY valid JSON matching the schema below.
Write strictly in Bengali and English ONLY (NEVER use Urdu, Arabic, Hindi, Russian/Cyrillic, or Chinese characters). Use English cricket terms: Powerplay, Power Surge, Dew, Bowl First, Bat First, Chase, Par Score, Playing XI, Match Odds, Steam, Drift. NEVER write awkward Bengali translations like "বাজার প্রোটেকশন" — use "মার্কেট অডস" or "অডস ফ্লো". Do NOT use double quotes inside Bengali text.

FORMAT RULE:
- {fmt_rule_txt}

PRE-COMPUTED QUANTITATIVE ANCHORS (YOU MUST USE THESE EXACT NUMBERS):
- Market-Anchored Favorite: {mm['fav']} ({mm['base_prob']}%) vs {mm['dog']} ({mm['dog_base']}%)
- Preferred Toss Call: {mm['toss_pref']}
- Asymmetric Toss Swing Math:
  * If {mm['fav']} wins toss ({mm['toss_pref']}): +{mm['fav_swing']}% swing -> {mm['fav_proj']}% win chance
  * If {mm['dog']} wins toss ({mm['toss_pref']}): +{mm['dog_swing']}% swing -> {mm['dog_proj']}% win chance
- Dew Tag: {weather['dew_tag']} (Spread {weather['dew_spread']}°C) | Wind: {wind_kmh} km/h | Stadium Roof: {roof_st}. If Low Dew or Closed Roof, NEVER mention wet ball or spinners losing grip.
- Needs-Toss Rule: {needs_toss_rule}

MATCH CONTEXT ({stage}):
- Fixture: {match['t1_full']} ({t1}) vs {match['t2_full']} ({t2})
- Series: {match['series']} ({fmt} • {match['category']})
- Venue: {match['venue']} | Pitch: {match['pitch']} | Format Par: {match['par_score']} | Chase Win%: {match['chase_pct']}%
- Weather: Temp {weather['temp']}°C | Humidity {weather['humidity']}% | Rain {weather['rain_pct']}% | Dew Spread {weather['dew_spread']}°C ({weather['dew_tag']}) | Wind {wind_kmh} km/h | Roof {roof_st}
- Market Flow: {market_flow_str or 'N/A'}
{xi_info}

RETURN EXACT JSON SCHEMA:
{{
  "favored_team": "{t1} or {t2}",
  "base_win_prob": {mm['base_prob']},
  "xi_impact_delta": 0.0,
  "pitch_type": "Short English pitch summary",
  "toss_edge_team": "{t1} or {t2}",
  "needs_toss_team": "{t1} or {t2}",
  "toss_edge": [
    "Market Flow: Sharp Bengali read on odds movement and pricing",
    "Asymmetric Toss Swing: MUST include exact +{mm['fav_swing']}% -> {mm['fav_proj']}% for {mm['fav']} vs +{mm['dog_swing']}% -> {mm['dog_proj']}% for {mm['dog']} and explain why",
    "Venue + Format Fit: Specific bowling/batting matchup for this ground and format",
    "Condition & Form Read: Sharp note on current squad strength, wind/roof, and dew/pitch"
  ],
  "needs_toss_more": [
    "Bat-1st vs. Chase Split: Specific vulnerability of needs_toss_team if they lose the toss",
    "Dew / Pitch Impact: How the exact dew/wind/pitch conditions hurt or help needs_toss_team",
    "1st-Innings Par Target: Exact par score pressure on needs_toss_team"
  ],
  "squad_audit": "One sharp Bengali sentence evaluating Playing XI strength/absences",
  "key_risk": "One sharp Bengali sentence on the biggest upset risk"
}}
""".strip()

    parsed, info = _call_gemini_rest(prompt)
    if not parsed:
        g_parsed, g_info = _call_groq_backup(prompt)
        if g_parsed:
            parsed, info = g_parsed, g_info
        else:
            print(f"[AI Fallback Used] Gemini: {info} | Groq: {g_info}")
            return fallback

    result = dict(fallback)
    result["ai_ok"] = True

    valid_teams = {t1, t2}
    if not mm["has_market"] and parsed.get("favored_team") in valid_teams:
        result["favored_team"] = parsed["favored_team"]
    else:
        result["favored_team"] = mm["fav"]

    try:
        ai_bp = float(parsed.get("base_win_prob", mm["base_prob"]))
        min_bp = 40.0 if fmt == "TEST" else 50.0
        max_bp = 90.0 if fmt != "TEST" else 80.0
        ai_bp = min(max_bp, max(min_bp, ai_bp))
        if mm["has_market"]:
            result["base_win_prob"] = round((0.70 * mm["base_prob"]) + (0.30 * ai_bp), 1)
        else:
            result["base_win_prob"] = round(ai_bp, 1)
    except Exception:
        result["base_win_prob"] = mm["base_prob"]

    if parsed.get("toss_edge_team") in valid_teams:
        result["toss_edge_team"] = parsed["toss_edge_team"]
    if parsed.get("needs_toss_team") in valid_teams:
        result["needs_toss_team"] = parsed["needs_toss_team"]

    if mm["is_one_sided"]:
        result["toss_edge_team"] = mm["fav"]
        result["needs_toss_team"] = mm["dog"]

    try:
        xd = float(parsed.get("xi_impact_delta", 0.0))
        result["xi_impact_delta"] = round(min(5.0, max(-10.0, xd)), 1)
    except Exception:
        pass

    for str_key in ["pitch_type", "squad_audit", "key_risk"]:
        val = parsed.get(str_key)
        if isinstance(val, str) and len(val.strip()) > 3:
            cleaned_v = _clean_bn_text(val)
            if cleaned_v:
                result[str_key] = cleaned_v

    if isinstance(parsed.get("toss_edge"), list) and len(parsed["toss_edge"]) >= 2:
        te_clean = [_clean_bn_text(x) for x in parsed["toss_edge"][:4] if _clean_bn_text(x)]
        if len(te_clean) >= 2 and "%" not in te_clean[1]:
            te_clean[1] = (
                f"Asymmetric Toss Swing: {mm['fav']} টস জিতে {mm['toss_pref']} নিলে +{mm['fav_swing']}% সুইং হয়ে "
                f"{mm['fav_proj']}% চান্স পাবে, যেখানে {mm['dog']} জিতলে +{mm['dog_swing']}% ({mm['dog_proj']}%) — "
                + te_clean[1].split(":", 1)[-1].strip()
            )
        if te_clean:
            result["toss_edge"] = te_clean

    if isinstance(parsed.get("needs_toss_more"), list) and len(parsed["needs_toss_more"]) >= 2:
        nt_clean = [_clean_bn_text(x) for x in parsed["needs_toss_more"][:3] if _clean_bn_text(x)]
        if nt_clean:
            result["needs_toss_more"] = nt_clean

    fav_final = result["favored_team"]
    dog_final = t2 if fav_final == t1 else t1
    result["trigger_fire"], result["trigger_drop"] = _build_synced_triggers(fav_final, dog_final, mm, fmt)
    result["math_meta"] = mm
    return result


def generate_daily_improvement_brief(cycle_date: str, audit: dict, oos: dict, bucket_trackers: dict = None) -> dict:
    """ভোর ৫:৫৫ AM ডেইলি সামারির জন্য এক্সিকিউটিভ নোট ও আলাদা AI ইম্প্রুভমেন্ট ব্রিফ জেনারেট করে।"""
    bt = bucket_trackers or {}
    fallback = {
        "ai_ok": False,
        "executive_note": (
            f"আজকের সাইকেলে Verified Toss {audit['played_h']}/{audit['played_t']}, "
            f"Direct Session Bet {audit['sbet_h']}/{audit['sbet_t']} এবং Sniper {audit['sniper_w']}W-{audit['sniper_l']}L রেকর্ড করেছে।"
        ),
        "toss_improvement": (
            f"INTL Local-Time ও BBL 3-Rule বাকেট আলাদাভাবে লগ হচ্ছে; "
            f"আজ SKIP ফিল্টার {audit['skip_saved']}টি লস বাঁচিয়েছে এবং {audit.get('unverified_cnt', 0)}টি ইনফার্ড টস বাদ দেওয়া হয়েছে।"
        ),
        "match_sniper_improvement": (
            f"মোট {audit['sniper_fired']}টি অটো স্নাইপার ফায়ার ও {audit['manual_cnt']}টি ম্যানুয়াল চেক এসেছে; "
            f"{audit['no_odds_cnt']}টি ম্যাচে লাইভ অডস পেন্ডিং থাকায় ম্যানুয়াল টার্গেট অডস গুরুত্বপূর্ণ ছিল।"
        ),
        "session_bet_improvement": (
            f"১ম ইনিংস Direct Bet UNDER/OVER রেকর্ড {audit['sbet_h']}/{audit['sbet_t']} এবং "
            f"Pre-Toss Fair Line গড় এরর ±{audit['avg_err']} রান—BBL 4-Ov PP ও Surge ডেটা লগ হচ্ছে।"
        ),
        "code_api_diagnostic": (
            f"API Telemetry: {audit['no_odds_cnt']} ম্যাচে অডস পেন্ডিং, {audit['no_xi_cnt']} ম্যাচে XI দেরি এবং Wind/Roof ডেটা চালু আছে।"
        ),
        "verdict": "প্রতিটি বাকেটের (INTL 20 / BBL 15) ফ্রেশ টেস্ট পূর্ণ না হওয়া পর্যন্ত কোনো রুল বদলাবে না।"
    }

    if audit.get("total_matches", 0) == 0:
        fallback["executive_note"] = "আজ কোনো Tier-1 ম্যাচ না থাকায় জিরো-ক্রেডিট গেট পুরো দিন ক্রেডিট সেভ করেছে।"
        return fallback

    compact_payload = {
        "cycle_date": cycle_date,
        "today": {
            "total_matches": audit["total_matches"],
            "bucket_counts": audit.get("bucket_counts", {}),
            "toss_played": f"{audit['played_h']}/{audit['played_t']}",
            "skip_saved": audit["skip_saved"],
            "unverified_inferred": audit.get("unverified_cnt", 0),
            "toss_rows": audit["toss_rows"],
            "match_fav": f"{audit['fav_h']}/{audit['fav_t']}",
            "sniper_fired": audit["sniper_fired"],
            "sniper_record": f"{audit['sniper_w']}W-{audit['sniper_l']}L ({audit['day_net_u']:+.2f}u)",
            "manual_checks": audit["manual_cnt"],
            "dropped": audit["drop_cnt"],
            "session_bets": f"{audit['sbet_h']}/{audit['sbet_t']}",
            "fair_band": f"{audit['fair_in_band']}/{audit['fair_total']} (avg err ±{audit['avg_err']})",
            "session_rows": audit["session_rows"],
            "chase_read": f"{audit['chase_h']}/{audit['chase_t']}",
            "no_odds_matches": audit["no_odds_cnt"],
            "no_xi_at_toss": audit["no_xi_cnt"]
        },
        "isolated_bucket_trackers": bt
    }

    prompt = f"""
You are a strict, objective quantitative cricket systems auditor reviewing one day's bot telemetry across isolated buckets (INTL Local-Time 0/20, BBL 3-Rule Engine 0/15, and Other Leagues).
Return ONLY valid JSON matching the exact schema below.
Rules:
- Write strictly in clean Bengali + English cricket terms ONLY (NO Hindi, Arabic, Urdu, Russian/Cyrillic, or Chinese).
- Do NOT use double quotes inside Bengali strings.
- Be honest and critical: NEVER flatter, NEVER recommend changing thresholds immediately from 1 day of data—log observations cleanly for the bucket review.
- Reference actual match names, buckets (INTL vs BBL R1/R2/R3), AU odds, wind/roof, or session score errors from the JSON data below.

TELEMETRY DATA:
{json.dumps(compact_payload, ensure_ascii=False)}

RETURN EXACT JSON SCHEMA:
{{
  "executive_note": "1-2 sharp Bengali sentences summarizing today's performance across Toss/Bat-Flip, Sniper, and Session Bet UNDER/OVER.",
  "toss_improvement": "1-2 sharp Bengali sentences comparing INTL Local-Time and BBL 3-Rule (R1 A+ vs R2 Home vs R3 Rev-Dew) outcomes.",
  "match_sniper_improvement": "1-2 sharp Bengali sentences diagnosing Match Winner, Sniper EV/Manual checks, and AU/live odds coverage.",
  "session_bet_improvement": "1-2 sharp Bengali sentences diagnosing 1st Innings Bet UNDER/OVER calls, BBL 4-Ov PP/Surge, and pitch par errors.",
  "code_api_diagnostic": "1-2 sharp Bengali sentences on API telemetry (missing live odds, delayed Playing XI, wind/roof or inferred toss logs).",
  "verdict": "1 concise Bengali sentence advising tomorrow's stance while keeping bucket rules locked."
}}
""".strip()

    parsed, info = _call_gemini_rest(prompt)
    if not parsed:
        g_parsed, g_info = _call_groq_backup(prompt)
        if g_parsed:
            parsed, info = g_parsed, g_info
        else:
            print(f"[Daily Brief Fallback] Gemini: {info} | Groq: {g_info}")
            return fallback

    res = dict(fallback)
    res["ai_ok"] = True
    for key in ["executive_note", "toss_improvement", "match_sniper_improvement", "session_bet_improvement", "code_api_diagnostic", "verdict"]:
        val = parsed.get(key)
        if isinstance(val, str) and len(val.strip()) > 5:
            cleaned = _clean_bn_text(val)
            if cleaned:
                res[key] = cleaned
    return res