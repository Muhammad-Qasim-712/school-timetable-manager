# FEAT-013 — `check_teacher_clashes` / `check_vacancies` / `check_period_counts`

**Phase:** P1 (validation layer — CLAUDE.md §6 calls this "the heart"; test it hardest)
**Feature:** FEAT-013 (three functions, one backlog ticket)
**Upstream deps:** FEAT-011 (`check_conservation` must be green first — see §7 below and P1-OVERVIEW.md §7 for why)
**Downstream gates:** Feeds FEAT-016 (`run_all_validations` + golden test). Sibling to FEAT-012, FEAT-014, FEAT-015 — none of the four siblings calls another; they may be built in any order once FEAT-011 is green (P1-OVERVIEW.md §7).

This spec covers only what is specific to `check_teacher_clashes`, `check_vacancies`, and `check_period_counts`. Shared P1 material — the `Violation` contract and `VIOLATION_*` kind table, the derive-don't-hard-code-630 SQL pattern, the cell-grain-vs-teacher-slot-grain distinction, the pure-function contract, the phase exit criterion, and the CLAUDE.md §7 invariant map — is defined once in `docs/specs/P1-OVERVIEW.md` and cited by section below, not restated.

---

## 1. Goal

FEATURES_BACKLOG.md bundles three checks under one ticket, FEAT-013, because they share the same upstream (FEAT-011), the same test fixtures, and the same "everyday coverage" character — unlike `check_split_regular` (a structural partition rule) or `check_class_master_locks`/`check_block_integrity` (fixed, named-entity locks), these three all answer variations of the same question a school administrator asks constantly: *is anyone double-booked, is anyone's class left short, and is anyone teaching the wrong number of periods?* That said, per P1-OVERVIEW.md §5's own explicit instruction — *"FEAT-013's spec must not collapse them into one combined function"* — this spec defines **three separate, independently callable pure functions**, each producing its own distinct `Violation` kind(s), each independently testable, and each with its own grain. Bundling them as one ticket is a project-management convenience; it has no bearing on the code shape.

**Requirement traceability:**

