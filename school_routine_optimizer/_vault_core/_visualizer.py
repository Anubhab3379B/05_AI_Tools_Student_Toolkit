"""
_vault_core/_visualizer.py
Renders the color-coded Monday-to-Saturday (8 periods/day) Master Timetable,
Teacher Unique ID Routine Directory, Syllabus Accounting Ledger, and 7:30 AM
Printable Substitution Slips across all classes and sections (Nursery to Class 12).
"""

from __future__ import annotations

import html
from pathlib import Path
from typing import Any

from . import VaultAccessError, _CapabilityToken
from ._auth_gate import SessionContext, require_permission
from ._ledger_chain import DAYS_OF_WEEK, VALID_PERIODS, natural_class_sort_key

COLOR_STYLES: dict[str, tuple[str, str, str, str]] = {
    "REGULAR": ("#dcfce7", "#14532d", "#86efac", "Regular Scheduled Class"),
    "SUBJECT_SUB": ("#dbeafe", "#1e3a8a", "#93c5fd", "Subject-Specialist Substitute"),
    "SYLLABUS_CATCHUP": ("#fef3c7", "#78350f", "#fcd34d", "Syllabus Catch-Up Cover"),
    "SYLLABUS_SWAP": ("#fde68a", "#78350f", "#f59e0b", "Authorized Syllabus Reallocation / Swap"),
    "TIER_SUPERVISION": ("#f3e8ff", "#581c87", "#d8b4fe", "Same-Tier Supervision"),
    "ADMIN_DISCRETION": ("#fae8ff", "#701a75", "#f0abfc", "Admin-Discretion Cover"),
    "UNASSIGNED": ("#fee2e2", "#991b1b", "#fca5a5", "Unassigned - Override Needed"),
}


