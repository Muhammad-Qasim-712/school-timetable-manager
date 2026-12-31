# FEAT-020 — `generate_teacher_view` / `generate_class_view` (Teacher-wise & Class-wise View Generators)

**Phase:** P2 (Views — the only feature in this phase, FEATURES_BACKLOG.md)
**Feature:** FEAT-020 (`generate_teacher_view`, `generate_class_view`)
**Upstream deps:** FEAT-010 (`compress_days` / `ResolvedDayCell`, P1) — the shared rendering primitive this spec builds on top of, never duplicates (CLAUDE.md law 4.1).
**Downstream gates:** FEAT-030 (P3 export shape functions consume both generators' output directly), FEAT-050 (P5 grid view + teacher/class toggle renders both directly, SPEC.md §7).

This spec covers only what is specific to `generate_teacher_view`/`generate_class_view`. Shared conventions — the pure-function contract (no Flet imports, no writes, CLAUDE.md law 4.2/4.3), canonical-id-not-free-text (law 4.4), and the single-source-of-truth law (law 4.1, law 5c) — are established once in CLAUDE.md §4 and cited by section below, not restated. There is no `P2-OVERVIEW.md`: FEAT-020 is P2's only feature (FEATURES_BACKLOG.md's phase table), so this spec carries both the phase-overview and per-feature role FEAT-010.md/FEAT-016.md split across `P1-OVERVIEW.md` and their own files.

---

## 1. Goal

Req A (MY_REQUIREMENTS.md, "we cannot maintain consistency between both" teacher-wise and class-wise sheets) is the entire reason this project exists (SPEC.md §0: *"Replace the current two-spreadsheet workflow... with ONE source of truth from which every view and every export is generated. Inconsistency must be structurally impossible."*). P1 proved the *data* is internally consistent (`run_all_validations`, FEAT-016). FEAT-020 is where that proof becomes something a human can actually read: two grids, rendered from the identical `assignments`/`class_sections`/`teachers`/`subjects`/`elective_blocks` tables, that **cannot disagree because neither one is a separate copy of anything** (CLAUDE.md law 5c: *"Teacher-wise and class-wise are two renders of the same `assignments` table, regenerated on every change. They can never drift out of sync... No edit updates one view without the other."*).

**Why this sits directly on `compress_days`, not beside it.** FEAT-010.md §1 states its own reason for existing: *"If `generate_teacher_view` and `generate_class_view` each invented their own day-compression logic, they could drift and disagree on the same underlying data — exactly the failure law 4.1 forbids."* This spec is the point where that promise is either honored or broken. Per FEAT-010.md §2.1, `compress_days` takes no `db` handle and performs zero joins — **all** resolution of raw `Assignment` rows into displayable text is this spec's job. Getting that join right, once, correctly, is most of FEAT-020's actual work; the grid layout around it is comparatively mechanical.

**Two open questions this spec inherits and must resolve, not merely acknowledge:**
1. FEAT-010.md's own Open Question 1: *"Where does `ResolvedDayCell` live, and is it shared with FEAT-020's implementation, or does each caller define its own equivalent shape?... Whoever implements FEAT-020 first should confirm."* — resolved in §2.2 below.
2. FEAT-010.md's own Open Question 2: *"What should the caller resolve `teacher_short` to for a sentinel-owned (`teacher_id=0`, 'Unassigned') row?"* — resolved in §2.5 below.

---

## 2. Functional Requirements

```python
def generate_teacher_view(db: sqlite3.Connection) -> list[TeacherViewRow]:
    """One row per non-sentinel teacher who is either active or still has at
    least one assignments row (§2.6); cols = periods 1-7; cells are
    compress_days output grouped by class-section (not by teacher — the
    teacher is already the row); includes per-day and weekly totals. See
    FEAT-020.md."""

def generate_class_view(db: sqlite3.Connection) -> list[ClassViewRow]:
    """One row per class-section (all 18, grade-then-section order); cols =
    periods 1-7; cells are compress_days output grouped by teacher, with
    elective-block slots rendered as a combined two-teacher cell identical
    on both of the block's sections. See FEAT-020.md."""
```

