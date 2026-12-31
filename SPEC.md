# School Timetable Manager — Build Spec

**For:** a secondary school — single-user desktop app.
**Session reference:** Academic Session 2026-27.

---

## 0. Goal & non-negotiables

Replace the current two-spreadsheet workflow (teacher-wise + class-wise maintained separately, drifting out of sync) with ONE source of truth from which every view and every export is generated. Inconsistency must be structurally impossible.

- 100% offline, runs on one Windows PC, launched by double-clicking one icon.
- No server, no cloud, no login.
- Pure Python. Packaged to a single `.exe` with `flet pack`.

**Why this stack (decision record for req. A/B):** the task is deterministic constraint management, so plain software + a database is the right tool — not AI agents (non-deterministic, wrong for guaranteed clash-free scheduling) and not Google Sheets + Apps Script (works, but slow for constraint logic, browser/terminal launch, and can't cleanly do co-scheduled electives or a real solver). A **local Flet + SQLite** desktop app was chosen over Streamlit because the user wants one-click launch, a good interface, and no server/dependencies on a single PC; Flet packages to one double-click `.exe`, stays pure-Python (so SQLite + OR-Tools drop in), and needs no browser or hosting. OR-Tools is optional and used only for auto-generation / auto-resolve.

**Stack:** Flet (UI + packaging) · SQLite via stdlib `sqlite3` (one `.db` file) · pandas + openpyxl (XLSX) · reportlab (PDF) · stdlib `csv` + `zipfile` (CSV) · OR-Tools (optional auto-generation) · pytest (TDD).

**Workflow:** SDD + TDD. Write validation and render functions as failing pytest tests first, make them green, then wire the UI. Build in the layer order in §8.

---

## 0b. System boundaries & architecture layers

### Pinned stack versions
- **Python** 3.11+ (3.11 or 3.12).
- **Flet** ≥ 0.21 (UI + `flet pack`).
- **OR-Tools** ≥ 9.8 (optional layers only).
- **reportlab** ≥ 4.0 (PDF), **openpyxl** ≥ 3.1 + **pandas** ≥ 2.0 (XLSX), stdlib `csv`/`zipfile` (CSV).
- **pytest** ≥ 8.0.
- **SQLite** via stdlib `sqlite3` (bundled with Python — no separate install).
Pin these in `requirements.txt` with `>=` lower bounds; verify `flet pack` bundles OR-Tools into the `.exe` in an early spike.

### Architecture layers (dependencies point downward only)
```
┌─────────────────────────────────────────────┐
│  UI layer          app.py, ui/               │  Flet screens; renders results, no logic
├─────────────────────────────────────────────┤
│  Solver / Exports  solver.py, exports.py,    │  side modules; depend on logic + data only
│  / Importer        importer.py               │  (importer: file in → preview → explicit apply)
├─────────────────────────────────────────────┤
│  Logic layer       validation.py, views.py,  │  PURE Python; no Flet, no I/O; fully testable
│                    operations.py (compute)   │
├─────────────────────────────────────────────┤
│  Data layer        db.py, models.py, SQLite  │  single source of truth (assignments table)
└─────────────────────────────────────────────┘
```
Rule: UI → Logic → Data. The Logic layer never imports Flet or does file I/O, so the entire correctness of the timetable is testable with pytest + in-memory SQLite, no UI. This is enforced by CLAUDE.md law 4.2.

### Out of scope — this system deliberately does NOT have
- **No server, no cloud, no deployment environment.** It is a local double-click `.exe` on one laptop.
- **No network calls at runtime; fully offline.** No third-party APIs, no external services.
- **No authentication / no login / no multi-user.** Single user, single machine.
- **No caching layer.** The on-disk SQLite file is the store; there is nothing to cache.
- **No web frontend, no framework backend, no Docker, no ORM.** (See CLAUDE.md "do NOT introduce".)
- **No transport encryption** — nothing is transmitted. (Optional email-send, if ever added, is the only exception and is out of v1.)

If a task appears to require any of the above, the requirement has been misread — stop and flag it.

### Local data & safety posture (stands in for "security")
- The only asset is the local `data/timetable.db` file. **Back it up** (a copy-to-folder or "export .db" action is enough); losing it loses the timetable.
- **Parameterized SQL only** (`?` placeholders) — never string-format values into queries (CLAUDE.md §5).
- No secrets, credentials, or personal data beyond staff names and the schedule itself.

---

## 1. Core domain facts (derived from the school's real timetables — must be honored)

1. **Assignment grain is (teacher × weekday × period), NOT (teacher × period).** A single period column frequently holds two different subjects split by weekday, e.g. `P.ST 10A (1,2,3), ENG 2B(4,5)` = P.St on Mon–Wed, English on Thu–Fri in the same period slot. Days are numbered **1–5 = Monday–Friday**. Periods are **I–VII (1–7)**.

2. **Day-split display notation must be preserved.** Store one row per day; the exporter compresses consecutive/identical assignments into `Subject Class(1,2,3)` form. `(1,2,3,4,5)` (all week) shows with no day suffix.

2b. **Split regular subject across the week (two teachers, one regular slot).** A single **regular** slot (one of the 630 — NOT a tukra) may be partitioned by weekday across two (or more) different subjects taught by different teachers, together filling the whole week. Real example, class 10 both sections: `P.St / Zulfiqar (1,2,3), TJQ / Haroon (4,5)` — Pakistan Studies Mon–Wed by Zulfiqar, TJQ Thu–Fri by Haroon; jointly = one full-week regular subject. Handled by the per-day grain (3 rows for one teacher + 2 for the other, same class-section/period, `slot_type='regular'`). **Hard rule: the day-parts must cover all 5 days exactly once — no gap, no overlap.** Counts as exactly ONE filled regular slot per day toward the 630. Renders exactly as shown via `compress_days`.

3. **Elective block (Computer/Biology).** For grades 9 and 10, both sections split at ONE shared slot: Computer students (both sections) with the Computer teacher in one room, Biology students (both sections) with the Bio teacher in another. Moves as ONE unit. Renders class-wise as a combined cell `Comp / Bilal, Bio / Sadia`; teacher-wise as separate rows (`Comp 9A` for Bilal, `BIO 9AB` for Sadia).

4. **Combined-section teaching ("AB").** Independently of electives, a teacher may teach both sections together, e.g. `Comp 10AB`, `BIO 9AB`. Validation must treat this as covering BOTH sections, not leaving one vacant.

5. **Per-teacher period targets, not a global 25.** Real totals range 10 → 27 (VP=10; PTIs/librarian/lab ≈ 14–24; most teaching staff 25–27). Each teacher has their own target.

5b. **Class master → period-1 lock.** Some teachers are the class master of a class-section. Hard constraint: period 1 on **all 5 days (Mon–Fri)** for that class is reserved for the master, teaching the master's designated subject. Stored in `class_masters`; enforced by `check_class_master_locks`; protected during chain-moves.

5c. **Single source of truth = automatic teacher↔class consistency.** Teacher-wise and class-wise are two renders of the same `assignments` table, regenerated on every change. They can never drift out of sync (the core problem being solved). No edit updates one view without the other.

6. **Non-academic timetabled slots exist:** Nazra, TJQ, Tables, PT, GK, Islamiat are real class periods (part of the 630). **"Library" is NOT a subject and NOT part of the 630** — it is only a personal filler label on the librarian's own schedule (showing he sits in the library during free periods), handled as a teacher-schedule annotation, never a class-section assignment. "Subject" for real slots is free-form; some slots have no room.

7. **Names must be canonical.** Source data has G.Sc/GSC/G. Sc, Comp/Com/COM, Urdu/URDU, WaleedM vs WaleedZ. Use dropdown-selected teacher_id + subject_id everywhere (no free typing) so all views stay consistent. Each teacher has a full name AND a short name (short name drives the compact class-wise view).

8. **Grade period-capacity is fixed, and lower grades have "extra periods" (tukry).** All classes run 7 daily periods. Grades 6–10 have exactly 7 subjects → 0 extras. Grades 4–5 have 6 subjects → **1 extra**. Grades 1–3 have 5 subjects → **2 extras**. Stored per class-section as `capacity` + `extras`.

9. **Tukry (extra periods) are a distinct slot type.** NOT a fixed weekly assignment — filled **per-day** with whatever teacher needs periods to reach their weekly target (slack for balancing counts), and **day-split like regular periods** (e.g. `Urdu/Irfan(1,2), PT/Irfan(3,4,5)` = Irfan teaches Urdu Mon–Tue, PT Wed–Fri in one extra slot). A tukra's label has **two possible sources**: (a) a **regular subject** re-taught (e.g. period 1 English → extra period also English — reuses that subject's canonical name + short form), or (b) a **free-text custom label** ("Writing Skill", "Maths Tables"), renamable anytime. So a tukra row uses either `subject_id` (re-teach) or `custom_subject` (novel label).

