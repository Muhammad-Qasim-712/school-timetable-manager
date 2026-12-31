# FEAT-052 — Cell Edit + Subject-Change Preview + Validation Panel

**Phase:** P5 (Flet UI)
**Feature:** FEAT-052 (`timetable/ui/cell_edit.py`, `timetable/ui/validation_panel.py`; supporting pure function `resolve_violation_highlights` in `timetable/views.py`)
**Upstream deps:** FEAT-050 (grid becomes clickable), FEAT-041 (`preview_reassign`/`reassign`, wired here for the first time to an actual UI).
**Downstream gates:** none within P5 depends on this screen directly, but it is the first place a user can change an existing assignment without going through raw SQL/tests — the primary everyday-use surface SPEC.md §5b (Req 4) exists to serve.

CLAUDE.md §6's UI carve-out applies exactly as in FEAT-050/051: manual QA checklist (§5) for the screens, real pytest acceptance criteria (§4) for the one pure function this spec introduces (`resolve_violation_highlights`, §2.3), which — like `compute_status_summary` (FEAT-050) and `place_assignment`/`auto_place_weekly`/`set_class_master` (FEAT-051) — lives outside `ui/` per CLAUDE.md law 4.2.

Drafted and self-hardened without a separate multi-turn CLARIFY interview, matching every prior spec's precedent.

---

## 1. Goal

FEATURES_BACKLOG.md's FEAT-052 entry: *"Click cell → edit via canonical dropdowns; subject change shows clash preview; live validation panel with highlighted cells."* (Req 4.) Functional goals: *"Dropdown-only (no free typing) for teacher/subject. Preview + Apply/Cancel. Violations highlighted."* SPEC.md §7: *"Click a cell to edit; teacher and subject chosen from dropdowns (canonical ids only). Subject-change shows a preview of resulting clashes with Apply / Cancel."* *"Live validation panel listing clashes / vacancies / count mismatches / master-lock breaks; offending cells highlighted."*

**The concrete gap this spec closes: no earlier spec ever mapped a `Violation`'s `refs` field back to an actual, highlightable grid cell.** `Violation.refs` (`timetable/models.py`) is a bare `list[int]`, and — checked directly against every `check_*` function's own construction in `timetable/validation.py` — its *meaning* (a `class_section_id`? an `assignments.id`? an `elective_blocks.id`?) differs by violation `kind`, sometimes even by branch within one function, and is never tagged on the `Violation` object itself. §2.3 resolves this with a verified, per-kind dispatch, not a guess.

---

## 2. Functional Requirements

### 2.1 Cell click → edit dialog — `timetable/ui/cell_edit.py`

```python
def open_cell_edit_dialog(page: ft.Page, db: sqlite3.Connection, class_section_id: int, day: int, period: int) -> None:
    """FEAT-052.md §2.1. Looks up every assignments row at this exact
    cell. Zero rows: not this spec's flow (§6 -- an open cell is FEAT-051's
    place_assignment or FEAT-053's picker, not an 'edit'). One row: opens
    the single-row dialog (§2.2) directly. Two rows (combined_AB or
    elective_block pair, FEAT-041.md §3.5's own analysis): shows a short
    'which one?' chooser listing each row's current label, then opens
    §2.2 for whichever the user picks -- never edits both at once (no
    hidden fan-out, mirroring FEAT-041.md §3.5/FEAT-043.md §5's identical
    precedent)."""
```

### 2.2 The edit dialog itself — dropdown-only, live preview

```python
def build_reassign_dialog(page: ft.Page, db: sqlite3.Connection, assignment_id: int) -> ft.AlertDialog:
    """FEAT-052.md §2.2. Two dropdowns, pre-populated with the row's
    current teacher_id/subject_id: a teacher dropdown (all teachers,
    active or not -- editing an already-orphaned/inactive-teacher-held
    cell to hand it to someone real is a legitimate case, FEAT-041.md
    §4's 'sentinel row is reassignable' precedent) and a subject
    dropdown (all subjects). CLAUDE.md law 4.4: canonical ids only --
    neither field is ever a free-text entry here (a custom-label tukra's
    text fields are FEAT-042's rename_tukra flow, a related but separate
    action, §6)."""
```

