"""Chain-of-clashes resolver — docs/specs/FEAT-090.md.

Req 5, and the one operation the school actually performs by hand: move a
teacher's period, then chase the clashes it sets off until the timetable
settles.

THE UNIT IS THE WEEKLY COLUMN, NOT THE CELL. A regular subject is taught by
one teacher for the whole week, so class 10-A period 4 is five assignment
rows that belong together. Moving one day of one of them is not a smaller
version of this operation — it is a corruption of the structure, and it is
what every move path in the app did before this module existed (`start_move`
takes a single assignment_id). Nothing caught it either: once the cascade
refilled the hole, `check_split_regular` saw a period with two parts whose
days partition cleanly and called it a legitimate split.

WHY THIS ALWAYS TERMINATES, which is also why the user's own procedure
works. Each class-section's regular periods are exactly full, so a column
cannot simply leave: the period it vacates must be taken by another column
of that same class, whose own period must be taken in turn. There are
finitely many periods and none may be left empty, so the chain must
re-enter a period already vacated — it closes into a cycle. That is the
"and then a period comes back to the one we started from" the user
described.

Only two facts decide whether a rotation is legal, and both are existing
validators, not new theory:

    one subject per class period      check_conservation
    one place per teacher at a time   check_teacher_clashes

The second is what makes this a *chain* rather than a swap: if a displaced
teacher already teaches another class at the destination period, that class
needs its own rotation. Same operation one level down, so one recursion
covers the whole problem.

A split-regular column (Req 12a) carries all of its parts and is checked
day by day at the destination — a constant column simply gives the same
answer five times, so there is no special case.

TUKRY ARE NOT HERE. Extra periods are per-day and never form a column; the
question there is only "which teacher is free at this day and period",
which `operations.teachers_free_at` answers directly. See FEAT-090.md §4.

Pure: no Flet, no OR-Tools, no file I/O (CLAUDE.md law 4.2).
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, replace
from typing import Optional

from timetable.models import (
    DAYS,
    SENTINEL_TEACHER_ID,
    VIOLATION_COUNT_OVER,
    VIOLATION_COUNT_UNDER,
    VIOLATION_OPEN_SLOT,
)
from timetable.validation import run_all_validations

# A plan longer than this stops being something a human can check by eye;
# past it the honest answer is "no simple resolution", not a longer chain.
# Eight rather than six because the school's own timetable needs seven for
# ordinary requests — it is full, so almost every move is a long rotation.
DEFAULT_MAX_MOVES = 8
DEFAULT_MAX_PLANS = 5


@dataclass(frozen=True)
class SlotPart:
    """One (teacher, subject) inside a weekly column. Normally the only one;
    a split-regular slot has two or more, partitioning the five days."""

    teacher_id: int
    subject_id: Optional[int]
    days: tuple[int, ...]


@dataclass(frozen=True)
class WeeklySlot:
    """One class-section's regular period, for the whole week — the unit
    that moves."""

    class_section_id: int
    period: int
    parts: tuple[SlotPart, ...]
    assignment_ids: tuple[int, ...]
    teacher_days: tuple[tuple[int, int], ...]  # (day, teacher_id), one per day
    protected: bool

    @property
    def key(self) -> tuple[int, int]:
        return (self.class_section_id, self.period)

    @property
    def teacher_ids(self) -> tuple[int, ...]:
        return tuple(sorted({part.teacher_id for part in self.parts}))


@dataclass(frozen=True)
class MoveStep:
    """One whole-week column moving from one period to another."""

    slot: WeeklySlot
    from_period: int
    to_period: int
    reason: str
    # Set when this move is what puts a teacher in two places at once — the
    # clash the NEXT step exists to clear. Naming it is the difference
    # between a list of moves and an explanation of the cascade.
    clash_teacher_id: Optional[int] = None


@dataclass(frozen=True)
class StaffStep:
    """One whole-week column changing hands. Unlike a MoveStep it does not
    move: the class keeps the subject at the same period, and only the
    teacher (and, where the caller asks for it, the subject) changes.

    `from_teachers` is per-row rather than a single id because a
    split-regular column (Req 12a) holds two teachers across the week, and
    undo has to put each row back where it came from — one id could not.
    """

    slot: WeeklySlot
    period: int
    to_teacher_id: int
    to_subject_id: Optional[int]
    from_teachers: tuple[tuple[int, int], ...]  # (assignment_id, teacher_id)
    from_subject_id: Optional[int]
    reason: str

    # A staffing step stays put. Naming its period on both sides lets the
    # ranking and dedupe treat both kinds of step uniformly.
    @property
    def from_period(self) -> int:
        return self.period

    @property
    def to_period(self) -> int:
        return self.period

    @property
    def from_teacher_id(self) -> int:
        """The teacher losing the column, when there is only one — which is
        every case except a split-regular."""
        distinct = {teacher_id for _, teacher_id in self.from_teachers}
        return distinct.pop() if len(distinct) == 1 else SENTINEL_TEACHER_ID


@dataclass(frozen=True)
class ResolutionPlan:
    steps: tuple[MoveStep, ...]
    teachers_touched: tuple[int, ...]
    class_sections_touched: tuple[int, ...]


# ---------------------------------------------------------------------------
# Reading the timetable as columns
# ---------------------------------------------------------------------------


def load_weekly_slots(db: sqlite3.Connection) -> dict[tuple[int, int], WeeklySlot]:
    """Every regular period of every class-section, as one movable column.

    Extra (tukra) periods are deliberately absent: they are per-day and are
    a different problem (module docstring).
    """
    rows = db.execute(
        "SELECT class_section_id, period, day, id, teacher_id, subject_id, group_type "
        "FROM assignments WHERE slot_type = 'regular' "
        "ORDER BY class_section_id, period, day, id"
    ).fetchall()

    grouped: dict[tuple[int, int], list] = {}
    for cs_id, period, day, row_id, teacher_id, subject_id, group_type in rows:
        grouped.setdefault((cs_id, period), []).append(
            (day, row_id, teacher_id, subject_id, group_type)
        )

    slots: dict[tuple[int, int], WeeklySlot] = {}
    for (cs_id, period), entries in grouped.items():
        by_combo: dict[tuple[int, Optional[int]], list[int]] = {}
        teacher_days: dict[int, int] = {}
        for day, _row_id, teacher_id, subject_id, _group_type in entries:
            by_combo.setdefault((teacher_id, subject_id), []).append(day)
            teacher_days[day] = teacher_id
        parts = tuple(
            SlotPart(teacher_id=t, subject_id=s, days=tuple(sorted(set(days))))
            for (t, s), days in sorted(by_combo.items())
        )
        protected = _is_locked(period, entries)
        slots[(cs_id, period)] = WeeklySlot(
            class_section_id=cs_id,
            period=period,
            parts=parts,
            assignment_ids=tuple(sorted(e[1] for e in entries)),
            teacher_days=tuple(sorted(teacher_days.items())),
            protected=protected,
        )
    return slots


def _is_locked(period: int, entries) -> bool:
    """FEAT-102: what no generated plan may move or restaff.

    Period 1 is the class teacher's in every class of this school. That used
    to be locked only when a class_masters row existed, and the live
    timetable has none, so plans freely shuffled period 1. The 9th/10th
    Comp/Bio pair splits each section in half (half to the lab, half to
    Biology), so neither half can trade places with a whole-class subject; it
    is an elective block and moves only as one (Req 1). Electives exist only
    for the two-section grades 9 and 10, so Computer elsewhere stays movable.
    """
    return period == 1 or any(e[4] == "elective_block" for e in entries)


def lock_reason(
    db: sqlite3.Connection, class_section_id: int, period: int
) -> Optional[str]:
    """Why no generated plan may touch this class-period, in the user's words,
    or None when nothing locks it. Lets a screen say exactly why instead of a
    vague "may be locked" after an empty search (FEAT-102)."""
    if period == 1:
        return (
            "Period 1 is the class teacher's period, and no suggested plan "
            "moves or restaffs it. Change the class teacher by hand in the "
            "Class Editor."
        )
    if db.execute(
        "SELECT 1 FROM assignments WHERE class_section_id = ? AND period = ? "
        "AND group_type = 'elective_block' LIMIT 1",
        (class_section_id, period),
    ).fetchone():
        return (
            "This is the Comp/Bio pair: half of each section is in the lab for "
            "Computer and half stays for Biology, so neither half can trade "
            "places with a whole-class subject. It moves only as a pair, on "
            "the Electives tab."
        )
    return None


def _touches_lock(steps) -> bool:
    """FEAT-102 safety net. The search already refuses locked columns; this
    is the last check before anything reaches the user, so a plan that would
    disturb period 1 or a Comp/Bio pair is discarded whole, never shown."""
    return any(
        step.slot.protected or 1 in (step.from_period, step.to_period)
        for step in steps
    )


def _regular_periods(slots) -> dict[int, list[int]]:
    """class_section_id -> the periods that actually hold a regular column.

    Derived from the timetable itself, so a column can never land on an
    extra period and disturb a day's regular/extra composition.
    """
    periods: dict[int, list[int]] = {}
    for cs_id, period in slots:
        periods.setdefault(cs_id, []).append(period)
    for values in periods.values():
        values.sort()
    return periods


# ---------------------------------------------------------------------------
# The search
# ---------------------------------------------------------------------------


class _Board:
    """Mutable index over the columns, changed and unchanged in place.

    A copy-the-whole-state search was measured against the real timetable
    and did not finish; this one answers in single-digit milliseconds.
    """

    def __init__(
        self,
        slots: dict[tuple[int, int], WeeklySlot],
        fixed: Optional[set[tuple[int, int, int]]] = None,
    ) -> None:
        self.slots = slots
        # (teacher, day, period) commitments this search may not move — the
        # tukra rows. An extra period is per-day slack and belongs to the
        # other half of Req 5, but it still occupies its teacher, so a
        # cascade that ignored it would propose a plan with a real clash in
        # it. Found the hard way: the first version did, against the
        # school's own timetable.
        self.fixed = fixed or set()
        self.at: dict[tuple[int, int], int] = {k: k[1] for k in slots}
        self.cell: dict[tuple[int, int], tuple[int, int]] = {
            (k[0], k[1]): k for k in slots
        }
        self.busy: dict[tuple[int, int, int], tuple[int, int]] = {}
        for key, slot in slots.items():
            for day, teacher_id in self._staffed_days(slot):
                self.busy[(teacher_id, day, slot.period)] = key

    @staticmethod
    def _staffed_days(slot: WeeklySlot):
        """The (day, teacher) pairs that actually occupy a person.

        An orphaned column — one whose teacher left, or whose subject was
        taken off them (FEAT-091 §2) — carries the sentinel on every day. It
        still owns its CELL, but it keeps nobody busy, so it must never
        reach the teacher index: two orphans at the same period in different
        class-sections would otherwise collide on the single key
        (0, day, period), report each other as clashing, and delete each
        other's entry on `lift`.
        """
        return (
            (day, teacher_id)
            for day, teacher_id in slot.teacher_days
            if teacher_id != SENTINEL_TEACHER_ID
        )

    def is_immovably_busy(self, key, period: int) -> bool:
        return any(
            (teacher_id, day, period) in self.fixed
            for day, teacher_id in self._staffed_days(self.slots[key])
        )

    def lift(self, key) -> int:
        period = self.at.pop(key)
        del self.cell[(key[0], period)]
        for day, teacher_id in self._staffed_days(self.slots[key]):
            del self.busy[(teacher_id, day, period)]
        return period

    def drop(self, key, period: int) -> None:
        self.at[key] = period
        self.cell[(key[0], period)] = key
        for day, teacher_id in self._staffed_days(self.slots[key]):
            self.busy[(teacher_id, day, period)] = key

    def blockers(self, key, period: int) -> set:
        """Columns elsewhere that keep this one's teachers busy at `period`
        — checked per day, so a split column is handled correctly. An
        unstaffed column has no teachers and so is blocked by nobody."""
        found = set()
        for day, teacher_id in self._staffed_days(self.slots[key]):
            other = self.busy.get((teacher_id, day, period))
            if other is not None and other != key:
                found.add(other)
        return found


def _search_from(
    board: _Board,
    pending,
    holes,
    moved,
    budget: int,
    max_plans: int,
    forced: Optional[int] = None,
):
    """Depth-first to at most `budget` moves, from any starting debt.

    Callers use iterative deepening, so the first budget that yields anything
    yields the shortest plans there are.

    The seeding is the only thing that differs between the two questions this
    module answers. FEAT-090 asks "put THIS column on THAT period" and seeds
    one debt with `forced` set; FEAT-091 asks "free this teacher here" and
    seeds the columns that keep them busy. Everything past this point — the
    debt queue, the holes, the prune, the ordering, the one-blocker cap — is
    the same machinery, and it is the machinery that was measured against the
    school's real timetable. Re-deriving it for the second question would
    have meant re-earning all of that.
    """
    periods = _regular_periods(board.slots)
    found: list[list[MoveStep]] = []

    def step(pending, holes, moved, plan, left, forced=None):
        """`pending` is every column currently without a home.

        There can be TWO at once, which an earlier version missed and the
        school's own timetable caught: landing on an occupied period both
        displaces its occupant AND can put the arriving teacher in two
        classes at once. Tracking only one of those debts produced plans
        whose remaining clash was simply invisible to the search.
        """
        if len(found) >= max_plans:
            return
        if not pending:
            if not holes:
                found.append(list(plan))
            return
        # Every outstanding debt costs at least one move, so a branch with
        # fewer moves left than debts cannot possibly close. Admissible —
        # it never discards a plan that exists — and it is what keeps the
        # deeper budgets usable on a full 630-slot timetable.
        if left < len(pending):
            return
        (homeless, came_from), rest = pending[0], pending[1:]
        slot = board.slots[homeless]
        if slot.protected:
            return
        cs_id = homeless[0]
        # Closing the chain into an existing hole is what a human tries
        # first, and it is also what terminates the cascade — so try it
        # before anything that extends the chain.
        candidates = (
            [forced]
            if forced is not None
            else sorted(
                periods.get(cs_id, ()),
                key=lambda p: (0 if (cs_id, p) in holes else 1, p),
            )
        )
        for period in candidates:
            if period == came_from and forced is None:
                continue
            # A tukra keeps its teacher busy and this cascade cannot move
            # it, so a destination it blocks is simply not available.
            if board.is_immovably_busy(homeless, period):
                continue
            into_hole = (cs_id, period) in holes
            occupant = None if into_hole else board.cell.get((cs_id, period))
            if not into_hole:
                if occupant is None or occupant in moved:
                    continue
                if board.slots[occupant].protected:
                    continue
            blocking = board.blockers(homeless, period) - (
                {occupant} if occupant else set()
            )
            # More than one teacher in the way means two independent
            # cascades from one step; that is past what a person can follow,
            # and the shorter plans do not need it.
            if len(blocking) > 1 or (blocking & moved):
                continue
            blocker = next(iter(blocking)) if blocking else None
            if blocker is not None and board.slots[blocker].protected:
                continue

            if occupant is not None:
                occupant_period = board.lift(occupant)
            if blocker is not None:
                blocker_period = board.lift(blocker)
            board.drop(homeless, period)

            remaining_holes = set(holes)
            remaining_holes.discard((cs_id, period))
            next_pending = list(rest)
            next_moved = moved | {homeless}
            if occupant is not None:
                # Its cell is taken; it needs another period of its own class.
                next_pending.append((occupant, period))
                next_moved.add(occupant)
            if blocker is not None:
                # Its teacher is now needed elsewhere at this period, so it
                # has to move — and the period it leaves becomes a hole.
                next_pending.append((blocker, blocker_period))
                next_moved.add(blocker)
                remaining_holes.add((blocker[0], blocker_period))

            step(
                tuple(next_pending),
                remaining_holes,
                next_moved,
                plan
                + [
                    MoveStep(
                        slot,
                        came_from,
                        period,
                        "you asked for this"
                        if not plan
                        else _reason(holes, cs_id, period),
                        clash_teacher_id=(
                            _shared_teacher(slot, board.slots[blocker])
                            if blocker is not None
                            else None
                        ),
                    )
                ],
                left - 1,
            )

            board.lift(homeless)
            if blocker is not None:
                board.drop(blocker, blocker_period)
            if occupant is not None:
                board.drop(occupant, occupant_period)
            if len(found) >= max_plans:
                return

    step(tuple(pending), set(holes), set(moved), [], budget, forced=forced)
    return found


def _search(board: _Board, origin, target_period: int, budget: int, max_plans: int):
    """FEAT-090's question: move this column to that period.

    The requested move goes through exactly the same machinery as every
    displaced one — it is just a column that has to land on a period the
    caller chose. An earlier version placed it directly and skipped the
    teacher check on it, which produced plans whose very first step put a
    teacher in two classes at once.
    """
    cs_id = origin[0]
    origin_period = board.lift(origin)
    try:
        return _search_from(
            board,
            ((origin, origin_period),),
            {(cs_id, origin_period)},
            {origin},
            budget,
            max_plans,
            forced=target_period,
        )
    finally:
        board.drop(origin, origin_period)


def _reason(holes, cs_id, period) -> str:
    if (cs_id, period) in holes:
        return "closes the chain"
    return f"takes period {period}"


def _shared_teacher(one: WeeklySlot, other: WeeklySlot) -> Optional[int]:
    shared = set(one.teacher_ids) & set(other.teacher_ids)
    return sorted(shared)[0] if shared else None


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def find_resolution_plans(
    db: sqlite3.Connection,
    class_section_id: int,
    period: int,
    target_period: int,
    *,
    max_moves: int = DEFAULT_MAX_MOVES,
    max_plans: int = DEFAULT_MAX_PLANS,
) -> list[ResolutionPlan]:
    """Ways to move one whole-week regular column to another period.

    Returns the shortest plans first, ranked, each already proved clean
    against `run_all_validations`. An empty list means no resolution within
    `max_moves` — a real answer, not a failure to try (FEAT-090.md §2.6).
    """
    slots = load_weekly_slots(db)
    origin = slots.get((class_section_id, period))
    if origin is None:
        raise ValueError(
            f"class-section {class_section_id} has no regular column at period {period}"
        )
    if target_period == period:
        return []
    if origin.protected:
        return []
    target = slots.get((class_section_id, target_period))
    if target is not None and target.protected:
        return []
    if target is None and target_period not in _regular_periods(slots).get(
        class_section_id, ()
    ):
        # An extra period, or one outside the class's day. Moving a regular
        # column there would break the day's regular/extra composition.
        return []

    baseline = _violation_keys(run_all_validations(db), _TRAVELS_WITH_THE_ROW)
    # An unstaffed extra period occupies nobody, so it obstructs nobody —
    # same reasoning as _Board._staffed_days.
    fixed = {
        (teacher_id, day, period)
        for teacher_id, day, period in db.execute(
            "SELECT teacher_id, day, period FROM assignments "
            "WHERE slot_type != 'regular' AND teacher_id != ?",
            (SENTINEL_TEACHER_ID,),
        )
    }

    raw: list[list[MoveStep]] = []
    for budget in range(1, max_moves + 1):
        board = _Board(slots, fixed)
        # Over-collect: some candidates are dropped by the validation gate
        # below, and a plan that is merely a re-ordering of another is not a
        # second option worth showing.
        raw = _search(board, origin.key, target_period, budget, max_plans * 4)
        raw = [
            steps
            for steps in raw
            if not _touches_lock(steps)
            and _is_clean(db, steps, baseline, _TRAVELS_WITH_THE_ROW)
        ]
        if raw:
            break

    plans = [_to_plan(steps) for steps in raw]
    return _rank_and_dedupe(plans, max_plans)


def _violation_keys(violations, ignore_kinds=frozenset()) -> set:
    return {
        (v.kind, v.day, v.period, v.detail)
        for v in violations
        if v.kind not in ignore_kinds
    }


# A violation of this kind is a STAFFING fact, not a structural one, and it
# travels with the rows it describes. Moving an unstaffed column changes the
# period in every one of its open-slot violations, so a key that includes the
# period reads them as five brand-new problems and the gate rejects a plan
# that did nothing wrong. The result was that no plan relocating an unstaffed
# column could ever be offered — a class with one open period could not be
# rearranged at all. Structural kinds stay enforced; this one is reported by
# check_vacancies and shown in the app regardless of what any plan does.
_TRAVELS_WITH_THE_ROW = frozenset({VIOLATION_OPEN_SLOT})


def _is_clean(
    db: sqlite3.Connection, steps, baseline: set, ignore_kinds=frozenset()
) -> bool:
    """Stage the whole plan, ask the real validator, roll back.

    The search proposes and the validator disposes: a plan that adds a
    single structural violation is discarded here rather than shown. This is
    what makes a constraint the search does not know about unable to reach
    the user as a valid option.

    `ignore_kinds` names the kinds this caller treats as advisory — see
    `_TRAVELS_WITH_THE_ROW`, and FEAT-091 §3.3 for the workload counts, which
    every staffing change necessarily disturbs.
    """
    try:
        for step in steps:
            stage_step(db, step)
        after = _violation_keys(run_all_validations(db), ignore_kinds)
    finally:
        db.rollback()
    return not (after - baseline)


def stage_step(db: sqlite3.Connection, step) -> None:
    """Write one step into the open transaction. The single place that knows
    how each kind of step is applied, so the gate, the step-by-step approval
    and the undo journal cannot drift apart.
    """
    ids = step.slot.assignment_ids
    marks = ",".join("?" * len(ids))
    if isinstance(step, StaffStep):
        db.execute(
            f"UPDATE assignments SET teacher_id = ? WHERE id IN ({marks})",
            (step.to_teacher_id, *ids),
        )
        # Only touch the subject when the caller actually chose one. A
        # split-regular column carries two, and overwriting both with one
        # would silently merge two subjects into one.
        if step.to_subject_id is not None:
            db.execute(
                f"UPDATE assignments SET subject_id = ? WHERE id IN ({marks})",
                (step.to_subject_id, *ids),
            )
        return
    db.execute(
        f"UPDATE assignments SET period = ? WHERE id IN ({marks})",
        (step.to_period, *ids),
    )


def _to_plan(steps) -> ResolutionPlan:
    return ResolutionPlan(
        steps=tuple(steps),
        teachers_touched=tuple(
            sorted({t for s in steps for t in s.slot.teacher_ids})
        ),
        class_sections_touched=tuple(
            sorted({s.slot.class_section_id for s in steps})
        ),
    )


def _rank_and_dedupe(plans, max_plans: int) -> list[ResolutionPlan]:
    """Fewest periods disturbed first, then fewest teachers affected, then
    fewest class-sections — the user's own ordering."""
    seen = set()
    unique = []
    for plan in plans:
        signature = frozenset(
            (s.slot.class_section_id, s.from_period, s.to_period) for s in plan.steps
        )
        if signature in seen:
            continue
        seen.add(signature)
        unique.append(plan)
    unique.sort(
        key=lambda p: (
            len(p.steps),
            len(p.teachers_touched),
            len(p.class_sections_touched),
            tuple((s.slot.class_section_id, s.from_period, s.to_period) for s in p.steps),
        )
    )
    return unique[:max_plans]


