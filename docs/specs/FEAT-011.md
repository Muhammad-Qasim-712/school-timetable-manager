# FEAT-011 — `check_conservation` (the 630 Master Invariant)

**Phase:** P1 (validation layer — CLAUDE.md §6 calls this "the heart"; test it hardest)
**Feature:** FEAT-011 (`check_conservation`)
**Upstream deps:** FEAT-002 (P0 seed loader — real data to test against), FEAT-003 (P0 domain models — `Assignment`, `ClassSection`, `Violation` dataclasses, `VIOLATION_*` constants)
**Downstream gates:** FEAT-012 (`check_split_regular`), FEAT-013 (`check_teacher_clashes` / `check_vacancies` / `check_period_counts`), FEAT-014 (`check_class_master_locks`), FEAT-015 (`check_block_integrity`) — all four list `Upstream: FEAT-011` and must not begin until this spec's function is green (P1-OVERVIEW.md §7). Ultimately gates FEAT-016 (`run_all_validations` + golden test) and, through it, all of P2–P7.

This spec covers only what is specific to `check_conservation`. Shared P1 material — the `Violation` contract and `VIOLATION_*` kind table, the derive-don't-hard-code-630 SQL pattern, the cell-grain-vs-teacher-slot-grain distinction, the pure-function contract, the phase exit criterion, and the CLAUDE.md §7 invariant map — is defined once in `docs/specs/P1-OVERVIEW.md` and cited by section below, not restated.

---

## 1. Goal

`check_conservation` is, in SPEC.md §3's own words, **"the master invariant"** — the single function CLAUDE.md, SPEC.md, and FEATURES_BACKLOG.md all agree must be built and proven correct before any other validation, view, export, or UI work proceeds (P1-OVERVIEW.md §7, SPEC.md §8 build-order step 2: "build this first, it subsumes clash+vacancy"). Req 13 (MY_REQUIREMENTS.md §F) is its direct source: 18 class-sections × 7 periods × 5 days = 630 weekly slots, and "there is no assignment that is unassigned or assigned to two persons."

**Why it subsumes clash and vacancy detection (SPEC.md §1 fact 12):** a *cell* (`class_section_id`, `day`, `period`) with count-0 rows is, from the class's point of view, exactly a vacancy — a period nobody is teaching. A cell with count-≥2 rows is exactly a clash — two people claiming the same slot. Fact 12's own words: "this single accounting identity subsumes clash + vacancy detection and is the app's strongest guarantee." `check_teacher_clashes` and `check_vacancies` (FEAT-013) still exist as *separate* functions because they look at the same data through different lenses (per-teacher identity, per-section capacity — P1-OVERVIEW.md §4), and both can legitimately fire on data that also trips `check_conservation` — but the accounting identity here is the foundational one: if every cell has exactly one row, most of what a clash or a vacancy *is* has already been ruled out at the cheapest possible grain.

**Why FEAT-012 through FEAT-015 all depend on this function specifically (P1-OVERVIEW.md §7):** none of the sibling checks *calls* `check_conservation` in code, but all four reason about the same expected-totals grid this function is the first to establish and prove correct — the full (class_section × day × period) cell space, and the derive-from-`class_sections` totals pattern (P1-OVERVIEW.md §3). Building `check_split_regular`'s day-partition logic, `check_vacancies`'s capacity-aware counting, `check_class_master_locks`'s period-1 lock, or `check_block_integrity`'s room/teacher pairing against an unproven conservation model risks encoding the same accounting bug independently in five places instead of one.

**How this differs from P0's seed-time check (important distinction).** `docs/specs/P0_data_foundation.md` §2.2 already performs an arithmetic 570/60/630 check — but that check runs once, at seed-load time, over `class_sections` alone (`SUM(capacity)*5`, `SUM(extras)*5`), before a single `assignments` row exists. It answers "does the school's declared grade structure add up correctly?" `check_conservation` is a different, ongoing check: it runs at **any point** in the app's life (fresh DB, mid-build, fully complete, after any mutation — SPEC.md §3: "run it after every mutation") and asks a different question: "does the **actual** `assignments` table, right now, cover every one of those structurally-declared cells exactly once?" P0's check can never fail once seed data is committed (it is a load-time gate); `check_conservation`'s answer changes constantly as the user builds the timetable. P0 validates the *grid's shape*; this function validates the *grid's occupancy*.

Per CLAUDE.md's closing line and law 4.5/4.6/4.7, and P1-OVERVIEW.md §8, this function is the concrete enforcement of: "The 630 slots are each assigned exactly once (0 = hole, ≥2 = clash)" — the first of CLAUDE.md §7's seven non-negotiable domain invariants.

---

## 2. Functional Requirements

```python
def check_conservation(db: sqlite3.Connection) -> list[Violation]:
    """The master invariant. Derive expected totals from class_sections (P1-OVERVIEW.md §3);
    verify every (class_section, day, period) cell is assigned exactly once, and that the
    regular-vs-tukra composition (570/60 for the real school) holds. See FEAT-011.md."""
```

Pure, read-only, no Flet imports, no writes/commits — per P1-OVERVIEW.md §5 and CLAUDE.md law 4.2/4.3. Groups by the **cell grain** `(class_section_id, day, period)` — per P1-OVERVIEW.md §4, this is "the thing that must be covered exactly once," in contrast to `check_teacher_clashes`'s teacher-slot grain.

### 2.1 Constants: `DAYS` and `PERIODS`

