# FEAT-030 — Shape Functions for the Four Export Formats

**Phase:** P3 (Exports — shape functions only; FEAT-031 is the three writers)
**Feature:** FEAT-030 (`build_concise_teacher_shape`, `build_concise_class_shape`, `build_detailed_class_shape`, `build_detailed_teacher_shape`)
**Upstream deps:** FEAT-020 (`generate_teacher_view`/`generate_class_view`, P2) — the concise shapes wrap these directly; the detailed shapes reuse a small, additive extraction from FEAT-020's own elective-merge logic in `timetable/views.py`, described in §2.3 below.
**Downstream gates:** FEAT-031 (P3 writers — `to_xlsx`/`to_csv`/`to_pdf` consume these four shapes directly; SPEC.md §6: *"Build one data-shaping function per format that returns structured rows, then three thin writers... consume that shape. Never regenerate data per file type — shape once, write three ways."*).

This spec covers only what is specific to FEAT-030's four shape functions. Shared conventions — the pure-function contract, canonical-id-not-free-text, single-source-of-truth law — are established once in CLAUDE.md §4 and cited by section below, not restated. Where a design question FEAT-020.md already resolved applies unchanged here, it is cited, not re-derived.

---

## 1. Goal

FEATURES_BACKLOG.md's FEAT-030 entry is two lines: *"One data-shaping function per format... returning structured rows... Four shapes match the school's existing layouts. Split-regular & elective cells render correctly in each."* This is exactly as thin as FEAT-020's own backlog entry was — this spec closes the same kind of gap FEAT-020.md closed, for the four export formats SPEC.md §6 names concretely:

1. **Concise teacher-wise**: `S.# | Name+designation | I..VII | Total Ps`, one row per teacher.
2. **Concise class-wise**: `S.# | Class | I..VII`, one row per class-section.
3. **Detailed per class**: one table per class; heading = class name; columns = Mon–Fri; rows = periods 1–7.
4. **Detailed per teacher**: one table per teacher; heading = teacher name; first column = days Mon–Fri; top row = periods I–VII; trailing `Total Ps` column + per-day totals.

**The central structural fact this spec is built on.** Formats 1/2 want exactly what `TeacherViewRow.cells`/`ClassViewRow.cells` (FEAT-020, unchanged) already contain — one `compress_days`-compressed string per period, multiple days merged into one cell. Formats 3/4 have **days as an axis** (columns for format 3, rows for format 4) — every cell in these grids is scoped to one specific `(entity, day, period)`, not a multi-day merge at all. You cannot recover "what happened on day 3 specifically" by parsing the compressed string `"Isl/Farida(1,2,4,5), Comp/Bilal, BIO/Sadia(3)"` back apart — that would be fragile parsing of a display artifact, exactly the kind of second-copy-of-schedule-state CLAUDE.md law 4.1 forbids. FEAT-020.md §7 (Out-of-Scope) already licenses the resolution this spec adopts: *"FEAT-030 consumes `TeacherViewRow`/`ClassViewRow` **(or the same underlying join)**"* — concise formats take the first path, detailed formats take the second, querying `assignments` fresh via the same private join helpers FEAT-020's own generators use (not a new, parallel source of truth).

---

## 2. Functional Requirements

### 2.1 Return shapes — four dataclasses, in a new `timetable/exports.py`

SPEC.md §6 itself names the module: *"Every format is produced from the same tables via `exports.py`."* Mirroring FEAT-020.md §2.1's precedent (small, purpose-built dataclasses, not raw tuples/dicts):

```python
# timetable/exports.py

@dataclass
class ConciseTeacherRow:
    seq: int                     # S.#, 1-indexed row position
    teacher_id: int
    name_and_designation: str    # see §2.10
    cells: dict[int, str]        # period -> TeacherViewRow.cells value, verbatim
    weekly_total: int            # TeacherViewRow.weekly_total, verbatim

@dataclass
class ConciseClassRow:
    seq: int
    class_section_id: int
    name: str                    # class_sections.name, e.g. "10-A"
    cells: dict[int, str]        # period -> ClassViewRow.cells value, verbatim

@dataclass
class DetailedClassSheet:
    class_section_id: int
    heading: str                 # class_sections.name (SPEC.md §6: "heading = class name")
    grid: dict[int, dict[int, str]]   # period -> day -> text, "" if open (period-major)

@dataclass
class DetailedTeacherSheet:
    teacher_id: int
    heading: str                 # name_and_designation, same format as §2.10
    grid: dict[int, dict[int, str]]   # day -> period -> text, "" if open (day-major)
    daily_totals: dict[int, int]      # TeacherViewRow.daily_totals, verbatim
    weekly_total: int                 # TeacherViewRow.weekly_total, verbatim
```

