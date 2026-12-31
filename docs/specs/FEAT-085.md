# FEAT-085 — Reachability & wiring guards (`tests/test_ui_wiring.py`)

**Phase:** P8 (audit remediation, Stage 6)
**Feature:** FEAT-085 (`tests/test_ui_wiring.py`, and the CLAUDE.md §6 amendment
it enforces)
**Upstream deps:** all of P8 — this is the guard that keeps the rest true.
**Downstream gates:** every future change. This is the only P8 deliverable
intended to constrain work that has not been written yet.

---

## 1. Goal

Close the **root cause** (P8-OVERVIEW §1 finding #5): **no test imported the
UI.** 412 tests were green over an application in which 60 of the 630 slots had
no user-facing surface. The suite proved the core and said nothing about the
product, because CLAUDE.md §6 explicitly excused it:

> *"Coverage: aim high on `validation.py`, `views.py`, `operations.py` (the
> logic). UI (`app.py`, `ui/`) is exercised manually; don't chase coverage
> there."*

The carve-out was not wrong about **rendering** — asserting on pixel layout is a
poor use of a test suite. It was wrong to treat *"can the user reach this at
all"* as a rendering question. That is a wiring question, it is mechanically
checkable, and it is the one that failed.

CLAUDE.md §6 now reads, in part:

> **A layer is not done when its own tests pass — it is done when a user can
> reach it. Any new mutation must ship with the screen that reaches it, in the
> same change.**

## 2. Functional Requirements

The module holds five groups of guard. Each was **verified to fail against the
pre-remediation code** before being counted as passing — a guard that has never
been red proves nothing.

### 2.1 Reachability

`test_every_public_operation_is_reachable_from_the_ui` — AST-parses
`operations.py` **and `solver.py`**, collects every public function name, and
asserts each is referenced somewhere in `timetable/ui/` or `app.py`.

`solver.py` is included deliberately: FEAT-060/061 are exactly the kind of
well-tested module the audit found sitting unreachable, so the guard covers them
from the day they land.

An **explicit allow-list**, each entry carrying its reason, is the only escape:

| Allowed unreachable | Why |
|---------------------|-----|
| `open_pending_session` | internal to the preview/commit machinery; screens use the `preview_*` and commit verbs built on top of it |
| `is_cell_protected` | consulted by `_relocate` inside the chain-move cascade, the only context where cell protection is a decision |

Adding to this list is a visible, reviewable act. Silently forgetting a screen
is not.

`test_tukra_fill_is_reachable_specifically` pins `fill_tukra` separately from
the sweep, because that single omission is what made a complete timetable
structurally impossible.

### 2.2 Canonical ids

`test_no_screen_asks_the_user_to_type_a_database_id` — AST-walks every
`ft.TextField(...)` call in every UI module and fails on a `label` containing
`_id` or ending in " id" (FEAT-082).

### 2.3 End-to-end: the assertion that would have failed on day one

`test_ui_reachable_operations_can_fill_every_slot` — starting from an **empty**
database, fills every slot of every class-section using **only** the two
placement verbs the UI exposes on a cell (`place_assignment` for a regular
period, `fill_tukra` past `capacity`), then asserts the timetable is complete
and `run_all_validations` returns nothing.

This is the test whose absence allowed the 570 ceiling to ship.
`test_extras_are_actually_reachable_not_just_counted` states the same thing
about the extras specifically.

### 2.4 Shell and refresh wiring

- `test_app_shell_builds_every_screen` — `main()` runs against a real DB and
  every tab body constructs. A screen that raises on build is caught here
  rather than by the user.
- `test_every_screen_subscribes_to_the_refresh_bus` (FEAT-080).
- `test_status_bar_reflects_writes_without_a_restart` — the audit's finding #2,
  as an assertion.
- `test_diagnose_reports_every_runtime_dependency` — `--diagnose` names sqlite3,
  ortools, pandas, openpyxl, reportlab and flet (FEAT-070).

### 2.5 Platform-conformance guards (the defects that looked like logic bugs)

- `test_no_screen_wires_a_handler_to_a_nonexistent_event` — walks every control
  in every screen and asserts each `on_*` attribute is **a real dataclass field
  of that control**. Flet controls are dataclasses, so `dd.on_change = handler`
  silently creates an inert attribute; this was wrong in seven places, three of
  them worse than cosmetic (P8-OVERVIEW §5.1). The guard is written for **all**
  control types, not for `Dropdown` specifically, because the class of mistake
  is the platform's, not one widget's.
- `test_no_service_is_added_to_page_overlay` and
  `test_browse_handlers_are_awaited` — the FilePicker rules (P8-OVERVIEW §5.2).
- `test_every_tab_can_reach_all_of_its_content` — every tab body either scrolls
  at the top level (where `TabBarView` bounds its height directly) or contains a
  scroller explicitly bounded with `expand=True`. A tab meeting neither renders
  what fits and silently clips the rest (FEAT-087).
- `test_grid_can_scroll_vertically`, `test_grid_row_fits_the_screen_width`,
  `test_grid_builds_a_row_for_every_teacher_and_class`,
  `test_grid_search_reaches_any_row_without_scrolling` (FEAT-087).
- `test_class_editor_follows_the_dropdown` (FEAT-081 §2.6).
- `test_status_bar_never_claims_complete_while_work_is_outstanding` (FEAT-086).
- `test_open_slots_screen_lists_and_reassigns_a_departed_teachers_periods`
  (FEAT-084).

## 3. What these guards do and do not prove

Stated plainly, because overstating it is how the original failure happened.

**They prove:** the operation is referenced by a screen; the shell and every
screen build; handlers are bound to events that exist; row counts and filters
are right; every tab has a bounded scroller; the whole 630 can be filled through
UI-exposed verbs.

**They do not prove:** that the result looks right, that a gesture feels right,
or that scrolling behaves on a given screen size. **Synthetic mouse-wheel and
keyboard input do not reach the Flutter window on this machine**
(P8-OVERVIEW §6), so interactive behaviour remains a human check and is listed
as such rather than claimed.

## 4. Out-of-Scope

- **Screenshot/visual regression testing** — would need a rendering harness that
  does not exist here, and would fail on cosmetic churn.
- **Coverage targets for `ui/`** — CLAUDE.md's original judgement stands for
  rendering; this feature replaces "don't test the UI" with "test the wiring",
  not with "chase a percentage".
- **A guard that every operation is reached by the *right* screen.** Reference
  from `ui/` is what is mechanically checkable; whether the screen is the
  sensible one is a review question.

## Cross-References

- **CLAUDE.md §6** (as amended) — the rule this feature enforces, and the
  sentence it replaces.
- **`docs/specs/FEAT-050.md` §5** — the manual-QA-only stance this narrows.
- **`docs/specs/P8-OVERVIEW.md` §1 finding #5, §5, §6.**
- **`docs/specs/FEAT-031.md`** — the AST-based (not substring-based) scanning
  technique reused by §2.1 and §2.2.

---

**End of FEAT-085 Spec**
