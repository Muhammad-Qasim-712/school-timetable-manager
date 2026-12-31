# FEAT-082 — Canonical Pickers (no screen ever asks for a database id)

**Phase:** P8 (audit remediation, Stage 3)
**Feature:** FEAT-082 (`timetable/ui/pickers.py`)
**Upstream deps:** none beyond the data layer.
**Downstream gates:** every screen in P5 and P8 builds its dropdowns here.

---

## 1. Goal

Close audit finding #3: **raw database ids were the interface.** These were
literal `TextField` labels in the shipped app:

- *"Assignment id to move"* (chain-move)
- *"Hand over FROM teacher_id"* / *"TO teacher_id"* (teacher panel)
- *"Assign open slots to teacher_id"* (assignment picker)

CLAUDE.md law 4.4 is unambiguous — *"Canonical IDs, never free text for teachers
and regular subjects (dropdown-selected `teacher_id` / `subject_id`). The only
free text allowed is a tukra's `custom_subject`/`custom_short`."* The database
layer honoured it; the UI asked the user to be the lookup table. Nobody knows
that Muhammad Bilal is teacher 14, and a typo silently addresses a different
teacher.

## 2. Functional Requirements

### 2.1 The option builders

```python
DAY_NAMES = {1: "Mon", 2: "Tue", 3: "Wed", 4: "Thu", 5: "Fri"}

def teacher_options(db, *, include_sentinel: bool = False, active_only: bool = True) -> list[ft.dropdown.Option]
def subject_options(db) -> list[ft.dropdown.Option]
def class_section_options(db) -> list[ft.dropdown.Option]
def day_options() -> list[ft.dropdown.Option]
def period_options() -> list[ft.dropdown.Option]
```

Each returns `Option(key=str(id), text=<human label>)` — **the id stays
canonical and machine-side; only the label is ever shown.** One place builds
each list, so a teacher's display form ("Waleed Maqsood (WaleedM)") cannot drift
between screens.

`day_options`/`period_options` derive from `views.DAYS`/`views.PERIODS`, never
from a literal `range(1, 6)` typed into a screen (CLAUDE.md §5, no magic numbers
for structure).

### 2.2 `include_sentinel` — a deliberate, narrow escape hatch

The Unassigned sentinel (id 0) is excluded by default: it is not a person and
must not appear in "who teaches this?". It is included only where the sentinel
is genuinely the subject of the action — FEAT-084's bulk "give ALL unstaffed
periods to X", whose *source* is the sentinel. The Teachers panel's own
from-dropdown excludes it, which is exactly why that panel could not express
that transfer and FEAT-084 exists.

### 2.3 Label helpers

```python
def teacher_name(db, teacher_id) -> str
def class_section_name(db, class_section_id) -> str
def describe_cell(db, class_section_id, day, period) -> str
```

`describe_cell` renders a slot the way a human names it — *"6-A · Tue · P3 —
Maths"* — and is what replaced "Assignment id to move": the chain-move now
starts **from a cell click**, carrying the id it already knows, and confirms in
words what the user is about to move.

### 2.4 The rule, stated so it can be enforced

**No `TextField` anywhere in `timetable/ui/` may have a label naming a database
id.** Free-text input remains correct for exactly the things CLAUDE.md law 4.4
permits — a tukra's `custom_subject`/`custom_short` — plus search boxes, which
filter rather than address.

## 3. Acceptance Criteria

- [ ] No `TextField` in any UI module carries a label containing `_id` or ending
      in " id" — `test_no_screen_asks_the_user_to_type_a_database_id`, an
      AST scan of every `ft.TextField(...)` call, not a substring grep of the
      source.
- [ ] `teacher_options` excludes the sentinel by default and includes it only
      when asked.
- [ ] Every dropdown's `key` is the canonical id as a string; no screen parses a
      human label back into an id.
- [ ] The chain-move flow is entered from a cell, and the cell it names matches
      the assignment it will move.

## 4. Out-of-Scope

- **Type-ahead / autocomplete inside the dropdowns** — Flet's `Dropdown` has no
  such affordance in 0.86; the list-level search boxes (FEAT-084, FEAT-087)
  cover the "find it fast" need instead.
- **Showing inactive teachers by default** — `active_only=True`; a departed
  teacher is reachable through the Teachers panel's reactivation flow
  (FEAT-045), not by being offered as a candidate for new work.

## Cross-References

- **CLAUDE.md law 4.4** — the law this feature makes true at the UI layer.
- **CLAUDE.md §5** — no magic numbers for structure (`DAYS`, `PERIODS`).
- **`docs/specs/FEAT-045.md`** — teacher lifecycle, whose from/to handover
  dropdowns these replaced.
- **`docs/specs/P8-OVERVIEW.md` §1 finding #3.**

---

**End of FEAT-082 Spec**
