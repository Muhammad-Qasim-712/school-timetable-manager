# FEAT-054 — Elective Block Editor

**Phase:** P5 (Flet UI)
**Feature:** FEAT-054 (`timetable/ui/elective_editor.py`; supporting pure operations `create_elective_block`, `edit_elective_block`, `preview_move_block`, `move_block` in `timetable/operations.py`)
**Upstream deps:** FEAT-050 (app shell), FEAT-015 (`check_block_integrity`, the validator this editor's output must satisfy).
**Downstream gates:** none within P5 depends on this screen; it is a self-contained, occasional-use editor (grade 9/10 blocks are set up rarely, not edited every session).

CLAUDE.md §6's UI carve-out applies: manual QA checklist (§5) for the screen, real pytest acceptance criteria (§4) for the pure operations (§2.2–§2.4), which live in `timetable/operations.py`, not `ui/` (CLAUDE.md law 4.2).

Drafted and self-hardened without a separate multi-turn CLARIFY interview, matching every prior spec's precedent.

---

## 1. Goal

FEATURES_BACKLOG.md's FEAT-054 entry: *"Pick grade → shared period → Computer + Bio teacher/room; move as one unit."* (Req 1.) Functional goals: *"Create/edit 9 & 10 blocks. `move_block` relocates both teachers + both sections."* MY_REQUIREMENTS §1, the original request: *"Biology and Computer of both sections of 9th and 10th are placed in a single period: Computer students move into one section and Biology students move into the second classroom... We have to change the period of the Computer teacher... and we also have to move the Biology teacher's period as well. I want this feature to be prominent in the project."* SPEC.md §5d: *"`move_block(db, block_id, new_day, new_period)` — relocates both teachers + both sections at once (also runs through preview)."*

**What this spec resolves that isn't spelled out elsewhere: which subject each side of a block actually teaches, and how `move_block`'s "also runs through preview" interacts with `PendingSession`'s `assignments`-only `stage()` method** (FEAT-040.md §2.1) when the operation also needs to update `elective_blocks.day`/`.period` — a table `PendingSession` was never built to touch.

---

## 2. Functional Requirements

### 2.1 The editor screen — `timetable/ui/elective_editor.py`

```python
def build_elective_editor(page: ft.Page, db: sqlite3.Connection) -> ft.Control:
    """FEAT-054.md §2.1. Grade dropdown (any grade with exactly 2
    class-sections, §2.2's own validation restated at the UI layer so an
    invalid grade never even appears as a choice) -> day/period pickers
    -> Computer-teacher + Computer-room dropdowns -> Biology-teacher +
    Biology-room dropdowns -> Create (§2.2) or, for an existing block,
    Edit (§2.3) / Move (§2.4). All canonical-id dropdowns (CLAUDE.md law
    4.4) -- no free text anywhere in this screen."""
```

### 2.2 `create_elective_block(db, grade, day, period, computer_teacher_id, bio_teacher_id, computer_room_id, bio_room_id) -> int`

```python
def create_elective_block(
    db: sqlite3.Connection,
    grade: str,
    day: int,
    period: int,
    computer_teacher_id: int,
    bio_teacher_id: int,
    computer_room_id: int,
    bio_room_id: int,
) -> int:
    """SPEC.md §5d / FEAT-054.md §2.2. Creates the elective_blocks row
    AND both participating assignments rows in one call -- mirroring
    FEAT-051.md §2.4's set_class_master precedent of 'one combined
    action,' not a row the caller must separately remember to follow up
    on. Subject identity (Computer/Biology) is NOT a caller-supplied
    parameter -- resolved by canonical_name lookup (§2.2's own
    resolution below), since the two subjects are a fixed domain fact,
    not a per-block choice (MY_REQUIREMENTS §1 never describes a block
    with any other subject pairing). Validates before mutating, mirroring
    FEAT-043.md §2.1/FEAT-051.md §2.3's 'compute every target before
    inserting any' discipline."""
    sections = db.execute(
        "SELECT id FROM class_sections WHERE grade = ?", (grade,)
    ).fetchall()
    if len(sections) != 2:
        raise ValueError(f"grade={grade!r} has {len(sections)} class-sections; an elective block requires exactly 2")
    if computer_room_id == bio_room_id:
        raise ValueError("computer_room_id and bio_room_id must be the two distinct sections of this grade")
    if {computer_room_id, bio_room_id} != {s for (s,) in sections}:
        raise ValueError("computer_room_id/bio_room_id must be exactly this grade's two class-sections")
    for room_id in (computer_room_id, bio_room_id):
        if db.execute(
            "SELECT id FROM assignments WHERE class_section_id = ? AND day = ? AND period = ?",
            (room_id, day, period),
        ).fetchone():
            raise ValueError(f"class_section_id={room_id} already has an assignment at day={day} period={period}")

    computer_subject_id = _lookup_subject_id(db, "Computer")
    bio_subject_id = _lookup_subject_id(db, "Biology")

    cur = db.execute(
        "INSERT INTO elective_blocks "
        "(grade, day, period, computer_teacher_id, bio_teacher_id, computer_room_id, bio_room_id) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (grade, day, period, computer_teacher_id, bio_teacher_id, computer_room_id, bio_room_id),
    )
    block_id = cur.lastrowid
    for teacher_id, room_id, subject_id in (
        (computer_teacher_id, computer_room_id, computer_subject_id),
        (bio_teacher_id, bio_room_id, bio_subject_id),
    ):
        db.execute(
            "INSERT INTO assignments "
            "(teacher_id, class_section_id, day, period, slot_type, subject_id, group_type, block_id) "
            "VALUES (?, ?, ?, ?, 'regular', ?, 'elective_block', ?)",
            (teacher_id, room_id, day, period, subject_id, block_id),
        )
    db.commit()
    return block_id


def _lookup_subject_id(db: sqlite3.Connection, canonical_name: str) -> int:
    row = db.execute(
        "SELECT id FROM subjects WHERE canonical_name = ?", (canonical_name,)
    ).fetchone()
    if row is None:
        raise ValueError(f"No subject with canonical_name={canonical_name!r} — seed data is missing it")
    return row[0]
```

**Resolved: the grade must have exactly 2 class-sections — not hardcoded to `grade IN ('9', '10')`.** `elective_blocks.grade` (`timetable/db.py`) is plain `TEXT NOT NULL` with no `CHECK` restricting its values, and multiple grades in the real seed happen to have two sections each (`P0_data_foundation.md`: grades 6–10 are *all* two-section). The actual structural requirement an elective block depends on is "exactly two rooms to split students between" (MY_REQUIREMENTS §1's own description), not "grade number is literally 9 or 10" — validating the real structural fact is more correct than hardcoding the two grades that happen to need this feature *today*, and costs nothing extra (CLAUDE.md: validate at the actual boundary, not an arbitrary proxy for it).

**Resolved: `Computer`/`Biology` subject ids are looked up by `canonical_name`, not passed as parameters.** SPEC.md's own phrasing (*"Computer + Bio teacher/room"*) never lists subject as a per-block choice — only which *teacher* and which *room* handle each fixed side. A missing "Computer"/"Biology" row in `subjects` is a genuine seed-data problem, correctly surfaced as a loud `ValueError`, not silently worked around.

### 2.3 `edit_elective_block(db, block_id, computer_teacher_id, bio_teacher_id, computer_room_id, bio_room_id) -> None`

**Resolved: a full replace, not a partial-field update — mirroring `set_split_regular`'s precedent (FEAT-043.md §2.1) exactly.** All four fields are required (not `Optional`); "editing" a block means resubmitting its complete Computer/Biology teacher-and-room assignment, day/period unchanged (moving day/period is `move_block`'s job, §2.4, kept as a separate, more carefully-gated operation since SPEC.md explicitly calls out *"also runs through preview"* for relocation specifically, not for a teacher/room swap).

```python
def edit_elective_block(
    db: sqlite3.Connection,
    block_id: int,
    computer_teacher_id: int,
    bio_teacher_id: int,
    computer_room_id: int,
    bio_room_id: int,
) -> None:
    """FEAT-054.md §2.3. Deletes the block's 2 existing assignments rows
    and re-inserts fresh ones with the new teacher/room values, keeping
    day/period/grade/subject unchanged -- the same 'replace, not patch'
    idiom as set_split_regular (FEAT-043.md §2.1). Commit verb; no
    preview_edit_elective_block -- SPEC.md names none, and (unlike
    move_block) there is no cross-cutting displacement risk a fixed-cell
    teacher/room swap could introduce beyond what preview_reassign-style
    'visibility not enforcement' already covers via the ordinary
    validate() mechanism, mirroring FEAT-042.md §2.6/FEAT-051.md §2.2's
    identical resolution."""
    block = db.execute(
        "SELECT grade, day, period FROM elective_blocks WHERE id = ?", (block_id,)
    ).fetchone()
    if block is None:
        raise ValueError(f"No elective block with id={block_id}")
    grade, day, period = block
    if computer_room_id == bio_room_id:
        raise ValueError("computer_room_id and bio_room_id must differ")
    computer_subject_id = _lookup_subject_id(db, "Computer")
    bio_subject_id = _lookup_subject_id(db, "Biology")

    db.execute("DELETE FROM assignments WHERE block_id = ?", (block_id,))
    db.execute(
        "UPDATE elective_blocks SET computer_teacher_id = ?, bio_teacher_id = ?, "
        "computer_room_id = ?, bio_room_id = ? WHERE id = ?",
        (computer_teacher_id, bio_teacher_id, computer_room_id, bio_room_id, block_id),
    )
    for teacher_id, room_id, subject_id in (
        (computer_teacher_id, computer_room_id, computer_subject_id),
        (bio_teacher_id, bio_room_id, bio_subject_id),
    ):
        db.execute(
            "INSERT INTO assignments "
            "(teacher_id, class_section_id, day, period, slot_type, subject_id, group_type, block_id) "
            "VALUES (?, ?, ?, ?, 'regular', ?, 'elective_block', ?)",
            (teacher_id, room_id, day, period, subject_id, block_id),
        )
    db.commit()
```

### 2.4 `preview_move_block` / `move_block(db, block_id, new_day, new_period)`

SPEC.md §5d, verbatim: *"relocates both teachers + both sections at once (also runs through preview)."* — the second FEAT-054 operation, alongside `reassign_all` (FEAT-045.md §2.4), whose own SPEC.md text explicitly names the preview step, unlike `create_elective_block`/`edit_elective_block` above.

```python
def preview_move_block(db: sqlite3.Connection, block_id: int, new_day: int, new_period: int) -> list[Violation]:
    session = open_pending_session(db)
    _stage_block_move(session, block_id, new_day, new_period)
    violations = session.validate()
    session.cancel()
    return violations


def move_block(db: sqlite3.Connection, block_id: int, new_day: int, new_period: int) -> None:
    session = open_pending_session(db)
    _stage_block_move(session, block_id, new_day, new_period)
    session.commit()


def _stage_block_move(session: PendingSession, block_id: int, new_day: int, new_period: int) -> None:
    """FEAT-054.md §2.4. Extends PendingSession usage beyond stage()'s
    own assignments-only scope (FEAT-040.md §2.1): the elective_blocks
    row's own day/period columns are updated by executing directly
    against session.db (the same live, uncommitted connection stage()
    itself uses internally) -- session.db is a plain, public dataclass
    field (FEAT-040.md §2.1), not a hidden implementation detail, so a
    caller needing to touch a table stage() doesn't cover is expected to
    use it directly, with validate()/commit()/cancel() then applying
    uniformly to everything staged this way, not only to stage()'s own
    calls."""
    block = session.db.execute(
        "SELECT computer_room_id, bio_room_id FROM elective_blocks WHERE id = ?", (block_id,)
    ).fetchone()
    if block is None:
        raise ValueError(f"No elective block with id={block_id}")
    for room_id in block:
        if room_id is None:
            continue
        row = session.db.execute(
            "SELECT id FROM assignments WHERE class_section_id = ? AND block_id = ?",
            (room_id, block_id),
        ).fetchone()
        if row is not None:
            session.stage(row[0], day=new_day, period=new_period)
    session.db.execute(
        "UPDATE elective_blocks SET day = ?, period = ? WHERE id = ?", (new_day, new_period, block_id)
    )
```

**Resolved: `move_block` is not a cascade — unlike FEAT-044's chain-move, it never asks "where should the displaced row go?" if the target cells are already occupied.** SPEC.md §5d describes `move_block` as a plain relocate-and-preview operation, with no cascade/displacement language anywhere (contrast SPEC.md §5c's explicit *"a cascade... prompts: where should the displaced assignment go?"* for chain-move specifically). If either target cell already holds an unrelated assignment, that collision is a real, visible `VIOLATION_DOUBLE_BOOKED_CELL`/`VIOLATION_TEACHER_CLASH` in `preview_move_block`'s returned list — the user either picks a different target or resolves the existing occupant separately (via `reassign` or FEAT-044's own chain-move) before committing this move. Building a second, block-specific cascade engine here would duplicate FEAT-044's own machinery for a case SPEC.md never asks this operation to handle.