**Live preview, not a separate "Preview" button.** Every dropdown `on_change` immediately calls `preview_reassign(db, assignment_id, **changed_fields)` (FEAT-041) and re-renders the dialog's violation list from the result — the user sees the consequence of *this specific candidate change* continuously as they adjust either dropdown, not only after a deliberate extra click. This matches SPEC.md §7's framing (*"Subject-change shows a preview of resulting clashes"*) as something that simply *is* the dialog's live state, not a gated step. Each `preview_reassign` call rolls back internally (FEAT-041.md §3.1) — the dialog never accumulates uncommitted state across dropdown changes; every call is a fresh, independent preview against the real, unchanged `db`.

**Apply / Cancel:**
- **Apply** calls `reassign(db, assignment_id, **changed_fields)` with the *currently selected* dropdown values (FEAT-041.md §3.2), closes the dialog, and triggers a full grid + status-bar + validation-panel refresh (FEAT-050's `compute_status_summary`, this spec's own panel, §2.3).
- **Cancel** simply closes the dialog. **No explicit revert call is needed** — every `preview_reassign` invocation already rolled back before returning (FEAT-041.md §3.1), so the DB was never mutated by anything the dialog did while open; "Cancel" is a true no-op at the data layer, exactly CLAUDE.md law 4.3's "cancel must leave the DB untouched" guarantee, inherited for free rather than re-implemented here.

### 2.3 Violation-to-cell resolution — `resolve_violation_highlights` (pure, lives in `timetable/views.py`)

**The one non-trivial, genuinely pure piece of this spec**, placed outside `ui/` for the same CLAUDE.md law 4.2 reason as FEAT-050/051's own supporting functions. Built from a dispatch table **verified directly against every `check_*` function's actual `refs=` construction in `timetable/validation.py`** (read in full while drafting this spec), not inferred or guessed:

| Violation kind | `refs` actually contains (verified) | Resolution |
|---|---|---|
| `VIOLATION_UNASSIGNED_CELL`, `VIOLATION_VACANCY`, `VIOLATION_SPLIT_REGULAR_GAP`, `VIOLATION_MASTER_LOCK_MISSING` | `class_section_id` (each element) | used directly |
| `VIOLATION_DOUBLE_BOOKED_CELL`, `VIOLATION_OPEN_SLOT`, `VIOLATION_SPLIT_REGULAR_OVERLAP`, `VIOLATION_TEACHER_CLASH`, `VIOLATION_MASTER_LOCK_WRONG_TEACHER` | `assignments.id` (each element) | resolved via one `SELECT class_section_id FROM assignments WHERE id IN (...)` |
| `VIOLATION_BLOCK_INTEGRITY` | `refs[0]` is **always** `elective_blocks.id` (every branch in `check_block_integrity` starts its `refs` list with `block_id`; the remaining elements vary in type across branches and are deliberately not interpreted) | resolved via `elective_blocks` → both `computer_room_id`/`bio_room_id` at that block's own `day`/`period` |
| `VIOLATION_COMPOSITION_MISMATCH`, `VIOLATION_COUNT_UNDER`, `VIOLATION_COUNT_OVER` | `[]`, or a bare `teacher_id` with no `day`/`period` at all | **not cell-highlightable** — shown in the panel as text only |

