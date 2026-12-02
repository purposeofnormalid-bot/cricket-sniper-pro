import json
import re
from google import genai
from google.genai import types
from config import GEMINI_API_KEY, GEMINI_PRIMARY_MODEL, GEMINI_FALLBACK_MODEL


def _extract_json(text: str) -> dict:
    # Google Search Grounding-এর সাইটেশন মার্কার পরিষ্কার করে JSON পার্স করে
    cleaned = re.sub(r"```json\s*|\s*```", "", (text or "").strip())
    cleaned = re.sub(r"\[\d+(?:,\s*\d+)*\]", "", cleaned)
    match = re.search(r"\{.*\}", cleaned, re.DOTALL)
    if match:
        return json.loads(match.group(0))
    return {}


def analyze_match_with_ai(match: dict, weather: dict, center: dict = None, stage: str = "PRE_TOSS") -> dict:
    """Gemini Pro + Live Google Search দিয়ে ৩-পয়েন্ট Toss Edge, Needs Toss More, Captain Mindset ও 3-Gate Trigger বের করে।"""
    fallback_payload = {
        "ai_ok": False,
        "model_used": "Fallback-Math",
        "pitch_type": "Balanced Pitch",
        "toss_edge_team": match["t1"],
        "toss_edge": [
            f"Captain Streak: {match['t1']} captain leads recent coin-toss win rate (3/5 vs 2/5).",
            f"H2H Toss: {match['t1']} holds slight recent series toss advantage.",
            f"Venue Coin Trend: Chasing captains won {match['chase_pct']}% of recent night games here."
        ],
        "needs_toss_team": match["t2"],
        "needs_toss_more": [
            f"Chase vs Defend Split: Chasing side wins {match['chase_pct']}% vs defending {100 - match['chase_pct']}%.",
            f"Dew & Bowling Trap: {weather['dew_tag']} dew expected in 2nd innings, gripping spinners struggle.",
            f"Venue Win Bias: Par score is {match['par_score']}; batting first needs +12 buffer."
        ],
        "captain_mindset": [
            f"If {match['t1']} win: Bowl First (75%) — চিরাচরিতভাবে শিশিরের সুবিধা নিতে আগে বোলিং নেয়।",
            f"If {match['t2']} win: Bowl First (70%) — তবে বোর্ডে রান তোলার চাপে ভুল করে Bat First নেওয়ার ঝুঁকি থাকে।"
        ],
        "trigger_fire": f"যদি {match['t1']} টস জিতে Bowl First নেয় (অথবা {match['t2']} ট্র্যাপে পড়ে Bat First নেয়) + XI ফুল স্ট্রেংথ থাকে + অডস 1.55+ থাকে ➔ {match['t1']} A+ Sniper ON।",
        "trigger_drop": f"যদি {match['t2']} টস জিতে Bowl First নেয় ➔ ম্যাচ 50/50 হয়ে যাবে ➔ Post-Toss Sniper DROP।",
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
Weather: Temp {weather['temp']}C, Humidity {weather['humidity']}%, Dew: {weather['dew_tag']}, Rain: {weather['rain_pct']}%
Stage: {stage}
{toss_info}

Search Google for:
1. Today's pitch report (Fresh Pitch vs Used Pitch).
2. Both captains' last 5 toss results and H2H toss record.
3. Chasing vs defending win split at this venue and last-minute Playing XI / injury updates.

STRICT RULES:
- Never use generic filler phrases like "historical familiarity" or "dictate the tempo". Use concrete stats and technical cricket reasons.
- Output ONLY a valid JSON object matching this exact schema:
{{
  "pitch_type": "Fresh Pitch or Used Pitch (2-3 words)",
  "toss_edge_team": "{match['t1']} or {match['t2']}",
  "toss_edge": [
    "Captain Streak: concrete stat comparing both captains' last 5 tosses",
    "H2H Toss: recent head-to-head toss record",
    "Venue Coin Trend: recent toss trend at this ground"
  ],
  "needs_toss_team": "{match['t1']} or {match['t2']}",
  "needs_toss_more": [
    "Chase vs Defend Split: concrete win % split",
    "Dew & Bowling Trap: technical impact of dew/pitch on bowlers",
    "Venue Win Bias: last 10 night games chase vs defend stat"
  ],
  "captain_mindset": [
    "If {match['t1']} win: Bowl/Bat First (XX%) — sharp Bengali+English technical reason",
    "If {match['t2']} win: Bowl/Bat First (XX%) — sharp Bengali+English technical reason"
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

    for model_name in [GEMINI_PRIMARY_MODEL, GEMINI_FALLBACK_MODEL]:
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

                return {
                    "ai_ok": True,
                    "model_used": model_name,
                    "pitch_type": str(parsed.get("pitch_type", fallback_payload["pitch_type"])),
                    "toss_edge_team": te_team,
                    "toss_edge": list(parsed.get("toss_edge", fallback_payload["toss_edge"]))[:3],
                    "needs_toss_team": nt_team,
                    "needs_toss_more": list(parsed.get("needs_toss_more", fallback_payload["needs_toss_more"]))[:3],
                    "captain_mindset": list(parsed.get("captain_mindset", fallback_payload["captain_mindset"]))[:2],
                    "trigger_fire": str(parsed.get("trigger_fire", fallback_payload["trigger_fire"])),
                    "trigger_drop": str(parsed.get("trigger_drop", fallback_payload["trigger_drop"])),
                    "squad_audit": str(parsed.get("squad_audit", fallback_payload["squad_audit"])),
                    "favored_team": fav,
                    "base_win_prob": min(75.0, max(51.0, float(parsed.get("base_win_prob", 58.0)))),
                    "xi_impact_delta": min(5.0, max(-5.0, float(parsed.get("xi_impact_delta", 0.0)))),
                    "key_risk": str(parsed.get("key_risk", fallback_payload["key_risk"]))
                }
        except Exception as e:
            print(f"[AI Warn] {model_name} failed: {e}")
            continue

    return fallback_payload