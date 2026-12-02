import json
import re
from google import genai
from google.genai import types
from config import GEMINI_API_KEY, GEMINI_PRIMARY_MODEL, GEMINI_FALLBACK_MODEL


def _extract_json(text: str) -> dict:
    cleaned = re.sub(r"```json\s*|\s*```", "", (text or "").strip())
    match = re.search(r"\{.*\}", cleaned, re.DOTALL)
    if match:
        return json.loads(match.group(0))
    return {}


def analyze_match_with_ai(match: dict, weather: dict, center: dict = None, stage: str = "PRE_TOSS") -> dict:
    """Gemini Pro + Google Search দিয়ে লাইভ পিচ, ক্যাপ্টেন মাইন্ডসেট ও ৩-পয়েন্ট এজ বের করে।"""
    fallback_payload = {
        "ai_ok": False,
        "model_used": "Fallback-Math",
        "pitch_summary": f"{match['pitch']} | Par {match['par_score']}",
        "toss_edge": [
            f"Venue chasing win rate sits at {match['chase_pct']}%.",
            f"Weather check: {weather['dew_tag']}.",
            "New ball swing in first 3 overs favors disciplined seamers."
        ],
        "needs_toss_more": [
            "Side batting second needs dew to settle after over 8.",
            "Team batting first must clear par +12 to neutralize dew.",
            "Death bowling economy will decide tight chase."
        ],
        "captain_mindset": "Captains favor chasing under lights when humidity exceeds 70%.",
        "favored_team": match["t1"],
        "base_win_prob": 56.0,
        "xi_impact_delta": 0.0
    }

    if not GEMINI_API_KEY:
        return fallback_payload

    client = genai.Client(api_key=GEMINI_API_KEY)
    toss_info = ""
    if center and center.get("toss_winner"):
        toss_info = (
            f"CONFIRMED TOSS: {center['toss_winner']} won the toss and elected to {center['toss_decision']}. "
            f"XI Sample: {', '.join((center.get('xi_t1') or [])[:6])}"
        )

    prompt = f"""
You are an elite professional cricket quantitative analyst. Search live updates for today's match:
Match: {match['t1_full']} vs {match['t2_full']} ({match['category']} {match['format']} - {match['series']})
Venue: {match['venue']} | Historical Par: {match['par_score']} | Chasing Win %: {match['chase_pct']}%
Forecast: Temp {weather['temp']}C, Humidity {weather['humidity']}%, Dew Tag: {weather['dew_tag']}, Rain: {weather['rain_pct']}%
Stage: {stage}
{toss_info}

Search Google for today's pitch report (fresh vs used surface), recent team form, captain toss tendencies, and any last-minute injury news.
Return ONLY a valid JSON object with these exact keys:
{{
  "pitch_summary": "1 concise sentence on today's surface & pace/spin bias",
  "toss_edge": ["Point 1", "Point 2", "Point 3"],
  "needs_toss_more": ["Point 1", "Point 2", "Point 3"],
  "captain_mindset": "1 concise sentence on captain toss decision & aggression",
  "favored_team": "{match['t1']} or {match['t2']}",
  "base_win_prob": 63.5,
  "xi_impact_delta": 0.0
}}
Rules:
- Keep each bullet point under 14 words, factual and sharp.
- base_win_prob must be realistic (between 51.0 and 74.0).
- xi_impact_delta must be between -5.0 and +5.0 based on lineup strength/injuries.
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
                fav = parsed.get("favored_team", match["t1"])
                if match["t2"].lower() in fav.lower() or match["t2_full"].lower() in fav.lower():
                    fav = match["t2"]
                else:
                    fav = match["t1"]

                return {
                    "ai_ok": True,
                    "model_used": model_name,
                    "pitch_summary": str(parsed.get("pitch_summary", fallback_payload["pitch_summary"])),
                    "toss_edge": list(parsed.get("toss_edge", fallback_payload["toss_edge"]))[:3],
                    "needs_toss_more": list(parsed.get("needs_toss_more", fallback_payload["needs_toss_more"]))[:3],
                    "captain_mindset": str(parsed.get("captain_mindset", fallback_payload["captain_mindset"])),
                    "favored_team": fav,
                    "base_win_prob": min(75.0, max(50.5, float(parsed.get("base_win_prob", 56.0)))),
                    "xi_impact_delta": min(5.0, max(-5.0, float(parsed.get("xi_impact_delta", 0.0))))
                }
        except Exception as e:
            print(f"[AI Warn] {model_name} failed: {e}")
            continue

    return fallback_payload
