# FEAT-012 — `check_split_regular` (Split-Regular Partition Check)

**Phase:** P1 (validation layer — CLAUDE.md §6 calls this "the heart"; test it hardest)
**Feature:** FEAT-012 (`check_split_regular`)
**Upstream deps:** FEAT-011 (`check_conservation` must be green first — see §7 below for why)
**Downstream gates:** Feeds FEAT-016 (`run_all_validations` + golden test); gates FEAT-043 (split-regular builder op, which "enforces `check_split_regular`" per SPEC.md §5a)

This spec covers only what is specific to `check_split_regular`. Shared P1 material — the `Violation` contract and `VIOLATION_*` kind table, the derive-don't-hard-code-630 SQL pattern, the cell-grain-vs-teacher-slot-grain distinction, the pure-function contract, the phase exit criterion, and the CLAUDE.md §7 invariant map — is defined once in `docs/specs/P1-OVERVIEW.md` and cited by section below, not restated.

---

## 1. Goal

`check_split_regular` enforces Req 12a (MY_REQUIREMENTS.md §F.12a), the rule that a regular subject-slot shared across the week by two (or more) teachers must, taken together, cover Monday–Friday exactly once — no day left uncovered, no day claimed twice.

**The real example that motivates this feature** (MY_REQUIREMENTS.md §F.12a, confirmed by the user, also walked through in FEAT-011.md §3): for class 10 (both sections), period 4, the actual school timetable reads **"P.St / Zulfiqar (1,2,3), TJQ / Haroon (4,5)"** — Pakistan Studies taught by Zulfiqar on days 1–3, Tarjuma-tul-Quran taught by Haroon on days 4–5. Two different teachers, two different subjects, one shared weekly slot. The user's own words: *"consider this also a broken setup [if not covered right] — 3 days one subject, 2 days a second subject — which as a whole equals one full subject of 5 days."* The rule they stated directly: *"the day-parts of such a split-regular slot must always fully cover all 5 days, with no gap and no overlap."*

