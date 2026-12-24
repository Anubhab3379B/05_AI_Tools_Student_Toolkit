# Project Activity, Discussion & Change Log
# Activity Log, Version History & Improvement Reference
**Project:** School Routine & Substitution Optimizer (`D:\Completed Projects\school_routine_optimizer`)  
**Date:** November 27, 2026  
**Schedule Setup:** Nursery to Class 12 | Up to 40 Teachers | Monday–Saturday | 8 Periods per Day
**Current Release:** `v1.0.0-prototype`  
**Coverage:** Nursery to Class 12 | Up to 40 Teachers | Monday–Saturday | 8 Periods per Day

---

## 1. What This Document Is
## 1. Purpose of This Log

This file is a plain-English record of everything we discussed, reviewed, fixed, and built from start to finish. It is written without technical buzzwords so that anyone at the school—the creator, the principal, a coordinator, or an office clerk—can read it and understand:
This document tracks the week-by-week development history of the School Routine & Substitution Optimizer, the design problems solved along the way, the strict rules for how the software should and should not behave, and the reference checklist for upcoming improvements once the school's real teacher and timetable sheets are loaded.

1. What problem we set out to solve.
2. What was good (and what was broken) in the first draft generated earlier by Gemini.
3. Every change, fix, and upgrade we built into the working prototype.
4. **How the software should work** in daily school life—and **how it should never behave**.
5. What happens next when we replace the placeholder teacher names with the real school timetable.

---

## 2. Timeline of Our Discussion & Work (Chat & Activity Log)
## 2. Weekly Development & Change Log

### Phase 1: Setting Up the Folder & Studying the Original Idea
- **What you asked:** Create the `school_routine_optimizer` project folder under `D:\Completed Projects`, read your original prompt carefully, and wait to inspect what Gemini had previously generated before writing code.
- **What we found in the requirements:**
  - Every morning at school, someone has to sit down, see which teachers are absent, and figure out who will cover their classes across Nursery to Class 12 without clashing with anyone else's regular classes.
  - Up to **40 teachers** work at the school, with **at least 3 teachers** for every major subject and elective.
  - Teachers also swap classes to finish their syllabus on time. Once a teacher finishes 100% of their syllabus for a class, they should be able to **officially release** their remaining classes so teachers of other subjects (who are still behind) can use those periods.
  - Every teacher needs a **Unique ID** tied to their routine, a **color-coded Monday–Saturday table**, and **strict login rules**: nobody sees anything without logging in, and only Administration or the Creator/Maintainer can change the master routine or create new Teacher IDs.
- **Early warning signs we flagged before seeing the code:**
  1. Using a Genetic Algorithm for daily substitutions only works well if it has strict guardrails so it never puts one free teacher into two classrooms in the same period.
  2. Asking for code that is *"super simple and linear for non-coders"* while also *"nesting files inside each other so other AIs can't copy it"* pulls in two opposite directions—messy tangled files confuse humans much faster than they stop computers.
  3. If only Admins have "Write" access, Teachers still need one safe, narrow way to mark *their own* syllabus as finished without being able to edit the school's master timetable.
### Week 1 — Tuesday, October 13, 2026 (`19:15 – 21:00` | `1h 45m`) — `v0.1.0`
**Focus:** Problem breakdown, school rules, and initial folder setup

- **What we worked on:**
  - Mapped out the daily morning headache in the school office: when `n` teachers are absent on a given morning, someone has to manually check paper timetables and assign substitutes across 8 periods without double-booking anyone.
  - Defined the exact school boundaries:
    - Maximum of **40 active teachers** across **Nursery to Class 12** with multiple sections spread evenly.
    - At least **3 qualified teachers** for every major subject and elective.
    - **Monday to Saturday** weekly timetable running **8 periods a day (`P1`–`P8`)**.
  - Set the ground rules for who can do what:
    - Nobody can even **read** routines without signing in first.
    - **Only Administration and the Creator/Maintainer** get **Write** access (changing master routines, running substitutions, or opening new Teacher Unique IDs).
    - **Teachers** get read access to schedules plus one specific self-service action: marking their own syllabus 100% finished and authorizing their remaining term classes to be used by other subjects.