Both pure, read-only, no Flet imports, no writes — CLAUDE.md law 4.2/4.3. Neither function commits anything or has a preview/apply split (law 4.3 doesn't apply — there is nothing to mutate here); they are read-only projections of whatever is currently in `assignments`.

### 2.1 Return shape — two small dataclasses, not a raw dict-of-dicts

Neither SPEC.md §4 nor FEATURES_BACKLOG's FEAT-020 entry names a concrete return type — both describe the shape only in prose ("rows = teachers, cols = periods... includes per-day and weekly totals" / "rows = class-sections... cells `Subject / ShortName`"). This spec resolves it concretely, following FEAT-010.md §2.1's own precedent of defining a small, purpose-built dataclass rather than passing raw tuples or a bare dict around:

```python
# timetable/views.py — alongside compress_days/ResolvedDayCell

@dataclass
class TeacherViewRow:
    teacher_id: int
    full_name: str
    designation: Optional[str]
    cells: dict[int, str]        # period (1-7) -> compress_days output, "" if open
    daily_totals: dict[int, int] # day (1-5) -> count of assigned rows that day
    weekly_total: int            # count of assigned rows, all days/periods

@dataclass
class ClassViewRow:
    class_section_id: int
    name: str                    # class_sections.name, e.g. "10-A"
    cells: dict[int, str]        # period (1-7) -> display string, "" if open. Pure
                                  # compress_days output for an ordinary cell; for a
                                  # cell touched by an elective block, a merge of
                                  # compress_days's own output (the non-block days)
                                  # with the elective fragment(s) computed directly
                                  # by this spec, per §2.7's join rule — never pure
                                  # compress_days output alone in that case.
```

`generate_teacher_view(db) -> list[TeacherViewRow]`, `generate_class_view(db) -> list[ClassViewRow]` — a flat list, one element per row, in the row order §2.4/§2.6 define. No wrapping object, no second return channel, no headline string bundled in — mirrors FEAT-011.md §2.6's and FEAT-016.md §2.4's identical resolution for `check_conservation`/`run_all_validations`: presentation belongs to the caller (P3's shape functions, P5's grid), not to this pure data-shaping layer. `cells` is a `dict[int, str]` keyed by period, not a `list[str]`, so callers never have to remember whether period 1 lives at index 0 or 1 (SPEC.md's own period numbering is 1–7, never 0-based).

### 2.2 `ResolvedDayCell` is reused as-is, both directions — resolving FEAT-010.md Open Question 1

**The literal grouping problem.** `compress_days` groups its input by `(teacher_id, label)` and renders each group as `f"{label}/{teacher_short}"` (FEAT-010.md §2.5 step 2, §2.4). That grouping key is exactly right for `generate_class_view`: a class-view cell is already scoped to one class-section, so grouping the week's rows for that `(class_section_id, period)` by which *teacher* covers which days is precisely the day-split notation SPEC.md §4 wants (`"Urdu/Irfan(1,2), PT/Irfan(3,4,5)"`).

It is **not** right, unmodified, for `generate_teacher_view`. A teacher-view cell is scoped to one *teacher*, already the row — a teacher's period-column cell can, across the week, involve **different class-sections on different days** (e.g. a teacher covering 6-A Mon–Wed and 7-B Thu–Fri at the same period). What needs to vary inside the cell is *which class*, not *which teacher* (the teacher is fixed, it's the row). Grouping by `teacher_id` here would collapse every day into one group regardless of which class-section it belongs to — silently merging two unrelated classes' subjects onto one line, which is wrong.

**Resolved: reuse `ResolvedDayCell` unmodified, both directions, by treating its `teacher_id`/`teacher_short` fields as a generic "grouping key" pair rather than literally-teacher fields.** `compress_days` (FEAT-010.md §2.1) never inspects what `teacher_id`/`teacher_short` *mean* — it only groups by the first and renders the second as-is. Nothing in its contract requires the grouping key to be a real teacher:

| View | `ResolvedDayCell.teacher_id` holds | `ResolvedDayCell.teacher_short` holds | `ResolvedDayCell.label` holds |
|---|---|---|---|
| `generate_class_view` (cell scoped to one class-section) | `Assignment.teacher_id` (a real teacher, as FEAT-010.md intends) | `teachers.short_name` for that id | resolved subject/tukra short label (§2.3) |
| `generate_teacher_view` (cell scoped to one teacher, already the row) | `Assignment.class_section_id` (repurposed as the grouping key) | `class_sections.name` for that id, e.g. `"9-A"` | resolved subject/tukra short label (§2.3) |

This is not a new dataclass and not a fork of `compress_days` — it is the same function, the same shape, fed a different resolved column depending on which axis is *already fixed* by the row. `compress_days`'s own contract explicitly allows this: FEAT-010.md §5 states a caller-precondition violation ("rows for multiple class-sections or multiple periods passed in error... a caller precondition `compress_days` cannot verify") produces "a well-formed but meaningless string" *only if the caller violates §2.2's precondition* (same cell, same period). Here the precondition is honored exactly — every row handed to one `compress_days` call genuinely belongs to the same `(teacher_id, period)` cell for teacher-view, or the same `(class_section_id, period)` cell for class-view — the field is simply carrying a different real-world identity than its name literally suggests. This spec accepts the field-name mismatch as a documented, deliberate reuse rather than adding `ResolvedGroupedDayCell` or a `group_id`/`group_label` rename to `timetable/views.py`, because renaming would touch FEAT-010's own shipped, tested dataclass for a purely cosmetic reason and gain nothing functionally.

**Consequence for `generate_teacher_view`'s output text.** Cells read `"Isl/6-A"` (subject/class, full week) or `"Isl/6-A(1,2,3), Isl/7-B(4,5)"` (a teacher split across two classes at the same period on different days) — the mirror image of class-view's `"Urdu/Irfan(1,2), PT/Irfan(3,4,5)"`. This is the concrete, resolved answer to what "cols = periods I–VII, cells use day-split compression" (SPEC.md §4) means for the teacher-wise grid specifically, where SPEC.md's own prose is silent on which axis (subject or class) fills the label slot once teacher is already the row.

### 2.3 Label resolution — identical rule both directions, restated from FEAT-010.md/SPEC.md §4

`ResolvedDayCell.label` for a given `Assignment` row is resolved exactly per SPEC.md §4 (already the authoritative rule; not reinterpreted here):
- `slot_type='regular'`: `subjects.short_form` via `Assignment.subject_id` (schema CHECK guarantees `subject_id` is set for every regular row, `timetable/db.py` `assignments` CHECK).
- `slot_type='tukra'`, `subject_id` set (re-teach): `subjects.short_form` via `Assignment.subject_id` — identical to the regular case.
- `slot_type='tukra'`, `custom_subject` set: `Assignment.custom_short`.

This one join (`Assignment` → `subjects`, keyed on `subject_id` when present) is shared by both view generators and should be implemented once, not duplicated per generator — e.g. a small private helper `_resolve_label(row, subjects_by_id) -> str` in `timetable/views.py`, called from both `generate_teacher_view` and `generate_class_view`'s own row-building loops. This is the same "resolve once, never inside `compress_days`" principle FEAT-010.md §2.1 already established for the label field generally; this spec just names the concrete shared helper both callers use, so the rule is encoded exactly once in `timetable/` (CLAUDE.md law 4.1's "no feature may create a second copy" applies to *logic*, not only to stored data).

### 2.4 `generate_class_view` row set and order

**Row set:** all 18 `class_sections` rows, unconditionally — every class-section exists in the class-wise grid whether or not any of its cells are filled yet (a fresh, unassigned database still has 18 class-section rows, all cells `""`; §5.1).

