# FEAT-051 — Builder Screen + Class-Master Toggle

**Phase:** P5 (Flet UI)
**Feature:** FEAT-051 (`timetable/ui/builder.py`; supporting pure operations `place_assignment`, `auto_place_weekly`, `set_class_master` in `timetable/operations.py`)
**Upstream deps:** FEAT-050 (app shell, grid, status bar), FEAT-045 (teacher lifecycle — the builder's teacher dropdown is populated from `active=1` teachers, and a teacher with open slack is a natural pairing with `list_open_slots`, though this spec's own new-assignment flow does not require an existing open slot to exist first, §2.2).
**Downstream gates:** none inside P5 depends on the builder screen itself, but every teacher/class-master fixture used manually to exercise later screens (FEAT-052 onward) is built through this one.

CLAUDE.md §6's UI carve-out applies here exactly as stated in FEAT-050.md's header note: this spec's screen-level acceptance criteria are a manual QA checklist (§5), not a pytest list; the two genuinely pure, testable operations it introduces (§2.2, §2.3) get real acceptance criteria (§4) because they are not UI code (CLAUDE.md law 4.2).

Drafted and self-hardened without a separate multi-turn CLARIFY interview, matching every prior spec's precedent.

---

## 1. Goal

FEATURES_BACKLOG.md's FEAT-051 entry: *"Select teacher → add subject+class pairs; class-master toggle auto-pins P1 all days."* (Req 3.) SPEC.md §5a: *"Flow: select a teacher (dropdown) → assign their 5–6 compulsory subject+class-section pairs (e.g. Islamiat 6-A). Repeat per teacher until the grid fills. As each assignment lands, live validation flags any clash immediately."* *"Class-master handling. When a teacher is set as master of a class-section (`class_masters` row), the builder auto-reserves and pins period 1 on all 5 days for that class to the master's subject, and `check_class_master_locks` enforces it thereafter."*

**The concrete gap this spec closes: nothing built so far can create a brand-new *regular* assignment.** FEAT-041 (`reassign`) changes an *existing* row's subject/teacher; FEAT-043 (`set_split_regular`) replaces an existing period's rows; FEAT-042's `fill_tukra` inserts a row, but only a tukra one. The builder's entire purpose — filling a fresh, empty timetable one compulsory subject at a time — needs a regular-slot `INSERT` that no earlier P4 spec defined, because none of them needed it. §2.2/§2.3 define it here, the same way FEAT-050.md introduced `compute_status_summary` as its own supporting function when nothing upstream had already provided one. SPEC.md §5d additionally names `set_class_master(db, teacher_id, class_section_id, subject_id)` explicitly (*"creates the P1 lock"*) without assigning it a P4 feature number of its own — FEAT-051's own backlog entry (*"Class-master sets P1 lock"*) is where it belongs, §2.4.

---

## 2. Functional Requirements

### 2.1 Builder screen — `timetable/ui/builder.py`

```python
def build_builder_screen(page: ft.Page, db: sqlite3.Connection) -> ft.Control:
    """FEAT-051.md §2.1. Teacher dropdown (active=1 teachers only, per
    SPEC.md §5a's own framing of an ongoing build-out -- an inactive
    teacher is reactivated first, FEAT-045.reactivate_teacher, not
    assigned new work directly from here) -> class-section dropdown ->
    subject dropdown (both canonical-id pickers, never free text,
    CLAUDE.md law 4.4) -> 'Add' button calling auto_place_weekly (§2.3)
    -> immediate re-render of FEAT-050's grid/status bar showing the
    freshly-landed assignment and any violation it introduced. A
    class-master checkbox (§2.4) sits alongside the class-section/
    subject pickers, not as a separate screen."""
```

Every dropdown is populated from the same canonical tables `views.py`/`operations.py` already query elsewhere (`teachers`, `class_sections`, `subjects`) — no new lookup query shape invented for this screen alone.

### 2.2 `place_assignment(db, class_section_id, day, period, teacher_id, subject_id) -> int`

```python
def place_assignment(
    db: sqlite3.Connection, class_section_id: int, day: int, period: int, teacher_id: int, subject_id: int
) -> int:
    """FEAT-051.md §2.2. INSERTs a new slot_type='regular' row at a
    currently-open cell -- the one-day-at-a-time primitive
    auto_place_weekly (§2.3) calls five times. Commit verb; no
    preview_place_assignment counterpart. SPEC.md §5a's own words --
    'As each assignment lands, live validation flags any clash
    immediately' -- describe validating AFTER landing, not previewing
    before landing, unlike reassign/start_move/reassign_all: there is
    nothing to lose by committing a genuinely new fact into a genuinely
    empty cell, unlike overwriting something that already meant
    something (FEAT-042.md §2.6's identical 'no bespoke preview needed'
    resolution applies for the same underlying reason -- SPEC.md names
    no preview_ counterpart for this operation either)."""
    existing = db.execute(
        "SELECT id FROM assignments WHERE class_section_id = ? AND day = ? AND period = ?",
        (class_section_id, day, period),
    ).fetchone()
    if existing is not None:
        raise ValueError(f"Cell is already filled (assignment id={existing[0]})")
    cur = db.execute(
        "INSERT INTO assignments "
        "(teacher_id, class_section_id, day, period, slot_type, subject_id, group_type) "
        "VALUES (?, ?, ?, ?, 'regular', ?, 'single')",
        (teacher_id, class_section_id, day, period, subject_id),
    )
    db.commit()
    return cur.lastrowid
```