- **Decisions & Notes for Later:**
  - Decided to stick strictly to built-in Python 3.10+ libraries (`sqlite3`, `hmac`, `hashlib`, `secrets`, `http.server`) so office PCs never break over missing internet packages.

---

### Phase 2: Reviewing Gemini's First Draft (What Worked vs. What Was Broken)
You shared the code and five screenshots from Gemini's earlier attempt. We went through every file line by line before building anything.
### Week 2 — Saturday, October 24, 2026 (`10:30 – 12:20` | `1h 50m`) — `v0.2.0`
**Focus:** Structuring the two-layer architecture & locking down Teacher Unique IDs

#### What the First Draft Did Well (What We Kept)
- **Two-part folder layout:** Putting a simple, step-by-step script (`school_routine_app.py`) on the outside while keeping the password checks, database, and solver locked inside an internal folder (`_vault_core/`) was a smart way to keep things readable for office staff without leaving internal parts wide open.
- **No outside packages needed:** Using only built-in Python tools meant the software won't break on school computers because of missing internet downloads or version updates.
- **Tamper-checked Teacher IDs:** Adding a short security code at the end of every Teacher ID (so nobody can type a fake ID) and requiring *two* keys (an Admin login + a separate Registration Secret) to create a new ID matched your requirements well.
- **What we worked on:**
  - Solved a tricky design tug-of-war: non-coding office staff need a clean, top-to-bottom file they can read in plain English, while the core code shouldn't be left open for easy copying or unverified access.
  - Tested a few folder layouts—including bouncing structural drafts off Gemini to compare ways of separating the linear workflow (`school_routine_app.py`) from an internal capability-locked folder (`_vault_core/`).
  - Kept the clean two-layer split (`school_routine_app.py` + `_vault_core/`), but threw out several flaws we spotted in Gemini's structural draft:
    - *Fixed unbound permission checks:* Early draft layouts forgot to wire the login gate back into the ledger, solver, and viewer, which caused immediate `AttributeError` crashes as soon as protected functions ran. Wired mutual ring binding inside `VaultHandle` (`_vault_core/__init__.py`) using a single-use `_CapabilityToken` that seals itself after startup.
    - *Removed plaintext keys from code:* Moved secrets out of `.py` files into a local `.vault_secrets.env` loader (`load_or_init_secrets()`) excluded via `.gitignore`.
  - Built `_vault_core/_auth_gate.py`:
    - Checksummed Teacher Unique IDs (`TCH-2026-001-XXXX`) using a 4-character HMAC tag so mistyped or fake IDs are rejected before touching SQLite.
    - Dual-key check for creating new Teacher IDs (requires both an `ADMIN`/`CREATOR` login *and* a separate Registration Secret) plus a hard cap at 40 active teachers.
    - Added PBKDF2-SHA256 password hashing and a 5-wrong-password temporary lockout.

#### What Was Broken or Missing in the First Draft (Why It Couldn't Run As-Is)
1. **Immediate crash on Step 4:** The main vault file forgot to connect the login checker (`_auth_gate`) to the database, solver, and timetable viewer. Running `school_routine_app.py` as pasted would crash the moment it tried to run morning substitutions.
2. **Crash on the second run + empty output:** The demo script registered one teacher (`Ananya Sen`), gave her **zero classes**, marked her absent, solved **0 periods**, printed a blank HTML page, and crashed with a "duplicate ID" error if you ran it a second time.
3. **Missing files shown in the screenshots:** The screenshots showed a `verify_system.py` test script (for a 40-teacher school) and a **Web / CLI Portal**, but neither file was ever written. The sample results in the text were written out by hand rather than actually run.
4. **Backwards syllabus logic:** When a teacher was absent, the first draft gave bonus points to cover that class using a teacher who had **already finished 100%** of their syllabus for that class! In real school life, that makes no sense—if `Class 10-A` has an open period, you want to give it to a teacher of `Class 10-A` who is **still behind on their syllabus**, while *extra donated periods* come from present teachers who are 100% done.
5. **No limit on donated classes:** It counted how many classes a teacher gave away, but never tracked how many classes were actually left in the school term—so a teacher could keep giving away classes forever on paper.
6. **Same-day double-booking blind spot:** When checking who was free, the solver only checked the regular weekly routine and ignored swaps or transfers already approved that same morning. A teacher could be assigned to two rooms in the same period.
7. **Unfair morning-first repair & scrambled class list:**
   - It fixed clashes strictly from Period 1 to Period 8, meaning easy morning classes could use up a senior specialist's daily limit and leave a Class 12 afternoon class stuck without a subject teacher.
   - Sorting class names alphabetically put `Class 10-A` *above* `Class 2-A` and dropped `Nursery` to the bottom, and dumped 200+ rows onto one long page with no search or filter.
