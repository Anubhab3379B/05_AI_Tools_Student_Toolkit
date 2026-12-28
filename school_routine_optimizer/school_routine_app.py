"""
school_routine_app.py
================================================================================
PLAIN-ENGLISH DAILY SCHOOL ROUTINE & SUBSTITUTION WORKFLOW (STEPS 1 TO 6)
================================================================================
School administrators and office clerks can read this file from top to bottom
to see the exact sequence of morning operations:

  STEP 1 -> Unlock the Protected School Vault (loads local .vault_secrets.env)
  STEP 2 -> Sign In as Principal / Administrator (verifies ID checksum & password)
  STEP 3 -> Load the 40-Teacher K-12 Prototype Roster & 8-Period Mon-Sat Routine
  STEP 4 -> Enter Absent Teacher IDs & Run Genetic Substitution Optimizer
  STEP 5 -> Check & Apply Authorized Syllabus-Completion Transfers (Present Staff)
  STEP 6 -> Export Color-Coded HTML Timetable, 7:30 AM Slips & Verify Audit Chain
================================================================================
"""

from __future__ import annotations

import argparse
import datetime
from pathlib import Path

from _vault_core import PROJECT_ROOT, load_or_init_secrets, unlock_vault
from _vault_core._ledger_chain import DAYS_OF_WEEK
from seed_school_data import ensure_prototype_school_seeded

REPORTS_DIR = PROJECT_ROOT / "reports"


