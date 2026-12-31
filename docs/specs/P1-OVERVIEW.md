# P1 — Core Logic Overview

**Phase:** P1 (validation layer — CLAUDE.md §6 calls this "the heart"; test it hardest)
**Features:** FEAT-010 (`compress_days`) · FEAT-011 (`check_conservation`) · FEAT-012 (`check_split_regular`) · FEAT-013 (`check_teacher_clashes` / `check_vacancies` / `check_period_counts`) · FEAT-014 (`check_class_master_locks`) · FEAT-015 (`check_block_integrity`) · FEAT-016 (`run_all_validations` + golden test)
**Upstream deps:** FEAT-002 (seed loader), FEAT-003 (domain models) — both P0
**Downstream gates:** All of P2–P7 (no view, export, mutation, or UI work may assume a timetable is well-formed until P1 can prove it)

This document holds only what is **shared** across the seven P1 feature specs (FEAT-010.md … FEAT-016.md). Per-feature specs define their own individual algorithms, edge cases, and acceptance criteria; they should reference this file rather than restate its contents (see §9).

---

## 1. Goal

P0 gave the project a single source of truth — the `assignments` table (plus `class_sections`, `class_masters`, `elective_blocks`) — and the structural guarantees (CHECK constraints, FKs, sentinel teacher) that make bad rows hard to insert. But structural validity is not the same as a *correct timetable*: a schema-valid database can still have holes, double-bookings, a broken class-master lock, or a split-regular slot with a gap in it. P1 is the layer that answers, computationally, "is this timetable actually right?"

P1 exists because:

- **It is the heart of the app (CLAUDE.md §6).** Every other feature — views, exports, the builder, chain-move, the solver — either reads validation output to decide what to show, or must leave the timetable in a state where P1's checks stay green. If P1 is wrong, every downstream feature inherits the error silently.
- **Single source of truth, enforced, not just declared.** Law 4.1 says teacher-view and class-view are *rendered*, never separately stored, and can never disagree. P1 is what makes that true in practice: `check_conservation` and `check_teacher_clashes` are the mechanism that guarantees the one underlying table is internally consistent before anything renders from it.
- **It gates P2–P7 structurally, not just by convention.** FEATURES_BACKLOG.md's critical path is `... → 011 → (012,013,014,015) → 016 → 020 → 030 → ...` — views (P2), exports (P3), mutations (P4), and UI (P5) all sit downstream of FEAT-016. Nothing in later phases re-derives correctness from scratch; they all assume `run_all_validations` is the authority.
- **Errors are values here, by law.** CLAUDE.md law 4.7: validation returns `list[Violation]` and never raises for a timetable problem — a clash is data, not an exception. P1 is where this law is actually implemented; every `check_*` function in this phase is the concrete fulfillment of that law.
- **It is the regression anchor.** The golden invariant test (CLAUDE.md §6, delivered in FEAT-016) — load `seed_data.sql`, build a known-good full timetable, assert zero violations and 570+60=630 — is the test every later refactor must keep green. P1 is where that anchor is built.

Nothing in P2–P7 may reimplement conservation, clash, or lock logic; they call P1's functions and act on the `Violation` list.

---

## 2. The `Violation` dataclass contract

`Violation` is already defined in P0 (`timetable/models.py`, FEAT-003) — P1 does not redefine it, only produces instances of it. Per CLAUDE.md law 4.7 and SPEC.md §3:

```python
@dataclass
class Violation:
    kind: str              # one of the VIOLATION_* constants (below)
    day: Optional[int]     # 1-5, or None if not day-specific
    period: Optional[int]  # 1-7, or None if not period-specific
    detail: str            # human-readable explanation
    refs: List[int]        # affected row/entity ids; meaning is context-dependent
                           # (assignment ids, class_section_id, teacher_id, ...)
```

**Contract every `check_*` function in P1 must honor:**