10. **Every subject needs a short form.** Regular subjects carry `short_form` on `subjects`; tukry carry an auto-suggested, editable `custom_short`. All paper/export views use short forms.

11. **Teachers join and leave; assignments must never vanish.** When a teacher leaves, their assignments are **orphaned** (re-pointed to the "Unassigned" sentinel, keeping class/day/period/subject) — they become visible open slots needing a teacher, NOT silent vacancies. An "open slot" is a first-class concept: whether from a departed teacher, an uncovered class, or an empty tukra, all appear in one "needs a teacher" list, and assigning any of them is the same operation. Joining a teacher (replacement or pool addition) means taking open slots. Departure record handling is **asked each time** (keep inactive for possible return, or delete). If the departed teacher was a class master, the P1 lock is flagged as specifically needing a new master.

12. **The 630-slot conservation law (master invariant).** The school has 18 class-sections × 7 periods × 5 days = **630** weekly slots. Composition cross-check: regular subject-periods = (10 classes×7)+(4×6)+(4×5) = 114/day ×5 = **570**; extras (tukry) = (4×1)+(4×2) = 12/day ×5 = **60**; 570+60 = **630**. Every slot must be assigned **exactly once** — count 0 = unassigned hole, count ≥2 = double-booking. A **split-regular slot** (e.g. P.St days 1–3 + TJQ days 4–5) is still ONE weekly slot inside the 570: each of its 5 days is covered exactly once by whichever teacher is scheduled that day, so it neither adds to nor subtracts from the 630. This single accounting identity subsumes clash + vacancy detection and is the app's strongest guarantee. The 18/7/5 grid total and the 570+60 composition total must always agree; divergence = structural error. (Note: the 630 grid total is fixed; if grade structure ever changes, capacities in `class_sections` are the single source and the expected totals recompute from them — never hard-code 630 without deriving it from `class_sections`.)