# ---------------------------------------------------------------------------
# Saying it in words
# ---------------------------------------------------------------------------


def revert_step(db: sqlite3.Connection, step) -> None:
    """Put one step back — the exact inverse of stage_step, and next to it
    so the two cannot drift apart.

    A staffing step is reverted row by row, because a split-regular column
    (Req 12a) carries a different teacher on days 1-3 than on days 4-5 and a
    single UPDATE would flatten both onto one person.
    """
    ids = step.slot.assignment_ids
    marks = ",".join("?" * len(ids))
    if isinstance(step, StaffStep):
        for assignment_id, teacher_id in step.from_teachers:
            db.execute(
                "UPDATE assignments SET teacher_id = ? WHERE id = ?",
                (teacher_id, assignment_id),
            )
        if step.to_subject_id is not None and step.from_subject_id is not None:
            db.execute(
                f"UPDATE assignments SET subject_id = ? WHERE id IN ({marks})",
                (step.from_subject_id, *ids),
            )
        return
    db.execute(
        f"UPDATE assignments SET period = ? WHERE id IN ({marks})",
        (step.from_period, *ids),
    )


# ---------------------------------------------------------------------------
# FEAT-091 — the staffing question
#
# "Make this teacher free at this class-period." There is no target period
# here; the debt is a person's availability. Two families of answer, and a
# search that knew only one of them would keep proposing the long way round.
# ---------------------------------------------------------------------------