def run_daily_school_operations(
    date_str: str = "2026-11-27",
    day_of_week: str | None = None,
    absent_sequence_nos: list[int] | None = None,
    absent_teacher_ids: list[str] | None = None,
    auto_apply_one_syllabus_transfer: bool = True,
) -> dict[str, object]:
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    if day_of_week is None:
        dt = datetime.date.fromisoformat(date_str)
        weekday_idx = dt.weekday()  # 0=Mon .. 5=Sat, 6=Sun
        day_of_week = DAYS_OF_WEEK[min(weekday_idx, 5)]

    # -------------------------------------------------------------------------
    # STEP 1: Unlock the protected school vault using local deployment secrets
    # -------------------------------------------------------------------------
    secrets_cfg = load_or_init_secrets()
    with unlock_vault() as vault:
        # ---------------------------------------------------------------------
        # STEP 2: Bootstrap & sign in as Principal / Routine Administrator
        # ---------------------------------------------------------------------
        creator_id = vault.auth.mint_unique_teacher_id(year=2026, sequence_no=0)
        principal_id = vault.auth.mint_unique_teacher_id(year=2026, sequence_no=900)

        vault.auth.bootstrap_system_account(
            creator_id,
            "System Maintainer (Creator)",
            secrets_cfg["SCHOOL_CREATOR_INITIAL_PASSWORD"],
            role="CREATOR",
        )
        vault.auth.bootstrap_system_account(
            principal_id,
            "School Principal (Admin)",
            secrets_cfg["SCHOOL_PRINCIPAL_INITIAL_PASSWORD"],
            role="ADMIN",
        )

        admin_session = vault.auth.login(
            principal_id, secrets_cfg["SCHOOL_PRINCIPAL_INITIAL_PASSWORD"]
        )
        print(
            f"[STEP 2] Signed in as: {admin_session.full_name} "
            f"[{admin_session.actor_id} | Role: {admin_session.role}]"
        )

        # ---------------------------------------------------------------------
        # STEP 3: Ensure 40-Teacher Nursery-to-12 Roster & 8-Period Routine exist
        # ---------------------------------------------------------------------
        seed_info = ensure_prototype_school_seeded(
            vault=vault,
            admin_session=admin_session,
            registration_secret=secrets_cfg["SCHOOL_REGISTRATION_SECRET"],
            year=2026,
        )
        if not seed_info["already_seeded"]:
            print(
                f"[STEP 3] Seeded {seed_info['teacher_count']} placeholder teachers & "
                f"{seed_info['slots_loaded']} Mon-Sat (8-period) slots."
            )
        else:
            print(
                f"[STEP 3] Loaded existing 40-teacher K-12 roster & 8-period Mon-Sat routine."
            )

        # ---------------------------------------------------------------------
        # STEP 4: Enter Morning Absentee IDs & Run Genetic Substitution Solver
        # ---------------------------------------------------------------------
        if absent_teacher_ids:
            target_absent_ids = list(absent_teacher_ids)
        else:
            # Prototype default: 3 absent teachers across Senior Secondary, Secondary & Primary
            seqs = absent_sequence_nos or [6, 23, 34]
            target_absent_ids = [
                vault.auth.mint_unique_teacher_id(year=2026, sequence_no=s) for s in seqs
            ]

        substitutions = vault.solver.optimize_daily_substitutions(
            session=admin_session,
            date_str=date_str,
            day_of_week=day_of_week,
            absent_teacher_ids=target_absent_ids,
        )
        print(
            f"[STEP 4] Absent Teachers ({len(target_absent_ids)}): {', '.join(target_absent_ids)}"
        )
        print(
            f"         Genetic Optimizer resolved {len(substitutions)} absent teaching periods."
        )

        # ---------------------------------------------------------------------
        # STEP 5: Check Syllabus-Completed Present Teachers & Reallocate Slot
        # ---------------------------------------------------------------------
        recommendations = vault.solver.find_recommended_syllabus_transfers(
            session=admin_session,
            date_str=date_str,
            day_of_week=day_of_week,
        )
        applied_transfer = None
        if auto_apply_one_syllabus_transfer and recommendations:
            existing_subs = vault.ledger.get_substitutions_for_date(admin_session, date_str)
            already_transferred = any(
                s["absence_reason"] == "SYLLABUS_DONATION" for s in existing_subs
            )
            if not already_transferred:
                top_rec = recommendations[0]
                applied_transfer = vault.solver.execute_syllabus_period_transfer(
                    session=admin_session,
                    date_str=date_str,
                    day_of_week=day_of_week,
                    period_no=top_rec["period_no"],
                    class_section=top_rec["class_section"],
                    donor_teacher_id=top_rec["donor_teacher_id"],
                    donor_subject=top_rec["donor_subject"],
                    recipient_teacher_id=top_rec["recipient_teacher_id"],
                    recipient_subject=top_rec["recipient_subject"],
                )
                print(
                    f"[STEP 5] Syllabus Reallocation Approved: {top_rec['class_section']} P{top_rec['period_no']} "
                    f"({top_rec['donor_subject']} -> {top_rec['recipient_subject']} catch-up)"
                )
            else:
                print(f"[STEP 5] Syllabus reallocation already active for {date_str}.")
        else:
            print(f"[STEP 5] Found {len(recommendations)} potential syllabus catch-up transfers.")

        print(vault.visualizer.format_console_summary(admin_session, date_str))

        # ---------------------------------------------------------------------
        # STEP 6: Export Color-Coded HTML Board, 7:30 AM Slips & Verify Audit
        # ---------------------------------------------------------------------
        html_out = vault.visualizer.export_html_board(
            admin_session,
            date_str=date_str,
            output_html_path=REPORTS_DIR / "routine_board.html",
        )
        slips_out = vault.visualizer.export_morning_slips(
            admin_session,
            date_str=date_str,
            output_txt_path=REPORTS_DIR / f"morning_slips_{date_str}.txt",
        )
        audit_status = vault.ledger.verify_audit_integrity(admin_session)
        print(f"[STEP 6] HTML Board : {html_out}")
        print(f"         Duty Slips : {slips_out}")
        print(
            f"         Audit Chain: Valid={audit_status['valid']} "
            f"({audit_status['total_entries']} cryptographic records)"
        )

        return {
            "date_str": date_str,
            "day_of_week": day_of_week,
            "absent_teacher_ids": target_absent_ids,
            "substitutions_count": len(substitutions),
            "applied_transfer": applied_transfer,
            "html_board": html_out,
            "morning_slips": slips_out,
            "audit_status": audit_status,
        }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="School Routine & Multi-Absentee Genetic Substitution Workflow"
    )
    parser.add_argument("--date", default="2026-11-27", help="Target ISO date (YYYY-MM-DD)")
    parser.add_argument("--day", choices=DAYS_OF_WEEK, help="Day of week override (Mon..Sat)")
    parser.add_argument(
        "--absent",
        nargs="*",
        help="List of absent Teacher Unique IDs (e.g. TCH-2026-006-XXXX)",
    )
    args = parser.parse_args()

    run_daily_school_operations(
        date_str=args.date,
        day_of_week=args.day,
        absent_teacher_ids=args.absent,
    )


if __name__ == "__main__":
    main()
