"""
data_importer.py
Plain-English CSV Importer for replacing prototype placeholder teacher names and
loading live school Monday-Saturday (8-period) routines from Excel/CSV files.
"""

from __future__ import annotations

import argparse
import csv
from pathlib import Path
from typing import Any

from _vault_core import load_or_init_secrets, unlock_vault
from _vault_core._auth_gate import SessionContext


def import_teachers_from_csv(
    vault: Any,
    session: SessionContext,
    registration_secret: str,
    csv_path: Path,
    year: int = 2026,
    default_password: str = "TeacherPass#2026",
) -> dict[str, int]:
    """
    Imports or updates up to 40 teachers from a CSV file matching
    data_templates/teachers_template.csv.
    """
    created = 0
    updated = 0
    existing_ids = {
        t["teacher_id"] for t in vault.auth.list_teachers(session, include_system_accounts=True)
    }

    with csv_path.open("r", newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            seq = int(row["sequence_no"])
            tid = (row.get("teacher_id") or "").strip()
            if not tid:
                tid = vault.auth.mint_unique_teacher_id(year=year, sequence_no=seq)

            subjects = [
                s.strip()
                for s in row["subjects_semicolon_separated"].split(";")
                if s.strip()
            ]
            homeroom = (row.get("homeroom_class") or "").strip() or None
            max_p = int(row.get("max_daily_periods") or 6)
            full_name = row["full_name"].strip()
            grade_tier = row["grade_tier"].strip().upper()
            is_placeholder = "placeholder" in full_name.lower()

            if tid in existing_ids:
                vault.auth.update_teacher_profile(
                    session=session,
                    teacher_id=tid,
                    full_name=full_name,
                    grade_tier=grade_tier,
                    subjects=subjects,
                    homeroom_class=homeroom,
                    max_daily_periods=max_p,
                    is_placeholder=is_placeholder,
                )
                updated += 1
            else:
                vault.auth.register_new_teacher(
                    session=session,
                    admin_registration_secret=registration_secret,
                    year=year,
                    sequence_no=seq,
                    full_name=full_name,
                    role="TEACHER",
                    grade_tier=grade_tier,
                    subjects=subjects,
                    initial_password=default_password,
                    homeroom_class=homeroom,
                    max_daily_periods=max_p,
                    is_placeholder=is_placeholder,
                )
                existing_ids.add(tid)
                created += 1

    return {"created": created, "updated": updated}


def import_routine_from_csv(
    vault: Any,
    session: SessionContext,
    csv_path: Path,
    replace_existing_routine: bool = True,
) -> int:
    """
    Loads a Monday-Saturday (Periods 1..8) master routine CSV matching
    data_templates/routine_template.csv.
    """
    entries: list[dict[str, Any]] = []
    with csv_path.open("r", newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            entries.append(
                {
                    "day_of_week": row["day_of_week"].strip(),
                    "period_no": int(row["period_no"]),
                    "class_section": row["class_section"].strip(),
                    "grade_tier": row["grade_tier"].strip().upper(),
                    "subject": row["subject"].strip(),
                    "teacher_id": row["teacher_id"].strip().upper(),
                    "room_resource": (row.get("room_resource") or "CLASSROOM").strip().upper(),
                    "is_double_lab": str(row.get("is_double_lab") or "0").strip() in ("1", "true", "True", "yes"),
                }
            )

    if replace_existing_routine:
        vault.ledger._conn.execute("DELETE FROM master_timetable")
        vault.ledger._conn.commit()

    return vault.ledger.assign_regular_periods_bulk(session, entries)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Import real school teacher & 8-period routine CSV spreadsheets into the Vault."
    )
    parser.add_argument("--teachers", type=Path, help="Path to teachers CSV file")
    parser.add_argument("--routine", type=Path, help="Path to master routine CSV file")
    args = parser.parse_args()

    secrets_cfg = load_or_init_secrets()
    with unlock_vault() as vault:
        creator_id = vault.auth.mint_unique_teacher_id(year=2026, sequence_no=0)
        vault.auth.bootstrap_system_account(
            creator_id,
            "System Maintainer (Creator)",
            secrets_cfg["SCHOOL_CREATOR_INITIAL_PASSWORD"],
            role="CREATOR",
        )
        session = vault.auth.login(creator_id, secrets_cfg["SCHOOL_CREATOR_INITIAL_PASSWORD"])

        if args.teachers:
            res = import_teachers_from_csv(
                vault,
                session,
                secrets_cfg["SCHOOL_REGISTRATION_SECRET"],
                args.teachers,
            )
            print(f"[IMPORT] Teachers created: {res['created']} | updated: {res['updated']}")

        if args.routine:
            slots = import_routine_from_csv(vault, session, args.routine)
            print(f"[IMPORT] Loaded {slots} master timetable slots across Mon-Sat (8 periods/day).")

        audit = vault.ledger.verify_audit_integrity(session)
        print(f"[VERIFY] Audit Chain Valid: {audit['valid']} ({audit['total_entries']} entries)")


if __name__ == "__main__":
    main()

