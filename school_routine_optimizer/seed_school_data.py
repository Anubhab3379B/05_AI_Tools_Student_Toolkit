"""
seed_school_data.py
Seeds a realistic, conflict-free 40-teacher K-12 Prototype School (Nursery to
Class 12, Monday-Saturday, 8 periods/day = 960 scheduled weekly slots) using
clearly marked placeholder teacher profiles, >= 3 teachers per major subject
and elective, shared lab blocks, and initial syllabus-completion records.

Also exports ready-to-edit CSV templates under data_templates/ so real school
teacher & timetable spreadsheets can be imported seamlessly later.
"""

from __future__ import annotations

import csv
import random
from pathlib import Path
from typing import Any

from _vault_core import PROJECT_ROOT, VaultHandle
from _vault_core._auth_gate import SessionContext
from _vault_core._ledger_chain import DAYS_OF_WEEK, VALID_PERIODS

TEMPLATES_DIR = PROJECT_ROOT / "data_templates"

# 20 evenly spread K-12 class-sections from Nursery through Class 12
PROTOTYPE_SECTIONS: list[tuple[str, str, list[str]]] = [
    # PRE_PRIMARY (3 sections)
    ("Nursery-A", "PRE_PRIMARY", ["Early Literacy", "Early Numeracy", "Creative Play & Art"]),
    ("Nursery-B", "PRE_PRIMARY", ["Early Literacy", "Early Numeracy", "Creative Play & Art"]),
    ("KG-A", "PRE_PRIMARY", ["Early Literacy", "Early Numeracy", "Creative Play & Art"]),
    # PRIMARY (5 sections: Classes 1 to 5)
    ("Class 1-A", "PRIMARY", ["English", "Mathematics", "EVS & General Science", "Second Language", "Physical Ed & Art"]),
    ("Class 2-A", "PRIMARY", ["English", "Mathematics", "EVS & General Science", "Second Language", "Physical Ed & Art"]),
    ("Class 3-A", "PRIMARY", ["English", "Mathematics", "EVS & General Science", "Second Language", "Physical Ed & Art"]),
    ("Class 4-A", "PRIMARY", ["English", "Mathematics", "EVS & General Science", "Second Language", "Computer Basics"]),
    ("Class 5-A", "PRIMARY", ["English", "Mathematics", "EVS & General Science", "Second Language", "Computer Basics"]),
    # MIDDLE (4 sections: Classes 6 to 8)
    ("Class 6-A", "MIDDLE", ["English", "Mathematics", "General Science", "History & Civics", "Geography", "Computer Science"]),
    ("Class 7-A", "MIDDLE", ["English", "Mathematics", "General Science", "History & Civics", "Geography", "Computer Science"]),
    ("Class 8-A", "MIDDLE", ["English", "Mathematics", "General Science", "History & Civics", "Geography", "Computer Science"]),
    ("Class 8-B", "MIDDLE", ["English", "Mathematics", "General Science", "History & Civics", "Geography", "Computer Science"]),
    # SECONDARY (4 sections: Classes 9 to 10)
    ("Class 9-A", "SECONDARY", ["English", "Mathematics", "Physics", "Chemistry", "Biology", "History & Civics", "Geography", "Computer Science", "Economics"]),
    ("Class 9-B", "SECONDARY", ["English", "Mathematics", "Physics", "Chemistry", "Biology", "History & Civics", "Geography", "Computer Science", "Economics"]),
    ("Class 10-A", "SECONDARY", ["English", "Mathematics", "Physics", "Chemistry", "Biology", "History & Civics", "Geography", "Computer Science", "Economics"]),
    ("Class 10-B", "SECONDARY", ["English", "Mathematics", "Physics", "Chemistry", "Biology", "History & Civics", "Geography", "Computer Science", "Economics"]),
    # SENIOR_SECONDARY (4 sections: Classes 11 & 12 Science + Commerce/Humanities)
    ("Class 11-A", "SENIOR_SECONDARY", ["English", "Mathematics", "Physics", "Chemistry", "Biology", "Computer Science"]),
    ("Class 11-B", "SENIOR_SECONDARY", ["English", "Mathematics", "Economics", "Accountancy", "Political Science", "Computer Science"]),
    ("Class 12-A", "SENIOR_SECONDARY", ["English", "Mathematics", "Physics", "Chemistry", "Biology", "Computer Science"]),
    ("Class 12-B", "SENIOR_SECONDARY", ["English", "Mathematics", "Economics", "Accountancy", "Political Science", "Computer Science"]),
]