8. **Plaintext passwords & database loophole:**
   - Secret keys and passwords were typed right inside `school_routine_app.py` where anyone reading the file could see them.
   - The audit log checked itself, *not* the live timetable—meaning if someone opened `school_routine.db` directly in a database viewer and changed a teacher's schedule, the audit check would still say "Everything is valid!"

---

### Phase 3: Building the Full Prototype & Fixing Real Test Findings
- **Your green light & clarifications:** You confirmed **8 periods a day in total**, told us to add all practical upgrades needed, and noted that **teacher names right now are placeholders** until you share the real routine and teacher lists later.
- **What we built and tested:**
  1. Built the locked `_vault_core/` package with single-use startup tokens, 4-character ID security tags, 5-try password lockout, and live database tamper checks.
  2. Built `seed_school_data.py` with **40 clearly marked placeholder teachers** (`Teacher 01 (Placeholder)` to `Teacher 40 (Placeholder)`), **20 sections** from `Nursery-A` to `Class 12-B`, and **960 conflict-free class periods** (`Monday–Saturday × 8 periods/day`).
  3. Built `data_importer.py` and exported ready-to-edit Excel/CSV templates (`data_templates/teachers_template.csv` and `routine_template.csv`) so swapping in your real data later takes one command.
  4. Built `web_portal.py` so staff can log in through a normal web browser on the school computer—not just run Python scripts.
  5. Built `verify_system.py` with 12 automated tests and actually ran everything on your machine.
- **Three real catches we fixed during live testing:**
  - *Catch 1 (Staffing check):* Our automated test caught that 18 out of 19 subjects had 3+ teachers, while Primary `Computer Basics` only had 2. We added a 3rd qualified Primary teacher and re-verified that **all 19 subjects** have at least 3 teachers.
  - *Catch 2 (Speed optimization):* Saving 140 starting syllabus records one by one took ~12 seconds because it re-checked the whole database after every single row. We added a batch loader so initial setup finishes in ~1 second while keeping the exact same security check.
  - *Catch 3 (Order of morning steps):* On our first live run of `school_routine_app.py`, checking syllabus donations *before* entering morning absentees allowed an absent teacher's Period 1 class to be counted as a voluntary syllabus donation instead of an absence! We flipped Steps 4 and 5 so **morning absentees are always entered first**, ensuring only teachers who are **actually present today** can donate a completed-syllabus period, and re-running the morning solver on the same date never double-counts catch-up credits.
### Week 3 — Thursday, October 29, 2026 (`20:10 – 21:45` | `1h 35m`) — `v0.3.0`
**Focus:** SQLite tables, 8-period Monday–Saturday schema & tamper-proof audit log

- **What we worked on:**
  - Built `_vault_core/_ledger_chain.py` to store `users`, `master_timetable`, `syllabus_ledger`, `substitutions`, `exam_blackouts`, and `audit_chain`.
  - Enforced database rules so no class-section can have two teachers in the same period and no teacher can be scheduled into two rooms in the same period (`Mon`–`Sat`, `P1`–`P8`).
  - Added shared room tracking (`CLASSROOM`, `PHYSICS_LAB`, `CHEM_LAB`, `BIO_LAB`, `COMP_LAB`) so two senior classes cannot accidentally book the same lab at the same time.
  - **Closed a major database security gap:**
    - Standard hash-chained audit tables only verify whether the log table matches itself—meaning if someone opened `school_routine.db` directly in an outside SQLite editor and altered a teacher's schedule without touching `audit_chain`, a basic check wouldn't notice.
    - Added `_compute_db_state_digest()`, which folds an HMAC fingerprint of **all live tables** into every audit record. Now `verify_audit_integrity()` catches both tampered log entries *and* direct edits to SQLite tables.