- Returns `list[Violation]`. Empty list = clean. Never `None`.
- **Never raises for a timetable problem.** A hole, a clash, a missing master-lock — all of these are *data*, reported as a `Violation`, not an exception. Exceptions are reserved for genuine programming/IO errors (a malformed query, a closed connection) — the kind of failure that has nothing to do with the school's actual schedule.
- Pure: takes `db: sqlite3.Connection` (or, for `compress_days`, plain data), reads only, returns values. No writes, no commits (law 4.2, 4.3).

**`VIOLATION_*` kind constants relevant to P1** (already declared in P0/`models.py`; P1 functions are the first code that actually emits them):

| Constant | String value | Produced by |
|---|---|---|
| `VIOLATION_UNASSIGNED_CELL` | `'unassigned_cell'` | `check_conservation` (FEAT-011) — a required cell has 0 rows |
| `VIOLATION_DOUBLE_BOOKED_CELL` | `'double_booked_cell'` | `check_conservation` (FEAT-011) — a cell has ≥2 rows |
| `VIOLATION_TEACHER_CLASH` | `'teacher_clash'` | `check_teacher_clashes` (FEAT-013) — one teacher in two cells at the same (day, period) |
| `VIOLATION_VACANCY` | `'vacancy'` | `check_vacancies` (FEAT-013) — a class-section under its regular `capacity` for a day |
| `VIOLATION_COUNT_UNDER` | `'count_under_target'` | `check_period_counts` (FEAT-013) — teacher below `target_periods` |
| `VIOLATION_COUNT_OVER` | `'count_over_target'` | `check_period_counts` (FEAT-013) — teacher above `target_periods` |
| `VIOLATION_SPLIT_REGULAR_GAP` | `'split_regular_gap'` | `check_split_regular` (FEAT-012) — a day-partition misses a weekday |
| `VIOLATION_SPLIT_REGULAR_OVERLAP` | `'split_regular_overlap'` | `check_split_regular` (FEAT-012) — two parts cover the same weekday |
| `VIOLATION_MASTER_LOCK_MISSING` | `'master_lock_missing'` | `check_class_master_locks` (FEAT-014) — P1 (period 1) empty for a class-master day |
| `VIOLATION_MASTER_LOCK_WRONG_TEACHER` | `'master_lock_wrong_teacher'` | `check_class_master_locks` (FEAT-014) — P1 filled by someone other than the master |
| `VIOLATION_BLOCK_INTEGRITY` | `'block_integrity'` | `check_block_integrity` (FEAT-015) — elective block teacher/room/section conflict |
| `VIOLATION_COMPOSITION_MISMATCH` | `'composition_mismatch'` | `check_conservation` (FEAT-011) — whole-table `regular`/`tukra` row counts don't match the derived 570/60 split, even though every cell is individually well-formed (see FEAT-011.md §2.3.1). Added after FEAT-011.md was drafted — not one of P0's original `VIOLATION_*` constants; whoever implements `models.py`'s constants should add it there too. |
| `VIOLATION_OPEN_SLOT` | `'open_slot'` | `check_vacancies` (FEAT-013) — a row is sentinel-owned (`teacher_id = SENTINEL_TEACHER_ID`, orphaned by a departed teacher); still counts as filled for capacity, but separately flagged as needing a new teacher (see FEAT-013.md §B.3). Added after FEAT-013.md was drafted — not one of P0's original `VIOLATION_*` constants. |

`check_conservation`'s two kinds (`unassigned_cell`, `double_booked_cell`) look at *cell* occupancy regardless of which teacher is involved; `check_teacher_clashes`'s `teacher_clash` looks at a specific *teacher* appearing twice regardless of which cells — they are deliberately different lenses on related data (SPEC.md §3) and both can fire for the same underlying data problem. Per-feature specs should not invent new `kind` strings for scenarios already covered by this table without flagging it explicitly.

---

## 3. Shared rule: expected totals are derived, never hard-coded

