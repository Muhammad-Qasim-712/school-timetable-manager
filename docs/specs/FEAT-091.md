# FEAT-091 — Staffing Changes with Chain Resolution (unassign, orphaned subjects, staffing plans)

**Phase:** P10
**Feature:** FEAT-091 (`timetable/resolver.py`, `operations.py` unassign +
`PlanSession` dispatch, `db.py` `change_log` migration, `ui/staffing.py`,
`ui/class_editor.py`, `ui/pickers.py`)
**Upstream deps:** FEAT-090 (weekly columns, `PlanSession`, `change_log`),
FEAT-045 (orphaning to the sentinel, `list_open_slots`), FEAT-080 (RefreshBus),
FEAT-082 (canonical pickers).
**Supersedes:** FEAT-041's flat clash preview as the primary route for changing
who teaches a regular period.

---

## 1. Goal

Req 4, and the half of Req 5 that FEAT-090 deliberately left alone. In the
user's words — *"we have to move a teacher to any class with any subject, so we
also need paths for such moves… one chain of slot changing action for moving our
intended teacher without any clash and then chain of slot changing for the
existing teacher."*

### 1.1 The app can change *when*, never *who*

FEAT-090 §8 states its own boundary:

> **Moving a column to a different class-section, or changing who teaches it.**
> A move is about *when*, never *who* — FEAT-041 changes teachers.

So every path that resolves a cascade keeps the teacher and the subject frozen.
`MoveStep` has no teacher field; the only two write statements in the whole
resolver — `_is_clean` and `operations._move_column` — are
`UPDATE assignments SET period = ?`. A staffing change is not representable, let
alone resolvable.

### 1.2 What "Change teacher / subject" does today

`cell_edit.build_reassign_dialog` is the opposite of the plan flow next to it in
the same menu:

- it edits **one day** (`reassign(db, assignment_id, …)`, one row), against a
  domain where a regular subject is a five-day column;
- its teacher dropdown lists **all 26 teachers, inactive and sentinel included,
  with no availability information at all** — you learn a teacher is busy only
  after picking them;
- its subject dropdown lists **all 16 subjects**, regardless of which class this
  is, though a class's subject set is fixed;
- the preview is a flat `"\n".join(v.detail …)` blob with no plan, no options and
  no way forward;
- and `reassign` commits unconditionally without re-validating, so a violating
  change is applyable.

Picking a busy teacher therefore produces a clash the user then owns, which is
precisely the situation Req 5 exists to resolve.

### 1.3 The two chains

The user's operation, stated concretely. 10-A period 4 is Biology, taught by
Maryam all week. Maryam is to be relieved of it and Sadia is to take it — but
Sadia already teaches 8-B period 4 all week.

1. **Unassign** Biology from Maryam in 10-A. The period is *not* deleted: 10-A
   still owes Biology at period 4, it simply has no teacher. This is a
   first-class state, not a gap (§2).
2. **Staff** the orphaned column to Sadia. She is busy at period 4, so the app
   must find the chain that frees her — relocating her 8-B column, which
   displaces its occupant, which may double-book a third teacher, and so on —
   *or* the chain that moves 10-A's Biology to a period where she is already
   free. Both are real answers and both are offered (§3).

## 2. The orphaned column

### 2.1 `preview_unassign_column(db, class_section_id, period)` / `unassign_column(db, class_section_id, period)`

Whole-week: `UPDATE assignments SET teacher_id = 0` on all five rows of the
column, keeping `subject_id`, `day`, `period`, `slot_type` and `group_type`.
Nothing is deleted — a departing teacher's slots are orphaned, never removed
(CLAUDE.md §7), and the same reasoning applies to a subject taken off a teacher.

**This needs no new validator**, which is worth stating because it looks like it
should. Verified against the existing checks:

| check | behaviour on an orphaned column | why it is right |
|---|---|---|
| `check_conservation` | silent — 630 rows still present, one per cell | the period is still owed and still counted |
| `check_teacher_clashes` | silent — excludes `SENTINEL_TEACHER_ID` in SQL (`validation.py:170`) | "Unassigned" is not a person who can be in two places |
| `check_vacancies` | counts the rows as **filled** for capacity, and emits one `VIOLATION_OPEN_SLOT` per row (`validation.py:221`) | the class's day is intact; what is missing is a teacher |
| `check_period_counts` | the outgoing teacher drops 5 under target | true, and the user should see it |

