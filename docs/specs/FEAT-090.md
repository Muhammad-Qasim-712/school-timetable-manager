# FEAT-090 — Chain-of-Clashes Resolver (whole-week columns, plans, step approval, undo)

**Phase:** P9
**Feature:** FEAT-090 (`timetable/resolver.py`, `operations.PlanSession` + undo journal,
`validation.check_weekly_regular_columns`, `ui/chain_move.py` rewritten, `ui/history.py`)
**Upstream deps:** FEAT-011/013/016 (the validators that decide what is legal),
FEAT-040 (`PendingSession`), FEAT-080 (RefreshBus), FEAT-082 (pickers).
**Supersedes:** FEAT-044 §1's per-day displacement model for regular periods,
and FEAT-061's single-section auto-resolver as the primary route.

---

## 1. Goal

Req 5, and the operation the school actually performs by hand: move a
teacher's period, then chase the clashes it sets off until the timetable
settles. In the user's words — *"we move that other teacher's period to the
vacant one, and there another clash appears… this keeps on until a period
comes back to the period we started from."*

Three things were wrong with what shipped.

### 1.1 The unit was wrong

**A regular subject is taught by one teacher for the whole week.** Class 10-A
period 4 is Umair's Maths on all five days — five assignment rows that belong
together. Verified against `data/timetable.db`:

```
regular columns constant all 5 days : 112
regular columns split across days   :   2   <- 10A P3 and 10B P5, Req 12a's P.St/TJQ
columns mixing regular and tukra    :   0   <- a period is regular, or extra, never both
pure-tukra columns                  :  12
                                      ---
                                      126  = 18 class-sections x 7 periods
```

Every move path in the app was per-day: `start_move` (`operations.py:427`)
takes one `assignment_id`. Moving 10-A Maths from period 4 to period 6 through
the app moved **Thursday only**.

### 1.2 Nothing caught it

Once the cascade filled the hole, period 4 held two (teacher, subject) parts
whose days partitioned {1..5} exactly — and `check_split_regular`
(`validation.py:110`) treats *any* multi-part period with a clean partition as
a legitimate split. **The timetable was silently fragmented and the validator
reported zero violations.** The whole-week rule had no validator at all (§5).

### 1.3 Neither resolver could leave the class-section

Mode A's `_relocate` filters `class_section_id = ?`; FEAT-044 §1 states the
scope explicitly. Mode B (`solver.py:373`) freezes every teacher's commitments
in other sections (`outside_busy`) and returns `INFEASIBLE` the moment
resolution needs one. **The user's cascade crosses class-sections by its third
step**, so the app dead-ended exactly where the real work begins.

**Tukry are not part of this.** An extra period is one day's slack; the
question there is only "who is free at this day and period" (§4).

## 2. Why this always terminates

Each class-section's regular periods are exactly full, so a column cannot
simply leave: the period it vacates must be taken by another column of that
same class, whose own period must be taken in turn. Finitely many periods, none
allowed to stay empty ⇒ the chain must re-enter a period already vacated. **It
closes into a cycle** — the user's own observation, and the reason a bounded
search is complete rather than hopeful.

Two facts decide legality, both existing validators:

| | |
|---|---|
| one subject per class period | `check_conservation` |
| one place per teacher at a time | `check_teacher_clashes` |

The second is what makes it a *chain*: a displaced teacher already teaching
another class at the destination forces that class into its own rotation. Same
operation one level down, so one recursion covers everything.

### 2.1 The unit — `WeeklySlot`

```python
@dataclass(frozen=True)
class SlotPart:      teacher_id, subject_id, days
@dataclass(frozen=True)
class WeeklySlot:    class_section_id, period, parts, assignment_ids,
                     teacher_days, protected
```

A **split-regular** column (Req 12a) is one slot with two parts and is checked
**per day** at its destination, so it moves as a unit and its partition can
never be torn. A constant column simply gives the same answer five times —
there is no special case.

