"""
_vault_core/_ledger_chain.py
SQLite persistence for teachers, Monday-Saturday 8-period master timetables,
syllabus completion & credit accounting, exam blackouts, substitutions, and a
master-secret HMAC state-anchored SHA-256 audit chain.
"""

from __future__ import annotations

import datetime
import hashlib
import hmac
import json
import re
import sqlite3
from typing import Any

from . import VaultAccessError, _CapabilityToken
from ._auth_gate import SessionContext, require_permission

DAYS_OF_WEEK = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]
PERIODS_PER_DAY = 8
VALID_PERIODS = tuple(range(1, PERIODS_PER_DAY + 1))

_CLASS_NUM_RE = re.compile(r"^Class\s+(\d+)(?:-(.*))?$", re.IGNORECASE)


def natural_class_sort_key(class_section: str) -> tuple[int, int, str]:
    """
    Natural K-12 ordering so Nursery/KG appear first and Class 1..Class 12
    appear in true numerical order rather than ASCII order (Class 10 before Class 2).
    """
    cleaned = class_section.strip()
    upper = cleaned.upper()
    if upper.startswith("NURSERY"):
        return (0, 0, cleaned)
    if upper.startswith("LKG"):
        return (0, 1, cleaned)
    if upper.startswith("UKG") or upper.startswith("KG"):
        return (0, 2, cleaned)
    match = _CLASS_NUM_RE.match(cleaned)
    if match:
        grade_no = int(match.group(1))
        sec = match.group(2) or ""
        return (1, grade_no, sec)
    return (2, 99, cleaned)


