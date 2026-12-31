# FEAT-081 — Class Editor (the screen that makes 630 reachable) + `remove_assignment`

**Phase:** P8 (audit remediation, Stage 2 and Stage 4)
**Feature:** FEAT-081 (`timetable/ui/class_editor.py`, `operations.remove_assignment`)
**Upstream deps:** FEAT-080 (RefreshBus), FEAT-082 (canonical pickers),
FEAT-042 (tukra operations), FEAT-043 (`set_split_regular`), FEAT-051
(`place_assignment`).
**Downstream gates:** FEAT-085's reachability sweep passes only because this
screen exists.

---

## 1. Goal

Close audit finding #1, the central one: **the app's ceiling was 570 of 630.**

`fill_tukra` is the only code path that inserts a `slot_type='tukra'` row and no
screen called it. The only bulk path, `auto_place_weekly`, writes
`slot_type='regular'` only and stops at `capacity`. `list_open_tukry`,
`rename_tukra`, `clear_tukra` and `set_split_regular` (Req 12a) were in the same
state — specified, built, tested, unreachable. **Requirements 7–10 had zero
user-facing surface, and a complete timetable was structurally impossible.**

The fix is not another button on an existing screen. The missing screen is the
one that works at **the grain the data actually has** — one class-section's
day × period grid, where a tukra is simply the cell past `capacity`, so filling
one is the same gesture as filling a regular period rather than a separate
feature the user has to know exists.

## 2. Functional Requirements

### 2.1 `build_class_editor(page, db, bus, start_move) -> ft.Control`