CLAUDE.md law 4.5: *"Never hard-code 630. Always derive expected totals from `class_sections` (Σ capacity + Σ extras × 5). The number is a consequence, not a constant."* This is Req 13's core ask (MY_REQUIREMENTS.md §F.13) and it is a **shared rule for the whole phase**, not just `check_conservation`'s concern — any check that reasons about "how many slots should exist" must derive that number the same way.

**The canonical derivation** (already exercised once in P0's seed post-load assertions, `docs/specs/P0_data_foundation.md` §2.2):

```sql
SELECT
  SUM(capacity) * 5 AS regular_total,   -- expect 570 for the real school
  SUM(extras)   * 5 AS extra_total,     -- expect 60
  SUM(capacity + extras) * 5 AS grand_total  -- expect 630
FROM class_sections;
```

This is computed **once** per validation run and relied on by:

- `check_conservation` (FEAT-011) — directly, as its master expected-total check (regular vs. tukra composition, 570/60/630).
- `check_vacancies` (FEAT-013) — implicitly, at per-class-section grain: each section's daily regular obligation is its own `capacity` row from `class_sections`, not a global constant.
- `check_split_regular` (FEAT-012) and `check_class_master_locks` (FEAT-014) — implicitly, since they operate over the same `class_sections`-derived grid of required cells that `check_conservation` establishes.

If the school's grade structure ever changes (a class added, a grade's subject count changed), `class_sections.capacity`/`extras` are edited and every downstream total recomputes automatically — no check in this phase may special-case 630, 570, or 60 as a literal. Per-feature specs should name the exact helper/query they use for this derivation, but must not diverge from the SQL pattern above.

---

## 4. Canonical grain: two axes, one table

CLAUDE.md law 4.6 states the assignment grain as **"teacher × day × period."** SPEC.md §1.1 phrases it as **"(teacher × weekday × period), NOT (teacher × period)."** Both are correct but describe the same row from the *teacher's* point of view. P1's checks actually operate over **two different grains** on the same `assignments` table, and precision here matters because getting it backwards silently merges two different violation kinds:

- **Cell grain — `(class_section_id, day, period)`.** This is "the thing that must be covered exactly once." `check_conservation`, `check_split_regular`, `check_vacancies`, and `check_class_master_locks` all group rows by this key. A cell with 0 rows is a hole; a cell with ≥2 rows (from any teacher(s)) is a double-booking — the check does not care whose fault it is, only whether the cell is covered once.
- **Teacher-slot grain — `(teacher_id, day, period)`.** This is "the thing that must be unique per person." `check_teacher_clashes` groups rows by this key instead: one teacher cannot appear in two different cells at the same (day, period), regardless of whether each of those cells is individually well-formed.

Every `assignments` row carries both keys at once (`class_section_id` and `teacher_id` on the same row), which is exactly why one table serves both checks — no duplication, no second copy of schedule state (law 4.1). What every P1 check agrees on, regardless of which grain it groups by:

- **One row per weekday, never one row per week.** A "week" is never modeled as a single row. Day-splits and split-regular slots are not special cases in the schema — they fall out naturally because each weekday already has its own row.
- **`slot_type`, `group_type`, and `block_id` refine, but do not replace, this grain.** A `combined_AB` or `elective_block` row still lives at a specific (class_section, day, period) and a specific teacher; it is counted as covering **both** sections' cells (fact 4 / fact 3 in SPEC.md §1), which `check_vacancies` and `check_block_integrity` must handle explicitly rather than as an afterthought.

---

## 5. Function signatures for the whole phase

All P1 functions are **pure**: `db: sqlite3.Connection` in, values out. **No Flet imports. No commits, no writes** (CLAUDE.md law 4.2, 4.3) — P1 reads the current state of `assignments` and reports; it never mutates it. (Mutation logic and its own preview/commit cycle live in P4.)