# Every teacher in the school's roster is already exactly on target and the
# targets sum to exactly 630, so ANY staffing change puts one teacher over
# and another under. Enforcing counts here would reject the feature outright;
# suppressing them would be dishonest. They are reported to the user instead
# (FEAT-091 §3.3), which is the only honest option of the three.
_STAFFING_ADVISORY = _TRAVELS_WITH_THE_ROW | {
    VIOLATION_COUNT_UNDER,
    VIOLATION_COUNT_OVER,
}


def _restaffed(slot: WeeklySlot, teacher_id: int, subject_id) -> WeeklySlot:
    """The same column as it would be after the change, so the search sees
    the new teacher's commitments rather than the old one's."""
    return replace(
        slot,
        parts=(
            SlotPart(
                teacher_id=teacher_id,
                subject_id=subject_id,
                days=tuple(day for day, _ in slot.teacher_days),
            ),
        ),
        teacher_days=tuple((day, teacher_id) for day, _ in slot.teacher_days),
    )


def _current_staffing(db: sqlite3.Connection, class_section_id: int, period: int):
    rows = db.execute(
        "SELECT id, teacher_id, subject_id FROM assignments "
        "WHERE class_section_id = ? AND period = ? AND slot_type = 'regular' "
        "ORDER BY id",
        (class_section_id, period),
    ).fetchall()
    subjects = {subject_id for _, _, subject_id in rows}
    return (
        tuple((row_id, teacher_id) for row_id, teacher_id, _ in rows),
        subjects.pop() if len(subjects) == 1 else None,
    )