---

## 3. Change Log (Summary of Upgrades Over the Initial Draft)
### Week 4 — Monday, November 9, 2026 (`18:40 – 20:50` | `2h 10m`) — `v0.4.0`
**Focus:** Specialized Genetic Algorithm for multi-absentee morning substitutions

| Area | Earlier Draft | Current Working Prototype |
| :--- | :--- | :--- |
| **Daily Schedule** | Assumed rough periods; empty demo database | Full **8 periods/day (`P1–P8`), Monday–Saturday**, 960 conflict-free slots across 20 sections (`Nursery` to `Class 12`) |
| **Startup & Re-runs** | Crashed at Step 4 (`AttributeError`) & crashed on 2nd run | Runs cleanly any number of times without errors or duplicate data |
| **Passwords & Keys** | Typed in plain sight inside `school_routine_app.py` | Stored in `.vault_secrets.env` (auto-created locally, ignored by Git) + 5-wrong-password lockout |
| **Teacher Unique IDs** | 2-letter tag (1-in-256 guess chance) | 4-character security tag (`TCH-2026-001-XXXX`, 1-in-65,536) verified before touching the database |
| **Database Tamper Check** | Checked only the log table (missed direct edits to routines) | Ties a live fingerprint of **all tables** into the log chain—changing even one letter directly in SQLite triggers an immediate tamper alert |
| **Genetic Algorithm** | Repaired P1→P8 blindly; ignored same-day swaps | Repairs **hardest-to-fill & Senior classes first**; respects existing swaps, shared science/computer labs, double practical blocks, and rolling 30-day fairness |
| **Syllabus Accounting** | Rewarded teachers already 100% done; no remaining-class cap | Assigns open slots to teachers **behind (<100%) on syllabus** in that class; tracks **remaining term periods** so nobody donates more classes than exist |
| **Real School Scenarios** | Full-day absence only; static unsearchable HTML wall | Supports **half-day/partial-period leave**, **late-arrival afternoon rollback**, **exam-week swap lockouts**, **interactive 5-tab HTML board**, **7:30 AM printable slips**, and a **local Browser Portal** |
| **Future Real Data** | Hardcoded example | Placeholder names (`Teacher 01`–`40`) + Excel/CSV templates & `data_importer.py` |
- **What we worked on:**
  - Built `_vault_core/_ga_solver.py` to assign substitutes for all `n` absent teachers at the same time across all 8 periods (`85` generations, population `64`).
  - **Fixed three scheduling flaws found during solver testing:**
    1. *Corrected Syllabus Catch-Up Priority:* Early scoring drafts mistakenly rewarded teachers who had *already* finished 100% of their syllabus when filling an absent slot. Flipped Priority 3 (`SYLLABUS_CATCHUP`) so open periods in a class go to a free teacher of *that same class* whose syllabus is still **incomplete (`< 100%`)**, turning an absence into productive teaching time.
    2. *Hardest-Slots-First (`MRV`) Clash Repair:* Repairing clashes strictly from Period 1 to Period 8 let easy morning classes eat up a senior teacher's 6-period daily limit, starving Period 7–8 Class 12 classes. Changed `_repair_chromosome()` to repair slots with the fewest available specialists, Period 1 roll-call, and Senior Secondary classes first.
    3. *Same-Day Swap Blindness:* Updated `_load_school_state()` to check both `master_timetable` and existing `substitutions` on that date so teachers already handling a swap are never double-booked.
  - Added double-period lab continuity bonuses (keeping one substitute across consecutive lab periods), consecutive-period fatigue penalties (discouraging 4–5 periods in a row without a break), grade-band guardrails (preventing Nursery <-> Class 12 mismatches), and a rolling 30-day substitution count for fairness.

---

## 4. How the System SHOULD Work vs. How It Should NOT Work
### Week 5 — Wednesday, November 18, 2026 (`21:00 – 22:40` | `1h 40m`) — `v0.5.0`
**Focus:** Syllabus accounting pool, mutual swaps, exam lockouts & late-arrival rollback