Preview stages and rolls back (the `preview_reassign` pattern,
`operations.py:121`); the applier commits. A function that computes must not
commit (CLAUDE.md law 4.3).

**Refusals** (`ValueError`, naming the reason): a protected column — an elective
block (Req 1) or period 1 of a class-section that has a class master — and a
tukra column, whose per-day slack is cleared by `clear_tukra` instead.

### 2.2 `list_orphaned_columns(db, class_section_id=None)`

```python
@dataclass(frozen=True)
class OrphanColumn:
    class_section_id: int
    class_section_name: str
    period: int
    subject_id: Optional[int]
    subject_label: str
    assignment_ids: tuple[int, ...]
    days: tuple[int, ...]
```

Column-grained. The existing `list_open_slots` (`operations.py:734`) is
row-grained and stays exactly as it is — the Open Slots screen is deliberately
slot-first (FEAT-084) and one orphaned column appears there as five rows, which
is correct for that screen and wrong for a dropdown.

**There is no class-subject table.** A class-section's subject set is implied by
its assignments, which is *why* unassign must orphan rather than delete: the
orphan is how the class keeps its subject while it has no teacher. This function
is what makes "10-A's own subjects" answerable at all.

### 2.3 The sentinel is not a busy teacher

`_Board.busy` is keyed `(teacher_id, day, period)` and `load_weekly_slots` feeds
it every regular row, teacher 0 included (`resolver.py:215-218`). Two orphaned
columns in different class-sections at the same period therefore collide on the
same key: `blockers()` reports a clash between two columns that have no teacher
at all, and `lift()`'s `del self.busy[…]` removes the *other* column's entry,
silently corrupting the index for the rest of the search.