**`ConciseTeacherRow` deliberately drops `daily_totals`.** SPEC.md §6 format 1's own column list — `S.# | Name+designation | I..VII | Total Ps` — has no per-day columns, only a final total. `ConciseClassRow` carries no totals at all (format 2's column list has none either). Neither dataclass carries raw `full_name`/`designation` separately once `name_and_designation` is computed (§2.10) — CLAUDE.md's "don't design for hypothetical future requirements": nothing downstream needs them split apart, and the underlying `teachers` table remains the source of truth if a future caller ever does.

**Grid axis ordering is asymmetric on purpose**, matching SPEC.md §6's own literal column/row descriptions verbatim: `DetailedClassSheet.grid` is period-major (`period -> day -> text`) because format 3 says "columns = Mon–Fri; rows = periods 1–7"; `DetailedTeacherSheet.grid` is day-major (`day -> period -> text`) for the mirror-image reason (format 4: "first column = days... top row = periods"). This is stated explicitly here, the same way FEAT-020.md §2.1 explained why `cells` is keyed by period and not a list.

**Every `(day, period)` grid key is always present, `""` if open — never sparse**, mirroring FEAT-020.md §5.1's identical convention for `cells`, so FEAT-031's writers never need defensive `.get(key, "")` calls (35 keys per class sheet, 35 per teacher sheet, always).

### 2.2 The core architectural split, worked through concretely

