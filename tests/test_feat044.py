"""RED-phase tests for FEAT-044 (chain-of-clashes move, Mode A: MoveSession,
start_move, resolve_displaced_slot, commit_move_session, cancel_move_session,
is_cell_protected, LockedCellError).

None of these exist yet in timetable/operations.py -- every test here is
expected to fail with ImportError until FEAT-044 is implemented. Imports are
function-local so each test fails individually.

class_section_id=2 (golden fixture) is a plain, fully-filled grade 6-10
section with no class-master lock, no elective-block participation, and no
split-regular slot -- used for ordinary cascade tests. class_section_id=1 has
the class-master P1 lock (teacher_id=1, subject_id=9). class_section_id=7/8
are the grade-9 elective block's rooms (day=3, period=6).
"""


def test_start_move_into_empty_cell_no_pending_displacement(golden_timetable_db):
    from timetable.operations import cancel_move_session, start_move

    db = golden_timetable_db
    (mover_id,) = db.execute(
        "SELECT id FROM assignments WHERE class_section_id = 2 AND day = 1 AND period = 1"
    ).fetchone()
    db.execute(
        "DELETE FROM assignments WHERE class_section_id = 2 AND day = 1 AND period = 7"
    )
    db.commit()

    session = start_move(db, mover_id, target_day=1, target_period=7)

    assert session.pending_displacement is None
    row = db.execute(
        "SELECT day, period FROM assignments WHERE id = ?", (mover_id,)
    ).fetchone()
    assert row == (1, 7)
    cancel_move_session(session)


def test_start_move_into_occupied_cell_sets_pending_displacement(golden_timetable_db):
    from timetable.operations import cancel_move_session, start_move

    db = golden_timetable_db
    (mover_id,) = db.execute(
        "SELECT id FROM assignments WHERE class_section_id = 2 AND day = 1 AND period = 1"
    ).fetchone()
    (occupant_id,) = db.execute(
        "SELECT id FROM assignments WHERE class_section_id = 2 AND day = 1 AND period = 2"
    ).fetchone()

    session = start_move(db, mover_id, target_day=1, target_period=2)

    assert session.pending_displacement == occupant_id
    cancel_move_session(session)


def test_resolve_displaced_slot_into_empty_cell_resolves_chain(golden_timetable_db):
    from timetable.operations import (
        cancel_move_session,
        resolve_displaced_slot,
        start_move,
    )

    db = golden_timetable_db
    (mover_id,) = db.execute(
        "SELECT id FROM assignments WHERE class_section_id = 2 AND day = 1 AND period = 1"
    ).fetchone()
    db.execute(
        "DELETE FROM assignments WHERE class_section_id = 2 AND day = 1 AND period = 7"
    )
    db.commit()

    session = start_move(db, mover_id, target_day=1, target_period=2)
    assert session.pending_displacement is not None

    resolve_displaced_slot(session, target_day=1, target_period=7)

    assert session.pending_displacement is None
    cancel_move_session(session)


def test_resolve_displaced_slot_into_occupied_cell_extends_chain(golden_timetable_db):
    from timetable.operations import (
        cancel_move_session,
        resolve_displaced_slot,
        start_move,
    )

    db = golden_timetable_db
    (mover_id,) = db.execute(
        "SELECT id FROM assignments WHERE class_section_id = 2 AND day = 1 AND period = 1"
    ).fetchone()
    (third_id,) = db.execute(
        "SELECT id FROM assignments WHERE class_section_id = 2 AND day = 1 AND period = 3"
    ).fetchone()

    session = start_move(db, mover_id, target_day=1, target_period=2)
    first_displaced = session.pending_displacement

    resolve_displaced_slot(session, target_day=1, target_period=3)

    assert session.pending_displacement == third_id
    assert session.pending_displacement != first_displaced
    cancel_move_session(session)


def test_two_cycle_swap_resolves_and_commits_correctly(golden_timetable_db):
    from timetable.operations import (
        commit_move_session,
        resolve_displaced_slot,
        start_move,
    )

    db = golden_timetable_db
    row1 = db.execute(
        "SELECT id, teacher_id, subject_id FROM assignments "
        "WHERE class_section_id = 2 AND day = 1 AND period = 1"
    ).fetchone()
    row2 = db.execute(
        "SELECT id, teacher_id, subject_id FROM assignments "
        "WHERE class_section_id = 2 AND day = 1 AND period = 2"
    ).fetchone()
    id1, teacher1, subject1 = row1
    id2, teacher2, subject2 = row2

    session = start_move(db, id1, target_day=1, target_period=2)
    resolve_displaced_slot(session, target_day=1, target_period=1)
    assert session.pending_displacement is None

    commit_move_session(session)

    new_period1 = db.execute(
        "SELECT teacher_id, subject_id FROM assignments WHERE class_section_id = 2 AND day = 1 AND period = 1"
    ).fetchone()
    new_period2 = db.execute(
        "SELECT teacher_id, subject_id FROM assignments WHERE class_section_id = 2 AND day = 1 AND period = 2"
    ).fetchone()
    assert new_period1 == (teacher2, subject2)
    assert new_period2 == (teacher1, subject1)