**Why this is a genuinely different question from FEAT-011's.** `check_conservation` (FEAT-011) already guarantees, for every individual `(class_section_id, day, period)` cell, that it has exactly one row — no holes, no double-bookings, at the single-day grain. FEAT-011.md §3 works through this exact P.St/Zulfiqar + TJQ/Haroon example and concludes: *"Zero special-casing is needed... `check_conservation` doesn't know or care that these 5 rows are 'one logical slot split two ways'; it only ever sees 5 independent, individually-satisfied cells. Detecting whether the 5 days actually form a clean partition (no day double-claimed, no day missed) is `check_split_regular`'s job (FEAT-012) — a genuinely different question."* This spec is that different question, picked up exactly where FEAT-011 left off: given that each individual day's cell is already known to be well-formed (FEAT-011's job), does the **set** of teacher/subject combinations spread across those 5 daily cells, for one `(class_section, period)`, form a valid intentional 5-day partition — as opposed to (say) 5 unrelated single-day assignments that simply happen not to repeat a teacher?

This is CLAUDE.md §7's second non-negotiable domain invariant: *"A split-regular slot covers all 5 days exactly once — no gap, no overlap."*

---

## 2. Functional Requirements

```python
def check_split_regular(db: sqlite3.Connection) -> list[Violation]:
    """For every (class_section_id, period) pair with 2+ distinct (teacher_id, subject_id)
    combinations among its slot_type='regular' rows, verify the combinations' claimed
    days partition {1,2,3,4,5} exactly — every day covered by exactly one combination.
    Slots with 0 or 1 distinct combination present are not splits and are not inspected
    further by this function. See FEAT-012.md."""
```

Pure, read-only, no Flet imports, no writes/commits — per P1-OVERVIEW.md §5 and CLAUDE.md law 4.2/4.3.

### 2.1 Grain and scope: regular rows only

Groups by the **cell grain's class/period projection** `(class_section_id, period)` — a coarsening of the cell grain defined in P1-OVERVIEW.md §4 that deliberately drops `day`, because the entire question this function answers is "how are these 5 days' worth of rows, for this one class-section-period, divided up among teachers?"

**Only `slot_type = 'regular'` rows participate.** Tukra rows are excluded from every query this function runs — never fetched, never grouped, never counted. This is deliberate, not an oversight: SPEC.md §1 fact 9 and CLAUDE.md law 4.7's third invariant establish that tukra day-splits (e.g. `Urdu/Irfan(1,2), PT/Irfan(3,4,5)`) are legitimate slack-filling by construction, filled per-day to balance a teacher's count, and an **empty tukra is deliberately fine** — there is no "this tukra must fully cover 5 days" obligation to check. Applying a Mon–Fri completeness rule to tukry would directly contradict CLAUDE.md §7's "Tukry are the extras... an empty tukra is slack, NOT a vacancy." §3 below re-confirms this boundary with a worked contrast.

### 2.2 The detection rule: distinguishing a normal regular slot from a split-regular slot

For each `(class_section_id, period)` pair that has **at least one** `slot_type='regular'` row (pairs with zero regular rows for the period across all 5 days never enter consideration — there is nothing to group, and all 5 of those cells are simply holes, entirely FEAT-011's territory):

1. Collect all regular rows for that pair, across whichever of the 5 days currently have any (mid-build timetables may have fewer than 5).
2. For each row, compute its **combo** — `(teacher_id, subject_id)`. (Regular rows always carry `subject_id`, never `custom_subject` — P0_data_foundation.md §2.1's CHECK constraint guarantees this — so `(teacher_id, subject_id)` is always well-defined and complete for a regular row; there is no third case to handle.)
3. Take the **set** of distinct combos present across all of that pair's rows (any day, any count).

**Resolved detection rule:**

- **0 distinct combos is unreachable** by construction (step 1 only considers pairs with ≥1 row).
- **Exactly 1 distinct combo** → this is an ordinary regular slot (the overwhelming majority of the 570 regular slots) — or a split-regular slot that is simply still mid-build with only one of its parts filled in so far. **Either way, it is not a split *yet*, from this function's point of view, and `check_split_regular` does not inspect it further — it contributes zero violations for this pair, full stop**, even if fewer than 5 days currently have rows. FEATURES_BACKLOG's scope line for this feature is specific: it "ensures any **multi-teacher** regular slot partitions Mon–Fri exactly once" — the partition obligation only attaches once a slot is *actually* multi-teacher (2+ distinct combos observed). A single-combo slot with gaps is a `check_conservation` hole story, not a `check_split_regular` partition story (§5 elaborates the mid-build case with an exact scenario).
- **2 or more distinct combos** → this pair **is** a split-regular slot, and the partition-validation rule (§2.3) applies to it.

This is the resolution to the spec's central design question: **the detection signal is purely "how many distinct `(teacher_id, subject_id)` combos exist among this pair's current rows" — 1 combo (however many days it currently spans) never triggers partition logic; 2+ combos always does, regardless of how many days are currently filled.**

### 2.3 The partition-validation rule (for 2+-combo slots only)

Once a `(class_section_id, period)` pair is known to be a genuine split (2+ distinct combos), validate its partition **per weekday**, iterating `DAYS` (P1-OVERVIEW.md §3 / FEAT-011.md §2.1's shared `range(1, 6)` constant):

For each `day` in `DAYS`:

- Let `combos_today` = the set of distinct combos among rows on that specific day for this pair (not the raw row count — see the same-combo-twice edge case in §3).
- `len(combos_today) == 0` → **gap**: no part of the partition covers this day. Emit `VIOLATION_SPLIT_REGULAR_GAP`.
- `len(combos_today) == 1` → clean for this day; no violation. (Whether this day has one row or, pathologically, several rows *of the same combo*, is not this function's concern — see §3.)
- `len(combos_today) >= 2` → **overlap**: two or more different combos both claim this day. Emit `VIOLATION_SPLIT_REGULAR_OVERLAP`.

A clean split-regular slot is exactly the case where every day 1–5 has `combos_today` of size exactly 1, and the **union** of all days claimed by all combos together equals `{1, 2, 3, 4, 5}` with no day claimed by two combos — the per-day loop above is precisely the elementwise check of that union/no-overlap condition, expressed one day at a time so each violation can carry its own specific `day`.

### 2.4 Resolving what NEW information gap/overlap add over FEAT-011's hole/double-booking

This is the second half of the central design question, and it is answered precisely, not left open:

**A GAP finding is, at the underlying-fact level, always exactly coincident with a FEAT-011 hole for that same `(class_section_id, day, period)` cell.** Proof: `combos_today == 0` means literally zero rows exist for this pair on this day — which is precisely `check_conservation`'s `count == 0` hole condition (FEAT-011.md §2.3(b)) for that exact cell. There is no way for a day to be "missing from the union of combos" while having any row at all, because every row that exists belongs to some combo by definition (step 2 of §2.2). So `check_split_regular`'s gap detection can never surface a genuinely new empty-cell fact FEAT-011 doesn't already report — **this redundancy is real, not a design flaw**, and it is exactly what SPEC.md §3 itself anticipates: *"A gap = that day's cell is a hole (already caught by conservation)."*

**An OVERLAP finding is, at the underlying-fact level, always exactly coincident with a FEAT-011 double-booked-cell for that same cell** — `combos_today >= 2` requires at least 2 rows on that day (from 2 different combos), which is precisely `check_conservation`'s `count >= 2` condition for that cell. Again SPEC.md §3 anticipates this exactly: *"an overlap = two teachers on the same day (a clash)."*

**Resolved design decision: report independently, do not suppress or dedupe against FEAT-011's findings.** `check_split_regular` and `check_conservation` are deliberately different lenses on the same underlying data (the same pattern P1-OVERVIEW.md §2 already establishes for `check_conservation` vs. `check_teacher_clashes` — "both can legitimately fire on the same underlying data problem"). The two kinds carry genuinely different **framing**, aimed at a different **audience moment**:

- `VIOLATION_UNASSIGNED_CELL` on day 3 says, context-free: "this cell has nobody in it."
- `VIOLATION_SPLIT_REGULAR_GAP` on day 3 says, with partition context: "you were in the middle of building a P.St/TJQ-style split for this slot, and day 3 isn't covered by either part."

Someone editing a split-regular slot specifically (FEAT-043's builder op) wants the second framing, not just the first, in isolation — the whole point of the split-regular builder action (SPEC.md §5a) is to reason about the partition as one coherent object, and a validation message scoped to that object is more actionable there than a bare per-cell hole message. `run_all_validations` (FEAT-016) will therefore, for a broken split-regular slot, return **both** kinds for the affected day(s) — this is expected and correct, flagged here explicitly per P1-OVERVIEW.md §2's instruction that new/overlapping kinds be called out rather than silently assumed. No suppression logic is implemented in either function to avoid double-reporting; CLAUDE.md does not rule on this either way, so it is recorded as a deliberate spec decision, not an oversight (also noted in Open Questions).

### 2.5 `Violation` field values

Both kinds already exist in P1-OVERVIEW.md §2's table (`VIOLATION_SPLIT_REGULAR_GAP` = `'split_regular_gap'`, `VIOLATION_SPLIT_REGULAR_OVERLAP` = `'split_regular_overlap'`) and in P0_data_foundation.md §2.3's `Violation.kind` docstring — this spec introduces no new kind, only defines exactly how/when they fire.

**`VIOLATION_SPLIT_REGULAR_GAP`:**

- `day`: the specific missing day (one violation per missing day, never one violation summarizing several missing days — mirrors FEAT-011.md §3's "one `Violation` per cell," not one per slot).
- `period`: the slot's period.
- `detail`: exact format —
  ```
  f"{cs_name} day {day} period {period}: split-regular partition gap — no part covers this day"
  ```
  (mirrors FEAT-011.md §2.4's `"{cs_name} day {day} period {period}: unassigned (0 of 1 expected)"` phrasing, substituting the split-regular-specific clause for the generic one.)
- `refs`: **`[class_section_id]`** — resolved as follows. The day itself has zero rows, so (exactly as in FEAT-011's `VIOLATION_UNASSIGNED_CELL` convention, FEAT-011.md §2.5) there is no row to reference for *that day*; the only entity affected is the class-section whose slot has the gap. This spec deliberately does **not** additionally stuff the other partition parts' `assignment_id`s into `refs`, to keep `refs`'s meaning homogeneous per kind (every `VIOLATION_SPLIT_REGULAR_GAP.refs` is a single-element `[class_section_id]` list, exactly parallel to every `VIOLATION_UNASSIGNED_CELL.refs`) — mixing entity types within one `refs` list (a class-section id alongside unrelated assignment ids) would break that per-kind homogeneity that UI code (P5) relies on (P1-OVERVIEW.md §2's `refs` docstring: "meaning is context-dependent," i.e. dependent on `kind`, not ambiguous within one `kind`). The partition context (which parts exist, which days they cover) belongs in `detail`'s free text, not in `refs`.

**`VIOLATION_SPLIT_REGULAR_OVERLAP`:**

- `day`: the specific overlapping day (one violation per overlapping day).
- `period`: the slot's period.
- `detail`: exact format —
  ```
  f"{cs_name} day {day} period {period}: split-regular partition overlap — {n} parts claim this day"
  ```
  where `n = len(combos_today)`.
- `refs`: **`sorted(assignment_id, ...)` of every row present on that day for this pair** — mirrors FEAT-011.md §2.5's `VIOLATION_DOUBLE_BOOKED_CELL` convention exactly ("every conflicting row's id... sorted ascending for determinism"). This is homogeneous (all `assignment_id`s) and directly actionable — the UI can jump straight to the conflicting rows.

### 2.6 Reference implementation shape (illustrative, not gospel)

```python
from collections import defaultdict

def check_split_regular(db: sqlite3.Connection) -> list[Violation]:
    cur = db.cursor()
    rows = cur.execute(
        "SELECT a.id, a.class_section_id, a.day, a.period, a.teacher_id, a.subject_id, "
        "       cs.name "
        "FROM assignments a JOIN class_sections cs ON cs.id = a.class_section_id "
        "WHERE a.slot_type = 'regular'"
    ).fetchall()

    # (class_section_id, period) -> day -> list[(assignment_id, teacher_id, subject_id)]
    slots: dict[tuple[int, int], dict[int, list[tuple[int, int, int]]]] = defaultdict(
        lambda: defaultdict(list)
    )
    cs_names: dict[int, str] = {}
    for row_id, cs_id, day, period, teacher_id, subject_id, cs_name in rows:
        slots[(cs_id, period)][day].append((row_id, teacher_id, subject_id))
        cs_names[cs_id] = cs_name

    violations: list[Violation] = []
    for (cs_id, period), day_rows in slots.items():
        combos_present = {
            (t, s) for rows_today in day_rows.values() for (_, t, s) in rows_today
        }
        if len(combos_present) <= 1:
            continue  # ordinary regular slot, or a not-yet-split mid-build slot — §2.2

        cs_name = cs_names[cs_id]
        for day in DAYS:
            rows_today = day_rows.get(day, [])
            combos_today = {(t, s) for (_, t, s) in rows_today}
            if len(combos_today) == 0:
                violations.append(Violation(
                    kind=VIOLATION_SPLIT_REGULAR_GAP,
                    day=day, period=period,
                    detail=f"{cs_name} day {day} period {period}: "
                           f"split-regular partition gap — no part covers this day",
                    refs=[cs_id],
                ))
            elif len(combos_today) >= 2:
                conflict_ids = sorted(row_id for (row_id, _, _) in rows_today)
                violations.append(Violation(
                    kind=VIOLATION_SPLIT_REGULAR_OVERLAP,
                    day=day, period=period,
                    detail=f"{cs_name} day {day} period {period}: split-regular "
                           f"partition overlap — {len(combos_today)} parts claim this day",
                    refs=conflict_ids,
                ))
            # == 1 combo -> clean for this day, regardless of raw row count (§3)

    return violations
```

This is illustrative of the algorithm's shape; a batched SQL formulation (e.g. `GROUP BY class_section_id, period, day` plus a Python-side pass over the per-pair combo sets) is equally acceptable as long as the resulting `Violation` set is identical.

---

## 3. Edge Cases & Domain Rules

- **Single-teacher-all-5-days slot (the ordinary case, ~510 of the 570 regular slots for the real school).** `combos_present` has size 1. Per §2.2, this pair is skipped entirely — not treated as a degenerate 1-part "split," not inspected day-by-day, zero involvement from this function. This is the overwhelmingly common path through the function and must incur no overhead beyond building the combo set.
- **Clean 2-combo partition (the canonical P.St/Zulfiqar + TJQ/Haroon example).** `combos_present = {(Zulfiqar, P.St), (Haroon, TJQ)}`, size 2 → partition logic runs. Days 1–3: `combos_today = {(Zulfiqar, P.St)}`, size 1, clean. Days 4–5: `combos_today = {(Haroon, TJQ)}`, size 1, clean. Zero violations for this pair.
- **2-combo slot with a gap (e.g. days 1–2 = combo A, days 4–5 = combo B, day 3 has zero rows at all).** `combos_present` size 2 → partition logic runs. Day 3: `combos_today` size 0 → one `VIOLATION_SPLIT_REGULAR_GAP` for `day=3`. Per §2.4, `check_conservation` **also** reports a `VIOLATION_UNASSIGNED_CELL` for the same `(class_section_id, 3, period)` cell — both fire, by design, from different angles.
- **2-combo slot with an overlap (e.g. combo A claims days 1–3, combo B claims days 3–5 — day 3 has two rows, one from each combo).** `combos_present` size 2 → partition logic runs. Day 3: `combos_today` size 2 → one `VIOLATION_SPLIT_REGULAR_OVERLAP` for `day=3`, `refs` = both rows' `assignment_id`s. Per §2.4, `check_conservation` **also** reports a `VIOLATION_DOUBLE_BOOKED_CELL` for the same cell.
- **3-or-more combos partitioning cleanly (e.g. combo A = days 1–2, combo B = days 3–4, combo C = day 5).** Nothing in Req 12a or SPEC.md restricts a split to exactly two parts — the stated rule is only that "the day-parts... cover all 5 days exactly once," with no maximum-parts ceiling. `combos_present` size 3, union of claimed days = `{1,2,3,4,5}`, no day claimed twice → zero violations. Rare in the real seed data (the only documented example is 2-way) but explicitly valid; worth a dedicated test (§4.5, §6).
- **Same combo appearing twice on one day (a pathological but structurally possible state — e.g. a double-booked cell where, unusually, both conflicting rows happen to share the same `(teacher_id, subject_id)`).** `combos_today` for that day has size 1 (a *set*, not a multiset, of combos) — **not** an overlap from this function's point of view, even though the raw row count for that cell is 2. This is deliberate: `check_split_regular`'s partition logic is defined entirely in terms of *distinct combos per day*, never raw row counts (that is exactly `check_conservation`'s cell-grain job, §7 Out-of-Scope). If this pair's `combos_present` across the whole slot is otherwise only that one combo (size 1), the pair is skipped at §2.2 before this scenario is even reached, and the double-booking is reported solely by `check_conservation` — a genuine (if narrow) case where FEAT-012 stays silent on a cell FEAT-011 flags, because from the partition angle nothing is actually broken (one combo, however many redundant rows, still cleanly "claims" that one day).
- **Tukra slots are categorically out of scope.** The initial query in §2.6 filters `WHERE slot_type = 'regular'` — a tukra day-split such as `Urdu/Irfan(1,2), PT/Irfan(3,4,5)` (SPEC.md §1 fact 9) never enters `rows`, never enters `slots`, and is never evaluated for 5-day completeness. This is a hard scope boundary, not a bug: CLAUDE.md §7 states plainly that "an empty tukra is slack, NOT a vacancy," so demanding a tukra's day-parts sum to 5 days would be actively wrong, not merely unnecessary.
- **`group_type` is irrelevant to this function's grouping key.** A `combined_AB` or `elective_block` regular row still carries its own `class_section_id`, `period`, `teacher_id`, `subject_id` like any other row (P0_data_foundation.md §2.1); `check_split_regular` never inspects `group_type` or `block_id`, mirroring how `check_conservation` treats those rows identically to `group_type='single'` rows (FEAT-011.md §3).

---

## 4. User Scenarios

All scenarios assume the real seed data (18 class-sections) unless noted otherwise; the class-section is written as `10-A`, matching FEAT-011.md §3's own worked example.

### 4.1 Normal all-week regular slot (e.g. `10-A`, period 1, Bilal/Comp every day)

5 rows, all `(Bilal, Comp)`. `combos_present` size 1 → skipped at §2.2, not even entered into the per-day loop.

- **Violations:** `[]` for this pair.

### 4.2 Valid P.St(1,2,3)/TJQ(4,5) split — the canonical Req 12a example

`10-A`, period 4: day 1 = `(Zulfiqar, P.St)`, day 2 = `(Zulfiqar, P.St)`, day 3 = `(Zulfiqar, P.St)`, day 4 = `(Haroon, TJQ)`, day 5 = `(Haroon, TJQ)`. `combos_present = {(Zulfiqar,P.St), (Haroon,TJQ)}`, size 2 → partition logic runs. Every day's `combos_today` has size exactly 1; union of claimed days = `{1,2,3,4,5}`.

- **Violations:** `[]` for this pair — confirms a correctly-partitioned split-regular slot is clean.

### 4.3 Gap scenario

Same slot, but day 3's row is missing entirely (0 rows for `10-A`, day 3, period 4). `combos_present` still size 2 (days 1–2 and 4–5 still present) → partition logic runs. Day 3: `combos_today` size 0.

- **Violations:** exactly one `VIOLATION_SPLIT_REGULAR_GAP`, `day=3`, `period=4`, `refs=[class_section_id of 10-A]`, `detail == "10-A day 3 period 4: split-regular partition gap — no part covers this day"`.
- (Separately, `check_conservation` reports `VIOLATION_UNASSIGNED_CELL` for the same cell — §2.4.)

### 4.4 Overlap scenario

Same slot, but combo A (Zulfiqar/P.St) claims days 1–3 and combo B (Haroon/TJQ) claims days 3–5 (day 3 has both rows). `combos_present` size 2 → partition logic runs. Day 3: `combos_today = {(Zulfiqar,P.St), (Haroon,TJQ)}`, size 2.

- **Violations:** exactly one `VIOLATION_SPLIT_REGULAR_OVERLAP`, `day=3`, `period=4`, `refs` = the two conflicting `assignment_id`s (Zulfiqar's day-3 row and Haroon's day-3 row), sorted ascending, `detail == "10-A day 3 period 4: split-regular partition overlap — 2 parts claim this day"`.
- (Separately, `check_conservation` reports `VIOLATION_DOUBLE_BOOKED_CELL` for the same cell — §2.4.)

### 4.5 3-way clean split

`10-A`, some period: combo A = days 1–2, combo B = day 3, combo C = days 4–5. `combos_present` size 3 → partition logic runs. Every day's `combos_today` size 1; union = `{1,2,3,4,5}`, no day claimed twice.

- **Violations:** `[]` for this pair — confirms the partition rule imposes no maximum on the number of parts (§3).

---

## 5. Boundary Rules

- **5 distinct combos, one per day (no repeat at all).** Every day 1–5 has its own unique `(teacher_id, subject_id)` combo, no two days sharing one. Per the literal rule stated in Req 12a and SPEC.md §3 ("every day 1–5 covered exactly once, no gap, no overlap" — silent on how *few* distinct combos there must be, only that overlaps and gaps are forbidden), this is **technically a valid partition** — `combos_present` size 5, every day's `combos_today` size 1, union = `{1,2,3,4,5}`. Nothing in the rule as literally written distinguishes this from the 2-part or 3-part cases. This stretches the *spirit* of "split-regular" (every real-world example the user gave describes a small number of coherent parts, never total day-by-day rotation), so it is flagged here as an edge worth a dedicated test (`test_check_split_regular_five_way_split_is_valid`) rather than silently assumed — but the resolution, per the rule's literal text, is: **valid, zero violations.**
- **Mid-build slot, fewer than 5 days filled, only 1 combo present so far** (e.g. `10-A` period 4 has only days 1–2 filled so far, both `(Zulfiqar, P.St)`, and the builder hasn't yet added the TJQ/Haroon part). `combos_present` size 1 → skipped at §2.2 — **zero `check_split_regular` violations**, even though `check_conservation` legitimately reports `VIOLATION_UNASSIGNED_CELL` for days 3, 4, 5 of that same cell. This is the direct consequence of §2.2's detection rule: the partition obligation only attaches once a slot is *observed* to be multi-teacher; a not-yet-split slot mid-build is indistinguishable, from this function's point of view, from an ordinary regular slot that simply isn't finished yet, and `check_conservation`'s hole reporting already fully covers that state (§2.2's own reasoning, mirrored from the FEATURES_BACKLOG scope line "any **multi-teacher** regular slot").

---

## 6. Acceptance Criteria

Quantitative, exact-value assertions (CLAUDE.md §6 style), using the P.St/Zulfiqar + TJQ/Haroon example as the primary golden case:

- [ ] §4.1 (normal all-week slot): `check_split_regular(db)` returns no violation whose `refs` include this pair's `class_section_id`/`period` — the pair is never entered into the per-day loop at all (assert via a synthetic DB containing *only* this one slot: `check_split_regular(db) == []`).
- [ ] §4.2 (golden P.St/Zulfiqar + TJQ/Haroon partition, clean): synthetic DB with exactly these 5 rows for `10-A` period 4 → `check_split_regular(db) == []`.
- [ ] §4.3 (gap on day 3): synthetic DB with days 1–2 = Zulfiqar/P.St, days 4–5 = Haroon/TJQ, day 3 absent → `len(check_split_regular(db)) == 1`; that entry's `kind == VIOLATION_SPLIT_REGULAR_GAP`, `day == 3`, `period == 4`, `refs == [class_section_id]`, `detail` matches the exact format in §2.5.
- [ ] §4.4 (overlap on day 3): synthetic DB with days 1–3 = Zulfiqar/P.St, days 3–5 = Haroon/TJQ (day 3 doubled) → `len(check_split_regular(db)) == 1`; that entry's `kind == VIOLATION_SPLIT_REGULAR_OVERLAP`, `day == 3`, `period == 4`, `refs` == both conflicting `assignment_id`s sorted ascending, `detail` matches the exact format in §2.5.
- [ ] §4.5 (3-way clean split): synthetic DB with 3 combos partitioning days 1–2 / 3 / 4–5 → `check_split_regular(db) == []`.
- [ ] §5 (5-way clean split, one combo per day): synthetic DB with 5 distinct combos, one per day → `check_split_regular(db) == []`.
- [ ] §5 (mid-build, 1 combo present across fewer than 5 days): synthetic DB with only days 1–2 filled, same combo → `check_split_regular(db) == []` (contrast with a parallel assertion that `check_conservation(db)` on the same DB reports 3 holes for days 3–5 of that cell — proving the two functions' independence).
- [ ] Tukra exclusion test: a tukra day-split (`slot_type='tukra'`) spanning fewer than 5 days, or with 2+ distinct combos across the week, produces **zero** violations from `check_split_regular` regardless of its shape.
- [ ] Same-combo-twice-on-one-day test (§3 pathological case): a cell with 2 identical-combo rows on one day, and no other combo anywhere in that `(class_section_id, period)` pair → `check_split_regular(db) == []` for that pair (the double-booking is `check_conservation`'s finding alone).
- [ ] Dual-reporting test (§2.4): the gap scenario (§4.3) and the overlap scenario (§4.4), each run through both `check_conservation` and `check_split_regular` on the same DB, produce **both** kinds for the same cell (`VIOLATION_UNASSIGNED_CELL` + `VIOLATION_SPLIT_REGULAR_GAP` for the gap; `VIOLATION_DOUBLE_BOOKED_CELL` + `VIOLATION_SPLIT_REGULAR_OVERLAP` for the overlap) — confirming the deliberate non-suppression design decision.
- [ ] `check_split_regular` never raises for any of the above inputs — always returns `list[Violation]`, per P1-OVERVIEW.md §2's contract.

Test naming per CLAUDE.md §5/§6 convention: `test_check_split_regular_single_combo_slot_produces_no_violation`, `test_check_split_regular_clean_two_way_partition_is_valid`, `test_check_split_regular_gap_day_reports_violation`, `test_check_split_regular_overlap_day_reports_violation`, `test_check_split_regular_three_way_split_is_valid`, `test_check_split_regular_five_way_split_is_valid`, `test_check_split_regular_mid_build_single_combo_produces_no_violation`, `test_check_split_regular_ignores_tukra_rows`, `test_check_split_regular_same_combo_twice_one_day_is_not_overlap`, `test_check_split_regular_and_check_conservation_both_report_gap_cell`, `test_check_split_regular_and_check_conservation_both_report_overlap_cell`.

---

## 7. Out-of-Scope

- **Single-cell hole/double-booking detection at the generic (not-split-specific) level.** That is `check_conservation`'s job (FEAT-011). The precise boundary, resolved in §2.4: `check_split_regular` only ever evaluates a cell's day *after* that `(class_section_id, period)` pair has already been established as a genuine multi-combo split (§2.2); it never independently scans the full cell grid the way FEAT-011 does, and it never fires for a pair with only 1 distinct combo, however incomplete. When it *does* fire (gap or overlap on a day within an established split), that finding may coincide exactly with a FEAT-011 finding for the same cell — this is expected and both are reported, per §2.4's resolved design decision, not deduped.
- **Tukra day-split handling.** Never this function's concern, at any stage — tukra rows are excluded at the SQL level (§2.6) before any grouping happens. Tukra splits are always legitimate slack-filling (SPEC.md §1 fact 9); an empty or partial tukra is never a violation of any kind (CLAUDE.md §7).
- **Teacher clash detection across different cells.** `check_teacher_clashes` (FEAT-013) groups by the teacher-slot grain `(teacher_id, day, period)` — catching one teacher double-booked across two *different* class-sections at the same time. `check_split_regular` never groups by `teacher_id` alone; it only ever looks within one `(class_section_id, period)` pair's own rows.
- **Who the teachers are, their subjects' suitability, or their `target_periods`.** Whether Zulfiqar or Haroon is the *right* teacher for that slot, or whether either is over/under their weekly target, is `check_teacher_clashes`/`check_period_counts`'s domain (FEAT-013) and `check_class_master_locks`'s domain (FEAT-014) where period 1 is involved. `check_split_regular` treats every combo as an opaque `(teacher_id, subject_id)` pair and never evaluates it against any other rule.

---

## Open Questions

1. **Dual-reporting of gap/overlap alongside `check_conservation`'s hole/double-booking is a deliberate design decision (§2.4), but CLAUDE.md does not explicitly rule on whether validation output should ever be deduplicated across functions.** This spec resolves it in favor of independent reporting (different audience framing, per P1-OVERVIEW.md §2's existing precedent for `check_conservation` vs. `check_teacher_clashes`), but flags that a future UI layer (P5) consuming `run_all_validations`'s aggregate list may want to visually *group* same-cell findings from different `check_*` functions together, even though the validation layer itself does not merge them. That grouping, if wanted, is a P5 presentation concern, not a P1 change.
2. **The 5-way-split boundary case (§5) is technically valid per the literal rule text but has no real-world precedent in the seed data or the user's own examples.** This spec resolves it as valid (nothing in Req 12a caps the part count) but flags it as worth confirming with the user if it is ever actually encountered in production use, since it would be an unusual scheduling pattern rather than a bug.

---

## Cross-References to Authoritative Docs

- **P1-OVERVIEW.md §2:** the `Violation` contract and `VIOLATION_*` kind table — `VIOLATION_SPLIT_REGULAR_GAP` / `VIOLATION_SPLIT_REGULAR_OVERLAP` are already listed there; this spec defines exactly when/how they fire.
- **P1-OVERVIEW.md §3:** derive-don't-hardcode; this function does not need the 570/60/630 totals directly (it operates on which slots exist as split-regular, not on cell coverage), but reuses the shared `DAYS` constant FEAT-011.md §2.1 established.
- **P1-OVERVIEW.md §4:** canonical grain; this spec's §2.1 explains how `check_split_regular` uses a coarsened projection of the cell grain (`class_section_id, period`, day dropped) to first identify candidate slots, then re-introduces `day` per-slot to validate the partition.
- **P1-OVERVIEW.md §7:** dependency reasoning — FEAT-012 depends on FEAT-011 being green not because it calls `check_conservation` in code, but because it reasons about the same cell-space FEAT-011 is the first to establish and prove correct; building partition logic against an unproven conservation model risks encoding the same accounting bug twice (verbatim reasoning applied to this feature specifically).
- **FEAT-011.md §3:** the P.St/Zulfiqar + TJQ/Haroon walkthrough this spec's §1/§4 continue directly from; FEAT-011.md's own words — "a genuinely different question" — are this spec's starting point.
- **FEAT-011.md §2.5:** the `refs` convention precedent (`VIOLATION_UNASSIGNED_CELL` → `[class_section_id]`; `VIOLATION_DOUBLE_BOOKED_CELL` → sorted `assignment_id`s) this spec's §2.5 mirrors exactly.
- **CLAUDE.md law 4.6:** assignment grain (teacher × day × period); this function's per-day partition validation is the concrete enforcement of "day-splits and split-regular slots fall out naturally" for the multi-teacher case.
- **CLAUDE.md §7:** "A split-regular slot covers all 5 days exactly once — no gap, no overlap" — this function's entire reason for existing.
- **MY_REQUIREMENTS.md §F.12a:** the authoritative rule text and the P.St/Zulfiqar + TJQ/Haroon real example this spec's §1/§4 are built from.
- **MY_REQUIREMENTS.md §F.13:** confirms a split-regular slot "still counts as one filled regular slot per day toward the 630" — the reason `check_split_regular` and `check_conservation` must agree on cell-level facts even while reporting from different angles.
- **SPEC.md §1 fact 2b:** split-regular slots as a core domain fact.
- **SPEC.md §1 fact 9:** tukra day-splits, the out-of-scope boundary this spec's §2.1/§3/§7 rely on.
- **SPEC.md §3:** the authoritative one-line description of `check_split_regular`, including the exact "gap = hole... overlap = clash" framing this spec's §2.4 resolves definitively.
- **SPEC.md §5a:** "Split-regular handling" in the builder — the downstream consumer (FEAT-043) this function's violations serve.
- **SPEC.md §8 step 2:** build-order placement alongside `check_conservation`, `check_class_master_locks`, capacity-aware `check_vacancies`.
- **FEATURES_BACKLOG.md FEAT-012 entry:** the authoritative scope line and functional goals this spec elaborates in full.
- **docs/specs/P0_data_foundation.md §2.1 (DDL):** the CHECK constraint guaranteeing regular rows always carry `subject_id`, never `custom_subject`, making `(teacher_id, subject_id)` a complete combo key for this function.
- **docs/specs/P0_data_foundation.md §3.6:** "Split-regular slots (day-partitions)" — the structural documentation this spec's detection/partition algorithm is the executable counterpart of.

---

**End of FEAT-012 Spec**