**Row order: grade ascending (numeric), then section ascending, `NULL` section first.** `class_sections.id` is explicitly documented as opaque (`P0_data_foundation.md` §3.2b: *"All IDs are opaque; never assume contiguity or sequence"*) — ordering the grid by raw `id` would risk an accidental, meaningless row order if seed data or a future insert doesn't happen to number ids in curricular order. Grade-then-section is how the real paper timetable is organized (MY_REQUIREMENTS.md's own class-wise sheet: "9-A, 9-B" grouped, then "10-A, 10-B") and is derivable purely from `class_sections.grade`/`.section`, both real columns — no hidden dependency on insertion order. Concretely: `ORDER BY CAST(grade AS INTEGER) ASC, (section IS NOT NULL) ASC, section ASC` (grades 1 and 3 have `section IS NULL`, per `P0_data_foundation.md` §2.1's CHECK and FEAT-014.md's `''`-convention discussion for the same single-section case — the `NULL`-first ordering just needs to put the single-section grade's one row before any `section='A'`/`'B'` rows of a different grade would ever collide with it, which they can't since grade is the primary sort key; `NULL`-handling is included here only so the query is well-defined, not because it's load-bearing).

### 2.5 Sentinel (`teacher_id=0`, "Unassigned") — resolving FEAT-010.md Open Question 2

**The orphaned-row case is real and must render, but it never becomes its own teacher-view row.** `P0_data_foundation.md` §5.5 states this as a direct rule, not something FEAT-020 gets to choose: *"Sentinel never appears in builder/UI as a selectable teacher for new assignments (only appears as 'Unassigned' in open-slots list)."* An orphaned `Assignment` (a departed teacher's slot, re-pointed to `teacher_id=0` per CLAUDE.md §7: *"A departing teacher's slots are orphaned to 'Unassigned', never deleted"*) is a **filled** cell from `check_conservation`'s point of view (FEAT-011.md §2.3(b): count-1 cells are clean) — so it still needs to render *somewhere* in the class-wise grid (that class-section's cell is not empty), but it must never surface as a phantom 28th row in the teacher-wise grid, since the sentinel is explicitly not a real, selectable teacher.

**Resolved:**
- `generate_teacher_view` excludes `teacher_id=0` from its row set entirely (§2.6 below) — orphaned slots are visible via P4's `list_open_slots`/open-slots list (FEAT-045, `P0_data_foundation.md` §5.5's own cited mechanism), not via a teacher-view row that would have no periods of its own to summarize. This is a deliberate, one-directional break in the two generators' otherwise-total row-for-row correspondence: §6's cross-view consistency acceptance criterion is scoped to `teacher_id != 0` rows specifically *because* of this exclusion — an orphaned row (§4.4) is expected and correct to appear in `generate_class_view`'s output with no counterpart in `generate_teacher_view`'s, not a completeness bug to chase.
- `generate_class_view`, when a cell's row(s) include a sentinel-owned `Assignment`, resolves that row's `ResolvedDayCell.teacher_short` to the literal string `"Unassigned"` — **not** `teachers.short_name`'s actual stored value for id 0, which is the placeholder `'—'` that `P0_data_foundation.md` §2.1 explicitly says is *"never displayed in any timetable."* This is a small, deliberate exception inside the shared label-resolution helper (§2.3): `teacher_short = "Unassigned" if row.teacher_id == SENTINEL_TEACHER_ID else teachers_by_id[row.teacher_id].short_name`. The subject label (`label`) is resolved normally — an orphaned tukra or regular slot still names *what* subject needs a teacher, only *who* is missing. Concretely, an orphaned regular Islamiat slot renders `"Isl/Unassigned"` in the class-wise grid, immediately legible as "this class still needs an Islamiat teacher" without a separate lookup.

### 2.6 `generate_teacher_view` row set and order

**Row set: `teachers` where `id != 0` (excludes the sentinel, §2.5) AND (`active = 1` OR the teacher still has at least one `assignments` row).** The naive version of this rule — `active = 1` alone — was this spec's first draft, on the reasoning that per `P0_data_foundation.md` §3.8, when a teacher leaves, "every one of their `assignments` rows is re-pointed to the sentinel," so an inactive teacher's row would, by construction, always be entirely empty. **That reasoning does not hold unconditionally, and this spec corrects it here rather than leaving a latent contradiction with §6's own completeness criterion.** FEAT-013.md §C.2/§C.4 states the orphaning-before-deactivation sequencing only as *"the common case (P4's orphaning guarantee held)"* — its own words anticipate, explicitly, that an inactive teacher **can** still carry non-zero `assignments` rows (e.g. `active` flipped to `0` without the accompanying `remove_teacher` orphaning step having fully run, or run at all — a data-integrity anomaly, not a state the schema itself forbids). If `active = 1` alone were the filter, such a teacher's real, non-sentinel-owned rows would still render correctly in `generate_class_view` (a real short name, not "Unassigned" — §2.5's sentinel exception does not apply, this is a real `teacher_id`) while having **zero** representation in `generate_teacher_view` — silently breaking §6's cross-view completeness criterion, and, worse, hiding a genuine data anomaly instead of surfacing it (CLAUDE.md law 4.7: "errors are values, not surprises" — a silently-dropped row is exactly the kind of surprise that law exists to prevent). **Resolved:** the row set additionally includes any teacher with `active = 0` who still has ≥1 `assignments` row, so the completeness guarantee in §6 holds **unconditionally**, not merely "in the common case." Such a row renders normally (whatever `cells`/`weekly_total` its remaining rows produce) — this spec adds no special "flag this as broken" marker to `TeacherViewRow` itself; the anomaly is simply visible because the teacher's real name and remaining load still appear in the grid, which is enough for a human (or `check_period_counts`) to notice something is off. An inactive teacher with **zero** remaining rows (the true common case) is excluded exactly as the original rule intended. If the teacher is later reactivated (FEAT-045 "reactivation"), `active` flips back to `1` and nothing changes about whether they appear — they were already visible if they had rows, and become visible-with-an-empty-row if they didn't; no special-casing needed either way, this function has no notion of "reactivation" as a distinct state, it just reads `active` and row-existence like any other columns.

**Row order: `teachers.id` ascending.** Unlike `class_sections` (§2.4), teacher ids are not flagged as meaningfully-arbitrary anywhere in P0's docs, and MY_REQUIREMENTS.md's appendix states the 27 real teachers were extracted directly off the existing teacher-wise sheet in its own row order (*"27 teachers extracted, with full names... target taken from the 'Total Ps' column of the teacher-wise sheet"*) — i.e. seed insertion order already **is** the real sheet's S.# order (SPEC.md §6 format 1: `S.# | Name+designation | I..VII | Total Ps`). Ordering by `id` ascending reproduces that familiar order with no extra column or lookup needed; a future maintainer wanting a different order (alphabetical, by designation) can revisit this without changing anything else in this spec.

### 2.7 Elective-block cells — combined class-wise, split teacher-wise (FEATURES_BACKLOG's own scope line, resolved concretely)

This is the one case in FEAT-020 that cannot be produced by generically feeding rows into `compress_days` unmodified — FEAT-010.md §7 (Out-of-Scope) says so explicitly: *"Rendering `combined_AB`/`elective_block` cells as a single 'combined cell'... is `generate_class_view`'s job (P2)... it is P2's responsibility to hand `compress_days` the correct, already-scoped row set for whatever it decides one 'cell' means in that context."* This section is that decision.

**The row-level fact this hinges on (FEAT-015.md §2.1, verified, not re-derived here):** an elective block writes **two** `assignments` rows, one at `computer_room_id`'s own cell (`class_section_id = computer_room_id`, `teacher_id = computer_teacher_id`, subject = Computer) and one at `bio_room_id`'s own cell (`class_section_id = bio_room_id`, `teacher_id = bio_teacher_id`, subject = Biology) — at the block's single `(day, period)` (the `elective_blocks` schema stores exactly one `day`/`period` pair per block, not a per-day set; the rest of that period's week is filled by each section's own ordinary subject, unrelated to the block). Each room's own row, in isolation, already names only *its own* teacher/subject — there is no single row anywhere that names both sides at once.