`protected` is `True` for an elective-block column (Req 1) and for period 1 of
a class-section with a class master; neither may be shuffled.

### 2.2 `find_resolution_plans(db, class_section_id, period, target_period, *, max_moves=8, max_plans=5)`

Iterative deepening on move budget 1, 2, 3 … so the shortest plans are found
first, over an incremental index (`_Board`) mutated and undone in place — a
copy-the-state search was measured against the real timetable and did not
finish.

**Two debts, not one.** Landing on an occupied period creates *both* a
displaced occupant *and*, possibly, a teacher now double-booked elsewhere. The
search carries a queue of pending columns; an earlier version tracked one and
produced plans whose remaining clash was invisible to it (§7).

**Fixed obstacles.** Tukra rows keep their teacher busy and this cascade cannot
move them, so a destination they block is unavailable (`_Board.fixed`).

**Prune.** A branch with fewer moves left than pending debts cannot close.
Admissible, and what makes budget 7–8 usable on a full timetable.

**Verification gate.** Every candidate is staged, run through
`run_all_validations`, rolled back, and kept only if it adds no violation. The
search proposes; the validator disposes — so a constraint the search does not
model cannot reach the user as a valid option.

**Ranking:** fewest periods disturbed, then fewest teachers affected, then
fewest class-sections; duplicates removed by their set of moves.

`max_moves=8` because the school's timetable is full and ordinary requests need
seven (§6). An empty result is a real answer, not a failure to try.

## 3. Step-by-step approval and undo

```python
def open_plan_session(db, plan) -> PlanSession   # writes nothing
def approve_next_step(plan_session) -> list[Violation]   # stages 5 rows
def step_back(plan_session) -> list[Violation]
def commit_plan(plan_session, description="") -> int     # atomic; returns batch id
def cancel_plan(plan_session) -> None                    # DB untouched
```

One approved step = one whole-week column = five `UPDATE`s, staged inside the
same open transaction. **Nothing reaches disk until the last step is approved.**
`commit_plan` refuses while any step is unapproved — the gate
`commit_move_session` already applies to a manual cascade.

Deliberately **not** SAVEPOINT-based: sqlite3's implicit transaction handling
and explicit savepoint nesting fight each other, and a step is trivially
reversible on its own terms.

### 3.1 `change_log` — undo that survives a restart

```sql
CREATE TABLE IF NOT EXISTS change_log (
  id, batch_id, seq, assignment_id, from_period, to_period,
  description, committed_at, undone_at);
```

Created idempotently by `db.ensure_change_log`, called from `init_db` **and**
from `app._open_db` — the school's live timetable predates this feature and
rebuilding it is not an option.

`list_change_history(db)` and `undo_change(db, batch_id)` reverse a batch
newest-first in one transaction, refusing if it is already undone or if a row
it names has since been deleted. **This is not a second copy of the timetable**
(CLAUDE.md law 4.1): it records transitions, and the timetable is never read
back from it.

## 4. Tukry — the other half of Req 5

Extra periods never enter the cascade. What they needed was the fact the app
did not show: **the Class Editor's pickers listed every teacher, free or not.**

`operations.teachers_free_at(db, day, period)` answers it, and
`chain_move.open_extra_period_flow` offers only those teachers, with a count of
how many of the staff are free at that time.

## 5. Protecting the whole-week rule

`split_regular_slots(class_section_id, period)` records which periods are split
**on purpose**. Written by `set_split_regular`, and backfilled on first
creation from whatever multi-part columns already exist — those are the
school's real, working timetable, and flagging them would be calling correct
data an error.

`check_weekly_regular_columns(db)` reports any unregistered multi-part regular
column. **Deliberately not part of `run_all_validations`**: it asks a different
question — not "is this timetable valid" but "was a whole-week subject broken
up" — and the pre-registry fixtures are not wrong, merely unregistered. The
Validation tab shows it as its own section.

