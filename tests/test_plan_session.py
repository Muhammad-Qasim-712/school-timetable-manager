"""FEAT-090 — step-by-step approval, atomic commit, and undo.

The two properties the user asked for by name: nothing is written until the
last step is approved, and a committed plan can be put back exactly.
"""

import pytest

from tests.test_resolver import put_column, put_tukra_column  # noqa: F401


def _snapshot(db):
    return db.execute(
        "SELECT id, teacher_id, class_section_id, day, period, slot_type "
        "FROM assignments ORDER BY id"
    ).fetchall()


@pytest.fixture
def planned(db):
    """A small full class-section and a plan that moves two of its columns."""
    from timetable.resolver import find_resolution_plans

    for period, teacher in enumerate([1, 2, 3, 4, 5, 6, 7], start=1):
        put_column(db, 9, period, teacher, 3)
    db.commit()
    plans = find_resolution_plans(db, 9, 2, 3)
    return db, plans[0]


def test_approving_some_steps_writes_nothing(planned):
    from timetable.operations import approve_next_step, cancel_plan, open_plan_session

    db, plan = planned
    before = _snapshot(db)

    session = open_plan_session(db, plan)
    approve_next_step(session)
    assert len(session.approved) == 1 and session.remaining
    cancel_plan(session)

    assert _snapshot(db) == before, "cancelling a part-approved plan changed the DB"


def test_a_step_moves_all_five_days_together(planned):
    from timetable.operations import approve_next_step, cancel_plan, open_plan_session

    db, plan = planned
    session = open_plan_session(db, plan)
    step = plan.steps[0]

    approve_next_step(session)

    periods = [
        row[0]
        for row in db.execute(
            "SELECT DISTINCT period FROM assignments WHERE id IN "
            f"({','.join('?' * len(step.slot.assignment_ids))})",
            step.slot.assignment_ids,
        )
    ]
    assert periods == [step.to_period], "the week was not moved as one column"
    cancel_plan(session)


def test_step_back_reverses_exactly_one_step(planned):
    from timetable.operations import (
        approve_next_step,
        cancel_plan,
        open_plan_session,
        step_back,
    )

    db, plan = planned
    session = open_plan_session(db, plan)
    approve_next_step(session)
    after_one = _snapshot(db)
    approve_next_step(session)

    step_back(session)

    assert _snapshot(db) == after_one
    assert len(session.approved) == 1 and len(session.remaining) == 1
    cancel_plan(session)


def test_commit_refuses_while_a_step_is_unapproved(planned):
    from timetable.operations import (
        approve_next_step,
        cancel_plan,
        commit_plan,
        open_plan_session,
    )

    db, plan = planned
    session = open_plan_session(db, plan)
    approve_next_step(session)

    with pytest.raises(ValueError, match="still need approval"):
        commit_plan(session)
    cancel_plan(session)


def test_commit_then_undo_restores_every_row(planned):
    """The property the user asked for in one sentence: get back to the
    previous state."""
    from timetable.operations import (
        approve_next_step,
        commit_plan,
        open_plan_session,
        undo_change,
    )

    db, plan = planned
    before = _snapshot(db)

    session = open_plan_session(db, plan)
    while session.remaining:
        approve_next_step(session)
    batch_id = commit_plan(session, description="test move")

    assert _snapshot(db) != before, "the plan did not actually change anything"
    undo_change(db, batch_id)
    assert _snapshot(db) == before


def test_undo_is_refused_twice(planned):
    from timetable.operations import (
        approve_next_step,
        commit_plan,
        open_plan_session,
        undo_change,
    )

    db, plan = planned
    session = open_plan_session(db, plan)
    while session.remaining:
        approve_next_step(session)
    batch_id = commit_plan(session)

    undo_change(db, batch_id)
    with pytest.raises(ValueError, match="already been undone"):
        undo_change(db, batch_id)


def test_history_lists_the_change_with_its_move_count(planned):
    from timetable.operations import (
        approve_next_step,
        commit_plan,
        list_change_history,
        open_plan_session,
    )

    db, plan = planned
    session = open_plan_session(db, plan)
    while session.remaining:
        approve_next_step(session)
    commit_plan(session, description="Move 10-A period 1 to period 2")

    history = list_change_history(db)

    assert len(history) == 1
    assert history[0].move_count == len(plan.steps)
    assert history[0].description == "Move 10-A period 1 to period 2"
    assert history[0].undone is False


def test_history_survives_reopening_the_database(tmp_path):
    """'Full history, survives restart' — so the journal has to be in the
    database file, not in the process."""
    from timetable.db import create_fresh_db
    from timetable.operations import (
        approve_next_step,
        commit_plan,
        list_change_history,
        open_plan_session,
    )
    from timetable.resolver import find_resolution_plans
    import sqlite3

    db_path = str(tmp_path / "timetable.db")
    db = create_fresh_db(db_path)
    for period, teacher in enumerate([1, 2, 3, 4, 5, 6, 7], start=1):
        put_column(db, 9, period, teacher, 3)
    db.commit()
    plan = find_resolution_plans(db, 9, 2, 3)[0]
    session = open_plan_session(db, plan)
    while session.remaining:
        approve_next_step(session)
    commit_plan(session, description="survives a restart")
    db.close()

    reopened = sqlite3.connect(db_path)
    history = list_change_history(reopened)
    assert [batch.description for batch in history] == ["survives a restart"]
    reopened.close()


def test_teachers_free_at_excludes_whoever_is_already_teaching(db):
    """The tukra half of Req 5: an extra period goes to a teacher whose that
    period is vacant, and the pickers used to offer everyone."""
    from timetable.operations import teachers_free_at

    put_column(db, 9, 1, 4, 3)
    db.commit()

    free = teachers_free_at(db, 1, 1)

    assert 4 not in free, "a teacher already teaching then was offered as free"
    assert 5 in free
    assert 0 not in free, "the Unassigned sentinel is not a teacher"