Take the concrete case that motivates §1's claim: 5-B's period-7 tukra cell (FEAT-020.md §4.2's own worked example) is `"Urdu/Irfan(1,2), PT/Irfan(3,4,5)"` in `ClassViewRow.cells[7]`. For **format 2** (concise class-wise), that string is exactly the right cell content — reuse it verbatim. For **format 3** (detailed per class, columns = days), the *same underlying data* needs to become five separate cells: Monday's cell is `"Urdu/Irfan"`, Wednesday's cell is `"PT/Irfan"` — **no day-suffix at all**, since the day is already the column header, and no compression, since each cell is scoped to exactly one day. Parsing the compressed string to recover this would require re-deriving the exact grouping/day-set logic `compress_days` already owns — a duplicate, brittle implementation of FEAT-010's own algorithm. **Resolved:** the detailed shapes never touch `TeacherViewRow.cells`/`ClassViewRow.cells` at all; they query `assignments` directly, one `(entity, day, period)` cell at a time, reusing FEAT-020's private label/teacher-short resolution helpers (§2.4/§2.5) — the same underlying join, a different, uncompressed presentation of it.

### 2.3 Upstream refactor to `timetable/views.py` — extracting `_elective_pair_text`

`_elective_fragment(db, block_id, subjects_by_id, teachers_by_id)` (FEAT-020, `timetable/views.py`) always returns `(day, f"{comp_label}/{comp_short}, {bio_label}/{bio_short}({day})")` — the day-suffix is baked into the string. Formats 3/4 need the identical Computer-before-Biology combined text **without** the day-suffix (day is already the row/column header, per §2.2). Re-deriving that comp/bio resolution logic a second time in `exports.py` would violate CLAUDE.md law 4.1 exactly the way FEAT-020.md §2.3 already argued against for `_resolve_label` — *"resolve once, never inside `compress_days`... this spec just names the concrete shared helper both callers use, so the rule is encoded exactly once."*

**Resolved:** extract the shared core out of `_elective_fragment`, as a small, additive, behavior-preserving change to `timetable/views.py`:

```python
def _elective_pair_text(
    db: sqlite3.Connection,
    block_id: int,
    subjects_by_id: dict[int, str],
    teachers_by_id: dict[int, str],
) -> str:
    """FEAT-020.md §2.7 / FEAT-030.md §2.3: the Computer-before-Biology
    combined text for one elective_blocks row, with no day suffix — the
    shared core both _elective_fragment (compressed, day-suffixed) and
    FEAT-030's detailed shapes (uncompressed, no suffix) build on."""
    _, comp_teacher_id, bio_teacher_id = db.execute(
        "SELECT day, computer_teacher_id, bio_teacher_id FROM elective_blocks WHERE id = ?",
        (block_id,),
    ).fetchone()
    block_rows = db.execute(
        "SELECT teacher_id, subject_id, custom_short FROM assignments WHERE block_id = ?",
        (block_id,),
    ).fetchall()
    by_teacher = {t: (s, c) for t, s, c in block_rows}
    comp_subject_id, comp_custom_short = by_teacher[comp_teacher_id]
    bio_subject_id, bio_custom_short = by_teacher[bio_teacher_id]
    comp_label = _resolve_label(comp_subject_id, comp_custom_short, subjects_by_id)
    bio_label = _resolve_label(bio_subject_id, bio_custom_short, subjects_by_id)
    comp_short = _teacher_short(comp_teacher_id, teachers_by_id)
    bio_short = _teacher_short(bio_teacher_id, teachers_by_id)
    return f"{comp_label}/{comp_short}, {bio_label}/{bio_short}"


def _elective_fragment(db, block_id, subjects_by_id, teachers_by_id) -> tuple[int, str]:
    """Unchanged public contract (FEAT-020.md §2.7) — now composed from
    _elective_pair_text plus the day-suffix."""
    (day,) = db.execute(
        "SELECT day FROM elective_blocks WHERE id = ?", (block_id,)
    ).fetchone()
    text = _elective_pair_text(db, block_id, subjects_by_id, teachers_by_id)
    return (day, f"{text}({day})")
```

**Regression gate, not an assumption:** this extraction must leave `_elective_fragment`'s observable behavior byte-for-byte identical — every one of `tests/test_feat020.py`'s 29 tests must pass unmodified after the refactor (§6's own acceptance criteria state this as a pinned checklist item, not a hoped-for side effect).

### 2.4 Class-detail cell resolution — `_detailed_class_cell`

For one exact `(class_section_id, day, period)`:

```python
def _detailed_class_cell(db, class_section_id, day, period, subjects_by_id, teachers_by_id) -> str:
    ordinary = db.execute(
        """SELECT teacher_id, subject_id, custom_short FROM assignments
           WHERE class_section_id = ? AND day = ? AND period = ?
             AND group_type != 'elective_block'
           ORDER BY teacher_id ASC""",
        (class_section_id, day, period),
    ).fetchall()
    ordinary_parts = [
        f"{_resolve_label(subject_id, custom_short, subjects_by_id)}/{_teacher_short(teacher_id, teachers_by_id)}"
        for teacher_id, subject_id, custom_short in ordinary
    ]

    (block_id,) = db.execute(
        """SELECT block_id FROM assignments
           WHERE class_section_id = ? AND day = ? AND period = ?
             AND group_type = 'elective_block' LIMIT 1""",
        (class_section_id, day, period),
    ).fetchone() or (None,)
    elective_parts = (
        [_elective_pair_text(db, block_id, subjects_by_id, teachers_by_id)] if block_id else []
    )

    return ", ".join(ordinary_parts + elective_parts)
```

No day suffix anywhere (§2.2). The `ORDER BY teacher_id ASC` and the list-concatenation-not-crash structure are **defensive**, not load-bearing for any documented state — per FEAT-020.md §7's own posture (*"render whatever `assignments` currently holds — gaps, clashes, and broken blocks included — without flagging them"*), a `(class_section, day, period)` cell with more than one ordinary row is a conservation-invariant violation (P1's job to catch, never this spec's), but this function must not crash if it happens — it renders every row found, deterministically ordered.

### 2.5 Teacher-detail cell resolution — `_detailed_teacher_cell`, the one genuinely new join

**The gap this closes.** `combined_AB` produces a real same-day, same-cell multi-row case on the *teacher* axis specifically — e.g. Bilal teaching Comp to 10-A and 10-B combined, one `(teacher_id, day, period)`, **two** `assignments` rows (`tests/golden_fixture.py`'s own construction; FEAT-020.md §2.8's compressed rendering — `"Comp/10-A(1,2,3,4,5), Comp/10-B(1,2,3,4,5)"` — is exactly this pair, merged across days). In a per-day grid this doesn't disappear; it becomes two fragments in **one** cell that need joining. `compress_days` cannot be reused here (feeding it two `ResolvedDayCell`s sharing one `day` produces its multi-group branch, which *always* appends a `(days_str)` suffix per fragment — wrong, since the day is already the row header). Split-regular itself needs **no** such handling — by construction (CLAUDE.md law 4.6; SPEC.md fact 2b's own "no gap, no overlap" rule) a split-regular slot has exactly one teacher covering any given day, so this cell never has more than one split-regular-caused row.

```python
def _detailed_teacher_cell(db, teacher_id, day, period, subjects_by_id, class_names_by_id) -> str:
    rows = db.execute(
        """SELECT class_section_id, subject_id, custom_short FROM assignments
           WHERE teacher_id = ? AND day = ? AND period = ?
           ORDER BY class_section_id ASC""",
        (teacher_id, day, period),
    ).fetchall()
    parts = [
        f"{_resolve_label(subject_id, custom_short, subjects_by_id)}/{class_names_by_id[class_section_id]}"
        for class_section_id, subject_id, custom_short in rows
    ]
    return ", ".join(parts)
```

Every row — ordinary, `combined_AB`, or `elective_block` — resolves via the *identical* `label/class_name` formula. An elective row needs **no** special casing here, mirroring FEAT-020.md §2.7's own finding for the teacher axis (*"zero elective-aware code path... it falls out for free"*): showing "this teacher's own subject in this teacher's own class-section" is exactly what the ordinary formula already does. `ORDER BY class_section_id ASC` is **load-bearing here, not merely defensive** — it is the direct analogue of FEAT-020.md §2.8's own fixed, deterministic Computer-before-Biology-style tie-break (there for elective ordering; here for `combined_AB` ordering), required because two rows genuinely, legitimately coexist in this cell in documented, correct data.

### 2.6 `build_concise_teacher_shape`

```python
def build_concise_teacher_shape(db: sqlite3.Connection) -> list[ConciseTeacherRow]:
    """SPEC.md §6 format 1. Thin wrapper over generate_teacher_view (FEAT-020,
    §2.6's row-set/order already resolved there — no new logic here beyond
    S.# and the Name+designation concatenation, §2.10)."""
    rows = generate_teacher_view(db)
    return [
        ConciseTeacherRow(
            seq=i,
            teacher_id=r.teacher_id,
            name_and_designation=_format_name_and_designation(r.full_name, r.designation),
            cells=r.cells,
            weekly_total=r.weekly_total,
        )
        for i, r in enumerate(rows, start=1)
    ]
```

### 2.7 `build_concise_class_shape`

```python
def build_concise_class_shape(db: sqlite3.Connection) -> list[ConciseClassRow]:
    """SPEC.md §6 format 2. Thin wrapper over generate_class_view (FEAT-020,
    §2.4's row-set/order already resolved there) — adds only S.#."""
    rows = generate_class_view(db)
    return [
        ConciseClassRow(seq=i, class_section_id=r.class_section_id, name=r.name, cells=r.cells)
        for i, r in enumerate(rows, start=1)
    ]
```

### 2.8 `build_detailed_class_shape`

```python
def build_detailed_class_shape(db: sqlite3.Connection) -> list[DetailedClassSheet]:
    """SPEC.md §6 format 3. Same 18-row, grade-then-section order as
    generate_class_view (FEAT-020.md §2.4's exact ORDER BY, reused
    verbatim here — not re-derived) — but grids built fresh per §2.2/§2.4,
    never from ClassViewRow.cells."""
    subjects_by_id = _fetch_subjects_by_id(db)
    teachers_by_id = _fetch_teachers_by_id(db)
    sections = db.execute(
        """SELECT id, name FROM class_sections
           ORDER BY CAST(grade AS INTEGER) ASC, (section IS NOT NULL) ASC, section ASC"""
    ).fetchall()
    sheets = []
    for class_section_id, name in sections:
        grid = {
            period: {
                day: _detailed_class_cell(db, class_section_id, day, period, subjects_by_id, teachers_by_id)
                for day in DAYS
            }
            for period in PERIODS
        }
        sheets.append(DetailedClassSheet(class_section_id=class_section_id, heading=name, grid=grid))
    return sheets
```

### 2.9 `build_detailed_teacher_shape`

```python
def build_detailed_teacher_shape(db: sqlite3.Connection) -> list[DetailedTeacherSheet]:
    """SPEC.md §6 format 4. Same teacher row-set/order/totals as
    generate_teacher_view (FEAT-020.md §2.6, reused directly — weekly_total/
    daily_totals are raw COUNT(*) queries, independent of the .cells
    compression problem §2.2 identifies, so reuse is safe) — grid built
    fresh per §2.2/§2.5."""
    class_names_by_id = _fetch_class_names_by_id(db)
    subjects_by_id = _fetch_subjects_by_id(db)
    teacher_rows = generate_teacher_view(db)
    sheets = []
    for r in teacher_rows:
        grid = {
            day: {
                period: _detailed_teacher_cell(db, r.teacher_id, day, period, subjects_by_id, class_names_by_id)
                for period in PERIODS
            }
            for day in DAYS
        }
        sheets.append(
            DetailedTeacherSheet(
                teacher_id=r.teacher_id,
                heading=_format_name_and_designation(r.full_name, r.designation),
                grid=grid,
                daily_totals=r.daily_totals,
                weekly_total=r.weekly_total,
            )
        )
    return sheets
```

### 2.10 "Name+designation" — resolved format, grounded in a real seed anomaly

**Resolved:** `f"{full_name} ({designation})"`, falling back to bare `full_name` when `designation is None` (`teachers.designation` is nullable in the schema, `timetable/db.py`, even though every current seed row has one set).

**Why parentheses, not a comma — a concrete collision, not a style preference.** `data/seed_data.sql` line 12, teacher id=1: `full_name = 'Mr. Muhammad Bilal, C/Ins'` — **already comma-bearing**, distinct from `designation = 'CST'`. A comma-joined format (`f"{full_name}, {designation}"`) would render `"Mr. Muhammad Bilal, C/Ins, CST"` — a confusing double-comma-run — on the very first real row of any export, guaranteed to appear in every golden-fixture-based test. Parentheses avoid the collision unconditionally, for any `full_name` shape.

```python
def _format_name_and_designation(full_name: str, designation: Optional[str]) -> str:
    """FEAT-030.md §2.10. Shared by concise-teacher's own column and
    detailed-teacher's heading (§2.11) — computed once, not duplicated."""
    if designation is None:
        return full_name
    return f"{full_name} ({designation})"
```

### 2.11 Format 4's heading — resolves FEAT-020.md §8 Open Question 2 directly

FEAT-020.md §8 Q2, verbatim: *"Whether `TeacherViewRow` should also carry `short_name`... is left to FEAT-030, which may find it wants `short_name` too for a different column."* **Resolved: no — `short_name` is not used for either teacher-facing heading.** `short_name` exists specifically for compact grid-cell space (Req 10, MY_REQUIREMENTS.md: *"a short form takes less space in the timetable on paper"*) — a standalone document heading, meant for external sharing (MY_REQUIREMENTS.md §C.2: *"I have to immediately WhatsApp or email"*), has no such space pressure and benefits from full identification instead. **Resolved: `DetailedTeacherSheet.heading` reuses the identical `_format_name_and_designation` output as `ConciseTeacherRow.name_and_designation`** — SPEC.md §6 format 4 says only "heading = teacher name" (no explicit designation mention, unlike format 1's explicit column), but nothing excludes it either; reusing the same computed value avoids a second, silently-different formatting rule for what is, externally, the same fact about the same teacher. `TeacherViewRow` itself is **not** extended with a new field — both formats compute `name_and_designation`/`heading` directly from `generate_teacher_view`'s existing `full_name`/`designation` fields (§2.6/§2.9), per §2.1's "don't design for hypothetical future requirements."

### 2.12 `S.#` numbering

1-indexed position in the row order FEAT-020.md §2.4 (class) / §2.6 (teacher) already established — `enumerate(..., start=1)`, no new ordering logic anywhere in this spec.

### 2.13 The inactive-with-residual-rows anomaly teacher — not filtered from exports

FEAT-020.md §2.6's corrected rule deliberately includes a teacher whose `active=0` but who still carries `assignments` rows (an incomplete-`remove_teacher` anomaly), reasoning that *"the row's mere presence... is the signal that something upstream needs attention."* Formats 1/2/4 are documents meant to leave the app (WhatsApp/email, MY_REQUIREMENTS.md §C.2) — a reasonable instinct is to filter this anomaly out of anything externally shared. **Resolved: do not filter.** Reuse `generate_teacher_view`'s row set completely unmodified — no export-specific exclusion logic anywhere in `exports.py`. This matches FEAT-020.md's own posture for its analogous Open Question 1 (*"the fix belongs in `compress_days` itself... not as a bespoke patch"*): if this surfaces as a real complaint, the fix belongs in the `remove_teacher` workflow (P4) that lets the anomaly occur in the first place, not a second, silent filtering rule that would make the exported document *disagree* with the app's own builder view about who currently has assignments — exactly the kind of two-copies-of-the-truth split CLAUDE.md law 4.1 exists to forbid.

---

## 3. Edge Cases & Domain Rules

- **Open cells render `""`.** Every grid key always present (§2.1) — a `_detailed_class_cell`/`_detailed_teacher_cell` call that finds zero rows returns `""` via the empty-list join, never a missing key.
- **Split-regular needs zero special-casing anywhere in this spec** (§2.5) — each day's cell has exactly one teacher for that slot, by construction; the per-day grid already renders it correctly with no compression logic at all.
- **`combined_AB` needs the new join (§2.5) on the teacher axis only.** On the class axis, `combined_AB`'s two rows live on two *different* `class_section_id`s (SPEC.md fact 4), so any one section's own per-day cell has at most one ordinary row — no analogous class-axis join is needed.
- **Multiple `elective_blocks` for the same grade, different days** (the same schema-permitted, domain-unintended state FEAT-020.md §2.7/§8 Q4 already documents) is trivial in a per-day grid: each day only ever has at most one block's row for a given `(class_section, period)`, so it simply becomes two independent, correctly-placed cells — no merge logic needed at all, unlike the compressed-view case.
- **Sentinel-owned (orphaned) rows.** `_detailed_class_cell`'s `_teacher_short` call resolves `teacher_id=0` to the literal `"Unassigned"` (FEAT-020.md §2.5, reused verbatim, not reimplemented) — a class-detail cell for an orphaned slot renders e.g. `"Isl/Unassigned"`. The sentinel never appears as its own row in `build_detailed_teacher_shape`/`build_concise_teacher_shape` (both wrap `generate_teacher_view`, which already excludes `teacher_id=0`, FEAT-020.md §2.5/§2.6) — so a sentinel-owned assignment is visible in the detailed-class sheet, exactly as in `generate_class_view`, but never in any teacher-facing shape.
- **A malformed double-booked cell** (two ordinary rows at one exact `(class_section, day, period)` — a conservation-invariant violation, P1's job to catch) does not crash `_detailed_class_cell`; both rows render, joined, in a deterministic (`teacher_id ASC`) order — not validated, not assumed absent, per FEAT-020.md §7's identical posture.
- **Fresh, empty-of-assignments DB.** All four shapes still produce full row/column structure (18 class sheets, 27 teacher rows/sheets) with every cell `""` across all four, and every total field `0` in the two shapes that carry one (`ConciseTeacherRow`, `DetailedTeacherSheet`) — no shape function raises or special-cases an empty `assignments` table (§5.1).

---

## 4. User Scenarios

### 4.1 Split-regular, detailed class format — the "falls out for free" claim, worked through

10-A's period-4 slot: P.St/Zulfiqar days 1–3, TJQ/Haroon days 4–5 (MY_REQUIREMENTS.md §F.12a's own quoted example).

```python
sheet = build_detailed_class_shape(db)[<10-A>]
sheet.grid[4][1] == "P.St/Zulfiqar"   # Monday
sheet.grid[4][3] == "P.St/Zulfiqar"   # Wednesday
sheet.grid[4][4] == "TJQ/Haroon"      # Thursday
```

No day suffix anywhere — each cell is independently, trivially correct, exactly as §2.5's "zero special-casing" claim states.

### 4.2 Elective block, detailed class vs. detailed teacher — combined vs. own-side, no day suffix

Grade 9's block: Computer = Bilal (room 9-A), Biology = Sadia (room 9-B), day 3, period 6 (FEAT-020.md §4.3's own fixture).

```python
class_sheets = build_detailed_class_shape(db)
teacher_sheets = build_detailed_teacher_shape(db)

class_sheets[<9-A>].grid[6][3] == "Comp/Bilal, BIO/Sadia"   # identical on both sections
class_sheets[<9-B>].grid[6][3] == "Comp/Bilal, BIO/Sadia"
teacher_sheets[<Bilal>].grid[3][6] == "Comp/9-A"             # own side only
teacher_sheets[<Sadia>].grid[3][6] == "BIO/9-B"
```

Compare to FEAT-020.md §4.3's compressed equivalents (`"Comp/Bilal, BIO/Sadia(3)"` / `"Comp/9-A(3)"`) — identical text, minus the now-redundant day suffix.

### 4.3 `combined_AB`, detailed teacher format — the one genuinely new join

Bilal teaching Comp to 6-A and 6-B combined, all week, period 3 (FEAT-020.md §2.8's own fixture, mirrored here for one day):

```python
teacher_sheets[<Bilal>].grid[1][3] == "Comp/6-A, Comp/6-B"
```

Compare to FEAT-020.md §2.8's compressed equivalent (`"Comp/6-A(1,2,3,4,5), Comp/6-B(1,2,3,4,5)"`) — same two fragments, same `class_section_id ASC` order, no day suffix.

### 4.4 Concise teacher-wise, `S.#` and `Name+designation`

```python
rows = build_concise_teacher_shape(db)
rows[0].seq == 1
rows[0].teacher_id == 1  # Bilal, id-ascending order (FEAT-020.md §2.6)
rows[0].name_and_designation == "Mr. Muhammad Bilal, C/Ins (CST)"
```

The real seed's own comma-bearing `full_name` is why §2.10 resolved parentheses, not a comma — this is the literal, unavoidable first row of any real export.

---

## 5. Boundary Rules

### 5.1 Fresh, freshly-seeded, empty-of-assignments DB

`build_concise_class_shape`/`build_detailed_class_shape` return 18 rows/sheets; `build_concise_teacher_shape`/`build_detailed_teacher_shape` return 27 (sentinel excluded, FEAT-020.md §2.5/§2.6). Every `cells`/`grid` value, across all four shapes, is `""`. Every total field is `0` — scoped to the two shapes that carry one at all: `ConciseTeacherRow.weekly_total` and `DetailedTeacherSheet.weekly_total`/`.daily_totals` (`ConciseClassRow`/`DetailedClassSheet` carry no totals field per §2.1, matching SPEC.md §6 formats 2/3's own column lists). No shape function raises.

### 5.2 Total-Ps cross-format consistency — guaranteed by construction, not coincidence

`build_concise_teacher_shape(db)[i].weekly_total` and `build_detailed_teacher_shape(db)[i].weekly_total` for the same teacher are **the same underlying `TeacherViewRow.weekly_total` value**, each independently obtained by calling `generate_teacher_view(db)` once within its own shape function (§2.6, §2.9) — both calls read the identical, unmodified `db` state within one synchronous export run (a single-user offline desktop app, CLAUDE.md §1: "no network calls, no browser storage" — no concurrent writer exists to make the two calls diverge). This is stated as an explicit Acceptance Criterion (§6), not assumed to hold merely because the code looks right.

---

## 6. Acceptance Criteria

**Regression gate (must be established first, before any new FEAT-030 test is meaningful):**
- [ ] All 29 existing tests in `tests/test_feat020.py` pass **unmodified** after the `_elective_pair_text` extraction (§2.3) — proves the refactor preserved `_elective_fragment`'s exact behavior.

**Shape structure and row-set/order (inherited from FEAT-020, re-asserted here):**
- [ ] `build_concise_teacher_shape`/`build_detailed_teacher_shape` return 27 rows, `seq`/order matching `generate_teacher_view`'s id-ascending order exactly (§2.6/§2.9/§2.12).
- [ ] `build_concise_class_shape`/`build_detailed_class_shape` return 18 rows, `seq`/order matching `generate_class_view`'s grade-then-section order exactly (§2.7/§2.8/§2.12).
- [ ] An inactive-but-still-assigned teacher (FEAT-020.md §2.6's anomaly) appears, unfiltered, in both teacher-facing shapes — `build_concise_teacher_shape` and `build_detailed_teacher_shape` (§2.13).

**Detailed-class cell resolution (§2.4):**
- [ ] Split-regular slot renders correctly per day with zero special-casing (§4.1) — no day suffix, no compression artifact.
- [ ] Elective-block cell: both sections render the identical combined string, Computer-before-Biology, no day suffix (§4.2).
- [ ] A malformed double-booked cell (synthetic fixture) renders both rows joined, does not raise.
- [ ] An orphaned (sentinel-owned) cell renders `"{label}/Unassigned"` (§3).

**Detailed-teacher cell resolution (§2.5) — the load-bearing new behavior:**
- [ ] `combined_AB` same-day cell renders both fragments joined, `class_section_id ASC` order, no day suffix (§4.3) — a mutation-check-worthy assertion the same way FEAT-020's elective merge was, since a naive "just call the ordinary single-row formula" implementation would silently drop the second row.
- [ ] Elective-block cell on the teacher axis renders only that teacher's own side (§4.2) — no combination.
- [ ] Split-regular cells need no dedicated test beyond §4.1's class-axis case per §2.5's proof, but one teacher-axis split-regular cell is asserted anyway for symmetry with FEAT-020.md's own dual-axis testing convention.

**Concise shapes:**
- [ ] `ConciseTeacherRow.cells`/`weekly_total` are byte-identical to the corresponding `TeacherViewRow` fields for the same teacher (proves the "thin wrapper" claim, not just a plausible-looking one).
- [ ] `ConciseClassRow.cells` byte-identical to `ClassViewRow.cells` for the same section.
- [ ] `name_and_designation` matches §2.10's exact format, including the `designation is None` fallback (synthetic fixture) and the real seed's own comma-bearing `full_name` (id=1) rendering without a double-comma artifact (§4.4).

**Cross-format consistency:**
- [ ] `build_concise_teacher_shape(db)[i].weekly_total == build_detailed_teacher_shape(db)[i].weekly_total` for every teacher (§5.2).
- [ ] `build_detailed_teacher_shape(db)[i].heading == build_concise_teacher_shape(db)[i].name_and_designation` for every teacher (§2.11).

**Boundary:**
- [ ] Fresh-DB: all four shapes return correct row/sheet counts, every cell `""` across all four; every total field `0` in the two shapes that have one — `ConciseTeacherRow.weekly_total`, `DetailedTeacherSheet.weekly_total`/`.daily_totals` (§5.1).

Test naming per CLAUDE.md §5/§6 convention: `test_feat020_suite_still_green_after_elective_pair_text_extraction`, `test_build_concise_teacher_shape_matches_generate_teacher_view_fields`, `test_build_concise_class_shape_matches_generate_class_view_fields`, `test_build_concise_teacher_shape_seq_and_order`, `test_build_concise_class_shape_seq_and_order`, `test_build_detailed_class_shape_split_regular_no_special_casing`, `test_build_detailed_class_shape_elective_block_combined_no_day_suffix`, `test_build_detailed_class_shape_malformed_double_booked_cell_renders_both`, `test_build_detailed_class_shape_orphaned_cell_renders_unassigned`, `test_build_detailed_teacher_shape_combined_ab_same_day_joined_no_day_suffix`, `test_build_detailed_teacher_shape_elective_block_own_side_only`, `test_build_detailed_teacher_shape_split_regular_cell`, `test_format_name_and_designation_seed_anomaly_no_double_comma`, `test_format_name_and_designation_none_designation_falls_back_to_full_name`, `test_weekly_total_matches_between_concise_and_detailed_teacher_shapes`, `test_heading_matches_name_and_designation_between_detailed_and_concise_teacher_shapes`, `test_build_detailed_teacher_shape_includes_inactive_with_residual_rows`, `test_build_concise_teacher_shape_includes_inactive_with_residual_rows`, `test_all_four_shapes_fresh_db_boundary`.

---

## 7. Out-of-Scope

- **FEAT-031's three writers** (`to_xlsx`, `to_csv`, `to_pdf`) and "Export All" — this spec produces structured rows only; page breaks, sheet-per-class/teacher, zip-of-CSVs, and file naming are FEAT-031's own layout decisions (SPEC.md §6's own "shape once, write three ways" boundary).
- **`generate_teacher_view`/`generate_class_view` themselves.** FEAT-020, already shipped and tested; this spec only wraps (concise) or bypasses-to-the-same-source (detailed) them, never reimplements their row-set/ordering logic.
- **`compress_days`/`ResolvedDayCell`.** FEAT-010, untouched; the detailed shapes deliberately don't use them at all (§2.2).
- **Any P4 mutation, P5 UI, or P1 validation concern.** This spec renders whatever `assignments` currently holds, exactly as FEAT-020.md §7 states for its own generators — gaps, clashes, and broken blocks included, without flagging them.
- **Fixing the inactive-with-residual-rows anomaly at its source**, or the `elective_blocks` `UNIQUE(grade)` schema gap (FEAT-020.md §8 Q4) — both remain live, unresolved, out of this spec's authority, handled defensively here exactly as FEAT-020.md already handled them.

---

## 8. Open Questions

1. **Whether `ConciseTeacherRow`/`DetailedTeacherSheet` should expose `full_name`/`designation` separately, in addition to the pre-computed `name_and_designation`/`heading`,** in case FEAT-031's XLSX writer wants them as two separate cells for auto-width or filtering purposes rather than one concatenated string — this spec resolves against it (§2.1, YAGNI) since SPEC.md §6's own column list names exactly one combined column for format 1, but a future FEAT-031 spec could reasonably revisit this as a non-breaking, additive field if a real writer-side need surfaces.
2. **Whether formats 3/4's per-cell SQL queries (§2.4/§2.5) should be batched into one query per sheet instead of one query per cell** (35 queries per class sheet × 18 sheets = 630 total queries for format 3 alone) is a performance question this spec does not resolve — at this data scale (630 total assignment rows, offline single-user desktop app, no network latency), the straightforward per-cell query shape was chosen for clarity and direct traceability to FEAT-020.md's own per-cell precedent (`_class_view_cell`), not because batching was considered and rejected on evidence; if `flet pack`'s real-world export timing ever becomes a problem, batching is a pure performance optimization with no behavior change, deferred to FEAT-031 or a later pass.

---

## Cross-References to Authoritative Docs

- **CLAUDE.md law 4.1:** single source of truth — the direct justification for §2.2's "never parse a compressed string back apart" resolution and §2.3's `_elective_pair_text` extraction.
- **CLAUDE.md law 4.6:** assignment grain is (teacher × day × period) — the structural reason split-regular needs zero special-casing in a per-day grid (§2.5, §3).
- **FEAT-010.md:** `compress_days`/`ResolvedDayCell`'s exact contract — the reason formats 3/4 cannot reuse it (§2.2).
- **FEAT-020.md §2.1–§2.8:** every row-set/ordering/sentinel/elective/combined_AB resolution this spec reuses directly rather than re-deriving — §2.6/§2.7 (concise wrappers), §2.4/§2.5 (new per-day cells building on the same private helpers), §2.13 (anomaly-teacher posture).
- **FEAT-020.md §7, §8 Q1:** the "fix belongs upstream, not a bespoke patch here" posture this spec's §2.13 explicitly follows for the inactive-with-residual-rows anomaly.
- **FEAT-020.md §8 Q2:** the exact open question §2.11 resolves.
- **FEAT-020.md §8 Q4:** the `elective_blocks` `UNIQUE(grade)` gap, handed off unchanged (§7).
- **SPEC.md §6:** the four formats' authoritative column/row layouts, quoted throughout §1/§2.1.
- **MY_REQUIREMENTS.md §C.2:** the original four-format request and the WhatsApp/email external-sharing context that motivates §2.13's "do not filter" resolution.
- **MY_REQUIREMENTS.md §F.12a:** the split-regular example reproduced in §4.1.
- **`data/seed_data.sql`:** teacher id=1's comma-bearing `full_name`, the concrete anomaly grounding §2.10's parentheses resolution.
- **FEATURES_BACKLOG.md FEAT-030/FEAT-031 entries:** the authoritative scope lines this spec elaborates, and the shape/writer boundary FEAT-031 will consume.

---

**End of FEAT-030 Spec**