# 40 Placeholder Teachers (5 Pre-Primary + 9 Primary + 8 Middle + 9 Secondary + 9 Senior Secondary)
# Every major subject and elective has >= 3 qualified teachers across the school.
PLACEHOLDER_TEACHER_SPECS: list[tuple[str, str, list[str], str | None]] = [
    # --- PRE_PRIMARY (5 teachers: seq 1..5) ---
    ("Teacher 01 (Placeholder)", "PRE_PRIMARY", ["Early Literacy", "Early Numeracy", "Creative Play & Art"], "Nursery-A"),
    ("Teacher 02 (Placeholder)", "PRE_PRIMARY", ["Early Literacy", "Early Numeracy", "Creative Play & Art"], "Nursery-B"),
    ("Teacher 03 (Placeholder)", "PRE_PRIMARY", ["Early Literacy", "Early Numeracy", "Creative Play & Art"], "KG-A"),
    ("Teacher 04 (Placeholder)", "PRE_PRIMARY", ["Early Literacy", "Creative Play & Art"], None),
    ("Teacher 05 (Placeholder)", "PRE_PRIMARY", ["Early Numeracy", "Creative Play & Art"], None),
    # --- PRIMARY (9 teachers: seq 6..14) ---
    ("Teacher 06 (Placeholder)", "PRIMARY", ["English", "Second Language"], "Class 1-A"),
    ("Teacher 07 (Placeholder)", "PRIMARY", ["English", "Physical Ed & Art"], "Class 2-A"),
    ("Teacher 08 (Placeholder)", "PRIMARY", ["English", "EVS & General Science"], "Class 3-A"),
    ("Teacher 09 (Placeholder)", "PRIMARY", ["Mathematics", "Computer Basics"], "Class 4-A"),
    ("Teacher 10 (Placeholder)", "PRIMARY", ["Mathematics", "EVS & General Science"], "Class 5-A"),
    ("Teacher 11 (Placeholder)", "PRIMARY", ["Mathematics", "Physical Ed & Art", "Computer Basics"], None),
    ("Teacher 12 (Placeholder)", "PRIMARY", ["EVS & General Science", "Second Language"], None),
    ("Teacher 13 (Placeholder)", "PRIMARY", ["Second Language", "Physical Ed & Art"], None),
    ("Teacher 14 (Placeholder)", "PRIMARY", ["Computer Basics", "English", "Mathematics"], None),
    # --- MIDDLE (8 teachers: seq 15..22) ---
    ("Teacher 15 (Placeholder)", "MIDDLE", ["English", "History & Civics"], "Class 6-A"),
    ("Teacher 16 (Placeholder)", "MIDDLE", ["English", "Geography"], "Class 7-A"),
    ("Teacher 17 (Placeholder)", "MIDDLE", ["Mathematics", "Computer Science"], "Class 8-A"),
    ("Teacher 18 (Placeholder)", "MIDDLE", ["Mathematics", "General Science"], "Class 8-B"),
    ("Teacher 19 (Placeholder)", "MIDDLE", ["General Science", "Mathematics"], None),
    ("Teacher 20 (Placeholder)", "MIDDLE", ["General Science", "Geography"], None),
    ("Teacher 21 (Placeholder)", "MIDDLE", ["History & Civics", "English"], None),
    ("Teacher 22 (Placeholder)", "MIDDLE", ["Computer Science", "History & Civics", "Geography"], None),
    # --- SECONDARY (9 teachers: seq 23..31) ---
    ("Teacher 23 (Placeholder)", "SECONDARY", ["Mathematics", "Physics"], "Class 9-A"),
    ("Teacher 24 (Placeholder)", "SECONDARY", ["Mathematics", "Economics"], "Class 9-B"),
    ("Teacher 25 (Placeholder)", "SECONDARY", ["English", "History & Civics"], "Class 10-A"),
    ("Teacher 26 (Placeholder)", "SECONDARY", ["Physics", "Computer Science"], "Class 10-B"),
    ("Teacher 27 (Placeholder)", "SECONDARY", ["Chemistry", "Biology"], None),
    ("Teacher 28 (Placeholder)", "SECONDARY", ["Chemistry", "Physics"], None),
    ("Teacher 29 (Placeholder)", "SECONDARY", ["Biology", "Chemistry"], None),
    ("Teacher 30 (Placeholder)", "SECONDARY", ["History & Civics", "Geography", "Economics"], None),
    ("Teacher 31 (Placeholder)", "SECONDARY", ["Geography", "English", "Computer Science"], None),
    # --- SENIOR_SECONDARY (9 teachers: seq 32..40) ---
    ("Teacher 32 (Placeholder)", "SENIOR_SECONDARY", ["Mathematics", "Physics"], "Class 11-A"),
    ("Teacher 33 (Placeholder)", "SENIOR_SECONDARY", ["Economics", "Accountancy"], "Class 11-B"),
    ("Teacher 34 (Placeholder)", "SENIOR_SECONDARY", ["Physics", "Chemistry"], "Class 12-A"),
    ("Teacher 35 (Placeholder)", "SENIOR_SECONDARY", ["Accountancy", "Political Science"], "Class 12-B"),
    ("Teacher 36 (Placeholder)", "SENIOR_SECONDARY", ["Mathematics", "Computer Science"], None),
    ("Teacher 37 (Placeholder)", "SENIOR_SECONDARY", ["Chemistry", "Biology"], None),
    ("Teacher 38 (Placeholder)", "SENIOR_SECONDARY", ["Biology", "English"], None),
    ("Teacher 39 (Placeholder)", "SENIOR_SECONDARY", ["English", "Political Science", "Economics"], None),
    ("Teacher 40 (Placeholder)", "SENIOR_SECONDARY", ["Computer Science", "Accountancy", "Political Science"], None),
]