**This is a live bug today, not one this feature introduces** — removing a
teacher orphans their whole workload (the PTI's departure orphaned 19 periods),
and any two of those at the same period are enough. It is simply unreachable in
the fixtures, which have no orphans.

The sentinel is skipped in `_Board.busy`, in `lift`/`drop` symmetrically, in
`blockers()`, and in the `fixed` set built by `find_resolution_plans`
(`resolver.py:445`). An orphan occupies its **cell** but no **teacher**.

## 3. Finding the plans

### 3.1 `_search_from(board, pending, holes, moved, budget, max_plans)` — one seedable search

FEAT-090's `_search` (`resolver.py:250`) already contains everything this feature
needs: a FIFO queue of pending debts, the set of holes that must be refilled, the
`moved` set, the `left < len(pending)` prune, holes-first candidate ordering, the
one-blocker-per-step cap, and the protected-column guards. What it does not have
is a way to start from anywhere but "lift this column and force it onto that
period".

The recursive body is extracted unchanged into `_search_from`, which takes the
initial `pending` / `holes` / `moved` directly. `_search` becomes FEAT-090's
seeding of it. **This is a pure refactor and its acceptance criterion is that
`tests/test_resolver.py` and `tests/test_plan_session.py` stay green without a
single edit** — the machinery is proven against the school's real timetable and
must not be re-derived.

### 3.2 `find_staffing_plans(db, class_section_id, period, teacher_id, *, max_moves=8, max_plans=5)`

The question has no `target_period`. The debt is *"make `teacher_id` free at
(class C, period P) on every day this column covers"*, and there are two honest
families of answer, both searched and then ranked together:

**(a) Clear the teacher's way.** Restaff the column in place, ask
`_Board.blockers` which columns hold that teacher at `period`, and seed
`_search_from` with those as pending debts. This is exactly the blocker case the
search already handles — a displaced column that also opens a hole in its own
class — so the cascade crosses class-sections by the same mechanism as FEAT-090.

**(b) Move the work to the teacher.** For each period `p` of this class where
`teacher_id` is free all week, reuse `find_resolution_plans(db, C, P, p)`
verbatim and append the staffing step at `p`.

Family (b) is often the shorter answer and would be invisible to a search that
only knew how to push other people out of the way. Offering both is the
difference between "here is what the app can do" and "here is what you would do".

**Ranking** reuses `_rank_and_dedupe` unchanged: fewest periods disturbed, then
fewest teachers, then fewest class-sections. An empty result is a real answer.

### 3.3 Workload is advisory, not structural

Measured on `data/timetable.db`: the 26 teachers' `target_periods` sum to
**exactly 630**, and **every teacher sits exactly on target** — `run_all_validations`
returns zero violations.

It follows that *any* staffing change necessarily takes one teacher over target
and another under it. `_is_clean` rejects a plan that adds **any** violation key
over baseline (`resolver.py:471`), so reused unchanged it would reject
essentially every staffing plan that exists. The gate is therefore parameterised
by the kinds it enforces:

- **Structural, hard** — conservation, teacher clashes, split-regular, class
  master locks, block integrity, vacancy. No plan may introduce one of these.
  The search proposes, the validator disposes, exactly as before.
- **Advisory, shown not enforced** — `VIOLATION_COUNT_UNDER` /
  `VIOLATION_COUNT_OVER`. The chooser and walkthrough carry the delta in words
  (*"Sadia 26 → 31 of 26 · Maryam 26 → 21 of 26"*). The user is told the cost and
  decides; the app neither hides it nor refuses on it.
- `VIOLATION_OPEN_SLOT` is *removed* by staffing an orphan. That is the point of
  the operation.

Suppressing the count violations silently would be the wrong fix; so would
blocking the feature on them. Naming them is the only honest option.

## 4. A step that changes staffing, not a period

### 4.1 `StaffStep`

```python
@dataclass(frozen=True)
class StaffStep:
    slot: WeeklySlot
    period: int
    to_teacher_id: int
    to_subject_id: Optional[int]
    from_teacher_id: int
    from_subject_id: Optional[int]
    reason: str
```

A plan's `steps` becomes `tuple[MoveStep | StaffStep, ...]`; every consumer
dispatches on type.

- `operations._restaff_column(db, assignment_ids, teacher_id, subject_id)` joins
  `_move_column` as the second write primitive.
- `PlanSession.approve_next_step` / `step_back` dispatch on the step type.
  Everything else about the session is unchanged: one approved step is one whole
  column, staged inside the same open transaction, and **nothing reaches disk
  until the last step is approved**.
- `describe_plan` gains one sentence form: *"Give 10-A Biology (period 4, all 5
  days) to Sadia — it had no teacher"*.
- **`chain_move.build_plan_chooser_dialog` and `build_plan_walkthrough_dialog`
  need no change at all.** They call `describe_plan(db, plan)` and the session
  verbs and nothing else, so they are already plan-shape agnostic — verified by
  reading them, not assumed.

### 4.2 `change_log` migration

The journal (`db.py:112`) records `from_period` / `to_period` only, so a staffing
change could neither be journalled nor undone. Four nullable columns are added:
`from_teacher_id`, `to_teacher_id`, `from_subject_id`, `to_subject_id`.

`ensure_change_log` (`db.py:165`) currently just runs `CREATE TABLE IF NOT
EXISTS`. It gains a `PRAGMA table_info(change_log)` probe and an `ALTER TABLE …
ADD COLUMN` for each missing column — idempotent and additive, following
`ensure_split_registry`'s existing pattern (`db.py:136`), because the school's
live database already exists and rebuilding it is not an acceptable upgrade.

`undo_change` restores whichever journalled columns are non-NULL, keeping its
existing refusals: already undone, or a row it names has since been deleted.

## 5. The screen

`timetable/ui/staffing.py`, mirroring `chain_move.py`'s structure.

**Class Editor cell menu** (`class_editor.py:449`), regular columns:

| Label | |
|---|---|
| `"Change teacher / subject…"` | routes to `open_staffing_flow` — whole-week and plan-driven — instead of `build_reassign_dialog` |
| `"Unassign the teacher (keep the subject)"` | **new** — §2.1, preview then confirm |
| `"Move to another slot…"` | unchanged (FEAT-090) |
| `"Delete (leave the slot open)"` | unchanged, and now visibly distinct from unassign |

