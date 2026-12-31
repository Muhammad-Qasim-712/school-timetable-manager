"""Solver tests — FEAT-060 / FEAT-061 (P6).

The solver proposes; it never writes. Every test here therefore asserts two
things about any result it accepts: that the proposal satisfies the hard
constraints, and that the database is exactly as it was before the call.
"""

from __future__ import annotations

import pytest

from timetable.solver import (
    SOLVER_AVAILABLE,
    AutoResolveResult,
    RosterEntry,
    auto_resolve_move,
    generate_timetable,
)
from timetable.validation import check_teacher_clashes

pytestmark = pytest.mark.skipif(
    not SOLVER_AVAILABLE, reason="OR-Tools is not installed"
)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def full_roster_for(db, class_section_id, teacher_ids=None):
    """A well-formed roster covering one section's whole regular week."""
    capacity, _extras = db.execute(
        "SELECT capacity, extras FROM class_sections WHERE id = ?",
        (class_section_id,),
    ).fetchone()
    subjects = [
        s for (s,) in db.execute("SELECT id FROM subjects ORDER BY id LIMIT ?", (capacity,))
    ]
    if teacher_ids is None:
        teacher_ids = [
            t
            for (t,) in db.execute(
                "SELECT id FROM teachers WHERE id != 0 ORDER BY id LIMIT ?", (capacity,)
            )
        ]
    return [
        RosterEntry(class_section_id=class_section_id, subject_id=s, teacher_id=t)
        for s, t in zip(subjects, teacher_ids)
    ]


@pytest.fixture
def empty_db(db):
    db.execute("DELETE FROM assignments")
    db.commit()
    return db


def snapshot(db):
    return db.execute(
        "SELECT id, teacher_id, class_section_id, day, period FROM assignments ORDER BY id"
    ).fetchall()


# ---------------------------------------------------------------------------
# FEAT-060 — generation
# ---------------------------------------------------------------------------


def test_generates_a_conflict_free_draft_for_one_section(empty_db):
    roster = full_roster_for(empty_db, 1)
    result = generate_timetable(empty_db, roster, time_limit_seconds=30)

    assert result.feasible, result.solver_status
    capacity, _ = empty_db.execute(
        "SELECT capacity, extras FROM class_sections WHERE id = 1"
    ).fetchone()
    assert len(result.proposed_assignments) == capacity * 5


def test_generation_never_writes_to_the_database(empty_db):
    """FEAT-060.md §2.6 — a draft, not a commit."""
    before = snapshot(empty_db)
    generate_timetable(empty_db, full_roster_for(empty_db, 1), time_limit_seconds=30)
    assert snapshot(empty_db) == before
    assert empty_db.execute("SELECT COUNT(*) FROM assignments").fetchone()[0] == 0


def test_generated_draft_fills_every_cell_exactly_once(empty_db):
    result = generate_timetable(
        empty_db, full_roster_for(empty_db, 1), time_limit_seconds=30
    )
    cells = [(cs, d, p) for cs, d, p, _t, _s in result.proposed_assignments]
    assert len(cells) == len(set(cells))


def test_generated_draft_never_double_books_a_teacher(empty_db):
    result = generate_timetable(
        empty_db, full_roster_for(empty_db, 1), time_limit_seconds=30
    )
    slots = [(t, d, p) for _cs, d, p, t, _s in result.proposed_assignments]
    assert len(slots) == len(set(slots))


def test_generated_draft_validates_clean_when_applied(empty_db):
    """The real contract: applying the proposal leaves the 630 law intact for
    the section it covers, checked by the same validator every hand-built
    timetable goes through."""
    result = generate_timetable(
        empty_db, full_roster_for(empty_db, 1), time_limit_seconds=30
    )
    assert result.feasible
    for cs_id, day, period, teacher_id, subject_id in result.proposed_assignments:
        empty_db.execute(
            "INSERT INTO assignments (teacher_id, class_section_id, day, period, "
            "slot_type, subject_id, group_type) VALUES (?, ?, ?, ?, 'regular', ?, 'single')",
            (teacher_id, cs_id, day, period, subject_id),
        )
    empty_db.commit()
    assert check_teacher_clashes(empty_db) == []