P1-OVERVIEW.md §Open-Questions-1 leaves `DAYS`/`PERIODS` undecided and asks "whoever writes FEAT-011 first" to decide, since this is the first P1 function that needs them as loop bounds. This spec decides:

```python
# timetable/models.py — alongside SENTINEL_TEACHER_ID, the existing precedent
# for a small shared structural constant (P0_data_foundation.md §2.3).
DAYS = range(1, 6)      # 1=Mon .. 5=Fri
PERIODS = range(1, 8)   # 1=Period I .. 7=Period VII
```

These are **structural constants of the school day**, not derived quantities — CLAUDE.md §5 names them directly ("define them once... `DAYS = range(1,6)` or `PERIODS = range(1,8)`"), distinct from the 630 *grand total*, which CLAUDE.md law 4.5 forbids hard-coding because it is "a consequence, not a constant." There is no tension between the two laws: 5 and 7 describe the physical shape of a school week (fixed, structural); 630 (and 570/60) describe how many of those structural slots are *supposed to be filled which way*, which depends on `class_sections.capacity`/`extras` and must be recomputed if the grade structure ever changes. §2.2 below resolves exactly why the cell cross-product uses `PERIODS` uniformly rather than a per-section capacity-derived range.

### 2.2 Resolving the period-range question: 1–7 uniformly, not per-section capacity+extras

FEATURES_BACKLOG's scope line says `check_conservation` verifies "every cell is assigned exactly once." The precise question is: for a class-section with `capacity=5, extras=2` (a grade-1–3 section), does "every cell" mean periods 1–5, or 1–7?

**Resolved: periods 1–7, for every class-section, uniformly.** SPEC.md §1 fact 8 states this as a domain fact independent of any one section's row: *"All classes run 7 daily periods."* MY_REQUIREMENTS.md's own arithmetic for Req 13 confirms this reading — "18 classes... 7 periods per day, 5 days per week... gives 630" is computed as a flat `18 × 7 × 5`, not a sum of per-section different-length days. `capacity` and `extras` do **not** describe how many periods physically exist in a section's day (that is always 7); they describe **how that section's 7 periods split between `regular` and `tukra`** — e.g. `capacity=5, extras=2` means "of this section's 7 daily periods, 5 are regular subject-periods and 2 are extras," not "this section only has 5 periods." Confirming this arithmetically: `capacity + extras` equals exactly 7 for every row in the real seed (7+0, 6+1, or 5+2 — SPEC.md §1 fact 8; P0_data_foundation.md §2.1 DDL: `capacity IN (5,6,7)`, `extras IN (0,1,2)`), so the two ways of counting the grid — `num_sections × 5 × 7` (structural) and `Σ(capacity+extras) × 5` (derived, law-4.5 compliant) — currently coincide at 630. They are **not the same query**, though: the cross-product enumeration in §2.4 below always uses the fixed `PERIODS` constant per section (never a per-section slice of it), while the *expected total* used for the composition/count checks in §2.3 is still derived from `class_sections.capacity`/`extras`, per law 4.5, never from a literal 7. If a future edit to `class_sections` ever made `capacity + extras ≠ 7` for some section, SPEC.md §1 fact 12's own words apply: *"The 18/7/5 grid total and the 570+60 composition total must always agree; divergence = structural error."* Detecting that specific divergence is P0's seed-time job (`P0_data_foundation.md` §2.2 already asserts `grand_total == 630` at load time); `check_conservation` trusts that P0 gate the same way it trusts CHECK constraints (§5 below) and does not re-verify `capacity+extras==7` itself — if it were ever violated by a manual edit outside the seed pipeline, the symptom would surface here as a composition mismatch (§2.3(c)) rather than a dedicated new check.

### 2.3 The three sub-checks

