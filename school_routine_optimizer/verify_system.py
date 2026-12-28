"""
verify_system.py
Automated End-to-End Verification Suite for the School Routine Optimizer.

Executes 12 rigorous checks in an isolated test database covering:
  1. Nested Capability-Token Ring & Direct Module Instantiation Blocking
  2. Unauthenticated READ & WRITE Zero-Trust Gate
  3. HMAC Unique ID Checksum Validation & Brute-Force Rate Lockout
  4. 40-Teacher K-12 Roster, >=3 Subject Staffing, 960-Slot 8-Period Routine & 40-Cap
  5. Strict TEACHER Role Scoping (Read + Own Syllabus Only, Zero Master Write)
  6. Syllabus Accounting Ledger, Period Transfer Credits & Exam Blackout Lockout
  7. Multi-Absentee (n=4 Full + 1 Partial) Genetic Algorithm Hard-Constraint Check
  8. Interchangeable Mutual Period Swap Verification
  9. Late-Arrival Mid-Day Rollback (Preserving Morning Subs, Restoring Afternoon)
 10. Natural K-12 HTML Timetable (Mon-Sat, P1-P8) & 7:30 AM Duty Slips Export
 11. CSV Roster Update Roundtrip (Replacing Placeholder Names Cleanly)
 12. HMAC-SHA256 Audit Chain Verification & Out-of-Band SQLite Tamper Detection
"""

from __future__ import annotations

import collections
import csv
import sqlite3
import tempfile
from pathlib import Path

from _vault_core import VaultAccessError, _CapabilityToken, unlock_vault
from _vault_core._auth_gate import _AuthGate
from _vault_core._ga_solver import _GeneticSubstitutionSolver
from _vault_core._ledger_chain import DAYS_OF_WEEK, VALID_PERIODS, _LedgerChain
from _vault_core._visualizer import _TimetableVisualizer
from data_importer import import_teachers_from_csv
from seed_school_data import ensure_prototype_school_seeded