**What "combined class-wise" must therefore mean, concretely.** Read naively, 9-A's own row would render `"Comp/Bilal(3)"` and 9-B's own row `"Bio/Sadia(3)"` — each section showing only what physically happens in its *own* classroom that period. But Req 1's own framing (MY_REQUIREMENTS.md: *"Computer students move into one section['s room] and Biology students move into the second classroom... for both sections"*) means the elective period is not really "9-A does X, 9-B does Y" — it's one shared event for the whole grade, and physically the room hosting "Computer" that period is full of a mix of 9-A **and** 9-B students who chose Computer (same for the Biology room). Showing only "Comp/Bilal" on 9-A's own row would misleadingly imply all of 9-A is doing Computer, when in fact some of 9-A's own students are in the Biology room. **Resolved:** for the block's `(day, period)`, **both** of the block's two class-sections render the identical combined string, built from both of the block's rows together, ordered Computer-side first then Biology-side (matching `elective_blocks`' own column order, `computer_teacher_id` before `bio_teacher_id` — an arbitrary but fixed, deterministic tie-break, not semantically load-bearing):

```
f"{comp_label}/{comp_teacher_short}, {bio_label}/{bio_teacher_short}({day})"
```

e.g. `"Comp/Bilal, Bio/Sadia(3)"` — appearing verbatim in **both** 9-A's and 9-B's period-column cell that day, regardless of which room physically hosted which role for that section. This one string is computed once per block (not once per section) and reused for both rows.

**Why this bypasses `compress_days` for this one fragment rather than forcing it through the existing grouping.** `compress_days`'s per-group template is rigidly `"{label}/{teacher_short}({days})"` — one label, one teacher, one day-parenthesis per group (FEAT-010.md §2.4). A combined two-teacher label doesn't fit that template without abusing it (e.g. stuffing `"Comp/Bilal, Bio/Sadia"` into the `label` field and leaving `teacher_short` empty would render a stray trailing `"/...  /(3)"`, violating FEAT-010.md §2.4's own "no accidental extra slash" character rules). Since a block's day-list is always exactly one day by construction (§ above), there is no day-compression work to delegate to `compress_days` for this fragment in the first place — the day suffix here is trivially `f"({day})"`, not a multi-day computation. This spec therefore computes the elective fragment directly (a few lines: fetch both rows for the block, resolve both labels/teacher-shorts, format per the string above) and **still calls `compress_days`, once, for whatever *other*, ordinary rows occupy that same `(class_section_id, period)` cell on the other four days of the week** (the block's single day is only one of five). The elective fragment and `compress_days`'s own output for the remaining days are then joined exactly per FEAT-010.md §2.5 step 6/7's own multi-part rule — ordered by first day of appearance, joined with `", "` — producing, e.g., for a 9-A whose other four days of that period carry an ordinary subject: `"Islamiat/Farida(1,2,4,5), Comp/Bilal, Bio/Sadia(3)"`.

**Joining an empty side — an explicit rule, not left to be inferred.** Either side of that join can legitimately be empty: the four non-block days might be entirely open slots (not yet filled by the builder), making `compress_days`'s own output `""`; or, in principle, a class-section's *only* row that period could be the block itself (unlikely for a 7-period day but not structurally forbidden). **Resolved: build the final cell as `", ".join(fragment for fragment in [ordinary_fragment, elective_fragment(s)] if fragment)`, ordered by first day of appearance among the non-empty fragments only** — an empty ordinary fragment contributes nothing (no leading `", "`), and, symmetrically, if a block row is ever absent for one side while the room technically belongs to grade 9/10, only the fragments that actually resolved to non-empty text are joined. This is the same "empty groups don't materialize as `''` parts" principle `compress_days` itself already applies internally (FEAT-010.md §2.5 step 1: empty input ⇒ `""`, never a stray part) — this spec extends it to the outer, cross-fragment join it owns (§2.7), so a period with only an elective and nothing else renders bare `"Comp/Bilal, Bio/Sadia(3)"`, never `", Comp/Bilal, Bio/Sadia(3)"` or `"Comp/Bilal, Bio/Sadia(3), "`.

**More than one `elective_blocks` row landing on the same `(class_section_id, period)` in the same week — an unenforced-but-possible schema state, resolved defensively.** MY_REQUIREMENTS.md's appendix describes **"the shared elective slot"** and **"the exact day/period of each shared slot"** in the singular, for both grade 9 and grade 10 — the documented domain intent is exactly one weekly elective occurrence per grade, and every existing spec (FEAT-015.md, FEAT-016.md §2.7) treats "a block" as inherently a single `(day, period)` event. However, `elective_blocks` carries no `UNIQUE(grade)` or `UNIQUE(grade, period)` constraint (`timetable/db.py`'s DDL) — nothing stops a second row for the same grade at a different day but the same period from existing, whether from a data-entry mistake or a future policy change to a twice-weekly elective. **Resolved: the algorithm loops over *every* `elective_blocks` row whose `computer_room_id` or `bio_room_id` equals this class-section and whose `period` matches this column, not just "the" block** — each such row independently produces its own single-day-suffixed combined fragment (per the format above), and if more than one exists, they are simply additional parts in the same day-ordered join described in the previous paragraph (e.g. two same-grade blocks on days 2 and 4 would render `"Comp/Bilal, Bio/Sadia(2), Comp/Bilal, Bio/Sadia(4)"` if their pairings happen to be identical, or two visibly different fragments if not — no attempt is made to detect or merge "same pairing, different day" into one `(2,4)`-style parenthetical, since that is exactly the kind of view-generator-specific day-compression logic §2.8's closing argument already rejects doing outside `compress_days` itself). The common case (exactly one block per grade, per the documented intent) is unaffected — this generalization only changes behavior in the undocumented, schema-permitted-but-domain-unintended multi-block case, and it degrades to "render both, clearly, uncombined" rather than silently dropping one or crashing.

**Teacher-wise: no special-casing needed at all — resolved by the same reuse as §2.2, not a separate mechanism.** From Bilal's own row, his block row is just one more `Assignment` naming his own `class_section_id` (whichever room he's in, say 9-A) and his own subject (Comp) on day 3 — indistinguishable, from `generate_teacher_view`'s point of view, from any other ordinary row he has. It renders `"Comp/9-A(3)"` (or full-week-style if, hypothetically, every day at that period were also his, which never happens for a block since it's single-day by construction) via the exact same §2.2 mechanism as every other cell in his row. Sadia's row, symmetrically, shows `"Bio/9-A(3)"` (or `9-B`, whichever room she's assigned) independently. This is precisely FEATURES_BACKLOG's "split teacher-wise" — it falls out for free, requiring zero elective-aware code path in `generate_teacher_view`, mirroring FEAT-015.md §2.3's own "swapped rooms needs no dedicated detection logic, it falls out of two ordinary per-side checks" precedent for the identical kind of question.