class _TimetableVisualizer:
    def __init__(self, token: _CapabilityToken, expected_sig: str, ledger: Any) -> None:
        self._badge = token.claim_slot("visualizer", expected_sig)
        self._ledger = ledger
        self._auth_gate: Any = None
        self._ring_manifest: dict[str, str] | None = None

    def bind_auth_gate(self, auth_gate: Any, ring_manifest: dict[str, str]) -> None:
        if ring_manifest.get("visualizer") != self._badge:
            raise VaultAccessError("Ring manifest mismatch on _TimetableVisualizer.")
        self._auth_gate = auth_gate
        self._ring_manifest = dict(ring_manifest)

    @require_permission({"TEACHER", "ADMIN", "CREATOR"})
    def render_html_board(self, session: SessionContext, date_str: str) -> str:
        """
        Builds a complete, offline-ready, color-coded Monday-Saturday (8 periods/day)
        interactive HTML dashboard across all K-12 classes, teacher IDs, and syllabus ledgers.
        """
        conn = self._ledger._conn

        users_map: dict[str, dict[str, Any]] = {}
        for r in conn.execute("SELECT * FROM users WHERE active = 1 ORDER BY teacher_id ASC"):
            users_map[r["teacher_id"]] = dict(r)

        subs_list = self._ledger.get_substitutions_for_date(session, date_str)
        subs_by_slot: dict[tuple[str, int, str], dict[str, Any]] = {
            (r["day_of_week"], int(r["period_no"]), r["class_section"]): r for r in subs_list
        }

        raw_classes = [
            (r["class_section"], r["grade_tier"])
            for r in conn.execute(
                "SELECT DISTINCT class_section, grade_tier FROM master_timetable"
            )
        ]
        raw_classes.sort(key=lambda pair: natural_class_sort_key(pair[0]))

        grid: dict[tuple[str, str, int], dict[str, Any]] = {}
        teacher_grid: dict[tuple[str, str, int], dict[str, Any]] = {}
        for r in conn.execute("SELECT * FROM master_timetable"):
            d = dict(r)
            grid[(d["class_section"], d["day_of_week"], int(d["period_no"]))] = d
            teacher_grid[(d["teacher_id"], d["day_of_week"], int(d["period_no"]))] = d

        syllabus_rows = self._ledger.get_syllabus_accounting_report(session)

        # KPI calculations
        absent_ids_today = sorted(
            {r["absent_teacher_id"] for r in subs_list if r["absence_reason"] in ("ABSENT", "PARTIAL_LEAVE")}
        )
        specialist_or_syllabus_cnt = sum(
            1
            for r in subs_list
            if r["allocation_code"] in ("SUBJECT_SUB", "SYLLABUS_CATCHUP", "SYLLABUS_SWAP")
        )
        unassigned_cnt = sum(1 for r in subs_list if r["allocation_code"] == "UNASSIGNED")
        authorized_donors_cnt = sum(1 for r in syllabus_rows if r["authorized_reallocation"])

        # Legend pills
        legend_items = [
            ("REGULAR", "Regular Class"),
            ("SUBJECT_SUB", "Subject Specialist Sub"),
            ("SYLLABUS_CATCHUP", "Syllabus Catch-Up / Swap"),
            ("TIER_SUPERVISION", "Tier / Admin Cover"),
            ("UNASSIGNED", "Unassigned Alert"),
        ]
        legend_html = "".join(
            f'<span class="badge" style="background:{COLOR_STYLES[k][0]};color:{COLOR_STYLES[k][1]};'
            f'border:1px solid {COLOR_STYLES[k][2]};">{html.escape(lbl)}</span>'
            for k, lbl in legend_items
        )

        # Class filter options
        class_options_html = '<option value="ALL">All Classes &amp; Sections (Nursery &ndash; Class 12)</option>' + "".join(
            f'<option value="{html.escape(cls)}">{html.escape(cls)} ({html.escape(tier)})</option>'
            for cls, tier in raw_classes
        )

        # Build per-class Monday-Saturday x P1-P8 cards
        class_cards_html: list[str] = []
        for cls, tier in raw_classes:
            period_rows: list[str] = []
            has_sub_in_class = False
            for p in VALID_PERIODS:
                day_cells = [f'<td class="p-col"><strong>P{p}</strong></td>']
                for day in DAYS_OF_WEEK:
                    sub = subs_by_slot.get((day, p, cls))
                    base = grid.get((cls, day, p))
                    if sub:
                        has_sub_in_class = True
                        code = sub["allocation_code"]
                        bg, fg, bdr, _ = COLOR_STYLES.get(code, COLOR_STYLES["ADMIN_DISCRETION"])
                        t_name = sub["assigned_teacher_name"]
                        t_id = sub["assigned_teacher_id"]
                        abs_name = sub["absent_teacher_name"] or sub["absent_teacher_id"]
                        room_tag = (
                            f' <span class="room-pill">{html.escape(sub["room_resource"])}</span>'
                            if sub["room_resource"] != "CLASSROOM"
                            else ""
                        )
                        search_blob = f"{cls} {sub['subject']} {t_name} {t_id} {sub['absent_teacher_id']}".lower()
                        day_cells.append(
                            f'<td class="slot-cell is-sub" data-search="{html.escape(search_blob)}" '
                            f'style="background:{bg};color:{fg};border-left:4px solid {bdr};">'
                            f'<div class="subj-title">{html.escape(sub["subject"])}{room_tag}</div>'
                            f'<div class="t-line">{html.escape(t_name)} <code>{html.escape(t_id)}</code></div>'
                            f'<div class="sub-note">Covers {html.escape(abs_name)} ({html.escape(sub["absent_teacher_id"])})</div>'
                            f"</td>"
                        )
                    elif base:
                        bg, fg, bdr, _ = COLOR_STYLES["REGULAR"]
                        tid = base["teacher_id"]
                        t_name = users_map.get(tid, {}).get("full_name", tid)
                        room_tag = (
                            f' <span class="room-pill">{html.escape(base["room_resource"])}</span>'
                            if base["room_resource"] != "CLASSROOM"
                            else ""
                        )
                        search_blob = f"{cls} {base['subject']} {t_name} {tid}".lower()
                        day_cells.append(
                            f'<td class="slot-cell" data-search="{html.escape(search_blob)}" '
                            f'style="background:{bg};color:{fg};border-left:3px solid {bdr};">'
                            f'<div class="subj-title">{html.escape(base["subject"])}{room_tag}</div>'
                            f'<div class="t-line">{html.escape(t_name)} <code>{html.escape(tid)}</code></div>'
                            f"</td>"
                        )
                    else:
                        day_cells.append(
                            '<td class="slot-cell free-cell">Free / Co-Curricular</td>'
                        )
                period_rows.append(f"<tr>{''.join(day_cells)}</tr>")

            class_cards_html.append(
                f'<section class="class-block" data-class="{html.escape(cls)}" '
                f'data-tier="{html.escape(tier)}" data-hassub="{"1" if has_sub_in_class else "0"}">'
                f'<div class="class-header">'
                f'<h2>{html.escape(cls)}</h2>'
                f'<span class="tier-chip">{html.escape(tier)}</span>'
                f"</div>"
                f'<div class="table-wrap"><table>'
                f"<thead><tr><th>Period</th>{''.join(f'<th>{d}</th>' for d in DAYS_OF_WEEK)}</tr></thead>"
                f"<tbody>{''.join(period_rows)}</tbody>"
                f"</table></div></section>"
            )

        # Build Tab 2: Today's Substitution Dispatch Rows
        sub_dispatch_rows: list[str] = []
        for r in subs_list:
            code = r["allocation_code"]
            bg, fg, bdr, _ = COLOR_STYLES.get(code, COLOR_STYLES["ADMIN_DISCRETION"])
            sub_dispatch_rows.append(
                f"<tr>"
                f"<td><strong>P{int(r['period_no'])}</strong> ({html.escape(r['day_of_week'])})</td>"
                f"<td><strong>{html.escape(r['class_section'])}</strong></td>"
                f"<td>{html.escape(r['subject'])}</td>"
                f"<td>{html.escape(r['room_resource'])}</td>"
                f"<td>{html.escape(r['absent_teacher_name'] or '')} <code>{html.escape(r['absent_teacher_id'])}</code></td>"
                f"<td><strong>{html.escape(r['assigned_teacher_name'])}</strong> <code>{html.escape(r['assigned_teacher_id'])}</code></td>"
                f'<td><span class="badge" style="background:{bg};color:{fg};border:1px solid {bdr};">'
                f"{html.escape(r['priority_label'])}</span></td>"
                f"</tr>"
            )
        sub_table_body = (
            "".join(sub_dispatch_rows)
            if sub_dispatch_rows
            else '<tr><td colspan="7" style="text-align:center;padding:20px;color:#64748b;">No substitutions or swaps recorded for this date.</td></tr>'
        )

        # Build Tab 3: Teacher Unique ID Routines (Mon-Sat x P1-P8)
        teacher_cards_html: list[str] = []
        teacher_options_html = '<option value="ALL">All Active Teachers (Unique ID Directory)</option>'
        for tid, u in users_map.items():
            if u["role"] != "TEACHER":
                continue
            subj_list = ", ".join(self._parse_json_list(u["subjects_json"]))
            placeholder_tag = " [Placeholder Roster]" if u["is_placeholder"] else ""
            teacher_options_html += (
                f'<option value="{html.escape(tid)}">{html.escape(tid)} &mdash; '
                f'{html.escape(u["full_name"])} ({html.escape(subj_list)})</option>'
            )
            t_rows: list[str] = []
            weekly_count = 0
            for day in DAYS_OF_WEEK:
                p_cells = [f'<td class="p-col"><strong>{day}</strong></td>']
                for p in VALID_PERIODS:
                    slot = teacher_grid.get((tid, day, p))
                    if slot:
                        weekly_count += 1
                        p_cells.append(
                            f'<td style="background:#dcfce7;color:#14532d;">'
                            f'<strong>{html.escape(slot["class_section"])}</strong><br>'
                            f'<small>{html.escape(slot["subject"])}</small></td>'
                        )
                    else:
                        p_cells.append('<td class="free-cell">Free</td>')
                t_rows.append(f"<tr>{''.join(p_cells)}</tr>")

            teacher_cards_html.append(
                f'<section class="teacher-block" data-tid="{html.escape(tid)}">'
                f'<div class="class-header">'
                f'<div><strong>{html.escape(u["full_name"])}</strong>{html.escape(placeholder_tag)} '
                f'<code>{html.escape(tid)}</code> &bull; Subjects: <em>{html.escape(subj_list)}</em></div>'
                f'<span class="tier-chip">{html.escape(u["grade_tier"])} &bull; {weekly_count}/48 Periods/Wk</span>'
                f"</div>"
                f'<div class="table-wrap"><table>'
                f"<thead><tr><th>Day</th>{''.join(f'<th>P{p}</th>' for p in VALID_PERIODS)}</tr></thead>"
                f"<tbody>{''.join(t_rows)}</tbody>"
                f"</table></div></section>"
            )

        # Build Tab 4: Syllabus Completion & Credit Accounting Ledger
        ledger_rows_html: list[str] = []
        for s in syllabus_rows:
            pct = int(s["syllabus_percent"])
            bar_color = "#16a34a" if pct >= 100 else ("#2563eb" if pct >= 75 else "#d97706")
            auth_badge = (
                '<span class="badge" style="background:#dcfce7;color:#166534;border:1px solid #86efac;">Authorized Pool</span>'
                if s["authorized_reallocation"]
                else (
                    '<span class="badge" style="background:#e2e8f0;color:#475569;">Completed (Locked)</span>'
                    if s["is_completed"]
                    else '<span class="badge" style="background:#fef3c7;color:#92400e;">In Progress</span>'
                )
            )
            net_bal = int(s["net_credit_balance"])
            net_str = f"+{net_bal}" if net_bal > 0 else str(net_bal)
            ledger_rows_html.append(
                f"<tr>"
                f"<td><strong>{html.escape(s['class_section'])}</strong></td>"
                f"<td>{html.escape(s['subject'])}</td>"
                f"<td>{html.escape(s['full_name'])} <code>{html.escape(s['teacher_id'])}</code></td>"
                f"<td>"
                f'<div style="display:flex;align-items:center;gap:8px;">'
                f'<div style="flex:1;background:#e2e8f0;height:8px;border-radius:4px;overflow:hidden;min-width:80px;">'
                f'<div style="width:{pct}%;background:{bar_color};height:100%;"></div></div>'
                f"<strong>{pct}%</strong></div></td>"
                f"<td>{int(s['remaining_sessional_periods'])} / {int(s['total_sessional_periods'])}</td>"
                f"<td>{auth_badge}</td>"
                f"<td>{int(s['donated_periods'])}</td>"
                f"<td>{int(s['received_periods'])}</td>"
                f"<td><strong>{net_str}</strong></td>"
                f"</tr>"
            )

        # Build Tab 5: Printable 7:30 AM Staffroom Slips grouped by Substitute Teacher
        by_sub_teacher: dict[str, list[dict[str, Any]]] = {}
        for r in subs_list:
            by_sub_teacher.setdefault(r["assigned_teacher_id"], []).append(r)

        slip_cards_html: list[str] = []
        for stid, duties in sorted(by_sub_teacher.items()):
            t_name = duties[0]["assigned_teacher_name"]
            li_items = "".join(
                f"<li><strong>Period {int(d['period_no'])}</strong> &rarr; "
                f"<strong>{html.escape(d['class_section'])}</strong> ({html.escape(d['room_resource'])}) "
                f"&bull; {html.escape(d['subject'])} "
                f"<small>[Covers {html.escape(d['absent_teacher_id'])}]</small></li>"
                for d in duties
            )
            slip_cards_html.append(
                f'<div class="slip-card">'
                f'<div class="slip-hdr"><strong>7:30 AM Duty Slip &mdash; {html.escape(date_str)}</strong>'
                f"<span><code>{html.escape(stid)}</code></span></div>"
                f"<p style='margin:6px 0;'><strong>Teacher:</strong> {html.escape(t_name)}</p>"
                f"<ul>{li_items}</ul>"
                f'<div class="slip-ftr">Authorized by: {html.escape(session.actor_id)} &bull; Signature: ________________</div>'
                f"</div>"
            )
        slips_section_html = (
            "".join(slip_cards_html)
            if slip_cards_html
            else '<p style="color:#64748b;">No morning duty slips required for this date.</p>'
        )

        return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>School Master Routine &amp; Substitution Board ({html.escape(date_str)})</title>