def find_staffing_plans(
    db: sqlite3.Connection,
    class_section_id: int,
    period: int,
    teacher_id: int,
    *,
    subject_id: Optional[int] = None,
    max_moves: int = DEFAULT_MAX_MOVES,
    max_plans: int = DEFAULT_MAX_PLANS,
) -> list[ResolutionPlan]:
    """docs/specs/FEAT-091.md §3.2. Ways to give this class-period to this
    teacher, shortest first. An empty list is a real answer.
    """
    if teacher_id == SENTINEL_TEACHER_ID:
        raise ValueError(
            "use unassign_column to leave a period unstaffed; 'Unassigned' is "
            "not a teacher a plan can schedule"
        )

    slots = load_weekly_slots(db)
    origin = slots.get((class_section_id, period))
    if origin is None:
        raise ValueError(
            f"class-section {class_section_id} has no regular period {period}"
        )
    if origin.protected:
        return []

    from_teachers, from_subject_id = _current_staffing(db, class_section_id, period)
    if from_teachers and {t for _, t in from_teachers} == {teacher_id}:
        return []  # already theirs; nothing to plan

    baseline = _violation_keys(run_all_validations(db), _STAFFING_ADVISORY)
    fixed = {
        (busy_teacher, day, busy_period)
        for busy_teacher, day, busy_period in db.execute(
            "SELECT teacher_id, day, period FROM assignments "
            "WHERE slot_type != 'regular' AND teacher_id != ?",
            (SENTINEL_TEACHER_ID,),
        )
    }

    def staff_step(at_period: int, reason: str) -> StaffStep:
        return StaffStep(
            slot=origin,
            period=at_period,
            to_teacher_id=teacher_id,
            # Default to what the class already has: changing who teaches a
            # period must not change what the class is taught (§1).
            to_subject_id=subject_id if subject_id is not None else from_subject_id,
            from_teachers=from_teachers,
            from_subject_id=from_subject_id,
            reason=reason,
        )

    restaffed = _restaffed(origin, teacher_id, subject_id or from_subject_id)
    candidates: list[list] = []
    for budget in range(0, max_moves + 1):
        candidates.extend(
            _clear_the_way(
                slots, restaffed, fixed, budget, max_plans, staff_step, period
            )
        )
        candidates.extend(
            _move_the_work(
                db, slots, restaffed, fixed, budget, max_plans, staff_step,
                class_section_id, period, max_moves,
            )
        )
        clean = [
            steps
            for steps in candidates
            if not _touches_lock(steps)
            and _is_clean(db, steps, baseline, _STAFFING_ADVISORY)
        ]
        if clean:
            ranked = _rank_and_dedupe(
                [_to_plan(steps) for steps in clean], max_plans * 8
            )
            return _one_of_each_approach(ranked, max_plans, period)
    return []