LAB_ROOM_BY_SUBJECT: dict[str, str] = {
    "Physics": "PHYSICS_LAB",
    "Chemistry": "CHEM_LAB",
    "Biology": "BIO_LAB",
    "Computer Science": "COMP_LAB",
}


def ensure_prototype_school_seeded(
    vault: VaultHandle,
    admin_session: SessionContext,
    registration_secret: str,
    year: int = 2026,
    default_teacher_password: str = "TeacherPass#2026",
    export_templates: bool = True,
) -> dict[str, Any]:
    """
    Idempotently populates the 40-teacher K-12 prototype roster, a complete
    conflict-free 960-slot Monday-Saturday (8 periods/day) timetable, and
    realistic syllabus accounting entries. If already seeded, returns current counts.
    """
    existing_teachers = vault.auth.list_teachers(admin_session, include_system_accounts=False)
    if len(existing_teachers) >= 40:
        return {
            "already_seeded": True,
            "teacher_count": len(existing_teachers),
            "teacher_ids": [t["teacher_id"] for t in existing_teachers],
        }

    minted_teachers: list[dict[str, Any]] = []
    for idx, (name, tier, subjects, homeroom) in enumerate(PLACEHOLDER_TEACHER_SPECS, start=1):
        tid = vault.auth.register_new_teacher(
            session=admin_session,
            admin_registration_secret=registration_secret,
            year=year,
            sequence_no=idx,
            full_name=name,
            role="TEACHER",
            grade_tier=tier,
            subjects=subjects,
            initial_password=default_teacher_password,
            homeroom_class=homeroom,
            max_daily_periods=6,
            is_placeholder=True,
        )
        minted_teachers.append(
            {
                "teacher_id": tid,
                "full_name": name,
                "grade_tier": tier,
                "subjects": subjects,
                "homeroom_class": homeroom,
            }
        )

    # Group teachers by grade_tier for fast conflict-free 8-period assignment
    by_tier: dict[str, list[dict[str, Any]]] = {}
    for t in minted_teachers:
        by_tier.setdefault(t["grade_tier"], []).append(t)

    rng = random.Random(20261127)
    timetable_entries: list[dict[str, Any]] = []
    busy_teacher: set[tuple[str, int, str]] = set()
    busy_lab: set[tuple[str, int, str]] = set()
    daily_teacher_load: dict[tuple[str, str], int] = {}

    for day_idx, day in enumerate(DAYS_OF_WEEK):
        # First assign Period 1 homeroom classes where possible so attendance is seamless
        for cls, tier, subj_pool in PROTOTYPE_SECTIONS:
            tier_teachers = by_tier[tier]
            for p in VALID_PERIODS:
                chosen_teacher: dict[str, Any] | None = None
                chosen_subj: str | None = None

                # Prefer homeroom teacher in Period 1
                if p == 1:
                    for t in tier_teachers:
                        if (
                            t["homeroom_class"] == cls
                            and (day, p, t["teacher_id"]) not in busy_teacher
                        ):
                            chosen_teacher = t
                            chosen_subj = next(
                                (s for s in t["subjects"] if s in subj_pool), t["subjects"][0]
                            )
                            break

                # Otherwise rotate subjects & least-loaded free tier teachers
                if chosen_teacher is None:
                    rotated_subjs = subj_pool[(p + day_idx) % len(subj_pool) :] + subj_pool[
                        : (p + day_idx) % len(subj_pool)
                    ]
                    candidates: list[tuple[int, dict[str, Any], str]] = []
                    for s in rotated_subjs:
                        for t in tier_teachers:
                            tid = t["teacher_id"]
                            if s in t["subjects"] and (day, p, tid) not in busy_teacher:
                                load = daily_teacher_load.get((day, tid), 0)
                                if load < 6:
                                    candidates.append((load, t, s))
                    if candidates:
                        candidates.sort(key=lambda item: (item[0], rng.random()))
                        _, chosen_teacher, chosen_subj = candidates[0]
                    else:
                        # Fallback to any free teacher in same tier
                        free_any = [
                            t
                            for t in tier_teachers
                            if (day, p, t["teacher_id"]) not in busy_teacher
                            and daily_teacher_load.get((day, t["teacher_id"]), 0) < 6
                        ]
                        chosen_teacher = min(
                            free_any,
                            key=lambda t: daily_teacher_load.get((day, t["teacher_id"]), 0),
                        )
                        chosen_subj = next(
                            (s for s in chosen_teacher["subjects"] if s in subj_pool),
                            subj_pool[0],
                        )

                assert chosen_teacher is not None and chosen_subj is not None
                tid = chosen_teacher["teacher_id"]

                # Assign shared lab room on Secondary/Senior Secondary afternoon practicals if free
                room = "CLASSROOM"
                is_double = False
                if tier in ("SECONDARY", "SENIOR_SECONDARY") and chosen_subj in LAB_ROOM_BY_SUBJECT and p in (5, 6):
                    cand_lab = LAB_ROOM_BY_SUBJECT[chosen_subj]
                    if (day, p, cand_lab) not in busy_lab:
                        room = cand_lab
                        busy_lab.add((day, p, cand_lab))
                        is_double = True

                busy_teacher.add((day, p, tid))
                daily_teacher_load[(day, tid)] = daily_teacher_load.get((day, tid), 0) + 1
                timetable_entries.append(
                    {
                        "day_of_week": day,
                        "period_no": p,
                        "class_section": cls,
                        "grade_tier": tier,
                        "subject": chosen_subj,
                        "teacher_id": tid,
                        "room_resource": room,
                        "is_double_lab": is_double,
                        "total_sessional_periods": 48,
                    }
                )

    slots_loaded = vault.ledger.assign_regular_periods_bulk(admin_session, timetable_entries)

    # Seed realistic syllabus completion progress across class-subject pairs:
    # - ~10% of pairs at 100% completed with authorized_reallocation = True (ready donor pool)
    # - Remaining pairs distributed between 58% and 92% (realistic mid/late-term progress)
    distinct_pairs: list[tuple[str, str, str]] = sorted(
        {(e["teacher_id"], e["class_section"], e["subject"]) for e in timetable_entries}
    )
    authorized_donors_seeded = 0
    bulk_declarations: list[dict[str, Any]] = []
    for idx, (tid, cls, subj) in enumerate(distinct_pairs):
        if idx % 9 == 0:
            bulk_declarations.append(
                {
                    "teacher_id": tid,
                    "class_section": cls,
                    "subject": subj,
                    "syllabus_percent": 100,
                    "authorize_reallocation": True,
                    "remaining_sessional_periods": 6,
                }
            )
            authorized_donors_seeded += 1
        else:
            pct = 60 + ((idx * 7) % 34)  # 60% .. 93%
            bulk_declarations.append(
                {
                    "teacher_id": tid,
                    "class_section": cls,
                    "subject": subj,
                    "syllabus_percent": pct,
                    "authorize_reallocation": False,
                }
            )
    vault.ledger.declare_syllabus_status_bulk(admin_session, bulk_declarations)

    if export_templates:
        export_csv_templates(minted_teachers, timetable_entries)

    return {
        "already_seeded": False,
        "teacher_count": len(minted_teachers),
        "slots_loaded": slots_loaded,
        "authorized_donors_seeded": authorized_donors_seeded,
        "teacher_ids": [t["teacher_id"] for t in minted_teachers],
    }