---

## 2. SQLite schema (DDL)

```sql
CREATE TABLE teachers (
    id             INTEGER PRIMARY KEY,
    full_name      TEXT NOT NULL CHECK (full_name <> ''),          -- "Mr.Muhammad Bilal, C/Ins"
    short_name     TEXT NOT NULL CHECK (short_name <> ''),          -- "Bilal"  (class-wise view)
    designation    TEXT,                   -- VP, SST, TGT, EST, PTI, Intern...
    target_periods INTEGER NOT NULL CHECK (target_periods BETWEEN 0 AND 40),       -- per-teacher weekly target (0–40 bounds)
    active         INTEGER NOT NULL DEFAULT 1,  -- 0 = left school (kept for history/return)
    left_date      TEXT                    -- ISO 8601 date (YYYY-MM-DD), or NULL if active
);

-- Sentinel teacher for orphaned slots. Seed one row: id=0, name "Unassigned".
-- Departed teachers' assignments point here until a real teacher takes them.

CREATE TABLE subjects (
    id             INTEGER PRIMARY KEY,
    canonical_name TEXT NOT NULL UNIQUE CHECK (canonical_name <> ''),    -- "G.Sc", "Comp", "Urdu", "PT", "Islamiat"
    short_form     TEXT NOT NULL CHECK (short_form <> '' AND LENGTH(short_form) <= 12)            -- compact label for paper timetable (max 12 chars)
);

-- Master list of class-sections (also where elective-block students sit).
-- Replaces the old "rooms" table — the room IS the class-section here.
CREATE TABLE class_sections (
    id       INTEGER PRIMARY KEY,
    name     TEXT NOT NULL UNIQUE CHECK (name <> ''),          -- "6-A", "7-B", "10-A"...
    grade    TEXT NOT NULL CHECK (grade <> '' AND CAST(grade AS INTEGER) >= 1 AND CAST(grade AS INTEGER) <= 10),                 -- "1" through "10" (categorical; use CAST for numeric range check)
    section  TEXT,                          -- "A" / "B" / NULL
    capacity INTEGER NOT NULL CHECK (capacity IN (5, 6, 7)),              -- filled subject-periods (6-10:7, 4-5:6, 1-3:5)
    extras   INTEGER NOT NULL DEFAULT 0 CHECK (extras IN (0, 1, 2))     -- tukra slots (6-10:0, 4-5:1, 1-3:2)
);

-- Grain: one row per teacher per weekday per period.
-- Class identity: class_section_id is the single source of truth. Join to class_sections for display.
CREATE TABLE assignments (
    id             INTEGER PRIMARY KEY,
    teacher_id     INTEGER NOT NULL REFERENCES teachers(id) ON DELETE RESTRICT,
    class_section_id INTEGER NOT NULL REFERENCES class_sections(id) ON DELETE RESTRICT,
    day            INTEGER NOT NULL CHECK (day BETWEEN 1 AND 5),
    period         INTEGER NOT NULL CHECK (period BETWEEN 1 AND 7),
    slot_type      TEXT NOT NULL DEFAULT 'regular'
                   CHECK (slot_type IN ('regular','tukra')),
    subject_id     INTEGER REFERENCES subjects(id) ON DELETE RESTRICT,  -- regular slot, OR a tukra re-teaching a real subject
    custom_subject TEXT,                    -- tukra with a novel label ("Writing Skill"); NULL if tukra uses subject_id
    custom_short   TEXT CHECK (custom_short IS NULL OR LENGTH(custom_short) <= 12),                    -- editable short form (max 12 chars), only when custom_subject is used
    group_type     TEXT NOT NULL DEFAULT 'single'
                   CHECK (group_type IN ('single','combined_AB','elective_block')),
    block_id       INTEGER REFERENCES elective_blocks(id) ON DELETE RESTRICT,
    -- regular: must use subject_id, no custom.
    -- tukra: EITHER a regular subject_id (re-teaching English/Maths) OR a custom_subject label — exactly one.
    CHECK (
      (slot_type='regular' AND subject_id IS NOT NULL AND custom_subject IS NULL)
      OR (slot_type='tukra' AND (
            (subject_id IS NOT NULL AND custom_subject IS NULL)
         OR (subject_id IS NULL     AND custom_subject IS NOT NULL)))
    )
);


-- One row per block instance (grade + shared slot). Moves as one unit.
-- Before deleting a block, clear its assignments (re-point or orphan).
CREATE TABLE elective_blocks (
    id                  INTEGER PRIMARY KEY,
    grade               TEXT NOT NULL,       -- "9" or "10"
    day                 INTEGER NOT NULL CHECK (day BETWEEN 1 AND 5),
    period              INTEGER NOT NULL CHECK (period BETWEEN 1 AND 7),
    computer_teacher_id INTEGER NOT NULL REFERENCES teachers(id) ON DELETE RESTRICT,
    bio_teacher_id      INTEGER NOT NULL REFERENCES teachers(id) ON DELETE RESTRICT,
    computer_room_id    INTEGER REFERENCES class_sections(id) ON DELETE RESTRICT,
    bio_room_id         INTEGER REFERENCES class_sections(id) ON DELETE RESTRICT
);
-- One row per (teacher is master of a class-section). Locks period 1, all 5 days.
CREATE TABLE class_masters (
    id                INTEGER PRIMARY KEY,
    teacher_id        INTEGER NOT NULL REFERENCES teachers(id) ON DELETE RESTRICT,
    class_section_id  INTEGER NOT NULL REFERENCES class_sections(id) ON DELETE RESTRICT,
    subject_id        INTEGER NOT NULL REFERENCES subjects(id) ON DELETE RESTRICT,  -- subject master teaches P1
    UNIQUE (class_section_id)                -- one master per class-section
);
```