def _one_of_each_approach(
    plans: list[ResolutionPlan], limit: int, asked_for: int
):
    """Offer meaningfully different answers, not several spellings of one.

    Ranking alone does not do this here. Every "move the work to period p"
    plan touches one class-section and every "clear their way" plan touches
    two, so the ranking's fewest-classes tie-break sorts ALL of the first
    family ahead of ALL of the second: with the default of five options the
    user would have seen six variants of the same idea and never learned that
    the other approach existed at all. Measured on the two-section fixture,
    where the two families produce six plans each of identical length.

    The staffing period is what actually distinguishes an approach — staying
    put means clearing the teacher's way, moving means bringing the work to
    them — so take the best of each in turn.
    """
    groups: dict[int, list[ResolutionPlan]] = {}
    for plan in plans:
        where = next(
            (s.period for s in plan.steps if isinstance(s, StaffStep)), None
        )
        groups.setdefault(where, []).append(plan)

    # The period the user actually pointed at goes first. Leaving the column
    # where it is and clearing the teacher's way is the literal answer to
    # what was asked; bringing the work to a different period is the
    # compromise, however short it happens to be. Ranking alone buries the
    # literal answer, because it always touches one more class-section.
    order = sorted(groups, key=lambda where: (where != asked_for, where))
    chosen: list[ResolutionPlan] = []
    while len(chosen) < limit and any(groups.values()):
        for where in order:
            queue = groups[where]
            if queue and len(chosen) < limit:
                chosen.append(queue.pop(0))
    # Shortest first, and nothing else: _rank_and_dedupe has already ranked
    # fully WITHIN each group, and Python's stable sort keeps the round-robin
    # order for equal lengths — which is what puts the asked-for period at
    # the top when the options are the same size.
    chosen.sort(key=lambda p: len(p.steps))
    return chosen