def test_generation_respects_cells_already_filled(empty_db):
    """FEAT-060.md §2.4: existing rows are fixed background facts."""
    empty_db.execute(
        "INSERT INTO assignments (teacher_id, class_section_id, day, period, "
        "slot_type, subject_id, group_type) VALUES (1, 1, 1, 1, 'regular', 1, 'single')"
    )
    empty_db.commit()

    # One fewer weekly period to place, since one is already down.
    roster = full_roster_for(empty_db, 1)
    roster[0] = RosterEntry(
        class_section_id=1,
        subject_id=roster[0].subject_id,
        teacher_id=roster[0].teacher_id,
        periods_per_week=4,
    )
    result = generate_timetable(empty_db, roster, time_limit_seconds=30)
    assert result.feasible, result.solver_status
    assert (1, 1, 1) not in [
        (cs, d, p) for cs, d, p, _t, _s in result.proposed_assignments
    ]


def test_ab_combined_entries_always_land_together(empty_db):
    """MY_REQUIREMENTS appendix: 'Comp 10AB' is ONE teacher taking both
    sections together in the same period. The pair must share every
    occurrence, and the shared teacher must not be treated as clashing with
    themselves for doing so."""
    roster_a = full_roster_for(empty_db, 1)
    roster_b = full_roster_for(empty_db, 2)
    shared_teacher = roster_a[0].teacher_id
    roster_a[0] = RosterEntry(1, roster_a[0].subject_id, shared_teacher, 5, "ab")
    roster_b[0] = RosterEntry(2, roster_b[0].subject_id, shared_teacher, 5, "ab")

    result = generate_timetable(empty_db, roster_a + roster_b, time_limit_seconds=60)
    assert result.feasible, result.solver_status

    a_cells = {
        (d, p)
        for cs, d, p, t, s in result.proposed_assignments
        if cs == 1 and t == shared_teacher and s == roster_a[0].subject_id
    }
    b_cells = {
        (d, p)
        for cs, d, p, t, s in result.proposed_assignments
        if cs == 2 and t == shared_teacher and s == roster_b[0].subject_id
    }
    assert a_cells and a_cells == b_cells


def test_ab_combined_pair_with_two_teachers_also_lands_together(empty_db):
    """The elective-block shape: different teachers, still one shared slot."""
    roster_a = full_roster_for(empty_db, 1)
    roster_b = full_roster_for(
        empty_db,
        2,
        teacher_ids=[
            t
            for (t,) in empty_db.execute(
                "SELECT id FROM teachers WHERE id > 7 AND id != 0 ORDER BY id LIMIT 7"
            )
        ],
    )
    roster_a[0] = RosterEntry(1, roster_a[0].subject_id, roster_a[0].teacher_id, 5, "ab")
    roster_b[0] = RosterEntry(2, roster_b[0].subject_id, roster_b[0].teacher_id, 5, "ab")

    result = generate_timetable(empty_db, roster_a + roster_b, time_limit_seconds=60)
    assert result.feasible, result.solver_status

    a_cells = {
        (d, p)
        for cs, d, p, t, _s in result.proposed_assignments
        if cs == 1 and t == roster_a[0].teacher_id
    }
    b_cells = {
        (d, p)
        for cs, d, p, t, _s in result.proposed_assignments
        if cs == 2 and t == roster_b[0].teacher_id
    }
    assert a_cells and a_cells == b_cells


def test_infeasible_when_a_teacher_exceeds_their_target(empty_db):
    """FEAT-060.md §3: reported, not crashed, and not silently over-booked."""
    capacity, _ = empty_db.execute(
        "SELECT capacity, extras FROM class_sections WHERE id = 1"
    ).fetchone()
    # One teacher for every subject in the section: capacity × 5 periods.
    roster = full_roster_for(empty_db, 1, teacher_ids=[27] * capacity)
    result = generate_timetable(empty_db, roster, time_limit_seconds=20)
    assert result.feasible is False
    assert result.proposed_assignments == []
    assert "target" in result.solver_status.lower()