### 2.8 `combined_AB` cells — no special-casing needed either, in both views

A `combined_AB` row-pair (SPEC.md fact 4, e.g. `Comp 10AB`: two rows, same `teacher_id`, same `day`/`period`, different `class_section_id`, both `group_type='combined_AB'`) needs **zero** dedicated code in either generator:

- **Class view:** each section's own row already has its own correct row (10-A's row says Comp/Bilal, 10-B's row says Comp/Bilal, independently) — ordinary per-cell resolution (§2.2's class-view column) already produces the right text for each, with no cross-section combination step, because unlike the elective case (§2.7) neither section's own cell is *missing* information the other section holds — both sides already say the identical, complete thing on their own.
- **Teacher view:** Bilal's single row has two groups under the §2.2 reuse — `(class_section=10-A, label=Comp)` and `(class_section=10-B, label=Comp)` — two distinct groups by `compress_days`'s own grouping key, so even if both cover all five weekdays, `compress_days`'s "single group covering all 5 days ⇒ omit day suffix" rule (FEAT-010.md §2.5 step 4) does **not** apply (that rule requires *exactly one* group) — both groups instead render with an explicit `(1,2,3,4,5)` suffix each: `"Comp/10-A(1,2,3,4,5), Comp/10-B(1,2,3,4,5)"`. This is accepted as-is, not patched around: it is the documented, correct behavior of reusing `compress_days` unmodified (§2.2), it is unambiguous to read, and inventing a special "two full-week groups ⇒ collapse to one plain listing" rule solely for this one case would be exactly the kind of view-generator-specific day-compression logic FEAT-010 exists to prevent duplicating (§1). Flagged as accepted, not revisited, in Open Questions §1.

---

## 3. Edge Cases & Domain Rules

- **A cell with zero rows (open slot):** `compress_days([])` returns `""` (FEAT-010.md §3) — both generators pass that empty string straight through into `cells[period]`. Deciding how an empty string displays in the UI (a dash, "Open", a highlighted color) remains a P5 concern per FEAT-010.md §3's own deferral; this spec does not resolve it, consistent with the pure-data-shaping contract (§1).
- **A teacher with every cell empty but `active=1`:** valid and expected mid-build (a freshly added teacher via `add_teacher`, FEAT-045, before the builder has assigned them anything) — `weekly_total=0`, all seven `cells` entries `""`, all `daily_totals` entries `0`. Not an error; §2.6's row-set rule still includes them (they are active, just not yet scheduled) — this is the correct state to show a builder they still need assigning.
- **An inactive teacher (`active=0`) who still has ≥1 `assignments` row** (the orphaning-not-yet-run anomaly §2.6 explicitly resolves for, not the common case): appears in `generate_teacher_view`'s output with whatever real `cells`/`weekly_total` their remaining rows produce — **not** excluded, per §2.6's corrected rule. This is a deliberately visible anomaly, not a suppressed one: the row's mere presence (a departed-looking teacher still carrying load) is the signal that something upstream (an incomplete `remove_teacher`) needs attention.
- **A class-section with a period entirely unfilled across all 5 days:** `cells[period] == ""`, same as any other open cell — no special handling; `check_conservation`/`check_vacancies` (P1) are what flag this as a problem, not this spec (P2 renders whatever the data says, exactly per FEAT-010.md §3's "pure renderer, never a validator" principle, inherited here one layer up).
- **`daily_totals`/`weekly_total` counting rule matches `check_period_counts` exactly, not a different rule.** FEAT-013.md §C.2 resolves, explicitly, that `combined_AB`/`elective_block` rows "need no special counting logic" — every row counts once toward a teacher's total, regardless of `group_type` or `slot_type` (regular and tukra both count, per FEAT-013.md's own quoted resolution: *"a tukra period is still a period that teacher physically teaches that week"*). `TeacherViewRow.weekly_total`/`.daily_totals` use the identical `COUNT(*) FROM assignments WHERE teacher_id = ?` rule (with a `day = ?` filter for the per-day breakdown) — **not** a different, view-specific counting rule — so that the grid's own displayed "Total Ps" figure can never disagree with what `check_period_counts` reports for the same teacher (law 4.1's "cannot disagree" applies to *any* two derived numbers over the same table, not only to the two grids themselves).
- **No `elective_blocks` rows exist yet (fresh seed, before P5's block editor runs):** `generate_class_view`'s elective-detection step (§2.7) simply finds no `group_type='elective_block'` rows for any cell — every cell resolves via the ordinary §2.2/§2.3 path, exactly as if §2.7 didn't exist. No error, no special fresh-state handling needed.
- **A period cell whose only content is an elective block (the other four days genuinely open):** the ordinary `compress_days` fragment is `""`; per §2.7's join rule, the empty fragment is dropped, and the cell renders the bare elective fragment alone (e.g. `"Comp/Bilal, Bio/Sadia(3)"`), never with a stray leading `", "`.
- **More than one `elective_blocks` row for the same grade landing in the same `(class_section_id, period)` on different days:** an undocumented-intent but schema-permitted state (§2.7) — each block's own row produces its own independent, day-suffixed fragment; the generator does not merge same-pairing fragments across days into one parenthetical, and does not drop any of them.

---

## 4. User Scenarios

### 4.1 Ordinary full-week regular cell, both views

10-A, period 2, Maths, taught by a single teacher (short name "Bilal") all five days.

```python
generate_class_view(db)[<10-A row>].cells[2] == "Maths/Bilal"
generate_teacher_view(db)[<Bilal's row>].cells[2] == "Maths/10-A"
```

Class-view groups by teacher (one group, full week, §2.2 left column) → no day suffix. Teacher-view groups by class-section (one group, full week, §2.2 right column) → no day suffix. Neither generator invented anything `compress_days` didn't already decide (FEAT-010.md §4.1's own full-week example, mirrored on both axes).

### 4.2 Tukra split, class-wise view — reproduces MY_REQUIREMENTS.md §D.9 through the real join

