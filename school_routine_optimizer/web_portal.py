"""
web_portal.py
Zero-dependency Local Browser Portal for School Routine & Substitution Operations.
Uses Python's standard http.server + HttpOnly cookies backed directly by _vault_core.

Run:
    python web_portal.py --port 8765
"""

from __future__ import annotations

import argparse
import datetime
import html
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlencode, urlparse

from _vault_core import VaultAccessError, load_or_init_secrets, unlock_vault
from _vault_core._auth_gate import SessionContext
from _vault_core._ledger_chain import DAYS_OF_WEEK
from seed_school_data import ensure_prototype_school_seeded


class PortalState:
    def __init__(self) -> None:
        self.secrets_cfg = load_or_init_secrets()
        self.vault = unlock_vault()
        self.creator_id = self.vault.auth.mint_unique_teacher_id(year=2026, sequence_no=0)
        self.principal_id = self.vault.auth.mint_unique_teacher_id(year=2026, sequence_no=900)

        self.vault.auth.bootstrap_system_account(
            self.creator_id,
            "System Maintainer (Creator)",
            self.secrets_cfg["SCHOOL_CREATOR_INITIAL_PASSWORD"],
            role="CREATOR",
        )
        self.vault.auth.bootstrap_system_account(
            self.principal_id,
            "School Principal (Admin)",
            self.secrets_cfg["SCHOOL_PRINCIPAL_INITIAL_PASSWORD"],
            role="ADMIN",
        )
        boot_session = self.vault.auth.login(
            self.principal_id, self.secrets_cfg["SCHOOL_PRINCIPAL_INITIAL_PASSWORD"]
        )
        ensure_prototype_school_seeded(
            vault=self.vault,
            admin_session=boot_session,
            registration_secret=self.secrets_cfg["SCHOOL_REGISTRATION_SECRET"],
            year=2026,
        )
        self.sample_teacher_id = self.vault.auth.mint_unique_teacher_id(year=2026, sequence_no=25)
        self.vault.auth.logout(boot_session)


def _day_from_iso(date_str: str) -> str:
    try:
        dt = datetime.date.fromisoformat(date_str)
        return DAYS_OF_WEEK[min(dt.weekday(), 5)]
    except ValueError:
        return "Fri"