<style>
  :root {{
    --bg: #f8fafc;
    --card: #ffffff;
    --ink: #0f172a;
    --muted: #64748b;
    --border: #cbd5e1;
    --nav: #0f172a;
    --accent: #2563eb;
  }}
  * {{ box-sizing: border-box; }}
  body {{ font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif; margin: 0; background: var(--bg); color: var(--ink); }}
  header {{ background: var(--nav); color: #fff; padding: 20px 28px; display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 12px; }}
  header h1 {{ margin: 0; font-size: 20px; }}
  header .meta {{ font-size: 13px; color: #cbd5e1; }}
  .container {{ max-width: 1480px; margin: 0 auto; padding: 20px 24px 48px; }}
  .kpi-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 12px; margin-bottom: 18px; }}
  .kpi-card {{ background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 14px 16px; }}
  .kpi-card .lbl {{ font-size: 12px; text-transform: uppercase; letter-spacing: .04em; color: var(--muted); }}
  .kpi-card .val {{ font-size: 24px; font-weight: 700; margin-top: 4px; }}
  .legend {{ display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 16px; align-items: center; }}
  .badge {{ padding: 4px 10px; border-radius: 999px; font-size: 12px; font-weight: 600; display: inline-block; }}
  .tabs {{ display: flex; flex-wrap: wrap; gap: 6px; border-bottom: 2px solid var(--border); margin-bottom: 18px; }}
  .tab-btn {{ border: none; background: transparent; padding: 10px 16px; font-size: 14px; font-weight: 600; color: var(--muted); cursor: pointer; border-bottom: 3px solid transparent; margin-bottom: -2px; }}
  .tab-btn.active {{ color: var(--accent); border-bottom-color: var(--accent); background: #eff6ff; border-radius: 8px 8px 0 0; }}
  .tab-panel {{ display: none; }}
  .tab-panel.active {{ display: block; }}
  .toolbar {{ display: flex; flex-wrap: wrap; gap: 10px; background: var(--card); padding: 12px 14px; border: 1px solid var(--border); border-radius: 10px; margin-bottom: 16px; align-items: center; }}
  .toolbar select, .toolbar input[type="text"] {{ padding: 7px 10px; border: 1px solid var(--border); border-radius: 6px; font-size: 13px; min-width: 200px; }}
  .class-block, .teacher-block {{ background: var(--card); border: 1px solid var(--border); border-radius: 10px; margin-bottom: 18px; overflow: hidden; }}
  .class-header {{ display: flex; justify-content: space-between; align-items: center; padding: 10px 16px; background: #f1f5f9; border-bottom: 1px solid var(--border); }}
  .class-header h2 {{ margin: 0; font-size: 16px; }}
  .tier-chip {{ font-size: 12px; font-weight: 600; background: #e2e8f0; color: #334155; padding: 3px 9px; border-radius: 6px; }}
  .table-wrap {{ overflow-x: auto; }}
  table {{ border-collapse: collapse; width: 100%; font-size: 12.5px; }}
  th, td {{ border: 1px solid #e2e8f0; padding: 7px 9px; text-align: left; vertical-align: top; }}
  th {{ background: #1e293b; color: #fff; font-weight: 600; white-space: nowrap; }}
  .p-col {{ width: 64px; background: #f8fafc; text-align: center; white-space: nowrap; }}
  .subj-title {{ font-weight: 700; margin-bottom: 2px; }}
  .t-line {{ font-size: 11.5px; }}
  .sub-note {{ font-size: 11px; margin-top: 3px; opacity: 0.9; font-style: italic; }}
  .free-cell {{ background: #f8fafc; color: #94a3b8; font-size: 11.5px; text-align: center; vertical-align: middle; }}
  .room-pill {{ font-size: 10px; background: rgba(15,23,42,0.12); padding: 1px 5px; border-radius: 4px; font-weight: 600; }}
  code {{ font-family: ui-monospace, SFMono-Regular, Consolas, monospace; font-size: 11px; background: rgba(15,23,42,0.07); padding: 1px 4px; border-radius: 4px; }}
  .slips-grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(340px, 1fr)); gap: 14px; }}
  .slip-card {{ background: #fff; border: 1.5px dashed #475569; border-radius: 8px; padding: 14px; }}
  .slip-hdr {{ display: flex; justify-content: space-between; border-bottom: 1px solid #e2e8f0; padding-bottom: 6px; font-size: 13px; }}
  .slip-card ul {{ margin: 8px 0 12px; padding-left: 18px; font-size: 12.5px; line-height: 1.55; }}
  .slip-ftr {{ font-size: 11px; color: var(--muted); border-top: 1px solid #e2e8f0; padding-top: 6px; }}
  @media print {{
    header, .tabs, .toolbar, .kpi-grid, .legend {{ display: none !important; }}
    .tab-panel {{ display: none !important; }}
    .tab-panel.active {{ display: block !important; }}
    .slip-card {{ break-inside: avoid; }}
  }}
</style>
</head>
<body>
<header>
  <div>
    <h1>School Master Routine &amp; Substitution Optimizer (Nursery &ndash; Class 12)</h1>
    <div class="meta">Target Date: <strong>{html.escape(date_str)}</strong> &bull; Schedule: Monday&ndash;Saturday (8 Periods/Day)</div>
  </div>
  <div class="meta">
    Verified Session: <strong>{html.escape(session.full_name)}</strong> (<code>{html.escape(session.actor_id)}</code> &bull; {html.escape(session.role)})
  </div>
</header>

<div class="container">
  <div class="kpi-grid">
    <div class="kpi-card"><div class="lbl">Absent Teachers ({html.escape(date_str)})</div><div class="val">{len(absent_ids_today)}</div></div>
    <div class="kpi-card"><div class="lbl">Substituted / Swapped Periods</div><div class="val">{len(subs_list)}</div></div>
    <div class="kpi-card"><div class="lbl">Subject &amp; Syllabus Matches</div><div class="val">{specialist_or_syllabus_cnt} / {len(subs_list)}</div></div>
    <div class="kpi-card"><div class="lbl">Authorized Syllabus Pools</div><div class="val">{authorized_donors_cnt}</div></div>
    <div class="kpi-card"><div class="lbl">Unassigned Alerts</div><div class="val" style="color:{'#dc2626' if unassigned_cnt else '#16a34a'};">{unassigned_cnt}</div></div>
  </div>

  <div class="legend">{legend_html}</div>

  <div class="tabs">
    <button class="tab-btn active" onclick="switchTab('tab-master', this)">1. Master Mon&ndash;Sat Grid (8 Periods)</button>
    <button class="tab-btn" onclick="switchTab('tab-subs', this)">2. Daily Substitution Notice ({len(subs_list)})</button>
    <button class="tab-btn" onclick="switchTab('tab-teachers', this)">3. Teacher Unique ID Routines</button>
    <button class="tab-btn" onclick="switchTab('tab-syllabus', this)">4. Syllabus Accounting Ledger</button>
    <button class="tab-btn" onclick="switchTab('tab-slips', this)">5. 7:30 AM Printable Slips</button>
  </div>

  <div id="tab-master" class="tab-panel active">
    <div class="toolbar">
      <label><strong>Class-Section:</strong>
        <select id="clsFilter" onchange="applyMasterFilters()">{class_options_html}</select>
      </label>
      <label><strong>Grade Tier:</strong>
        <select id="tierFilter" onchange="applyMasterFilters()">
          <option value="ALL">All Tiers</option>
          <option value="PRE_PRIMARY">PRE_PRIMARY (Nursery-KG)</option>
          <option value="PRIMARY">PRIMARY (1-5)</option>
          <option value="MIDDLE">MIDDLE (6-8)</option>
          <option value="SECONDARY">SECONDARY (9-10)</option>
          <option value="SENIOR_SECONDARY">SENIOR_SECONDARY (11-12)</option>
        </select>
      </label>
      <label><strong>Search Teacher / ID / Subject:</strong>
        <input type="text" id="textSearch" oninput="applyMasterFilters()" placeholder="e.g. Physics or TCH-2026-005">
      </label>
      <label style="display:flex;align-items:center;gap:6px;font-size:13px;cursor:pointer;">
        <input type="checkbox" id="onlySubsToggle" onchange="applyMasterFilters()">
        Classes with substitutions today only
      </label>
    </div>
    <div id="masterBlocks">{''.join(class_cards_html)}</div>
  </div>

  <div id="tab-subs" class="tab-panel">
    <div class="class-block">
      <div class="class-header"><h2>Morning Substitution &amp; Syllabus Reallocation Schedule ({html.escape(date_str)})</h2></div>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Period</th>
              <th>Class-Section</th>
              <th>Subject / Activity</th>
              <th>Room / Lab</th>
              <th>Original Teacher (ID)</th>
              <th>Assigned Teacher (ID)</th>
              <th>Optimization Priority Basis</th>
            </tr>
          </thead>
          <tbody>{sub_table_body}</tbody>
        </table>
      </div>
    </div>
  </div>

  <div id="tab-teachers" class="tab-panel">
    <div class="toolbar">
      <label><strong>Select Teacher Unique ID:</strong>
        <select id="tidFilter" onchange="applyTeacherFilter()">{teacher_options_html}</select>
      </label>
    </div>
    <div id="teacherBlocks">{''.join(teacher_cards_html)}</div>
  </div>

  <div id="tab-syllabus" class="tab-panel">
    <div class="class-block">
      <div class="class-header"><h2>Syllabus Completion &amp; Interchangeable Period Accounting Ledger</h2></div>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Class-Section</th>
              <th>Subject</th>
              <th>Assigned Teacher (ID)</th>
              <th>Syllabus Progress</th>
              <th>Remaining Term Periods</th>
              <th>Reallocation Status</th>
              <th>Donated</th>
              <th>Received</th>
              <th>Net Credit</th>
            </tr>
          </thead>
          <tbody>{''.join(ledger_rows_html)}</tbody>
        </table>
      </div>
    </div>
  </div>

  <div id="tab-slips" class="tab-panel">
    <div class="toolbar">
      <button onclick="window.print()" style="padding:8px 14px;background:#0f172a;color:#fff;border:none;border-radius:6px;cursor:pointer;font-weight:600;">Print 7:30 AM Duty Slips</button>
      <span style="font-size:13px;color:#64748b;">Distribute to substitute teachers or staffroom noticeboard.</span>
    </div>
    <div class="slips-grid">{slips_section_html}</div>
  </div>
</div>

<script>
function switchTab(panelId, btn) {{
  document.querySelectorAll('.tab-panel').forEach(p => p.classList.remove('active'));
  document.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('active'));
  document.getElementById(panelId).classList.add('active');
  btn.classList.add('active');
}}

function applyMasterFilters() {{
  const cls = document.getElementById('clsFilter').value;
  const tier = document.getElementById('tierFilter').value;
  const q = document.getElementById('textSearch').value.trim().toLowerCase();
  const onlySubs = document.getElementById('onlySubsToggle').checked;

  document.querySelectorAll('#masterBlocks .class-block').forEach(sec => {{
    let ok = true;
    if (cls !== 'ALL' && sec.dataset.class !== cls) ok = false;
    if (tier !== 'ALL' && sec.dataset.tier !== tier) ok = false;
    if (onlySubs && sec.dataset.hassub !== '1') ok = false;

    const cells = sec.querySelectorAll('.slot-cell[data-search]');
    let matchInBlock = (q === '');
    cells.forEach(td => {{
      if (q !== '' && td.dataset.search.includes(q)) {{
        matchInBlock = true;
        td.style.outline = '2.5px solid #0f172a';
      }} else {{
        td.style.outline = 'none';
      }}
    }});
    if (!matchInBlock) ok = false;
    sec.style.display = ok ? 'block' : 'none';
  }});
}}

function applyTeacherFilter() {{
  const tid = document.getElementById('tidFilter').value;
  document.querySelectorAll('#teacherBlocks .teacher-block').forEach(sec => {{
    sec.style.display = (tid === 'ALL' || sec.dataset.tid === tid) ? 'block' : 'none';
  }});
}}
</script>
</body>
</html>
"""

    @require_permission({"TEACHER", "ADMIN", "CREATOR"})
    def export_html_board(
        self,
        session: SessionContext,
        date_str: str,
        output_html_path: str | Path = "routine_board.html",
    ) -> str:
        """Writes the interactive color-coded Monday-Saturday HTML board to disk."""
        out_path = Path(output_html_path)
        doc = self.render_html_board(session, date_str)
        out_path.write_text(doc, encoding="utf-8")
        return str(out_path.resolve())

    @require_permission({"TEACHER", "ADMIN", "CREATOR"})
    def export_morning_slips(
        self,
        session: SessionContext,
        date_str: str,
        output_txt_path: str | Path = "morning_slips.txt",
    ) -> str:
        """
        Generates compact 7:30 AM per-teacher notification slips ready for printing
        or pasting into a school staff WhatsApp/email broadcast.
        """
        subs_list = self._ledger.get_substitutions_for_date(session, date_str)
        grouped: dict[str, list[dict[str, Any]]] = {}
        for r in subs_list:
            grouped.setdefault(r["assigned_teacher_id"], []).append(r)

        lines = [
            "=" * 74,
            f"MORNING SUBSTITUTION & SYLLABUS REALLOCATION SLIPS  |  DATE: {date_str}",
            f"Generated by: {session.full_name} ({session.actor_id})",
            "=" * 74,
            "",
        ]
        if not grouped:
            lines.append("No substitutions scheduled for this date.")
        else:
            for tid, duties in sorted(grouped.items()):
                t_name = duties[0]["assigned_teacher_name"]
                lines.append(f"TEACHER: {t_name}  [{tid}]")
                lines.append("-" * 74)
                for d in duties:
                    lines.append(
                        f"  * Period {int(d['period_no'])} ({d['day_of_week']}) | "
                        f"{d['class_section']:<13} | Room: {d['room_resource']:<11} | "
                        f"{d['subject']}  [Covers {d['absent_teacher_id']}]"
                    )
                lines.append("")

        out_path = Path(output_txt_path)
        out_path.write_text("\n".join(lines), encoding="utf-8")
        return str(out_path.resolve())

    @require_permission({"TEACHER", "ADMIN", "CREATOR"})
    def format_console_summary(self, session: SessionContext, date_str: str) -> str:
        """Returns a formatted ASCII/text summary table of substitutions for terminal output."""
        subs_list = self._ledger.get_substitutions_for_date(session, date_str)
        if not subs_list:
            return f"No substitutions recorded for {date_str}."

        header = (
            f"{'Per':<4} | {'Class':<13} | {'Assigned Teacher (ID)':<34} | "
            f"{'Code':<17} | {'Subject / Basis'}"
        )
        sep = "-" * 105
        out = [sep, header, sep]
        for r in subs_list:
            who = f"{r['assigned_teacher_name'][:16]} ({r['assigned_teacher_id']})"
            out.append(
                f"P{int(r['period_no']):<3} | {r['class_section']:<13} | {who:<34} | "
                f"{r['allocation_code']:<17} | {r['subject']}"
            )
        out.append(sep)
        return "\n".join(out)

    @staticmethod
    def _parse_json_list(raw: str) -> list[str]:
        import json

        try:
            val = json.loads(raw)
            return [str(x) for x in val] if isinstance(val, list) else [str(val)]
        except Exception:
            return [raw]