```python
@dataclass
class CellHighlight:
    class_section_id: int
    day: int
    period: Optional[int]  # None = highlight the whole day (VIOLATION_VACANCY is day-scoped, not cell-scoped)


_REF_IS_CLASS_SECTION_ID = {
    VIOLATION_UNASSIGNED_CELL,
    VIOLATION_VACANCY,
    VIOLATION_SPLIT_REGULAR_GAP,
    VIOLATION_MASTER_LOCK_MISSING,
}
_REF_IS_ASSIGNMENT_ID = {
    VIOLATION_DOUBLE_BOOKED_CELL,
    VIOLATION_OPEN_SLOT,
    VIOLATION_SPLIT_REGULAR_OVERLAP,
    VIOLATION_TEACHER_CLASH,
    VIOLATION_MASTER_LOCK_WRONG_TEACHER,
}
_NOT_CELL_HIGHLIGHTABLE = {VIOLATION_COMPOSITION_MISMATCH, VIOLATION_COUNT_UNDER, VIOLATION_COUNT_OVER}
# VIOLATION_BLOCK_INTEGRITY is handled as its own explicit branch below,
# not placed in either set above -- its refs[0] is always a block_id,
# a third, distinct ref-domain from either set.


def resolve_violation_highlights(db: sqlite3.Connection, violation: Violation) -> list[CellHighlight]:
    """FEAT-052.md §2.3. Deliberately NOT a generic, guess-the-type-of-
    each-int resolver -- ref values from different domains (class_section
    ids, assignment ids, elective_blocks ids, teacher ids) are small
    integers that could coincidentally collide across tables if
    interpreted under the wrong assumption. Unrecognized kinds fail open
    to an empty list rather than guessing or raising, so a future new
    Violation kind never crashes this panel merely by existing."""
    if violation.kind in _NOT_CELL_HIGHLIGHTABLE:
        return []
    if violation.kind == VIOLATION_BLOCK_INTEGRITY:
        block = db.execute(
            "SELECT day, period, computer_room_id, bio_room_id FROM elective_blocks WHERE id = ?",
            (violation.refs[0],),
        ).fetchone()
        if block is None:
            return []
        day, period, comp_room, bio_room = block
        return [
            CellHighlight(class_section_id=room, day=day, period=period)
            for room in (comp_room, bio_room)
            if room is not None
        ]
    if violation.kind in _REF_IS_CLASS_SECTION_ID:
        return [CellHighlight(cs_id, violation.day, violation.period) for cs_id in violation.refs]
    if violation.kind in _REF_IS_ASSIGNMENT_ID:
        placeholders = ",".join("?" * len(violation.refs))
        rows = db.execute(
            f"SELECT class_section_id FROM assignments WHERE id IN ({placeholders})", violation.refs
        ).fetchall()
        return [CellHighlight(cs_id, violation.day, violation.period) for (cs_id,) in rows]
    return []
```

### 2.4 Live validation panel — `timetable/ui/validation_panel.py`

```python
def build_validation_panel(page: ft.Page, db: sqlite3.Connection) -> ft.Control:
    """FEAT-052.md §2.4. run_all_validations(db) -> group_violations_by_kind
    (FEAT-016, both reused unmodified) -> one expandable section per kind
    -> one row per violation, its own .detail text plus a 'jump to cell'
    affordance built from resolve_violation_highlights (§2.3) when
    non-empty. Recomputed on the same refresh trigger as the grid/status
    bar (§2.2's Apply path, and any other P4 mutation this app eventually
    wires up) -- never a separately-cached copy (CLAUDE.md law 4.1)."""
```

This is the fuller counterpart to FEAT-050's terse 3-number status bar (SPEC.md §7 explicitly separates them: *"Conservation status bar (always visible)... Live validation panel listing clashes / vacancies / count mismatches / master-lock breaks"*) — every violation kind appears here, not only the two "clash" kinds the status bar summarizes (FEAT-050.md §2.3's own deliberate narrowness, restated: this panel is where the rest of the detail belongs).

---

## 3. Interaction Flow (manual-QA framing)

1. User clicks a filled cell in the grid → `open_cell_edit_dialog` resolves 1 or 2+ rows (§2.1).
2. Single row → dialog opens with current teacher/subject preselected.
3. User changes the subject dropdown → dialog's violation list updates immediately (live `preview_reassign` call, §2.2) — e.g., a new `VIOLATION_TEACHER_CLASH` appears if the newly-chosen teacher is already busy that slot.
4. User clicks **Apply** → `reassign` commits, dialog closes, grid/status-bar/validation-panel all refresh to reflect the real, now-changed state.
5. Alternatively, user clicks **Cancel** at any point → dialog closes, nothing changed (§2.2).
6. Independently of any dialog, the validation panel is always visible and current; clicking a violation with a resolvable highlight scrolls/flashes the grid to the implicated cell(s).