## 6. Measured against the real timetable

`data/timetable.db`, 630 slots, zero violations. Request: **10-A period 4
(Maths, Umair) → period 6**:

- 5 options offered, shortest 7 moves, found in **0.29 s**
- step-by-step approval showed outstanding clashes 20 → 10 → 20 → 30 → 15 → 15
  → **0**, with nothing written
- after commit: **0 violations**, 114 regular columns, only the 2 real splits
- after undo: **all 630 rows byte-identical to the original**

Over 25 random whole-week moves: **23 resolved**, shortest-plan lengths 2–7,
average 0.08 s, worst 0.26 s. The two that did not resolve within eight moves
are reported as such, with the reason, rather than papered over.

## 7. Acceptance Criteria

`tests/test_resolver.py` (18) and `tests/test_plan_session.py` (9):

- [ ] A weekly column is five rows; a split-regular is one slot with two parts;
      extra periods never appear as columns.
- [ ] **No plan ever moves a single day** — `test_a_plan_never_moves_a_single_day`.
- [ ] A free exchange is two moves; the shortest plan is offered first; at least
      two distinct options are offered when they exist.
- [ ] **Cross-class cascade is found** where no in-class rotation works —
      `test_cross_class_cascade_is_found`, the regression anchor: it fails
      against both shipped resolvers.
- [ ] Every plan's moves form closed cycles per class — vacated periods equal
      filled periods.
- [ ] No plan is offered when the target is a class-master lock; **no plan ever
      introduces a violation**.
- [ ] **Regressions found on the real data**: the requested move is itself
      checked for clashes; both the displaced and the blocked column are moved;
      a tukra blocks a destination it occupies.
- [ ] Approving part of a plan writes nothing; a step moves all five days;
      `step_back` reverses exactly one step; commit refuses while a step is
      unapproved.
- [ ] **Commit then undo restores every row**, including after reopening the
      database file; undo is refused twice; history reports the move count.
- [ ] `check_weekly_regular_columns` reports a broken-up subject that
      `check_split_regular` passes, and stays silent on a registered split.
- [ ] UI (`tests/test_ui_wiring.py`): a regular period reaches the weekly
      resolver, an extra period gets only free teachers, the walkthrough writes
      nothing on cancel, and undo is reachable from the app bar.

## 8. Out-of-Scope

- **Moving a column to a different class-section**, or changing who teaches it.
  A move is about *when*, never *who* — FEAT-041 changes teachers.
  **Amended by FEAT-091:** changing who teaches a column is no longer out of
  scope for the resolver — `find_staffing_plans` owns it, seeding the same
  search from a teacher-availability debt instead of a target period. The
  sentence remains true of `find_resolution_plans` specifically, and moving a
  column to a *different class-section* remains out of scope for good
  (a class's subject set is fixed).
- **Moving tukry between days** — the Class Editor already clears and fills
  extra cells; only the teacher picker needed fixing (§4).
- **Moving an elective block or a class-master period** — both are protected;
  the block editor (FEAT-054) moves a block as a unit.
- **Plans longer than eight moves.** Past that the honest answer is "no simple
  resolution", with OR-Tools (FEAT-061) offered as a second opinion.
- **Redoing an undone change** — undo is one-directional; re-running the plan is
  the redo.

## 9. Amendments to earlier specs

- **FEAT-044 §1** — its per-day, single-section displacement model no longer
  governs regular periods. The manual cascade survives as the explicit
  "move a single day instead" escape hatch, reachable when no plan is found,
  and labelled with what it does.
- **FEAT-012** — `check_split_regular` remains correct about *partitions* and is
  now understood to say nothing about *provenance*; §5 covers that gap.
- **FEAT-061** — `auto_resolve_move` is no longer the primary automatic route.
  It stays as the single-section second opinion and keeps its own spec.

---

**End of FEAT-090 Spec**