- **Req 1** (elective/AB coverage, MY_REQUIREMENTS.md §C.1) — `check_vacancies`'s combined_AB/elective_block coverage rule (§2, Part B) and `check_teacher_clashes`'s explicit non-flagging of legitimate combined_AB/elective_block pairings (§2, Part A) are the concrete enforcement of "the Computer and Biology period is adjusted in the same period slot... for both sections" without either being mistaken for a clash or a vacancy.
- **Req 4** (change a teacher's subject with clash checking, MY_REQUIREMENTS.md §C.4) — `check_teacher_clashes` is the function `preview_reassign` (FEAT-041, P4) will call to show "resulting clashes" before commit (SPEC.md §5b).
- **Req 5** (chain-of-clashes — background only here; the mutation itself is FEAT-044/061, P4) — the chain-move engine (SPEC.md §5c) walks `check_teacher_clashes` violations to find what a displaced assignment collides with; this spec supplies that detection primitive, not the resolution.
- **Req 6** (fixed capacities per grade, MY_REQUIREMENTS.md §D.6) — `check_vacancies`'s capacity-aware, per-section (not global) counting is the direct enforcement of "capacities are fixed by grade."
- **Req 11** (teacher join/leave, orphaned slots, MY_REQUIREMENTS.md §E.11) — `check_vacancies`'s orphan-flagging (§2, Part B, `VIOLATION_OPEN_SLOT`) and `check_period_counts`'s unconditional (non-active-flag-gated) counting (§2, Part C) both directly implement "when a teacher is removed, all of their assignments should become open... An 'open slot' is a first-class concept" (SPEC.md §1 fact 11).

**Why FEAT-013 depends on FEAT-011, as a sibling not a chain (P1-OVERVIEW.md §7):** none of these three functions calls `check_conservation` in code. They depend on it being green because all three reason about the same expected-totals grid (`class_sections.capacity`/`extras`, P1-OVERVIEW.md §3) that FEAT-011 is the first to establish and prove correct. Building capacity-aware vacancy logic or period-count logic against an unproven conservation model risks encoding the same accounting bug independently.

This spec is the concrete enforcement of CLAUDE.md §7's non-negotiables: "Tukry are the extras... an empty tukra is slack, NOT a vacancy" (`check_vacancies`) and "A departing teacher's slots are orphaned to 'Unassigned', never deleted" (`check_vacancies`'s open-slot flagging).

---

## 2. Functional Requirements

```python
def check_teacher_clashes(db: sqlite3.Connection) -> list[Violation]:
    """No teacher assigned to more than one place at the same (day, period),
    excluding the sentinel. Groups by the teacher-slot grain (teacher_id, day,
    period) — the only P1 check on this grain (P1-OVERVIEW.md §4)."""

def check_vacancies(db: sqlite3.Connection) -> list[Violation]:
    """Per class-section, per day: filled slot_type='regular' rows must meet
    that section's capacity. combined_AB / elective_block rows count exactly
    like any other row (no special multiplier). Orphaned (sentinel-owned) rows
    count as filled but are separately flagged VIOLATION_OPEN_SLOT. Empty tukra
    is never a vacancy."""

def check_period_counts(db: sqlite3.Connection) -> list[Violation]:
    """Per teacher (excluding the sentinel by id, regardless of active flag),
    total assigned rows (regular + tukra) vs. target_periods; flag over/under
    with the exact delta."""
```

All three are pure, read-only, no Flet imports, no writes/commits — per P1-OVERVIEW.md §5 and CLAUDE.md law 4.2/4.3.

---

### PART A — `check_teacher_clashes`

#### A.1 Grain

Groups by **`(teacher_id, day, period)`** — per P1-OVERVIEW.md §4, this is **the only P1 check that groups by the teacher-slot grain** rather than the cell grain `(class_section_id, day, period)`. Every other check in this phase (`check_conservation`, `check_split_regular`, `check_vacancies`, `check_class_master_locks`) groups by cell. This function is deliberately the odd one out: it answers "is this *person* in two places at once," not "is this *cell* covered correctly."

#### A.2 Sentinel exclusion — critical, stated prominently

**The sentinel teacher (`teacher_id == SENTINEL_TEACHER_ID == 0`) is excluded from this function's query entirely, before any grouping happens.** This is not a minor detail; it is load-bearing. The "Unassigned" sentinel legitimately "occupies" every orphaned cell simultaneously — every departed teacher's leftover slots point to it (CLAUDE.md §7: "a departing teacher's slots are orphaned to 'Unassigned', never deleted"; P0_data_foundation.md §3.8). If `teacher_id = 0` rows were included in the `(teacher_id, day, period)` grouping, the sentinel would appear to "clash with itself" at essentially every (day, period) pair that has ever had an orphaned slot — potentially **hundreds of false-positive `VIOLATION_TEACHER_CLASH` entries** the instant a single teacher leaves (every one of their orphaned rows shares `teacher_id=0` with every *other* teacher's orphaned rows at the same day/period, across all 18 sections). This would be a severe, immediately-visible bug: the live validation panel (P5, FEAT-052) would light up with fabricated clashes on the single most common real-world event this app exists to handle (Req 11).

**Resolved:** the query underlying `check_teacher_clashes` filters `WHERE teacher_id != SENTINEL_TEACHER_ID` (or equivalently, the sentinel's rows are dropped before grouping) — unconditionally, with no exception. `check_vacancies` is where orphaned rows get their own, correctly-scoped signal (§ Part B below); this function is not the right place, because "occupying many cells" is *not* a clash when the occupant is a bookkeeping placeholder rather than a person who can physically only be in one room.

#### A.3 Distinguishing a genuine clash from a legitimate `combined_AB` or `elective_block` pairing

This is the central design question for this function, and it must be resolved precisely because the two cases are structurally identical at first glance.

**The apparent conflict.** P0's schema requires `assignments.class_section_id` to be `NOT NULL` and singular (P0_data_foundation.md §2.1 DDL) — a single row can only ever reference **one** class-section. This means `combined_AB` teaching (SPEC.md §1 fact 4 — e.g. "Comp 10AB": one teacher teaching **both** sections of grade 10 in one slot) cannot be stored as one row covering two sections; it must be stored as **two rows**, one per section, **same `teacher_id`, same `day`, same `period`, different `class_section_id`**, both `group_type='combined_AB'`. That is *exactly* the same shape — same teacher appearing at the same (day, period) in two different cells — as a genuine data-entry clash (e.g. someone accidentally assigns Bilal to 8-A period 3 and 8-B period 3 as two unrelated `group_type='single'` rows, with no intention of a combined lesson).

**The elective_block case, worked through first (simpler — no conflict actually arises here).** For `elective_block` rows (SPEC.md §1 fact 3 — grade 9/10 Computer/Biology split), the two rows carry **different `teacher_id`s** by construction: the Computer-teacher's row (e.g. Bilal) and the Bio-teacher's row (e.g. Sadia) are two distinct people, each with their own row, their own `class_section_id` (their own room), same `day`/`period`, same `block_id` (P0_data_foundation.md §3.4). Grouping by `(teacher_id, day, period)` never even puts these two rows in the same group — Bilal's row and Sadia's row simply don't share a `teacher_id`, so no clash question arises for a well-formed elective block at all. (If a data-entry error ever set `computer_teacher_id == bio_teacher_id` for one `elective_blocks` row — a genuine mistake, not a real elective — the resulting two `assignments` rows *would* share a `teacher_id`, and per the resolution below they would **not** be exempted, since the exemption is scoped specifically to `group_type='combined_AB'`, not `'elective_block'`. This is a deliberate, useful side effect: it means a broken elective pairing that accidentally assigns the same person to both roles is correctly caught as a clash, not silently waved through.)

**The `combined_AB` case, resolved via `group_type`.** The `group_type` column (P0_data_foundation.md §2.1 DDL: `group_type IN ('single','combined_AB','elective_block')`) exists precisely to mark this situation as intentional. **Resolved rule:** a `(teacher_id, day, period)` group of exactly 2 rows is **not** a clash — is treated as a legitimate combined-section teaching assignment and produces zero violations — if and only if **all** of the following hold:

1. The group has exactly 2 rows.
2. Both rows have `group_type == 'combined_AB'`.
3. The two rows have **different** `class_section_id`s.

If any of these three conditions fails — a third row appears in the group (regardless of its `group_type`), either row has `group_type='single'` (or `'elective_block'`), or (a pathological case) the two rows share the same `class_section_id` — the group **is** reported as a clash. Condition 3 matters because the entire *point* of `combined_AB` is "one teacher, one slot, two different sections at once"; two rows with the same `teacher_id`/`day`/`period` **and** the same `class_section_id` is not a combined-section teaching pattern at all — it is a double-booked cell (already `check_conservation`'s finding, FEAT-011.md §2.3(b)) that also, incidentally, shares a `teacher_id`, and this function correctly reports it as a `teacher_clash` too (the two findings coinciding is expected — see §3).

This resolves the "apparent conflict" cleanly: `combined_AB`'s two-rows-per-slot shape is only exempted when it is *unambiguously* the documented combined-teaching pattern (2 rows, both properly tagged, two distinct sections); anything else with the same teacher appearing twice at once is exactly what this function exists to catch.

#### A.4 Algorithm

```sql
SELECT id, teacher_id, day, period, class_section_id, group_type
FROM assignments
WHERE teacher_id != :sentinel_id   -- A.2, unconditional
```

Group the results by `(teacher_id, day, period)`. For each group:

- `len(rows) <= 1` → clean, no violation.
- `len(rows) == 2` and both rows have `group_type == 'combined_AB'` and their `class_section_id`s differ → clean, no violation (§A.3, legitimate combined-section teaching).
- Otherwise (`len(rows) >= 2` and the exemption does not apply) → emit **one** `VIOLATION_TEACHER_CLASH` for the whole group (not one per row — mirrors FEAT-011.md §2.3(b)'s "one violation per over-subscribed cell, not one per extra row").

#### A.5 Reference implementation shape (illustrative)

```python
from collections import defaultdict

def check_teacher_clashes(db: sqlite3.Connection) -> list[Violation]:
    cur = db.cursor()
    rows = cur.execute(
        "SELECT a.id, a.teacher_id, a.day, a.period, a.class_section_id, "
        "       a.group_type, t.short_name, cs.name "
        "FROM assignments a "
        "JOIN teachers t ON t.id = a.teacher_id "
        "JOIN class_sections cs ON cs.id = a.class_section_id "
        "WHERE a.teacher_id != ?",
        (SENTINEL_TEACHER_ID,),
    ).fetchall()

    groups: dict[tuple[int, int, int], list[tuple]] = defaultdict(list)
    for row in rows:
        row_id, teacher_id, day, period, cs_id, group_type, t_name, cs_name = row
        groups[(teacher_id, day, period)].append(row)

    violations: list[Violation] = []
    for (teacher_id, day, period), group_rows in groups.items():
        if len(group_rows) < 2:
            continue
        if (
            len(group_rows) == 2
            and all(r[5] == "combined_AB" for r in group_rows)
            and group_rows[0][4] != group_rows[1][4]   # distinct class_section_id
        ):
            continue  # legitimate combined-section teaching, §A.3

        ids = sorted(r[0] for r in group_rows)
        t_name = group_rows[0][6]
        cells = ", ".join(sorted(r[7] for r in group_rows))
        violations.append(Violation(
            kind=VIOLATION_TEACHER_CLASH,
            day=day, period=period,
            detail=f"{t_name} double-booked day {day} period {period}: "
                   f"appears in {len(group_rows)} cells ({cells})",
            refs=ids,
        ))
    return violations
```

#### A.6 `refs` convention

`VIOLATION_TEACHER_CLASH.refs = sorted(assignment_id, ...)` — every conflicting row's id in the group, sorted ascending. Mirrors FEAT-011.md §2.5's `VIOLATION_DOUBLE_BOOKED_CELL` convention exactly ("every conflicting row's id... sorted ascending for determinism"), and is the natural choice here because, unlike `VIOLATION_UNASSIGNED_CELL`/`VIOLATION_SPLIT_REGULAR_GAP` (which reference a `class_section_id` because there is no row to reference), a clash always has ≥2 concrete rows to point at.

`day`/`period` are always populated (never `None`) — this check is always day/period-specific by construction of its grain.

#### A.7 How this differs from `check_conservation` — a genuine example

FEAT-011.md §7 (Out-of-Scope) already flags the boundary; this spec makes it concrete. A data-entry error assigns the same teacher (say, Umair) to 8-A period 5 and 8-B period 5 as two **`group_type='single'`** rows (not a real combined lesson — a mistake). Each of those two cells, individually, has exactly 1 row — `check_conservation` sees two perfectly well-formed cells and reports **nothing**. `check_teacher_clashes` groups by `(Umair, day, period)`, finds 2 rows, checks the exemption (fails — `group_type` is `'single'`, not `'combined_AB'`), and correctly emits one `VIOLATION_TEACHER_CLASH`. This is P1-OVERVIEW.md §2's "deliberately different lenses" in concrete action: the same underlying mistake is invisible to one check and caught by the other.

---

### PART B — `check_vacancies`

#### B.1 Grain and scope

Groups by **`(class_section_id, day)`** — a coarsening of the cell grain (P1-OVERVIEW.md §4) that drops `period`, because the question this function answers is "how many of this section's regular periods are filled today," not "which specific period is empty" (that finer question is already fully answered by `check_conservation`'s per-cell holes, FEAT-011.md §2.3(b)). Only `slot_type='regular'` rows participate in the capacity comparison; `slot_type='tukra'` rows are never counted toward it (§B.3).

#### B.2 `combined_AB` / `elective_block` rows need no special counting logic

FEATURES_BACKLOG's scope line — *"AB & elective cover both sections"* — is easy to misread as requiring a multiplier or double-counting step inside this function. **Resolved: it does not.** Per §A.3 above (and FEAT-011.md §3's identical resolution for `check_conservation`), a `combined_AB` or `elective_block` slot is written as **two separate rows**, each with its own singular `class_section_id` — one row lives in 9-A's cell, a second lives in 9-B's cell (or 10-A/10-B). When `check_vacancies` counts `slot_type='regular'` rows for 9-A on that day, 9-A's own row (the one with `class_section_id = 9-A`'s id) is right there and counts exactly like any ordinary regular row — no lookup into `elective_blocks`, no multiplier, no cross-referencing the paired section's row. The "covers both sections" language in SPEC.md facts 3/4 describes the **fact that two rows get written** (one per section — the mechanism FEAT-011.md §3 and this function both rely on), not a counting rule this function must additionally implement. **Confirmed explicitly, since this is a common point of confusion:** `check_vacancies` treats `combined_AB`/`elective_block` rows as indistinguishable from `group_type='single'` rows for counting purposes — each already has its own `class_section_id` and (assuming it is a regular academic slot, not a tukra) `slot_type='regular'`, so it already counts toward its own section's capacity the ordinary way.

#### B.3 Orphaned slots: filled for capacity, but flagged separately as open

Per FEAT-011.md's own explicit hand-off (§3: *"an orphaned row is still exactly one row at its cell — clean, not a hole... the fact that it needs a NEW teacher is check_vacancies's concern (FEAT-013)"*) and P1-OVERVIEW.md §8 (*"treat sentinel-owned rows as filled cells that are also flagged as open-for-reassignment, not as holes"*):

- For the **capacity count** (§B.1's per-day regular-row count), a sentinel-owned (`teacher_id = SENTINEL_TEACHER_ID`) row counts exactly like any other row — it has a row, `slot_type` is whatever it was before the teacher departed (preserved verbatim per CLAUDE.md §7), so it still occupies its cell and still counts toward that day's regular total. An orphaned regular row does **not**, by itself, cause `VIOLATION_VACANCY` — the section is not short of coverage in the "count" sense, even though the *specific person* teaching it is a placeholder.
- **Separately**, a new signal is needed for "this row needs a real teacher," because that is a fundamentally different fact than "this section is short of periods." FEATURES_BACKLOG's own scope line for FEAT-013 lists *"orphans flagged as open"* as an explicit functional goal, distinct from the vacancy goal listed right next to it — this is a direct textual instruction to add a distinct signal, not to fold orphan-flagging into the vacancy count.

**Resolved: a new violation kind is introduced.**

```python
VIOLATION_OPEN_SLOT = 'open_slot'
```

`check_vacancies` emits one `VIOLATION_OPEN_SLOT` for **every** row where `teacher_id == SENTINEL_TEACHER_ID`, regardless of `slot_type` (a departing teacher's orphaned rows include both their regular *and* tukra assignments — CLAUDE.md §7 says "a departing teacher's slots are orphaned," with no carve-out for tukra rows; an orphaned tukra row is exactly as much in need of reassignment as an orphaned regular row, so this scan is not restricted to `slot_type='regular'` the way the capacity count is). This is deliberately **not** folded into `VIOLATION_VACANCY` — a true vacancy has **no row at all** (nothing to reference), while an open slot has a concrete row that needs a new occupant; conflating the two would force `refs` to mean different things under the same `kind`, which P1-OVERVIEW.md §2's `refs` docstring (and FEAT-012.md §2.5's explicit reasoning for keeping `refs` homogeneous per kind) both argue against.

**Why this belongs here (not as a standalone function, and not deferred entirely to a UI-level `list_open_slots`):** SPEC.md §5f's `list_open_slots(db, search=None)` is indeed the UI-facing aggregation point (P5, FEAT-053/055) that surfaces orphaned rows for the assignment picker — but `list_open_slots` is a P4/P5-era convenience query over the same data, not a P1 validation function, and it does not exist yet at this phase. The live validation panel (P5, FEAT-052) needs *a `Violation`* to highlight, the same way it highlights holes and clashes, the moment a teacher departs — mid-build, before any P4 lifecycle operation runs. Making `VIOLATION_OPEN_SLOT` a first-class P1 finding (rather than deferring the signal entirely to a later-phase query) keeps with P1-OVERVIEW.md §1's framing that P1 is what "every other feature... reads validation output to decide what to show." (`list_open_slots`, when built in FEAT-045, can simply filter `run_all_validations`'s output for this kind, plus tukra-specific "available to fill" slots which are not violations at all — see §B.4.)

**`VIOLATION_OPEN_SLOT` field values:** `day`/`period` = the specific cell's day/period (always known — there is a concrete row). `refs = [assignment_id]` — the orphaned row itself, the one genuinely new piece of information this violation carries (unlike a true vacancy, which has nothing to reference). `detail`:

```
f"{cs_name} day {day} period {period}: open — orphaned, needs a teacher ({subject_label})"
```

#### B.4 Tukra empties are slack, never a vacancy — and never even inspected by the capacity check

**Resolved: `check_vacancies`'s capacity comparison exclusively examines `slot_type='regular'` rows; tukra positions are never part of the "must meet capacity" question at all.** This directly enforces CLAUDE.md §7 ("an empty tukra is slack, NOT a vacancy") and FEATURES_BACKLOG's explicit functional goal ("Empty tukra not counted as vacancy").

The genuinely tricky architectural question the design brief poses is worth resolving explicitly, because `slot_type` is a **per-row label**, not a fixed period-position rule (FEAT-011.md §2.3.1: "Nothing in the schema says 'period 6 and 7 of a grade-1–3 section must be tukra'... which periods end up regular vs. tukra for a given section is a scheduling/builder decision made when the row is written, not something the schema pins by period position"). So how does `check_vacancies` know, for a section with `capacity=5` (5 regular periods expected out of 7 daily periods), whether a given day has "5 filled regular periods" versus "4 filled regular + 1 hole," when it has no advance knowledge of *which* of the 7 periods are supposed to be regular?

**Resolution: it doesn't need to know which periods — it only needs the count.** `check_vacancies` runs, per `(class_section_id, day)`:

```sql
SELECT class_section_id, day, COUNT(*) AS regular_count
FROM assignments
WHERE slot_type = 'regular'
GROUP BY class_section_id, day
```

and compares `regular_count` to that section's `capacity` (from `class_sections`, per-section, never a global constant — Req 6, P1-OVERVIEW.md §3). If `regular_count < capacity`, that day is short of regular coverage — `VIOLATION_VACANCY`. This is a **coarser** question than `check_conservation`'s per-cell holes: it does not ask "which period is missing," only "does this day have enough regular-labeled rows, whichever periods they landed on." It never needs to identify in advance which periods "should" be regular, because it only ever counts what already exists with that label — it is a pure aggregate, exactly like FEAT-011's own composition sub-check (§2.3(c) there), except scoped **per section per day** instead of whole-table.

**Confirmed: this is genuinely new information, not redundant with `check_conservation` (unlike `check_split_regular`'s deliberate redundancy with FEAT-011 for gap/overlap, FEAT-012.md §2.4).** Concrete counter-example: a class-section's day has all 7 cells filled (`check_conservation` reports zero holes, zero double-bookings — fully clean for that day). Of those 7 rows, only 3 are labeled `slot_type='regular'` and 4 are labeled `slot_type='tukra'`, but that section's `capacity=5` (it should have 5 regular + 2 tukra, per its `class_sections` row). `check_conservation`'s cell check has no way to see this — it never inspects `slot_type` (FEAT-011.md §2.3.1). `check_vacancies` **would** fire here: `regular_count=3 < capacity=5` → `VIOLATION_VACANCY` for that section/day, with a delta of 2 missing regular periods — a real, actionable finding that only exists because this function looks at a signal (`slot_type`, aggregated per section) that `check_conservation`'s cell-occupancy view structurally cannot.

*(This also resolves FEAT-011.md's own Open Question 3 — "whether a finer-grained, per-section composition check... is worth adding somewhere... e.g. as part of `check_vacancies`'s capacity-aware logic" — flagged there for this spec to consider. Resolved here: yes, `check_vacancies`'s capacity-vs-regular-count comparison **is** exactly that finer-grained per-section check, arrived at naturally from the vacancy requirement itself, not as a bolt-on. This function does **not** additionally flag the mirror case — `regular_count > capacity` (more regular-labeled rows than the section's capacity permits, meaning too few tukra that day) — because "vacancy" by definition means *missing* coverage; an excess of regular-labeled rows leaves no cell empty and no one uncovered, so it is not experienced as a vacancy by the class. It is, at most, a symptom that could someday feed a stricter per-section composition check, but that is a new check this spec does not introduce — recommend deferring to a future spec if it ever proves to matter in practice; see Open Questions.)*

**Runs independently of hole state — no gating.** Unlike `check_conservation`'s own composition sub-check, which gates on the whole table being cell-clean first (FEAT-011.md §2.3.1's specific reasoning: a composition mismatch during an *unfinished* build is trivially true and uninformative, since the cell check already reports the holes), `check_vacancies` operates per-section-per-day and answers a **different** question that stays meaningful even alongside holes. Recommended and resolved: **`check_vacancies` runs its full capacity-vs-regular-count comparison unconditionally, regardless of whether `check_conservation` reports holes for that section/day.** A section can simultaneously have 3 holes (missing cells entirely — `check_conservation`'s job) *and* a wrong regular/tukra split among the cells it *does* have filled (`check_vacancies`'s job) — these are independently useful, non-overlapping facts, and there is no reason for one to wait on the other being clean first (that gating was specific to `check_conservation`'s *own* internal composition sub-check being a whole-table aggregate that is redundant with its own per-cell holes during a partial build — a self-referential concern that does not apply to a different function looking at a different, per-section signal).

#### B.5 `Violation` field values

**`VIOLATION_VACANCY`:** `day` = the specific short day. `period = None` (the finding is a day-level count, not a specific period — precisely because, per §B.4, this function does not and cannot identify *which* period is the shortfall; that granularity belongs to `check_conservation`'s per-cell holes). `refs = [class_section_id]` (no specific row to reference — the shortfall is an absence, mirroring `VIOLATION_UNASSIGNED_CELL`'s `refs` convention, FEAT-011.md §2.5). `detail`:

```
f"{cs_name} day {day}: {regular_count} of {capacity} regular periods filled (short by {capacity - regular_count})"
```

**`VIOLATION_OPEN_SLOT`:** as specified in §B.3 — `day`/`period` both populated, `refs = [assignment_id]`.

#### B.6 Reference implementation shape (illustrative)

```python
from collections import defaultdict

def check_vacancies(db: sqlite3.Connection) -> list[Violation]:
    cur = db.cursor()

    sections = cur.execute("SELECT id, name, capacity FROM class_sections").fetchall()

    regular_rows = cur.execute(
        "SELECT class_section_id, day, COUNT(*) FROM assignments "
        "WHERE slot_type = 'regular' GROUP BY class_section_id, day"
    ).fetchall()
    regular_count: dict[tuple[int, int], int] = {
        (cs_id, day): count for cs_id, day, count in regular_rows
    }

    orphans = cur.execute(
        "SELECT a.id, a.class_section_id, a.day, a.period, cs.name, "
        "       COALESCE(s.short_form, a.custom_short, 'tukra') "
        "FROM assignments a "
        "JOIN class_sections cs ON cs.id = a.class_section_id "
        "LEFT JOIN subjects s ON s.id = a.subject_id "
        "WHERE a.teacher_id = ?",
        (SENTINEL_TEACHER_ID,),
    ).fetchall()

    violations: list[Violation] = []

    for cs_id, cs_name, capacity in sections:
        for day in DAYS:
            count = regular_count.get((cs_id, day), 0)
            if count < capacity:
                violations.append(Violation(
                    kind=VIOLATION_VACANCY,
                    day=day, period=None,
                    detail=f"{cs_name} day {day}: {count} of {capacity} regular "
                           f"periods filled (short by {capacity - count})",
                    refs=[cs_id],
                ))

    for row_id, cs_id, day, period, cs_name, subject_label in orphans:
        violations.append(Violation(
            kind=VIOLATION_OPEN_SLOT,
            day=day, period=period,
            detail=f"{cs_name} day {day} period {period}: open — orphaned, "
                   f"needs a teacher ({subject_label})",
            refs=[row_id],
        ))

    return violations
```

---

### PART C — `check_period_counts`

#### C.1 Grain and scope

Per-teacher aggregate: total `assignments` rows where `teacher_id` equals that teacher, across **all** `slot_type` values — regular and tukra both count toward a teacher's load (SPEC.md §3: "total assigned rows compared to `target_periods`"; nothing in SPEC.md or MY_REQUIREMENTS.md carves tukra periods out of a teacher's weekly count — a tukra period is still a period that teacher physically teaches that week).

#### C.2 Sentinel exclusion, by id — not by active flag

**The sentinel (`teacher_id == SENTINEL_TEACHER_ID`) is excluded unconditionally, by id**, per P0_data_foundation.md §3.8's direct rule: *"`target_periods=0` ensures it never appears in period-count validation."* This spec follows that instruction literally: the query that enumerates teachers to check filters `WHERE id != SENTINEL_TEACHER_ID` (defensive — even though the sentinel's `target_periods` is seeded as 0, excluding it by id rather than relying on `target_periods == 0` avoids ever accidentally reporting "the Unassigned pool is 400 periods over target" if it happens to accumulate many orphaned rows, which is an expected, healthy state, not a violation).

#### C.3 Active vs. inactive teachers — resolved: do not skip based on `active`

The design question: should a teacher with `active=0` (left the school, kept for history per CLAUDE.md §7/SPEC.md §1 fact 11's "departure record: ask me each time") still be checked?

**Resolved: no, do not skip inactive teachers.** Reasoning:

- Per teacher-lifecycle rules (CLAUDE.md §7, SPEC.md §5f `remove_teacher`), a departing teacher's assignments are **orphaned** (re-pointed to the sentinel) as part of leaving — meaning an inactive teacher *should*, in the normal case, already have **zero** remaining `assignments` rows pointing to them by the time `active` is set to 0. That orphaning guarantee, however, is a **P4** guarantee (FEAT-045, out of scope for P1 — see §7) — it is enforced by the `remove_teacher` operation's own code, not by any schema constraint or by this validation function. P1 does not know about P4's guarantee at runtime; it only knows what `COUNT(*) FROM assignments WHERE teacher_id = ?` says for that id, right now.
- **This function's job is to report the actual count vs. that teacher's own target, regardless of `active`.** If an inactive teacher somehow still has rows attached (a P4 bug, a manual DB edit, or simply a transitional state mid-operation), that is worth surfacing as a `Violation`, not silently ignored — silently ignoring it would hide a real data inconsistency behind a flag this function has no authority to trust unconditionally (CLAUDE.md law 4.7: "errors are values... reserve exceptions for genuine programming/IO errors" — a stray count against an inactive teacher is exactly the kind of "data, not surprise" this law wants surfaced, not swallowed).
- **The only teacher unconditionally excluded is the sentinel, specifically by id** — not by any `active`-flag logic. An inactive real teacher (any id other than the sentinel's) is checked exactly the same way as an active one.

In the common case (P4's orphaning guarantee held), an inactive teacher will show `count = 0` against whatever `target_periods` they still carry, producing a maximal `VIOLATION_COUNT_UNDER` (delta = full target) until either their `target_periods` is set to 0 or the record is deleted outright (SPEC.md §5f: `remove_teacher` offers "ask each time" between keep-inactive and delete). This is expected, not a bug — see §4.9's combined scenario.

#### C.4 `Violation` field values

For each non-sentinel teacher: `count = SELECT COUNT(*) FROM assignments WHERE teacher_id = ?` (all slot types). Compare to `target_periods`:

- `count < target_periods` → `VIOLATION_COUNT_UNDER`, `detail` states the exact delta.
- `count == target_periods` → clean, no violation.
- `count > target_periods` → `VIOLATION_COUNT_OVER`, `detail` states the exact delta.

`day = None`, `period = None` (a whole-teacher aggregate fact, not day/period-specific — mirrors `VIOLATION_COMPOSITION_MISMATCH`'s `Optional[int]` usage, FEAT-011.md §2.3.1). `refs = [teacher_id]` (the only entity this finding is about — there are no specific offending rows; a period-count mismatch is a property of the *set* of that teacher's rows, not any one of them).

```
# VIOLATION_COUNT_UNDER
f"{teacher_name}: {count} assigned periods, target {target} (under by {target - count})"

# VIOLATION_COUNT_OVER
f"{teacher_name}: {count} assigned periods, target {target} (over by {count - target})"
```

#### C.5 Reference implementation shape (illustrative)

```python
def check_period_counts(db: sqlite3.Connection) -> list[Violation]:
    cur = db.cursor()

    teachers = cur.execute(
        "SELECT id, full_name, target_periods FROM teachers WHERE id != ?",
        (SENTINEL_TEACHER_ID,),
    ).fetchall()

    counts = dict(cur.execute(
        "SELECT teacher_id, COUNT(*) FROM assignments GROUP BY teacher_id"
    ).fetchall())

    violations: list[Violation] = []
    for teacher_id, full_name, target in teachers:
        count = counts.get(teacher_id, 0)
        if count < target:
            violations.append(Violation(
                kind=VIOLATION_COUNT_UNDER,
                day=None, period=None,
                detail=f"{full_name}: {count} assigned periods, target {target} "
                       f"(under by {target - count})",
                refs=[teacher_id],
            ))
        elif count > target:
            violations.append(Violation(
                kind=VIOLATION_COUNT_OVER,
                day=None, period=None,
                detail=f"{full_name}: {count} assigned periods, target {target} "
                       f"(over by {count - target})",
                refs=[teacher_id],
            ))
        # == target -> clean
    return violations
```

---

## 3. Edge Cases & Domain Rules (shared across A/B/C)

- **Sentinel exclusion is a recurring, load-bearing pattern across two of the three functions.** `check_teacher_clashes` excludes the sentinel from its grouping query entirely (§A.2); `check_period_counts` excludes it from its teacher enumeration (§C.2). `check_vacancies` is the one function that *does* look at sentinel-owned rows deliberately — but only to emit the distinct `VIOLATION_OPEN_SLOT` signal (§B.3), never to count them as a clash or fold them into a raw teacher total. Getting this backwards in any of the three (e.g. counting the sentinel's total rows against its `target_periods=0`, or grouping sentinel rows into `check_teacher_clashes`) would each independently reproduce the "hundreds of false positives the moment a teacher leaves" failure mode described in §A.2 — this is why it is called out per-function above rather than left as one shared aside.
- **Tukra/vacancy interaction.** `check_vacancies`'s capacity comparison (§B.4) never inspects tukra rows at all — an empty tukra slot produces zero violations from this function, by construction (it is never part of the `regular_count` query). `check_period_counts`, by contrast, *does* count tukra rows — toward a teacher's total (§C.1) — because tukra periods are real work a teacher performs, even though they are not part of a section's fixed regular capacity. These are not in tension: "not a vacancy" (a section-coverage question) and "counts toward load" (a teacher-workload question) are answers to two different questions about the same row.
- **`combined_AB`/`elective_block` distinctions apply differently in Part A vs. Part B.** In `check_teacher_clashes` (§A.3), `group_type='combined_AB'` is the specific signal that suppresses what would otherwise look like a clash (same teacher, two cells). In `check_vacancies` (§B.2), `group_type` is irrelevant to the counting logic — a `combined_AB` or `elective_block` row is counted exactly like a `'single'` row, because vacancy-counting only cares about `slot_type` and `class_section_id`, never `group_type`. The same underlying schema column (`group_type`) is essential to one function and unused by the other — this is expected, not an inconsistency, because the two functions ask genuinely different questions of the same rows.
- **Interplay with FEAT-011/FEAT-012.** `check_teacher_clashes` and `check_conservation` are "deliberately different lenses" that can both fire on the same bad data (§A.7) or neither fire (a genuine combined_AB pairing, §A.3) — never redundant, never mutually exclusive. `check_vacancies` is likewise not redundant with `check_conservation` in general (§B.4's worked counter-example) — unlike `check_split_regular`, whose gap/overlap findings are *always* exactly coincident with a FEAT-011 hole/double-booking (FEAT-012.md §2.4), `check_vacancies` can produce a genuinely new finding on a timetable FEAT-011 reports as fully clean.

---

## 4. User Scenarios

### 4.1 Clean teacher, no clash

Bilal teaches 6-A period 1 Monday and nothing else that (day, period). `check_teacher_clashes` groups `(Bilal, 1, 1)` → 1 row → clean.

### 4.2 Genuine clash — data-entry error, two unrelated `single` rows

Umair is (by mistake) assigned to 8-A period 5 Monday and 8-B period 5 Monday, both `group_type='single'`. `check_teacher_clashes` groups `(Umair, 1, 5)` → 2 rows, exemption fails (`group_type != 'combined_AB'`) → one `VIOLATION_TEACHER_CLASH`, `refs` = both `assignment_id`s. `check_conservation` reports **nothing** for either cell (each has exactly 1 row) — the two functions genuinely disagree here, as intended (§A.7).

### 4.3 Legitimate `combined_AB` pairing — not flagged

Bilal teaches "Comp 10AB" — one row for 10-A (`group_type='combined_AB'`), one row for 10-B (`group_type='combined_AB'`), same day/period, same `teacher_id`. `check_teacher_clashes` groups `(Bilal, day, period)` → 2 rows, both `combined_AB`, distinct `class_section_id`s → exemption applies → **zero** violations.

### 4.4 Legitimate `elective_block` pairing — not flagged (different mechanism)

Grade 9's shared elective slot: Bilal (Computer) has a row for 9-A, Sadia (Biology) has a row for 9-B, same day/period, same `block_id`. `check_teacher_clashes` groups by `teacher_id` — Bilal's row and Sadia's row never land in the same group (different `teacher_id`s) → zero violations, without the exemption logic ever needing to run for this pair (§A.3).

### 4.5 True vacancy — section short of capacity

6-A (capacity=7) has only 6 `slot_type='regular'` rows on Wednesday (one period simply has no row at all — a hole). `check_vacancies`: `regular_count=6 < capacity=7` → one `VIOLATION_VACANCY`, `day=3`, `refs=[6-A's class_section_id]`, `detail` states "6 of 7... short by 1". `check_conservation` **also** reports a `VIOLATION_UNASSIGNED_CELL` for the specific empty cell — both fire, non-redundantly complementary (the vacancy finding is coarser/aggregate, the hole finding is precise).

### 4.6 Orphaned slot — open, not a vacancy

A teacher who left has a leftover row at 7-A period 2 Tuesday, `teacher_id=0`, `slot_type='regular'`, subject preserved as "Islamiat." `check_vacancies`: this row still counts toward 7-A's Tuesday `regular_count` (no vacancy caused by it alone) **and** separately produces one `VIOLATION_OPEN_SLOT`, `day=2`, `period=2`, `refs=[that assignment_id]`, `detail` = "7-A day 2 period 2: open — orphaned, needs a teacher (Isl)."

### 4.7 Empty tukra — correctly not a vacancy

2-A (capacity=5, extras=2) has one of its two daily tukra periods completely unfilled (0 rows at that cell) on Thursday. `check_vacancies`'s capacity query only ever counts `slot_type='regular'` rows and never inspects tukra positions — this empty tukra produces **zero** violations from `check_vacancies`. (`check_conservation` would separately report a hole for that cell if it's meant to be part of the 630, but an empty tukra is explicitly modeled as legitimate slack per CLAUDE.md §7 — whether an *unfilled* tukra cell is even required to have a row at all is a builder-workflow nuance outside this spec; the key point here is `check_vacancies` never flags it as a vacancy.)

### 4.8 Teacher under / over target

A newly hired teacher has `target_periods=25` and 10 assigned rows so far (mid-build). `check_period_counts`: `count=10 < target=25` → `VIOLATION_COUNT_UNDER`, delta 15. Conversely, a teacher who picked up extra tukry to help balance the schedule now has `count=28 > target=25` → `VIOLATION_COUNT_OVER`, delta 3.

### 4.9 Combined realistic scenario — a teacher leaves mid-week

Zulfiqar (target 26, currently 26 assigned rows including the P.St(1,2,3) split-regular slot for 10-A/10-B, per FEAT-012.md's canonical example) leaves the school mid-week. `remove_teacher` (FEAT-045, P4, out of scope here) orphans all 26 of his rows to the sentinel and sets `active=0` (kept for possible return, per the "ask each time" policy). Immediately, before any replacement is assigned:

- `check_vacancies` reports **26 `VIOLATION_OPEN_SLOT`s** — one per orphaned row, each pointing at its specific `assignment_id`, each still counted as "filled" for its section's capacity (no new `VIOLATION_VACANCY`s appear purely from this departure — the cells are still occupied, just by the sentinel).
- `check_period_counts` reports **one `VIOLATION_COUNT_UNDER` for Zulfiqar specifically** — `count=0` (all his rows are now attributed to `teacher_id=0`, not to him), `target=26` (unchanged, since nothing in this scenario updates his `target_periods`), delta 26 — the maximal possible under-count, because per §C.3 this function does not skip him just because `active=0`.
- These two signals fire **simultaneously** from two different functions, for two different reasons, both correctly: `check_vacancies` is telling the school "here are 26 concrete slots that need a body"; `check_period_counts` is telling the school "Zulfiqar (if he returns, or for historical accuracy) is now recorded as teaching zero periods against a target of 26" — a bookkeeping fact about the departed teacher's own record, not a claim that the school needs 26 *more* periods somewhere. Both are true at once and neither supersedes the other.

---

## 5. Boundary Rules

- **Empty `assignments` table (fresh, freshly-seeded DB):** `check_teacher_clashes` returns `[]` (no rows, no groups). `check_vacancies` returns one `VIOLATION_VACANCY` per `(class_section_id, day)` pair for every section (since `regular_count` is 0 everywhere and every section's `capacity` is ≥5 > 0) — for the real school, 18 sections × 5 days = 90 `VIOLATION_VACANCY` entries, and zero `VIOLATION_OPEN_SLOT`s (no rows exist yet, so there is nothing to orphan). `check_period_counts` returns one `VIOLATION_COUNT_UNDER` per non-sentinel teacher (27 for the real seed), each with `count=0`, delta = their full `target_periods`. None of the three functions raises on this input.
- **Teacher with 0 assignments (a newly added teacher, or any teacher genuinely never yet scheduled):** valid, unremarkable state (P0_data_foundation.md §5.3: "a teacher with no assignments: valid; unused teacher"). `check_period_counts` reports `VIOLATION_COUNT_UNDER` with delta equal to their full target — same shape as the fresh-DB case, just for one teacher instead of all.
- **Empty `class_sections` table** (between `init_db()` and `load_seed()`): `check_vacancies` has no sections to iterate — returns `[]` (mirrors FEAT-011.md §5's identical resolution for `check_conservation`). `check_teacher_clashes` and `check_period_counts` are unaffected by `class_sections` being empty (neither reads that table).
- **Empty `teachers` table beyond the sentinel** (should not occur in practice — the sentinel always exists per P0_data_foundation.md §3.5, but a hypothetical DB with zero real teachers): `check_period_counts` returns `[]` (nothing to check once the sentinel is excluded); `check_teacher_clashes` returns `[]` if `assignments` is also empty, or would include only sentinel-owned rows, all excluded, so still `[]`.
- **Inactive teacher retaining residual assignments (defensive case, §C.3):** if a data inconsistency leaves rows pointing at an `active=0` teacher (a P4 bug this function does not assume away), `check_period_counts` reports their actual count vs. target exactly as if they were active — this is intentional, not a gap in this function's logic (§C.3).
- **A section whose `capacity` happens to equal 0 rows filled and 0 capacity** — cannot occur; `class_sections.capacity` is schema-constrained to `IN (5, 6, 7)` (P0_data_foundation.md §2.1 DDL), so `capacity` is never 0 and every section always has at least a nonzero target for `check_vacancies` to measure against.

---

## 6. Acceptance Criteria

Quantitative, exact-value assertions (CLAUDE.md §6 style):

**`check_teacher_clashes`:**
- [ ] §4.1 (clean, no clash): `check_teacher_clashes(db) == []` for a DB containing only this one assignment.
- [ ] §4.2 (genuine clash, two `single` rows): `len(check_teacher_clashes(db)) == 1`; `kind == VIOLATION_TEACHER_CLASH`; `day`/`period` match; `refs` == both `assignment_id`s, sorted.
- [ ] §4.3 (legitimate `combined_AB`): `check_teacher_clashes(db) == []` for the two-row combined_AB pairing.
- [ ] §4.4 (legitimate `elective_block`, different teachers): `check_teacher_clashes(db) == []`.
- [ ] Sentinel exclusion test: a DB where 5+ different sections all have orphaned rows (`teacher_id=0`) at the exact same `(day, period)` produces **zero** `VIOLATION_TEACHER_CLASH` entries — proving the false-positive failure mode described in §A.2 cannot occur.
- [ ] Broken-pairing test: a 3-row group at one `(teacher_id, day, period)` — two `combined_AB` rows plus one unrelated `single` row for the same teacher at that slot — produces exactly one `VIOLATION_TEACHER_CLASH` covering all 3 rows (the exemption's `len == 2` condition correctly fails).
- [ ] Same-cell `combined_AB` mistake test: two rows, both `group_type='combined_AB'`, same `teacher_id`/`day`/`period`, but (erroneously) the **same** `class_section_id` → exemption's distinct-section condition fails → `VIOLATION_TEACHER_CLASH` fires (and, separately, `check_conservation` reports `VIOLATION_DOUBLE_BOOKED_CELL` for that same cell — both correctly fire).

**`check_vacancies`:**
- [ ] §4.5 (true vacancy): `VIOLATION_VACANCY` present with exact `day`, `refs=[class_section_id]`, `detail` matching the format in §B.5.
- [ ] §4.6 (orphaned slot): `VIOLATION_OPEN_SLOT` present with `refs=[assignment_id]`, `day`/`period` set, and **no** additional `VIOLATION_VACANCY` caused solely by that orphaned row's presence.
- [ ] §4.7 (empty tukra): a completely empty tukra cell produces zero `VIOLATION_VACANCY`/`VIOLATION_OPEN_SLOT` entries from `check_vacancies`.
- [ ] Non-redundancy worked example (§B.4): a section-day with all 7 cells filled (zero `check_conservation` violations for that section-day) but only 3 of 7 rows `slot_type='regular'` against `capacity=5` → `check_vacancies` reports exactly one `VIOLATION_VACANCY` with `detail` showing "3 of 5... short by 2", while `check_conservation(db)` on the same DB returns `[]` for that section-day — proving the two functions are independent, non-redundant signals.
- [ ] No-gating test: a section-day with both a genuine hole (`check_conservation` fires) **and** a regular/tukra mislabeling shortfall (`check_vacancies` would independently fire) — assert **both** functions report their respective violations on the same DB state (neither waits for the other to be clean).
- [ ] combined_AB/elective_block non-special-counting test: a section whose only regular coverage for a period comes from a `combined_AB` or `elective_block` row is counted identically to an equivalent `single` row — no under/over-counting either way.
- [ ] `VIOLATION_VACANCY` never derives its `capacity` figure from a literal 5/6/7 — assert against a synthetic `class_sections` row with an atypical (but schema-valid) capacity and confirm the comparison uses that section's own value.

**`check_period_counts`:**
- [ ] §4.8 (under): `VIOLATION_COUNT_UNDER`, `refs=[teacher_id]`, `detail` delta matches exactly.
- [ ] §4.8 (over): `VIOLATION_COUNT_OVER`, `refs=[teacher_id]`, `detail` delta matches exactly.
- [ ] Exact target: `count == target_periods` → no violation for that teacher.
- [ ] Sentinel exclusion test: regardless of how many orphaned rows point at `teacher_id=0`, `check_period_counts` never emits a violation referencing the sentinel's id.
- [ ] Inactive-teacher test (§C.3): an `active=0` teacher with residual (non-orphaned) assignment rows is still checked and reported exactly like an active teacher — not silently skipped.
- [ ] §4.9 (combined scenario): after simulating `remove_teacher`'s orphaning effect (26 rows re-pointed to the sentinel, `active` set to 0, `target_periods` unchanged), assert `check_period_counts` reports exactly one `VIOLATION_COUNT_UNDER` for that teacher with `count=0` and the full original delta, **and** `check_vacancies` reports exactly 26 `VIOLATION_OPEN_SLOT` entries (one per orphaned row) in the same validation run.
- [ ] Tukra-counts-toward-load test: a teacher whose assignments are a mix of `slot_type='regular'` and `slot_type='tukra'` rows has **both** counted toward their total (assert the total equals the combined row count, not just the regular subset).
- [ ] All three functions never raise for any of the above inputs — always return `list[Violation]`, per P1-OVERVIEW.md §2's contract.

Test naming per CLAUDE.md §5/§6 convention: `test_check_teacher_clashes_clean_no_violation`, `test_check_teacher_clashes_two_single_rows_reports_clash`, `test_check_teacher_clashes_combined_ab_pair_not_flagged`, `test_check_teacher_clashes_elective_block_different_teachers_not_flagged`, `test_check_teacher_clashes_sentinel_excluded_no_false_positive`, `test_check_teacher_clashes_broken_pairing_with_extra_row_flagged`, `test_check_teacher_clashes_combined_ab_same_section_flagged`, `test_check_vacancies_true_vacancy_reports_violation`, `test_check_vacancies_orphaned_slot_reports_open_not_vacancy`, `test_check_vacancies_empty_tukra_not_a_vacancy`, `test_check_vacancies_independent_of_conservation_when_cells_full`, `test_check_vacancies_runs_regardless_of_holes_present`, `test_check_vacancies_combined_ab_counts_like_single`, `test_check_vacancies_derives_capacity_not_hardcoded`, `test_check_period_counts_under_target_reports_delta`, `test_check_period_counts_over_target_reports_delta`, `test_check_period_counts_exact_target_is_clean`, `test_check_period_counts_sentinel_excluded`, `test_check_period_counts_inactive_teacher_still_checked`, `test_check_period_counts_teacher_departure_scenario_combined_with_open_slots`, `test_check_period_counts_tukra_counts_toward_total`.

---

## 7. Out-of-Scope

- **Per-cell hole/double-booking at the generic (non-teacher-specific, non-capacity-specific) level.** That is `check_conservation`'s job (FEAT-011). All three functions in this spec build on FEAT-011's cell-grain foundation but never re-implement it.
- **Split-regular partition validity (gap/overlap across a shared regular slot's weekday parts).** That is `check_split_regular`'s job (FEAT-012). None of `check_teacher_clashes`/`check_vacancies`/`check_period_counts` inspects whether a multi-teacher regular slot's days form a clean partition — they treat each row as an independent fact at its own `(class_section_id, day, period)` / `(teacher_id, day, period)` cell.
- **Class-master period-1 lock enforcement.** That is `check_class_master_locks`'s job (FEAT-014). A class master's P1 row is just an ordinary row to all three functions here — `check_teacher_clashes` would still catch a master double-booked elsewhere, `check_vacancies` would still count their P1 row toward capacity, and `check_period_counts` would still count it toward their total, but none of the three verifies *that it is specifically the master* teaching P1.
- **Elective-block teacher/room-pairing correctness beyond basic clash/coverage.** That is `check_block_integrity`'s job (FEAT-015) — whether the *right* two teachers and rooms are paired for a block, and whether both are otherwise free that slot beyond the block itself. `check_teacher_clashes` only asks "is this teacher's own row set internally consistent" (§A.3); it does not verify the block's structural correctness (e.g. that `computer_teacher_id`/`bio_teacher_id` in `elective_blocks` match the actual `assignments` rows written for that block).
- **Actual reassignment, orphaning, or count-correcting mutation.** All three functions here are read-only reporters (CLAUDE.md law 4.2/4.3). `remove_teacher`'s orphaning (§4.9's scenario), `reassign`/`reassign_all`'s clash-clearing, and `fill_tukra`'s slot-filling are all P4 operations (FEAT-041/042/045) that *consume* these functions' `Violation` output via `preview_*` but never live in this spec. Building the actual "assign this open slot to a new teacher" action, or updating a departed teacher's `target_periods` to 0, is explicitly out of scope here.
- **The UI-facing `list_open_slots(db, search=...)` aggregation and its search functionality.** That is SPEC.md §5f / FEAT-045's (P4) concern — a convenience query over `assignments` for the assignment picker (FEAT-053, P5). This spec's `VIOLATION_OPEN_SLOT` is the validation-layer signal that `list_open_slots` can filter for, but this spec does not define `list_open_slots` itself.

---

## Open Questions

1. **Whether an "over-capacity" regular-labeling mismatch (more `slot_type='regular'` rows in a section-day than that section's `capacity` permits) deserves its own violation kind is a real, if narrow, gap this spec surfaces but does not resolve into a new check.** §B.4 argues it is not a *vacancy* (nothing is left uncovered) and defers it as, at most, a future finer-grained composition concern — mirroring FEAT-011.md's own Open Question 3, which this spec resolves for the *under*-capacity case but not the symmetric *over*-capacity case. If this ever proves to matter in practice (e.g. a builder UI bug that mislabels tukra rows as regular en masse), a future spec should decide whether it's `check_vacancies`'s job, a new function, or left to `check_period_counts`'s downstream effects (a teacher over target due to too many regular-labeled tukra slots would eventually surface there anyway).
2. **`VIOLATION_OPEN_SLOT` is a new kind not yet listed in `P1-OVERVIEW.md` §2's table**, following the same pattern FEAT-011.md established for `VIOLATION_COMPOSITION_MISMATCH`. This spec introduces and fully specifies it (§B.3, §B.5) but does not edit `P1-OVERVIEW.md` itself (out of this document's scope, per that file's own note that new kinds should be "flagged explicitly" by the introducing spec). Whoever implements `check_vacancies` should add a row to that table (and to `timetable/models.py`'s `VIOLATION_*` constants, alongside the eleven already listed there) at the same time.
3. **Whether `check_vacancies`'s `VIOLATION_OPEN_SLOT` scan should also flag orphaned rows in a tukra cell that was already empty slack before the departure (i.e., not applicable — an orphaned row by definition has a row) is not actually ambiguous** (resolved directly in §B.3: any sentinel-owned row, regular or tukra, gets one `VIOLATION_OPEN_SLOT`), but is noted here only to confirm it was considered and is not an oversight.

---

## Cross-References to Authoritative Docs

- **P1-OVERVIEW.md §2:** the `Violation` contract and `VIOLATION_*` kind table — `VIOLATION_TEACHER_CLASH`, `VIOLATION_VACANCY`, `VIOLATION_COUNT_UNDER`, `VIOLATION_COUNT_OVER` are already listed there; this spec defines exactly when/how they fire and introduces `VIOLATION_OPEN_SLOT` (flagged, Open Question 2). Also the source of the explicit "deliberately different lenses" framing this spec's §A.7 and §B.4 both rely on.
- **P1-OVERVIEW.md §3:** derive-don't-hardcode; `check_vacancies` uses each section's own `capacity` from `class_sections`, never a global constant (§B.4, §6).
- **P1-OVERVIEW.md §4:** canonical grain — this spec's §A.1 is the concrete instance of "the only P1 check on the teacher-slot grain"; §B.1/§C.1 use coarsened/aggregate projections of the cell grain for their own purposes.
- **P1-OVERVIEW.md §5:** the pure/no-Flet/no-commit contract, and the explicit instruction that these three remain separate functions — the organizing constraint for this entire spec.
- **P1-OVERVIEW.md §7:** dependency reasoning — FEAT-013 depends on FEAT-011 being green as a sibling, not a chain, mirrored in this spec's §1.
- **P1-OVERVIEW.md §8:** domain invariant recap — the orphaned-rows instruction ("filled cells that are also flagged as open-for-reassignment, not as holes") this spec's §B.3 implements via `VIOLATION_OPEN_SLOT`.
- **FEAT-011.md §3:** the direct hand-off this spec's Part B picks up ("the fact that it needs a NEW teacher is check_vacancies's concern... treat sentinel-owned rows as filled cells that are also flagged as open-for-reassignment, not as holes").
- **FEAT-011.md §2.3.1 and Open Question 3:** the per-section composition-mismatch gap FEAT-011 explicitly hands to this spec; resolved in §B.4.
- **FEAT-011.md §7 (Out-of-Scope):** the explicit hand-off of teacher-clash detection, vacancy capacity logic, and period-count logic to this spec — the scope boundary this spec picks up without gap or overlap.
- **FEAT-012.md §2.4 / §2.5:** the precedent for deliberate non-suppressed dual-reporting between related checks, and the `refs` homogeneity-per-kind argument this spec's §B.3 reuses for keeping `VIOLATION_VACANCY` and `VIOLATION_OPEN_SLOT` distinct kinds.
- **CLAUDE.md law 4.5:** never hard-code 630 (or any derived total) — `check_vacancies`'s per-section `capacity` lookups are this law's application at the per-section grain.
- **CLAUDE.md law 4.6:** assignment grain (teacher × day × period) — `check_teacher_clashes`'s teacher-slot grain is one axis of this same grain (P1-OVERVIEW.md §4).
- **CLAUDE.md law 4.7:** errors are values — all three functions return `list[Violation]`, never raise, for any timetable-data condition.
- **CLAUDE.md §7:** "Tukry are the extras... an empty tukra is slack, NOT a vacancy" (`check_vacancies`, §B.4); "A departing teacher's slots are orphaned to 'Unassigned', never deleted" (`check_vacancies`, §B.3; `check_period_counts`, §C.3).
- **MY_REQUIREMENTS.md §C.1:** elective/Computer-Biology block — Req 1's source for §A.3/§B.2's combined_AB/elective_block resolutions.
- **MY_REQUIREMENTS.md §C.4:** "clash checking" when changing a teacher's subject — Req 4's source for `check_teacher_clashes`.
- **MY_REQUIREMENTS.md §C.5:** chain-of-clashes — Req 5's source; this spec supplies the detection primitive the (out-of-scope, P4) resolver consumes.
- **MY_REQUIREMENTS.md §D.6:** fixed per-grade capacities — Req 6's source for `check_vacancies`'s per-section capacity comparison.
- **MY_REQUIREMENTS.md §E.11:** teacher join/leave, orphaned slots as open — Req 11's source for `check_vacancies`'s `VIOLATION_OPEN_SLOT` and `check_period_counts`'s active-flag-independent counting.
- **SPEC.md §1 facts 3, 4:** elective block and combined-AB structure, worked through in §A.3/§B.2.
- **SPEC.md §1 fact 5:** per-teacher targets, not a global constant — `check_period_counts`'s foundation.
- **SPEC.md §1 fact 8:** fixed grade capacities — `check_vacancies`'s foundation.
- **SPEC.md §1 fact 9:** tukra rows are per-day slack, not a fixed weekly assignment — `check_vacancies`'s tukra-exclusion rule (§B.4) and `check_period_counts`'s tukra-inclusion rule (§C.1) both cite this fact for opposite reasons.
- **SPEC.md §1 fact 11:** orphaned assignments, open-slot concept — `check_vacancies`'s `VIOLATION_OPEN_SLOT`.
- **SPEC.md §3:** the authoritative one-paragraph descriptions of `check_teacher_clashes`, `check_vacancies`, `check_period_counts` this spec's §2 (Parts A/B/C) fully elaborates.
- **SPEC.md §5f:** `remove_teacher`, `list_open_slots` — the P4/P5 consumers of `VIOLATION_OPEN_SLOT` and `VIOLATION_COUNT_UNDER`.
- **FEATURES_BACKLOG.md FEAT-013 entry:** the authoritative scope line and functional goals this spec elaborates in full.
- **docs/specs/P0_data_foundation.md §2.1 (DDL):** `group_type`, `class_section_id` (singular, NOT NULL), `slot_type` — the schema facts §A.3/§B.2/§B.4 are built from.
- **docs/specs/P0_data_foundation.md §3.4:** elective block structure — the write-both-rows invariant §A.3 relies on.
- **docs/specs/P0_data_foundation.md §3.8:** orphaned assignments — `check_vacancies`/`check_period_counts`'s foundation.
- **docs/specs/P0_data_foundation.md §2.3 / §3.2:** `SENTINEL_TEACHER_ID`, and the explicit instruction that the sentinel's `target_periods=0` means it "never appears in period-count validation" — §C.2's direct source.

---

**End of FEAT-013 Spec**