def make_handler(state: PortalState) -> type[BaseHTTPRequestHandler]:
    class RoutinePortalHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: object) -> None:
            return  # Keep console clean

        def _current_session(self) -> SessionContext | None:
            raw_cookie = self.headers.get("Cookie", "")
            jar = cookies.SimpleCookie()
            jar.load(raw_cookie)
            morsel = jar.get("vault_session")
            token = morsel.value if morsel else None
            return state.vault.auth.get_session_by_token(token)

        def _redirect(self, location: str, set_cookie: str | None = None) -> None:
            self.send_response(303)
            self.send_header("Location", location)
            if set_cookie is not None:
                self.send_header("Set-Cookie", set_cookie)
            self.end_headers()

        def _send_html(self, body: str, status: int = 200) -> None:
            encoded = body.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        def _read_form(self) -> dict[str, list[str]]:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length).decode("utf-8") if length > 0 else ""
            return parse_qs(raw, keep_blank_values=True)

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            params = parse_qs(parsed.query)
            msg = params.get("msg", [""])[0]
            err = params.get("err", [""])[0]
            date_str = params.get("date", ["2026-11-27"])[0]

            if parsed.path == "/login":
                self._send_html(self._render_login(err=err, msg=msg))
                return

            session = self._current_session()
            if session is None:
                self._redirect("/login?err=Authentication+required+to+read+school+routines.")
                return

            if parsed.path == "/board":
                board_html = state.vault.visualizer.render_html_board(session, date_str)
                self._send_html(board_html)
                return

            if parsed.path == "/":
                self._send_html(
                    self._render_dashboard(session=session, date_str=date_str, msg=msg, err=err)
                )
                return

            self._send_html("<h1>404 Not Found</h1>", status=404)

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            form = self._read_form()

            if parsed.path == "/login":
                uid = form.get("actor_id", [""])[0].strip()
                pw = form.get("password", [""])[0]
                try:
                    sess = state.vault.auth.login(uid, pw)
                    cookie_hdr = (
                        f"vault_session={sess.session_token}; Path=/; HttpOnly; SameSite=Lax"
                    )
                    self._redirect("/?msg=Signed+in+successfully.", set_cookie=cookie_hdr)
                except Exception as exc:
                    q = urlencode({"err": str(exc)})
                    self._redirect(f"/login?{q}")
                return

            if parsed.path == "/logout":
                sess = self._current_session()
                if sess:
                    state.vault.auth.logout(sess)
                self._redirect(
                    "/login?msg=Signed+out.",
                    set_cookie="vault_session=; Path=/; Max-Age=0; HttpOnly",
                )
                return

            session = self._current_session()
            if session is None:
                self._redirect("/login?err=Session+expired.")
                return

            date_str = form.get("date_str", ["2026-11-27"])[0].strip()
            day_of_week = _day_from_iso(date_str)

            try:
                if parsed.path == "/run-ga":
                    absent_ids = form.get("absent_ids", [])
                    partial_raw = form.get("partial_spec", [""])[0].strip()
                    partial_map: dict[str, list[int]] = {}
                    if partial_raw and ":" in partial_raw:
                        ptid, pcsv = partial_raw.split(":", 1)
                        partial_map[ptid.strip()] = [
                            int(x.strip()) for x in pcsv.split(",") if x.strip().isdigit()
                        ]
                    res = state.vault.solver.optimize_daily_substitutions(
                        session=session,
                        date_str=date_str,
                        day_of_week=day_of_week,
                        absent_teacher_ids=absent_ids,
                        partial_absences=partial_map or None,
                    )
                    q = urlencode(
                        {
                            "date": date_str,
                            "msg": f"Genetic Algorithm resolved {len(res)} substitution slots on {date_str} ({day_of_week}).",
                        }
                    )
                    self._redirect(f"/?{q}")
                    return

                if parsed.path == "/declare-syllabus":
                    tid = form.get("teacher_id", [session.actor_id])[0].strip()
                    cls = form.get("class_section", [""])[0].strip()
                    subj = form.get("subject", [""])[0].strip()
                    pct = int(form.get("syllabus_percent", ["0"])[0])
                    auth_flag = form.get("authorize_reallocation", ["0"])[0] == "1"
                    rem = int(form.get("remaining_periods", ["6"])[0])
                    state.vault.ledger.declare_syllabus_status(
                        session=session,
                        teacher_id=tid,
                        class_section=cls,
                        subject=subj,
                        syllabus_percent=pct,
                        authorize_reallocation=auth_flag,
                        remaining_sessional_periods=rem,
                    )
                    q = urlencode(
                        {
                            "date": date_str,
                            "msg": f"Updated syllabus status for {cls} ({subj}) -> {pct}%.",
                        }
                    )
                    self._redirect(f"/?{q}")
                    return

                if parsed.path == "/transfer-syllabus":
                    rec = state.vault.solver.execute_syllabus_period_transfer(
                        session=session,
                        date_str=date_str,
                        day_of_week=day_of_week,
                        period_no=int(form["period_no"][0]),
                        class_section=form["class_section"][0],
                        donor_teacher_id=form["donor_teacher_id"][0],
                        donor_subject=form["donor_subject"][0],
                        recipient_teacher_id=form["recipient_teacher_id"][0],
                        recipient_subject=form["recipient_subject"][0],
                    )
                    q = urlencode(
                        {
                            "date": date_str,
                            "msg": (
                                f"Transferred {rec['class_section']} P{rec['period_no']} "
                                f"from {rec['donor_subject']} to {rec['recipient_subject']} catch-up."
                            ),
                        }
                    )
                    self._redirect(f"/?{q}")
                    return

                if parsed.path == "/rollback":
                    rtid = form.get("returning_teacher_id", [""])[0].strip()
                    before_p = int(form.get("arrived_before_period", ["4"])[0])
                    rb = state.vault.solver.rollback_late_arrival(
                        session=session,
                        date_str=date_str,
                        returning_teacher_id=rtid,
                        arrived_before_period=before_p,
                    )
                    q = urlencode(
                        {
                            "date": date_str,
                            "msg": f"Restored periods {rb['restored_periods']} to {rtid}.",
                        }
                    )
                    self._redirect(f"/?{q}")
                    return

                self._send_html("<h1>404 Action Not Found</h1>", status=404)
            except (VaultAccessError, ValueError, KeyError) as exc:
                q = urlencode({"date": date_str, "err": str(exc)})
                self._redirect(f"/?{q}")

        def _render_login(self, err: str = "", msg: str = "") -> str:
            alert = ""
            if err:
                alert = f'<div style="background:#fee2e2;color:#991b1b;padding:10px 14px;border-radius:8px;margin-bottom:14px;">{html.escape(err)}</div>'
            elif msg:
                alert = f'<div style="background:#dcfce7;color:#166534;padding:10px 14px;border-radius:8px;margin-bottom:14px;">{html.escape(msg)}</div>'

            return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="UTF-8"><title>School Vault Sign-In</title>
