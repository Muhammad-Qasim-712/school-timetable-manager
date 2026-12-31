# FEAT-055 — Chain-Move UI, Teacher Management Panel, Export All Button

**Phase:** P5 (Flet UI)
**Feature:** FEAT-055 (`timetable/ui/chain_move.py`, `timetable/ui/teacher_panel.py`, `timetable/ui/export_button.py`; supporting pure function `compute_move_cell_color` in `timetable/views.py`)
**Upstream deps:** FEAT-044 (chain-move core), FEAT-045 (teacher lifecycle), FEAT-031 (`export_all`).
**Downstream gates:** none — this is the last P5 feature per the dependency summary before P6 (solver, optional) and P7 (packaging).

CLAUDE.md §6's UI carve-out applies: manual QA checklist (§6) for the three screens, real pytest acceptance criteria (§5) for `compute_move_cell_color`, the one new pure function this spec introduces (CLAUDE.md law 4.2 — lives in `timetable/views.py`, not `ui/`).

Drafted and self-hardened without a separate multi-turn CLARIFY interview, matching every prior spec's precedent.

---

## 1. Goal

FEATURES_BACKLOG.md's FEAT-055 entry: *"Wire Mode-A cascade UI with highlighting; add/remove/handover panel + open-slots list; Export All button."* (Req 5, 11, 2.) Functional goals: *"Chain-move highlighting + commit gating. Teacher add/remove/handover UI. Export All triggers 12 files."* This spec is almost entirely wiring — every underlying operation (`start_move`/`resolve_displaced_slot`/`commit_move_session`/`cancel_move_session`/`is_cell_protected`, FEAT-044; `add_teacher`/`remove_teacher`/`reactivate_teacher`/`preview_reassign_all`/`reassign_all`/`list_open_slots`, FEAT-045; `export_all`, FEAT-031) is already drafted and hardened. **The one genuine gap: nothing yet maps a `MoveSession`'s internal state (`pending_displacement`, `touched_ids`, `is_cell_protected`) to the actual yellow/red/grey color SPEC.md §5c specifies per cell** — §2.1 resolves it.

---

## 2. Functional Requirements

### 2.1 Chain-move highlighting — `compute_move_cell_color` (pure, lives in `timetable/views.py`)

```python
CellMoveColor = Optional[Literal["yellow", "red", "grey"]]


def compute_move_cell_color(move_session: MoveSession, day: int, period: int) -> CellMoveColor:
    """FEAT-055.md §2.1. class_section_id is implicitly move_session's
    own -- a cascade's displacement-detection never leaves its one
    class_section_id (FEAT-044.md §1) -- so this only takes (day,
    period), not a redundant, independently-supplied class_section_id
    a caller could mismatch against the session's own scope.

    grey: is_cell_protected (FEAT-044.md §2.4) -- checked first, though
    in correct usage a protected cell can never actually become
    'pending_displacement' or 'touched' anyway, since _relocate refuses
    (LockedCellError) before staging a move onto one (FEAT-044.md §2.3)
    -- order is defensive, not load-bearing.
    red: the pending_displacement row (if any) is CURRENTLY (per a fresh
    lookup, not a cached position) sitting at this exact (day, period) --
    true because _relocate only moves the INCOMING row, never touches
    the row it displaces until the next resolve_displaced_slot call, so
    the bumped row is still, genuinely, at the cell it always occupied
    (FEAT-044.md §2.3's own 'chain terminates naturally' analysis).
    yellow: any touched_ids row currently sits here.
    None: none of the above -- an ordinary, untouched cell."""
    db = move_session.session.db
    cs_id = move_session.class_section_id
    if is_cell_protected(db, cs_id, day, period):
        return "grey"
    if move_session.pending_displacement is not None:
        row = db.execute(
            "SELECT day, period FROM assignments WHERE id = ?", (move_session.pending_displacement,)
        ).fetchone()
        if row == (day, period):
            return "red"
    for assignment_id in move_session.session.touched_ids:
        row = db.execute(
            "SELECT day, period FROM assignments WHERE id = ?", (assignment_id,)
        ).fetchone()
        if row == (day, period):
            return "yellow"
    return None
```