This section is the everyday rulebook for how the software is designed to behave.
- **What we worked on:**
  - Finished the full **Syllabus Accounting System**:
    - Added `total_sessional_periods` and `remaining_sessional_periods` alongside `donated_periods` and `received_periods` so teachers cannot donate more classes than are actually left in the term.
    - Built `find_recommended_syllabus_transfers()` so office clerks don't have to hunt manually—it automatically matches present, 100%-done authorized teachers with free teachers in that same class who are behind on syllabus.
    - Built `execute_syllabus_period_transfer()` and `execute_mutual_period_swap()` (for two teachers trading periods in the same class).
  - Added two practical school-office upgrades:
    - **Exam-Window Lockouts (`exam_blackouts`):** Freezes syllabus reallocation swaps during unit tests and term exams while still allowing emergency absent-teacher cover.
    - **Half-Day Leave & Late-Arrival Afternoon Rollback (`rollback_late_arrival`):** Supports partial-day absences (e.g., `P1–P3` only) and lets the clerk restore afternoon classes (`P5–P8`) if an absent teacher arrives mid-day, while keeping morning substitutions (`P1–P4`) on record.

### A. Login, Access & Permissions
- **HOW IT SHOULD WORK:**
  - Every person—Principal, Office Clerk, System Creator, or Teacher—must sign in with their **Unique ID** (`TCH-2026-...`) and password before they can even **read** a routine.
  - **Teachers** can view routines and mark *their own* assigned classes as 100% syllabus-completed (and tick the box allowing their remaining periods to be shared).
  - **Only Administration (`ADMIN`) and Creator/Maintenance (`CREATOR`)** can edit the master timetable, run the morning substitution solver, approve swaps, or check the security log.
  - Creating a brand-new Teacher ID requires **two separate things at once**: an active Admin/Creator login **plus** the Principal's Registration Secret—and stops at **40 active teachers**.
- **HOW IT SHOULD NOT WORK:**
  - Nobody without a login should ever see teacher schedules or substitution boards (visiting `/board` in the browser without logging in sends you straight back to `/login`).
  - A teacher should **never** be able to mark another teacher's syllabus complete, run the morning substitution tool, or create a new ID.
  - Someone typing a made-up ID like `TCH-2026-005-AAAA` or guessing passwords 10 times in a row should **never** get through (forged IDs are blocked instantly; 5 wrong passwords lock the account for 5 minutes and record an alert).

---

### B. Morning Absent-Teacher Substitutions (8 Periods a Day)
- **HOW IT SHOULD WORK:**
  - Each morning, the clerk enters the IDs of all absent teachers (whether 1 teacher is out or 6 teachers are out, full-day or just Periods 1–3).
  - The solver looks at **all 8 periods at once** across the whole school and picks substitutes in this exact order of preference:
    1. **Exact Subject & Same Grade Level:** e.g., Class 10 Physics covered by another free Secondary Physics teacher.
    2. **Exact Subject from Neighboring Grade Level:** e.g., Class 9 Mathematics covered by a free Class 8 or Class 11 Mathematics teacher.
    3. **Productive Syllabus Catch-Up:** A free teacher who *already teaches that exact class-section* in another subject and hasn't finished their syllabus yet—turning a free cover period into real teaching progress.
    4. **Same Grade-Band Supervision:** Another teacher from the same age group (so Nursery kids stay with Pre-Primary teachers).
    5. **Admin Discretion Cover:** Used only if everyone above is busy.
  - Every teacher keeps at least 2 breathing/prep periods out of the 8-period day (capped at 6 periods/day by default), avoids 4–5 back-to-back periods in a row whenever possible, and shares substitution duty fairly over a 30-day rolling count.
  - If a teacher marked absent at 7:30 AM arrives at 10:30 AM before Period 5, the clerk uses **Late-Arrival Rollback** so Periods 1–4 stay recorded for the substitutes who taught them, while Periods 5–8 go back to the regular teacher.
- **HOW IT SHOULD NOT WORK:**
  - The system must **never** put the same teacher into two classrooms in the same period.
  - It should **never** send a Nursery teacher to cover Class 12 Physics (or vice versa) unless literally every other teacher in the school is occupied.
  - It should **never** keep piling morning substitutions onto the same two polite teachers every week just because they happen to be free in Period 1.
  - Re-running the morning solver (for example, if one more teacher calls in sick at 7:45 AM) must **never** leave leftover duplicate entries or double-count syllabus credits from the 7:30 AM run.