def _clear_the_way(
    slots, restaffed: WeeklySlot, fixed, budget, max_plans, staff_step, period
) -> list[list]:
    """Family (a): relocate whatever keeps this teacher busy at `period`."""
    target = restaffed.key
    teacher_id = restaffed.teacher_days[0][1]
    days = [day for day, _ in restaffed.teacher_days]

    if any((teacher_id, day, period) in fixed for day in days):
        # An extra period holds them there, and this cascade cannot move one.
        return []

    # Ask the ORIGINAL board who is in the way, before the target is
    # restaffed. _Board.busy maps a (teacher, day, period) to exactly ONE
    # column, so a board built with the restaffed column already in it has
    # overwritten the entry for the very blocker being looked for — it then
    # reports nobody in the way and this whole family silently produces
    # nothing. Found against the school's real timetable, where every plan
    # offered was the compromise and the literal answer never appeared.
    board = _Board(dict(slots), fixed)
    blocking = {board.busy.get((teacher_id, day, period)) for day in days} - {
        None,
        target,
    }
    if any(board.slots[key].protected for key in blocking):
        return []
    if not blocking:
        return [[staff_step(period, "you asked for this")]] if budget == 0 else []
    if budget < len(blocking):
        return []

    pending, holes, moved = [], set(), set()
    for key in sorted(blocking):
        at = board.lift(key)
        pending.append((key, at))
        holes.add((key[0], at))
        moved.add(key)

    # Only now, with the teacher's slots at this period actually free, can
    # the target take them over without colliding in the index.
    board.lift(target)
    board.slots[target] = restaffed
    board.drop(target, period)
    found = _search_from(board, tuple(pending), holes, moved, budget, max_plans * 4)
    first = staff_step(period, "you asked for this")
    return [[first, *steps] for steps in found]


