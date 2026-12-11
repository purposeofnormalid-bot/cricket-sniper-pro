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

    if is_league:
        lab_header = "🧪 TOSS LAB • [LEAGUE]"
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
    else:
        lab_header = "🧪 TOSS LAB • [INTL • TEST]" if fmt == "TEST" else "🧪 TOSS LAB • [INTL]"
        m1_label, m1_data = "M1 Swg", f"+{dyn_swing:.1f}%"
        if dyn_swing < 4.0:
            m1_side, m1_team = "NEED", needs_team
            r1_txt = f"• <b>M1 Swg:</b> ৪%-এর কম ➔ <b>{esc(m1_team)} (Need)</b>"
        else:
            m1_side, m1_team = "EDGE", edge_team
            r1_txt = f"• <b>M1 Swg:</b> ৪% বা বেশি ➔ <b>{esc(m1_team)} (Edge)</b>"

        m2_label, m2_data = "M2 Dew", f"{spread:.1f}°C"
        if spread < 8.0:
            m2_side, m2_team = "NEED", needs_team
            r2_txt = f"• <b>M2 Dew:</b> ৮°C-এর কম ➔ <b>{esc(m2_team)} (Need)</b>"
        else:
            m2_side, m2_team = "EDGE", edge_team
            r2_txt = f"• <b>M2 Dew:</b> ৮°C বা বেশি ➔ <b>{esc(m2_team)} (Edge)</b>"

    m1_pick = _lab_pick_str(m1_team, m1_side)
    m2_pick = _lab_pick_str(m2_team, m2_side)

    # INTL SKIP Safety Filter: Swing <= 1.5% & Odds Pending
    odds_pending = not (m.get("open_t1_odds") and m.get("open_t2_odds"))
    if (not is_league) and (dyn_swing <= 1.5) and odds_pending:
        sync_line = "SYNC ➔ ⚠️ INTL SKIP (No Odds + Swg≤1.5%)"
    elif _is_same_team(m1_team, m2_team, m):
        sync_line = f"SYNC ➔ 🟢 DOUBLE SYNC: {m1_team}"
    else:
        sync_line = f"SYNC ➔ 🟡 SPLIT • Shift: {m1_team} (M1)"

    border = "+--------+---------+-------------+"

    def _row(c1: str, c2: str, c3: str) -> str:
        return f"| {c1:<6} |{c2:^9}|{c3:^13}|"

    table_lines = [
        lab_header, border, _row("Method", "Data", "Pick"), border,
        _row(m1_label, m1_data, m1_pick), _row(m2_label, m2_data, m2_pick),
        border, sync_line
    ]
    pre_box = f"<pre>{esc(chr(10).join(table_lines))}</pre>"
    reasons_block = f"{r1_txt}\n{r2_txt}"
    rules_box = (
        "<blockquote expandable>📖 <b>TOSS LAB RULES (মনে রাখার সূত্র)</b>\n"
        "• <b>League:</b> M1 Dew (৮°C-এর কম Need, ৮°C বা বেশি Edge) | M2 Swing (২%-এর কম Need, ২% বা বেশি Edge)\n"
        "• <b>Intl:</b> M1 Swing (৪%-এর কম Need, ৪% বা বেশি Edge) | M2 Dew (৮°C-এর কম Need, ৮°C বা বেশি Edge)\n"
        "• <b>Safety:</b> Intl ম্যাচে Odds Pending + Swing ≤1.5% হলে অটোমেটিক SKIP হবে।</blockquote>"
    )
    return f"{pre_box}\n{reasons_block}\n{rules_box}"