**A `NULL` room (`check_block_integrity`'s own "incomplete block" state) is skipped, not treated as an error** — `_stage_block_move`'s `if room_id is None: continue` lets an incomplete block still have its `day`/`period` relocated (e.g., while the second room is still being decided) without requiring both rooms to already be set.

---

## 3. Interaction Flow (manual-QA framing)

1. User opens the elective editor, picks a grade with two sections, a day/period, and both sides' teacher+room → **Create** → `create_elective_block` runs; grid/status bar refresh showing both new cells.
2. To change personnel/rooms without moving the slot, user reopens the same block, changes any of the four fields, clicks **Save** → `edit_elective_block` replaces both sides in one call.
3. To relocate the whole block, user picks a new day/period and clicks **Move** → live preview (mirroring FEAT-052's dropdown-triggered preview pattern) shows `preview_move_block`'s violations as the target changes → **Apply** commits via `move_block`; **Cancel** simply discards (no explicit revert needed, `preview_move_block` always rolls back, mirroring FEAT-041.md §3.1/FEAT-052.md §2.2's identical reasoning).

---

## 4. Acceptance Criteria — `create_elective_block`, `edit_elective_block`, `preview_move_block`/`move_block`

**`create_elective_block`:**
- [ ] Creates one `elective_blocks` row and exactly two `assignments` rows (`group_type='elective_block'`, correct `block_id`, correct `subject_id` per side via `canonical_name` lookup).
- [ ] `check_block_integrity` (FEAT-015, unmodified) reports zero violations for the new block immediately afterward.
- [ ] A grade without exactly 2 class-sections raises `ValueError`, no mutation.
- [ ] `computer_room_id == bio_room_id` raises `ValueError`, no mutation.
- [ ] A room already occupied at the target day/period raises `ValueError`, no mutation — verified for **both** the "computer room occupied" and "bio room occupied" cases independently.
- [ ] A missing `"Computer"`/`"Biology"` subject row raises `ValueError` before any `INSERT`.

**`edit_elective_block`:**
- [ ] Replaces both `assignments` rows and updates `elective_blocks`'s teacher/room columns; `day`/`period`/`grade` unchanged.
- [ ] `check_block_integrity` reports zero violations afterward.
- [ ] Nonexistent `block_id` raises `ValueError`, no mutation.
- [ ] `computer_room_id == bio_room_id` raises `ValueError`, no mutation.

**`preview_move_block` / `move_block`:**
- [ ] `preview_move_block` never commits (fresh `SELECT` on both `elective_blocks.day`/`.period` and both assignment rows shows pre-call values after the call).
- [ ] `move_block` relocates both assignment rows and the `elective_blocks` row's `day`/`period` together, atomically (a fresh-connection durability check, mirroring FEAT-040.md's own commit-durability criterion).
- [ ] A target cell collision (real fixture: an unrelated assignment already at the new day/period for one room) is visible in `preview_move_block`'s violations and does **not** block `move_block` from committing anyway (visibility, not enforcement, per §2.4's resolved posture) — the concrete proof this is intentionally *not* a chain-move.
- [ ] Moving a block with one `NULL` room only relocates the existing side; no error from the missing side.
- [ ] Nonexistent `block_id` raises `ValueError` for both functions, no mutation.

Test naming per CLAUDE.md §5/§6 convention: `test_create_elective_block_inserts_block_and_two_assignments`, `test_create_elective_block_clean_under_check_block_integrity`, `test_create_elective_block_wrong_section_count_raises`, `test_create_elective_block_same_room_twice_raises`, `test_create_elective_block_occupied_computer_room_raises_no_mutation`, `test_create_elective_block_occupied_bio_room_raises_no_mutation`, `test_create_elective_block_missing_subject_raises`, `test_edit_elective_block_replaces_both_sides_keeps_day_period`, `test_edit_elective_block_clean_under_check_block_integrity`, `test_edit_elective_block_nonexistent_raises`, `test_edit_elective_block_same_room_twice_raises`, `test_preview_move_block_never_commits`, `test_move_block_relocates_both_sides_atomically_durable`, `test_move_block_target_collision_visible_not_blocking`, `test_move_block_null_room_relocates_existing_side_only`, `test_move_block_nonexistent_raises`.

---

## 5. Manual QA Checklist (the screen itself)

- [ ] Grade dropdown only offers grades with exactly two class-sections.
- [ ] All fields are dropdowns/pickers; no free-text entry anywhere.
- [ ] Creating a block immediately shows the combined cell correctly in both class-view (both sections, identical combined text, FEAT-020.md §4.3) and teacher-view (each side's own subject only) once the grid refreshes.
- [ ] Editing an existing block pre-populates the dialog with its current teacher/room values.
- [ ] Moving a block into an occupied cell shows the resulting clash clearly before Apply, without silently blocking or silently proceeding unannounced.

---

## 6. Out-of-Scope

- **Chain-of-clashes resolution for `move_block`'s target collisions** — §2.4; use FEAT-044's chain-move separately if the target needs clearing first.
- **Deleting an elective block entirely** (reverting a grade to no elective split) — not named by SPEC.md/backlog; would need its own explicit spec if ever requested.
- **The general grid/cell-edit screens** — FEAT-050/052; this editor is a dedicated, block-specific surface.
- **Choosing which students go to which room** — outside this app's scope entirely (MY_REQUIREMENTS §1 is about teacher/period/room scheduling, not student enrollment).

---

## 7. Open Questions

1. **Whether `edit_elective_block` should support changing only one side** (e.g. swap just the Biology teacher, leave Computer untouched) rather than requiring all four fields every time. Resolved toward "require all four" for now, consistent with `set_split_regular`'s replace-semantics precedent (FEAT-043.md §2.1) — the UI (§2.1) can still pre-populate current values so an unchanged field is simply resubmitted as-is, giving the same practical experience as a partial update without a second code path.
2. **Whether a grade could ever legitimately need *more* than one elective block** (FEAT-020.md §8 Q4's own flagged `elective_blocks` `UNIQUE(grade)` gap). Not specially handled here — `create_elective_block` does not check for an existing block on the same grade before creating another; if this is ever a real, intentional scenario, both blocks render correctly per FEAT-020.md §2.7/§3's already-established multi-block handling. If it is instead always a mistake, the missing `UNIQUE(grade)` constraint remains the same open, unresolved schema question FEAT-020.md already flagged — not re-litigated here.

---

## Cross-References to Authoritative Docs

- **CLAUDE.md law 4.4:** canonical IDs, never free text — every field in this editor is a dropdown.
- **CLAUDE.md law 4.2:** pure core, thin UI — the reason `create_elective_block`/`edit_elective_block`/`preview_move_block`/`move_block` live in `timetable/operations.py`, not `ui/`.
- **`docs/specs/FEAT-040.md` §2.1:** `PendingSession`'s `stage`/`validate`/`commit`/`cancel` contract and its public `db` field — the latter is exactly what `_stage_block_move` relies on to reach `elective_blocks`, a table `stage()` itself never touches.
- **`docs/specs/FEAT-043.md` §2.1:** the "replace, not patch" idiom `edit_elective_block` mirrors exactly.
- **`docs/specs/FEAT-044.md` §1, §5:** the chain-move cascade this spec's `move_block` deliberately does *not* replicate, cited directly as the reason a target-cell collision is visible-but-not-blocking here.
- **`docs/specs/FEAT-045.md` §2.4:** the `preview_*`/commit-verb pair pattern, applied identically to `move_block` because SPEC.md's own text names the preview step explicitly for this operation too.
- **`docs/specs/FEAT-015.md` / `timetable/validation.py` `check_block_integrity`:** the validator every acceptance criterion here checks against, unmodified.
- **SPEC.md §5d:** the authoritative `move_block` signature and description this spec elaborates.
- **MY_REQUIREMENTS.md §1:** the original, "prominent feature" request this spec closes.
- **FEATURES_BACKLOG.md FEAT-054 entry:** the authoritative scope line and dependency graph this spec sits inside.

---

**End of FEAT-054 Spec**