```python
# timetable/views.py  (NOT validation.py — a display/formatting helper, not a check;
# grouped under P1 in FEATURES_BACKLOG.md because it is simple and unblocks P2/P3 early)
def compress_days(assignments_for_cell: list[Assignment]) -> str:
    """Render one cell's per-day assignments as display text with (1,2,3)-style
    day-split notation; omit the suffix when all 5 weekdays are identical/present."""

# timetable/validation.py
def check_conservation(db: sqlite3.Connection) -> list[Violation]:
    """The master invariant. Derive expected totals from class_sections (§3);
    verify every (class_section, day, period) cell is assigned exactly once."""

def check_split_regular(db: sqlite3.Connection) -> list[Violation]:
    """For any regular slot filled by more than one teacher/subject across the
    week, verify the day-parts partition Mon-Fri exactly once (no gap, no overlap)."""

def check_teacher_clashes(db: sqlite3.Connection) -> list[Violation]:
    """No teacher assigned to more than one place at the same (day, period)."""

def check_vacancies(db: sqlite3.Connection) -> list[Violation]:
    """Per class-section, filled regular periods per day must meet capacity.
    combined_AB / elective_block cover both sections. Empty tukra != vacancy."""

def check_period_counts(db: sqlite3.Connection) -> list[Violation]:
    """Per teacher, total assigned rows vs. target_periods; flag over/under with delta."""

def check_class_master_locks(db: sqlite3.Connection) -> list[Violation]:
    """For every class_masters row, period 1 on all 5 days must be that teacher
    teaching that subject. Missing or wrong teacher = violation."""

def check_block_integrity(db: sqlite3.Connection) -> list[Violation]:
    """For each elective block: both sections' slot consumed by the block, both
    teachers otherwise free that slot, the two rooms don't collide with another class."""

def run_all_validations(db: sqlite3.Connection) -> list[Violation]:
    """Aggregates every check_* above into one list. The single entry point the
    UI (and the golden test) calls; nothing downstream calls individual checks
    directly except tests that isolate one rule."""
```

`check_teacher_clashes`, `check_vacancies`, and `check_period_counts` are grouped under one feature (FEAT-013) in the backlog because they share upstream/tests, but they remain **three separate functions**, each producing its own `Violation` kind(s) — FEAT-013's spec must not collapse them into one combined function.

---

## 6. Phase invariant (P1 exit criterion)

FEATURES_BACKLOG.md's dependency summary treats P0–P1 as the gate for everything else: *"The core correctness (P0–P1) gates everything. Ship P0–P5 for a fully working app..."* Concretely, **P1 is done, and P2 may begin, only when:**

1. All six check-function families are implemented and individually tested for both the clean case and each named failure mode (CLAUDE.md §6: hole, double-book, partial partition, overlap, missing master P1, teacher over/under target, block conflict).
2. `run_all_validations(db)` (FEAT-016) aggregates all of them into one `list[Violation]`.
3. The **golden invariant test** (CLAUDE.md §6) passes: load `seed_data.sql`, build a known-good full timetable fixture, assert `run_all_validations` returns `[]` and the fixture totals 570 regular + 60 tukra = 630.

This is the regression anchor every later phase (P2 views, P3 exports, P4 mutations, P5 UI, P6 solver) is built and re-tested against. No per-feature spec in P1 may declare itself "done" independent of this exit criterion — FEAT-016 is what proves the other five are actually correct together, not just individually.

---

## 7. P1 dependency tree

```
                     FEAT-003 (P0 domain models)
                            │
        ┌───────────────────┴────────────────────┐
        │                                         │
   FEAT-010                                  FEAT-002 (P0 seed loader)
   compress_days                                   │
   (independent — only                       FEAT-011
    needs Assignment/                    check_conservation
    Subject dataclasses;               (the master invariant —
    feeds P2 view generators             must be proven correct
    and P3 exports, not P1's                first; everything else
    own aggregator)                        in P1 builds on it)
                                                    │
                       ┌──────────────┬─────────────┼──────────────┐
                       │              │             │              │
                  FEAT-012       FEAT-013      FEAT-014        FEAT-015
              check_split_    check_teacher_  check_class_   check_block_
                regular      clashes/vacan-    master_locks     integrity
                             cies/period_
                               counts
                       │              │             │              │
                       └──────────────┴─────────────┴──────────────┘
                                            │
                                       FEAT-016
                              run_all_validations + golden test
                          (needs FEAT-011 through FEAT-015 ALL green)
```

