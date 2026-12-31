# P8 — Audit Remediation (overview)

**Phase:** P8 (added 2026-08-08, after P0–P7 were all marked done)
**Features:** FEAT-080 – FEAT-087
**Upstream deps:** all of P0–P7. This phase changes no domain law and adds no
new invariant to `validation.py`; it makes the already-correct core *reachable*,
*refreshable* and *honest on screen*.
**Downstream gates:** none — but FEAT-085's reachability guard is now a
permanent gate on every future mutation, in this phase and after it.

This is the only phase in the project that exists because the process failed
rather than because a requirement arrived. It is written down for the same
reason the rest of the specs are: so the next change is made against a
description of what the software actually is.

---

## 1. Why this phase exists

Every phase was green. `pytest -q` reported **412 passing**. The application
was unusable. Verified against the code, not against the specs:

1. **The app could never reach 630/630 — its ceiling was 570.** `fill_tukra`
   is the only code path that inserts a `slot_type='tukra'` row, and no screen
   called it. `list_open_tukry`, `rename_tukra`, `clear_tukra`,
   `set_split_regular` (Req 12a) and `edit_elective_block` (Req 1) were in the
   same state: specified, built, tested, unreachable. 60 of the 630 slots had
   no user-facing surface, so a complete timetable was **structurally
   impossible**.
2. **Nothing refreshed.** `app.py` built the status bar and every tab body once
   at startup. Every successful write looked like a failure until restart.
3. **Raw database ids were the interface.** "Assignment id to move", "Hand over
   FROM teacher_id" were literal `TextField` labels — a direct breach of
   CLAUDE.md law 4.4.
4. **Dead ends and dead code.** `assignment_picker` refused every non-orphan
   slot; `build_move_block_dialog` was called by nothing; no delete existed for
   a regular slot.
5. **The seed was placeholder data** that had never been replaced with the
   school's real roster, and `load_seed`'s post-load checks hard-coded the very
   630 that CLAUDE.md law 5 forbids — so the real roster was *rejected* by the
   loader when it finally arrived.

**Root cause: no test imported the UI.** CLAUDE.md §6 said, in as many words,
*"UI (`app.py`, `ui/`) is exercised manually; don't chase coverage there"* — and
the manual pass never happened. The green suite proved the core and said
nothing about the product.

## 2. The rule this phase adds

CLAUDE.md §6 has been amended, and the amendment is the durable output of this
phase:

> **A layer is not done when its own tests pass — it is done when a user can
> reach it. Any new mutation must ship with the screen that reaches it, in the
> same change.**

FEAT-085 makes that mechanical rather than aspirational.

## 3. Feature index

| Spec | Deliverable | Audit finding it closes |
|------|-------------|-------------------------|
| FEAT-080 | `timetable/ui/refresh.py` — `RefreshBus` | #2 nothing refreshed |
| FEAT-081 | `timetable/ui/class_editor.py` + `remove_assignment` | #1 the 570 ceiling; #4 no delete |
| FEAT-082 | `timetable/ui/pickers.py` — canonical dropdowns | #3 raw ids |
| FEAT-083 | `timetable/importer.py` + Import tab + real seed data | #5 placeholder data, census-taking loader |
| FEAT-084 | `timetable/ui/open_slots.py` — slot-first open-slot screen | orphaned periods had no home |
| FEAT-085 | `tests/test_ui_wiring.py` — reachability & wiring guards | #5 root cause |
| FEAT-086 | `StatusSummary` staffing split — the honest headline | status bar overstated readiness |
| FEAT-087 | `timetable/ui/grid.py` rebuilt — rows reachable, search | rows past the window edge unreachable |

FEAT-060/061 (solver) were also built during this work; they already have their
own specs and are unchanged by this phase apart from being covered by
FEAT-085's reachability sweep.

## 4. Specs this phase amends

These earlier specs are **not** rewritten; each carries an "Amendments"
section pointing here.