### 2.3 `auto_place_weekly(db, class_section_id, subject_id, teacher_id) -> list[int]`

SPEC.md §5a's *"assign their 5–6 compulsory subject+class-section pairs"* describes one weekly commitment per pair, not five separate manual cell clicks — this spec resolves the ergonomic gap between that sentence and `place_assignment`'s single-day grain:

```python
def auto_place_weekly(
    db: sqlite3.Connection, class_section_id: int, subject_id: int, teacher_id: int
) -> list[int]:
    """FEAT-051.md §2.3. For each of the 5 days, places one row into the
    first (lowest-numbered) currently-empty period for that day -- but
    only on a day whose regular quota isn't already met (FEAT-045.md
    §2.5's exact 'uncovered regular slot' category, reused by
    definition, not reimplemented: an empty cell chosen while that day's
    regular count is below capacity is a regular gap by FEAT-045's own
    partition rule, never a would-be tukra slot). Raises ValueError,
    with no partial mutation, if any of the 5 days has no such gap
    available (that day's compulsory-subject quota is already full)."""
    capacity = db.execute(
        "SELECT capacity FROM class_sections WHERE id = ?", (class_section_id,)
    ).fetchone()[0]
    targets: list[tuple[int, int]] = []  # (day, period) pairs, computed before any mutation
    for day in DAYS:
        regular_count = db.execute(
            "SELECT COUNT(*) FROM assignments WHERE class_section_id = ? AND day = ? AND slot_type = 'regular'",
            (class_section_id, day),
        ).fetchone()[0]
        if regular_count >= capacity:
            raise ValueError(f"Day {day}: regular capacity ({capacity}) already filled for class_section_id={class_section_id}")
        filled_periods = {
            p
            for (p,) in db.execute(
                "SELECT period FROM assignments WHERE class_section_id = ? AND day = ?",
                (class_section_id, day),
            ).fetchall()
        }
        open_period = next(p for p in PERIODS if p not in filled_periods)
        targets.append((day, open_period))
    return [place_assignment(db, class_section_id, day, period, teacher_id, subject_id) for day, period in targets]
```

**All 5 target cells are computed *before* any `place_assignment` call** — a mid-loop failure on day 3 would otherwise leave days 1–2 committed and days 3–5 untouched, a partial, confusing state for what SPEC.md frames as a single "add this pair" action. Pre-computing every target and only then inserting means the *only* way this function raises is the capacity check (evaluated per day, before any insert anywhere) — by the time the insert loop runs, every target is already known-good. **This is not, and does not need to be, a `PendingSession`-wrapped atomic operation** — each `place_assignment` targets a cell nothing else has touched (verified by the pre-computed `filled_periods` snapshot), so there is no cross-row dependency an interrupted commit could leave inconsistent the way `set_split_regular`'s replace-then-insert (FEAT-043.md §2.1) or `remove_teacher`'s four-step sequence (FEAT-045.md §2.2) both have; five independent single-row commits achieve the identical end state a single wrapped transaction would.

### 2.4 `set_class_master(db, teacher_id, class_section_id, subject_id) -> None`

SPEC.md §5d, verbatim: *"creates the P1 lock."* §5a: *"the builder auto-reserves and pins period 1 on all 5 days for that class to the master's subject, and `check_class_master_locks` enforces it thereafter."*

