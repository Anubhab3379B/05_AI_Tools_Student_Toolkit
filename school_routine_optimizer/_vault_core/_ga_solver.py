"""
_vault_core/_ga_solver.py
Specialized Genetic Algorithm with MRV (Most-Constrained-First) hard-constraint
repair for 8-period daily multi-absentee substitution, syllabus catch-up matching,
authorized syllabus-completion transfers, mutual swaps, and late-arrival rollback.
"""

from __future__ import annotations

import datetime
import json
import random
from dataclasses import dataclass
from typing import Any

from . import VaultAccessError, _CapabilityToken
from ._auth_gate import SessionContext, require_permission
from ._ledger_chain import DAYS_OF_WEEK, VALID_PERIODS

ADJACENT_TIERS: dict[str, set[str]] = {
    "PRE_PRIMARY": {"PRIMARY"},
    "PRIMARY": {"PRE_PRIMARY", "MIDDLE"},
    "MIDDLE": {"PRIMARY", "SECONDARY"},
    "SECONDARY": {"MIDDLE", "SENIOR_SECONDARY"},
    "SENIOR_SECONDARY": {"SECONDARY"},
}

EXTREME_MISMATCH_PAIRS: set[tuple[str, str]] = {
    ("PRE_PRIMARY", "SECONDARY"),
    ("PRE_PRIMARY", "SENIOR_SECONDARY"),
    ("SECONDARY", "PRE_PRIMARY"),
    ("SENIOR_SECONDARY", "PRE_PRIMARY"),
    ("PRIMARY", "SENIOR_SECONDARY"),
    ("SENIOR_SECONDARY", "PRIMARY"),
}

TIER_IMPORTANCE_WEIGHT: dict[str, int] = {
    "SENIOR_SECONDARY": 5,
    "SECONDARY": 4,
    "PRE_PRIMARY": 3,  # Young children cannot be left unsupervised
    "PRIMARY": 2,
    "MIDDLE": 1,
}


@dataclass
class AbsentSlot:
    period_no: int
    class_section: str
    grade_tier: str
    subject: str
    room_resource: str
    is_double_lab: bool
    absent_teacher_id: str
    absence_reason: str


