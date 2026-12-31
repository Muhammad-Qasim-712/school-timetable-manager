"""RED-phase tests for FEAT-055 (compute_move_cell_color -- the one pure,
testable unit behind the chain-move UI/teacher panel/Export All button;
the screens themselves, per CLAUDE.md §6, are exercised manually, not via
pytest).

compute_move_cell_color does not exist yet in timetable/views.py -- every
test here is expected to fail with ImportError until FEAT-055 is
implemented. Imports are function-local so each test fails individually.

class_section_id=1 ("6-A") has the class-master P1 lock. class_section_id=2
("6-B") has no elective block -- plain ordinary rows. Since FEAT-102 period 1
is the class teacher's in EVERY class, so these tests move 6-B's periods 2-4.
"""


def test_compute_move_cell_color_protected_is_grey(golden_timetable_db):
    from timetable.operations import cancel_move_session, start_move
    from timetable.views import compute_move_cell_color

    db = golden_timetable_db
    db.execute(
        "DELETE FROM assignments WHERE class_section_id = 1 AND day = 1 AND period = 7"
    )
    db.commit()
    (mover_id,) = db.execute(
        "SELECT id FROM assignments WHERE class_section_id = 1 AND day = 1 AND period = 2"
    ).fetchone()
    session = start_move(db, mover_id, target_day=1, target_period=7)

    assert compute_move_cell_color(session, day=3, period=1) == "grey"
    cancel_move_session(session)


def test_compute_move_cell_color_pending_displacement_is_red(golden_timetable_db):
    from timetable.operations import cancel_move_session, start_move
    from timetable.views import compute_move_cell_color

    db = golden_timetable_db
    (mover_id,) = db.execute(
        "SELECT id FROM assignments WHERE class_section_id = 2 AND day = 1 AND period = 2"
    ).fetchone()
    session = start_move(db, mover_id, target_day=1, target_period=3)

    assert compute_move_cell_color(session, day=1, period=3) == "red"
    # A sibling cell, unrelated to the pending displacement, must not also
    # be reported red merely because *something* is pending in the session.
    assert compute_move_cell_color(session, day=1, period=5) != "red"
    cancel_move_session(session)


def test_compute_move_cell_color_resolved_cascade_never_red(golden_timetable_db):
    from timetable.operations import (
        cancel_move_session,
        resolve_displaced_slot,
        start_move,
    )
    from timetable.views import compute_move_cell_color

    db = golden_timetable_db
    (mover_id,) = db.execute(
        "SELECT id FROM assignments WHERE class_section_id = 2 AND day = 1 AND period = 2"
    ).fetchone()
    session = start_move(db, mover_id, target_day=1, target_period=3)
    resolve_displaced_slot(session, target_day=1, target_period=2)

    for period in range(1, 8):
        assert compute_move_cell_color(session, day=1, period=period) != "red"
    cancel_move_session(session)


def test_compute_move_cell_color_touched_row_is_yellow_after_second_move(
    golden_timetable_db,
):
    from timetable.operations import (
        cancel_move_session,
        resolve_displaced_slot,
        start_move,
    )
    from timetable.views import compute_move_cell_color

    db = golden_timetable_db
    id1 = db.execute(
        "SELECT id FROM assignments WHERE class_section_id = 2 AND day = 1 AND period = 2"
    ).fetchone()[0]

    session = start_move(db, id1, target_day=1, target_period=3)  # displaces B
    resolve_displaced_slot(session, target_day=1, target_period=4)  # B->4, displaces C
    resolve_displaced_slot(
        session, target_day=1, target_period=3
    )  # C->3, displaces id1 (again!)
    resolve_displaced_slot(
        session, target_day=1, target_period=2
    )  # id1->2 (back home), resolved

    assert session.pending_displacement is None
    # id1 appears twice in touched_ids (moved to period 3, then to period
    # 2) -- a cached first-position lookup would wrongly suggest id1 is
    # still at period 3. Its CURRENT, real position (period 2) must be
    # the one reported as yellow.
    assert compute_move_cell_color(session, day=1, period=2) == "yellow"
    assert (
        compute_move_cell_color(session, day=1, period=3) == "yellow"
    )  # C is there now
    cancel_move_session(session)


def test_compute_move_cell_color_untouched_cell_is_none(golden_timetable_db):
    from timetable.operations import cancel_move_session, start_move
    from timetable.views import compute_move_cell_color

    db = golden_timetable_db
    (mover_id,) = db.execute(
        "SELECT id FROM assignments WHERE class_section_id = 2 AND day = 1 AND period = 2"
    ).fetchone()
    session = start_move(
        db, mover_id, target_day=2, target_period=2
    )  # different day -- no clash

    assert compute_move_cell_color(session, day=3, period=4) is None
    cancel_move_session(session)


def test_compute_move_cell_color_scoped_to_own_class_section_no_false_positive(
    golden_timetable_db,
):
    from timetable.operations import cancel_move_session, start_move
    from timetable.views import compute_move_cell_color

    db = golden_timetable_db
    # 9-A's day 3 period 6 IS protected (the golden fixture's grade 9
    # elective block); a session scoped to class_section_id=2 must not report
    # "grey" for (3, 6) just because a DIFFERENT section has a lock there.
    # (This used to be 6-A's class-master period 1; since FEAT-102 period 1
    # is locked in every class, so it no longer distinguishes sections.)
    (mover_id,) = db.execute(
        "SELECT id FROM assignments WHERE class_section_id = 2 AND day = 1 AND period = 3"
    ).fetchone()
    session = start_move(db, mover_id, target_day=1, target_period=4)

    assert compute_move_cell_color(session, day=3, period=6) != "grey"
    cancel_move_session(session)


def test_compute_move_cell_color_period_one_is_grey_in_every_class(
    golden_timetable_db,
):
    """FEAT-102: 6-B has no class_masters row, and its period 1 is still the
    class teacher's — locked, so shown grey."""
    from timetable.operations import cancel_move_session, start_move
    from timetable.views import compute_move_cell_color

    db = golden_timetable_db
    (mover_id,) = db.execute(
        "SELECT id FROM assignments WHERE class_section_id = 2 AND day = 1 AND period = 3"
    ).fetchone()
    session = start_move(db, mover_id, target_day=1, target_period=4)

    assert compute_move_cell_color(session, day=1, period=1) == "grey"
    cancel_move_session(session)
