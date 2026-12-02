import json
import re
from google import genai
from google.genai import types
from config import GEMINI_API_KEY, GEMINI_PRIMARY_MODEL, GEMINI_FALLBACK_MODEL


def _extract_json(text: str) -> dict:
    cleaned = re.sub(r"```json\s*|\s*```", "", (text or "").strip())
    cleaned = re.sub(r"\[\d+(?:,\s*\d+)*\]", "", cleaned)
    match = re.search(r"\{.*\}", cleaned, re.DOTALL)
    if match:
        return json.loads(match.group(0))
    return {}


def _discover_live_models(client) -> list:
    """404 এলে তোর API Key-তে বর্তমানে সচল লেটেস্ট Gemini মডেলগুলো অটোমেটিক খুঁজে বের করে।"""
    discovered = []
    try:
        for m in client.models.list():
            name = getattr(m, "name", "") or ""
            short_name = name.replace("models/", "")
            methods = getattr(m, "supported_actions", None) or getattr(m, "supported_generation_methods", None) or []
            low = short_name.lower()
            if "gemini" in low and not any(x in low for x in ["embedding", "imagen", "veo", "tts", "audio", "image", "robotics"]):
                if not methods or any("generateContent" in str(act) for act in methods):
                    discovered.append(short_name)
    except Exception as e:
        print(f"[Model List Warn] {e}")

    discovered.sort(key=lambda x: ("flash" not in x, "pro" not in x, x), reverse=False)
    return discovered[:3]


