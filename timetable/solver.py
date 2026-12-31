"""OR-Tools CP-SAT layer — FEAT-060 (generation) and FEAT-061 (auto-resolve).

P6, the optional phase. Two entry points, both of which **propose and never
write** (FEAT-060.md §2.6, FEAT-061.md §2.2): a generated draft goes back
through the same transactional-preview machinery as any hand-made edit, so
the solver never becomes a second, ungoverned path into the database
(CLAUDE.md law 4.3).

    generate_timetable   schedule a caller-supplied roster into open cells
    auto_resolve_move    chain-move Mode B — the automatic resolver

Both treat every row already in `assignments` as a fixed background fact.
That is what lets one modelling approach serve both: for a from-scratch
generation the fixed set is nearly empty (a few masters, electives, tukry),
and for Mode B it is nearly everything (all but the cells being reshuffled).

OR-Tools is imported defensively. It is a large dependency and the only
genuine packaging risk in this project, so the rest of the app must keep
working when it is absent — `SOLVER_AVAILABLE` says whether it loaded, and
every public function raises a plain, readable error rather than an
ImportError traceback if it did not.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Optional

from timetable.views import DAYS

try:  # pragma: no cover - trivial import guard
    from ortools.sat.python import cp_model

    SOLVER_AVAILABLE = True
except ImportError:  # pragma: no cover
    cp_model = None
    SOLVER_AVAILABLE = False

_UNAVAILABLE = (
    "OR-Tools is not installed, so timetable generation and the automatic "
    "resolver are unavailable. Everything else in the app works without it; "
    "install it with: pip install ortools"
)


def _require_solver() -> None:
    if not SOLVER_AVAILABLE:
        raise RuntimeError(_UNAVAILABLE)


# ---------------------------------------------------------------------------
# FEAT-060 — generation
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RosterEntry:
    """FEAT-060.md §2.1. One (class-section, subject, teacher) the caller has
    already decided belongs in the timetable.

    The curriculum lives here rather than in a table on purpose: the schema
    stores what IS scheduled, not what OUGHT to be, and inventing a
    curriculum table would have been a second source of truth about the
    timetable (CLAUDE.md law 4.1).
    """

    class_section_id: int
    subject_id: int
    teacher_id: int
    periods_per_week: int = len(list(DAYS))
    # Non-None links this entry to exactly one other that must share its
    # (day, period) every occurrence — the AB-combined case.
    combined_group: Optional[str] = None


@dataclass
class GenerationResult:
    """FEAT-060.md §2.2."""

    feasible: bool
    proposed_assignments: list[tuple[int, int, int, int, int]]
    solver_status: str


def _fixed_cells(db: sqlite3.Connection) -> dict[int, set[tuple[int, int]]]:
    """class_section_id -> the (day, period) cells already spoken for."""
    fixed: dict[int, set[tuple[int, int]]] = {}
    for cs_id, day, period in db.execute(
        "SELECT class_section_id, day, period FROM assignments"
    ):
        fixed.setdefault(cs_id, set()).add((day, period))
    return fixed


def _teacher_busy(db: sqlite3.Connection) -> dict[int, set[tuple[int, int]]]:
    """teacher_id -> (day, period) pairs they are already committed to,
    anywhere in the timetable — a clash is a clash across class-sections."""
    busy: dict[int, set[tuple[int, int]]] = {}
    for teacher_id, day, period in db.execute(
        "SELECT teacher_id, day, period FROM assignments"
    ):
        busy.setdefault(teacher_id, set()).add((day, period))
    return busy


def _validate_roster(db: sqlite3.Connection, roster: list[RosterEntry]) -> None:
    """FEAT-060.md §2.5. Everything checkable without solving, checked before
    Solve() ever runs, so an impossible roster gets a sentence rather than a
    bare INFEASIBLE."""
    if not roster:
        raise ValueError("The roster is empty — there is nothing to schedule")

    sections = {
        cs_id: (capacity, extras)
        for cs_id, capacity, extras in db.execute(
            "SELECT id, capacity, extras FROM class_sections"
        )
    }
    known_subjects = {sid for (sid,) in db.execute("SELECT id FROM subjects")}
    known_teachers = {tid for (tid,) in db.execute("SELECT id FROM teachers")}

    for entry in roster:
        if entry.class_section_id not in sections:
            raise ValueError(f"No class-section with id={entry.class_section_id}")
        if entry.subject_id not in known_subjects:
            raise ValueError(f"No subject with id={entry.subject_id}")
        if entry.teacher_id not in known_teachers:
            raise ValueError(f"No teacher with id={entry.teacher_id}")
        if entry.periods_per_week < 1 or entry.periods_per_week > len(list(DAYS)):
            raise ValueError(
                f"periods_per_week={entry.periods_per_week} is outside "
                f"1..{len(list(DAYS))} — a subject cannot occur more often than "
                f"once a day"
            )

    # Per-section arithmetic. NOTE: FEAT-060.md §2.5 words this as "sum to
    # exactly that section's capacity", but capacity is a PER-DAY count while
    # periods_per_week is weekly: capacity=7 with 7 subjects × 5 days is 35
    # weekly regular slots, not 7. The spec's own §2.1 ("for a class-section
    # with capacity=7, exactly 7 RosterEntry rows are expected") confirms the
    # intent; the arithmetic below is that intent stated correctly.
    weekly_regular_target: dict[int, int] = {}
    for entry in roster:
        weekly_regular_target[entry.class_section_id] = (
            weekly_regular_target.get(entry.class_section_id, 0)
            + entry.periods_per_week
        )
    fixed = _fixed_cells(db)
    for cs_id, supplied in weekly_regular_target.items():
        capacity, _extras = sections[cs_id]
        already_regular = db.execute(
            "SELECT COUNT(*) FROM assignments WHERE class_section_id = ? "
            "AND slot_type = 'regular'",
            (cs_id,),
        ).fetchone()[0]
        expected = capacity * len(list(DAYS)) - already_regular
        if expected <= 0:
            raise ValueError(
                f"class_section_id={cs_id} already has all "
                f"{capacity * len(list(DAYS))} of its regular periods placed — "
                f"there is nothing for the solver to do there"
            )
        if supplied != expected:
            raise ValueError(
                f"class_section_id={cs_id}: the roster supplies {supplied} "
                f"regular periods but {expected} are still open "
                f"({capacity} per day × {len(list(DAYS))} days, minus "
                f"{already_regular} already placed)"
            )
        # A section whose open cells are fewer than the roster needs cannot
        # be solved however the periods are arranged.
        open_cells = capacity * len(list(DAYS)) + _extras * len(list(DAYS)) - len(
            fixed.get(cs_id, set())
        )
        if supplied > open_cells:
            raise ValueError(
                f"class_section_id={cs_id}: {supplied} periods to place but only "
                f"{open_cells} open cells"
            )

    groups: dict[str, list[RosterEntry]] = {}
    for entry in roster:
        if entry.combined_group is not None:
            groups.setdefault(entry.combined_group, []).append(entry)
    for name, members in groups.items():
        if len(members) != 2:
            raise ValueError(
                f"combined_group {name!r} links {len(members)} entries — an "
                f"AB-combined slot pairs exactly 2"
            )
        first, second = members
        if first.periods_per_week != second.periods_per_week:
            raise ValueError(
                f"combined_group {name!r}: the two entries have different "
                f"periods_per_week ({first.periods_per_week} vs "
                f"{second.periods_per_week}) — they could never share every "
                f"occurrence"
            )
        if first.class_section_id == second.class_section_id:
            raise ValueError(
                f"combined_group {name!r}: both entries name the same "
                f"class-section; an AB-combined slot spans two"
            )


def generate_timetable(
    db: sqlite3.Connection,
    roster: list[RosterEntry],
    time_limit_seconds: int = 60,
) -> GenerationResult:
    """FEAT-060.md §2.2. Solve the roster into the currently-open cells and
    return a proposal. Never writes."""
    _require_solver()
    _validate_roster(db, roster)

    sections = {
        cs_id: (capacity, extras)
        for cs_id, capacity, extras in db.execute(
            "SELECT id, capacity, extras FROM class_sections"
        )
    }
    fixed = _fixed_cells(db)
    busy = _teacher_busy(db)
    days = list(DAYS)

    # A teacher whose roster commitments alone already exceed their target
    # makes the model infeasible before a single variable exists; say so
    # plainly rather than letting CP-SAT report a bare INFEASIBLE.
    targets = dict(db.execute("SELECT id, target_periods FROM teachers").fetchall())
    committed: dict[int, int] = {}
    for entry in roster:
        committed[entry.teacher_id] = (
            committed.get(entry.teacher_id, 0) + entry.periods_per_week
        )
    for teacher_id, total in committed.items():
        already = len(busy.get(teacher_id, set()))
        if total + already > targets.get(teacher_id, 0):
            return GenerationResult(
                feasible=False,
                proposed_assignments=[],
                solver_status=(
                    f"INFEASIBLE_BY_TARGET: teacher {teacher_id} would take "
                    f"{total + already} periods against a target of "
                    f"{targets.get(teacher_id, 0)}"
                ),
            )

    model = cp_model.CpModel()
    # x[(entry_index, day, period)] — this occurrence lands in this cell.
    x: dict[tuple[int, int, int], object] = {}
    candidates: dict[int, list[tuple[int, int]]] = {}

    for index, entry in enumerate(roster):
        capacity, extras = sections[entry.class_section_id]
        section_fixed = fixed.get(entry.class_section_id, set())
        teacher_busy = busy.get(entry.teacher_id, set())
        cells = [
            (day, period)
            for day in days
            for period in range(1, capacity + extras + 1)
            if (day, period) not in section_fixed
            and (day, period) not in teacher_busy
        ]
        candidates[index] = cells
        for day, period in cells:
            x[(index, day, period)] = model.NewBoolVar(f"x_{index}_{day}_{period}")

    for index, entry in enumerate(roster):
        cells = candidates[index]
        # Exactly the requested number of occurrences...
        model.Add(
            sum(x[(index, day, period)] for day, period in cells)
            == entry.periods_per_week
        )
        # ...and never twice in one day.
        for day in days:
            same_day = [
                x[(index, day, period)] for d, period in cells if d == day
            ]
            if same_day:
                model.Add(sum(same_day) <= 1)

    # One occupant per cell (check_conservation's double-booking rule).
    per_cell: dict[tuple[int, int, int], list] = {}
    for (index, day, period), var in x.items():
        key = (roster[index].class_section_id, day, period)
        per_cell.setdefault(key, []).append(var)
    for occupants in per_cell.values():
        if len(occupants) > 1:
            model.Add(sum(occupants) <= 1)

    groups: dict[str, list[int]] = {}
    for index, entry in enumerate(roster):
        if entry.combined_group is not None:
            groups.setdefault(entry.combined_group, []).append(index)

    # An AB-combined slot is ONE teacher taking both sections together in the
    # same period (MY_REQUIREMENTS appendix: "Comp 10AB ... read as one
    # teacher teaching both sections together"). That is a legitimate double
    # occupancy of a teacher's (day, period), so the second half of such a
    # pair must not count again toward the clash constraint — otherwise the
    # model forbids the very arrangement the feature exists to express.
    combined_twin: set[int] = set()
    for members in groups.values():
        first, second = members
        if roster[first].teacher_id == roster[second].teacher_id:
            combined_twin.add(second)

    # One class at a time per teacher (check_teacher_clashes).
    per_teacher: dict[tuple[int, int, int], list] = {}
    for (index, day, period), var in x.items():
        if index in combined_twin:
            continue
        key = (roster[index].teacher_id, day, period)
        per_teacher.setdefault(key, []).append(var)
    for occupants in per_teacher.values():
        if len(occupants) > 1:
            model.Add(sum(occupants) <= 1)

    # AB-combined pairs land together, always.
    for members in groups.values():
        first, second = members
        shared = set(candidates[first]) & set(candidates[second])
        for day, period in set(candidates[first]) | set(candidates[second]):
            first_var = x.get((first, day, period))
            second_var = x.get((second, day, period))
            if (day, period) in shared:
                model.Add(first_var == second_var)
            else:
                # A cell only one of the pair could use is unusable for both.
                for var in (first_var, second_var):
                    if var is not None:
                        model.Add(var == 0)

    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = float(time_limit_seconds)
    status = solver.Solve(model)
    status_name = solver.StatusName(status)

    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return GenerationResult(False, [], status_name)

    proposed = [
        (
            roster[index].class_section_id,
            day,
            period,
            roster[index].teacher_id,
            roster[index].subject_id,
        )
        for (index, day, period), var in x.items()
        if solver.Value(var)
    ]
    proposed.sort()
    return GenerationResult(True, proposed, status_name)


# ---------------------------------------------------------------------------
# FEAT-061 — chain-move Mode B (auto-resolver)
# ---------------------------------------------------------------------------


@dataclass
class AutoResolveResult:
    """FEAT-061.md §2.1."""

    feasible: bool
    proposed_moves: list[tuple[int, int, int]]
    solver_status: str


def auto_resolve_move(
    db: sqlite3.Connection,
    assignment_id: int,
    target_day: int,
    target_period: int,
    time_limit_seconds: int = 30,
) -> AutoResolveResult:
    """FEAT-061.md §2.1. Req 5's automatic mode.

    Scoped to one class-section's own week, exactly as Mode A is. Every row
    in that section is an item needing one home in the section's grid; the
    row being moved is pinned to the requested cell; everything else is free
    but rewarded for staying put, which is what makes the returned plan the
    short one a human would have found by hand.

    Never changes who teaches what — only when.
    """
    _require_solver()

    row = db.execute(
        "SELECT class_section_id FROM assignments WHERE id = ?", (assignment_id,)
    ).fetchone()
    if row is None:
        raise ValueError(f"No assignment with id={assignment_id}")
    class_section_id = row[0]

    capacity, extras = db.execute(
        "SELECT capacity, extras FROM class_sections WHERE id = ?",
        (class_section_id,),
    ).fetchone()
    periods = range(1, capacity + extras + 1)
    days = list(DAYS)
    if target_day not in days or target_period not in periods:
        raise ValueError(
            f"({target_day}, {target_period}) is outside this class-section's grid"
        )

    items = db.execute(
        "SELECT id, teacher_id, day, period, group_type FROM assignments "
        "WHERE class_section_id = ? ORDER BY id",
        (class_section_id,),
    ).fetchall()

    # Period 1 is the class teacher's in every class, and an elective
    # block's rows move only as a whole block — neither may be shuffled here
    # (FEAT-102: no longer conditional on a class_masters row).
    def is_frozen(item_id: int, period: int, group_type: str) -> bool:
        if item_id == assignment_id:
            return False
        if group_type == "elective_block":
            return True
        return period == 1

    # Every teacher's commitments in OTHER class-sections stay fixed, so the
    # plan cannot create a clash outside the section being reshuffled.
    outside_busy: dict[int, set[tuple[int, int]]] = {}
    for teacher_id, day, period in db.execute(
        "SELECT teacher_id, day, period FROM assignments WHERE class_section_id != ?",
        (class_section_id,),
    ):
        outside_busy.setdefault(teacher_id, set()).add((day, period))

    # The row being moved is exempt from is_frozen, so its own lock is checked
    # here: a period-1 or Comp/Bio row cannot be asked to move, and nothing
    # may be asked to land on period 1 (FEAT-102).
    moved = next(item for item in items if item[0] == assignment_id)
    if moved[3] == 1 or moved[4] == "elective_block" or target_period == 1:
        return AutoResolveResult(
            False,
            [],
            "LOCKED: period 1 and the 9th/10th Comp/Bio pair are not moved by a plan",
        )

    model = cp_model.CpModel()
    x: dict[tuple[int, int, int], object] = {}
    for item_id, teacher_id, day, period, group_type in items:
        for d in days:
            for p in periods:
                if (d, p) in outside_busy.get(teacher_id, set()):
                    continue
                x[(item_id, d, p)] = model.NewBoolVar(f"m_{item_id}_{d}_{p}")

    # Each item lands in exactly one cell.
    for item_id, _teacher_id, day, period, group_type in items:
        cells = [(d, p) for d in days for p in periods if (item_id, d, p) in x]
        if not cells:
            return AutoResolveResult(
                False, [], f"INFEASIBLE: assignment {item_id} has no legal cell"
            )
        model.Add(sum(x[(item_id, d, p)] for d, p in cells) == 1)

        if item_id == assignment_id:
            pinned = x.get((assignment_id, target_day, target_period))
            if pinned is None:
                return AutoResolveResult(
                    False,
                    [],
                    "INFEASIBLE: the teacher is already busy elsewhere at that time",
                )
            model.Add(pinned == 1)
        elif is_frozen(item_id, period, group_type):
            frozen = x.get((item_id, day, period))
            if frozen is None:
                return AutoResolveResult(
                    False, [], f"INFEASIBLE: locked assignment {item_id} cannot stay"
                )
            model.Add(frozen == 1)

    # One occupant per cell.
    per_cell: dict[tuple[int, int], list] = {}
    for (item_id, d, p), var in x.items():
        per_cell.setdefault((d, p), []).append(var)
    for occupants in per_cell.values():
        if len(occupants) > 1:
            model.Add(sum(occupants) <= 1)

    # A teacher cannot be in two of this section's cells at once either.
    teacher_of = {item_id: teacher_id for item_id, teacher_id, _d, _p, _g in items}
    per_teacher_cell: dict[tuple[int, int, int], list] = {}
    for (item_id, d, p), var in x.items():
        per_teacher_cell.setdefault((teacher_of[item_id], d, p), []).append(var)
    for occupants in per_teacher_cell.values():
        if len(occupants) > 1:
            model.Add(sum(occupants) <= 1)

    # The objective is what makes this a *chain* resolver rather than a
    # reshuffle: every row that can stay where it is, does.
    stay_vars = [
        x[(item_id, day, period)]
        for item_id, _teacher_id, day, period, _g in items
        if item_id != assignment_id and (item_id, day, period) in x
    ]
    if stay_vars:
        model.Maximize(sum(stay_vars))

    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = float(time_limit_seconds)
    status = solver.Solve(model)
    status_name = solver.StatusName(status)
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return AutoResolveResult(False, [], status_name)

    current = {item_id: (day, period) for item_id, _t, day, period, _g in items}
    moves: list[tuple[int, int, int]] = []
    for (item_id, d, p), var in x.items():
        if solver.Value(var) and current[item_id] != (d, p):
            moves.append((item_id, d, p))
    moves.sort()
    return AutoResolveResult(True, moves, status_name)