---

## 4. Acceptance Criteria — `resolve_violation_highlights` only (the one pure, testable unit)

- [ ] `VIOLATION_UNASSIGNED_CELL`/`VIOLATION_SPLIT_REGULAR_GAP`/`VIOLATION_MASTER_LOCK_MISSING`: each ref resolves to a `CellHighlight` with that exact `class_section_id`, `day`, `period` from the violation itself.
- [ ] `VIOLATION_VACANCY`: resolves with `period=None` (the violation itself carries no period — a whole-day condition, `timetable/validation.py`'s own `check_vacancies` construction, verified) — the panel must not fabricate a period this violation never claimed.
- [ ] `VIOLATION_DOUBLE_BOOKED_CELL`/`VIOLATION_SPLIT_REGULAR_OVERLAP`/`VIOLATION_TEACHER_CLASH`/`VIOLATION_MASTER_LOCK_WRONG_TEACHER`/`VIOLATION_OPEN_SLOT`: each assignment-id ref resolves to its row's actual `class_section_id`, via a real DB lookup (not assumed).
- [ ] A `VIOLATION_TEACHER_CLASH` with two refs (two assignment ids, two different class-sections, real fixture) resolves to **two** distinct `CellHighlight`s, one per implicated class-section — proves multi-ref resolution concretely, not just the single-ref case.
- [ ] `VIOLATION_BLOCK_INTEGRITY`: resolves to both `computer_room_id` and `bio_room_id` (real elective-block fixture) at the block's own `day`/`period`, ignoring whatever else `refs[1:]` happens to contain.
- [ ] `VIOLATION_BLOCK_INTEGRITY` with a `NULL` room (an incomplete block, `refs=[block_id]` only, `check_block_integrity`'s own "room not yet set" branch) resolves to **one** `CellHighlight`, not two, and does not crash on the missing room.
- [ ] `VIOLATION_COMPOSITION_MISMATCH`/`VIOLATION_COUNT_UNDER`/`VIOLATION_COUNT_OVER`: resolve to `[]`.
- [ ] A synthetic, deliberately-unrecognized `Violation.kind` string resolves to `[]` without raising — the concrete proof of the "fail open, never crash" claim.

Test naming per CLAUDE.md §5/§6 convention: `test_resolve_highlights_class_section_ref_kinds`, `test_resolve_highlights_vacancy_has_no_period`, `test_resolve_highlights_assignment_ref_kinds_lookup_real_class_section`, `test_resolve_highlights_teacher_clash_two_refs_two_highlights`, `test_resolve_highlights_block_integrity_both_rooms`, `test_resolve_highlights_block_integrity_incomplete_block_one_room`, `test_resolve_highlights_non_cell_kinds_return_empty`, `test_resolve_highlights_unrecognized_kind_fails_open`.

---

## 5. Manual QA Checklist (the screens themselves)

- [ ] Clicking an open (empty) cell does not open this dialog (routes elsewhere or is a no-op, per §6).
- [ ] Clicking a `combined_AB`/elective cell shows the "which one?" chooser before the single-row dialog; each choice edits only that one row (the other is verified unchanged after Apply).
- [ ] Teacher/subject dropdowns never allow typed free text — keyboard input that doesn't match an existing option is rejected by the control itself, not merely discouraged.
- [ ] Changing the subject dropdown updates the visible clash list within the dialog without a perceptible full-page reload.
- [ ] Apply visibly updates the grid cell, the status bar numbers, and the validation panel in the same user action.
- [ ] Cancel after several dropdown changes leaves the grid, status bar, and DB completely unchanged (spot-checked against the DB file directly, not just the UI's own re-render).
- [ ] Clicking a highlightable violation in the panel visibly indicates the correct cell(s); a non-highlightable violation (e.g. a count-under) shows no dead/broken "jump" affordance.

---

## 6. Out-of-Scope

- **Editing an open (empty) cell** — FEAT-051's `place_assignment`/`auto_place_weekly` (builder flow) or FEAT-053's picker (starting from a teacher, finding an open slot); this spec is specifically about *existing* assignments.
- **A custom-label tukra's free-text rename** — `rename_tukra` (FEAT-042); CLAUDE.md law 4.4 explicitly carves this out as the one legitimate free-text case, and it is a related-but-separate action, not this dialog's dropdown-only flow.
- **Moving a cell's day/period** — `start_move`/chain-move (FEAT-044/055); this dialog only ever changes `teacher_id`/`subject_id`/`custom_subject`/`custom_short` on the *same* cell, matching `reassign`'s own legal-field scope (FEAT-041.md §3.1).
- **Symmetric editing of both sides of a `combined_AB`/elective pair in one dialog action** — §2.1's "which one?" chooser is deliberate; editing both is two separate dialog invocations (FEAT-041.md §3.5's "no hidden fan-out" precedent).
- **Any new `Violation` kind's specific highlight semantics not already covered by §2.3's verified table** — handled by the explicit fail-open default, not a guess.

---

## 7. Open Questions

1. **Whether `VIOLATION_BLOCK_INTEGRITY`'s ignored `refs[1:]` (a room/class-section id or one or more assignment ids, depending on branch) should eventually be interpreted too**, for a more precise highlight than "both rooms." Resolved against for now — the block-level highlight (both rooms, correct day/period) is already actionable and correct; parsing the branch-dependent remainder would reintroduce exactly the "guess the type of this int" risk §2.3's design note explicitly avoids, for a marginal precision gain.
2. **Whether `open_cell_edit_dialog`'s "which one?" chooser should ever be skipped in favor of showing both rows side-by-side in one wider dialog.** Resolved against — SPEC.md's own cell-edit description (§7) is written in the singular ("a cell," "teacher and subject") with no mention of a dual-row layout; a side-by-side dialog would also make "no hidden fan-out" (§6) harder to keep visually honest (two Apply buttons in one dialog inviting an accidental "fix both at once" expectation the underlying `reassign` calls don't actually provide).

---

## Cross-References to Authoritative Docs

- **CLAUDE.md law 4.1:** single source of truth — the reason the validation panel/status bar/grid all recompute from the same underlying functions on every refresh, never caching a second copy.
- **CLAUDE.md law 4.2:** pure core, thin UI — the reason `resolve_violation_highlights` lives in `timetable/views.py`.
- **CLAUDE.md law 4.3:** transactional preview, cancel leaves DB untouched — the reason Cancel needs no explicit revert logic (§2.2), inherited for free from `preview_reassign`'s own unconditional rollback.
- **CLAUDE.md law 4.4:** canonical IDs, never free text — the reason both dialog fields are dropdowns, and the reason custom-label tukra renaming is explicitly out of scope here (§6).
- **CLAUDE.md §6:** UI exercised manually — the reason §4/§5 split into a pure function's pytest criteria vs. a manual checklist.
- **`timetable/validation.py`:** every `check_*` function's exact `refs=` construction, read in full and verified line-by-line while drafting §2.3's dispatch table — not inferred.
- **`docs/specs/FEAT-041.md` §3.1, §3.2, §3.5, §4:** `preview_reassign`/`reassign`'s exact contract this dialog wires directly, and the "no hidden fan-out for combined_AB/elective pairs" precedent §2.1/§6 apply.
- **`docs/specs/FEAT-016.md`:** `run_all_validations`/`group_violations_by_kind`, reused unmodified by the validation panel.
- **`docs/specs/FEAT-050.md` §2.3:** the "pure helper lives outside `ui/`" precedent, and the status-bar/panel scope split this spec's §2.4 restates.
- **SPEC.md §7:** the authoritative UI description this spec elaborates (cell click, dropdowns, preview, Apply/Cancel, validation panel).
- **FEATURES_BACKLOG.md FEAT-052 entry:** the authoritative scope line and dependency graph this spec sits inside.

---

**End of FEAT-052 Spec**