def test_three_step_chain_resolves_and_commits(golden_timetable_db):
    from timetable.operations import (
        commit_move_session,
        resolve_displaced_slot,
        start_move,
    )

    db = golden_timetable_db
    id1 = db.execute(
        "SELECT id FROM assignments WHERE class_section_id = 2 AND day = 1 AND period = 1"
    ).fetchone()[0]

    session = start_move(db, id1, target_day=1, target_period=2)
    resolve_displaced_slot(session, target_day=1, target_period=3)
    resolve_displaced_slot(session, target_day=1, target_period=1)
    assert session.pending_displacement is None

    commit_move_session(session)

    # Every one of the three cascade-touched cells holds exactly one row --
    # the intra-cascade double-booking is fully resolved. A *cross-section*
    # teacher clash introduced by the rotation is a separate, legitimate
    # possibility (FEAT-044.md §1: displacement-detection is scoped to one
    # class_section_id) and is not asserted against here.
    for period in (1, 2, 3):
        count = db.execute(
            "SELECT COUNT(*) FROM assignments WHERE class_section_id = 2 AND day = 1 AND period = ?",
            (period,),
        ).fetchone()[0]
        assert count == 1


def test_start_move_targeting_master_lock_raises_locked_cell_error_no_mutation(
    golden_timetable_db,
):
    import pytest

    from timetable.operations import LockedCellError, start_move

    db = golden_timetable_db
    # A different, unlocked row within class_section_id=1 to use as mover.
    (mover_id,) = db.execute(
        "SELECT id FROM assignments WHERE class_section_id = 1 AND day = 1 AND period = 2"
    ).fetchone()
    before = db.execute(
        "SELECT teacher_id FROM assignments WHERE class_section_id = 1 AND day = 2 AND period = 1"
    ).fetchone()

    with pytest.raises(LockedCellError):
        start_move(db, mover_id, target_day=2, target_period=1)

    after = db.execute(
        "SELECT teacher_id FROM assignments WHERE class_section_id = 1 AND day = 2 AND period = 1"
    ).fetchone()
    assert after == before
    unchanged = db.execute(
        "SELECT day, period FROM assignments WHERE id = ?", (mover_id,)
    ).fetchone()
    assert unchanged == (1, 2)


def test_relocate_targeting_elective_block_raises_locked_cell_error(
    golden_timetable_db,
):
    import pytest

    from timetable.operations import LockedCellError, start_move

    db = golden_timetable_db
    (mover_id,) = db.execute(
        "SELECT id FROM assignments WHERE class_section_id = 7 AND day = 1 AND period = 1"
    ).fetchone()

    with pytest.raises(LockedCellError):
        start_move(db, mover_id, target_day=3, target_period=6)


def test_direct_start_move_of_master_row_allowed_visibility_not_enforcement(
    golden_timetable_db,
):
    from timetable.operations import cancel_move_session, start_move

    db = golden_timetable_db
    (master_row_id,) = db.execute(
        "SELECT id FROM assignments WHERE class_section_id = 1 AND day = 1 AND period = 1"
    ).fetchone()
    db.execute(
        "DELETE FROM assignments WHERE class_section_id = 1 AND day = 1 AND period = 7"
    )
    db.commit()

    session = start_move(db, master_row_id, target_day=1, target_period=7)

    violations = session.session.validate()
    assert any(v.kind == "master_lock_missing" for v in violations)
    cancel_move_session(session)


def test_is_cell_protected_all_four_cases(golden_timetable_db):
    from timetable.operations import is_cell_protected

    db = golden_timetable_db
    assert is_cell_protected(db, class_section_id=1, day=1, period=1) is True
    assert is_cell_protected(db, class_section_id=1, day=1, period=2) is False
    assert is_cell_protected(db, class_section_id=7, day=3, period=6) is True
    db.execute(
        "DELETE FROM assignments WHERE class_section_id = 2 AND day = 1 AND period = 7"
    )
    db.commit()
    assert is_cell_protected(db, class_section_id=2, day=1, period=7) is False


def test_commit_move_session_raises_while_red_remains_no_mutation(golden_timetable_db):
    import pytest

    from timetable.operations import (
        cancel_move_session,
        commit_move_session,
        start_move,
    )

    db = golden_timetable_db
    (mover_id,) = db.execute(
        "SELECT id FROM assignments WHERE class_section_id = 2 AND day = 1 AND period = 1"
    ).fetchone()

    session = start_move(db, mover_id, target_day=1, target_period=2)
    assert session.pending_displacement is not None

    with pytest.raises(ValueError):
        commit_move_session(session)

    # commit_move_session raising is a refusal to commit, not an automatic
    # cancel -- the staged (uncommitted) change is still visible on this
    # same connection until explicitly cancelled. The real "no durable
    # mutation" guarantee is that cancel, afterward, still fully reverts it.
    cancel_move_session(session)
    row = db.execute(
        "SELECT day, period FROM assignments WHERE id = ?", (mover_id,)
    ).fetchone()
    assert row == (1, 1)