def _move_the_work(
    db, slots, restaffed, fixed, budget, max_plans, staff_step,
    class_section_id, period, max_moves,
) -> list[list]:
    """Family (b): leave the other class alone and bring this column to a
    period the teacher is already free for. Often the shorter answer, and
    invisible to a search that only knows how to displace people."""
    if budget < 1:
        return []
    out: list[list] = []
    # Same caution as _clear_the_way: ask a board that does NOT already hold
    # the restaffed column, or its own entry masks whoever is really there.
    probe = _Board(dict(slots), fixed)
    teacher_id = restaffed.teacher_days[0][1]
    days = [day for day, _ in restaffed.teacher_days]
    for target_period in _regular_periods(slots).get(class_section_id, ()):
        if target_period == period:
            continue
        if any((teacher_id, day, target_period) in fixed for day in days):
            continue
        occupied = {
            probe.busy.get((teacher_id, day, target_period)) for day in days
        } - {None, restaffed.key}
        if occupied:
            continue
        for plan in find_resolution_plans(
            db,
            class_section_id,
            period,
            target_period,
            max_moves=min(budget, max_moves),
            max_plans=max_plans,
        ):
            if len(plan.steps) > budget:
                continue
            # The staffing goes LAST here, unlike family (a). This column
            # has to arrive at the period before it can be handed over, and
            # a plan that reads "give 10-A Maths (period 1) to Sana" above
            # the move that puts it at period 1 describes itself backwards.
            out.append([*plan.steps, staff_step(target_period, "and then it is theirs")])
    return out