**Every touched-row lookup is a fresh `SELECT`, never a cached coordinate** — deliberately, since a row named in `touched_ids` may have been moved *again* later in the same cascade (a row can be staged more than once, FEAT-040.md §2.1's own "duplicates kept" note on `touched_ids`); its current, real position is always the authoritative one, not wherever it was the first time it appeared in the list.

### 2.2 Chain-move UI — `timetable/ui/chain_move.py`

```python
def open_chain_move_flow(page: ft.Page, db: sqlite3.Connection, assignment_id: int, target_day: int, target_period: int) -> None:
    """FEAT-055.md §2.2. start_move (FEAT-044) opens the session; the
    grid re-renders using compute_move_cell_color (§2.1) for every cell
    in the affected class_section_id's own 35-cell grid. While
    pending_displacement is not None, the UI prompts for the displaced
    row's new target and calls resolve_displaced_slot, looping. Commit
    is disabled (SPEC.md §5c: 'cannot be committed while any red
    remains') exactly when pending_displacement is not None -- the UI's
    own enabled/disabled state is a direct, one-line reflection of that
    one field, not a separately-tracked UI flag that could drift from
    it."""
```

Commit calls `commit_move_session`; Cancel calls `cancel_move_session` — both available at any point in the cascade (§4's manual QA checklist verifies Cancel specifically works mid-chain, not only once fully resolved, per FEAT-044.md §3's own edge case).

### 2.3 Teacher management panel — `timetable/ui/teacher_panel.py`

```python
def build_teacher_panel(page: ft.Page, db: sqlite3.Connection) -> ft.Control:
    """FEAT-055.md §2.3. A teacher list (active + inactive, visually
    distinguished) with per-row actions:
      - 'Remove' -> prompts keep-inactive vs delete (SPEC.md §5f's own
        'ask each time'), then calls remove_teacher; if
        RemovalResult.needs_new_master_for is non-empty, shows it
        immediately and prominently (FEAT-045.md §2.2's own reasoning
        for why this is a one-time flag, not an ongoing signal).
      - 'Reactivate' (inactive teachers only) -> reactivate_teacher.
      - 'Hand over all slots to...' -> a second teacher dropdown ->
        preview_reassign_all's violations shown live -> Apply calls
        reassign_all / Cancel discards (mirroring FEAT-052.md §2.2's
        identical live-preview-then-Apply/Cancel pattern for reassign).
    Plus an 'Add teacher' form (add_teacher) and an embedded open-slots
    list (list_open_slots, FEAT-045) wired to FEAT-053's assignment
    picker for the 'slot-by-slot' handover path SPEC.md §5f names
    alongside bulk handover ('both paths available')."""
```

### 2.4 Export All button — `timetable/ui/export_button.py`

```python
def build_export_all_button(page: ft.Page, db: sqlite3.Connection) -> ft.Control:
    """FEAT-055.md §2.4. One button; on click, calls
    export_all(db, EXPORTS_DIR) (FEAT-031, unmodified) and shows a
    completion message naming all 12 produced files (the dict export_all
    already returns, FEAT-031.md's own 'keyed by canonical export name'
    design -- this button does no path-construction of its own)."""
```

---

## 3. Interaction Flow (manual-QA framing)

1. **Chain-move:** user picks "Move" on a filled cell, chooses a target → if occupied, prompted for the displaced row's destination, repeating until resolved (grid highlighting yellow/red/grey throughout) → Commit (enabled only once red-free) or Cancel at any point.
2. **Teacher management:** user opens the panel, adds a new teacher, or removes a departing one (choosing keep/delete when asked, seeing the "needs new master" flag immediately if relevant), or bulk-hands-over a departing teacher's whole load to a replacement with a live clash preview before applying.
3. **Export All:** one click produces all 12 files in `exports/`; a confirmation names them.

---

## 4. Manual QA Checklist

- [ ] A 3+ step chain-move cascade renders all three colors correctly and updates live as each step resolves.
- [ ] Commit button is visibly disabled while any red cell remains, and becomes enabled the instant the last displacement resolves.
- [ ] Cancel mid-cascade (before full resolution) reverts every visual change back to the pre-move grid.
- [ ] Removing a class master shows the "needs new master" notice prominently, not buried in a log.
- [ ] Bulk handover's live preview correctly shows a newly-introduced clash for the receiving teacher before Apply.
- [ ] The slot-by-slot handover path (open-slots list → FEAT-053 picker) and the bulk path both work and both end in the same, correct resulting state for equivalent inputs.
- [ ] Export All produces exactly 12 files in `exports/` and the confirmation message names all of them.
- [ ] Clicking Export All against a `.db` with zero assignments does not crash (FEAT-031's own fresh-DB boundary test, exercised here end-to-end through the UI).

---

## 5. Acceptance Criteria — `compute_move_cell_color` (the one pure, testable unit)

- [ ] A protected cell (class-master P1 or elective-block) returns `"grey"` regardless of session state.
- [ ] The pending-displacement row's current cell returns `"red"`.
- [ ] A resolved cascade (`pending_displacement is None`) never returns `"red"` for any cell.
- [ ] Every cell a `touched_ids` row currently occupies returns `"yellow"`, including after that row has been moved a second time within the same session (the fresh-lookup claim, proven concretely, not just asserted).
- [ ] An untouched, unprotected, non-displaced cell returns `None`.
- [ ] A cell outside the session's own `class_section_id` always returns whatever an equivalent, correctly-scoped call would for that other section — i.e., this function only ever reasons about `move_session.class_section_id`'s own grid; a caller passing a `(day, period)` that happens to coincide with a busy cell in a *different* section does not get a false positive (verified via a fixture with an unrelated but coincidentally-matching cell in another class-section).

Test naming per CLAUDE.md §5/§6 convention: `test_compute_move_cell_color_protected_is_grey`, `test_compute_move_cell_color_pending_displacement_is_red`, `test_compute_move_cell_color_resolved_cascade_never_red`, `test_compute_move_cell_color_touched_row_is_yellow_after_second_move`, `test_compute_move_cell_color_untouched_cell_is_none`, `test_compute_move_cell_color_scoped_to_own_class_section_no_false_positive`.

---

## 6. Out-of-Scope

- **The chain-move cascade-detection logic itself, or the meaning of red/yellow/grey** — FEAT-044, unmodified; this spec only renders what FEAT-044's data already says.
- **Mode B (auto-resolver) UI** — FEAT-061, P6.
- **`preview_reassign_all`/`reassign_all`'s own logic** — FEAT-045, unmodified.
- **`export_all`'s own file-writing logic** — FEAT-031, unmodified; this spec's button is a one-line trigger plus a result message.
- **Scheduling/emailing exported files** — SPEC.md §6 explicitly defers SMTP email-send past v1.

---

## 7. Open Questions

1. **Whether the chain-move UI should let the user restart a cascade from scratch mid-chain** (cancel-and-immediately-retry with a different first target) rather than requiring a full Cancel-then-reopen. Resolved against for now — `cancel_move_session` followed by a fresh `start_move` call already achieves this in two steps; a dedicated "restart" affordance is a pure UX convenience with no new backend behavior, deferred unless real use shows the two-step version is annoying in practice.
2. **Whether the Export All button should let the user choose a different `output_dir`** than the fixed `EXPORTS_DIR` (FEAT-031.md §2's own named constant). Resolved against — SPEC.md §6 names `exports/` as *the* output location with no mention of a user-chosen path; `EXPORTS_DIR` is already the single, hardcoded default every writer requires explicitly (FEAT-031.md's own "no default, always explicit" design), and this button simply always supplies it.

---

## Cross-References to Authoritative Docs

- **CLAUDE.md law 4.2:** pure core, thin UI — the reason `compute_move_cell_color` lives in `timetable/views.py`, not `ui/`.
- **CLAUDE.md §6:** UI exercised manually — the reason §4/§5 split into a manual checklist plus one pure function's pytest criteria.
- **`docs/specs/FEAT-040.md` §2.1:** `PendingSession.touched_ids`'s "duplicates kept, order preserved" note — the direct grounding for §2.1's "always a fresh lookup, never a cached coordinate" design.
- **`docs/specs/FEAT-044.md` §1, §2.1, §2.3, §2.4:** every piece of `MoveSession`/`is_cell_protected`/the cascade-termination analysis this spec's highlighting logic is built directly from, unmodified.
- **`docs/specs/FEAT-045.md` §2.2, §2.4, §2.5:** `remove_teacher`'s `RemovalResult`, `reassign_all`'s preview pair, and `list_open_slots` — all wired into the teacher panel unmodified.
- **`docs/specs/FEAT-031.md` §2.13 (`export_all`):** the exact function this button calls, unmodified.
- **`docs/specs/FEAT-052.md` §2.2:** the live-preview-then-Apply/Cancel pattern reused identically for the bulk-handover flow (§2.3).
- **`docs/specs/FEAT-053.md`:** the assignment picker embedded here for the slot-by-slot handover path.
- **SPEC.md §5c, §5f, §7:** the authoritative chain-move/teacher-management/Export-All UI descriptions this spec elaborates.
- **FEATURES_BACKLOG.md FEAT-055 entry:** the authoritative scope line and dependency graph this spec sits inside.

---

**End of FEAT-055 Spec**