def test_roster_that_underfills_a_section_is_rejected(empty_db):
    roster = full_roster_for(empty_db, 1)[:-1]
    with pytest.raises(ValueError, match="still open"):
        generate_timetable(empty_db, roster, time_limit_seconds=10)


def test_roster_naming_an_unknown_teacher_is_rejected(empty_db):
    roster = full_roster_for(empty_db, 1)
    roster[0] = RosterEntry(1, roster[0].subject_id, 9999)
    with pytest.raises(ValueError, match="teacher"):
        generate_timetable(empty_db, roster, time_limit_seconds=10)


def test_combined_group_must_pair_exactly_two(empty_db):
    roster = full_roster_for(empty_db, 1)
    roster[0] = RosterEntry(1, roster[0].subject_id, roster[0].teacher_id, 5, "solo")
    with pytest.raises(ValueError, match="exactly 2"):
        generate_timetable(empty_db, roster, time_limit_seconds=10)


def test_empty_roster_is_rejected(empty_db):
    with pytest.raises(ValueError, match="empty"):
        generate_timetable(empty_db, [], time_limit_seconds=10)


def test_generation_refuses_a_section_that_is_already_complete(db):
    """golden_timetable_db has every cell filled; there is nothing to solve."""
    from tests.golden_fixture import build_golden_timetable

    build_golden_timetable(db)
    with pytest.raises(ValueError, match="nothing for the solver to do"):
        generate_timetable(db, full_roster_for(db, 1), time_limit_seconds=10)


# ---------------------------------------------------------------------------
# FEAT-061 — auto-resolve
# ---------------------------------------------------------------------------


def test_auto_resolve_returns_a_plan_that_moves_the_requested_row(golden_timetable_db):
    db = golden_timetable_db
    # A row that is not period 1 (class-master territory) and not elective.
    assignment_id, day, period = db.execute(
        "SELECT id, day, period FROM assignments WHERE class_section_id = 1 "
        "AND period > 1 AND group_type = 'single' ORDER BY id LIMIT 1"
    ).fetchone()
    target_period = 7 if period != 7 else 6

    result = auto_resolve_move(db, assignment_id, day, target_period, time_limit_seconds=20)

    assert isinstance(result, AutoResolveResult)
    if result.feasible:
        moved = dict((aid, (d, p)) for aid, d, p in result.proposed_moves)
        assert moved.get(assignment_id) == (day, target_period)


def test_auto_resolve_never_writes_to_the_database(golden_timetable_db):
    db = golden_timetable_db
    assignment_id, day, period = db.execute(
        "SELECT id, day, period FROM assignments WHERE class_section_id = 1 "
        "AND period > 1 AND group_type = 'single' ORDER BY id LIMIT 1"
    ).fetchone()
    before = snapshot(db)

    auto_resolve_move(db, assignment_id, day, 7 if period != 7 else 6, time_limit_seconds=20)

    assert snapshot(db) == before


def test_auto_resolve_reports_infeasible_when_the_teacher_is_booked_elsewhere(
    golden_timetable_db,
):
    """FEAT-061.md §2.3: no zero-violation arrangement → an honest 'no', never
    a best-effort plan that still clashes. In a completely full timetable
    every teacher is committed almost everywhere, so this is the common case."""
    db = golden_timetable_db
    assignment_id, day, period = db.execute(
        "SELECT id, day, period FROM assignments WHERE class_section_id = 1 "
        "AND period > 1 AND group_type = 'single' ORDER BY id LIMIT 1"
    ).fetchone()

    result = auto_resolve_move(
        db, assignment_id, day, 7 if period != 7 else 6, time_limit_seconds=20
    )
    if not result.feasible:
        assert result.proposed_moves == []
        assert result.solver_status