class _LedgerChain:
    def __init__(
        self,
        token: _CapabilityToken,
        expected_sig: str,
        master_secret: str,
        db_path: str = "school_routine.db",
    ) -> None:
        self._badge = token.claim_slot("ledger", expected_sig)
        self._master_secret = master_secret.encode("utf-8")
        self._db_path = db_path
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON;")
        self._auth_gate: Any = None
        self._ring_manifest: dict[str, str] | None = None
        self._init_schema()

    def bind_auth_gate(self, auth_gate: Any, ring_manifest: dict[str, str]) -> None:
        if ring_manifest.get("ledger") != self._badge:
            raise VaultAccessError("Ring manifest mismatch on _LedgerChain.")
        self._auth_gate = auth_gate
        self._ring_manifest = dict(ring_manifest)

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()

    def _init_schema(self) -> None:
        cur = self._conn.cursor()
        cur.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                teacher_id TEXT PRIMARY KEY,
                full_name TEXT NOT NULL,
                role TEXT NOT NULL,
                grade_tier TEXT NOT NULL,
                subjects_json TEXT NOT NULL,
                homeroom_class TEXT,
                max_daily_periods INTEGER NOT NULL DEFAULT 6,
                is_placeholder INTEGER NOT NULL DEFAULT 1,
                pw_salt TEXT NOT NULL,
                pw_hash TEXT NOT NULL,
                active INTEGER NOT NULL DEFAULT 1
            );

            CREATE TABLE IF NOT EXISTS master_timetable (
                slot_id INTEGER PRIMARY KEY AUTOINCREMENT,
                day_of_week TEXT NOT NULL,
                period_no INTEGER NOT NULL,
                class_section TEXT NOT NULL,
                grade_tier TEXT NOT NULL,
                subject TEXT NOT NULL,
                teacher_id TEXT NOT NULL,
                room_resource TEXT NOT NULL DEFAULT 'CLASSROOM',
                is_double_lab INTEGER NOT NULL DEFAULT 0,
                UNIQUE(day_of_week, period_no, class_section),
                UNIQUE(day_of_week, period_no, teacher_id)
            );

            CREATE TABLE IF NOT EXISTS syllabus_ledger (
                ledger_id INTEGER PRIMARY KEY AUTOINCREMENT,
                teacher_id TEXT NOT NULL,
                class_section TEXT NOT NULL,
                subject TEXT NOT NULL,
                total_sessional_periods INTEGER NOT NULL DEFAULT 48,
                completed_periods INTEGER NOT NULL DEFAULT 0,
                remaining_sessional_periods INTEGER NOT NULL DEFAULT 48,
                syllabus_percent INTEGER NOT NULL DEFAULT 0,
                is_completed INTEGER NOT NULL DEFAULT 0,
                authorized_reallocation INTEGER NOT NULL DEFAULT 0,
                donated_periods INTEGER NOT NULL DEFAULT 0,
                received_periods INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL,
                UNIQUE(teacher_id, class_section, subject)
            );

            CREATE TABLE IF NOT EXISTS substitutions (
                sub_id INTEGER PRIMARY KEY AUTOINCREMENT,
                date_str TEXT NOT NULL,
                day_of_week TEXT NOT NULL,
                period_no INTEGER NOT NULL,
                class_section TEXT NOT NULL,
                subject TEXT NOT NULL,
                room_resource TEXT NOT NULL DEFAULT 'CLASSROOM',
                absent_teacher_id TEXT NOT NULL,
                assigned_teacher_id TEXT NOT NULL,
                priority_label TEXT NOT NULL,
                allocation_code TEXT NOT NULL,
                absence_reason TEXT NOT NULL DEFAULT 'ABSENT',
                fitness_score INTEGER NOT NULL,
                approved_by TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE(date_str, period_no, class_section)
            );

            CREATE TABLE IF NOT EXISTS exam_blackouts (
                blackout_id INTEGER PRIMARY KEY AUTOINCREMENT,
                start_date TEXT NOT NULL,
                end_date TEXT NOT NULL,
                grade_tier TEXT NOT NULL DEFAULT 'ALL',
                reason TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS audit_chain (
                seq_id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                actor_id TEXT NOT NULL,
                action TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                state_digest TEXT NOT NULL,
                prev_hash TEXT NOT NULL,
                entry_hash TEXT NOT NULL
            );
            """
        )
        self._conn.commit()

    # ------------------------------------------------------------------
    # Internal Raw Helpers (Accessible only inside _vault_core)
    # ------------------------------------------------------------------
    def get_user_raw(self, teacher_id: str) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT * FROM users WHERE teacher_id = ?", (teacher_id,)
        ).fetchone()
        return dict(row) if row else None

    def list_all_user_ids_raw(self) -> list[str]:
        rows = self._conn.execute("SELECT teacher_id FROM users").fetchall()
        return [r["teacher_id"] for r in rows]

    def list_users_raw(self, include_system_accounts: bool = False) -> list[dict[str, Any]]:
        if include_system_accounts:
            rows = self._conn.execute(
                "SELECT * FROM users WHERE active = 1 ORDER BY teacher_id ASC"
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT * FROM users WHERE role = 'TEACHER' AND active = 1 ORDER BY teacher_id ASC"
            ).fetchall()
        return [dict(r) for r in rows]

    def insert_user_raw(
        self,
        teacher_id: str,
        full_name: str,
        role: str,
        grade_tier: str,
        subjects: list[str],
        homeroom_class: str | None,
        max_daily_periods: int,
        is_placeholder: int,
        salt_hex: str,
        pw_hash: str,
    ) -> None:
        self._conn.execute(
            """
            INSERT INTO users (
                teacher_id, full_name, role, grade_tier, subjects_json,
                homeroom_class, max_daily_periods, is_placeholder, pw_salt, pw_hash
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                teacher_id,
                full_name,
                role,
                grade_tier,
                json.dumps(subjects),
                homeroom_class,
                max_daily_periods,
                is_placeholder,
                salt_hex,
                pw_hash,
            ),
        )
        self._conn.commit()

    def update_user_raw(
        self,
        teacher_id: str,
        full_name: str,
        grade_tier: str,
        subjects: list[str],
        homeroom_class: str | None,
        max_daily_periods: int,
        is_placeholder: int,
    ) -> None:
        self._conn.execute(
            """
            UPDATE users
            SET full_name = ?, grade_tier = ?, subjects_json = ?,
                homeroom_class = ?, max_daily_periods = ?, is_placeholder = ?
            WHERE teacher_id = ?
            """,
            (
                full_name,
                grade_tier,
                json.dumps(subjects),
                homeroom_class,
                max_daily_periods,
                is_placeholder,
                teacher_id,
            ),
        )
        self._conn.commit()

    def count_active_teachers(self) -> int:
        row = self._conn.execute(
            "SELECT COUNT(*) AS cnt FROM users WHERE role = 'TEACHER' AND active = 1"
        ).fetchone()
        return int(row["cnt"])

    def _compute_db_state_digest(self) -> str:
        """
        Computes a canonical HMAC-SHA256 digest across all operational tables.
        Any out-of-band SQLite edit (adding/deleting/modifying users, schedules,
        syllabus authorizations, or substitutions) alters this digest immediately.
        """
        mac = hmac.new(self._master_secret, b"DB_STATE_V1|", hashlib.sha256)
        queries = [
            "SELECT teacher_id, full_name, role, grade_tier, subjects_json, COALESCE(homeroom_class,''), max_daily_periods, pw_hash, active FROM users ORDER BY teacher_id ASC",
            "SELECT day_of_week, period_no, class_section, grade_tier, subject, teacher_id, room_resource, is_double_lab FROM master_timetable ORDER BY day_of_week, period_no, class_section",
            "SELECT teacher_id, class_section, subject, total_sessional_periods, completed_periods, remaining_sessional_periods, syllabus_percent, is_completed, authorized_reallocation, donated_periods, received_periods FROM syllabus_ledger ORDER BY teacher_id, class_section, subject",
            "SELECT date_str, day_of_week, period_no, class_section, subject, room_resource, absent_teacher_id, assigned_teacher_id, allocation_code, absence_reason, approved_by FROM substitutions ORDER BY date_str, period_no, class_section",
            "SELECT start_date, end_date, grade_tier, reason FROM exam_blackouts ORDER BY start_date, end_date, grade_tier, reason",
        ]
        for q in queries:
            for row in self._conn.execute(q):
                line = "|".join(str(col) for col in row) + "\n"
                mac.update(line.encode("utf-8"))
        return mac.hexdigest()

    def append_audit(self, actor_id: str, action: str, payload: dict[str, Any]) -> str:
        last = self._conn.execute(
            "SELECT entry_hash FROM audit_chain ORDER BY seq_id DESC LIMIT 1"
        ).fetchone()
        prev_hash = last["entry_hash"] if last else "0" * 64
        timestamp = datetime.datetime.now(datetime.timezone.utc).isoformat()
        payload_json = json.dumps(payload, sort_keys=True)
        state_digest = self._compute_db_state_digest()
        raw = (
            f"{prev_hash}|{timestamp}|{actor_id}|{action}|{payload_json}|{state_digest}"
        ).encode("utf-8")
        entry_hash = hmac.new(self._master_secret, raw, hashlib.sha256).hexdigest()

        self._conn.execute(
            """
            INSERT INTO audit_chain
            (timestamp, actor_id, action, payload_json, state_digest, prev_hash, entry_hash)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (timestamp, actor_id, action, payload_json, state_digest, prev_hash, entry_hash),
        )
        self._conn.commit()
        return entry_hash

    def is_exam_blackout_raw(self, date_str: str, grade_tier: str) -> str | None:
        row = self._conn.execute(
            """
            SELECT reason FROM exam_blackouts
            WHERE start_date <= ? AND end_date >= ?
              AND (grade_tier = 'ALL' OR grade_tier = ?)
            LIMIT 1
            """,
            (date_str, date_str, grade_tier),
        ).fetchone()
        return str(row["reason"]) if row else None

    # ------------------------------------------------------------------
    # Public RBAC-Protected Operations
    # ------------------------------------------------------------------
    @require_permission({"ADMIN", "CREATOR"})
    def assign_regular_period(
        self,
        session: SessionContext,
        day_of_week: str,
        period_no: int,
        class_section: str,
        grade_tier: str,
        subject: str,
        teacher_id: str,
        room_resource: str = "CLASSROOM",
        is_double_lab: bool = False,
        total_sessional_periods: int = 48,
    ) -> None:
        """Assigns a single regular weekly period (1..8, Mon..Sat) with lab conflict checks."""
        self._validate_slot_args(day_of_week, period_no, teacher_id, room_resource, class_section)
        self._upsert_timetable_row(
            day_of_week=day_of_week,
            period_no=period_no,
            class_section=class_section,
            grade_tier=grade_tier,
            subject=subject,
            teacher_id=teacher_id,
            room_resource=room_resource,
            is_double_lab=is_double_lab,
            total_sessional_periods=total_sessional_periods,
        )
        self._conn.commit()
        self.append_audit(
            session.actor_id,
            "ASSIGN_REGULAR_PERIOD",
            {
                "day": day_of_week,
                "period": period_no,
                "class_section": class_section,
                "subject": subject,
                "teacher_id": teacher_id,
                "room_resource": room_resource,
            },
        )

    @require_permission({"ADMIN", "CREATOR"})
    def assign_regular_periods_bulk(
        self,
        session: SessionContext,
        entries: list[dict[str, Any]],
    ) -> int:
        """
        Fast atomic bulk loader for full Monday-Saturday 8-period school routines.
        Validates teacher checksums, period bounds (1..8), and shared lab collisions.
        """
        for item in entries:
            self._validate_slot_args(
                day_of_week=item["day_of_week"],
                period_no=int(item["period_no"]),
                teacher_id=item["teacher_id"],
                room_resource=item.get("room_resource", "CLASSROOM"),
                class_section=item["class_section"],
            )
            self._upsert_timetable_row(
                day_of_week=item["day_of_week"],
                period_no=int(item["period_no"]),
                class_section=item["class_section"],
                grade_tier=item["grade_tier"],
                subject=item["subject"],
                teacher_id=item["teacher_id"],
                room_resource=item.get("room_resource", "CLASSROOM"),
                is_double_lab=bool(item.get("is_double_lab", False)),
                total_sessional_periods=int(item.get("total_sessional_periods", 48)),
            )
        self._conn.commit()
        self.append_audit(
            session.actor_id,
            "BULK_ASSIGN_TIMETABLE",
            {"slots_loaded": len(entries)},
        )
        return len(entries)

    def _validate_slot_args(
        self,
        day_of_week: str,
        period_no: int,
        teacher_id: str,
        room_resource: str,
        class_section: str,
    ) -> None:
        if day_of_week not in DAYS_OF_WEEK:
            raise ValueError(f"Invalid day '{day_of_week}'. Must be one of {DAYS_OF_WEEK}.")
        if period_no not in VALID_PERIODS:
            raise ValueError(
                f"Invalid period_no {period_no}. School operates {PERIODS_PER_DAY} periods/day (1..8)."
            )
        if not self._auth_gate.verify_unique_id_checksum(teacher_id):
            raise VaultAccessError(f"Invalid Teacher Unique ID checksum: '{teacher_id}'.")
        if room_resource != "CLASSROOM":
            lab_clash = self._conn.execute(
                """
                SELECT class_section FROM master_timetable
                WHERE day_of_week = ? AND period_no = ? AND room_resource = ? AND class_section != ?
                """,
                (day_of_week, period_no, room_resource, class_section),
            ).fetchone()
            if lab_clash:
                raise ValueError(
                    f"Shared room '{room_resource}' is already booked on {day_of_week} P{period_no} "
                    f"by {lab_clash['class_section']}."
                )

    def _upsert_timetable_row(
        self,
        day_of_week: str,
        period_no: int,
        class_section: str,
        grade_tier: str,
        subject: str,
        teacher_id: str,
        room_resource: str,
        is_double_lab: bool,
        total_sessional_periods: int,
    ) -> None:
        self._conn.execute(
            """
            INSERT OR REPLACE INTO master_timetable
            (day_of_week, period_no, class_section, grade_tier, subject, teacher_id, room_resource, is_double_lab)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                day_of_week,
                period_no,
                class_section,
                grade_tier,
                subject,
                teacher_id,
                room_resource,
                1 if is_double_lab else 0,
            ),
        )
        self._conn.execute(
            """
            INSERT OR IGNORE INTO syllabus_ledger
            (teacher_id, class_section, subject, total_sessional_periods,
             completed_periods, remaining_sessional_periods, updated_at)
            VALUES (?, ?, ?, ?, 0, ?, ?)
            """,
            (
                teacher_id,
                class_section,
                subject,
                total_sessional_periods,
                total_sessional_periods,
                datetime.datetime.now(datetime.timezone.utc).isoformat(),
            ),
        )

    @require_permission({"TEACHER", "ADMIN", "CREATOR"})
    def declare_syllabus_status(
        self,
        session: SessionContext,
        teacher_id: str,
        class_section: str,
        subject: str,
        syllabus_percent: int,
        authorize_reallocation: bool,
        remaining_sessional_periods: int | None = None,
        total_sessional_periods: int = 48,
    ) -> dict[str, Any]:
        """
        Records syllabus progress and whether a 100%-completed teacher authorizes
        their remaining sessional classes to be reallocated to other subjects.
        Teachers may ONLY declare status for their own Unique ID and assigned classes.
        """
        if session.role == "TEACHER" and session.actor_id != teacher_id:
            raise VaultAccessError(
                "Teachers can only declare syllabus status for their own Unique ID."
            )
        if not (0 <= syllabus_percent <= 100):
            raise ValueError("syllabus_percent must be between 0 and 100.")

        teaches_pair = self._conn.execute(
            """
            SELECT 1 FROM master_timetable
            WHERE teacher_id = ? AND class_section = ? AND subject = ?
            LIMIT 1
            """,
            (teacher_id, class_section, subject),
        ).fetchone()
        if not teaches_pair and session.role == "TEACHER":
            raise VaultAccessError(
                f"Teacher {teacher_id} is not assigned to {subject} in {class_section}."
            )

        existing = self._conn.execute(
            """
            SELECT * FROM syllabus_ledger
            WHERE teacher_id = ? AND class_section = ? AND subject = ?
            """,
            (teacher_id, class_section, subject),
        ).fetchone()

        total_p = int(existing["total_sessional_periods"]) if existing else total_sessional_periods
        completed_p = round(total_p * (syllabus_percent / 100.0))
        if remaining_sessional_periods is None:
            # Remaining periods left in the school term that can be taught or donated
            donated_so_far = int(existing["donated_periods"]) if existing else 0
            if syllabus_percent >= 100:
                # Default to 8 remaining term slots if teacher finishes early unless specified
                rem_p = (
                    int(existing["remaining_sessional_periods"])
                    if existing and int(existing["remaining_sessional_periods"]) > 0
                    else max(0, 8 - donated_so_far)
                )
            else:
                rem_p = max(0, total_p - completed_p)
        else:
            rem_p = max(0, int(remaining_sessional_periods))

        is_completed = 1 if syllabus_percent >= 100 else 0
        auth_flag = 1 if (is_completed and authorize_reallocation) else 0
        now_str = datetime.datetime.now(datetime.timezone.utc).isoformat()

        self._conn.execute(
            """
            INSERT INTO syllabus_ledger
            (teacher_id, class_section, subject, total_sessional_periods, completed_periods,
             remaining_sessional_periods, syllabus_percent, is_completed, authorized_reallocation, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(teacher_id, class_section, subject) DO UPDATE SET
                completed_periods = excluded.completed_periods,
                remaining_sessional_periods = excluded.remaining_sessional_periods,
                syllabus_percent = excluded.syllabus_percent,
                is_completed = excluded.is_completed,
                authorized_reallocation = excluded.authorized_reallocation,
                updated_at = excluded.updated_at
            """,
            (
                teacher_id,
                class_section,
                subject,
                total_p,
                completed_p,
                rem_p,
                syllabus_percent,
                is_completed,
                auth_flag,
                now_str,
            ),
        )
        self._conn.commit()
        payload = {
            "teacher_id": teacher_id,
            "class_section": class_section,
            "subject": subject,
            "syllabus_percent": syllabus_percent,
            "remaining_sessional_periods": rem_p,
            "authorized_reallocation": bool(auth_flag),
        }
        self.append_audit(session.actor_id, "SYLLABUS_STATUS_DECLARATION", payload)
        return payload

    @require_permission({"ADMIN", "CREATOR"})
    def declare_syllabus_status_bulk(
        self,
        session: SessionContext,
        declarations: list[dict[str, Any]],
    ) -> int:
        """Fast atomic bulk initializer for syllabus completion statuses."""
        now_str = datetime.datetime.now(datetime.timezone.utc).isoformat()
        for item in declarations:
            total_p = int(item.get("total_sessional_periods", 48))
            pct = int(item["syllabus_percent"])
            completed_p = round(total_p * (pct / 100.0))
            is_comp = 1 if pct >= 100 else 0
            auth_flag = 1 if (is_comp and item.get("authorize_reallocation", False)) else 0
            rem_p = int(
                item["remaining_sessional_periods"]
                if "remaining_sessional_periods" in item
                else (6 if is_comp else max(0, total_p - completed_p))
            )
            self._conn.execute(
                """
                INSERT INTO syllabus_ledger
                (teacher_id, class_section, subject, total_sessional_periods, completed_periods,
                 remaining_sessional_periods, syllabus_percent, is_completed, authorized_reallocation, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(teacher_id, class_section, subject) DO UPDATE SET
                    completed_periods = excluded.completed_periods,
                    remaining_sessional_periods = excluded.remaining_sessional_periods,
                    syllabus_percent = excluded.syllabus_percent,
                    is_completed = excluded.is_completed,
                    authorized_reallocation = excluded.authorized_reallocation,
                    updated_at = excluded.updated_at
                """,
                (
                    item["teacher_id"],
                    item["class_section"],
                    item["subject"],
                    total_p,
                    completed_p,
                    rem_p,
                    pct,
                    is_comp,
                    auth_flag,
                    now_str,
                ),
            )
        self._conn.commit()
        self.append_audit(
            session.actor_id,
            "BULK_SYLLABUS_SEED",
            {"records_updated": len(declarations)},
        )
        return len(declarations)

    @require_permission({"ADMIN", "CREATOR"})
    def add_exam_blackout(
        self,
        session: SessionContext,
        start_date: str,
        end_date: str,
        grade_tier: str = "ALL",
        reason: str = "Term Assessment Window",
    ) -> dict[str, Any]:
        """Registers an exam window during which syllabus swap reallocations are locked."""
        self._conn.execute(
            """
            INSERT INTO exam_blackouts (start_date, end_date, grade_tier, reason)
            VALUES (?, ?, ?, ?)
            """,
            (start_date, end_date, grade_tier, reason),
        )
        self._conn.commit()
        record = {
            "start_date": start_date,
            "end_date": end_date,
            "grade_tier": grade_tier,
            "reason": reason,
        }
        self.append_audit(session.actor_id, "ADD_EXAM_BLACKOUT", record)
        return record

    @require_permission({"TEACHER", "ADMIN", "CREATOR"})
    def get_teacher_daily_routine(
        self,
        session: SessionContext,
        teacher_id: str,
        day_of_week: str,
        date_str: str | None = None,
    ) -> list[dict[str, Any]]:
        """
        Returns a teacher's full 8-period daily routine attached to their Unique ID,
        merged with any active substitutions or syllabus transfers if date_str is supplied.
        """
        if not self._auth_gate.verify_unique_id_checksum(teacher_id):
            raise VaultAccessError(f"Invalid Teacher Unique ID checksum: '{teacher_id}'.")
        if day_of_week not in DAYS_OF_WEEK:
            raise ValueError(f"Invalid day_of_week '{day_of_week}'.")

        base_rows = {
            int(r["period_no"]): dict(r)
            for r in self._conn.execute(
                """
                SELECT period_no, class_section, grade_tier, subject, room_resource, is_double_lab
                FROM master_timetable
                WHERE teacher_id = ? AND day_of_week = ?
                ORDER BY period_no ASC
                """,
                (teacher_id, day_of_week),
            )
        }

        incoming_subs: dict[int, dict[str, Any]] = {}
        outgoing_subs: dict[int, dict[str, Any]] = {}
        if date_str:
            for r in self._conn.execute(
                "SELECT * FROM substitutions WHERE date_str = ? AND assigned_teacher_id = ?",
                (date_str, teacher_id),
            ):
                incoming_subs[int(r["period_no"])] = dict(r)
            for r in self._conn.execute(
                "SELECT * FROM substitutions WHERE date_str = ? AND absent_teacher_id = ?",
                (date_str, teacher_id),
            ):
                outgoing_subs[int(r["period_no"])] = dict(r)

        daily_plan: list[dict[str, Any]] = []
        for p in VALID_PERIODS:
            if p in incoming_subs:
                sub = incoming_subs[p]
                daily_plan.append(
                    {
                        "period_no": p,
                        "status": sub["allocation_code"],
                        "class_section": sub["class_section"],
                        "subject": sub["subject"],
                        "room_resource": sub["room_resource"],
                        "note": f"Covering for {sub['absent_teacher_id']} ({sub['priority_label']})",
                    }
                )
            elif p in outgoing_subs:
                out = outgoing_subs[p]
                daily_plan.append(
                    {
                        "period_no": p,
                        "status": "RELEASED_OR_ABSENT",
                        "class_section": out["class_section"],
                        "subject": out["subject"],
                        "room_resource": out["room_resource"],
                        "note": f"Covered by {out['assigned_teacher_id']} ({out['absence_reason']})",
                    }
                )
            elif p in base_rows:
                b = base_rows[p]
                daily_plan.append(
                    {
                        "period_no": p,
                        "status": "REGULAR",
                        "class_section": b["class_section"],
                        "subject": b["subject"],
                        "room_resource": b["room_resource"],
                        "note": "Double Practical Block" if b["is_double_lab"] else "Regular Class",
                    }
                )
            else:
                daily_plan.append(
                    {
                        "period_no": p,
                        "status": "FREE",
                        "class_section": "-",
                        "subject": "Free / Prep Period",
                        "room_resource": "STAFFROOM",
                        "note": "Available for prep or substitution",
                    }
                )
        return daily_plan

    @require_permission({"TEACHER", "ADMIN", "CREATOR"})
    def get_teacher_weekly_routine(
        self, session: SessionContext, teacher_id: str
    ) -> dict[str, list[dict[str, Any]]]:
        """Returns the full Monday-Saturday (8 periods/day) schedule for a Unique ID."""
        return {
            day: self.get_teacher_daily_routine(session, teacher_id, day)
            for day in DAYS_OF_WEEK
        }

    @require_permission({"TEACHER", "ADMIN", "CREATOR"})
    def get_syllabus_accounting_report(
        self,
        session: SessionContext,
        class_section: str | None = None,
        teacher_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """
        Returns the syllabus accounting ledger showing completion %, remaining
        sessional periods, authorization status, donated periods, received catch-up
        periods, and net credit balance.
        """
        clauses = ["1=1"]
        params: list[Any] = []
        if class_section:
            clauses.append("s.class_section = ?")
            params.append(class_section)
        if teacher_id:
            clauses.append("s.teacher_id = ?")
            params.append(teacher_id)

        query = f"""
            SELECT s.*, u.full_name, u.grade_tier
            FROM syllabus_ledger s
            JOIN users u ON u.teacher_id = s.teacher_id
            WHERE {' AND '.join(clauses)}
        """
        rows = [dict(r) for r in self._conn.execute(query, params).fetchall()]
        for r in rows:
            r["is_completed"] = bool(r["is_completed"])
            r["authorized_reallocation"] = bool(r["authorized_reallocation"])
            r["net_credit_balance"] = int(r["donated_periods"]) - int(r["received_periods"])

        rows.sort(
            key=lambda x: (
                natural_class_sort_key(x["class_section"]),
                x["subject"],
                x["teacher_id"],
            )
        )
        return rows

    @require_permission({"TEACHER", "ADMIN", "CREATOR"})
    def get_substitutions_for_date(
        self, session: SessionContext, date_str: str
    ) -> list[dict[str, Any]]:
        query = """
            SELECT s.*,
                   ua.full_name AS absent_teacher_name,
                   COALESCE(ug.full_name, 'UNASSIGNED') AS assigned_teacher_name
            FROM substitutions s
            LEFT JOIN users ua ON ua.teacher_id = s.absent_teacher_id
            LEFT JOIN users ug ON ug.teacher_id = s.assigned_teacher_id
            WHERE s.date_str = ?
            ORDER BY s.period_no ASC, s.class_section ASC
        """
        rows = [dict(r) for r in self._conn.execute(query, (date_str,)).fetchall()]
        rows.sort(key=lambda r: (int(r["period_no"]), natural_class_sort_key(r["class_section"])))
        return rows

    @require_permission({"ADMIN", "CREATOR"})
    def verify_audit_integrity(self, session: SessionContext) -> dict[str, Any]:
        """
        Verifies BOTH:
          1. Every HMAC-SHA256 link across audit_chain from genesis to head.
          2. That the live SQLite tables match the latest recorded state_digest
             (detecting any out-of-band direct database tampering).
        """
        rows = self._conn.execute("SELECT * FROM audit_chain ORDER BY seq_id ASC").fetchall()
        expected_prev = "0" * 64
        for row in rows:
            if row["prev_hash"] != expected_prev:
                return {
                    "valid": False,
                    "total_entries": len(rows),
                    "failed_seq_id": int(row["seq_id"]),
                    "reason": f"Broken prev_hash link at seq_id={row['seq_id']}.",
                }
            raw = (
                f"{row['prev_hash']}|{row['timestamp']}|{row['actor_id']}|"
                f"{row['action']}|{row['payload_json']}|{row['state_digest']}"
            ).encode("utf-8")
            recomputed = hmac.new(self._master_secret, raw, hashlib.sha256).hexdigest()
            if not hmac.compare_digest(recomputed, row["entry_hash"]):
                return {
                    "valid": False,
                    "total_entries": len(rows),
                    "failed_seq_id": int(row["seq_id"]),
                    "reason": f"Forged or altered audit entry at seq_id={row['seq_id']}.",
                }
            expected_prev = row["entry_hash"]

        if rows:
            live_digest = self._compute_db_state_digest()
            head_digest = rows[-1]["state_digest"]
            if not hmac.compare_digest(live_digest, head_digest):
                return {
                    "valid": False,
                    "total_entries": len(rows),
                    "failed_seq_id": int(rows[-1]["seq_id"]),
                    "reason": "Direct out-of-band SQLite table tampering detected (live DB state != signed audit head).",
                }

        return {
            "valid": True,
            "total_entries": len(rows),
            "failed_seq_id": None,
            "reason": "All HMAC-SHA256 audit links and live SQLite table states verified.",
        }