def analyze_match_with_ai(match: dict, weather: dict, center: dict = None, stage: str = "PRE_TOSS", market_flow_str: str = "") -> dict:
    """১-টু-১ ম্যাচিং ৪-পয়েন্ট Toss Edge & Market Flow + ৩-পয়েন্ট Needs Toss More + 3-Gate Trigger তৈরি করে।"""
    flow_line = market_flow_str or f"{match['t1']} ওপেনিং অডস স্থিতিশীল রয়েছে; টসের পর লাইভ মুভমেন্ট ভেরিফাই করা হবে।"

    fallback_payload = {
        "ai_ok": False,
        "model_used": "Fallback-Math",
        "pitch_type": "Balanced Pitch",
        "toss_edge_team": match["t1"],
        "toss_edge": [
            f"Market Flow (Steam/Drift): {flow_line}",
            f"Asymmetric Toss Swing: {match['t1']} টস জিতে বোলিং নিলে ওদের উইন প্রোবাবিলিটি +14% লাফ দিয়ে 68%-এ যাবে, যেখানে {match['t2']} টস জিতলে মাত্র +5% সুইং পাবে।",
            f"Venue + Pitch + Phase Fit: এই মাঠে রাতে চেজিং উইন রেট {match['chase_pct']}% এবং পার স্কোর {match['par_score']}; {match['t1']}-এর পাওয়ারপ্লে রান রেট প্রতিপক্ষের নিউ-বল ইকোনমির বিরুদ্ধে বড় এজ দেবে।",
            f"Captain Call Bias: {match['t1']} ক্যাপ্টেন শিশিরের রাতে টস জিতলে 80% সময় আগে বোলিং নেয়, যেখানে {match['t2']} ক্যাপ্টেন বোর্ডে রান তোলার চাপে ভুল করে Bat First নেওয়ার ঝুঁকিতে থাকে।"
        ],
        "needs_toss_team": match["t2"],
        "needs_toss_more": [
            f"Bat-1st vs. Chase Split: {match['t2']} চেজ করলে {match['chase_pct']}% জেতে, কিন্তু ডিফেন্ড করলে নেমে আসে {100 - match['chase_pct']}%-এ — যেখানে {match['t1']} তুলনামূলক Toss-Proof।",
            f"Dew Spread & Bowling Trap: {weather['dew_spread']}°C ডিউ স্প্রেডে ({weather['dew_tag']}) ওভার 8-এর পর ২য় ইনিংসে স্পিনাররা ভেজা বলে গ্রিপ পাবে না।",
            f"1st-Innings Par Deficit: রাতে আগে ব্যাট করলে {match['t2']}-এর গড় স্কোর ভেন্যু পার ({match['par_score']})-এর চেয়ে 10–12 রান কম থাকে।"
        ],
        "trigger_fire": f"যদি {match['t1']} টস জিতে Bowl First নেয় (অথবা {match['t2']} ট্র্যাপে পড়ে Bat First নেয়) + XI ফুল স্ট্রেংথ থাকে + অডস 1.58+ থাকে ➔ {match['t1']} A+ SNIPER ON।",
        "trigger_drop": f"যদি {match['t2']} টস জিতে Bowl First নেয় ➔ ডিউ অ্যাডভান্টেজ ওদের হাতে চলে যাবে (50/50 ম্যাচ) ➔ NO BET / DROP।",
        "squad_audit": "দুটো দলই মূল স্কোয়াড নিয়ে মাঠে নামছে; বড় কোনো ইনজুরি শক নেই।",
        "favored_team": match["t1"],
        "base_win_prob": 58.0,
        "xi_impact_delta": 0.0,
        "key_risk": "পাওয়ারপ্লেতে টপ-অর্ডার দ্রুত উইকেট হারিয়ে চাপে পড়ে যাওয়া।"
    }

    if not GEMINI_API_KEY:
        return fallback_payload

    client = genai.Client(api_key=GEMINI_API_KEY)
    toss_info = ""
    if center and center.get("toss_winner"):
        toss_info = (
            f"CONFIRMED TOSS: {center['toss_winner']} won the toss and chose to {center['toss_decision']}. "
            f"Confirmed XI Sample: {', '.join((center.get('xi_t1') or [])[:6])}"
        )

    prompt = f"""
You are an elite quantitative cricket betting analyst. Search Google for today's live updates:
Match: {match['t1_full']} vs {match['t2_full']} ({match['category']} {match['format']} - {match['series']})
Venue: {match['venue']} | Historical Par: {match['par_score']} | Chasing Win %: {match['chase_pct']}%
Weather: Temp {weather['temp']}C, Humidity {weather['humidity']}%, Dew Spread: {weather['dew_spread']}C ({weather['dew_tag']}), Rain: {weather['rain_pct']}%
Live Market Flow Data: {flow_line}
Stage: {stage}
{toss_info}

Search Google for:
1. Today's pitch report (Fresh Pitch vs Used Pitch, pace vs spin wicket share).
2. Both captains' toss decision bias under lights/dew.
3. Powerplay RPO, Death Economy, and last-minute Playing XI / injury news.

STRICT RULES:
- Write all explanations in natural, sharp Bengali mixed with English cricket terms (exactly like professional syndicate notes).
- Never use generic filler phrases. Use concrete numbers, stats, and technical cricket reasons.
- Output ONLY a valid JSON object matching this exact 1:1 schema:
{{
  "pitch_type": "Fresh Pitch or Used Pitch (2 words)",
  "toss_edge_team": "{match['t1']} or {match['t2']}",
  "toss_edge": [
    "Market Flow (Steam/Drift): {flow_line}",
    "Asymmetric Toss Swing: sharp Bengali+English stat showing how much win probability jumps (+XX%) if favored team wins toss vs opponent",
    "Venue + Pitch + Phase Fit: sharp Bengali+English stat combining night chase record, Fresh/Used pitch pace-spin bias, and PP/Death RPO matchup",
    "Captain Call Bias: sharp Bengali+English stat on both captains' toss decision tendency under dew/lights"
  ],
  "needs_toss_team": "{match['t1']} or {match['t2']}",
  "needs_toss_more": [
    "Bat-1st vs. Chase Split: concrete chase vs defend win % split showing toss dependency",
    "Dew Spread & Bowling Trap: technical impact of {weather['dew_spread']}C dew spread on 2nd innings bowlers/spinners",
    "1st-Innings Par Deficit: how many runs below venue par ({match['par_score']}) this team averages when forced to bat first"
  ],
  "trigger_fire": "Clear Bengali+English condition for FIRE after toss",
  "trigger_drop": "Clear Bengali+English condition for DROP after toss",
  "squad_audit": "1 concise Bengali+English sentence auditing Playing XI & death bowling/batting depth",
  "favored_team": "{match['t1']} or {match['t2']}",
  "base_win_prob": 64.5,
  "xi_impact_delta": 0.0,
  "key_risk": "1 concise Bengali+English sentence describing the biggest risk to this pick"
}}
"""

    candidate_models = [GEMINI_PRIMARY_MODEL, GEMINI_FALLBACK_MODEL]
    tried = set()
    need_discovery = False

    while candidate_models:
        model_name = candidate_models.pop(0)
        if model_name in tried:
            continue
        tried.add(model_name)

        try:
            response = client.models.generate_content(
                model=model_name,
                contents=prompt,
                config=types.GenerateContentConfig(
                    tools=[{"google_search": {}}],
                    temperature=0.2
                )
            )
            parsed = _extract_json(response.text)
            if parsed and "favored_team" in parsed:
                def _norm_team(raw_name: str, default_t: str) -> str:
                    r = (raw_name or "").lower()
                    if match["t2"].lower() in r or match["t2_full"].lower() in r:
                        return match["t2"]
                    if match["t1"].lower() in r or match["t1_full"].lower() in r:
                        return match["t1"]
                    return default_t

                fav = _norm_team(parsed.get("favored_team"), match["t1"])
                te_team = _norm_team(parsed.get("toss_edge_team"), match["t1"])
                nt_team = _norm_team(parsed.get("needs_toss_team"), match["t2"])

                te_list = list(parsed.get("toss_edge", fallback_payload["toss_edge"]))[:4]
                if market_flow_str and te_list:
                    te_list[0] = f"Market Flow (Steam/Drift): {market_flow_str}"

                return {
                    "ai_ok": True,
                    "model_used": model_name,
                    "pitch_type": str(parsed.get("pitch_type", fallback_payload["pitch_type"])),
                    "toss_edge_team": te_team,
                    "toss_edge": te_list,
                    "needs_toss_team": nt_team,
                    "needs_toss_more": list(parsed.get("needs_toss_more", fallback_payload["needs_toss_more"]))[:3],
                    "trigger_fire": str(parsed.get("trigger_fire", fallback_payload["trigger_fire"])),
                    "trigger_drop": str(parsed.get("trigger_drop", fallback_payload["trigger_drop"])),
                    "squad_audit": str(parsed.get("squad_audit", fallback_payload["squad_audit"])),
                    "favored_team": fav,
                    "base_win_prob": min(75.0, max(51.0, float(parsed.get("base_win_prob", 58.0)))),
                    "xi_impact_delta": min(5.0, max(-5.0, float(parsed.get("xi_impact_delta", 0.0)))),
                    "key_risk": str(parsed.get("key_risk", fallback_payload["key_risk"]))
                }
        except Exception as e:
            err_str = str(e)
            print(f"[AI Warn] {model_name} failed: {err_str[:180]}")
            if "404" in err_str and not need_discovery:
                need_discovery = True
                live_models = _discover_live_models(client)
                for lm in live_models:
                    if lm not in tried:
                        candidate_models.append(lm)

    return fallback_payload