```python
def set_class_master(db: sqlite3.Connection, teacher_id: int, class_section_id: int, subject_id: int) -> None:
    """SPEC.md §5a/§5d / FEAT-051.md §2.4. Creates the class_masters row
    AND places all 5 of period 1's rows in the same call -- 'auto-
    reserves and pins... in the builder' describes one combined action,
    not a class_masters INSERT the builder must separately remember to
    follow up with 5 manual placements for. Validates every one of the
    5 period-1 cells is empty and that this class_section has no master
    yet BEFORE any mutation (mirrors §2.3's 'compute every target before
    inserting any' discipline)."""
    if db.execute(
        "SELECT id FROM class_masters WHERE class_section_id = ?", (class_section_id,)
    ).fetchone():
        raise ValueError(f"class_section_id={class_section_id} already has a class master")
    for day in DAYS:
        if db.execute(
            "SELECT id FROM assignments WHERE class_section_id = ? AND day = ? AND period = 1",
            (class_section_id, day),
        ).fetchone():
            raise ValueError(f"Day {day} period 1 is already filled for class_section_id={class_section_id}")
    db.execute(
        "INSERT INTO class_masters (teacher_id, class_section_id, subject_id) VALUES (?, ?, ?)",
        (teacher_id, class_section_id, subject_id),
    )
    for day in DAYS:
        db.execute(
            "INSERT INTO assignments "
            "(teacher_id, class_section_id, day, period, slot_type, subject_id, group_type) "
            "VALUES (?, ?, ?, 1, 'regular', ?, 'single')",
            (teacher_id, class_section_id, day, subject_id),
        )
    db.commit()
```