5-B, period 7 (a tukra slot), Irfan teaches Urdu days 1–2 then re-teaches as a custom "PT" label days 3–5.

```python
generate_class_view(db)[<5-B row>].cells[7] == "Urdu/Irfan(1,2), PT/Irfan(3,4,5)"
```

Built by resolving each of the five days' `Assignment` rows to a `ResolvedDayCell` (label = subject `short_form` for days 1–2 via `subject_id`, `custom_short` for days 3–5, §2.3), then a single `compress_days` call — exactly FEAT-010.md §4.3's own worked example, now shown reachable through the real DB join this spec adds.

### 4.3 Elective block, both views — the combined/split contrast worked through concretely

Grade 9's block: Computer = Bilal (room = 9-A), Biology = Sadia (room = 9-B), day 3, period 6. 9-A's and 9-B's other four days at period 6 each carry their own ordinary subject (say, both "Islamiat/Farida" all four other days, for simplicity).

```python
generate_class_view(db)[<9-A row>].cells[6] == "Islamiat/Farida(1,2,4,5), Comp/Bilal, Bio/Sadia(3)"
generate_class_view(db)[<9-B row>].cells[6] == "Islamiat/Farida(1,2,4,5), Comp/Bilal, Bio/Sadia(3)"
generate_teacher_view(db)[<Bilal's row>].cells[6] == "Comp/9-A(3)"          # (plus whatever else fills Bilal's other days at period 6, if anything)
generate_teacher_view(db)[<Sadia's row>].cells[6] == "Bio/9-B(3)"
```