Schema notes:
- P0 defines the schema and structural CHECK constraints only. Runtime validation (check_* functions) is P1.
- A block's two `assignments` rows (one per teacher, `group_type='elective_block'`, `block_id` set) must be written together by P4 operations; P0 structures the tables and FKs only.
- All IDs are opaque; never assume contiguity or sequence. Use COUNT(*), not MAX(id).
- Grade is a categorical label (TEXT "1"..."10"), never lexically range-compared. Use explicit set or CAST(grade AS INTEGER) for numeric logic.

---

## 3. Validation functions (write as pytest tests FIRST)

Each returns `list[Violation]` where `Violation = {kind, day, period, detail, refs}`. Empty list = clean.

- `check_conservation(db)` — **the master invariant.** Derive the expected slot set from `class_sections` (Σ capacity + Σ extras across all sections × 5 days; for the real school = 570 regular + 60 tukra = 630). Then verify: (a) total assignments == expected total; (b) every (class-section × day × period) cell has assignment-count exactly 1 — report every cell with count 0 (unassigned) and count ≥2 (double-booked); (c) the regular-vs-tukra composition matches (570 vs 60). This one check subsumes clashes + vacancies and is the strongest guarantee; run it after every mutation and show a headline status like "628/630 assigned — 2 open, 0 clashes". Never hard-code 630; always recompute from `class_sections`.
- `check_split_regular(db)` — for any **regular** slot (class-section × period) filled by more than one teacher/subject across the week, verify the day-parts form a clean partition of Mon–Fri: every day 1–5 covered exactly once, no gap, no overlap. A gap = that day's cell is a hole (already caught by conservation); an overlap = two teachers on the same day (a clash). This makes split-regular slots like `P.St/Zulfiqar(1,2,3), TJQ/Haroon(4,5)` valid while enforcing full 5-day coverage.
- `check_teacher_clashes(db)` — no teacher assigned to >1 place at the same (day, period). Scans `assignments` at day-grain, so day-splits are handled correctly and blocks (which write real rows) are included. (The conservation check catches per-*cell* double-booking; this catches a *teacher* being in two different cells at once.)
- `check_vacancies(db)` — for each class-section, the number of filled **regular** subject-periods per day must meet its `capacity`; `combined_AB` and `elective_block` count as covering BOTH sections. Slots pointing at the "Unassigned" sentinel (departed-teacher orphans) are reported as **open slots needing a teacher**, distinct from never-created vacancies. **Tukra slots are NOT vacancies** — an empty extra is legitimate open slack, reported separately as "available to fill". Only a missing *regular* slot is a true vacancy.
- `check_period_counts(db)` — for each teacher, total assigned rows compared to `target_periods`; flag over and under with the delta. Pair with `list_open_tukry(db)` which returns unfilled extra slots, so under-target teachers can be topped up by assigning them a tukra.
- `check_block_integrity(db)` — for each block at (grade, day, period): both sections of the grade have no other subject that slot; both block teachers are otherwise free that slot; the two rooms don't collide with another class.
- `check_class_master_locks(db)` — for every row in `class_masters`, period 1 on **all 5 days** for that class-section must be that teacher teaching that subject. Empty or someone else = violation. (Hard constraint.)

`run_all_validations(db)` aggregates. UI shows results live and highlights offending cells.

---

## 4. Views (generated from the same tables — cannot disagree)

- `generate_teacher_view(db)` → rows = teachers, cols = periods I–VII, cells use day-split compression; includes per-day and weekly totals.
- `generate_class_view(db)` → rows = class-sections, cols = periods I–VII, cells `Subject / ShortName`, elective slots as combined cells.

Shared helper `compress_days(assignments_for_cell)` → produces `Subject Class` or `Subject Class(1,2,3)`; omits suffix when all of 1–5 present. Label source: regular subject's `short_form`; for tukry, the re-taught subject's `short_form` if `subject_id` is set, else the `custom_short`. Handles day-split tukry (`Urdu/Irfan(1,2), PT/Irfan(3,4,5)`) identically to regular splits. Used by both views and all four exports.

---

## 5. Everyday operations

Every operation runs through a **transactional preview**: compute the full effect in memory, show it (with highlights where cells change), and only write to the DB when the user approves. Cancel = nothing changed. This guarantees no half-applied edits and full undo, and keeps teacher-view and class-view from ever disagreeing.

### 5a. Guided timetable builder (stage 1)

Flow: select a teacher (dropdown) → assign their 5–6 compulsory subject+class-section pairs (e.g. Islamiat 6-A). Repeat per teacher until the grid fills. As each assignment lands, live validation flags any clash immediately.

