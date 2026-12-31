# FEAT-010 — `compress_days` Display Helper

**Phase:** P1 (grouped here per FEATURES_BACKLOG.md, but functionally a rendering primitive, not a check — see P1-OVERVIEW.md §7)
**Feature:** FEAT-010 (`compress_days`)
**Upstream deps:** FEAT-003 (P0 domain models — `Assignment`, `Subject`, `Teacher` dataclasses)
**Downstream gates:** FEAT-020 (`generate_teacher_view` / `generate_class_view`, P2), all P3 export writers (XLSX/CSV/PDF), and FEAT-010's own test suite is exercised directly by nothing else in P1 (see P1-OVERVIEW.md §7 dependency tree — it is a side branch, not part of the conservation chain)

This spec covers only what is specific to `compress_days`. Shared P1 material (the `Violation` contract, the derive-don't-hard-code-630 rule, the cell-grain vs teacher-slot-grain distinction, the pure-function contract, the phase exit criterion, and the CLAUDE.md §7 invariant map) is defined once in `docs/specs/P1-OVERVIEW.md` and cited by section below, not restated.

---

## 1. Goal

`compress_days` turns one cell's worth of per-day `assignments` rows into the single display string every rendering surface in this project uses for that cell. It exists because of a structural fact laid down in P0 and reaffirmed by CLAUDE.md law 4.6: the assignment grain is **(teacher × day × period)** — one row per weekday, never one row per week (see P1-OVERVIEW.md §4). That means a "cell" (one class-section, one period) is naturally *up to five rows*, not one, and every place that shows a timetable to a human needs to collapse those rows back into the compact day-split notation the school already uses on paper (MY_REQUIREMENTS.md §D.9, §F.12a; SPEC.md §1 fact 9).

Why this matters beyond P1:

- **It is the single shared rendering primitive (CLAUDE.md law 4.1 / law 5c).** Teacher-view and class-view are *rendered*, never separately stored, and per law 4.1 "no feature may create a second copy of schedule state." If `generate_teacher_view` and `generate_class_view` (FEAT-020, P2) each invented their own day-compression logic, they could drift and disagree on the same underlying data — exactly the failure law 4.1 forbids. `compress_days` is what makes "cannot disagree" true in practice for the *display* layer, the same way `check_conservation` makes it true for the *data* layer (P1-OVERVIEW.md §1).
- **It feeds P2 and P3 directly, not just P1's own tests.** SPEC.md §4: "Used by both views and all four exports." P1-OVERVIEW.md §7 confirms `compress_days` "feeds P2 view generators and P3 exports directly — not P1's own aggregator." Nothing downstream may reimplement day-compression; they call this function.
- **It is the first thing P2/P3 can build against.** Per P1-OVERVIEW.md §7, FEAT-010 has no dependency on `check_conservation` or any other P1 check — only on FEAT-003's dataclasses. It is sequenced early in the build order (SPEC.md §8 step 1: "`compress_days` helper (short-form aware) + tests") precisely so P2/P3 work can start without waiting for the rest of P1 to go green.
- **It is short-form aware by law.** CLAUDE.md law 5 ("Short-form aware (regular `short_form`, tukra `custom_short`)" — FEATURES_BACKLOG.md FEAT-010 entry) and Req 10 (MY_REQUIREMENTS.md §D.10): every subject, regular or tukra, must display in its short form because "a short form takes less space in the timetable on paper." `compress_days` is where that rule is actually applied at render time.

Per P1-OVERVIEW.md §5, this function's pure-function contract is stated there: no Flet imports, no DB writes. `compress_days` goes one step further than the `check_*` functions — see §2 below on why it takes no `db` argument at all.

---

## 2. Functional Requirements

### 2.1 The label-resolution question, resolved

P1-OVERVIEW.md §5 states the signature as:

```python
def compress_days(assignments_for_cell: list[Assignment]) -> str:
```

This is the *conceptual* signature carried at the phase-overview level. This spec pins down the concrete shape, because the literal P0 `Assignment` dataclass (`timetable/models.py`, FEAT-003) cannot supply what rendering needs:

- `Assignment` carries `subject_id: Optional[int]`, `custom_subject: Optional[str]`, `custom_short: Optional[str]`, and `teacher_id: int` — but **not** the subject's `short_form` or the teacher's `short_name`. Getting those requires a join to `subjects` and `teachers`.
- P0's own design note is explicit that this join does not belong on the model or in `compress_days`: *"P0 Assignment stays pure (no join helpers); join logic belongs in the view layer"* (`docs/specs/P0_data_foundation.md` §2.3, `Assignment.class_section_id` comment). P0_data_foundation.md §8.3 reinforces this: "Not in P0: Joining Assignment rows to ClassSection for display names. P2 views.py does this join."
- `compress_days` is pure per P1-OVERVIEW.md §5 (no Flet, no writes) and, unlike the `check_*` functions, is documented there as taking **"plain data,"** not `db: sqlite3.Connection` — it has no database handle at all, so it *cannot* perform a live join even if it wanted to.

**Resolution:** `compress_days` does not accept raw `Assignment` rows. It accepts a list of **already-resolved, per-day cell rows** — a small dataclass the caller (the view/query layer, P2) builds *before* calling `compress_days`, by joining each `Assignment` to `subjects`/`teachers` exactly once. This mirrors the existing P0 convention for `class_sections` joins (P0_data_foundation.md §2.3, §8.3) and extends it to the two other joins this function needs.

```python
# timetable/views.py — lives alongside compress_days itself (not models.py;
# P0's dataclasses stay join-free per P0_data_foundation.md §2.3).
@dataclass
class ResolvedDayCell:
    """One day's worth of one cell, pre-resolved for display. Built by the
    caller (P2 query/view layer) via a single join per Assignment row —
    compress_days itself performs zero DB access and zero joins."""
    day: int            # 1-5 (Assignment.day, passed through verbatim)
    teacher_id: int      # Assignment.teacher_id — canonical identity, used
                         # for GROUPING (never for display text directly)
    teacher_short: str   # resolved teachers.short_name for teacher_id
                         # (already short-form; e.g. "Bilal", "Irfan", "Zulfiqar")
    label: str           # resolved display label for the subject/tukra:
                         #   - regular (slot_type='regular'): subjects.short_form
                         #     via Assignment.subject_id
                         #   - tukra re-teach (slot_type='tukra', subject_id set):
                         #     subjects.short_form via Assignment.subject_id
                         #   - tukra custom (slot_type='tukra', custom_subject set):
                         #     Assignment.custom_short
                         # (SPEC.md §4: "Label source: regular subject's short_form;
                         # for tukry, the re-taught subject's short_form if subject_id
                         # is set, else the custom_short.")

def compress_days(assignments_for_cell: list[ResolvedDayCell]) -> str:
    ...
```

This keeps `compress_days` a pure formatting function over plain data (still satisfying P1-OVERVIEW.md §5's "or, for `compress_days`, plain data" carve-out) while making label resolution unambiguous: **it happens once, in the caller, never inside `compress_days`.** Building `ResolvedDayCell` rows from raw `Assignment`s is P2's/the test-fixture's job — see §7 (Out-of-scope).

### 2.2 Precondition (caller-guaranteed, not verified)

All elements of `assignments_for_cell` belong to **the same cell**: same `class_section_id` and same `period` (both are, deliberately, *not* fields on `ResolvedDayCell` — see §5). `compress_days` has no way to check this and does not try; see §5 for what happens if the precondition is violated.

### 2.3 Definitions

- **Full-week:** the input contains rows for all five weekdays (`day` values `{1,2,3,4,5}`, per SPEC.md §2 CHECK `day BETWEEN 1 AND 5`, Monday=1 per P0_data_foundation.md §2.3 `Assignment.day` comment) that all share **one** `(teacher_id, label)` combination. Render with **no day suffix**: `"{label}/{teacher_short}"`.
- **Partial days:** fewer than all 5 weekdays present for a single `(teacher_id, label)` group (e.g. only days 1,2 — a partially-filled tukra, or a regular slot mid-build). Render with a day suffix: `"{label}/{teacher_short}({d1,d2,...})"`, days ascending, no space before the parenthesis, no spaces between the day digits.
- **Multi-part cell:** the input contains **more than one distinct** `(teacher_id, label)` combination across its days. This covers both:
  - a **tukra split** — one teacher, two different subjects on different day-groups (`"Urdu/Irfan(1,2), PT/Irfan(3,4,5)"`, MY_REQUIREMENTS.md §D.9);
  - a **split-regular** slot — two different teachers/subjects partitioning the week (`"P.St/Zulfiqar(1,2,3), TJQ/Haroon(4,5)"`, MY_REQUIREMENTS.md §F.12a, SPEC.md §3 `check_split_regular`).

  Each part is rendered with its own day suffix (even if, in principle, one part alone covered all 5 days — that can't happen if there's a second part present, since days are disjoint in a well-formed cell; see §3 for the malformed case).

### 2.4 The exact format string, resolved

FEATURES_BACKLOG.md's FEAT-010 entry describes the shape abstractly ("`Subject Class(1,2)`" pattern) and SPEC.md §4 states it as `` `Subject Class` or `Subject Class(1,2,3)` ``. Both are **loose paraphrases**, not literal format strings — this is evidenced by the fact that SPEC.md §4 immediately follows with the literal, direct-quoted example `` `Urdu/Irfan(1,2), PT/Irfan(3,4,5)` `` in the same paragraph, which does not match "Subject Class" syntactically (no space-separated "Class" token; a slash, not a space, joins subject and teacher; no space before the day-parenthesis). MY_REQUIREMENTS.md §D.9 and §F.12a independently quote the same slash-joined format from real timetable data (`"P.St / Zulfiqar (1,2,3)"` in prose, `` `P.St/Zulfiqar(1,2,3), TJQ/Haroon(4,5)` `` in SPEC.md's own literal restatement).

**This spec adopts the directly-quoted format as authoritative**, since it is transcribed from the real school timetable rather than paraphrased:

```
"{label}/{teacher_short}"                       # full week
"{label}/{teacher_short}({d1},{d2},...)"        # partial days, one group
"{label1}/{teacher_short1}({days1}), {label2}/{teacher_short2}({days2})"   # multi-part
```

Exact character rules:
- `/` joins label and teacher short name, **no spaces** around it.
- The day-parenthesis has **no space** before `(`.
- Day numbers inside the parenthesis are joined by `,` with **no spaces** (`"1,2,3"`, not `"1, 2, 3"`).
- Multiple parts of a multi-part cell are joined by `", "` (comma **+ one space**) — matching the literal quoted examples exactly.
- "Subject Class" in FEATURES_BACKLOG.md's abbreviated description is read as shorthand for "subject-label token, teacher-label token" — not a literal space-joined "Class" (i.e. grade/section) token. Nothing in this cell-level function ever renders a class-section name; that belongs to the grid layout in P2 (row/column headers), not the cell text itself.

### 2.5 Algorithm outline

1. If `assignments_for_cell` is empty, return `""` (see §3).
2. Group the rows by key `(teacher_id, label)`.
3. Within each group, collect `day` values into a `set` (naturally absorbs exact duplicate rows — see §5) and sort ascending.
4. If there is exactly **one** group and its day-set equals `{1,2,3,4,5}`: return `f"{label}/{teacher_short}"` (full-week, no suffix).
5. Otherwise, for each group render `f"{label}/{teacher_short}({','.join(str(d) for d in sorted(days))})"`.
6. Order the rendered groups by the **smallest day in each group, ascending** (i.e. by first appearance across the week) — this is the tie-break called for by FEATURES_BACKLOG.md's ordering requirement and matches both quoted examples (the earlier-day part always appears first).
7. Join the rendered groups with `", "` and return the resulting string.

### 2.6 Return type

A single `str`, always — never `None`, never raises for any well-formed-per-§2.2 input (see §5 for malformed input handling).

---

## 3. Edge Cases & Domain Rules

- **Empty input (`[]`):** a fully unfilled/open cell. `compress_days([])` returns `""` (empty string). Rendering an open cell as `"—"`, `"Open"`, or similar is a **P2/P5 display concern**, not this function's — the caller decides how to turn `""` into whatever the grid shows for an open slot. This keeps `compress_days` a pure formatter with no opinion about UI copy.
- **Fewer than 5 days total, no clean partition (e.g. only 3 of 5 days filled, days 4-5 genuinely empty):** this is a **valid transient state** during timetable construction (P0_data_foundation.md §3.7: "A fresh database has zero assignments... all validations must handle this gracefully"). `compress_days` renders exactly what it's given — e.g. one group, days `{1,2,3}` → `"{label}/{teacher_short}(1,2,3)"` — with **no awareness** that days 4-5 are missing elsewhere in the real cell. Detecting a gap (or an overlap) in a split-regular partition is `check_split_regular`'s job (FEAT-012; P1-OVERVIEW.md §8: "A split-regular slot covers all 5 days exactly once, no gap, no overlap"). `compress_days` is a pure renderer, never a validator: it must not raise or "notice" a gap.
- **Tukra with `custom_subject`/`custom_short` vs. tukra re-teaching a regular subject (`subject_id` set):** both resolve to the correct `label` upstream, in the caller's `ResolvedDayCell` construction (§2.1) — per SPEC.md §4's label-source rule, already encoded in the `ResolvedDayCell.label` field's docstring. `compress_days` itself treats every row's `label` identically regardless of which case produced it; it has no `slot_type` field to branch on and needs none.
- **Non-contiguous / interleaved day-ranges across groups (e.g. group A has days {1,3}, group B has days {2,4,5}):** unlikely in real data (MY_REQUIREMENTS.md's quoted examples are always contiguous day-blocks per group), but not assumed. The tie-break is **first day of appearance, ascending** (§2.5 step 6) — group A (min day 1) renders before group B (min day 2) regardless of internal contiguity. `compress_days` does not require or check that a single group's days are contiguous.

---

## 4. User Scenarios

All four scenarios use `ResolvedDayCell(day, teacher_id, teacher_short, label)` per §2.1. `teacher_id` values are illustrative placeholders (canonical IDs, opaque per P0_data_foundation.md §3.2b).

### 4.1 Full week, single teacher/subject → no suffix

```python
compress_days([
    ResolvedDayCell(day=1, teacher_id=5, teacher_short="Bilal", label="Comp"),
    ResolvedDayCell(day=2, teacher_id=5, teacher_short="Bilal", label="Comp"),
    ResolvedDayCell(day=3, teacher_id=5, teacher_short="Bilal", label="Comp"),
    ResolvedDayCell(day=4, teacher_id=5, teacher_short="Bilal", label="Comp"),
    ResolvedDayCell(day=5, teacher_id=5, teacher_short="Bilal", label="Comp"),
]) == "Comp/Bilal"
```

### 4.2 Partial days (2 of 5) → single group with day suffix

```python
compress_days([
    ResolvedDayCell(day=1, teacher_id=5, teacher_short="Bilal", label="Comp"),
    ResolvedDayCell(day=2, teacher_id=5, teacher_short="Bilal", label="Comp"),
]) == "Comp/Bilal(1,2)"
```

(FEATURES_BACKLOG.md's abbreviated "`Subject Class(1,2)`" pattern is realized here as `"Comp/Bilal(1,2)"` — subject-label/teacher-short-name, per §2.4's resolution of the format-string ambiguity.)

### 4.3 Multi-part tukra cell — reproduces MY_REQUIREMENTS.md §D.9 exactly

```python
compress_days([
    ResolvedDayCell(day=1, teacher_id=12, teacher_short="Irfan", label="Urdu"),
    ResolvedDayCell(day=2, teacher_id=12, teacher_short="Irfan", label="Urdu"),
    ResolvedDayCell(day=3, teacher_id=12, teacher_short="Irfan", label="PT"),
    ResolvedDayCell(day=4, teacher_id=12, teacher_short="Irfan", label="PT"),
    ResolvedDayCell(day=5, teacher_id=12, teacher_short="Irfan", label="PT"),
]) == "Urdu/Irfan(1,2), PT/Irfan(3,4,5)"
```

### 4.4 Split-regular cell — reproduces MY_REQUIREMENTS.md §F.12a exactly

```python
compress_days([
    ResolvedDayCell(day=1, teacher_id=8,  teacher_short="Zulfiqar", label="P.St"),
    ResolvedDayCell(day=2, teacher_id=8,  teacher_short="Zulfiqar", label="P.St"),
    ResolvedDayCell(day=3, teacher_id=8,  teacher_short="Zulfiqar", label="P.St"),
    ResolvedDayCell(day=4, teacher_id=19, teacher_short="Haroon",   label="TJQ"),
    ResolvedDayCell(day=5, teacher_id=19, teacher_short="Haroon",   label="TJQ"),
]) == "P.St/Zulfiqar(1,2,3), TJQ/Haroon(4,5)"
```

---

## 5. Boundary Rules

- **Duplicate row for the same day within the same `(teacher_id, label)` group** (e.g. two identical rows both `day=1, teacher_id=5, label="Comp"`): per §2.5 step 3, days are collected into a `set`, so exact duplicates are silently absorbed — the output is identical to the same input with the duplicate removed. This is a deliberate no-op, not an error: `compress_days` cannot tell whether such a duplicate is a genuine caller bug (e.g. accidentally passing the same `Assignment` twice) or an artifact of how the caller assembled the list, and — per the domain law that a *timetable* problem is data, not an exception (CLAUDE.md law 4.7, P1-OVERVIEW.md §2) — silently normalizing is safer than raising for what may not even be a real problem. **True same-day double-booking** (two *different* teacher/label groups both claiming day 1) is a `check_conservation`/`check_split_regular` concern (FEAT-011/FEAT-012), not this function's; `compress_days` renders both groups' `(1,...)` suffixes as given, without attempting to reconcile the overlap (§3).
- **Rows for multiple class-sections or multiple periods passed in error:** this is a **caller precondition**, stated in §2.2, that `compress_days` cannot verify. `ResolvedDayCell` deliberately carries no `class_section_id` or `period` field (§2.1) — adding them would imply `compress_days` should check homogeneity, which would require it to reject or filter rows, i.e. behave like a validator. It does not. If a caller violates this precondition, `compress_days` groups by `(teacher_id, label)` exactly as documented and produces a **well-formed but meaningless** string (e.g. mixing two unrelated cells' teachers into one rendered line) — this is a caller bug to be caught by code review / caller-side tests, not a runtime exception from `compress_days`.
- **`compress_days` never raises for any input shape described in §2–§4.** It has no exception paths in its documented contract. This is a stronger guarantee than the `check_*` functions' "never raises for a *timetable* problem" (P1-OVERVIEW.md §2), because `compress_days` isn't a `Violation`-producing function at all — there is no list to return violations into, so there is no mechanism for it to communicate "this input looked wrong" except by rendering something a human reader can spot as odd (e.g. an unexpected repeated day across groups).

---

## 6. Acceptance Criteria

All of the following are exact-string assertions (CLAUDE.md §6: "each needs tests for the clean case AND each failure mode"; the golden-invariant spirit of §6 applies equally here as exact-output-string testing):

- [ ] `compress_days([])` == `""`
- [ ] Full-week single teacher/subject (§4.1) == `"Comp/Bilal"` — no day suffix.
- [ ] Partial 2-of-5 days, single group (§4.2) == `"Comp/Bilal(1,2)"`.
- [ ] Multi-part tukra split (§4.3) == `"Urdu/Irfan(1,2), PT/Irfan(3,4,5)"` — exact reproduction of MY_REQUIREMENTS.md §D.9's quoted example.
- [ ] Split-regular (§4.4) == `"P.St/Zulfiqar(1,2,3), TJQ/Haroon(4,5)"` — exact reproduction of MY_REQUIREMENTS.md §F.12a's quoted example.
- [ ] A single-day cell (e.g. only day=3 present) renders `"{label}/{teacher_short}(3)"` — one digit in parens, no trailing/leading comma.
- [ ] Group ordering follows first-day-of-appearance ascending (§2.5 step 6), verified with a non-contiguous fixture (e.g. group A days {1,3}, group B days {2,4,5} → group A renders first).
- [ ] Duplicate identical rows for one day within one group produce the same output as without the duplicate (§5).
- [ ] Return type is always `str` (never `None`) across every case above.
- [ ] `compress_days` performs zero DB access — verified by construction (it takes `list[ResolvedDayCell]`, plain data, no `db` parameter at all) rather than by a runtime test.

Test naming per CLAUDE.md §5/§6 convention (`test_<function>_<condition>_<expected>`), e.g.:
`test_compress_days_full_week_omits_suffix`, `test_compress_days_partial_days_appends_suffix`, `test_compress_days_tukra_split_matches_quoted_example`, `test_compress_days_split_regular_matches_quoted_example`, `test_compress_days_empty_input_returns_empty_string`, `test_compress_days_duplicate_day_row_deduped`.

---

## 7. Out-of-Scope

- **Validating that days form a complete/non-overlapping partition.** That is `check_split_regular`'s job (FEAT-012; P1-OVERVIEW.md §8). `compress_days` renders whatever it is given, gap or overlap included (§3).
- **Resolving `subject_id`/`custom_subject`/`teacher_id` to display labels via a DB query.** That join happens once, in the caller (P2 view/query layer, or a test fixture builder for this spec's own tests), producing `ResolvedDayCell` rows (§2.1) *before* `compress_days` is invoked. `compress_days` itself has no `db` parameter and performs zero joins.
- **Building the full teacher-view/class-view grids** (row/column layout, per-day and weekly totals, header rendering). That is FEAT-020 (P2) — `generate_teacher_view`/`generate_class_view` call `compress_days` once per cell but own everything about grid structure themselves.
- **Rendering `combined_AB`/`elective_block` cells as a single "combined cell"** (e.g. "Comp/Bilal, Bio/Sadia" per SPEC.md §3.4). That composition (which teacher/subject pairs belong to the same displayed cell across two class-sections) is `generate_class_view`'s job (P2, SPEC.md §4: "elective slots as combined cells"), not `compress_days`'s. `compress_days` only ever handles the day-compression notation for **one already-resolved cell's rows**; if P2 decides an elective block's two sections render as one combined cell, it is P2's responsibility to hand `compress_days` the correct, already-scoped row set for whatever it decides one "cell" means in that context.
- **Deciding what an empty string (`""`) displays as in the UI/exports** (dash, "Open", blank). Caller's call (§3).

---

## Open Questions

1. **Where does `ResolvedDayCell` live, and is it shared with FEAT-020's implementation, or does each caller define its own equivalent shape?** This spec places it in `timetable/views.py` next to `compress_days` (matching P1-OVERVIEW.md §5's placement of `compress_days` itself), but P2 (FEAT-020) may find it needs additional fields for grid rendering that don't belong on this minimal shape. Whoever implements FEAT-020 first should confirm whether `ResolvedDayCell` is reused as-is or wrapped.
2. **What should the caller resolve `teacher_short` to for a sentinel-owned (`teacher_id=0`, "Unassigned") row?** P0_data_foundation.md §2.1 states the sentinel's `short_name='—'` "is never displayed in any timetable." An orphaned assignment (subject still set, teacher re-pointed to sentinel per CLAUDE.md §7) is a *filled* cell from `check_conservation`'s point of view, not an open slot — so it's unclear whether the caller should pass such rows into `compress_days` at all, and if so, with what `teacher_short` (a literal "Unassigned" string? omit the teacher segment entirely, rendering just the label?). Not resolvable from SPEC.md/MY_REQUIREMENTS.md as given; likely a P2 (FEAT-020) or P5 (UI) rendering-convention decision, flagged here since it touches this function's input construction.
3. **Should `compress_days`'s exact quoted-format decision (§2.4) be back-ported into SPEC.md §4's own wording**, which currently states the looser `` `Subject Class` `` paraphrase alongside the literal example? Not this spec's call to make (SPEC.md is the authoritative build spec per CLAUDE.md's preamble), but the inconsistency is flagged here for whoever next edits SPEC.md.

---

## Cross-References to Authoritative Docs

- **P1-OVERVIEW.md §2:** Violation contract (not applicable here — `compress_days` returns `str`, not `list[Violation]`; contrast noted in §5/§6 above).
- **P1-OVERVIEW.md §5:** the phase-wide function-signature contract; this spec's §2.1 is the concrete resolution of that entry's `compress_days` line.
- **P1-OVERVIEW.md §7:** FEAT-010's place in the P1 dependency tree — functionally independent, feeds P2/P3 directly.
- **P1-OVERVIEW.md §8:** which invariant each check protects; `check_split_regular` (not `compress_days`) protects the no-gap/no-overlap invariant referenced in §3 above.
- **CLAUDE.md law 4.1:** single source of truth; teacher-view/class-view can never disagree — the core reason this function is shared rather than duplicated per view.
- **CLAUDE.md law 4.2:** pure core, thin UI — no Flet imports in `views.py`.
- **CLAUDE.md law 4.4:** canonical IDs, never free text — reflected in grouping by `teacher_id` (§2.1) rather than by display string.
- **CLAUDE.md law 4.6:** assignment grain is (teacher × day × period) — the structural reason a "cell" is up to 5 rows needing compression.
- **CLAUDE.md law 4.7:** errors are values, not surprises — contrasted in §5 with `compress_days`'s stronger "never raises at all" contract.
- **MY_REQUIREMENTS.md §D.9:** the `(1,2)` day-numbering notation, Monday=1; source of the `"Urdu/Irfan(1,2), PT/Irfan(3,4,5)"` quoted example.
- **MY_REQUIREMENTS.md §D.10:** short forms required for all subjects, regular and tukra; tukra short forms auto-suggested and editable.
- **MY_REQUIREMENTS.md §F.12a:** split-regular slots; source of the `"P.St/Zulfiqar(1,2,3), TJQ/Haroon(4,5)"` quoted example.
- **SPEC.md §1 facts 2, 2b, 9, 10:** per-day grain, tukra day-splits, short-form requirement.
- **SPEC.md §4:** `compress_days`'s original one-paragraph description, views that consume it, and the format-string ambiguity resolved in §2.4 above.
- **SPEC.md §10:** traceability row 9 (day-notation), row 10 (short forms) map to this function.
- **FEATURES_BACKLOG.md §P1, FEAT-010 entry:** the authoritative scope line and functional goals this spec elaborates.
- **docs/specs/P0_data_foundation.md §2.3:** `Assignment` dataclass definition and the "join logic belongs in the view layer" note that drives §2.1's resolution; §3.1 (short-form/custom-label rules); §3.2b (opaque IDs).

---

**End of FEAT-010 Spec**