class _GeneticSubstitutionSolver:
    def __init__(self, token: _CapabilityToken, expected_sig: str, ledger: Any) -> None:
        self._badge = token.claim_slot("solver", expected_sig)
        self._ledger = ledger
        self._auth_gate: Any = None
        self._ring_manifest: dict[str, str] | None = None

    def bind_auth_gate(self, auth_gate: Any, ring_manifest: dict[str, str]) -> None:
        if ring_manifest.get("solver") != self._badge:
            raise VaultAccessError("Ring manifest mismatch on _GeneticSubstitutionSolver.")
        self._auth_gate = auth_gate
        self._ring_manifest = dict(ring_manifest)

    def _validate_date_and_day(self, date_str: str, day_of_week: str) -> datetime.date:
        if day_of_week not in DAYS_OF_WEEK:
            raise ValueError(f"Invalid day_of_week '{day_of_week}'. Expected one of {DAYS_OF_WEEK}.")
        try:
            return datetime.date.fromisoformat(date_str)
        except ValueError as exc:
            raise ValueError(f"date_str '{date_str}' must be ISO YYYY-MM-DD.") from exc

    def _load_school_state(
        self,
        date_str: str,
        day_of_week: str,
        full_absent_ids: set[str],
        partial_absent_map: dict[str, set[int]],
    ) -> dict[str, Any]:
        conn = self._ledger._conn

        # 1. Load all active teachers
        all_teachers: dict[str, dict[str, Any]] = {}
        for row in conn.execute("SELECT * FROM users WHERE role = 'TEACHER' AND active = 1"):
            tid = row["teacher_id"]
            all_teachers[tid] = {
                "teacher_id": tid,
                "full_name": row["full_name"],
                "grade_tier": row["grade_tier"],
                "subjects": set(json.loads(row["subjects_json"])),
                "homeroom_class": row["homeroom_class"],
                "max_daily_periods": int(row["max_daily_periods"]),
            }

        # Candidate teachers are those NOT absent for the full day
        candidate_teachers = {
            tid: info for tid, info in all_teachers.items() if tid not in full_absent_ids
        }

        # 2. Map busy periods per candidate teacher on target day
        busy_periods: dict[str, set[int]] = {tid: set() for tid in candidate_teachers}
        for row in conn.execute(
            "SELECT teacher_id, period_no FROM master_timetable WHERE day_of_week = ?",
            (day_of_week,),
        ):
            tid = row["teacher_id"]
            p = int(row["period_no"])
            if tid in busy_periods:
                # If partially absent in period p, they are NOT teaching that regular class,
                # instead we mark them unavailable in p below so they can't substitute either.
                busy_periods[tid].add(p)

        # Mark partial-absence periods as unavailable for substitution as well
        for tid, p_set in partial_absent_map.items():
            if tid in busy_periods:
                busy_periods[tid].update(p_set)

        # Also incorporate pre-existing non-absence swaps (SYLLABUS_SWAP / MUTUAL_SWAP) on date_str
        covered_by_swap: set[tuple[int, str]] = set()
        for row in conn.execute(
            """
            SELECT period_no, class_section, absent_teacher_id, assigned_teacher_id, absence_reason
            FROM substitutions
            WHERE date_str = ? AND absence_reason IN ('SYLLABUS_DONATION', 'MUTUAL_SWAP')
            """,
            (date_str,),
        ):
            p = int(row["period_no"])
            recipient = row["assigned_teacher_id"]
            donor = row["absent_teacher_id"]
            recipient_unavail = (
                recipient in full_absent_ids or p in partial_absent_map.get(recipient, set())
            )
            if not recipient_unavail:
                covered_by_swap.add((p, row["class_section"]))
                if recipient in busy_periods:
                    busy_periods[recipient].add(p)
                # Donor was released from teaching this period!
                if donor in busy_periods and p not in partial_absent_map.get(donor, set()):
                    busy_periods[donor].discard(p)

        # 3. Rolling 30-day substitution counts for equitable workload distribution
        target_date = datetime.date.fromisoformat(date_str)
        window_start = (target_date - datetime.timedelta(days=30)).isoformat()
        recent_subs: dict[str, int] = {tid: 0 for tid in candidate_teachers}
        for row in conn.execute(
            """
            SELECT assigned_teacher_id, COUNT(*) AS cnt
            FROM substitutions
            WHERE date_str >= ? AND date_str < ?
              AND absence_reason IN ('ABSENT', 'PARTIAL_LEAVE')
              AND assigned_teacher_id != 'UNASSIGNED'
            GROUP BY assigned_teacher_id
            """,
            (window_start, date_str),
        ):
            tid = row["assigned_teacher_id"]
            if tid in recent_subs:
                recent_subs[tid] = int(row["cnt"])

        # 4. Load syllabus catch-up needs per class_section:
        #    Maps (class_section, teacher_id) -> lowest incomplete syllabus entry
        catchup_by_class_teacher: dict[tuple[str, str], dict[str, Any]] = {}
        for row in conn.execute(
            """
            SELECT teacher_id, class_section, subject, syllabus_percent
            FROM syllabus_ledger
            WHERE is_completed = 0 AND syllabus_percent < 100
            """
        ):
            key = (row["class_section"], row["teacher_id"])
            pct = int(row["syllabus_percent"])
            if key not in catchup_by_class_teacher or pct < catchup_by_class_teacher[key]["pct"]:
                catchup_by_class_teacher[key] = {
                    "subject": row["subject"],
                    "pct": pct,
                }

        # 5. Collect all teaching slots orphaned by full-day or partial-day absences
        absent_slots: list[AbsentSlot] = []
        for row in conn.execute(
            """
            SELECT period_no, class_section, grade_tier, subject,
                   room_resource, is_double_lab, teacher_id
            FROM master_timetable
            WHERE day_of_week = ?
            ORDER BY period_no ASC, class_section ASC
            """,
            (day_of_week,),
        ):
            tid = row["teacher_id"]
            p = int(row["period_no"])
            cls = row["class_section"]
            if (p, cls) in covered_by_swap:
                continue

            if tid in full_absent_ids:
                absent_slots.append(
                    AbsentSlot(
                        period_no=p,
                        class_section=cls,
                        grade_tier=row["grade_tier"],
                        subject=row["subject"],
                        room_resource=row["room_resource"],
                        is_double_lab=bool(row["is_double_lab"]),
                        absent_teacher_id=tid,
                        absence_reason="ABSENT",
                    )
                )
            elif p in partial_absent_map.get(tid, set()):
                absent_slots.append(
                    AbsentSlot(
                        period_no=p,
                        class_section=cls,
                        grade_tier=row["grade_tier"],
                        subject=row["subject"],
                        room_resource=row["room_resource"],
                        is_double_lab=bool(row["is_double_lab"]),
                        absent_teacher_id=tid,
                        absence_reason="PARTIAL_LEAVE",
                    )
                )

        return {
            "teachers": candidate_teachers,
            "busy_periods": busy_periods,
            "recent_subs": recent_subs,
            "catchup_by_class_teacher": catchup_by_class_teacher,
            "absent_slots": absent_slots,
        }

    def _score_assignment(
        self, slot: AbsentSlot, tid: str, state: dict[str, Any]
    ) -> tuple[int, str, str]:
        if tid == "UNASSIGNED":
            p1_pen = -300 if slot.period_no == 1 else 0
            return -1000 + p1_pen, "Unassigned - Principal Override Needed", "UNASSIGNED"

        t_info = state["teachers"][tid]
        t_tier = t_info["grade_tier"]
        exact_subject = slot.subject in t_info["subjects"]
        exact_tier = t_tier == slot.grade_tier
        adj_tier = t_tier in ADJACENT_TIERS.get(slot.grade_tier, set())
        catchup_info = state["catchup_by_class_teacher"].get((slot.class_section, tid))

        if exact_subject and exact_tier:
            score = 115
            label = f"Priority 1: Exact Subject ({slot.subject}) & Tier Specialist"
            code = "SUBJECT_SUB"
        elif exact_subject and adj_tier:
            score = 90
            label = f"Priority 2: Cross-Tier {slot.subject} Specialist ({t_tier})"
            code = "SUBJECT_SUB"
        elif catchup_info is not None:
            lag_bonus = max(0, (100 - catchup_info["pct"]) // 5)
            score = 78 + lag_bonus
            label = (
                f"Priority 3: Class Syllabus Catch-Up "
                f"({catchup_info['subject']} at {catchup_info['pct']}%)"
            )
            code = "SYLLABUS_CATCHUP"
        elif exact_tier:
            homeroom_bonus = (
                15 if slot.period_no == 1 and t_info.get("homeroom_class") == slot.class_section else 0
            )
            score = 45 + homeroom_bonus
            label = f"Priority 4A: Same-Tier Supervision ({t_tier})"
            code = "TIER_SUPERVISION"
        elif adj_tier:
            score = 22
            label = f"Priority 4B: Adjacent-Tier Admin Cover ({t_tier})"
            code = "ADMIN_DISCRETION"
        else:
            mismatch_pen = -30 if (t_tier, slot.grade_tier) in EXTREME_MISMATCH_PAIRS else 0
            score = 5 + mismatch_pen
            label = f"Priority 4C: General Emergency Cover ({t_tier})"
            code = "ADMIN_DISCRETION"

        # Rolling 30-day fairness penalty (-8 pts per recent substitution)
        score -= 8 * state["recent_subs"].get(tid, 0)
        return score, label, code

    def _effective_daily_load(
        self,
        tid: str,
        state: dict[str, Any],
        partial_absent_map: dict[str, set[int]],
    ) -> int:
        """Actual teaching periods today (excluding periods where teacher was on partial leave)."""
        busy = state["busy_periods"][tid]
        leave_p = partial_absent_map.get(tid, set())
        return len(busy - leave_p)

    def _repair_chromosome(
        self,
        chromosome: list[str],
        slots: list[AbsentSlot],
        candidate_pools: list[list[str]],
        repair_order: list[int],
        state: dict[str, Any],
        partial_absent_map: dict[str, set[int]],
        override_max_daily: int | None,
    ) -> list[str]:
        """
        Enforces hard constraints in Most-Constrained-First (MRV) order so scarce
        Senior Secondary / Lab specialists aren't consumed by flexible lower slots:
          1. Zero same-period double-bookings.
          2. Per-teacher max_daily_periods cap respected.
        """
        used_in_period: dict[int, set[str]] = {}
        daily_load: dict[str, int] = {
            tid: self._effective_daily_load(tid, state, partial_absent_map)
            for tid in state["teachers"]
        }
        repaired = list(chromosome)

        for idx in repair_order:
            tid = repaired[idx]
            p = slots[idx].period_no
            used_in_period.setdefault(p, set())

            def _is_valid(cand: str) -> bool:
                if cand == "UNASSIGNED":
                    return False
                cap = (
                    override_max_daily
                    if override_max_daily is not None
                    else state["teachers"][cand]["max_daily_periods"]
                )
                return cand not in used_in_period[p] and daily_load.get(cand, 0) < cap

            if not _is_valid(tid):
                alternatives = [c for c in candidate_pools[idx] if _is_valid(c)]
                if alternatives:
                    repaired[idx] = max(
                        alternatives,
                        key=lambda c: self._score_assignment(slots[idx], c, state)[0],
                    )
                else:
                    repaired[idx] = "UNASSIGNED"

            chosen = repaired[idx]
            if chosen != "UNASSIGNED":
                used_in_period[p].add(chosen)
                daily_load[chosen] = daily_load.get(chosen, 0) + 1

        return repaired

    def _fitness(
        self,
        chromosome: list[str],
        slots: list[AbsentSlot],
        double_block_pairs: list[tuple[int, int]],
        state: dict[str, Any],
        partial_absent_map: dict[str, set[int]],
    ) -> int:
        total = 0
        assigned_periods: dict[str, set[int]] = {
            tid: set(periods - partial_absent_map.get(tid, set()))
            for tid, periods in state["busy_periods"].items()
        }
        subs_today_count: dict[str, int] = {}

        for idx, tid in enumerate(chromosome):
            pts, _, _ = self._score_assignment(slots[idx], tid, state)
            total += pts
            if tid != "UNASSIGNED":
                assigned_periods[tid].add(slots[idx].period_no)
                subs_today_count[tid] = subs_today_count.get(tid, 0) + 1

        # Double-period practical continuity bonus: keep same specialist for P & P+1
        for i1, i2 in double_block_pairs:
            if chromosome[i1] != "UNASSIGNED" and chromosome[i1] == chromosome[i2]:
                total += 28

        # Spread multiple morning substitutions across available staff
        for tid, cnt in subs_today_count.items():
            if cnt > 1:
                total -= 15 * (cnt - 1)

        # Consecutive teaching burnout penalty across the 8-period day
        for tid, periods in assigned_periods.items():
            sorted_p = sorted(periods)
            streak = 1
            for i in range(1, len(sorted_p)):
                if sorted_p[i] == sorted_p[i - 1] + 1:
                    streak += 1
                    if streak == 4:
                        total -= 40
                    elif streak >= 5:
                        total -= 85
                else:
                    streak = 1

        return total

    @require_permission({"ADMIN", "CREATOR"})
    def optimize_daily_substitutions(
        self,
        session: SessionContext,
        date_str: str,
        day_of_week: str,
        absent_teacher_ids: list[str],
        partial_absences: dict[str, list[int]] | None = None,
        max_daily_periods: int | None = None,
        pop_size: int = 64,
        generations: int = 85,
        seed: int = 2026,
    ) -> list[dict[str, Any]]:
        """
        Runs the specialized Genetic Algorithm to allocate substitutes for all n
        absent (and partially absent) teachers simultaneously across the 8-period day.
        """
        self._validate_date_and_day(date_str, day_of_week)

        full_absent_set: set[str] = set()
        for raw_tid in absent_teacher_ids:
            tid = raw_tid.strip().upper()
            if not self._auth_gate.verify_unique_id_checksum(tid):
                raise VaultAccessError(f"Invalid absent Teacher ID checksum: '{raw_tid}'.")
            if self._ledger.get_user_raw(tid) is None:
                raise KeyError(f"Absent Teacher ID '{tid}' does not exist in roster.")
            full_absent_set.add(tid)

        partial_map: dict[str, set[int]] = {}
        if partial_absences:
            for raw_tid, p_list in partial_absences.items():
                tid = raw_tid.strip().upper()
                if not self._auth_gate.verify_unique_id_checksum(tid):
                    raise VaultAccessError(f"Invalid partial-absent Teacher ID: '{raw_tid}'.")
                if self._ledger.get_user_raw(tid) is None:
                    raise KeyError(f"Teacher ID '{tid}' does not exist in roster.")
                if tid in full_absent_set:
                    continue
                valid_ps = {int(p) for p in p_list if int(p) in VALID_PERIODS}
                if valid_ps:
                    partial_map[tid] = valid_ps

        conn = self._ledger._conn
        # Reverse any prior SYLLABUS_CATCHUP credits on this date before clearing prior ABSENT runs
        prior_catchups = conn.execute(
            """
            SELECT class_section, assigned_teacher_id, subject
            FROM substitutions
            WHERE date_str = ?
              AND absence_reason IN ('ABSENT', 'PARTIAL_LEAVE')
              AND allocation_code = 'SYLLABUS_CATCHUP'
            """,
            (date_str,),
        ).fetchall()
        for pc in prior_catchups:
            catchup_subj = pc["subject"].split(" (Catch-Up")[0]
            conn.execute(
                """
                UPDATE syllabus_ledger
                SET received_periods = MAX(0, received_periods - 1)
                WHERE teacher_id = ? AND class_section = ? AND subject = ?
                """,
                (pc["assigned_teacher_id"], pc["class_section"], catchup_subj),
            )

        # Clear prior ABSENT / PARTIAL_LEAVE entries on this date so re-runs stay clean
        conn.execute(
            """
            DELETE FROM substitutions
            WHERE date_str = ? AND absence_reason IN ('ABSENT', 'PARTIAL_LEAVE')
            """,
            (date_str,),
        )
        conn.commit()

        state = self._load_school_state(date_str, day_of_week, full_absent_set, partial_map)
        slots: list[AbsentSlot] = state["absent_slots"]
        if not slots:
            self._ledger.append_audit(
                session.actor_id,
                "RUN_GA_SUBSTITUTION",
                {
                    "date_str": date_str,
                    "day_of_week": day_of_week,
                    "absent_teacher_ids": sorted(full_absent_set),
                    "total_slots_resolved": 0,
                },
            )
            return []

        # Build pre-filtered feasibility pools per absent slot
        candidate_pools: list[list[str]] = []
        for slot in slots:
            free_teachers: list[str] = []
            for tid, busy in state["busy_periods"].items():
                cap = (
                    max_daily_periods
                    if max_daily_periods is not None
                    else state["teachers"][tid]["max_daily_periods"]
                )
                eff_load = self._effective_daily_load(tid, state, partial_map)
                if slot.period_no not in busy and eff_load < cap:
                    free_teachers.append(tid)

            free_teachers.sort(
                key=lambda t: self._score_assignment(slot, t, state)[0], reverse=True
            )
            candidate_pools.append(free_teachers if free_teachers else ["UNASSIGNED"])

        # Compute Most-Constrained-First (MRV) repair order
        repair_order = sorted(
            range(len(slots)),
            key=lambda i: (
                len(candidate_pools[i]) if candidate_pools[i] != ["UNASSIGNED"] else 999,
                0 if slots[i].period_no == 1 else 1,
                -TIER_IMPORTANCE_WEIGHT.get(slots[i].grade_tier, 1),
                slots[i].period_no,
            ),
        )

        # Detect consecutive double-period blocks (e.g., 2-period Science/CS Labs)
        double_block_pairs: list[tuple[int, int]] = []
        for i in range(len(slots)):
            for j in range(i + 1, len(slots)):
                if (
                    slots[i].class_section == slots[j].class_section
                    and slots[i].subject == slots[j].subject
                    and abs(slots[i].period_no - slots[j].period_no) == 1
                ):
                    double_block_pairs.append((i, j))

        rng = random.Random(seed)
        population: list[list[str]] = []

        # Seed #1: Pure heuristic MRV-repaired chromosome
        heuristic_seed = [pool[0] for pool in candidate_pools]
        population.append(
            self._repair_chromosome(
                heuristic_seed,
                slots,
                candidate_pools,
                repair_order,
                state,
                partial_map,
                max_daily_periods,
            )
        )

        # Remaining population: Guided top-k sampling + randomized exploration
        while len(population) < pop_size:
            raw_chrom = [
                rng.choice(pool[: min(8, len(pool))]) if rng.random() < 0.7 else rng.choice(pool)
                for pool in candidate_pools
            ]
            population.append(
                self._repair_chromosome(
                    raw_chrom,
                    slots,
                    candidate_pools,
                    repair_order,
                    state,
                    partial_map,
                    max_daily_periods,
                )
            )

        elite_count = max(2, pop_size // 10)
        tourney_k = min(3, pop_size)

        for _ in range(generations):
            scored = sorted(
                (
                    (
                        self._fitness(ch, slots, double_block_pairs, state, partial_map),
                        ch,
                    )
                    for ch in population
                ),
                key=lambda x: x[0],
                reverse=True,
            )
            next_gen = [ch for _, ch in scored[:elite_count]]

            while len(next_gen) < pop_size:
                p1 = max(rng.sample(scored, tourney_k), key=lambda x: x[0])[1]
                p2 = max(rng.sample(scored, tourney_k), key=lambda x: x[0])[1]
                child = [
                    p1[i] if rng.random() < 0.5 else p2[i] for i in range(len(slots))
                ]
                for i in range(len(slots)):
                    if rng.random() < 0.20 and len(candidate_pools[i]) > 1:
                        top_slice = candidate_pools[i][: min(6, len(candidate_pools[i]))]
                        child[i] = rng.choice(top_slice)
                next_gen.append(
                    self._repair_chromosome(
                        child,
                        slots,
                        candidate_pools,
                        repair_order,
                        state,
                        partial_map,
                        max_daily_periods,
                    )
                )
            population = next_gen

        best_chromosome = max(
            population,
            key=lambda ch: self._fitness(ch, slots, double_block_pairs, state, partial_map),
        )

        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        results: list[dict[str, Any]] = []

        for idx, slot in enumerate(slots):
            assigned_tid = best_chromosome[idx]
            pts, priority_label, alloc_code = self._score_assignment(slot, assigned_tid, state)
            assigned_name = (
                state["teachers"][assigned_tid]["full_name"]
                if assigned_tid in state["teachers"]
                else "UNASSIGNED"
            )
            display_subject = slot.subject
            if alloc_code == "SYLLABUS_CATCHUP":
                catchup_info = state["catchup_by_class_teacher"].get(
                    (slot.class_section, assigned_tid)
                )
                if catchup_info:
                    display_subject = f"{catchup_info['subject']} (Catch-Up for {slot.subject})"
                    conn.execute(
                        """
                        UPDATE syllabus_ledger
                        SET received_periods = received_periods + 1, updated_at = ?
                        WHERE teacher_id = ? AND class_section = ? AND subject = ?
                        """,
                        (now_iso, assigned_tid, slot.class_section, catchup_info["subject"]),
                    )

            conn.execute(
                """
                INSERT OR REPLACE INTO substitutions
                (date_str, day_of_week, period_no, class_section, subject, room_resource,
                 absent_teacher_id, assigned_teacher_id, priority_label,
                 allocation_code, absence_reason, fitness_score, approved_by, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    date_str,
                    day_of_week,
                    slot.period_no,
                    slot.class_section,
                    display_subject,
                    slot.room_resource,
                    slot.absent_teacher_id,
                    assigned_tid,
                    priority_label,
                    alloc_code,
                    slot.absence_reason,
                    pts,
                    session.actor_id,
                    now_iso,
                ),
            )
            results.append(
                {
                    "date_str": date_str,
                    "day_of_week": day_of_week,
                    "period_no": slot.period_no,
                    "class_section": slot.class_section,
                    "grade_tier": slot.grade_tier,
                    "subject": display_subject,
                    "room_resource": slot.room_resource,
                    "absent_teacher_id": slot.absent_teacher_id,
                    "assigned_teacher_id": assigned_tid,
                    "assigned_teacher_name": assigned_name,
                    "priority_label": priority_label,
                    "allocation_code": alloc_code,
                    "absence_reason": slot.absence_reason,
                    "fitness_score": pts,
                }
            )

        conn.commit()
        self._ledger.append_audit(
            session.actor_id,
            "RUN_GA_SUBSTITUTION",
            {
                "date_str": date_str,
                "day_of_week": day_of_week,
                "absent_teacher_ids": sorted(full_absent_set),
                "partial_absences": {k: sorted(v) for k, v in sorted(partial_map.items())},
                "total_slots_resolved": len(results),
            },
        )
        return results

    @require_permission({"TEACHER", "ADMIN", "CREATOR"})
    def find_recommended_syllabus_transfers(
        self,
        session: SessionContext,
        date_str: str,
        day_of_week: str,
    ) -> list[dict[str, Any]]:
        """
        Finds ready-to-execute syllabus period transfers on day_of_week where:
          1. Donor teacher in class_section has 100% completed syllabus, authorized
             reallocation, remaining_sessional_periods > 0, and is present.
          2. Recipient teacher teaches another subject in that SAME class_section,
             has syllabus_percent < 100, and is completely free during that period.
        """
        self._validate_date_and_day(date_str, day_of_week)
        conn = self._ledger._conn

        # Busy teachers on day_of_week (master + existing date_str substitutions)
        busy: set[tuple[str, int]] = set()
        absent_today: set[tuple[str, int]] = set()
        occupied_slots: set[tuple[int, str]] = set()
        for r in conn.execute(
            "SELECT teacher_id, period_no FROM master_timetable WHERE day_of_week = ?",
            (day_of_week,),
        ):
            busy.add((r["teacher_id"], int(r["period_no"])))
        for r in conn.execute(
            "SELECT absent_teacher_id, assigned_teacher_id, period_no, class_section FROM substitutions WHERE date_str = ?",
            (date_str,),
        ):
            p = int(r["period_no"])
            absent_today.add((r["absent_teacher_id"], p))
            busy.add((r["assigned_teacher_id"], p))
            occupied_slots.add((p, r["class_section"]))

        # Donor scheduled slots
        donor_slots = conn.execute(
            """
            SELECT m.period_no, m.class_section, m.grade_tier, m.subject AS donor_subject,
                   m.teacher_id AS donor_id, u.full_name AS donor_name,
                   s.remaining_sessional_periods
            FROM master_timetable m
            JOIN syllabus_ledger s
              ON s.teacher_id = m.teacher_id
             AND s.class_section = m.class_section
             AND s.subject = m.subject
            JOIN users u ON u.teacher_id = m.teacher_id
            WHERE m.day_of_week = ?
              AND s.is_completed = 1
              AND s.authorized_reallocation = 1
              AND s.remaining_sessional_periods > 0
            ORDER BY m.period_no ASC
            """,
            (day_of_week,),
        ).fetchall()

        recommendations: list[dict[str, Any]] = []
        for ds in donor_slots:
            p = int(ds["period_no"])
            if (ds["donor_id"], p) in absent_today or (p, ds["class_section"]) in occupied_slots:
                continue
            if self._ledger.is_exam_blackout_raw(date_str, ds["grade_tier"]):
                continue

            lagging_candidates = conn.execute(
                """
                SELECT s.teacher_id, u.full_name, s.subject, s.syllabus_percent
                FROM syllabus_ledger s
                JOIN users u ON u.teacher_id = s.teacher_id
                WHERE s.class_section = ?
                  AND s.is_completed = 0
                  AND s.syllabus_percent < 100
                  AND u.active = 1
                ORDER BY s.syllabus_percent ASC
                """,
                (ds["class_section"],),
            ).fetchall()

            for cand in lagging_candidates:
                rtid = cand["teacher_id"]
                if (rtid, p) not in busy and (rtid, p) not in absent_today:
                    recommendations.append(
                        {
                            "date_str": date_str,
                            "day_of_week": day_of_week,
                            "period_no": p,
                            "class_section": ds["class_section"],
                            "donor_teacher_id": ds["donor_id"],
                            "donor_name": ds["donor_name"],
                            "donor_subject": ds["donor_subject"],
                            "donor_remaining_periods": int(ds["remaining_sessional_periods"]),
                            "recipient_teacher_id": rtid,
                            "recipient_name": cand["full_name"],
                            "recipient_subject": cand["subject"],
                            "recipient_syllabus_percent": int(cand["syllabus_percent"]),
                        }
                    )
        return recommendations

    @require_permission({"ADMIN", "CREATOR"})
    def execute_syllabus_period_transfer(
        self,
        session: SessionContext,
        date_str: str,
        day_of_week: str,
        period_no: int,
        class_section: str,
        donor_teacher_id: str,
        donor_subject: str,
        recipient_teacher_id: str,
        recipient_subject: str,
    ) -> dict[str, Any]:
        """
        Transfers a scheduled sessional period from an authorized 100%-completed
        teacher (decrementing remaining_sessional_periods) to another teacher of
        that class-section who needs extra classes to complete their syllabus.
        """
        self._validate_date_and_day(date_str, day_of_week)
        if period_no not in VALID_PERIODS:
            raise ValueError(f"Invalid period_no {period_no} (must be 1..8).")

        conn = self._ledger._conn
        sched = conn.execute(
            """
            SELECT * FROM master_timetable
            WHERE day_of_week = ? AND period_no = ? AND class_section = ?
            """,
            (day_of_week, period_no, class_section),
        ).fetchone()
        if not sched or sched["teacher_id"] != donor_teacher_id or sched["subject"] != donor_subject:
            raise ValueError(
                f"{donor_teacher_id} is not scheduled for {donor_subject} in {class_section} on {day_of_week} P{period_no}."
            )

        blackout_reason = self._ledger.is_exam_blackout_raw(date_str, sched["grade_tier"])
        if blackout_reason:
            raise VaultAccessError(
                f"Syllabus period transfers are locked on {date_str} due to: {blackout_reason}."
            )

        donor_row = conn.execute(
            """
            SELECT * FROM syllabus_ledger
            WHERE teacher_id = ? AND class_section = ? AND subject = ?
            """,
            (donor_teacher_id, class_section, donor_subject),
        ).fetchone()
        if (
            not donor_row
            or not donor_row["is_completed"]
            or not donor_row["authorized_reallocation"]
        ):
            raise VaultAccessError(
                f"Donor {donor_teacher_id} has not completed and authorized {donor_subject} in {class_section}."
            )
        if int(donor_row["remaining_sessional_periods"]) <= 0:
            raise VaultAccessError(
                f"Donor {donor_teacher_id} has 0 remaining sessional periods left to donate in {class_section}."
            )

        # Ensure recipient is completely free in both master_timetable and same-day substitutions
        master_clash = conn.execute(
            """
            SELECT class_section FROM master_timetable
            WHERE day_of_week = ? AND period_no = ? AND teacher_id = ?
            """,
            (day_of_week, period_no, recipient_teacher_id),
        ).fetchone()
        if master_clash:
            raise ValueError(
                f"Recipient {recipient_teacher_id} already teaches {master_clash['class_section']} on {day_of_week} P{period_no}."
            )

        sub_clash = conn.execute(
            """
            SELECT class_section FROM substitutions
            WHERE date_str = ? AND period_no = ?
              AND (assigned_teacher_id = ? OR absent_teacher_id = ?)
            """,
            (date_str, period_no, recipient_teacher_id, recipient_teacher_id),
        ).fetchone()
        if sub_clash:
            raise ValueError(
                f"Recipient {recipient_teacher_id} is unavailable on {date_str} P{period_no} ({sub_clash['class_section']})."
            )

        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        conn.execute(
            """
            UPDATE syllabus_ledger
            SET donated_periods = donated_periods + 1,
                remaining_sessional_periods = remaining_sessional_periods - 1,
                updated_at = ?
            WHERE teacher_id = ? AND class_section = ? AND subject = ?
            """,
            (now_iso, donor_teacher_id, class_section, donor_subject),
        )
        conn.execute(
            """
            INSERT INTO syllabus_ledger
            (teacher_id, class_section, subject, received_periods, updated_at)
            VALUES (?, ?, ?, 1, ?)
            ON CONFLICT(teacher_id, class_section, subject) DO UPDATE SET
                received_periods = syllabus_ledger.received_periods + 1,
                updated_at = excluded.updated_at
            """,
            (recipient_teacher_id, class_section, recipient_subject, now_iso),
        )
        conn.execute(
            """
            INSERT OR REPLACE INTO substitutions
            (date_str, day_of_week, period_no, class_section, subject, room_resource,
             absent_teacher_id, assigned_teacher_id, priority_label,
             allocation_code, absence_reason, fitness_score, approved_by, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                date_str,
                day_of_week,
                period_no,
                class_section,
                f"{recipient_subject} (Reallocated from {donor_subject})",
                "CLASSROOM",
                donor_teacher_id,
                recipient_teacher_id,
                f"Authorized Syllabus Reallocation ({donor_subject} -> {recipient_subject})",
                "SYLLABUS_SWAP",
                "SYLLABUS_DONATION",
                95,
                session.actor_id,
                now_iso,
            ),
        )
        conn.commit()

        transfer_record = {
            "date_str": date_str,
            "day_of_week": day_of_week,
            "period_no": period_no,
            "class_section": class_section,
            "donor_teacher_id": donor_teacher_id,
            "donor_subject": donor_subject,
            "recipient_teacher_id": recipient_teacher_id,
            "recipient_subject": recipient_subject,
            "donor_remaining_after": int(donor_row["remaining_sessional_periods"]) - 1,
        }
        self._ledger.append_audit(
            session.actor_id, "SYLLABUS_PERIOD_TRANSFER", transfer_record
        )
        return transfer_record

    @require_permission({"ADMIN", "CREATOR"})
    def execute_mutual_period_swap(
        self,
        session: SessionContext,
        date_str: str,
        day_of_week: str,
        class_section: str,
        period_a: int,
        period_b: int,
    ) -> dict[str, Any]:
        """
        Executes a zero-net-change interchangeable period swap on date_str between
        two teachers scheduled in the same class_section at period_a and period_b,
        verifying neither teacher has a conflict in the swapped slot.
        """
        self._validate_date_and_day(date_str, day_of_week)
        if period_a not in VALID_PERIODS or period_b not in VALID_PERIODS or period_a == period_b:
            raise ValueError("period_a and period_b must be two distinct valid periods (1..8).")

        conn = self._ledger._conn
        slot_a = conn.execute(
            "SELECT * FROM master_timetable WHERE day_of_week = ? AND period_no = ? AND class_section = ?",
            (day_of_week, period_a, class_section),
        ).fetchone()
        slot_b = conn.execute(
            "SELECT * FROM master_timetable WHERE day_of_week = ? AND period_no = ? AND class_section = ?",
            (day_of_week, period_b, class_section),
        ).fetchone()
        if not slot_a or not slot_b:
            raise ValueError(f"Both P{period_a} and P{period_b} must have scheduled classes in {class_section}.")

        teacher_a, subj_a = slot_a["teacher_id"], slot_a["subject"]
        teacher_b, subj_b = slot_b["teacher_id"], slot_b["subject"]

        # Verify teacher_a is free at period_b and teacher_b is free at period_a
        for tid, target_p in [(teacher_a, period_b), (teacher_b, period_a)]:
            clash = conn.execute(
                "SELECT class_section FROM master_timetable WHERE day_of_week = ? AND period_no = ? AND teacher_id = ?",
                (day_of_week, target_p, tid),
            ).fetchone()
            if clash:
                raise ValueError(
                    f"Cannot swap: {tid} already teaches {clash['class_section']} at P{target_p}."
                )

        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        for p, orig_tid, new_tid, new_subj, orig_subj in [
            (period_a, teacher_a, teacher_b, subj_b, subj_a),
            (period_b, teacher_b, teacher_a, subj_a, subj_b),
        ]:
            conn.execute(
                """
                INSERT OR REPLACE INTO substitutions
                (date_str, day_of_week, period_no, class_section, subject, room_resource,
                 absent_teacher_id, assigned_teacher_id, priority_label,
                 allocation_code, absence_reason, fitness_score, approved_by, created_at)
                VALUES (?, ?, ?, ?, ?, 'CLASSROOM', ?, ?, ?, 'SYLLABUS_SWAP', 'MUTUAL_SWAP', 90, ?, ?)
                """,
                (
                    date_str,
                    day_of_week,
                    p,
                    class_section,
                    f"{new_subj} (Mutual Swap w/ {orig_subj})",
                    orig_tid,
                    new_tid,
                    f"Interchangeable Period Swap (P{period_a} <-> P{period_b})",
                    session.actor_id,
                    now_iso,
                ),
            )
        conn.commit()
        swap_summary = {
            "date_str": date_str,
            "day_of_week": day_of_week,
            "class_section": class_section,
            "period_a": period_a,
            "teacher_a": teacher_a,
            "period_b": period_b,
            "teacher_b": teacher_b,
        }
        self._ledger.append_audit(session.actor_id, "MUTUAL_PERIOD_SWAP", swap_summary)
        return swap_summary

    @require_permission({"ADMIN", "CREATOR"})
    def rollback_late_arrival(
        self,
        session: SessionContext,
        date_str: str,
        returning_teacher_id: str,
        arrived_before_period: int,
    ) -> dict[str, Any]:
        """
        Upgrade: When a teacher marked absent in the morning arrives mid-day (e.g.,
        before Period 4), restores their regular schedule from arrived_before_period..P8
        while preserving morning substitutions (P1..P3) already taught.
        """
        if arrived_before_period not in VALID_PERIODS:
            raise ValueError("arrived_before_period must be between 1 and 8.")
        if not self._auth_gate.verify_unique_id_checksum(returning_teacher_id):
            raise VaultAccessError(f"Invalid Teacher Unique ID: '{returning_teacher_id}'.")

        conn = self._ledger._conn
        to_restore = conn.execute(
            """
            SELECT period_no, class_section, assigned_teacher_id, allocation_code, subject
            FROM substitutions
            WHERE date_str = ?
              AND absent_teacher_id = ?
              AND period_no >= ?
              AND absence_reason IN ('ABSENT', 'PARTIAL_LEAVE')
            ORDER BY period_no ASC
            """,
            (date_str, returning_teacher_id, arrived_before_period),
        ).fetchall()

        restored_periods = [int(r["period_no"]) for r in to_restore]
        # Reverse any syllabus catch-up received_periods credit for afternoon slots not yet taught
        for r in to_restore:
            if r["allocation_code"] == "SYLLABUS_CATCHUP":
                catchup_subj = r["subject"].split(" (Catch-Up")[0]
                conn.execute(
                    """
                    UPDATE syllabus_ledger
                    SET received_periods = MAX(0, received_periods - 1)
                    WHERE teacher_id = ? AND class_section = ? AND subject = ?
                    """,
                    (r["assigned_teacher_id"], r["class_section"], catchup_subj),
                )

        conn.execute(
            """
            DELETE FROM substitutions
            WHERE date_str = ?
              AND absent_teacher_id = ?
              AND period_no >= ?
              AND absence_reason IN ('ABSENT', 'PARTIAL_LEAVE')
            """,
            (date_str, returning_teacher_id, arrived_before_period),
        )
        conn.commit()

        summary = {
            "date_str": date_str,
            "returning_teacher_id": returning_teacher_id,
            "arrived_before_period": arrived_before_period,
            "restored_periods": restored_periods,
        }
        self._ledger.append_audit(session.actor_id, "LATE_ARRIVAL_ROLLBACK", summary)
        return summary