**Class-master handling.** When a teacher is set as master of a class-section (`class_masters` row), the builder auto-reserves and pins **period 1 on all 5 days** for that class to the master's subject, and `check_class_master_locks` enforces it thereafter. These pinned cells are visually marked as locked and are protected during moves (a chain-move may not displace a class-master P1 lock unless the user explicitly unlocks it).

**Split-regular handling.** The builder lets a single regular slot be filled as a day-partition across two teachers/subjects in one action — e.g. set `days 1–3 = P.St/Zulfiqar` and `days 4–5 = TJQ/Haroon` for class 10 both sections. `check_split_regular` then enforces full 5-day coverage with no gap/overlap. Editing or moving such a slot respects the partition.

### 5b. Change a teacher's subject safely (requirement 2)

`preview_reassign(db, assignment_id, **changes)` computes the resulting timetable **without committing** and returns the new violation list. The UI shows exactly what would break (clash/vacancy/count/master), highlighted, and offers **Apply / Cancel**. So frequent subject changes never commit a hidden clash — you always see conflicts first, then decide. `reassign(...)` commits only after approval.

### 5c. Move a period with chain-of-clashes resolution (requirement 3 — the core engine)

Moving a period (e.g. 4B-Islamiat period 8 → period 3) often displaces an existing assignment, whose relocation displaces another, and so on — a **cascade** that continues until it settles or is proven impossible. Two modes:

**Mode A — Guided manual cascade (build first).**
`start_move(db, assignment_id, target_day, target_period)` opens an in-memory *pending-move session*. If the target is occupied, the app highlights the conflict and prompts: where should the displaced assignment go? Each answer may create the next conflict; the session tracks the whole chain. Cell states while pending: **yellow = moved this session**, **red = still-unresolved clash**, **grey-lock = protected (class-master P1, elective block)**. The session **cannot be committed while any red remains**. `commit_move_session()` writes the entire chain atomically; `cancel_move_session()` reverts all of it. Every touched cell stays highlighted after commit so the user can see the full set of changes made.

**Mode B — Automatic resolver (build later, optional).**
`auto_resolve_move(db, assignment_id, target_day, target_period)` searches for the shortest chain of moves that ends with **zero violations**, respecting all hard constraints (class-master P1 pins, per-teacher targets, elective-block coupling, AB-combined coverage, teacher clashes). Implement as a bounded swap/Kempe-chain search (or hand the pinned+free variables to OR-Tools and let it solve the remainder). Returns the complete proposed plan as a highlighted preview; user approves or rejects in one click. Same atomic commit + full highlight as Mode A.

> **Mode C — the resolver this is actually about (FEAT-090, 2026-08-11). Read
> this before either mode above.**
>
> Modes A and B both got the **unit** wrong, and both are confined to one
> class-section. **A regular subject is taught the whole week by the same
> teacher**, so class 10-A period 4 is *five rows that move together* — the
> example above ("period 8 → period 3") is a whole-week move, not a Thursday
> move. Moving one day fragments the subject across two periods, and
> `check_split_regular` passes the result because the days still partition
> cleanly, so nothing reported it. And the real cascade **crosses
> class-sections** by its third step, which Mode A cannot express and Mode B
> refuses outright.
>
> `resolver.find_resolution_plans(db, class_section_id, period, target_period)`
> works on weekly columns, crosses sections, and returns **several complete,
> written plans**, shortest first, each already proved clean against
> `run_all_validations`. The user picks one, **approves it a step at a time
> with nothing written until the last step**, and can **undo it afterwards**
> from a journal that survives a restart. Tukry are excluded: an extra period
> is one day's slack and simply goes to a teacher who is free then.
> See `docs/specs/FEAT-090.md`.

### 5d. Other operations

- `move_block(db, block_id, new_day, new_period)` — relocates both teachers + both sections at once (also runs through preview).
- `swap_periods(db, a_id, b_id)`
- `set_target(db, teacher_id, n)`
- `set_class_master(db, teacher_id, class_section_id, subject_id)` — creates the P1 lock.

### 5e. Tukra (extra-period) operations

Tukry are filled **per-day** (same grain as regular slots), so they support the `(1,2)` day-split notation via `compress_days`.

- `fill_tukra(db, class_section_id, day, period, teacher_id, subject_id=None, label=None)` — assign a teacher to an open extra slot for one or more days. Provide EITHER `subject_id` (re-teaching a regular subject like English — reuses its name + short form) OR `label` (novel custom text — auto-suggests an editable `custom_short`). Fill different days with different subjects to build splits like `Urdu/Irfan(1,2), PT/Irfan(3,4,5)`.
- `rename_tukra(db, assignment_id, label=None, short=None)` — change a custom tukra's label/short anytime. (For a re-teach tukra, switch its `subject_id` instead.)
- `clear_tukra(db, assignment_id)` — empties the slot (or just some days) back to open slack.
- `list_open_tukry(db)` — all unfilled extra slots, per day, for balancing under-target teachers.
- Short-form auto-suggest (custom labels only): small dict of common labels → short forms ("Writing Skill"→"W.Skill", "Maths Tables"→"Tables"); fallback to a generated abbreviation; always editable. Re-teach tukry just use the subject's existing `short_form`.

### 5f. Teacher lifecycle (join / leave / handover)