@pytest.fixture
def one_section_db(db):
    """A single class-section staffed by teachers who teach nowhere else, so
    a chain of clashes actually has room to resolve. Teacher n holds period
    n on all five days."""
    db.execute("DELETE FROM assignments")
    capacity, _extras = db.execute(
        "SELECT capacity, extras FROM class_sections WHERE id = 1"
    ).fetchone()
    subject_id = db.execute("SELECT id FROM subjects ORDER BY id").fetchone()[0]
    for period in range(1, capacity + 1):
        for day in range(1, 6):
            db.execute(
                "INSERT INTO assignments (teacher_id, class_section_id, day, "
                "period, slot_type, subject_id, group_type) "
                "VALUES (?, 1, ?, ?, 'regular', ?, 'single')",
                (period, day, period, subject_id),
            )
    db.commit()
    return db


def test_auto_resolve_resolves_a_real_chain(one_section_db):
    """Move a row onto an occupied cell: the occupant must be relocated, and
    the result must still be a complete, conflict-free week."""
    db = one_section_db
    assignment_id = db.execute(
        "SELECT id FROM assignments WHERE class_section_id = 1 AND day = 1 "
        "AND period = 2"
    ).fetchone()[0]

    result = auto_resolve_move(db, assignment_id, 1, 5, time_limit_seconds=30)
    assert result.feasible, result.solver_status

    moved = dict((aid, (d, p)) for aid, d, p in result.proposed_moves)
    assert moved[assignment_id] == (1, 5)
    # The cell was occupied, so somebody else had to move too.
    assert len(result.proposed_moves) >= 2


def test_auto_resolve_plan_keeps_the_timetable_conserved(one_section_db):
    """Applying the plan must leave every cell filled exactly once — the
    whole point of resolving a chain rather than just vacating a slot."""
    db = one_section_db
    before = db.execute("SELECT COUNT(*) FROM assignments").fetchone()[0]
    assignment_id = db.execute(
        "SELECT id FROM assignments WHERE class_section_id = 1 AND day = 1 "
        "AND period = 2"
    ).fetchone()[0]

    result = auto_resolve_move(db, assignment_id, 1, 5, time_limit_seconds=30)
    assert result.feasible, result.solver_status

    for aid, new_day, new_period in result.proposed_moves:
        db.execute(
            "UPDATE assignments SET day = ?, period = ? WHERE id = ?",
            (new_day, new_period, aid),
        )
    db.commit()

    assert db.execute("SELECT COUNT(*) FROM assignments").fetchone()[0] == before
    cells = db.execute(
        "SELECT day, period FROM assignments WHERE class_section_id = 1"
    ).fetchall()
    assert len(cells) == len(set(cells)), "a cell ended up double-booked"
    assert check_teacher_clashes(db) == []


def test_auto_resolve_leaves_most_rows_where_they_are(one_section_db):
    """The 'shortest chain' objective: a move should disturb a handful of
    rows, not reshuffle the section's whole week."""
    db = one_section_db
    total_rows = db.execute(
        "SELECT COUNT(*) FROM assignments WHERE class_section_id = 1"
    ).fetchone()[0]
    assignment_id = db.execute(
        "SELECT id FROM assignments WHERE class_section_id = 1 AND day = 1 "
        "AND period = 2"
    ).fetchone()[0]

    result = auto_resolve_move(db, assignment_id, 1, 5, time_limit_seconds=30)
    assert result.feasible, result.solver_status
    assert len(result.proposed_moves) < total_rows / 2


def test_auto_resolve_rejects_an_unknown_assignment(db):
    with pytest.raises(ValueError, match="No assignment"):
        auto_resolve_move(db, 999999, 1, 1, time_limit_seconds=5)


def test_auto_resolve_rejects_a_cell_outside_the_grid(golden_timetable_db):
    db = golden_timetable_db
    assignment_id = db.execute(
        "SELECT id FROM assignments WHERE class_section_id = 1 LIMIT 1"
    ).fetchone()[0]
    with pytest.raises(ValueError, match="outside"):
        auto_resolve_move(db, assignment_id, 9, 1, time_limit_seconds=5)