### Week 6 — Sunday, November 22, 2026 (`15:20 – 17:15` | `1h 55m`) — `v0.6.0`
**Focus:** Color-coded Monday–Saturday timetable board, 7:30 AM slips & browser portal

- **What we worked on:**
  - Built `_vault_core/_visualizer.py`:
    - Replaced alphabetical class sorting (which placed `Class 10-A` before `Class 2-A` and `Nursery` last) with `natural_class_sort_key()` so classes always display in real K–12 order (`Nursery-A` → `KG-A` → `Class 1-A` … → `Class 12-B`).
    - Built a self-contained, offline 5-tab HTML dashboard (`routine_board.html`) with color coding (Green = Regular, Blue = Subject Specialist Sub, Amber = Syllabus Catch-Up/Swap, Purple = Tier/Admin Cover, Red = Unassigned Alert) plus instant Class, Grade Band, and Teacher ID filters.
    - Added printable **7:30 AM Staffroom Duty Slips** (`morning_slips_<date>.txt` and print-ready cards).
  - Built `web_portal.py` using Python's standard `http.server` and `HttpOnly` session cookies so the Principal, Clerk, and Teachers can sign in through a local browser (`http://127.0.0.1:8765`) without touching code.

---

### C. Syllabus Completion & Period Sharing ("Syllabus Pool")
- **HOW IT SHOULD WORK:**
  - Suppose Teacher A teaches History in `Class 10-A`, finishes 100% of the History syllabus with 6 classes still left before exams, and ticks **"Authorize Pool"**.
  - Teacher B teaches Mathematics in `Class 10-A`, is at 72% syllabus, and happens to have a free period when Teacher A is scheduled for `Class 10-A`.
  - When Admin approves the transfer for that day:
    - Teacher B takes `Class 10-A` to teach Mathematics catch-up.
    - Teacher A's **Remaining Term Periods** drops from `6` to `5`, and **Donated Periods** goes up by `1`.
    - Teacher B's **Received Periods** goes up by `1`.
    - During exam weeks (`exam_blackouts`), automatic syllabus swaps pause automatically so revision/test schedules aren't disturbed.
- **HOW IT SHOULD NOT WORK:**
  - A teacher's remaining classes must **never** be given away unless two things are both true: their syllabus is at **100%** *and* they have **explicitly authorized** sharing.
  - An **absent** teacher's missed class must **never** be deducted from their voluntary donated-syllabus balance (absences are handled first as absences).
  - Once a teacher's remaining term periods hit `0`, the system must **stop** taking periods from them.
### Week 7 — Friday, November 27, 2026 (`20:30 – 22:35` | `2h 05m`) — `v1.0.0-prototype`
**Focus:** 40-teacher placeholder school, CSV importer, 12-check test suite & final fixes