- `add_teacher(db, full_name, short_name, designation, target_periods)` — adds a teacher with an empty schedule (replacement or pool addition). Open/orphaned slots and tukry can then be assigned to them.
- `remove_teacher(db, teacher_id, keep_record: bool)` — **orphans** all their assignments (re-points to the "Unassigned" sentinel, preserving class/day/period/subject), then either sets `active=0`+`left_date` (keep for possible return) or deletes the record — the UI **asks each time** which. If they were a class master, emit a specific "needs new master for <class> P1" flag.
- `reassign_all(db, from_teacher_id, to_teacher_id)` — **bulk handover**: moves every slot from one teacher to another in one action (straight replacement), then runs validation to surface any clash the receiver now has. Runs through transactional preview.
- `list_open_slots(db, search=None)` — all slots pointing at "Unassigned" (departed-teacher orphans + uncovered regular slots) plus open tukry, in one place. Optional `search` filters by class, section, subject, day name, or period (e.g. "9A Mon", "Islamiat", "period 3"). This is the backing list for the **assignment picker**: when assigning work to a teacher, the dropdown shows **only unassigned slots** of the 630 — so double-booking is structurally impossible — with a search box to jump to the exact slot fast. Assigning any one is the same `reassign`/`fill_tukra` operation.
- Slot-by-slot reassignment uses the normal cell edit; bulk uses `reassign_all`. **Both paths available.**

Reactivation: a kept-inactive teacher can be set `active=1` again if they return, retaining their record.

---

## 6. Exports — four formats × three file types, one "Export All" button

Every format is produced from the same tables via `exports.py`. Each of the four formats is exported to **PDF, CSV, and XLSX**. Match the school's existing layouts exactly:

1. **Concise teacher-wise** (one page): columns `S.# | Name+designation | I..VII | Total Ps`; one row per teacher; day-split notation in cells. (Matches the "TIMETABLE ... 2026-27" teacher sheet.)
2. **Concise class-wise** (one page): columns `S.# | Class | I..VII`; one row per class-section; cells `Subject / ShortName`; combined elective cells. (Matches the "(Classwise)" sheet.)
3. **Detailed per class** (one table/sheet per class): heading = class name; columns = Mon–Fri; rows = periods 1–7. (Req format 3 — "one class in the heading, days in columns, periods 1–7 in rows".)
4. **Detailed per teacher** (one table/sheet per teacher): heading = teacher name; first column = days Mon–Fri; top row = periods I–VII; trailing `Total Ps` column + per-day totals. (Req format 4 — "teacher's name in heading, days in first column, periods on top row". Matches the per-teacher detailed sheet.)

### File-type rules per format

Build one data-shaping function per format that returns structured rows, then three thin writers (`to_xlsx`, `to_csv`, `to_pdf`) consume that shape. Never regenerate data per file type — shape once, write three ways.

- **XLSX** (openpyxl): formats 1 & 2 → single sheet; formats 3 & 4 → one sheet per class / per teacher.
- **PDF** (see library note): all four supported fully. Formats 1 & 2 = one table, landscape, fits a page. Formats 3 & 4 = one table **per page** with a page break between each class / teacher (heading = class or teacher name).
- **CSV** (stdlib `csv`): formats 1 & 2 → one flat `.csv` each. Formats 3 & 4 are *many tables*, which a single CSV can't separate into sheets — so export each as a **`.zip` of individual CSVs** (one file per class / per teacher, named e.g. `Bilal.csv`, `10A.csv`). This keeps each table clean and re-openable. (Alternative if a zip is unwanted: one stacked CSV with a blank + heading row between tables — but default to the zip.)

**PDF library:** use **reportlab** (`pip install reportlab`) with its `Table`/`TableStyle` + `SimpleDocTemplate`; it packages cleanly into the `.exe` and gives full control over borders, headings, page breaks, and landscape orientation. (Avoid HTML-to-PDF engines like weasyprint/wkhtmltopdf — they add heavy external binaries that complicate `flet pack`.)

### Output naming

Write to `exports/` with clear names, e.g. `concise_teacherwise.pdf` / `.csv` / `.xlsx`, `concise_classwise.*`, `detailed_by_class.pdf` / `detailed_by_class_csv.zip` / `.xlsx`, `detailed_by_teacher.*`. "Export All" writes all 4 × 3 in one click.

Sharing: app generates files in one click; user attaches manually to WhatsApp/email. (Optional later: `smtplib` + Gmail app password for one-click email with attachments.)

---

## 7. Flet UI

> **P8 amendment (2026-08-08).** The list below is the original description and
> still governs *what* each screen is for. Three things were added or corrected
> after an audit found the shipped UI could not reach 60 of the 630 slots — see
> `docs/specs/P8-OVERVIEW.md`, and the four bullets marked **[P8]** below.
> Two rules now bind every screen: **every screen subscribes to the refresh bus**
> (`docs/specs/FEAT-080.md`) so one write repaints every view derived from it,
> and **no screen ever asks the user to type a database id**
> (`docs/specs/FEAT-082.md`).

- **[P8] Class Editor** — one class-section's day × period grid, the grain the
  `assignments` table actually has, where **a tukra is simply the cell past
  `capacity`**. This is the screen that makes 630 reachable at all; without it
  the app's ceiling was 570 (`docs/specs/FEAT-081.md`).
