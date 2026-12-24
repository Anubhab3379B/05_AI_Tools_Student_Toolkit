# School Routine & Substitution Optimizer (`Nursery` – `Class 12`)

A zero-external-dependency Python 3.10+ prototype for K–12 school routine management, morning absentee substitution optimization (**8 periods/day, Monday–Saturday**), interchangeable period swaps, and syllabus-completion period accounting.

---

## 1. System Architecture Diagram

```mermaid
flowchart TD
    subgraph Presentation["1. Presentation & Office Entry Layer"]
        Linear["school_routine_app.py<br/>(Plain-English Linear Workflow)"]
        WebUI["web_portal.py<br/>(Local Browser Portal :8765)"]
        Importer["data_importer.py<br/>(CSV Teacher & Routine Loader)"]
    end

    subgraph VaultFacade["2. Sealed Capability Ring (_vault_core/__init__.py)"]
        Unlock["unlock_vault()<br/>Single-Use _CapabilityToken + Ring Seal"]
    end

    subgraph CoreModules["3. Protected Core Modules (_vault_core/)"]
        Auth["_auth_gate.py<br/>HMAC Unique IDs (TCH-YYYY-NNN-XXXX)<br/>PBKDF2-SHA256 + 5-Strike Lockout + RBAC"]
        Solver["_ga_solver.py<br/>Genetic Algorithm (MRV Hard-Constraint Repair)<br/>Syllabus Catch-Up + Mutual Swaps + Rollback"]
        Viz["_visualizer.py<br/>Natural K-12 Mon-Sat HTML Grid (P1-P8)<br/>+ 7:30 AM Printable Staffroom Duty Slips"]
        Ledger["_ledger_chain.py<br/>Syllabus Credit Accounting + Exam Blackouts<br/>State-Anchored HMAC-SHA256 Audit Chain"]
    end

    subgraph Storage["4. Local Persistence & Outputs"]
        DB[("school_routine.db<br/>SQLite + State Digest")]
        Secrets[(".vault_secrets.env<br/>Auto-Generated Local Keys")]
        Reports["reports/<br/>routine_board.html + morning_slips.txt"]
        Templates["data_templates/<br/>Editable Excel/CSV Templates"]
    end

    Linear --> Unlock
    WebUI --> Unlock
    Importer --> Unlock
    Secrets -.-> Unlock
    Unlock --> Auth
    Unlock --> Solver
    Unlock --> Viz
    Unlock --> Ledger
    Auth <--> Ledger
    Solver <--> Ledger
    Viz <--> Ledger
    Ledger <--> DB
    Viz --> Reports
    Importer <--> Templates
```

---

## 2. Morning Operational & Syllabus Accounting Workflow

```mermaid
sequenceDiagram
    participant T as Teacher (TEACHER)
    participant P as Principal / Clerk (ADMIN)
    participant Auth as _AuthGate (RBAC)
    participant GA as _GeneticSubstitutionSolver
    participant DB as _LedgerChain (SQLite + HMAC Chain)
    participant Viz as _TimetableVisualizer

    Note over T,DB: Optional Self-Service Syllabus Completion
    T->>Auth: Login (TCH-2026-NNN-XXXX + Password)
    T->>DB: declare_syllabus_status(100%, authorize_reallocation=True)
    DB-->>DB: Credit remaining_sessional_periods to Authorized Pool

    Note over P,Viz: 7:30 AM Daily Morning Workflow (8 Periods/Day)
    P->>Auth: Login (Principal Unique ID + Password)
    P->>GA: optimize_daily_substitutions(n Absent IDs + Partial Leaves)
    GA->>GA: Evolve 85 generations + MRV Repair (0 collisions, <=6 periods/day)
    GA->>DB: Save substitutions + Append HMAC-SHA256 State-Anchored Audit Record
    P->>GA: Check & approve Syllabus Period Transfers (Present Donors -> Lagging Subject)
    P->>Viz: Export Mon-Sat Color-Coded HTML Board + 7:30 AM Duty Slips
```

---

## 3. Role-Based Access Control (RBAC) Matrix

| Role | Mint New Unique ID (`MINT_ID`) | View Routines & Board (`READ`) | Declare Syllabus Done | Modify Routine / Run GA (`WRITE`) | Verify Audit Chain |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **Unauthenticated** | Denied | Denied | Denied | Denied | Denied |
| **Teacher (`TEACHER`)** | Denied | Allowed | **Own Classes Only** | Denied | Denied |
| **Administration (`ADMIN`)** | Allowed *(+ Reg Secret)* | Allowed | Allowed | Allowed | Allowed |
| **Creator / Maintenance (`CREATOR`)** | Allowed *(+ Reg Secret)* | Allowed | Allowed | Allowed | Allowed |

---

## 4. Directory Layout

```text
school_routine_optimizer/
├── ACTIVITY_AND_CHANGE_LOG.md  # Plain-English discussion, change log & rulebook
├── README.md                   # Architecture diagrams & quick-start commands
├── school_routine_app.py       # Linear Step 1-to-6 daily script (readable by non-coders)
├── web_portal.py               # Local browser UI (login, GA runner, syllabus pool, rollback)
├── seed_school_data.py         # 40 placeholder teachers + 960-slot (Mon-Sat, P1-P8) prototype
├── data_importer.py            # CSV bulk loader to swap placeholders for real school data
├── verify_system.py            # 12-check automated security, GA & SQLite tamper test suite
├── _vault_core/                # Capability-sealed security, database, GA & visualization core
│   ├── __init__.py             # Single-use capability ring & .vault_secrets.env loader
│   ├── _auth_gate.py           # HMAC Teacher IDs, PBKDF2-SHA256, lockout & RBAC decorator
│   ├── _ledger_chain.py        # SQLite tables, syllabus credits & state-anchored audit chain
│   ├── _ga_solver.py           # Genetic Algorithm, MRV repair, swaps & late-arrival rollback
│   └── _visualizer.py          # Interactive Mon-Sat HTML board & 7:30 AM printable slips
├── data_templates/             # Auto-exported CSV templates ready for Excel editing
└── reports/                    # Generated routine_board.html & morning_slips_<date>.txt
```

---

## 5. Quick Start Commands

1. **Run Automated 12-Check Security & Algorithm Verification Suite:**
   ```powershell
   python verify_system.py
   ```
2. **Run Linear Daily Morning Workflow (Generates HTML Board & Duty Slips):**
   ```powershell
   python school_routine_app.py
   ```
3. **Launch Interactive Local Browser Portal (`http://127.0.0.1:8765`):**
   ```powershell
   python web_portal.py --port 8765
   ```
4. **Replace Placeholder Data Later Using CSV Spreadsheets:**
   Edit `data_templates/teachers_template.csv` and `data_templates/routine_template.csv` in Excel, then run:
   ```powershell
   python data_importer.py --teachers data_templates/teachers_template.csv --routine data_templates/routine_template.csv
   ```