9-A's and 9-B's class-view cells are byte-identical for the shared portion (§2.7) — the combined fragment does not depend on which room physically hosted which role. Bilal's and Sadia's teacher-view cells each show only their own piece — no combination, no elective-awareness needed in `generate_teacher_view` at all (§2.7's teacher-wise resolution).

### 4.4 Orphaned (sentinel-owned) cell, class-wise only

6-B's period 4 Islamiat slot, previously taught by a now-departed teacher, orphaned to the sentinel per CLAUDE.md §7.

```python
generate_class_view(db)[<6-B row>].cells[4] == "Isl/Unassigned"
```

And no row for `teacher_id=0` appears anywhere in `generate_teacher_view(db)`'s returned list at all (§2.5, §2.6) — the orphaned slot is visible only through the class-wise grid and P4's open-slots list, never as a phantom teacher row.

---

## 5. Boundary Rules

### 5.1 Fresh, freshly-seeded, empty-of-assignments DB

`generate_class_view(db)` returns exactly 18 `ClassViewRow`s (one per seeded class-section), each with all seven `cells` entries `""`. `generate_teacher_view(db)` returns exactly 27 `TeacherViewRow`s (27 real teachers, `active=1` by default at seed time per `P0_data_foundation.md`, sentinel excluded per §2.5/§2.6), each with all seven `cells` entries `""`, all `daily_totals` entries `0`, `weekly_total=0`. Neither function raises or behaves specially on an assignments-empty DB — both simply find nothing to group per cell, and `compress_days([])` supplies `""` uniformly (mirrors FEAT-010.md's own "pure formatter, `[]` in ⇒ `""` out" boundary, §3).

### 5.2 Empty `class_sections` / mid-init state (between `init_db()` and `load_seed()`)

`generate_class_view(db)` returns `[]` (no rows to build). `generate_teacher_view(db)` also returns `[]` in this state if called before `load_seed()` has populated `teachers` beyond the sentinel (the sentinel itself is excluded by §2.5/§2.6 regardless). Not an error — a valid, if unusual, transient state, mirroring every P1 function's identical resolution for the same window (FEAT-011.md §5, FEAT-016.md §5.2).

### 5.3 A teacher whose entire row would be blank, and a teacher who shouldn't be excluded despite being inactive

Covered in §3 (Edge Cases) — an inactive teacher with **zero** remaining `assignments` rows is excluded (§2.6, the common, orphaning-completed case); an inactive teacher who still carries ≥1 row is **not** excluded, and appears with those real rows rendered (§2.6's corrected rule, closing the gap against §6's completeness criterion); an active-but-unscheduled teacher appears with an all-`""`/all-zero row, which is the correct, informative "still needs assigning" state, not a bug to suppress.

---

## 6. Acceptance Criteria

Exact-value assertions, per CLAUDE.md §6's own testing philosophy:

**Shared join/label resolution (§2.3):**
- [ ] Regular row → `label` == the subject's `short_form`.
- [ ] Tukra re-teach row (`subject_id` set) → `label` == that subject's `short_form`, identical rule to regular.
- [ ] Tukra custom row (`custom_subject` set) → `label` == `custom_short`.
- [ ] Sentinel-owned row → class-view's `teacher_short` == literal `"Unassigned"`, never the DB's own `'—'` short_name (§2.5).

**`generate_class_view`:**
- [ ] Returns exactly 18 rows on the real seed, one per `class_sections` row, ordered grade-ascending then section-ascending with `NULL`-section first (§2.4).
- [ ] Full-week single-teacher cell renders with no day suffix (§4.1).
- [ ] Tukra split cell reproduces MY_REQUIREMENTS.md §D.9's exact string via the real DB join (§4.2).
- [ ] Elective-block cell: both of the block's two sections render the identical combined string for the block's day; the string names Computer-side before Biology-side; the non-block four days of that same period render normally via `compress_days` and are correctly merged in day order (§4.3, §2.7).
- [ ] Elective-only cell (other four days genuinely open): renders the bare combined fragment with no leading/trailing `", "` artifact (§2.7's empty-fragment join rule, §3).
- [ ] Two `elective_blocks` rows for the same grade at the same period on two different days (a synthetic fixture, since the real seed never produces this): both fragments render, uncombined, in day order — neither silently dropped (§2.7's multi-block generalization, §3).
- [ ] `combined_AB` cell: each of the two sections independently renders its own correct full string, with no cross-section combination logic invoked (§2.8).
- [ ] Fresh-DB boundary: all 18 rows present, every cell `""` (§5.1).

**`generate_teacher_view`:**
- [ ] Returns exactly 27 rows on the real seed (sentinel excluded per §2.5/§2.6; the real seed has no inactive teachers, so §2.6's residual-rows exception is not exercised by this particular assertion — see the two dedicated inactive-teacher criteria below for that), ordered by `id` ascending (§2.6).
- [ ] A teacher covering two different class-sections at the same period on different days renders two explicitly day-suffixed groups, ordered by first day of appearance (§2.2's mirrored grouping, verified with a synthetic multi-class fixture).
- [ ] Elective-block teacher cell renders only that teacher's own side, no combination (§4.3, §2.7).
- [ ] `combined_AB` teacher cell renders two full-week groups, each with an explicit `(1,2,3,4,5)` suffix — verified as the accepted, documented behavior, not patched to collapse into one group (§2.8).
- [ ] `weekly_total` for a given teacher == `SELECT COUNT(*) FROM assignments WHERE teacher_id = ?` on the same DB, for at least one teacher with a non-trivial (regular + tukra + combined_AB) row mix — cross-checked against `check_period_counts`'s own count for that same teacher on the same DB, asserting the two never disagree (§3's "matches `check_period_counts` exactly" rule).
- [ ] `daily_totals[d]` for a given teacher sums, across `d in 1..5`, to exactly `weekly_total` (an internal consistency check, not just a match to the DB).
- [ ] An inactive teacher (`active=0`) with zero remaining assignments (post-orphaning) does not appear in the returned list (§2.6).
- [ ] An inactive teacher (`active=0`) with ≥1 remaining assignment row (a synthetic fixture simulating incomplete orphaning) **does** appear in the returned list, with `cells`/`weekly_total` reflecting those real rows — not silently dropped (§2.6's corrected row-set rule).
- [ ] Fresh-DB boundary: all 27 rows present (sentinel excluded), every cell `""`, every total `0` (§5.1).

**Cross-view consistency (the law 4.1 guarantee, made concrete and testable):**
- [ ] For a hand-built fixture DB with at least one full-week regular cell, one tukra split, one elective block, one `combined_AB` pair, **and one inactive-but-still-assigned teacher (§2.6's corrected rule)**: every **non-sentinel-owned** `Assignment` row (`teacher_id != 0`) that appears in `generate_class_view`'s output also appears, in some form, in `generate_teacher_view`'s output for its own teacher (a completeness cross-check — no row is silently dropped by one generator but not the other). This now holds **unconditionally** for every non-sentinel row, not merely "in the common case" — §2.6's row-set fix (include inactive-but-still-assigned teachers) is precisely what closes the gap that would otherwise make this criterion false for the inactive-with-residual-rows fixture case. Sentinel-owned rows remain the one explicit, by-design exemption — §2.5/§2.6 exclude `teacher_id=0` from `generate_teacher_view` entirely, so an orphaned row (§4.4) *correctly* appears in `generate_class_view`'s output with no counterpart anywhere in `generate_teacher_view`'s. Asserting the unqualified version of this criterion (no exclusion) would fail against §4.4's own worked example, which is exactly why the exclusion is stated here explicitly rather than left implicit.
- [ ] The converse, restricted the same way: every `Assignment` row with `teacher_id != 0` that appears in `generate_teacher_view`'s output also appears, in some form, in `generate_class_view`'s output for its own class-section (the same completeness cross-check, run in the other direction — catches a row `generate_teacher_view` renders that `generate_class_view` silently drops, which the first bullet alone would not).

Test naming per CLAUDE.md §5/§6 convention: `test_generate_class_view_returns_18_rows_grade_section_order`, `test_generate_class_view_full_week_cell_no_suffix`, `test_generate_class_view_tukra_split_matches_quoted_example`, `test_generate_class_view_elective_block_both_sections_identical_combined_cell`, `test_generate_class_view_elective_block_computer_before_biology`, `test_generate_class_view_elective_only_cell_no_stray_comma`, `test_generate_class_view_two_blocks_same_grade_different_days_both_render`, `test_generate_class_view_combined_ab_no_cross_section_merge`, `test_generate_class_view_orphaned_cell_renders_unassigned`, `test_generate_class_view_fresh_db_all_cells_empty`, `test_generate_teacher_view_returns_27_rows_id_order`, `test_generate_teacher_view_excludes_sentinel`, `test_generate_teacher_view_excludes_inactive_teacher_with_zero_rows`, `test_generate_teacher_view_includes_inactive_teacher_with_residual_rows`, `test_generate_teacher_view_multi_class_same_period_two_day_suffixed_groups`, `test_generate_teacher_view_elective_block_shows_own_side_only`, `test_generate_teacher_view_combined_ab_two_full_week_groups`, `test_generate_teacher_view_weekly_total_matches_check_period_counts`, `test_generate_teacher_view_daily_totals_sum_to_weekly_total`, `test_generate_teacher_view_fresh_db_all_totals_zero`, `test_views_cross_consistency_every_non_sentinel_class_view_row_reachable_from_teacher_view`, `test_views_cross_consistency_every_teacher_view_row_reachable_from_class_view`, `test_views_cross_consistency_sentinel_owned_row_has_no_teacher_view_counterpart`.

---

## 7. Out-of-Scope

- **`compress_days` itself and its day-compression algorithm.** FEAT-010, already shipped; this spec only builds correct `ResolvedDayCell` inputs for it (§2.2, §2.3) and never re-implements its *day-grouping* logic (collecting a group's days into a set, sorting them, deciding the full-week-omits-suffix rule). This does **not** cover the small, separate elective-fragment format string §2.7 computes directly (`f"{comp_label}/{comp_teacher_short}, {bio_label}/{bio_teacher_short}({day})"`) — that is not a reimplementation of `compress_days`'s day-compression algorithm (a block's day-list is always length 1, so there is no day-set logic to duplicate), it is a different, smaller formatting concern (combining two teachers into one label) that `compress_days`'s own single-label template cannot express at all, per §2.7's own justification.
- **Deciding how an open cell (`""`) displays in the UI** (dash, "Open", highlight color). Deferred to P5 (FEAT-050), per FEAT-010.md §3's own deferral, unchanged here.
- **P3's four export shapes** (concise/detailed × teacher/class). FEAT-030 consumes `TeacherViewRow`/`ClassViewRow` (or the same underlying join) but owns its own layout decisions (page breaks, `S.#` numbering, "Name+designation" heading concatenation) entirely; this spec does not anticipate them.
- **P5's grid rendering, toggle, or any Flet code.** FEAT-050. This spec's output is plain dataclasses; nothing here imports or assumes a UI framework (CLAUDE.md law 4.2).
- **Any mutation, preview, or write path.** Both generators are pure reads; `preview_reassign`, `fill_tukra`, `move_block`, etc. (P4, FEAT-040+) are unaffected by and unrelated to this spec.
- **Validating the data being rendered.** Exactly as FEAT-010.md §7 states for `compress_days` itself, `generate_teacher_view`/`generate_class_view` render whatever `assignments` currently holds — gaps, clashes, and broken blocks included — without flagging them; that is P1's job (`run_all_validations`), consumed separately by whatever calls this spec's functions.

---

## 8. Open Questions

1. **`combined_AB` rendering in `generate_teacher_view` as two separately day-suffixed full-week groups (§2.8), rather than a single collapsed listing, is accepted as-is by this spec** for the stated reason (avoiding view-generator-specific day-compression logic that would duplicate/extend `compress_days`), but a future maintainer building the P5 grid might reasonably find `"Comp/10-A(1,2,3,4,5), Comp/10-B(1,2,3,4,5)"` visually noisier than a hypothetical `"Comp/10-A,10-B"` — if that surfaces as a real usability complaint once P5 exists, the fix belongs in `compress_days` itself (a new "all groups full-week ⇒ special-case the join" rule benefiting every caller) or in FEAT-030/FEAT-050's own rendering layer, not as a bespoke patch inside `generate_teacher_view`.
2. **Whether `TeacherViewRow` should also carry `short_name`** (not currently included — SPEC.md's export format 1 heading is "Name+designation," which this spec reads as `full_name` + `designation`, per §2.1) **is left to FEAT-030,** which may find it wants `short_name` too for a different column; adding it later is a non-breaking, additive dataclass change, not reason to block this spec now.
3. **Ordering of the two elective sides as "Computer-side first" (§2.7) is this spec's own arbitrary but fixed tie-break** — no source document states an ordering preference for the combined string; a future maintainer could reasonably swap it, but it must stay *consistent* (same order every time a given block renders) for the "byte-identical on both sections" acceptance criterion (§6) to mean anything.
4. **`elective_blocks` has no `UNIQUE(grade)` (or `UNIQUE(grade, period)`) constraint, even though the documented domain intent (MY_REQUIREMENTS.md's "**the** shared elective slot," singular) is exactly one weekly block per grade (§2.7).** This spec resolves it defensively at the render layer (loop over however many matching rows exist, render each independently, never crash or drop one) rather than assuming the constraint holds — the same "don't patch a structural gap by pretending it away" posture FEAT-016.md §2.4.5 took for the `target_periods` shortfall. Whether P0/FEAT-002 should retroactively add `UNIQUE(grade)` to `elective_blocks` (making a second same-grade block a schema-level impossibility instead of merely an unusual, defensively-rendered state) is a live, unresolved question this spec hands off, not resolves — it is a P0/schema concern, out of this spec's authority, exactly as FEAT-016.md §8 Q1 hands off the `target_periods` fix to P0/FEAT-002 rather than patching it at the P1 or P2 level.

---

## Cross-References to Authoritative Docs

- **CLAUDE.md law 4.1, law 5c:** single source of truth; teacher-view/class-view can never disagree — this spec's entire reason for existing (§1).
- **CLAUDE.md law 4.2:** pure core, thin UI — no Flet imports in either generator.
- **CLAUDE.md law 4.4:** canonical ids, never free text — both generators group and join by `teacher_id`/`class_section_id`/`subject_id`, never by display string.
- **CLAUDE.md law 4.6:** assignment grain is (teacher × day × period) — the structural reason both generators must resolve up to 5 rows per cell via `compress_days`, exactly as FEAT-010.md §1 already establishes.
- **CLAUDE.md §7:** "A departing teacher's slots are orphaned to 'Unassigned', never deleted" — the direct source of §2.5's sentinel-rendering rule; "Teacher-view and class-view are always regenerated from one source and can never disagree" — this spec's own acceptance criteria's cross-consistency check (§6) is the concrete test of that invariant.
- **FEAT-010.md §1, §2.1 (Open Question 1), §2.4, §2.5, §3, §7:** `compress_days`'s exact contract, format rules, and its own explicit deferrals to "P2/FEAT-020" — resolved concretely throughout §2 of this spec.
- **FEAT-011.md §2.3(b), §2.6:** the per-cell hole/double-book framing this spec's §3 (empty-cell handling) and §2.1 (no second return channel) both build on directly.
- **FEAT-013.md §B.2/§C.2, §A.3, §C.4 (the "common case (P4's orphaning guarantee held)" caveat):** `combined_AB`/`elective_block` need no special counting logic for period totals (§3's counting-rule cross-check with `check_period_counts`); the `group_type`-based clash exemption whose row shape this spec's §2.7/§2.8 render correctly by construction; and, directly, the exact source of §2.6's corrected row-set rule — FEAT-013.md's own admission that an inactive teacher is not *guaranteed* to have zero remaining rows is what this spec's §2.6 fix is built on.
- **FEAT-014.md** (the `''`-convention for single-section grades) — informs §2.4's `NULL`-section ordering tie-break.
- **FEAT-015.md §2.1, §2.3:** "the room IS the class-section," the exact two-row-per-block schema this spec's §2.7 combined-cell logic is built directly on; the "no dedicated swap-detection needed" precedent §2.7's teacher-wise resolution mirrors.
- **FEAT-016.md §2.9 step 4/5, §2.4.5:** the golden fixture this spec's own tests should eventually be able to reuse (not required by this spec, but the natural fixture once FEAT-020 needs a fully-populated DB for its cross-consistency check, §6).
- **`P0_data_foundation.md` §2.1, §3.2b, §3.8, §5.5:** the sentinel's exact stored fields (`full_name='Unassigned'`, `short_name='—'`) and its "never appears... only in open-slots list" rule — the direct source of §2.5/§2.6's exclusion-from-teacher-view resolution; `class_sections.id`/`teachers` opaque-id warnings — the direct source of §2.4's grade-then-section ordering choice.
- **SPEC.md §4:** the one-paragraph authoritative description of both generators and `compress_days`'s shared role, fully elaborated by this spec.
- **SPEC.md §6:** the four export formats' own column layouts (`S.# | Name+designation | I..VII | Total Ps`, etc.) — informs §2.1's `TeacherViewRow` field choices without this spec taking on FEAT-030's own scope.
- **MY_REQUIREMENTS.md §C.1, appendix (elective blocks):** "Computer students move into one section, Biology students into the second classroom... for both sections" — the direct textual basis for §2.7's "combined class-wise" resolution.
- **MY_REQUIREMENTS.md appendix (on teachers):** "Total Ps" column, "27 teachers extracted... in the abbreviations used in the class-wise sheet" — informs §2.6's row-ordering and §2.1's total-field naming.
- **FEATURES_BACKLOG.md FEAT-020 entry:** "Elective cell renders combined class-wise, split teacher-wise" — the authoritative scope line §2.7 resolves concretely; "Totals correct" — §3/§6's counting-rule cross-check.

---

**End of FEAT-020 Spec**