A class-section picker (FEAT-082's `class_section_options`) above a
5 × `capacity + extras` grid of clickable cells: **days down, periods across**,
one cell per `(day, period)` — exactly the assignment grain (CLAUDE.md law 4.6).

Selecting a different class-section re-renders the grid **and** the status line
(see §2.6 — this was broken on delivery and is now pinned by a test).

### 2.2 `day_quota(db, class_section_id, day) -> DayQuota`

```python
@dataclass(frozen=True)
class DayQuota:
    capacity: int      # regular periods this class has per day
    extras: int        # tukry per day
    regular_used: int
    tukra_used: int
```

Pure, derived per class-section from `class_sections` — **never a constant**
(CLAUDE.md law 5). The real roster has three different shapes (grades 1–3 are
5 + 2, grades 4–5 are 6 + 1, grades 6–10 are 7 + 0), which is precisely why a
screen showing one hard-coded "6 regular + 1 extra" for every class was wrong.

### 2.3 Cell colour states

A cell is filled / empty-regular / empty-extra / split-regular / elective-block,
each visually distinct, so the difference between **a hole** (work owed) and
**an empty tukra** (slack, not a vacancy — CLAUDE.md §7) is visible without
clicking. This distinction is a domain law that had no rendering anywhere before.

### 2.4 Dialogs, and the operations each one reaches

| Dialog | Reaches |
|--------|---------|
| `build_fill_dialog` | `place_assignment` (regular) **or** `fill_tukra` (extra) — chosen by whether the period is past `capacity`, not by asking the user |
| `build_split_regular_dialog` | `set_split_regular` — Req 12a, previously unreachable |
| `build_rename_tukra_dialog` | `rename_tukra` — Req 7's "rename the subject anytime" |
| `build_cell_actions_dialog` | `clear_tukra`, `remove_assignment` (§2.5), and `start_move` (hands off to FEAT-044's chain-move, now started **from a cell click** instead of a typed assignment id) |

`list_open_tukry` backs the fill dialog's "which extras are still open" summary.

Every dialog follows CLAUDE.md law 4.3: compute, show the resulting violations,
write only on explicit approval, and `bus.notify()` **after** the commit.

### 2.5 `remove_assignment(db, assignment_id) -> None` (`operations.py`)

The inverse of `place_assignment`, and the general-case sibling of `clear_tukra`
— which only ever accepted `slot_type='tukra'`, so **a regular slot had no
removal path at all**. Entering a period wrongly was, before this, permanent.

Two decisions are deliberate:

- **A `DELETE`, not a rewrite to the Unassigned sentinel.** "Open" means *no
  row* (FEAT-042 §2.4). The sentinel means something different: a **departing
  teacher's** orphaned slot (CLAUDE.md §7), which is still owed to the 630 and
  must stay visible as outstanding work. Here the user is saying the slot was
  entered wrongly and should go back to being an empty cell.
- **An `elective_block` row is refused** with a message, not deleted: it is one
  leg of a block covering both sections (Req 1), so deleting a single leg would
  silently desynchronise them. `ValueError` is correct here — this is a
  programming/UX guard, not a timetable violation (CLAUDE.md law 4.7).

Missing id also raises `ValueError`. Commit verb: it commits, so per CLAUDE.md
law 4.3 it computes nothing the caller has not already previewed.

### 2.6 Status line — names the class it describes

```
6-A · 35/35 slots filled · extras 0/0 · 7 regular + 0 extra per day
```

The grid below carries no other label, so the line must name the class-section;
and every number in it is read from **that** class-section, not from the first
one loaded. Both halves failed on delivery for the same underlying reason:
**`ft.Dropdown` has no `on_change` in Flet 0.86 — the event is `on_select`**
(P8-OVERVIEW §5.1). The rebuild logic was correct all along; it simply never ran
after startup, so the screen showed the first class's grid and a permanent
"6 regular + 1 extra" whatever was picked.

## 3. Acceptance Criteria

- [ ] `fill_tukra` is referenced from `timetable/ui/` (pinned separately from
      the general sweep, because this single omission is what made a complete
      timetable impossible) — `test_tukra_fill_is_reachable_specifically`.
- [ ] Starting from an empty database, the operations the UI exposes on a cell
      can fill **every** slot of every class-section, regular and extra, and
      `run_all_validations` then returns zero violations —
      `test_ui_reachable_operations_can_fill_every_slot`.
- [ ] The extras specifically are reachable, not merely counted —
      `test_extras_are_actually_reachable_not_just_counted`.
- [ ] Changing the class-section dropdown changes the grid **and** produces a
      status line naming that class with its own regular/extra split, verified
      for a class-section with a different shape from the first —
      `test_class_editor_follows_the_dropdown`.
- [ ] `remove_assignment` deletes a regular row; refuses an `elective_block`
      leg; raises on an unknown id; leaves the cell reported as open afterwards.
- [ ] Behaviour confirmed across all 18 real class-sections by invoking the
      handler Flet calls: grades 1–3 report 5 + 2, grades 4–5 report 6 + 1,
      grades 6–10 report 7 + 0, and each renders a different grid.

## 4. Out-of-Scope

- **Drag-and-drop between cells** — moving a period is FEAT-044's chain-move,
  reached from the cell actions dialog; a drag gesture would be a second,
  unvalidated path to the same mutation.
- **Editing more than one class-section at a time** — the grain is one section's
  week; cross-section coupling is the elective editor's job (FEAT-054).
- **Undo** — every dialog previews before it commits, which is the project's
  chosen safety mechanism (CLAUDE.md law 4.3).

## Cross-References

- **CLAUDE.md law 4.3 / 4.5 / 4.6 / §7** — preview-then-commit, derived totals,
  the (teacher × day × period) grain, and "an empty tukra is slack, not a
  vacancy" — the last of which this screen is the first place to actually render.
- **`docs/specs/FEAT-042.md`** — tukra operations; amended by §2.5's
  `remove_assignment`.
- **`docs/specs/FEAT-043.md`** — `set_split_regular`, reached from §2.4.
- **`docs/specs/FEAT-044.md`** — chain-move, now started from a cell click.
- **`docs/specs/P8-OVERVIEW.md` §1 finding #1, §5.1** — the 570 ceiling and the
  `on_select` platform note.

---

**End of FEAT-081 Spec**