Extra periods keep `chain_move.open_extra_period_flow` — a tukra is one day's
slack and none of this applies to it.

**`open_staffing_flow(page, db, bus, class_section_id, period)`**

- **Teacher dropdown** — every active teacher, annotated with availability at
  this period: `"Sadia — free all 5 days"` / `"Sadia — busy: 8B P4 (5 days)"`.
  Busy teachers are deliberately **not** filtered out. The tukra flow filters to
  free teachers and is right to; here a busy teacher is the *interesting* case,
  because a plan can clear them, and hiding them would hide the feature.
  `chain_move.py:536-553` already builds exactly this `busy_where` map and then
  discards it behind a free-only filter — it is lifted into `pickers.py` as
  `teacher_options_for_period(db, period)` and used from both places.
- **Subject dropdown** — this class-section's orphaned subjects from
  `list_orphaned_columns`, plus the column's current subject, pre-selected.
  Never `pickers.subject_options`: a class's subject set is fixed, and offering
  all 16 invites changing it by accident.
- **A free teacher** yields a one-step plan, so the surface is identical whether
  or not a cascade is needed.
- **A busy teacher** → `"Show me the ways"` → `find_staffing_plans` → the
  existing chooser → the existing walkthrough. No plans found → the honest
  message, plus the per-day escape hatch that FEAT-090 already offers.
- Every dropdown is wired with **`on_select`**; `ft.Dropdown` has no `on_change`
  and assigning one silently creates an inert attribute (CLAUDE.md §8).

`cell_edit.build_reassign_dialog` stays — the Grid tab shares it
(`cell_edit.py:96/146/190`) — but gains a banner naming the single day it edits
and a `"Do this for the whole week…"` button into `open_staffing_flow`, so a
per-day edit becomes a deliberate choice rather than the default. The button is
offered only for `slot_type='regular'` **and** only when the caller passed a
`RefreshBus`: an extra period has no column to change, and the staffing flow
signals its commit through the bus, so without one the screens would keep
showing the old timetable. The banner uses `pickers.DAY_NAMES` — the app has
one day vocabulary and a second spelling would be a second one.

## 6. Measured against the real timetable

`data/timetable.db` — 630 slots, 114 regular columns, `run_all_validations`
returns zero. Run on a copy, so these are observations rather than intentions.

**Unassign 10A period 4 (Maths).** 630 rows still present, **0 structural
violations**, **5 open-slot reports**, and the class still holds Maths at
period 4 with no teacher — `list_orphaned_columns(db, 17)` returns
`[(4, 'Math')]`.

**Give it to Sana, who teaches 8B at period 4.** One option, **3 steps, 0.14 s**:

```
1. Give 10A Math (period 4, all 5 days) to Sana — it had no teacher
2. Move 8B Isl (Sana) from period 4 to period 5, all 5 days — you asked for this
3. Move 8B G.Sc (Firdous) from period 5 to period 4 — closes the chain
```

Approving step by step, outstanding clashes went **5 → 5 → 0**, and a *second
connection* saw the unchanged database throughout — the check that actually
proves nothing reached disk, since reading back on the same connection sees
staged rows by design. After commit: 0 structural violations, 630 rows, 10A
period 4 taught by Sana. After undo: **every row identical** to before.

**25 random staffing requests**: **25 resolved** within eight moves, shortest
plans of 1–6 steps (median 4), **average 0.06 s, worst 0.11 s**. The best plan
kept the period the user asked for in 15 of them and moved the work in 10 —
both families earning their place.

### 6.1 The bug this run found

The first measurement offered only five-step plans that moved the subject to a
different period, and never the three-step one above. `_Board.busy` maps a
`(teacher, day, period)` to exactly **one** column, so building the board with
the restaffed column already in it overwrote the index entry for the very
blocker being searched for: `blockers()` reported nobody in the way and the
whole "clear the teacher's way" family returned nothing at any budget. Whether
it struck depended only on which class-section happened to be loaded last,
which is why no fixture caught it and why the failure looked like a ranking
preference rather than a fault. Both families now ask a board that does not yet
contain the restaffed column; `test_the_target_column_does_not_mask_its_own_blocker`
pins it, and fails against the code as first written.

## 6.2 Still owed by a human