- **Builder screen** (stage 1): select teacher → add subject+class pairs; class-master toggle that auto-pins period 1 (all days).
- Grid view with a **Teacher-wise ↔ Class-wise** toggle (same data, two renders).
- Click a cell to edit; teacher and subject chosen from **dropdowns** (canonical ids only). Subject-change shows a **preview of resulting clashes** with Apply / Cancel.
- **Chain-move mode**: pick a period, choose a target; the app walks the cascade, highlighting yellow (moved) / red (unresolved) / grey-lock (protected); commit only when no red remains; auto-resolver button proposes a full plan to approve.
- Live **validation panel** listing clashes / vacancies / count mismatches / master-lock breaks; offending cells highlighted.
- Dedicated **Elective Block editor**: pick grade → shared period → Computer teacher/room + Bio teacher/room; move as one unit.
- **Generate timetable** button (runs OR-Tools draft).
- **Teacher management panel**: add teacher; remove teacher (asks keep-inactive vs delete); bulk "hand over all slots from A → B"; an **Open Slots** list (departed-teacher orphans + uncovered slots + open tukry) where any item is one click to assign.
- **Assignment picker**: when giving work to a teacher, show **only unassigned slots** (of the 630) in the dropdown, with a **search box** filtering by class/section/subject/day/period so the exact slot is one type away. Prevents double-booking by construction.
- **Conservation status bar** (always visible): live headline like "628 / 630 assigned · 2 open · 0 clashes", recomputed after every change; clicking "open" jumps to the open-slots list.
  **[P8 correction]** The headline leads with what is genuinely **done** — filled
  **and** staffed — because an orphaned period still occupies its cell and
  counting it overstated readiness: `611/630 filled · 19 need a teacher ·
  0 clashes`. Green is reserved for `staffed == total`
  (`docs/specs/FEAT-086.md`).
- **[P8] Open Slots screen** — slot-first: every period that still needs a
  teacher, each row with its own teacher picker, plus a bulk "give all unstaffed
  periods to X" for the leaver/replacement case. The teacher-first picker above
  answers the opposite question and both are kept (`docs/specs/FEAT-084.md`).
- **[P8] Import tab** — load the school's existing roster and timetable from CSV
  (long, or the teacher-wise grid the school's own sheets use, including Req 9's
  `(1,2,3)` day-suffix), with a preview before anything is written
  (`docs/specs/FEAT-083.md`).
- **[P8] Search on the Grid** ("Find a teacher or class", with a "showing N of M"
  counter) — a route to any row that does not depend on scrolling behaving on a
  particular screen size (`docs/specs/FEAT-087.md`).
- **[P9] Move flow, plan-first** — clicking Move on a **regular** period offers
  several complete written plans for the whole-week move, each step explained;
  the chosen one is approved step by step with nothing saved until the last;
  clicking Move on an **extra** period instead offers only the teachers who are
  free at that day and period. **Undo / History** in the app bar puts any saved
  change back (`docs/specs/FEAT-090.md`).
- **Export All** button (writes the four formats × three file types).

---

## 8. Build order (layer by layer, TDD green-first)

0. Schema (incl. `class_sections`, `class_masters`, tukra fields on `assignments`, `active` flag + "Unassigned" sentinel teacher id=0) + DB init + seed teachers/subjects (with short forms) + class-sections with capacity/extras from real data.
1. `compress_days` helper (short-form aware) + tests.
2. Validation functions incl. `check_conservation` (the 630 master invariant — build this first, it subsumes clash+vacancy), `check_split_regular` (5-day partition of shared regular slots), `check_class_master_locks`, capacity-aware `check_vacancies`, `list_open_slots` (searchable) + tests (the heart — green before UI).
3. View generators + tests.
4. Export module — 4 formats × 3 file types (PDF/CSV/XLSX); shape-once + three writers; tests on shape.
5. Transactional preview core (`preview_reassign`, pending-session model) + tukra operations + teacher lifecycle (`add`/`remove`/`reassign_all`/`list_open_slots`) + tests.
6. Flet UI: builder screen, grid + toggle, cell edit with subject-change preview, validation panel.
7. Chain-move Mode A (guided manual cascade) + highlighting + atomic commit/cancel + tests.
8. Elective block editor + `move_block`.
9. Chain-move Mode B (auto-resolver) + OR-Tools auto-generation.
10. `flet pack` → single `.exe`.

**P8 (added 2026-08-08, after 0–10 were all marked done).** An audit found the
app unusable while 412 tests were green: 60 of the 630 slots had no reachable
screen, nothing refreshed after a write, and raw database ids were the
interface. The build order gains a rule and three steps.

11. **Reachability guards** (`tests/test_ui_wiring.py`) — every public operation
    is referenced from a screen; no screen asks for a database id; every screen
    subscribes to the refresh bus; the shell builds; every tab can scroll to all
    of its content. `docs/specs/FEAT-085.md`.
12. **Import the real data** — roster + existing timetable from CSV; production
    seed separated from the test fixture. `docs/specs/FEAT-083.md`.
13. **Scripted packaging** — `python build.py` (not a bare `flet pack`), then
    `--diagnose` on the fresh build. `docs/specs/FEAT-070.md` Amendments.

> **The rule this phase adds (CLAUDE.md §6, amended):** a layer is not done when
> its own tests pass — it is done **when a user can reach it**. Any new mutation
> ships with the screen that reaches it, in the same change. This applies to
> every step above, retroactively.