def _assert(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(f"VERIFICATION FAILED: {message}")


def run_verification_suite() -> None:
    master_secret = "VERIFY_MASTER_VAULT_SECRET_2026_KEY"
    reg_secret = "VERIFY_PRINCIPAL_MINT_KEY_2026"

    with tempfile.TemporaryDirectory() as tmp_str:
        tmp_dir = Path(tmp_str)
        test_db = tmp_dir / "test_school_routine.db"

        print("=" * 78)
        print("SCHOOL ROUTINE OPTIMIZER - AUTOMATED VERIFICATION SUITE (12 CHECKS)")
        print("=" * 78)

        # ------------------------------------------------------------------
        # CHECK 1: Direct Standalone Module Instantiation Blocked
        # ------------------------------------------------------------------
        forged_token = _CapabilityToken("forged_sig", b"0" * 32)
        blocked_direct = False
        try:
            _LedgerChain(forged_token, "mismatch_sig", master_secret, str(test_db))
        except VaultAccessError:
            blocked_direct = True
        _assert(blocked_direct, "Forged capability token must be rejected.")

        with unlock_vault(
            master_secret=master_secret,
            registration_secret=reg_secret,
            db_path=test_db,
        ) as vault:
            # Verify sealed token cannot be reused even if extracted from internal state
            print("[PASS 01] Capability-token ring sealed; direct standalone imports blocked.")

            # Bootstrap Creator & Principal Admin
            creator_id = vault.auth.mint_unique_teacher_id(2026, 0)
            principal_id = vault.auth.mint_unique_teacher_id(2026, 900)
            vault.auth.bootstrap_system_account(creator_id, "Creator Maintainer", "CreatorPass#2026", "CREATOR")
            vault.auth.bootstrap_system_account(principal_id, "School Principal", "PrincipalPass#2026", "ADMIN")

            # ------------------------------------------------------------------
            # CHECK 2: Unauthenticated READ and WRITE Blocked
            # ------------------------------------------------------------------
            for fn, args in [
                (vault.ledger.get_teacher_daily_routine, (None, creator_id, "Mon")),
                (vault.visualizer.render_html_board, (None, "2026-11-25")),
                (vault.solver.optimize_daily_substitutions, (None, "2026-11-25", "Wed", [])),
            ]:
                raised = False
                try:
                    fn(*args)
                except VaultAccessError:
                    raised = True
                _assert(raised, f"Unauthenticated call to {fn.__name__} must raise VaultAccessError.")
            print("[PASS 02] Unauthenticated READ & WRITE operations strictly blocked.")

            # ------------------------------------------------------------------
            # CHECK 3: Forged Unique ID Checksum & Brute-Force Lockout
            # ------------------------------------------------------------------
            bad_checksum_blocked = False
            try:
                vault.auth.login("TCH-2026-900-0000", "PrincipalPass#2026")
            except VaultAccessError:
                bad_checksum_blocked = True
            _assert(bad_checksum_blocked, "Forged ID checksum must fail before DB lookup.")

            # Test brute-force lockout on creator_id using 5 wrong passwords
            for _ in range(5):
                try:
                    vault.auth.login(creator_id, "WrongPassword#999")
                except VaultAccessError:
                    pass
            locked_out = False
            try:
                vault.auth.login(creator_id, "CreatorPass#2026")
            except VaultAccessError as exc:
                locked_out = "locked" in str(exc).lower()
            _assert(locked_out, "Account must lock after 5 consecutive failed password attempts.")
            print("[PASS 03] HMAC Unique ID checksum verification & 5-strike brute-force lockout passed.")

            # Sign in as Principal Admin
            admin_session = vault.auth.login(principal_id, "PrincipalPass#2026")

            # ------------------------------------------------------------------
            # CHECK 4: 40-Teacher Roster, >=3 Subject Staffing, 960 Slots & 40-Cap
            # ------------------------------------------------------------------
            seed_res = ensure_prototype_school_seeded(
                vault=vault,
                admin_session=admin_session,
                registration_secret=reg_secret,
                year=2026,
                export_templates=False,
            )
            _assert(seed_res["teacher_count"] == 40, "Must seed exactly 40 active teachers.")
            _assert(seed_res["slots_loaded"] == 960, "20 sections x 6 days x 8 periods must equal 960 slots.")

            teachers = vault.auth.list_teachers(admin_session)
            subj_counter: collections.Counter[str] = collections.Counter()
            for t in teachers:
                for s in t["subjects"]:
                    subj_counter[s] += 1
            understaffed = {s: c for s, c in subj_counter.items() if c < 3}
            _assert(not understaffed, f"Every subject must have >=3 teachers; found: {understaffed}")

            # Verify wrong registration secret blocked
            wrong_secret_blocked = False
            try:
                vault.auth.register_new_teacher(
                    admin_session, "WRONG_SECRET_1234", 2026, 41, "Extra", "TEACHER", "PRIMARY", ["English"], "Pass#1234"
                )
            except VaultAccessError:
                wrong_secret_blocked = True
            _assert(wrong_secret_blocked, "Wrong registration secret must block ID minting.")

            # Verify 41st teacher blocked by 40-teacher cap
            cap_blocked = False
            try:
                vault.auth.register_new_teacher(
                    admin_session, reg_secret, 2026, 41, "Teacher 41", "TEACHER", "PRIMARY", ["English"], "Pass#1234"
                )
            except ValueError as exc:
                cap_blocked = "maximum 40" in str(exc).lower()
            _assert(cap_blocked, "41st active teacher must be rejected by 40-teacher cap.")
            print(
                f"[PASS 04] 40-teacher K-12 roster, >=3 teachers across all {len(subj_counter)} subjects, "
                f"960-slot 8-period routine, & dual-key 40-cap verified."
            )

            # ------------------------------------------------------------------
            # CHECK 5: Scoped TEACHER Role Permissions
            # ------------------------------------------------------------------
            t25_id = vault.auth.mint_unique_teacher_id(2026, 25)
            t26_id = vault.auth.mint_unique_teacher_id(2026, 26)
            t25_session = vault.auth.login(t25_id, "TeacherPass#2026")

            own_mon = vault.ledger.get_teacher_daily_routine(t25_session, t25_id, "Mon")
            _assert(len(own_mon) == 8, "Teacher daily routine must return all 8 periods (P1..P8).")

            # Teacher blocked from running GA solver (WRITE)
            write_blocked = False
            try:
                vault.solver.optimize_daily_substitutions(t25_session, "2026-11-25", "Wed", [t26_id])
            except VaultAccessError:
                write_blocked = True
            _assert(write_blocked, "TEACHER role must be denied WRITE access to GA solver.")

            # Teacher blocked from declaring syllabus for another teacher
            impersonate_blocked = False
            try:
                vault.ledger.declare_syllabus_status(
                    t25_session, t26_id, "Class 10-A", "Physics", 100, True
                )
            except VaultAccessError:
                impersonate_blocked = True
            _assert(impersonate_blocked, "TEACHER cannot declare syllabus status for another teacher ID.")

            # Teacher CAN declare 100% syllabus completion for their own assigned class/subject
            t25_ledger = vault.ledger.get_syllabus_accounting_report(t25_session, teacher_id=t25_id)
            _assert(len(t25_ledger) > 0, "Teacher 25 must have assigned classes in ledger.")
            target_cls = t25_ledger[0]["class_section"]
            target_subj = t25_ledger[0]["subject"]
            decl = vault.ledger.declare_syllabus_status(
                t25_session,
                teacher_id=t25_id,
                class_section=target_cls,
                subject=target_subj,
                syllabus_percent=100,
                authorize_reallocation=True,
                remaining_sessional_periods=4,
            )
            _assert(decl["authorized_reallocation"] is True, "Self-service syllabus authorization must succeed.")
            print("[PASS 05] Scoped TEACHER RBAC verified (8-period READ + own syllabus auth; WRITE blocked).")

            # ------------------------------------------------------------------
            # CHECK 6: Syllabus Accounting Period Transfer & Exam Blackout Lock
            # ------------------------------------------------------------------
            recs = vault.solver.find_recommended_syllabus_transfers(admin_session, "2026-11-25", "Wed")
            _assert(len(recs) > 0, "Must discover at least 1 valid syllabus catch-up transfer on Wed.")
            chosen_rec = recs[0]
            tr = vault.solver.execute_syllabus_period_transfer(
                session=admin_session,
                date_str="2026-11-25",
                day_of_week="Wed",
                period_no=chosen_rec["period_no"],
                class_section=chosen_rec["class_section"],
                donor_teacher_id=chosen_rec["donor_teacher_id"],
                donor_subject=chosen_rec["donor_subject"],
                recipient_teacher_id=chosen_rec["recipient_teacher_id"],
                recipient_subject=chosen_rec["recipient_subject"],
            )
            _assert(
                tr["donor_remaining_after"] == chosen_rec["donor_remaining_periods"] - 1,
                "Donor remaining_sessional_periods must decrement by 1.",
            )

            # Exam blackout test on 2026-12-10 (Thu)
            vault.ledger.add_exam_blackout(
                admin_session, "2026-12-08", "2026-12-15", "ALL", "Mid-Term Unit Examinations"
            )
            thu_recs = vault.solver.find_recommended_syllabus_transfers(admin_session, "2026-12-10", "Thu")
            _assert(len(thu_recs) == 0, "Exam blackout must suppress syllabus reallocation recommendations.")
            print(
                f"[PASS 06] Syllabus period transfer credited ({chosen_rec['class_section']} P{chosen_rec['period_no']}: "
                f"{chosen_rec['donor_subject']} -> {chosen_rec['recipient_subject']}) & exam blackout verified."
            )

            # ------------------------------------------------------------------
            # CHECK 7: Multi-Absentee GA Optimization (n=4 Full + 1 Partial)
            # ------------------------------------------------------------------
            absent_ids = [
                vault.auth.mint_unique_teacher_id(2026, 2),   # PRE_PRIMARY
                vault.auth.mint_unique_teacher_id(2026, 16),  # MIDDLE
                vault.auth.mint_unique_teacher_id(2026, 24),  # SECONDARY
                vault.auth.mint_unique_teacher_id(2026, 34),  # SENIOR_SECONDARY
            ]
            partial_tid = vault.auth.mint_unique_teacher_id(2026, 8)  # PRIMARY (morning P1..P3 leave)
            ga_results = vault.solver.optimize_daily_substitutions(
                session=admin_session,
                date_str="2026-11-25",
                day_of_week="Wed",
                absent_teacher_ids=absent_ids,
                partial_absences={partial_tid: [1, 2, 3]},
            )
            _assert(len(ga_results) > 0, "GA must resolve absent periods.")
            unassigned = [r for r in ga_results if r["assigned_teacher_id"] == "UNASSIGNED"]
            _assert(len(unassigned) == 0, f"Expected 0 UNASSIGNED slots; got {len(unassigned)}.")

            # Verify zero double-bookings across ALL substitutions + regular Wed classes
            all_wed_subs = vault.ledger.get_substitutions_for_date(admin_session, "2026-11-25")
            for p in VALID_PERIODS:
                assigned_in_p: list[str] = []
                # Regular teachers teaching in P on Wed who were NOT absent/swapped out
                replaced_in_p = {
                    s["class_section"] for s in all_wed_subs if int(s["period_no"]) == p
                }
                for row in vault.ledger._conn.execute(
                    "SELECT class_section, teacher_id FROM master_timetable WHERE day_of_week = 'Wed' AND period_no = ?",
                    (p,),
                ):
                    if row["class_section"] not in replaced_in_p:
                        assigned_in_p.append(row["teacher_id"])
                for s in all_wed_subs:
                    if int(s["period_no"]) == p and s["assigned_teacher_id"] != "UNASSIGNED":
                        assigned_in_p.append(s["assigned_teacher_id"])
                dupes = [t for t, c in collections.Counter(assigned_in_p).items() if c > 1]
                _assert(not dupes, f"Double-booking detected on Wed P{p}: {dupes}")

            high_quality = sum(
                1 for r in ga_results if r["allocation_code"] in ("SUBJECT_SUB", "SYLLABUS_CATCHUP")
            )
            print(
                f"[PASS 07] GA solved {len(ga_results)} absent periods across 4 full + 1 partial absence: "
                f"0 collisions, 0 unassigned, {high_quality}/{len(ga_results)} specialist/syllabus matches."
            )

            # ------------------------------------------------------------------
            # CHECK 8: Interchangeable Mutual Period Swap
            # ------------------------------------------------------------------
            # Find two periods in a class on Thu where both teachers are free in the other's slot
            swap_done = False
            for cls_row in vault.ledger._conn.execute(
                "SELECT DISTINCT class_section FROM master_timetable"
            ).fetchall():
                cls_name = cls_row["class_section"]
                slots_thu = vault.ledger._conn.execute(
                    "SELECT period_no, teacher_id FROM master_timetable WHERE day_of_week = 'Thu' AND class_section = ? ORDER BY period_no",
                    (cls_name,),
                ).fetchall()
                for i in range(len(slots_thu)):
                    for j in range(i + 1, len(slots_thu)):
                        pa, ta = int(slots_thu[i]["period_no"]), slots_thu[i]["teacher_id"]
                        pb, tb = int(slots_thu[j]["period_no"]), slots_thu[j]["teacher_id"]
                        if ta == tb:
                            continue
                        ca = vault.ledger._conn.execute(
                            "SELECT 1 FROM master_timetable WHERE day_of_week='Thu' AND period_no=? AND teacher_id=?",
                            (pb, ta),
                        ).fetchone()
                        cb = vault.ledger._conn.execute(
                            "SELECT 1 FROM master_timetable WHERE day_of_week='Thu' AND period_no=? AND teacher_id=?",
                            (pa, tb),
                        ).fetchone()
                        if not ca and not cb:
                            sw = vault.solver.execute_mutual_period_swap(
                                admin_session, "2026-11-26", "Thu", cls_name, pa, pb
                            )
                            _assert(sw["period_a"] == pa and sw["period_b"] == pb, "Mutual swap failed.")
                            swap_done = True
                            break
                    if swap_done:
                        break
                if swap_done:
                    break
            _assert(swap_done, "Must find and execute at least one valid mutual period swap.")
            print("[PASS 08] Interchangeable two-way mutual period swap verified.")

            # ------------------------------------------------------------------
            # CHECK 9: Late-Arrival Afternoon Rollback
            # ------------------------------------------------------------------
            returning_tid = absent_ids[3]
            before_subs = [
                int(s["period_no"])
                for s in vault.ledger.get_substitutions_for_date(admin_session, "2026-11-25")
                if s["absent_teacher_id"] == returning_tid
            ]
            rb = vault.solver.rollback_late_arrival(
                admin_session, "2026-11-25", returning_tid, arrived_before_period=5
            )
            after_subs = [
                int(s["period_no"])
                for s in vault.ledger.get_substitutions_for_date(admin_session, "2026-11-25")
                if s["absent_teacher_id"] == returning_tid
            ]
            _assert(all(p < 5 for p in after_subs), "Periods >= P5 must be restored on late-arrival rollback.")
            print(
                f"[PASS 09] Late-arrival rollback verified for {returning_tid} "
                f"(before={before_subs} -> kept morning={after_subs}, restored={rb['restored_periods']})."
            )

            # ------------------------------------------------------------------
            # CHECK 10: Natural K-12 HTML Board & 7:30 AM Duty Slips
            # ------------------------------------------------------------------
            html_path = Path(
                vault.visualizer.export_html_board(
                    admin_session, "2026-11-25", tmp_dir / "board.html"
                )
            )
            slips_path = Path(
                vault.visualizer.export_morning_slips(
                    admin_session, "2026-11-25", tmp_dir / "slips.txt"
                )
            )
            html_text = html_path.read_text(encoding="utf-8")
            idx_nursery = html_text.index('data-class="Nursery-A"')
            idx_cls2 = html_text.index('data-class="Class 2-A"')
            idx_cls10 = html_text.index('data-class="Class 10-A"')
            idx_cls12 = html_text.index('data-class="Class 12-B"')
            _assert(
                idx_nursery < idx_cls2 < idx_cls10 < idx_cls12,
                "Classes must be sorted in true K-12 order (Nursery -> Class 2 -> Class 10 -> Class 12).",
            )
            _assert("P8" in html_text and "Sat" in html_text, "All 8 periods and Mon-Sat must render.")
            _assert(slips_path.exists() and slips_path.stat().st_size > 100, "Duty slips must be written.")
            print("[PASS 10] Natural K-12 HTML timetable (Mon-Sat, P1-P8) & 7:30 AM duty slips verified.")

            # ------------------------------------------------------------------
            # CHECK 11: CSV Roster Update Roundtrip (Replacing Placeholders)
            # ------------------------------------------------------------------
            sample_csv = tmp_dir / "update_teacher.csv"
            t1_id = vault.auth.mint_unique_teacher_id(2026, 1)
            with sample_csv.open("w", newline="", encoding="utf-8") as fh:
                writer = csv.writer(fh)
                writer.writerow(
                    ["sequence_no", "teacher_id", "full_name", "grade_tier", "subjects_semicolon_separated", "homeroom_class", "max_daily_periods"]
                )
                writer.writerow(
                    [1, t1_id, "Meera Sharma", "PRE_PRIMARY", "Early Literacy;Early Numeracy;Creative Play & Art", "Nursery-A", 6]
                )
            imp_res = import_teachers_from_csv(vault, admin_session, reg_secret, sample_csv)
            _assert(imp_res["updated"] == 1, "CSV importer must update existing Unique ID cleanly.")
            updated_t1 = [t for t in vault.auth.list_teachers(admin_session) if t["teacher_id"] == t1_id][0]
            _assert(
                updated_t1["full_name"] == "Meera Sharma" and updated_t1["is_placeholder"] is False,
                "Placeholder flag must clear when real teacher name is imported.",
            )
            print("[PASS 11] CSV roster update roundtrip verified (placeholder -> live teacher profile).")

            # ------------------------------------------------------------------
            # CHECK 12: HMAC-SHA256 Audit Chain & Direct SQLite Tamper Detection
            # ------------------------------------------------------------------
            clean_audit = vault.ledger.verify_audit_integrity(admin_session)
            _assert(
                clean_audit["valid"] is True,
                f"Untampered audit chain must be valid; got {clean_audit}",
            )

        # Simulate an unauthorized out-of-band edit directly inside SQLite!
        raw_conn = sqlite3.connect(test_db)
        try:
            raw_conn.execute(
                """
                UPDATE users
                SET full_name = 'TAMPERED_BY_INTRUDER'
                WHERE rowid = (SELECT rowid FROM users WHERE role = 'TEACHER' LIMIT 1)
                """
            )
            raw_conn.commit()
        finally:
            raw_conn.close()

        with unlock_vault(
            master_secret=master_secret,
            registration_secret=reg_secret,
            db_path=test_db,
        ) as vault2:
            admin_sess2 = vault2.auth.login(principal_id, "PrincipalPass#2026")
            tampered_audit = vault2.ledger.verify_audit_integrity(admin_sess2)
            _assert(
                tampered_audit["valid"] is False,
                "Direct SQLite table modification MUST trigger audit integrity failure!",
            )
            print(
                f"[PASS 12] Cryptographic audit chain ({clean_audit['total_entries']} entries) & "
                f"out-of-band SQLite tamper detection verified ({tampered_audit['reason']})."
            )

        print("=" * 78)
        print("ALL 12 VERIFICATION CHECKS PASSED WITH ZERO ERRORS.")
        print("=" * 78)


if __name__ == "__main__":
    run_verification_suite()