Interactive behaviour cannot be verified in this environment — synthetic mouse
and keyboard input does not reach the Flutter window (P8-OVERVIEW §5), so no
click made here is evidence. What needs a person: opening the Class Editor,
clicking a regular period, checking that "Change teacher / subject…" offers the
class's own subjects and shows busy teachers with where they are, walking a plan
through step by step, and confirming Undo puts it back.

## 7. Acceptance Criteria

`tests/test_staffing.py` and additions to `tests/test_ui_wiring.py`:

- [ ] Unassign orphans all five days, keeps the subject and the period, keeps
      630 intact, adds `VIOLATION_OPEN_SLOT`, and adds no clash.
- [ ] Unassign is refused on an elective block, on a class-master period 1, and
      on a tukra, each with a reason.
- [ ] `preview_unassign_column` leaves the database untouched.
- [ ] **Two orphaned columns at the same period in different classes do not
      block each other** — `test_two_orphaned_columns_do_not_block_each_other`,
      the §2.3 regression anchor; it fails against the shipped `_Board`.
- [ ] `list_orphaned_columns` returns one entry per column, not per day.
- [ ] `_search_from` extraction changes no behaviour — `tests/test_resolver.py`
      and `tests/test_plan_session.py` pass **unedited**.
- [ ] A teacher who is free yields a one-step plan.
- [ ] A busy teacher yields a plan whose first step clears their conflicting
      column; both plan families (§3.2) are found; the shortest is offered first.
- [ ] **No staffing plan introduces a structural violation**, while workload
      counts are allowed to change — `test_a_staffing_plan_may_change_workload_but_not_structure`.
- [ ] A staffing step changes all five days; approving part of a plan writes
      nothing; `step_back` reverses exactly one step.
- [ ] **Commit then undo restores teacher, subject and period**, including after
      reopening the database file.
- [ ] `ensure_change_log` on a pre-migration database adds the four columns and
      leaves existing rows intact.
- [ ] UI: the Class Editor's "Change teacher / subject…" reaches
      `open_staffing_flow`; the subject list offers only this class's subjects;
      the teacher list shows busy teachers with where they are; the staffing
      walkthrough writes nothing until the last step.

## 8. Out-of-Scope

- **Moving a column to a different class-section.** Settled with the user: a
  class's subject set is fixed, and "move a teacher to another class" means
  staffing that other class's column. A column never leaves its class.
- **Automatic exchange of two teachers' duties.** Unassign is the explicit path;
  an app that silently swapped two people's weeks would be guessing.
- **Per-day staffing changes.** The whole-week rule (CLAUDE.md §7) stands.
  `build_reassign_dialog` remains as the deliberate single-day escape hatch.
- **Rebalancing workloads onto `target_periods`.** The app reports the delta
  (§3.3); choosing how to absorb it is the user's judgement, not a search.
- **Staffing an elective block or a class-master period.** Both stay protected;
  the block editor (FEAT-054) owns the one, the class-master toggle the other.

## 9. Amendments to earlier specs

- **FEAT-090 §8** — "changing who teaches it" is no longer out of scope for the
  resolver; it is owned by this spec. The sentence that a move is about *when*,
  never *who*, remains true of `find_resolution_plans` specifically.
- **FEAT-041** — `preview_reassign`/`reassign` remain correct for a single day
  and remain the Grid tab's path; they are no longer the primary route for
  changing who teaches a regular period.
- **FEAT-084** — `list_open_slots` keeps its row grain for the Open Slots
  screen; `list_orphaned_columns` is the column-grained sibling (§2.2), not a
  replacement.

## Cross-References

- CLAUDE.md §7 — the whole-week invariant, orphan-never-delete, the 630 law.
- CLAUDE.md law 4.3 — compute and commit are separate functions.
- CLAUDE.md §6 — a layer is done when a user can reach it; `test_ui_wiring.py`.
- CLAUDE.md §8 — `on_select`, not `on_change`.
- `docs/specs/FEAT-090.md` §2–§5 — the machinery this feature seeds differently.
- `docs/specs/FEAT-045.md` — orphaning to the sentinel on teacher departure.

---

**End of FEAT-091 Spec**
