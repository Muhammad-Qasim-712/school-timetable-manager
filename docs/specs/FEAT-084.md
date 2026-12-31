# FEAT-084 — Open Slots screen (every period that still needs a teacher, in one place)

**Phase:** P8 (audit remediation, post-delivery)
**Feature:** FEAT-084 (`timetable/ui/open_slots.py`)
**Upstream deps:** FEAT-045 (`list_open_slots`, `assign_open_slot`,
`reassign_all`), FEAT-080, FEAT-082.
**Downstream gates:** FEAT-086 — the status bar's "N need a teacher" is only
honest if there is somewhere to go and deal with them.

---

## 1. Goal

Reported by the user after delivery: deleting a teacher (the PTI) left **19
periods with nobody teaching them**, and there was no single place to see or fix
them.

The data-layer behaviour was already correct. `remove_teacher` **orphans** every
one of that teacher's assignment rows to the Unassigned sentinel rather than
deleting them (CLAUDE.md §7) — the period is still owed to the timetable, so
losing it silently would be far worse than leaving it visibly unstaffed. One
deletion can therefore strand a whole workload at once.

What was missing was somewhere to deal with the result. The only route was
Teachers → "Assign open slots", which asks for a **teacher first** and then
lists what they could take. That is backwards for the actual job: you have a
pile of orphaned periods and need to find someone for each of them.

## 2. Functional Requirements

### 2.1 `build_open_slots_screen(page, db, bus) -> ft.Control`

**Slot-first.** Every open slot is listed — class-section, day, period, subject
— each row carrying **its own teacher picker and its own Assign button**. No
mode to enter, no teacher to choose up front.

Three kinds appear, all from `list_open_slots` (FEAT-045), labelled so the user
knows what they are looking at:

| `source` | Label | What it needs |
|----------|-------|---------------|
| `orphan` | "teacher left" | a teacher (the row and its subject already exist) |
| `regular_gap` | "empty regular period" | a teacher **and** a subject |
| `tukra_gap` | "empty extra period" | a teacher **and** a subject |

Gap slots therefore also get a subject picker: unlike an orphan they have no row
yet, so there is nothing to inherit a subject from.

`describe_slot(slot)` renders the row header — *"6-A · Tue · P3 — Maths"* —
using FEAT-082's `DAY_NAMES`, never a raw day integer.

### 2.2 Bulk action — "give ALL unstaffed periods to X"

The leaver/replacement case is common enough to deserve one gesture:
`reassign_all(db, SENTINEL_TEACHER_ID, teacher_id)`. **This is a transfer the
Teachers panel could not express**, because its from-dropdown excludes id 0 —
which is correct there (the sentinel is not a person) and is exactly why this
screen needs FEAT-082's `include_sentinel` escape hatch.

### 2.3 Search

A search box filtering by class, subject, day or period, so a specific slot is
one type away rather than a scroll away — the same affordance Req 13 asks for on
the assignment picker, applied to the list that actually accumulates work.

### 2.4 Refresh

Every assign commits through `assign_open_slot`/`reassign_all` and then
`bus.notify()`, so the status bar's staffed count (FEAT-086) drops as the list
shortens — the two are views of the same fact and must never disagree
(CLAUDE.md law 4.1).

## 3. Acceptance Criteria

- [ ] After removing a teacher who held N periods, the screen lists exactly N
      slots, each labelled "teacher left", and offers N individual Assign
      actions — `test_open_slots_screen_lists_and_reassigns_a_departed_teachers_periods`.
- [ ] Assigning one slot removes exactly that slot from the list and leaves the
      others.
- [ ] The bulk action clears all of them in one step, via `reassign_all` from
      the sentinel.
- [ ] A `regular_gap`/`tukra_gap` row offers a subject picker; an `orphan` row
      does not need one.
- [ ] Verified against the real stranded load: all 19 listed, 19 individual
      assign actions, and the bulk action clears them.

## 4. Out-of-Scope

- **Deciding *who* should take a slot** (workload balancing, subject
  qualification). `teachers.target_periods` is validated by
  `check_period_counts`, which will report an over-target teacher after the
  fact; proposing an assignment is the solver's job (FEAT-060/061), not this
  screen's.
- **Filling gaps in bulk** — the bulk action covers orphans only, because a gap
  additionally needs a subject decision per slot.
- **Replacing the Teachers panel's "Assign open slots" flow** — it remains,
  teacher-first, for the opposite question ("what can this person pick up?").

## Cross-References

- **CLAUDE.md §7** — "a departing teacher's slots are orphaned to Unassigned,
  never deleted", the behaviour this screen exists to service.
- **CLAUDE.md law 4.1** — the reason this list and the status bar are two
  renders of one fact.
- **`docs/specs/FEAT-045.md` §2.5** — `list_open_slots`' three sources, reused
  unmodified.
- **`docs/specs/FEAT-086.md`** — the headline this screen is the remedy for.
- **MY_REQUIREMENTS Req 11, Req 13.**

---

**End of FEAT-084 Spec**