- **`FEAT-050.md` §2.2** (grid as an `ft.DataTable`) — superseded by FEAT-087.
- **`FEAT-050.md` §2.3** (`StatusSummary`'s four fields) — extended by FEAT-086.
- **`FEAT-050.md` §5** ("manual QA checklist, not pytest") — the carve-out that
  caused the failure; narrowed by FEAT-085.
- **`FEAT-042.md`** — `clear_tukra` gains a general-case sibling,
  `remove_assignment` (FEAT-081 §2.5).
- **`FEAT-070.md` §2.1** (`flet pack ... --onefile`) — superseded by `build.py`
  (FEAT-070 Amendments).
- **`P0_data_foundation.md` §2.2** (`load_seed`'s census checks) — superseded by
  structural checks, and the test fixture split from production data
  (P0 Amendments).

## 5. Platform notes — Flet 0.86 (recorded because they caused real defects)

The UI specs were written against Flet's documented shape at the time; the
shipped version differs in three ways, each of which produced a defect that
looked like a logic bug.

1. **`ft.Dropdown` has no `on_change`. Its selection event is `on_select`.**
   Flet controls are dataclasses, so `dd.on_change = handler` silently creates
   an ordinary Python attribute that nothing ever calls. This was wrong in
   **seven** places, three of them worse than cosmetic: the elective editor's
   room dropdowns never populated (a block could not be created at all, Req 1);
   the cell-edit clash preview never refreshed, so a clashing change could be
   applied while the panel still read "No violations" — defeating the whole
   point of FEAT-041; and the solver screen kept the previous class's count.
   `on_change` **is** correct for `TextField`, `RadioGroup`, `Checkbox` and
   `SegmentedButton`.
2. **`ft.FilePicker` is a `Service`, not a `Control`.** It registers itself by
   being constructed (`BaseControl.__post_init__` → `Service.init()` →
   `page._services.register_service`) and belongs in no collection; adding it to
   `page.overlay` draws an orange full-height *"Unknown Control: FilePicker"*
   band. It has no `on_result` event, and `pick_files()` is **async and returns
   the files** — a sync `on_click` lambda builds a coroutine nobody awaits and
   no dialog ever opens. A reference must be retained (the screen Column's
   `.data`), because the service registry drops services by refcount.
3. **`expand=True` takes effect only when the direct parent is a
   `Column`/`Row`/`View`/`Page`**, and a scrollable `Column` can only scroll
   when its height is bounded. An `ft.DataTable` renders its rows as one
   indivisible widget, so a scroller wrapping one has nothing it can scroll
   incrementally (FEAT-087).

Also: **`flet pack --onefile` no longer exists** — onefile is the default and
`-D/--onedir` is the alternative (FEAT-070 Amendments).

Both (1) and (2) are now guarded by tests, not by memory:
`test_no_screen_wires_a_handler_to_a_nonexistent_event` and
`test_no_service_is_added_to_page_overlay` (FEAT-085).

## 6. Verification honesty

Recorded because it bears on what "verified" means for the rest of this phase:
**synthetic mouse-wheel and keyboard input do not reach the Flutter window on
this machine** — a simulated click on a tab did not even switch tabs. Several
intermediate conclusions drawn from those screenshots ("scrolling stops at
row 14") were measuring undelivered input, not the app, and were withdrawn.

What is verified for the UI in this phase is what the tests actually assert:
row counts, layout structure, handler bindings, filter behaviour, and that the
shell builds end-to-end. **Interactive scrolling still needs a human to
confirm**, and is listed as such in FEAT-087 §5 rather than claimed as done.

---

## Cross-References to Authoritative Docs

- **CLAUDE.md §6** (as amended) — the reachability rule this phase adds, and
  the sentence it replaces.
- **CLAUDE.md law 4.1 / 4.2 / 4.4 / law 5 / §7** — the laws the audit findings
  each breached at the UI layer while the data layer honoured them.
- **`PROGRESS.MD`, "Audit remediation (2026-08-08)"** — the running record of
  the same work, including what was tried and abandoned.
- **`docs/specs/FEAT-050.md`** — the shell/grid/status-bar contract this phase
  amends in three places.
- **SPEC.md §7, §8** — the UI list and build order, both extended for P8.

---

**End of P8 Overview**