**(a) Total count check.** Conceptually: `SELECT COUNT(*) FROM assignments` should equal the derived `grand_total` (`Σ(capacity+extras) × 5` from `class_sections`, P1-OVERVIEW.md §3's canonical query). **This sub-check does not emit its own `Violation` and is not computed as a separate step.** By pigeonhole, any mismatch between the raw row count and `grand_total` is fully and exactly explained by the per-cell breakdown in (b): every hole subtracts one row short of `grand_total`, every double-booked cell's extra row(s) add one row over. Summing `len(rows in cell) - 1` across all cells, signed, always reconciles the raw count against `grand_total`. Computing a redundant top-level "totals don't match" violation would carry no information the per-cell violations don't already carry, and per the instruction not to short-circuit: **the algorithm always runs the full per-cell enumeration in (b) regardless of what the raw total is**, because the headline status string (§2.5) needs the per-cell open/clash counts, not just a boolean "totals matched." The raw total is a useful *diagnostic* value (and a golden-test assertion target, CLAUDE.md §6), but not a distinct violation-producing step.

**(b) Cell-level occupancy check.** For every `class_section_id` in `class_sections`, every `day` in `DAYS` (1–5), every `period` in `PERIODS` (1–7) — i.e. the full cross-product, §2.2 — count `assignments` rows matching `(class_section_id, day, period)`:

- count == 0 → `VIOLATION_UNASSIGNED_CELL` (a hole).
- count == 1 → clean, no violation.
- count >= 2 → `VIOLATION_DOUBLE_BOOKED_CELL` (a clash), one violation per over-subscribed cell (not one per extra row — a cell with 3 rows produces exactly one `Violation` whose `refs` lists all 3 ids, not two or three separate violations).

This is the exhaustive enumeration that both proves (a) and drives the headline (§2.5).

**(c) Regular-vs-tukra composition check.** Compare `COUNT(*) FROM assignments WHERE slot_type='regular'` against the derived `regular_total` (`Σcapacity × 5`, 570 for the real school), and `COUNT(*) FROM assignments WHERE slot_type='tukra'` against `extra_total` (`Σextras × 5`, 60). This is a **whole-table aggregate** comparison, not a per-cell or per-section one — SPEC.md §3's own wording is explicit that this sub-check operates on the two counts, not on validating each cell's `slot_type` individually. §2.3.1 below works out why, and why this check is structurally possible to fail independently of (b).

#### 2.3.1 Why composition can be architecturally wrong even when every cell is individually well-formed

`assignments.slot_type` (P0_data_foundation.md §2.1 DDL) is a **per-row** field with a CHECK constraint (`IN ('regular','tukra')`) but **no constraint tying it to a fixed period number**. Nothing in the schema says "period 6 and 7 of a grade-1–3 section must be `tukra`" — which periods end up regular vs. tukra for a given section is a scheduling/builder decision made when the row is written, not something the schema pins by period position. Concretely: for a section with `capacity=5, extras=2` (7 periods/day), the builder could correctly mark 5 of its periods `regular` and 2 `tukra` (matching its `capacity`/`extras`) — or, by mistake, mark 6 `regular` and 1 `tukra`. In the second case, every one of that section's 7 daily cells still has **exactly one row** (no hole, no double-booking — cell check (b) is entirely clean for that section), yet the whole-table aggregate `regular_total` would be off by 1 (and, since total cells across the school is fixed at 630 regardless of labeling, `extra_total` off by exactly 1 in the opposite direction). This is precisely the scenario SPEC.md §1 fact 12 anticipates when it separates "the 18/7/5 grid total" from "the 570+60 composition total" as two things that "must always agree" — they are computed from genuinely different signals (cell occupancy vs. per-row `slot_type` labeling) and can diverge even when the grid itself is fully and singly occupied.

**Resulting design decision — gating.** Because a composition mismatch is trivially and uninformatively true during any *incomplete* build (an unfinished timetable has fewer than 570 regular rows and fewer than 60 tukra rows simply because it isn't finished — that fact is already fully reported via the hole violations in (b)), `check_conservation` only evaluates sub-check (c) — i.e. it only has the *opportunity* to produce a `VIOLATION_COMPOSITION_MISMATCH` — when sub-check (b) found **zero** `VIOLATION_UNASSIGNED_CELL` and **zero** `VIOLATION_DOUBLE_BOOKED_CELL` entries (every one of the `grand_total` cells has exactly one row). This reserves the composition violation for the one case where it is genuinely new information: a timetable that looks fully conserved at the cell level but has rows mislabeled `regular`/`tukra` internally — a bug the cell check cannot see, because it never inspects `slot_type`. If sub-check (b) reports any hole or double-booking at all, sub-check (c) is skipped (not run, not reported) for that call — its answer would be a derivable, redundant restatement of "the timetable isn't finished/correct yet," which the caller already knows from (b).

**New violation kind, flagged.** P1-OVERVIEW.md §2's kind table lists only `VIOLATION_UNASSIGNED_CELL` and `VIOLATION_DOUBLE_BOOKED_CELL` for `check_conservation`, and its own text asks per-feature specs to flag any new kind explicitly rather than silently invent one. This spec introduces one:

```python
VIOLATION_COMPOSITION_MISMATCH = 'composition_mismatch'
```

Emitted **at most once per `check_conservation` call** (an aggregate fact about the whole table, not a per-row or per-cell fact), only under the gating condition above. `day = None`, `period = None` (not cell-specific — P1-OVERVIEW.md §2's contract explicitly allows `Optional[int]` here for exactly this reason). `refs = []`: the mismatch is a table-wide statistical fact, not attributable to specific offending row(s) without a per-section, per-position analysis this function does not perform (that finer-grained diagnosis, if ever wanted, belongs to `check_vacancies`'s capacity-aware logic, FEAT-013 — see §7 Out-of-scope). `detail` is an exact-format string (§2.6):

```
f"Composition mismatch: {reg_count} regular assignments (expected {regular_total}), "
f"{tuk_count} tukra assignments (expected {extra_total})"
```

*(This kind should be added to `P1-OVERVIEW.md` §2's table when this function is implemented — noted here, not done by this spec, since P1-OVERVIEW.md is out of this document's scope to edit; see Open Questions.)*

### 2.4 Reference implementation shape (illustrative, not gospel — the algorithm, not literal production code)

```python
from collections import defaultdict

def check_conservation(db: sqlite3.Connection) -> list[Violation]:
    cur = db.cursor()

    sections = cur.execute("SELECT id, name FROM class_sections").fetchall()
    if not sections:
        return []  # nothing declared yet — see Boundary Rules §5

    regular_total, extra_total, grand_total = cur.execute(
        "SELECT SUM(capacity) * 5, SUM(extras) * 5, SUM(capacity + extras) * 5 "
        "FROM class_sections"
    ).fetchone()  # P1-OVERVIEW.md §3 canonical derivation

    rows = cur.execute(
        "SELECT id, class_section_id, day, period FROM assignments"
    ).fetchall()
    by_cell: dict[tuple[int, int, int], list[int]] = defaultdict(list)
    for row_id, cs_id, day, period in rows:
        by_cell[(cs_id, day, period)].append(row_id)

    violations: list[Violation] = []
    for cs_id, cs_name in sections:
        for day in DAYS:
            for period in PERIODS:
                cell_rows = by_cell.get((cs_id, day, period), [])
                if len(cell_rows) == 0:
                    violations.append(Violation(
                        kind=VIOLATION_UNASSIGNED_CELL,
                        day=day, period=period,
                        detail=f"{cs_name} day {day} period {period}: "
                               f"unassigned (0 of 1 expected)",
                        refs=[cs_id],
                    ))
                elif len(cell_rows) >= 2:
                    violations.append(Violation(
                        kind=VIOLATION_DOUBLE_BOOKED_CELL,
                        day=day, period=period,
                        detail=f"{cs_name} day {day} period {period}: "
                               f"double-booked ({len(cell_rows)} of 1 expected)",
                        refs=sorted(cell_rows),
                    ))
                # == 1 -> clean, no violation

    if not violations:  # gating condition, §2.3.1 — only when (b) is fully clean
        reg_count, tuk_count = cur.execute(
            "SELECT "
            "(SELECT COUNT(*) FROM assignments WHERE slot_type='regular'), "
            "(SELECT COUNT(*) FROM assignments WHERE slot_type='tukra')"
        ).fetchone()
        if reg_count != regular_total or tuk_count != extra_total:
            violations.append(Violation(
                kind=VIOLATION_COMPOSITION_MISMATCH,
                day=None, period=None,
                detail=f"Composition mismatch: {reg_count} regular assignments "
                       f"(expected {regular_total}), {tuk_count} tukra assignments "
                       f"(expected {extra_total})",
                refs=[],
            ))

    return violations
```

`sorted(cell_rows)` in the double-booked branch gives deterministic `refs` ordering for tests (§2.5's `refs` convention). This is illustrative of the algorithm's shape; the actual implementation is free to batch differently (e.g. one `GROUP BY class_section_id, day, period HAVING COUNT(*) != 1` query for the non-empty cells, combined with a Python-side pass to find the cells present in the cross-product but absent from that query's results) as long as the resulting `Violation` set is identical.

### 2.5 `refs` convention (resolving P1-OVERVIEW.md §2's open question, for this function)

- `VIOLATION_UNASSIGNED_CELL`: `refs = [class_section_id]`. There is nothing else to reference — the cell is empty by definition, so the only affected entity is the class-section whose cell is missing a row.
- `VIOLATION_DOUBLE_BOOKED_CELL`: `refs = [assignment_id, assignment_id, ...]` — **every** conflicting row's id in that cell (not just two, if there are three or more), sorted ascending for determinism.
- `VIOLATION_COMPOSITION_MISMATCH`: `refs = []` — a whole-table aggregate fact, per §2.3.1.

### 2.6 Headline status string — a presentation-layer derivation, not a second return value

FEATURES_BACKLOG's FEAT-011 entry and SPEC.md §3 both quote a status-bar string ("628/630 assigned…", "628/630 assigned — 2 open, 0 clashes"). Per P1-OVERVIEW.md §5's exact signature, `check_conservation(db) -> list[Violation]` has no second return channel — the headline **must** be computed by the caller from the violation list, not returned alongside it.

**Exact derivation formula:**

```
open_count     = count of Violation where kind == VIOLATION_UNASSIGNED_CELL
clash_count    = count of Violation where kind == VIOLATION_DOUBLE_BOOKED_CELL
assigned       = expected_total - open_count       # expected_total = grand_total, §2.3(a)
headline       = f"{assigned}/{expected_total} assigned — {open_count} open, {clash_count} clashes"
```

Note deliberately: **`assigned` is a cell-coverage count, not a raw row count.** A double-booked cell is still "assigned" (it has ≥1 row — the cell is covered, just over-covered), so `clash_count` never reduces `assigned` and `assigned` can never exceed `expected_total`. This is worked through concretely for the double-booking scenario in §4.4 below — the arithmetic deliberately does **not** produce a "631/630" reading, because that would misrepresent a bounded percentage-complete figure as something that can overshoot 100%, which is not how the SPEC.md-quoted headline is meant to read.

**Recommended small P1 helper (a spec decision, not gospel — flagged as such):**

```python
# timetable/validation.py, alongside check_conservation
def format_conservation_status(violations: list[Violation], expected_total: int) -> str:
    """Derive the headline status string from check_conservation's output.
    Pure, no UI, no db access — testable in isolation per CLAUDE.md law 4.2."""
    open_count = sum(1 for v in violations if v.kind == VIOLATION_UNASSIGNED_CELL)
    clash_count = sum(1 for v in violations if v.kind == VIOLATION_DOUBLE_BOOKED_CELL)
    assigned = expected_total - open_count
    return f"{assigned}/{expected_total} assigned — {open_count} open, {clash_count} clashes"
```

This spec recommends this helper live in P1 (`validation.py`) rather than P2/P5, because it operates purely on `Violation` data plus one integer, with zero UI or rendering concerns — exactly the kind of function CLAUDE.md law 4.2 wants kept in the pure core, testable without a UI (mirroring how `compress_days`, FEAT-010, was kept in P1 despite being "a rendering primitive" — P1-OVERVIEW.md §7). The one genuine judgment call: `expected_total` is **not** computed inside `format_conservation_status` (it takes it as a parameter) because the caller (P2/P5, running live after every mutation per SPEC.md §3) will already have it in hand from whatever query produced `violations`, and re-deriving it a second time inside the formatter would be a redundant `class_sections` query on every UI refresh. If a future caller finds this awkward, wrapping both calls in one convenience function is a P2/P5 concern, not a reason to move this helper out of P1.

---

## 3. Edge Cases & Domain Rules

- **Empty `assignments` table (fresh, freshly-seeded DB, 0 rows):** every one of the `grand_total` cells (630 for the real school) is a hole. This is reported as **one `Violation` per cell**, not one summary violation — per CLAUDE.md law 4.7 ("UI decides how to display violations") the UI needs per-cell identity to highlight the correct cells; collapsing 630 holes into one violation would throw away exactly the information P5's grid-highlighting needs. A fresh DB thus legitimately returns exactly 630 `VIOLATION_UNASSIGNED_CELL` entries — this is the **correct, expected** output for that state, not a bug (P0_data_foundation.md §3.7: "all validations must handle this gracefully... `check_conservation` reports 0/630 assigned").
- **Orphaned assignments (`teacher_id = SENTINEL_TEACHER_ID`, i.e. `0`):** an orphaned row is still exactly one row at its `(class_section_id, day, period)` cell — the class/day/period/subject are preserved verbatim when a teacher leaves (CLAUDE.md §7, P0_data_foundation.md §3.8). From `check_conservation`'s point of view this cell has count `1` and is **clean, not a hole** — the fact that it needs a *new* teacher is `check_vacancies`'s concern (FEAT-013), which P1-OVERVIEW.md §8 notes explicitly must "treat sentinel-owned rows as filled cells that are also flagged as open-for-reassignment, not as holes." `check_conservation` must never special-case `teacher_id == 0`; it only ever counts rows per cell, and a sentinel-owned row counts exactly the same as any other.
- **`combined_AB` / `elective_block` rows (SPEC.md §1 facts 3–4):** worked through concretely using the grade-9/10 Computer/Biology example. Per P0_data_foundation.md §3.4, an elective block's write-both-rows invariant means P4 writes rows individually keyed to **one `class_section_id` each** — e.g. one row for the Computer-teacher side of the pairing (its own `class_section_id`, `group_type='elective_block'`, `block_id` set), and a second row for the Biology-teacher side (a **different** `class_section_id`, same `block_id`). Each of these two rows lands in exactly one `(class_section_id, day, period)` cell — the same shape as any `group_type='single'` row. **Conclusion: `check_conservation` needs zero special-case logic for `elective_block` or `combined_AB` group types.** Its plain per-cell grouping already produces the correct result — two rows, two different class-sections, each cell getting exactly one row — precisely because the grain this function operates on (`class_section_id`, `day`, `period`) is the same grain every row already carries regardless of `group_type` (P1-OVERVIEW.md §4: "`slot_type`, `group_type`, and `block_id` refine, but do not replace, this grain"). Whether the *right* two teachers/rooms are paired, and whether both teachers are otherwise free that slot, is `check_block_integrity`'s job (FEAT-015) — `check_conservation` only sees "this cell has one row," never inspecting `block_id` or which block a row belongs to.
- **Split-regular slots (Req 13, SPEC.md §1 fact 2b):** walked through concretely with the real P.St/Zulfiqar (days 1–3) + TJQ/Haroon (days 4–5) example for class 10, both sections. This produces 5 rows total for that (class_section, period) pair, but each row carries a **different `day`** — so the cell grain `(class_section_id, day, period)` splits them into 5 *distinct* cells (one per weekday), each independently getting exactly 1 row: `(10-A, 1, 4)` → Zulfiqar/P.St, `(10-A, 2, 4)` → Zulfiqar/P.St, `(10-A, 3, 4)` → Zulfiqar/P.St, `(10-A, 4, 4)` → Haroon/TJQ, `(10-A, 5, 4)` → Haroon/TJQ. **Zero special-casing is needed** — this is exactly CLAUDE.md law 4.6's point ("Assignment grain is (teacher × day × period)... Day-splits and split-regular slots fall out of this naturally; never model a week as one row"). `check_conservation` doesn't know or care that these 5 rows are "one logical slot split two ways"; it only ever sees 5 independent, individually-satisfied cells. Detecting whether the 5 days actually form a clean partition (no day double-claimed, no day missed) is `check_split_regular`'s job (FEAT-012) — a genuinely different question from "does each individual day's cell have exactly one row," which is all `check_conservation` asks.

---

## 4. User Scenarios

All scenarios assume the real seed data (18 class-sections, `grand_total = 630`, `regular_total = 570`, `extra_total = 60`) unless noted otherwise.

### 4.1 Fresh, freshly-seeded, empty-of-assignments DB

`assignments` has 0 rows. Cell check: all 630 cells are holes → 630 `VIOLATION_UNASSIGNED_CELL` entries. Gating condition for composition (§2.3.1) is not met (violations present) → composition sub-check skipped.

- **Violations:** exactly 630, all `unassigned_cell`.
- **Headline:** `open_count=630`, `clash_count=0`, `assigned = 630 - 630 = 0` → `"0/630 assigned — 630 open, 0 clashes"`.

### 4.2 Golden fully-correct timetable (CLAUDE.md §6 golden invariant fixture)

Every one of the 630 cells has exactly one row; regular rows total exactly 570, tukra rows exactly 60. Cell check: clean, zero violations. Gating condition met (zero holes, zero double-bookings) → composition sub-check runs: `reg_count == 570 == regular_total`, `tuk_count == 60 == extra_total` → clean.

- **Violations:** `[]`.
- **Headline:** `"630/630 assigned — 0 open, 0 clashes"`.

This is the regression anchor FEAT-016's golden test asserts (P1-OVERVIEW.md §6).

### 4.3 One hole (one cell has zero rows, everything else golden)

Cell check: 629 cells clean, 1 cell with count 0 → 1 `VIOLATION_UNASSIGNED_CELL`. Gating not met (one violation present) → composition skipped.

- **Violations:** exactly 1, `unassigned_cell`.
- **Headline:** `open_count=1`, `clash_count=0`, `assigned = 630 - 1 = 629` → `"629/630 assigned — 1 open, 0 clashes"`.

### 4.4 One double-booking (two teachers claim the same cell, everything else golden)

629 cells have exactly 1 row; 1 cell has exactly 2 rows (two different teachers, or the same teacher twice — `check_conservation` doesn't distinguish, that's `check_teacher_clashes`'s lens). Cell check: 1 `VIOLATION_DOUBLE_BOOKED_CELL`, `refs` containing both conflicting `assignment_id`s. Gating not met → composition skipped.

**Exact headline arithmetic, worked through (not hand-waved):** `open_count = 0` (no cell has zero rows — the double-booked cell has *too many*, not too few). `clash_count = 1`. `assigned = expected_total - open_count = 630 - 0 = 630`. Headline: `"630/630 assigned — 0 open, 1 clashes"`.

This is **not** `"631/630 assigned…"` — the total row count is indeed 631 (629×1 + 1×2), but `assigned` in the headline formula is defined as *cell coverage* (`expected_total - open_count`), not *raw row count*. A double-booked cell is still counted as "covered" for headline purposes (it has a row — arguably too many, but not zero), so `clash_count` affects the *clashes* figure, never the *assigned* figure, and `assigned` is structurally bounded at `expected_total` by construction. This reading is consistent with the app treating "628/630 assigned — 2 open, 0 clashes" (SPEC.md §3's own quoted example) as a percentage-complete indicator that a user reads as "how much of the school week still needs attention," where a clash is a different kind of attention-needed than a hole, not an excess to add on top of 630.

### 4.5 A well-formed split-regular slot (5 rows across the week, everything else golden)

Per §3's walkthrough: 5 rows, 5 distinct cells, each with count 1. Cell check: clean for all 5 (and the rest of the grid). This scenario produces **zero violations from `check_conservation`** for this slot — confirming that a correctly-partitioned split-regular slot is never mistaken for a double-booking (each day's row lives in its own cell, never sharing a cell with another day's row). Whether the partition itself is *valid* (no gap, no overlap across the 5 days) is `check_split_regular`'s job, not this function's — `check_conservation` would be equally silent (zero violations, for this slot) even if the partition were broken in a way that doesn't affect per-day cell occupancy (e.g. two parts both covering days 1–3, leaving 4–5 uncovered would show up here as 2 genuine holes at days 4–5, but a subtler malformation like both parts silently agreeing on identical days would not double up unless it produces >1 row in some single cell).

---

## 5. Boundary Rules

- **`class_sections` table is empty** (e.g. between `init_db()` and `load_seed()`, per `P0_data_foundation.md` §5.2's own sequence): `sections` query returns no rows. `grand_total` would be `NULL` from `SUM()` over an empty table if computed — but the function short-circuits before that: with no class-sections, there is no cell space to check, so it returns `[]` immediately, exactly mirroring P0_data_foundation.md §5.2's stated precedent ("`check_conservation` reports 0/0 slots assigned" is `[]` — a trivially clean state — with `expected_total = 0` for headline purposes). This is **not an error**; it's a valid, if unusual, transient state.
- **Rows referencing a `class_section_id` that no longer exists:** structurally prevented by `assignments.class_section_id`'s `NOT NULL REFERENCES class_sections(id) ON DELETE RESTRICT` (P0_data_foundation.md §2.1 DDL) — a class-section cannot be deleted while referenced. `check_conservation` takes a defensive-but-trusting stance: it never queries for orphaned FKs itself; it iterates class-sections from `class_sections` and joins `assignments` rows to them by key, so a hypothetical FK-bypassing row (e.g. inserted with `PRAGMA foreign_keys = OFF`, against P0's stated invariant that FKs stay on throughout, `P0_data_foundation.md` §2.2) would simply never appear in any cell's count for any real section — it would silently vanish from consideration rather than crash. This mirrors P0's own stance of trusting schema-level enforcement rather than re-validating it in application code.
- **Rows with `day`/`period` outside 1–5 / 1–7:** structurally prevented by the `CHECK (day BETWEEN 1 AND 5)` / `CHECK (period BETWEEN 1 AND 7)` constraints (P0_data_foundation.md §2.1 DDL). `check_conservation` trusts these constraints and does not re-validate day/period ranges on read — a row with, say, `day=6` could not exist in a schema-conformant database, so the function's `DAYS`/`PERIODS` loop bounds are safe to treat as exhaustive without a runtime guard against out-of-range data.

---

## 6. Acceptance Criteria

Quantitative, exact-value assertions (CLAUDE.md §6 style — "each needs tests for the clean case AND each failure mode"):

- [ ] §4.1 (fresh empty DB): `len(check_conservation(db)) == 630`; every entry has `kind == VIOLATION_UNASSIGNED_CELL`; `format_conservation_status(violations, 630) == "0/630 assigned — 630 open, 0 clashes"`.
- [ ] §4.2 (golden fixture, CLAUDE.md §6's own regression anchor): `check_conservation(db) == []`; `format_conservation_status([], 630) == "630/630 assigned — 0 open, 0 clashes"`.
- [ ] §4.3 (one hole): `len(check_conservation(db)) == 1`; that entry's `kind == VIOLATION_UNASSIGNED_CELL`, `refs == [affected_class_section_id]`; `format_conservation_status(...) == "629/630 assigned — 1 open, 0 clashes"`.
- [ ] §4.4 (one double-booking): `len(check_conservation(db)) == 1`; that entry's `kind == VIOLATION_DOUBLE_BOOKED_CELL`, `refs` contains exactly the two (or more) conflicting `assignment_id`s, sorted; `format_conservation_status(...) == "630/630 assigned — 0 open, 1 clashes"` — **not** `"631/630..."` (verify the arithmetic explicitly, per §4.4).
- [ ] §4.5 (well-formed split-regular slot): the 5 rows of the slot produce zero violations from `check_conservation` specifically (a separate test from FEAT-012's own partition-correctness tests).
- [ ] §5 (empty `class_sections`): `check_conservation(db) == []` on a DB with `init_db()` run but `load_seed()` not yet run (or a synthetic empty `class_sections` table).
- [ ] **Never-hard-codes-630 test:** build a synthetic in-memory DB with a *different* `class_sections` composition (e.g. 3 sections with capacities/extras that do not sum to 570/60/630 — say `Σ(capacity+extras)*5 = 175`), fill it completely and correctly, and assert `check_conservation` returns `[]` and `format_conservation_status(..., 175) == "175/175 assigned — 0 open, 0 clashes"` — i.e. the function computes correctly against whatever `class_sections` says, never assuming the literal numbers 570/60/630.
- [ ] **Composition sub-check, tested independently with a worked example:** construct a DB where every one of the `grand_total` cells has exactly one row (cell check clean) but one section's periods are deliberately mislabeled (one `regular` row where a `tukra` row was expected, per §2.3.1's worked scenario) — assert exactly one `VIOLATION_COMPOSITION_MISMATCH` is returned, with `day=None`, `period=None`, `refs=[]`, and a `detail` string matching the exact format in §2.3.
- [ ] **Composition gating test:** construct a DB with both an unfilled cell (a hole) *and* a genuine regular/tukra mislabeling elsewhere — assert `check_conservation` reports only the hole (`VIOLATION_UNASSIGNED_CELL`) and does **not** additionally report `VIOLATION_COMPOSITION_MISMATCH` for that call (§2.3.1's gating rule).
- [ ] Orphaned-assignment test: a cell whose sole row has `teacher_id == SENTINEL_TEACHER_ID` produces **no** violation from `check_conservation` (it is a filled cell, not a hole) — cross-reference P1-OVERVIEW.md §8.
- [ ] Elective-block test: a valid grade-9/10 block (two rows, two different `class_section_id`s, same `block_id`, `group_type='elective_block'`) produces zero violations from `check_conservation` for those two cells.
- [ ] `check_conservation` never raises for any of the above inputs — always returns `list[Violation]`, per P1-OVERVIEW.md §2's contract.

Test naming per CLAUDE.md §5/§6 convention: `test_check_conservation_fresh_db_reports_630_holes`, `test_check_conservation_golden_fixture_is_clean`, `test_check_conservation_one_hole_reports_single_violation`, `test_check_conservation_one_double_booking_reports_single_violation`, `test_check_conservation_split_regular_slot_produces_no_violation`, `test_check_conservation_empty_class_sections_returns_empty_list`, `test_check_conservation_derives_totals_not_hardcoded`, `test_check_conservation_composition_mismatch_detected_when_cells_clean`, `test_check_conservation_composition_suppressed_when_holes_present`, `test_check_conservation_orphaned_assignment_not_a_hole`, `test_check_conservation_elective_block_rows_each_satisfy_own_cell`, `test_format_conservation_status_matches_spec_example`.

---

## 7. Out-of-Scope

- **Split-regular gap/overlap validation.** Whether a multi-part regular slot's day-parts actually form a clean 5-day partition (no gap, no overlap) is `check_split_regular`'s job (FEAT-012, P1-OVERVIEW.md §8). `check_conservation` only confirms each individual day's cell has exactly one row (§3, §4.5) — it has no notion of "these 5 cells are one logical slot" at all.
- **Teacher-level clash detection across different cells.** `check_teacher_clashes` (FEAT-013) groups by the **teacher-slot grain** `(teacher_id, day, period)` instead of the cell grain — catching a teacher double-booked across two *different* class-sections at the same time, which `check_conservation`'s cell-grain view cannot see (each of those two cells individually has exactly 1 row; nothing here is wrong from a cell-occupancy point of view). P1-OVERVIEW.md §2 is explicit that these are "deliberately different lenses" and both can legitimately fire on the same underlying data problem — e.g. a genuinely malformed `combined_AB` pairing (wrong teacher on the wrong section) might trip `check_teacher_clashes` while leaving `check_conservation` entirely silent.
- **Per-teacher period-count targets.** `check_period_counts` (FEAT-013) compares each teacher's total assigned rows to their own `target_periods`. `check_conservation` has no notion of per-teacher totals at all — it only ever counts rows per cell.
- **Class-master lock enforcement.** `check_class_master_locks` (FEAT-014) verifies period 1, all 5 days, is held by the correct master teacher for each class-section. `check_conservation` treats a class-master's cell exactly like any other cell — it confirms the cell has exactly one row, never who that row belongs to or whether it's the right subject.
- **Elective-block teacher/room conflict details beyond basic cell occupancy.** `check_block_integrity` (FEAT-015) verifies both block teachers are otherwise free that slot and the two rooms don't collide with another class. `check_conservation` only ever sees "this cell has one row" — it cannot and does not check whether that row's teacher/room pairing is the *correct* one, only that the cell isn't empty or doubled-up (§3's elective-block walkthrough).

---

## Open Questions

1. **`VIOLATION_COMPOSITION_MISMATCH` is a new kind not yet listed in `P1-OVERVIEW.md` §2's table.** This spec introduces and fully specifies it (§2.3, §2.5) but does not edit `P1-OVERVIEW.md` itself (out of this document's scope). Whoever implements this function should add a row to that table at the same time, per its own instruction to flag new kinds explicitly rather than let specs drift silently out of sync with the shared table.
2. **Whether `format_conservation_status` belongs in P1 (`validation.py`) or is purely a P2/P5 presentation concern is a genuine toss-up**, flagged as such in §2.6. This spec recommends P1 for testability (CLAUDE.md law 4.2) but the function has zero dependents within P1 itself — if a future spec (P2's view layer, or P5's status bar) finds a reason to want it shaped differently (e.g. bundled with a live `expected_total` re-query for convenience), moving or wrapping it is a reasonable divergence from this recommendation, not a violation of it.
3. **Whether a finer-grained, *per-section* composition check (as opposed to this function's whole-table aggregate) is worth adding somewhere** — e.g. as part of `check_vacancies`'s capacity-aware logic (FEAT-013) — is a real gap this spec surfaces (§2.3.1) but does not resolve, since it is arguably outside `check_conservation`'s stated scope (SPEC.md §3 describes the composition check strictly as an aggregate 570-vs-60 comparison). Flagged for FEAT-013's spec to consider, not decided here.

---

## Cross-References to Authoritative Docs

- **P1-OVERVIEW.md §1:** why P1 exists as a whole; this function is its root (§7 there).
- **P1-OVERVIEW.md §2:** the `Violation` contract and `VIOLATION_*` kind table; this spec adds `VIOLATION_COMPOSITION_MISMATCH` to it (flagged, Open Question 1).
- **P1-OVERVIEW.md §3:** the derive-don't-hard-code-630 SQL pattern; this spec is where it's first concretely exercised (§2.4 above).
- **P1-OVERVIEW.md §4:** cell grain vs. teacher-slot grain; `check_conservation` is the canonical cell-grain check.
- **P1-OVERVIEW.md §5:** the pure-function/no-Flet/no-commit contract and this function's phase-level signature.
- **P1-OVERVIEW.md §6:** the phase exit criterion and golden test this function's §4.2 scenario is the anchor for.
- **P1-OVERVIEW.md §7:** the dependency tree; this function is the true root of P1 (FEAT-012–015 all gate on it).
- **P1-OVERVIEW.md §8:** the domain-invariant recap; this function protects "the 630 slots are each assigned exactly once."
- **CLAUDE.md law 4.5:** never hard-code 630; §2.1/§2.2 above are this law's concrete application.
- **CLAUDE.md law 4.6:** assignment grain (teacher × day × period); §3's split-regular walkthrough is this law's proof-by-example.
- **CLAUDE.md law 4.7:** errors are values; this function never raises for a timetable problem, only reports `Violation`s.
- **CLAUDE.md §6:** golden invariant test; §4.2/§6 above are the anchor this testing mandate describes.
- **CLAUDE.md §7:** first domain invariant ("the 630 slots are each assigned exactly once (0 = hole, ≥2 = clash)") — this function's entire reason for existing.
- **MY_REQUIREMENTS.md §F.13:** the literal 630-conservation requirement text, including the split-regular counts-as-one clarification and the 570/60 cross-check arithmetic.
- **MY_REQUIREMENTS.md §F.12a:** split-regular slot rule (§3's walkthrough source).
- **MY_REQUIREMENTS.md §F.14:** Library exclusion (why `subjects` never contains a "Library" row for this function to ever encounter).
- **SPEC.md §1 fact 8:** "All classes run 7 daily periods" — the source resolving §2.2's period-range question.
- **SPEC.md §1 fact 12:** the master-invariant statement this whole spec elaborates, including the "18/7/5 grid vs. 570+60 composition must always agree" line driving §2.2/§2.3.1.
- **SPEC.md §1 facts 3, 4:** elective block and combined-AB structure, worked through in §3.
- **SPEC.md §1 fact 2b:** split-regular slots, worked through in §3/§4.5.
- **SPEC.md §3:** `check_conservation`'s one-paragraph authoritative description; this spec's §2 is its full elaboration.
- **SPEC.md §8 step 2:** build-order placement ("build this first, it subsumes clash+vacancy").
- **FEATURES_BACKLOG.md FEAT-011 entry:** the authoritative scope line and functional goals this spec elaborates in full.
- **`docs/specs/P0_data_foundation.md` §2.1 (DDL):** `assignments`/`class_sections` schema, CHECK/FK constraints this function trusts (§5).
- **`docs/specs/P0_data_foundation.md` §2.2:** the seed-time 570/60/630 assertion this spec's §1 explicitly contrasts itself against.
- **`docs/specs/P0_data_foundation.md` §2.3:** `Violation`/`VIOLATION_*` dataclass and constants; `SENTINEL_TEACHER_ID`.
- **`docs/specs/P0_data_foundation.md` §3.7, §3.8:** fresh-DB and orphaned-assignment handling this spec's §3/§5 build on.

---

**End of FEAT-011 Spec**