def export_csv_templates(
    teachers: list[dict[str, Any]],
    timetable_entries: list[dict[str, Any]],
    out_dir: Path = TEMPLATES_DIR,
) -> tuple[Path, Path]:
    """
    Writes clean CSV spreadsheets (teachers_template.csv & routine_template.csv)
    that school administrators can edit in Excel with real names/routines and
    re-import via data_importer.py.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    teachers_csv = out_dir / "teachers_template.csv"
    routine_csv = out_dir / "routine_template.csv"

    with teachers_csv.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(
            ["sequence_no", "teacher_id", "full_name", "grade_tier", "subjects_semicolon_separated", "homeroom_class", "max_daily_periods"]
        )
        for idx, t in enumerate(teachers, start=1):
            writer.writerow(
                [
                    idx,
                    t["teacher_id"],
                    t["full_name"],
                    t["grade_tier"],
                    ";".join(t["subjects"]),
                    t["homeroom_class"] or "",
                    6,
                ]
            )

    with routine_csv.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(
            ["day_of_week", "period_no", "class_section", "grade_tier", "subject", "teacher_id", "room_resource", "is_double_lab"]
        )
        for e in timetable_entries:
            writer.writerow(
                [
                    e["day_of_week"],
                    e["period_no"],
                    e["class_section"],
                    e["grade_tier"],
                    e["subject"],
                    e["teacher_id"],
                    e["room_resource"],
                    1 if e["is_double_lab"] else 0,
                ]
            )

    return teachers_csv, routine_csv