**Resolved: `set_class_master` requires all 5 period-1 cells to be empty first, rather than overwriting whatever is already there.** This spec is specifically the *builder's* class-master action — filling a fresh timetable, where period 1 is presumably still open when the master is designated (SPEC.md §5a's own ordering: the toggle is set *as part of* guided building, not as a later correction to an already-fully-built grid). Retroactively *converting* an already-filled period 1 to a new master is a different, riskier operation (it would silently displace whatever was there, exactly the kind of silent overwrite `reassign`/`start_move`'s preview-first pattern exists to guard against) — out of scope here (§6); a caller needing that clears the 5 cells via `reassign`/chain-move first, then calls this function against the now-empty cells.

---

## 3. Interaction Flow (manual-QA framing)

1. User selects a teacher from the dropdown.
2. User selects a class-section and subject, clicks "Add" → `auto_place_weekly` runs; grid (FEAT-050) re-renders showing the 5 new cells; status bar's `assigned_count` increases by 5 (or the call raises visibly if a day's quota is already full — surfaced as a snackbar/error text, not a silent no-op).
3. User repeats step 2 for the same teacher's remaining 4–5 compulsory pairs, then selects a new teacher and repeats.
4. At any point, the user may check the "class master" box for a (teacher, class-section, subject) triple instead of using "Add" → `set_class_master` runs instead of `auto_place_weekly`; the grid shows the new period-1 lock across all 5 days, visually marked (per SPEC.md §5a: *"visually marked as locked"* — the actual grey-lock rendering is shared with FEAT-044/055's own locked-cell treatment, not re-invented here).
5. Live validation (the status bar, and eventually FEAT-052's fuller panel) reflects the true, current state after every add — never a preview the user must separately approve, consistent with §2.2's resolution.

---

## 4. Acceptance Criteria — `place_assignment`, `auto_place_weekly`, `set_class_master` (the pure, testable units)

**`place_assignment`:**
- [ ] Inserts exactly one `slot_type='regular'` row with the given fields.
- [ ] Raises `ValueError` on an already-filled cell, no mutation.

**`auto_place_weekly`:**
- [ ] Places exactly 5 rows, one per day, each at that day's lowest-numbered open period.
- [ ] Skips periods already filled by other subjects that day (does not assume periods 1..N are contiguous).
- [ ] A day whose regular capacity is already met raises `ValueError`, and **no row is inserted for any of the 5 days**, including days that individually had room — the concrete proof of the "compute every target before inserting any" claim (§2.3).
- [ ] Two calls for two different subjects on the same class-section correctly avoid each other's placed periods (proven by calling it twice in sequence and checking no cell collision).

**`set_class_master`:**
- [ ] Creates the `class_masters` row and all 5 period-1 `assignments` rows in one call.
- [ ] `check_class_master_locks` (FEAT-014, unmodified) reports zero violations for that class-section immediately afterward.
- [ ] Raises `ValueError`, no mutation, if the class-section already has a master.
- [ ] Raises `ValueError`, no mutation (verified: **zero** of the 5 cells inserted, not a partial 1–4), if *any* of the 5 period-1 cells is already filled — the same "all targets validated before any insert" discipline as `auto_place_weekly`.

Test naming per CLAUDE.md §5/§6 convention: `test_place_assignment_inserts_regular_row`, `test_place_assignment_occupied_cell_raises`, `test_auto_place_weekly_places_five_rows_lowest_open_period`, `test_auto_place_weekly_skips_already_filled_periods`, `test_auto_place_weekly_capacity_met_day_raises_no_partial_insert`, `test_auto_place_weekly_two_subjects_no_collision`, `test_set_class_master_creates_row_and_five_p1_rows`, `test_set_class_master_check_class_master_locks_clean_after`, `test_set_class_master_existing_master_raises_no_mutation`, `test_set_class_master_occupied_p1_cell_raises_no_partial_insert`.

---

## 5. Manual QA Checklist (the screen itself)

- [ ] Building a full 18-class-section, 27-teacher timetable from an empty DB via this screen alone reaches the golden fixture's zero-violation state (the concrete end-to-end proof that the builder is sufficient to construct the real, existing golden fixture by hand through the UI, not just via `tests/golden_fixture.py`'s direct DB construction).
- [ ] The class-master checkbox is visually distinct from the ordinary "Add" flow and clearly communicates which subject the master will teach at P1.
- [ ] Attempting to add an already-full class-section's 6th compulsory subject shows a clear, non-crashing error.
- [ ] Locked (class-master) cells render visibly differently from ordinary cells immediately after `set_class_master` runs, without requiring a manual grid refresh.
- [ ] Teacher dropdown excludes inactive teachers; there is a visible path (even if it just says "reactivate first") for why a departed teacher doesn't appear.

---

## 6. Out-of-Scope

- **Editing an already-placed assignment** — `reassign` (FEAT-041), surfaced through FEAT-052's cell-edit screen, not this one.
- **Split-regular construction** — `set_split_regular` (FEAT-043), a distinct builder action SPEC.md §5a separately describes; this spec's `auto_place_weekly` always assigns one uniform (teacher, subject) pair across all 5 days, never a partition.
- **Retroactively converting an already-filled period 1 into a class-master lock** — §2.4's explicit scope line; use `reassign`/chain-move to clear the cells first.
- **Tukra filling** — FEAT-042's own screen surface (not yet specced as a P5 feature on its own, likely folded into FEAT-055's teacher management panel or a dedicated future addition; this spec's builder is compulsory-subject-only, matching SPEC.md §5a's own "5-6 compulsory subject+class-section pairs" framing, tukry explicitly being the *non*-compulsory extras, MY_REQUIREMENTS §D.7).
- **Elective block creation** — FEAT-054.
- **Live validation panel** (the fuller breakdown beyond the status bar's 3-number summary) — FEAT-052.

---

## 7. Open Questions

1. **Whether `auto_place_weekly` should let the caller specify particular periods per day** (rather than always taking "the lowest open one") for cases where a teacher/school has a period preference. Resolved against for now — SPEC.md §5a describes the builder as filling the grid without period-level micromanagement (*"Repeat per teacher until the grid fills"*), and a user wanting a *specific* period for a specific day already has the plain `place_assignment` primitive (or, once placed, `reassign`/chain-move) available; `auto_place_weekly` stays the convenience path, not the only path.
2. **Whether `set_class_master` should accept `subject_id=None`** to reserve the P1 lock's *teacher* first and decide the exact subject later. Resolved against — `class_masters.subject_id` is `NOT NULL` in the schema (`timetable/db.py`), and `check_class_master_locks` needs a concrete subject to check the P1 rows against from the moment the lock exists; a two-step "reserve, then fill in the subject" flow would require the schema itself to support a temporarily-null subject, which it deliberately does not.

---

## Cross-References to Authoritative Docs

- **CLAUDE.md law 4.2:** pure core, thin UI — the reason `place_assignment`/`auto_place_weekly`/`set_class_master` live in `timetable/operations.py`, not `ui/builder.py`, mirroring FEAT-050.md §2.3's identical placement reasoning for `compute_status_summary`.
- **CLAUDE.md law 4.4:** canonical IDs, never free text — the reason every builder dropdown selects an id, never accepts typed text (teacher/class-section/subject).
- **CLAUDE.md domain invariant #3:** "A class master holds period 1 on all 5 days" — the literal outcome `set_class_master` constructs in one call.
- **CLAUDE.md §6:** UI exercised manually — the reason §4/§5 are split into pytest-worthy pure functions vs. a manual checklist.
- **`docs/specs/FEAT-042.md` §2.6:** the "no bespoke preview wrapper, SPEC.md names none, nothing to lose by committing a genuinely new fact" resolution, applied identically to `place_assignment`/`auto_place_weekly` here.
- **`docs/specs/FEAT-043.md` §2.1:** the "compute every target before mutating any" discipline, mirrored by `auto_place_weekly`/`set_class_master`'s pre-validation-then-insert structure.
- **`docs/specs/FEAT-045.md` §2.5:** the exact "uncovered regular slot" (regular-gap) category `auto_place_weekly` reuses by definition, not reimplementation.
- **`docs/specs/FEAT-050.md` §2.3:** the "pure helper lives outside `ui/`" precedent this spec's `place_assignment`/`auto_place_weekly`/`set_class_master` placement follows.
- **SPEC.md §5a, §5d:** the authoritative builder-flow description and `set_class_master`'s named signature this spec elaborates.
- **FEATURES_BACKLOG.md FEAT-051 entry:** the authoritative scope line and dependency graph this spec sits inside.

---

**End of FEAT-051 Spec**