def test_commit_move_session_durable_on_fresh_connection(tmp_path):
    import sqlite3

    from tests.golden_fixture import build_golden_timetable
    from timetable.db import create_fresh_db
    from timetable.operations import (
        commit_move_session,
        resolve_displaced_slot,
        start_move,
    )

    db_path = str(tmp_path / "chainmove.db")
    db = create_fresh_db(db_path)
    build_golden_timetable(db)

    id1 = db.execute(
        "SELECT id FROM assignments WHERE class_section_id = 2 AND day = 1 AND period = 1"
    ).fetchone()[0]

    session = start_move(db, id1, target_day=1, target_period=2)
    resolve_displaced_slot(session, target_day=1, target_period=1)
    commit_move_session(session)
    db.close()

    fresh = sqlite3.connect(db_path)
    (period,) = fresh.execute(
        "SELECT period FROM assignments WHERE id = ?", (id1,)
    ).fetchone()
    fresh.close()
    assert period == 2


def test_cancel_move_session_reverts_entire_chain_at_any_point(golden_timetable_db):
    from timetable.operations import (
        cancel_move_session,
        resolve_displaced_slot,
        start_move,
    )

    db = golden_timetable_db
    id1 = db.execute(
        "SELECT id FROM assignments WHERE class_section_id = 2 AND day = 1 AND period = 1"
    ).fetchone()[0]

    session = start_move(db, id1, target_day=1, target_period=2)
    resolve_displaced_slot(session, target_day=1, target_period=3)

    cancel_move_session(session)

    row = db.execute(
        "SELECT day, period FROM assignments WHERE id = ?", (id1,)
    ).fetchone()
    assert row == (1, 1)


def test_commit_or_cancel_on_closed_move_session_raises(golden_timetable_db):
    import pytest

    from timetable.operations import (
        cancel_move_session,
        commit_move_session,
        start_move,
    )

    db = golden_timetable_db
    id1 = db.execute(
        "SELECT id FROM assignments WHERE class_section_id = 2 AND day = 1 AND period = 1"
    ).fetchone()[0]
    db.execute(
        "DELETE FROM assignments WHERE class_section_id = 2 AND day = 1 AND period = 7"
    )
    db.commit()

    session = start_move(db, id1, target_day=1, target_period=7)
    commit_move_session(session)

    with pytest.raises(ValueError):
        commit_move_session(session)
    with pytest.raises(ValueError):
        cancel_move_session(session)


def test_start_move_on_tukra_row_raises(golden_timetable_db):
    import pytest

    from timetable.operations import start_move

    db = golden_timetable_db
    (tukra_id,) = db.execute(
        "SELECT id FROM assignments WHERE slot_type = 'tukra' LIMIT 1"
    ).fetchone()

    with pytest.raises(ValueError):
        start_move(db, tukra_id, target_day=1, target_period=1)


def test_combined_ab_sibling_unaffected_by_single_side_move(golden_timetable_db):
    from timetable.operations import cancel_move_session, start_move

    db = golden_timetable_db
    # class_section_id=9/10, day=1, period=4: combined_AB, teacher_id=4.
    (mover_id,) = db.execute(
        "SELECT id FROM assignments WHERE class_section_id = 9 AND day = 1 AND period = 4"
    ).fetchone()
    sibling_before = db.execute(
        "SELECT teacher_id, subject_id FROM assignments WHERE class_section_id = 10 AND day = 1 AND period = 4"
    ).fetchone()
    db.execute(
        "DELETE FROM assignments WHERE class_section_id = 9 AND day = 1 AND period = 7"
    )
    db.commit()

    session = start_move(db, mover_id, target_day=1, target_period=7)

    sibling_after = db.execute(
        "SELECT teacher_id, subject_id FROM assignments WHERE class_section_id = 10 AND day = 1 AND period = 4"
    ).fetchone()
    assert sibling_after == sibling_before
    cancel_move_session(session)


def test_cross_section_teacher_clash_visible_not_blocking(golden_timetable_db):
    from timetable.operations import commit_move_session, start_move

    db = golden_timetable_db
    db.execute(
        "DELETE FROM assignments WHERE class_section_id = 2 AND day = 1 AND period = 7"
    )
    db.commit()

    # Find a teacher already busy elsewhere at (day=1, period=7).
    busy_teacher_id = db.execute(
        "SELECT teacher_id FROM assignments WHERE day = 1 AND period = 7 AND teacher_id != 0 LIMIT 1"
    ).fetchone()[0]

    (mover_id,) = db.execute(
        "SELECT id FROM assignments WHERE class_section_id = 2 AND day = 1 AND period = 1"
    ).fetchone()
    db.execute(
        "UPDATE assignments SET teacher_id = ? WHERE id = ?",
        (busy_teacher_id, mover_id),
    )
    db.commit()

    session = start_move(db, mover_id, target_day=1, target_period=7)
    assert session.pending_displacement is None

    violations = session.session.validate()
    assert any(v.kind == "teacher_clash" for v in violations)

    commit_move_session(session)  # must NOT raise -- not blocked by cross-section clash