---

## 9. OR-Tools model (build last, optional)

Variables per (class-section, day, period) → teacher+subject. Hard constraints: no teacher clash; no vacancy; each teacher ≤ target; **class-master period-1 pins (all 5 days)**; elective-block coupling (both block teachers share the slot, both sections of that grade locked to electives that slot); AB-combined slots occupy both sections. Solver emits a conflict-free draft the user then hand-adjusts. The same solver core powers chain-move Mode B (auto-resolver) by fixing all cells except the displaced ones and solving the remainder.

---

## 10. Requirements traceability (MY_REQUIREMENTS.md → where satisfied)

Every requirement from MY_REQUIREMENTS.md, mapped to the part of this spec that fulfills it. Use this to verify coverage.

| Req | Requirement | Satisfied in |
|-----|-------------|--------------|
| A | Automate timetable; keep teacher↔class in sync | §0 (single source of truth); fact 5c; §4 views |
| B | Best solution; offline single-PC; one-click; good UI; not Streamlit | §0 non-negotiables + decision record; §7 UI; build step 10 (`.exe`) |
| 1 | Computer/Bio elective block (9 & 10, both sections, moves together) | fact 3; `elective_blocks` table; `move_block` §5d; editor §7; OR-Tools §9 |
| 2 | Four formats, shareable, downloadable | §6 formats 1–4 |
| 2 | PDF **and** CSV (plus Excel) | §6 file-type rules (XLSX/PDF/CSV, zip for 3&4) |
| 2 | Immediately WhatsApp/email | §6 sharing (one-click generate + manual attach; optional SMTP) |
| 3 | Builder: pick teacher → 5–6 subject+class pairs | §5a builder |
| 3 | Class master: P1 reserved, all 5 days | fact 5b; `class_masters`; `check_class_master_locks`; §5a |
| 4 | Change subject with clash detection + quick check | §5b `preview_reassign`; `run_all_validations` |
| 5 | Move period; chain-of-clashes; highlight all changes; both modes | §5c Mode A (manual) + Mode B (auto); highlight states |
| 6 | Fixed capacities (7 / 6+1 / 5+2) | fact 8; `class_sections.capacity/extras` |
| 7 | Tukry: not weekly-fixed; balance counts; rename subject anytime | fact 9; §5e `fill_tukra`/`rename_tukra`/`clear_tukra` |
| 8 | Tukra can re-teach a regular subject | fact 9; `fill_tukra(subject_id=…)`; schema CHECK |
| 9 | Tukra day-notation (1,2)=Mon,Tue | fact 9; per-day grain; `compress_days` |
| 10 | Short forms for all subjects; tukra auto-suggest + editable | fact 10; `subjects.short_form`; `custom_short`; §5e |
| 11 | Add/remove teacher; assignments become open; ask each time; bulk + slot-by-slot handover | fact 11; §5f `add_teacher`/`remove_teacher`/`reassign_all`; reactivation |
| 12a | Split-regular slot (P.St+TJQ), full 5-day partition | fact 2b; `check_split_regular`; §5a split-regular handling |
| 13 | 630 conservation; dropdown shows only unassigned; searchable | fact 12; `check_conservation`; §5f `list_open_slots(search=…)`; §7 picker + status bar |
| 14 | Library not a subject, not in 630 | fact 6; excluded from `subjects` seed |

All 16 requirement items map to concrete spec elements. No requirement is unaddressed.

### 10a. P8 amendment — mapped is not the same as reachable

The table above was accurate and the software was still unusable. Every row of
it pointed at a real, tested function; several of those functions had **no
screen that called them**, so the requirement was satisfied in the codebase and
not in the product. Reqs 7–10 (tukry) and Req 12a (split-regular) were in that
state at delivery — 60 of the 630 slots.

Traceability therefore now names the **screen**, not only the function:

| Req | Reachable from | Spec |
|-----|----------------|------|
| 1 | Elective Blocks tab (grade → shared period → both rooms; move as a unit) | FEAT-054 |
| 3, 4 | Builder tab; Class Editor cell → fill / change subject with preview | FEAT-051, FEAT-052, FEAT-081 |
| 5 | Class Editor cell → Move (chain-move starts from a **cell click**, never a typed id); "Resolve automatically" reaches Mode B | FEAT-044, FEAT-061, FEAT-082 |
| 6 | Class Editor's per-class `DayQuota` — read from `class_sections`, so 7 / 6+1 / 5+2 each render correctly | FEAT-081 §2.2 |
| **7, 8, 9, 10** | **Class Editor — a tukra is the cell past `capacity`**; fill / rename / clear | **FEAT-081** |
| 11 | Teachers tab (add/remove/handover) **and** Open Slots tab (the orphans a removal leaves) | FEAT-045, FEAT-084 |
| **12a** | **Class Editor cell → "Split across days"** | **FEAT-081, FEAT-043** |
| 13 | Status bar (`staffed/total`), Open Slots tab, Grid search | FEAT-086, FEAT-084, FEAT-087 |
| 2 (data in) | Import tab — the existing timetable is loaded, not re-typed | FEAT-083 |

Enforced mechanically by `tests/test_ui_wiring.py` (FEAT-085), not by re-reading
this table.