Notes on this tree (reconciling FEATURES_BACKLOG.md's linear critical path `FEAT-001 → 002/003 → 010 → 011 → (012,013,014,015) → 016 → 020 → ...` with each feature's own stated `Upstream:` line):

- **FEAT-010 is functionally independent** within P1 — its own backlog entry lists `Upstream: FEAT-003` only. It is *sequenced* before FEAT-011 in the build order because it is simple, low-risk, and unblocks P2/P3 early — not because any check function calls it. Treat it as a side branch, not part of the conservation chain.
- **FEAT-011 depends on FEAT-002 (seed data to test against) and FEAT-003 (models)** and is the true root of the rest of the phase. It must be green before FEAT-012–015 start, per each of their `Upstream: FEAT-011` lines — not because their code calls `check_conservation`, but because they all reason about the same expected-totals grid (§3, §4) that FEAT-011 is the first to prove correct. Building split-regular, vacancy, master-lock, or block checks against an unproven conservation model risks encoding the same bug twice.
- **FEAT-012, FEAT-013, FEAT-014, FEAT-015 are siblings**, not a chain — they may be built in any order relative to each other once FEAT-011 is green, since none calls another.
- **FEAT-016 is the sink**: it needs all four sibling checks (plus conservation and clashes/vacancies/counts) complete, because the golden test asserts the *aggregate* (`run_all_validations`) is clean, not any one check in isolation.

---

## 8. Domain invariants recap

Every check in this phase exists to detect a violation of one of CLAUDE.md §7's non-negotiable invariants. This is a pointer list only — §7 there is authoritative:

- The 630 slots are each assigned **exactly once** (0 = hole, ≥2 = clash) — `check_conservation`.
- A **split-regular** slot covers all 5 days exactly once, no gap, no overlap, and counts as **one** slot toward the 630 — `check_split_regular`.
- A **class master** holds period 1 on all 5 days of their class-section — `check_class_master_locks`.
- **Tukry** are the extras (60 total); an empty tukra is slack, **not** a vacancy — `check_vacancies` must not report it as one.
- **Library** is not a subject and is never counted in the 630 — excluded at the seed level (P0); no P1 check should ever encounter a "Library" `subject_id`.
- A departing teacher's slots are **orphaned to "Unassigned"** (`teacher_id = SENTINEL_TEACHER_ID`), never deleted — `check_vacancies`/`check_conservation` must treat sentinel-owned rows as filled cells that are also flagged as open-for-reassignment, not as holes.
- Teacher-view and class-view are always regenerated from one source and can never disagree — this is *why* P1 exists (§1); no check in this phase may introduce a second notion of "correct" that views or exports could contradict.

If a per-feature spec's design would require relaxing any of the above, it must stop and flag it rather than proceed (CLAUDE.md, closing line).

---

## 9. How per-feature specs should reference this document

FEAT-010.md through FEAT-016.md should **not** restate any of the following — cite this document by section instead:

- The `Violation` contract and the full `kind` list → *"See P1-OVERVIEW.md §2."*
- The derive-don't-hard-code-630 rule and its SQL pattern → *"See P1-OVERVIEW.md §3."*
- Which grain (`class_section × day × period` vs. `teacher × day × period`) a check groups by → *"See P1-OVERVIEW.md §4"* (and simply state which axis applies to this specific check).
- The pure/no-Flet/no-commit function contract → *"See P1-OVERVIEW.md §5 and CLAUDE.md law 4.2/4.3."*
- The P1 exit criterion / golden test → *"See P1-OVERVIEW.md §6"* (only FEAT-016.md should elaborate on the golden fixture's actual construction).
- Upstream/downstream relationships within P1 → *"See P1-OVERVIEW.md §7."*
- Which CLAUDE.md §7 invariant a check protects → *"See P1-OVERVIEW.md §8."*

Each per-feature spec should contain only what is genuinely specific to its own `check_*` function: its exact algorithm, its own edge cases, its own test list, and its own acceptance criteria — mirroring the depth of P0_data_foundation.md's per-feature subsections (§2.1–§2.3 there) but scoped to one function each here.

---

## Open Questions

These are ambiguities in the *shared* material only; anything specific to one check belongs in that check's own FEAT spec, not here.

1. **Where do `DAYS = range(1,6)` / `PERIODS = range(1,8)` live?** CLAUDE.md §5 says define these once rather than repeating magic numbers, but neither SPEC.md nor P0_data_foundation.md names an importable constant (P0 only encodes the ranges as SQL CHECK constraints). P1 is the first layer where multiple pure-Python functions need these ranges as loop bounds. Candidates: add them to `timetable/models.py` alongside `SENTINEL_TEACHER_ID`, or a new small `timetable/constants.py`. Whoever writes FEAT-011 first should decide and the rest should follow — but it is not decided by any source document today.

2. **Is there one shared "expected totals" helper, or does each check re-run the §3 query independently?** CLAUDE.md law 4.5 mandates deriving from `class_sections`, but does not say whether `check_conservation`, `check_vacancies`, etc. should call a single reusable function (e.g. `expected_totals(db)` returning regular/extra/grand totals) or each write its own equivalent query. A shared helper would better guarantee the "computed once" framing in §3 above; per-feature specs should agree on this rather than each inventing a slightly different query shape.

3. **`refs` field content is only loosely specified.** P0's `Violation.refs` docstring says "context-dependent" (assignment ids in some cases, a bare `class_section_id` or `teacher_id` in others). This overview does not mandate a single convention because SPEC.md doesn't either; each FEAT-01x spec should state explicitly what its own violations put in `refs` so UI code (P5) can rely on it consistently.

---

## Cross-References to Authoritative Docs

- **CLAUDE.md §4 (architecture laws):** Law 4.1 (single source of truth), 4.2 (pure core/thin UI — no Flet in `validation.py`), 4.3 (compute never commits), 4.5 (never hard-code 630), 4.6 (assignment grain), 4.7 (errors are values).
- **CLAUDE.md §6 (testing mandates):** "the heart" framing; golden invariant test; per-function failure-mode test coverage; `test_<function>_<condition>_<expected>` naming.
- **CLAUDE.md §7 (domain invariants):** the seven non-negotiables recapped in §8 above.
- **MY_REQUIREMENTS.md §F (12a, 13, 14):** split-regular partition rule; 630 conservation law; Library exclusion.
- **SPEC.md §1 (core domain facts):** facts 1, 2, 2b, 3, 4, 5b, 6, 9, 12 — the domain behavior every P1 check must honor.
- **SPEC.md §3 (validation functions):** the authoritative one-line description of each `check_*` function this phase implements.
- **SPEC.md §8 (build order), step 2:** "Validation functions incl. `check_conservation` ... `check_split_regular` ... `check_class_master_locks`, capacity-aware `check_vacancies`, `list_open_slots`... (the heart — green before UI)."
- **SPEC.md §10 (traceability table):** Req rows 1, 3, 4, 5, 6, 11, 12a, 13, 14 map to this phase's functions.
- **FEATURES_BACKLOG.md §P1:** FEAT-010 through FEAT-016 definitions and dependency summary.
- **docs/specs/P0_data_foundation.md:** upstream schema, `Violation`/`VIOLATION_*` definitions, `class_sections` structure this phase reads from.

---

**End of P1 Core Logic Overview**