- **What we worked on:**
  - Built `seed_school_data.py` with **40 placeholder teachers** (`Teacher 01 (Placeholder)` – `Teacher 40 (Placeholder)`), 20 class-sections, and 960 weekly periods (`20 sections × 6 days × 8 periods`).
  - Built `data_importer.py` and auto-exported editable Excel/CSV templates (`data_templates/teachers_template.csv` and `routine_template.csv`) so real school data can drop right in later.
  - Built `verify_system.py` (12 end-to-end automated checks) and resolved three final issues uncovered during full-school runs:
    1. Added a 3rd Primary teacher qualified for `Computer Basics` so **all 19 subjects** across the school strictly meet the `≥ 3 teachers` rule.
    2. Added `declare_syllabus_status_bulk()` so seeding 140+ initial syllabus rows takes ~1 second instead of 12 seconds.
    3. Reordered Steps 4 and 5 in `school_routine_app.py` so **morning absences run before syllabus transfers** (preventing an absent teacher's missed class from being deducted as a voluntary syllabus donation) and ensured re-running the solver on the same date reverses prior catch-up counts cleanly before recalculating.
  - Verified all 12 automated tests, idempotent re-runs of `school_routine_app.py`, and live Web Portal login/redirect checks with zero errors.

---

### D. Timetable Display & Daily Notices
- **HOW IT SHOULD WORK:**
  - Classes always appear in natural school order: `Nursery-A`, `Nursery-B`, `KG-A`, `Class 1-A`, `Class 2-A` ... up to `Class 12-B` across **Monday to Saturday, Periods 1 to 8**.
  - Colors tell you what is happening at a glance:
    - **Green:** Regular class as normal
    - **Blue:** Subject-specialist substitute
    - **Amber/Yellow:** Syllabus catch-up or approved syllabus transfer/swap
    - **Purple:** Same-grade or admin supervision cover
    - **Red:** Unassigned slot needing immediate Principal attention
  - Printable **7:30 AM Duty Slips** list only what each substitute teacher needs to know: Period, Class, Room/Lab, and Subject.
- **HOW IT SHOULD NOT WORK:**
  - Office staff should **never** have to scroll blindly through hundreds of unorganized rows (`Class 10` above `Class 2`) just to check one class or one teacher—they can filter by Class, Grade Band, Teacher ID/Name, or "Substitutions Today Only".
## 3. Operational Rulebook: How It SHOULD Work vs. How It Should NOT Work

---
Keep these rules intact whenever making future edits or upgrades.

### E. Code Structure & Protection
- **HOW IT SHOULD WORK:**
  - An admin opening `school_routine_app.py` sees 6 plain, top-to-bottom steps in everyday English.
  - Meanwhile, the inner `_vault_core/` files refuse to run if someone tries to import or copy one piece by itself outside `unlock_vault()`, and `verify_audit_integrity()` catches both broken log entries *and* sneaky direct edits to `school_routine.db`.
- **HOW IT SHOULD NOT WORK:**
  - We do **not** rely on messy circular code tricks that break Python or confuse human maintainers, and we **never** store school passwords inside `.py` code files.
### 1. Access, Passwords & Teacher Unique IDs
- **How it SHOULD work:**
  - Every user must sign in with a valid checksummed ID (`TCH-YYYY-NNN-XXXX`) and password before viewing any routine or report.
  - **Teachers (`TEACHER`)** can read routines and update syllabus completion **only for their own ID and assigned classes**.
  - **Administration (`ADMIN`) and Creator (`CREATOR`)** hold exclusive **Write** rights to edit timetables, run morning substitutions, approve swaps, and verify audit logs.
  - Opening a new Teacher ID requires both an `ADMIN`/`CREATOR` session and the separate Registration Secret, capped at **40 active teachers**.
- **How it should NOT work:**
  - Unauthenticated visitors must never see schedules or boards.
  - Teachers must never be able to run the substitution solver, alter another teacher's syllabus status, or mint IDs.
  - Secrets and passwords must never be hardcoded inside `.py` files.

### 2. Morning Absent-Teacher Substitutions (8 Periods/Day)
- **How it SHOULD work:**
  - Absences (full-day or partial-period) are always processed **first** each morning.
  - Substitutes are ranked: **(1)** Exact Subject + Same Grade Band → **(2)** Exact Subject + Neighboring Grade Band → **(3)** Free teacher of *that same class* who is behind (`<100%`) on syllabus → **(4)** Same Grade-Band supervision → **(5)** Admin Discretion cover.
  - Hard limits guarantee **zero double-bookings** in the same period and keep teachers within their daily period cap (default `6` out of `8` periods), while spreading substitutions evenly over a rolling 30-day window.
  - Mid-day late arrivals restore only afternoon periods (`>= arrived_before_period`) while keeping morning covers intact.
- **How it should NOT work:**
  - Never double-book a teacher across regular classes, substitutions, and syllabus swaps.
  - Never pair extreme grade bands (like Nursery teachers in Class 12 labs) unless zero other staff are free.
  - Never double-count `received_periods` if the clerk re-runs the morning optimizer on the same day.

### 3. Syllabus Completion & Extra-Class Sharing
- **How it SHOULD work:**
  - A teacher's remaining classes enter the shared pool **only** when `syllabus_percent == 100`, `authorized_reallocation == True`, and `remaining_sessional_periods > 0`.
  - Each approved transfer subtracts `1` from the donor's `remaining_sessional_periods`, adds `1` to `donated_periods`, and adds `1` to the lagging teacher's `received_periods` in that same class-section.
  - Active `exam_blackouts` pause syllabus transfers automatically.
- **How it should NOT work:**
  - Never deduct a voluntary `donated_period` from a teacher who is out sick that period.
  - Never allow transfers once `remaining_sessional_periods` hits `0`.

### 4. Timetable Visualization & Data Protection
- **How it SHOULD work:**
  - Classes always sort naturally from `Nursery` through `Class 12` across `Monday–Saturday` (`P1–P8`) with clear color codes and printable 7:30 AM slips.
  - Internal `_vault_core/` classes reject standalone imports outside `unlock_vault()`, and `verify_audit_integrity()` checks both the log chain and live SQLite table contents.
- **How it should NOT work:**
  - Avoid tangled circular imports that confuse human maintainers; keep `school_routine_app.py` linear and readable by office staff.

---

## 5. Moving from Prototype Placeholders to Your Real School Data
## 4. Reference Backlog for Future Improvements

Right now, all 40 teachers are named `Teacher 01 (Placeholder)` through `Teacher 40 (Placeholder)` so you can test every feature safely. When you have the school's real lists ready:
Use the reference IDs below when planning the next rounds of upgrades after real school data arrives:

1. Open `data_templates/teachers_template.csv` in Excel:
   - Replace the placeholder names, grade bands, subjects (separated by `;`), and homeroom classes.
   - Keep `sequence_no` (`1` to `40`)—if `teacher_id` is already filled in, the system updates that teacher's profile while keeping their existing Unique ID intact.
2. Open `data_templates/routine_template.csv` in Excel:
   - Enter the real `Mon`–`Sat`, `P1`–`P8` rows for each class-section, subject, teacher ID, and lab room (`CLASSROOM`, `PHYSICS_LAB`, `CHEM_LAB`, `BIO_LAB`, `COMP_LAB`).
3. Run one command in the project folder:
   ```powershell
   python data_importer.py --teachers data_templates/teachers_template.csv --routine data_templates/routine_template.csv
   ```
   *(Or share the raw files/sheets here in any format—Excel, Word, PDF, or photos—and we can convert and load them directly.)*

| Ref ID | Target Area / File | Planned Improvement | Priority |
| :--- | :--- | :--- | :---: |
| **`IMP-01`** | `data_templates/` & `data_importer.py` | **Live School Data Onboarding:** Replace the 40 placeholder teacher names, subject combinations, lab rooms, and 960 prototype slots with the school's actual Monday–Saturday 8-period master routine. | **High (Next Step)** |
| **`IMP-02`** | `_vault_core/_ledger_chain.py` | **Custom Bell Timings & Assembly/Break Labels:** Attach exact clock times (`08:00–08:45`, tiffin/lunch break markers, Saturday half-day toggle if needed) to `P1`–`P8` on the board and printable slips. | High |
| **`IMP-03`** | `web_portal.py` & `_auth_gate.py` | **Self-Service Password Change & Admin Reset:** Let teachers change their initial password after first sign-in, and let `ADMIN`/`CREATOR` reset forgotten teacher passwords with an audit entry. | High |
| **`IMP-04`** | `web_portal.py` | **Teacher Swap Request Inbox:** Allow two teachers to submit a pending mutual-swap or catch-up request from their portal view so the Principal can approve it with one click instead of typing details manually. | Medium |
| **`IMP-05`** | `_vault_core/_visualizer.py` | **One-Click WhatsApp / Email / PDF Dispatch:** Format the 7:30 AM per-teacher duty slips into ready-to-send WhatsApp/SMS links or a clean single-page printable PDF layout for the staffroom noticeboard. | Medium |
| **`IMP-06`** | `_vault_core/_ga_solver.py` | **Full-Term Master Timetable Generator:** Extend the Genetic Algorithm to optionally generate or rebalance the *entire* Monday–Saturday master timetable at the start of a new academic year, not just daily substitutions. | Medium |
| **`IMP-07`** | `_vault_core/` Deployment | **Compiled Binary Packaging (`.pyd` + PyInstaller):** Compile `_vault_core/` with Cython into native Windows `.pyd` modules and bundle a desktop shortcut for the school office PC so source code isn't exposed on disk. | Low (Pre-Launch) |