<style>
  body {{ font-family: system-ui, sans-serif; background: #0f172a; color: #0f172a; display:flex; justify-content:center; align-items:center; min-height:100vh; margin:0; }}
  .box {{ background:#fff; width:100%; max-width:460px; padding:28px; border-radius:12px; box-shadow:0 20px 40px rgba(0,0,0,.35); }}
  h1 {{ margin:0 0 6px; font-size:21px; }}
  label {{ display:block; font-size:13px; font-weight:600; margin-top:12px; }}
  input {{ width:100%; padding:9px 11px; margin-top:5px; border:1px solid #cbd5e1; border-radius:6px; box-sizing:border-box; }}
  button {{ width:100%; margin-top:18px; padding:11px; background:#2563eb; color:#fff; border:none; border-radius:6px; font-weight:700; cursor:pointer; }}
  details {{ margin-top:18px; font-size:12px; background:#f8fafc; padding:10px 12px; border-radius:8px; border:1px solid #e2e8f0; }}
  code {{ background:#e2e8f0; padding:1px 5px; border-radius:4px; }}
</style></head><body>
<div class="box">
  <h1>School Routine &amp; Substitution Vault</h1>
  <p style="margin:0 0 16px;color:#64748b;font-size:13px;">Authorization is required to read routines or run substitutions.</p>
  {alert}
  <form method="POST" action="/login">
    <label>Verified Unique ID</label>
    <input name="actor_id" placeholder="TCH-2026-900-XXXX" required>
    <label>Password</label>
    <input type="password" name="password" required>
    <button type="submit">Authenticate &amp; Unlock Routine Session</button>
  </form>
  <details>
    <summary style="cursor:pointer;font-weight:600;">Local Prototype Demo Credentials</summary>
    <p style="margin:8px 0 4px;"><strong>Principal (ADMIN - Read/Write):</strong><br>
       ID: <code>{html.escape(state.principal_id)}</code><br>
       Pass: <code>{html.escape(state.secrets_cfg['SCHOOL_PRINCIPAL_INITIAL_PASSWORD'])}</code></p>
    <p style="margin:8px 0 0;"><strong>Sample Teacher (TEACHER - Scoped Read + Own Syllabus):</strong><br>
       ID: <code>{html.escape(state.sample_teacher_id)}</code><br>
       Pass: <code>TeacherPass#2026</code></p>
  </details>
</div></body></html>"""

        def _render_dashboard(
            self, session: SessionContext, date_str: str, msg: str = "", err: str = ""
        ) -> str:
            day_of_week = _day_from_iso(date_str)
            banner = ""
            if err:
                banner = f'<div class="err">{html.escape(err)}</div>'
            elif msg:
                banner = f'<div class="ok">{html.escape(msg)}</div>'

            subs = state.vault.ledger.get_substitutions_for_date(session, date_str)
            subs_rows = "".join(
                f"<tr><td>P{int(s['period_no'])}</td><td><strong>{html.escape(s['class_section'])}</strong></td>"
                f"<td>{html.escape(s['subject'])}</td><td><code>{html.escape(s['absent_teacher_id'])}</code></td>"
                f"<td><strong>{html.escape(s['assigned_teacher_name'])}</strong> <code>{html.escape(s['assigned_teacher_id'])}</code></td>"
                f"<td>{html.escape(s['priority_label'])}</td></tr>"
                for s in subs
            ) or '<tr><td colspan="6" style="text-align:center;color:#64748b;">No substitutions recorded for this date yet.</td></tr>'

            if session.role in ("ADMIN", "CREATOR"):
                teachers = state.vault.auth.list_teachers(session)
                audit = state.vault.ledger.verify_audit_integrity(session)
                recs = state.vault.solver.find_recommended_syllabus_transfers(
                    session, date_str, day_of_week
                )

                t_checkboxes = "".join(
                    f'<label class="chk"><input type="checkbox" name="absent_ids" value="{html.escape(t["teacher_id"])}"> '
                    f'<code>{html.escape(t["teacher_id"])}</code> {html.escape(t["full_name"])} '
                    f'<small>({html.escape(t["grade_tier"])} &bull; {html.escape(", ".join(t["subjects"]))})</small></label>'
                    for t in teachers
                )

                rec_rows = "".join(
                    f"<tr><td>P{r['period_no']}</td><td>{html.escape(r['class_section'])}</td>"
                    f"<td>{html.escape(r['donor_subject'])} (<code>{html.escape(r['donor_teacher_id'])}</code>, {r['donor_remaining_periods']} left)</td>"
                    f"<td>{html.escape(r['recipient_subject'])} ({r['recipient_syllabus_percent']}%) &rarr; <code>{html.escape(r['recipient_teacher_id'])}</code></td>"
                    f"<td><form method='POST' action='/transfer-syllabus' style='margin:0;'>"
                    f"<input type='hidden' name='date_str' value='{html.escape(date_str)}'>"
                    f"<input type='hidden' name='period_no' value='{r['period_no']}'>"
                    f"<input type='hidden' name='class_section' value='{html.escape(r['class_section'])}'>"
                    f"<input type='hidden' name='donor_teacher_id' value='{html.escape(r['donor_teacher_id'])}'>"
                    f"<input type='hidden' name='donor_subject' value='{html.escape(r['donor_subject'])}'>"
                    f"<input type='hidden' name='recipient_teacher_id' value='{html.escape(r['recipient_teacher_id'])}'>"
                    f"<input type='hidden' name='recipient_subject' value='{html.escape(r['recipient_subject'])}'>"
                    f"<button class='sm-btn' type='submit'>Approve Transfer</button></form></td></tr>"
                    for r in recs[:8]
                ) or '<tr><td colspan="5" style="color:#64748b;text-align:center;">No matching free catch-up transfers on this day.</td></tr>'

                role_body = f"""
                <div class="card">
                  <div style="display:flex;justify-content:space-between;align-items:center;">
                    <h2 style="margin:0;">1. Morning Absentee Genetic Optimizer ({html.escape(date_str)} &bull; {day_of_week})</h2>
                    <span style="font-size:12px;font-weight:700;color:{'#166534' if audit['valid'] else '#991b1b'};">
                      Audit Chain: {'VERIFIED' if audit['valid'] else 'TAMPER ALERT'} ({audit['total_entries']} records)
                    </span>
                  </div>
                  <form method="POST" action="/run-ga">
                    <div style="margin:12px 0;display:flex;gap:16px;flex-wrap:wrap;align-items:center;">
                      <label><strong>Target Date:</strong> <input type="date" name="date_str" value="{html.escape(date_str)}"></label>
                      <label><strong>Optional Partial Leave (ID:P1,P2):</strong> <input type="text" name="partial_spec" placeholder="e.g. {html.escape(teachers[0]['teacher_id'])}:1,2,3" style="width:270px;"></label>
                      <button type="submit" class="pri-btn">Run Genetic Substitution Optimizer</button>
                    </div>
                    <div class="chk-grid">{t_checkboxes}</div>
                  </form>
                </div>

                <div class="card">
                  <h2 style="margin-top:0;">2. Recommended Syllabus-Completion Period Transfers</h2>
                  <table>
                    <thead><tr><th>Period</th><th>Class</th><th>100% Donor (Authorized)</th><th>Catch-Up Recipient</th><th>Action</th></tr></thead>
                    <tbody>{rec_rows}</tbody>
                  </table>
                </div>

                <div class="card">
                  <h2 style="margin-top:0;">3. Late-Arrival Afternoon Rollback</h2>
                  <form method="POST" action="/rollback" style="display:flex;gap:12px;flex-wrap:wrap;align-items:center;">
                    <input type="hidden" name="date_str" value="{html.escape(date_str)}">
                    <label>Returning Teacher ID: <input type="text" name="returning_teacher_id" placeholder="TCH-2026-006-XXXX" required></label>
                    <label>Arrived Before Period (1..8): <input type="number" name="arrived_before_period" min="1" max="8" value="4" style="width:70px;"></label>
                    <button type="submit" class="sm-btn">Restore Afternoon Periods</button>
                  </form>
                </div>
                """
            else:
                # Scoped TEACHER Self-Service Portal
                daily = state.vault.ledger.get_teacher_daily_routine(
                    session, session.actor_id, day_of_week, date_str=date_str
                )
                own_ledger = state.vault.ledger.get_syllabus_accounting_report(
                    session, teacher_id=session.actor_id
                )
                d_rows = "".join(
                    f"<tr><td><strong>P{d['period_no']}</strong></td><td>{html.escape(d['status'])}</td>"
                    f"<td>{html.escape(d['class_section'])}</td><td>{html.escape(d['subject'])}</td>"
                    f"<td>{html.escape(d['room_resource'])}</td><td>{html.escape(d['note'])}</td></tr>"
                    for d in daily
                )
                s_forms = "".join(
                    f"<tr><td><strong>{html.escape(s['class_section'])}</strong></td>"
                    f"<td>{html.escape(s['subject'])}</td>"
                    f"<td>{s['donated_periods']} donated / {s['received_periods']} received</td>"
                    f"<td><form method='POST' action='/declare-syllabus' style='display:flex;gap:8px;align-items:center;margin:0;'>"
                    f"<input type='hidden' name='date_str' value='{html.escape(date_str)}'>"
                    f"<input type='hidden' name='teacher_id' value='{html.escape(session.actor_id)}'>"
                    f"<input type='hidden' name='class_section' value='{html.escape(s['class_section'])}'>"
                    f"<input type='hidden' name='subject' value='{html.escape(s['subject'])}'>"
                    f"<input type='number' name='syllabus_percent' min='0' max='100' value='{int(s['syllabus_percent'])}' style='width:65px;'>%"
                    f"<input type='number' name='remaining_periods' min='0' max='48' value='{int(s['remaining_sessional_periods'])}' style='width:60px;' title='Remaining periods'>"
                    f"<label style='font-size:12px;'><input type='checkbox' name='authorize_reallocation' value='1' {'checked' if s['authorized_reallocation'] else ''}> Authorize Pool</label>"
                    f"<button class='sm-btn' type='submit'>Save</button></form></td></tr>"
                    for s in own_ledger
                )
                role_body = f"""
                <div class="card">
                  <h2 style="margin-top:0;">My 8-Period Daily Routine ({html.escape(date_str)} &bull; {day_of_week})</h2>
                  <table><thead><tr><th>Period</th><th>Status</th><th>Class</th><th>Subject</th><th>Room</th><th>Notes</th></tr></thead>
                  <tbody>{d_rows}</tbody></table>
                </div>
                <div class="card">
                  <h2 style="margin-top:0;">Self-Service Syllabus Completion &amp; Period Reallocation Authorization</h2>
                  <table><thead><tr><th>Class</th><th>Subject</th><th>Ledger History</th><th>Update % / Remaining / Authorize</th></tr></thead>
                  <tbody>{s_forms}</tbody></table>
                </div>
                """

            return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="UTF-8"><title>School Routine Portal</title>
<style>
  body {{ font-family: system-ui, sans-serif; margin:0; background:#f8fafc; color:#0f172a; }}
  nav {{ background:#0f172a; color:#fff; padding:14px 24px; display:flex; justify-content:space-between; align-items:center; }}
  nav a {{ color:#93c5fd; font-weight:600; text-decoration:none; margin-right:16px; }}
  .wrap {{ max-width:1360px; margin:20px auto; padding:0 20px 40px; }}
  .card {{ background:#fff; border:1px solid #cbd5e1; border-radius:10px; padding:18px; margin-bottom:18px; }}
  .chk-grid {{ display:grid; grid-template-columns: repeat(auto-fill, minmax(310px, 1fr)); gap:6px; max-height:260px; overflow-y:auto; border:1px solid #e2e8f0; padding:10px; border-radius:8px; background:#f8fafc; }}
  .chk {{ font-size:12.5px; display:block; padding:4px; }}
  table {{ width:100%; border-collapse:collapse; font-size:13px; }}
  th, td {{ border:1px solid #e2e8f0; padding:8px; text-align:left; }}
  th {{ background:#1e293b; color:#fff; }}
  .pri-btn {{ background:#2563eb; color:#fff; border:none; padding:9px 16px; border-radius:6px; font-weight:700; cursor:pointer; }}
  .sm-btn {{ background:#0f172a; color:#fff; border:none; padding:6px 12px; border-radius:6px; font-size:12px; font-weight:600; cursor:pointer; }}
  .ok {{ background:#dcfce7; color:#166534; padding:12px; border-radius:8px; margin-bottom:14px; font-weight:600; }}
  .err {{ background:#fee2e2; color:#991b1b; padding:12px; border-radius:8px; margin-bottom:14px; font-weight:600; }}
  code {{ background:#e2e8f0; padding:1px 5px; border-radius:4px; font-size:11.5px; }}
</style></head><body>
<nav>
  <div>
    <strong>School Routine &amp; Substitution Portal</strong> &nbsp;|&nbsp;
    <a href="/board?date={html.escape(date_str)}" target="_blank">Open Full Color-Coded Mon&ndash;Sat Board &nearr;</a>
  </div>
  <div style="display:flex;align-items:center;gap:12px;font-size:13px;">
    <span>{html.escape(session.full_name)} (<code>{html.escape(session.actor_id)}</code> &bull; {html.escape(session.role)})</span>
    <form method="POST" action="/logout" style="margin:0;"><button class="sm-btn" style="background:#dc2626;" type="submit">Sign Out</button></form>
  </div>
</nav>
<div class="wrap">
  {banner}
  {role_body}
  <div class="card">
    <h2 style="margin-top:0;">Active Substitutions &amp; Transfers ({html.escape(date_str)})</h2>
    <table>
      <thead><tr><th>Period</th><th>Class</th><th>Subject</th><th>Original ID</th><th>Assigned Substitute</th><th>Basis</th></tr></thead>
      <tbody>{subs_rows}</tbody>
    </table>
  </div>
</div></body></html>"""

    return RoutinePortalHandler


def run_server(host: str = "127.0.0.1", port: int = 8765) -> None:
    state = PortalState()
    server = ThreadingHTTPServer((host, port), make_handler(state))
    print(f"School Routine Web Portal listening at http://{host}:{port}")
    print(f"  Principal Admin ID : {state.principal_id}")
    print(f"  Sample Teacher ID  : {state.sample_teacher_id}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down portal...")
    finally:
        server.server_close()
        state.vault.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Start local School Routine Web Portal")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    cli_args = parser.parse_args()
    run_server(host=cli_args.host, port=cli_args.port)