def describe_plan(db: sqlite3.Connection, plan: ResolutionPlan) -> list[str]:
    """One plain sentence per step — what the UI shows before anything is
    approved, and what the change log stores afterwards."""
    names = dict(db.execute("SELECT id, name FROM class_sections"))
    teachers = dict(db.execute("SELECT id, short_name FROM teachers"))
    subjects = dict(db.execute("SELECT id, short_form FROM subjects"))

    lines = []
    for step in plan.steps:
        who = " / ".join(
            f"{subjects.get(part.subject_id, 'extra')} ({teachers.get(part.teacher_id, '?')})"
            for part in step.slot.parts
        )
        if isinstance(step, StaffStep):
            subject = subjects.get(step.to_subject_id) or subjects.get(
                step.from_subject_id, "this period"
            )
            losing = teachers.get(step.from_teacher_id)
            lines.append(
                f"Give {names.get(step.slot.class_section_id, step.slot.class_section_id)} "
                f"{subject} (period {step.period}, all {len(list(DAYS))} days) to "
                f"{teachers.get(step.to_teacher_id, '?')}"
                + (
                    f" — {losing} no longer teaches it"
                    if losing and step.from_teacher_id != SENTINEL_TEACHER_ID
                    else " — it had no teacher"
                )
            )
            continue
        sentence = (
            f"Move {names.get(step.slot.class_section_id, step.slot.class_section_id)} "
            f"{who} from period {step.from_period} to period {step.to_period}, "
            f"all {len(list(DAYS))} days — {step.reason}"
        )
        if step.clash_teacher_id is not None:
            sentence += (
                f"; {teachers.get(step.clash_teacher_id, '?')} is then in two "
                f"classes at once, which the next step clears"
            )
        lines.append(sentence)
    return lines
