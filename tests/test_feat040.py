"""RED-phase tests for FEAT-040 (transactional preview core: PendingSession).

None of PendingSession/open_pending_session exist yet in
timetable/operations.py (the module itself doesn't exist yet) -- every test
here is expected to fail with ModuleNotFoundError/ImportError until FEAT-040
is implemented. Imports are function-local so pytest collection succeeds and
each test fails individually and visibly, per the established convention
(FEAT-030/031/etc.).
"""


def test_open_pending_session_returns_empty_session_no_sql_issued(db):
    from timetable.operations import open_pending_session

    before = db.execute("SELECT COUNT(*) FROM assignments").fetchone()[0]
    session = open_pending_session(db)
    after = db.execute("SELECT COUNT(*) FROM assignments").fetchone()[0]

    assert session.touched_ids == []
    assert session.db is db
    assert before == after


def test_stage_updates_only_named_fields(golden_timetable_db):
    from timetable.operations import open_pending_session

    db = golden_timetable_db
    row = db.execute(
        "SELECT id, teacher_id, class_section_id, day, period, subject_id, "
        "slot_type, group_type, block_id, custom_subject, custom_short "
        "FROM assignments WHERE slot_type = 'regular' AND group_type = 'single' LIMIT 1"
    ).fetchone()
    (
        assignment_id,
        old_teacher_id,
        cs_id,
        day,
        period,
        subject_id,
        slot_type,
        group_type,
        block_id,
        custom_subject,
        custom_short,
    ) = row
    new_teacher_id = db.execute(
        "SELECT id FROM teachers WHERE id != ? AND id != 0", (old_teacher_id,)
    ).fetchone()[0]

    session = open_pending_session(db)
    session.stage(assignment_id, teacher_id=new_teacher_id)

    updated = db.execute(
        "SELECT teacher_id, class_section_id, day, period, subject_id, "
        "slot_type, group_type, block_id, custom_subject, custom_short "
        "FROM assignments WHERE id = ?",
        (assignment_id,),
    ).fetchone()
    assert updated == (
        new_teacher_id,
        cs_id,
        day,
        period,
        subject_id,
        slot_type,
        group_type,
        block_id,
        custom_subject,
        custom_short,
    )
    session.cancel()


def test_stage_appends_to_touched_ids_with_duplicates(golden_timetable_db):
    from timetable.operations import open_pending_session

    db = golden_timetable_db
    (assignment_id,) = db.execute("SELECT id FROM assignments LIMIT 1").fetchone()

    session = open_pending_session(db)
    session.stage(assignment_id)
    session.stage(assignment_id)

    assert session.touched_ids == [assignment_id, assignment_id]
    session.cancel()


def test_stage_unknown_assignment_id_raises_no_mutation(db):
    import pytest

    from timetable.operations import open_pending_session

    session = open_pending_session(db)
    with pytest.raises(ValueError):
        session.stage(999999, teacher_id=1)

    assert session.touched_ids == []


def test_validate_matches_run_all_validations_on_staged_state(golden_timetable_db):
    from timetable.operations import open_pending_session
    from timetable.validation import run_all_validations

    db = golden_timetable_db
    row = db.execute(
        "SELECT id, teacher_id FROM assignments WHERE slot_type = 'regular' "
        "AND group_type = 'single' LIMIT 1"
    ).fetchone()
    assignment_id, old_teacher_id = row
    # Pick a teacher who already teaches elsewhere at this exact (day, period)
    # to guarantee a real, staged-state teacher clash.
    day, period = db.execute(
        "SELECT day, period FROM assignments WHERE id = ?", (assignment_id,)
    ).fetchone()
    other_teacher_id = db.execute(
        "SELECT teacher_id FROM assignments WHERE day = ? AND period = ? "
        "AND teacher_id != ? AND teacher_id != 0 LIMIT 1",
        (day, period, old_teacher_id),
    ).fetchone()[0]

    session = open_pending_session(db)
    session.stage(assignment_id, teacher_id=other_teacher_id)

    staged_violations = session.validate()
    direct_violations = run_all_validations(db)

    assert staged_violations == direct_violations
    assert any(v.kind == "teacher_clash" for v in staged_violations)
    session.cancel()


def test_commit_is_durable_on_fresh_connection(tmp_path):
    import sqlite3

    from timetable.db import create_fresh_db
    from timetable.operations import open_pending_session

    db_path = str(tmp_path / "durable.db")
    db = create_fresh_db(db_path)
    from tests.golden_fixture import build_golden_timetable

    build_golden_timetable(db)

    row = db.execute(
        "SELECT id, teacher_id FROM assignments WHERE slot_type = 'regular' "
        "AND group_type = 'single' LIMIT 1"
    ).fetchone()
    assignment_id, old_teacher_id = row
    new_teacher_id = db.execute(
        "SELECT id FROM teachers WHERE id != ? AND id != 0", (old_teacher_id,)
    ).fetchone()[0]

    session = open_pending_session(db)
    session.stage(assignment_id, teacher_id=new_teacher_id)
    session.commit()
    db.close()

    fresh = sqlite3.connect(db_path)
    (persisted_teacher_id,) = fresh.execute(
        "SELECT teacher_id FROM assignments WHERE id = ?", (assignment_id,)
    ).fetchone()
    fresh.close()

    assert persisted_teacher_id == new_teacher_id


def test_cancel_leaves_db_completely_unchanged(golden_timetable_db):
    from timetable.operations import open_pending_session

    db = golden_timetable_db
    row = db.execute(
        "SELECT id, teacher_id FROM assignments WHERE slot_type = 'regular' LIMIT 1"
    ).fetchone()
    assignment_id, old_teacher_id = row
    new_teacher_id = db.execute(
        "SELECT id FROM teachers WHERE id != ? AND id != 0", (old_teacher_id,)
    ).fetchone()[0]

    session = open_pending_session(db)
    session.stage(assignment_id, teacher_id=new_teacher_id)
    session.cancel()

    (current_teacher_id,) = db.execute(
        "SELECT teacher_id FROM assignments WHERE id = ?", (assignment_id,)
    ).fetchone()
    assert current_teacher_id == old_teacher_id


def test_cancel_reverts_all_staged_changes_in_multi_step_session(golden_timetable_db):
    from timetable.operations import open_pending_session

    db = golden_timetable_db
    rows = db.execute(
        "SELECT id, teacher_id FROM assignments WHERE slot_type = 'regular' LIMIT 2"
    ).fetchall()
    (id_a, teacher_a), (id_b, teacher_b) = rows
    other_teacher = db.execute(
        "SELECT id FROM teachers WHERE id NOT IN (?, ?, 0)", (teacher_a, teacher_b)
    ).fetchone()[0]

    session = open_pending_session(db)
    session.stage(id_a, teacher_id=other_teacher)
    session.stage(id_b, teacher_id=other_teacher)
    session.cancel()

    current_a = db.execute(
        "SELECT teacher_id FROM assignments WHERE id = ?", (id_a,)
    ).fetchone()[0]
    current_b = db.execute(
        "SELECT teacher_id FROM assignments WHERE id = ?", (id_b,)
    ).fetchone()[0]
    assert current_a == teacher_a
    assert current_b == teacher_b


def test_commit_or_cancel_twice_raises_valueerror(golden_timetable_db):
    import pytest

    from timetable.operations import open_pending_session

    db = golden_timetable_db
    (assignment_id,) = db.execute("SELECT id FROM assignments LIMIT 1").fetchone()

    session = open_pending_session(db)
    session.stage(assignment_id)
    session.commit()
    with pytest.raises(ValueError):
        session.commit()

    session2 = open_pending_session(db)
    session2.stage(assignment_id)
    session2.cancel()
    with pytest.raises(ValueError):
        session2.cancel()

    session3 = open_pending_session(db)
    session3.stage(assignment_id)
    session3.commit()
    with pytest.raises(ValueError):
        session3.cancel()

    session4 = open_pending_session(db)
    session4.stage(assignment_id)
    session4.cancel()
    with pytest.raises(ValueError):
        session4.commit()


def test_stage_or_validate_after_close_raises_valueerror(golden_timetable_db):
    import pytest

    from timetable.operations import open_pending_session

    db = golden_timetable_db
    (assignment_id,) = db.execute("SELECT id FROM assignments LIMIT 1").fetchone()

    session = open_pending_session(db)
    session.stage(assignment_id)
    session.cancel()

    with pytest.raises(ValueError):
        session.stage(assignment_id)
    with pytest.raises(ValueError):
        session.validate()


def test_stage_failure_partway_does_not_close_session(golden_timetable_db):
    import pytest

    from timetable.operations import open_pending_session

    db = golden_timetable_db
    (assignment_id,) = db.execute("SELECT id FROM assignments LIMIT 1").fetchone()

    session = open_pending_session(db)
    session.stage(assignment_id)
    with pytest.raises(ValueError):
        session.stage(999999, teacher_id=1)

    # Session must still be open -- cancel() must succeed, not raise.
    session.cancel()


def test_stage_with_no_fields_is_legal_noop(golden_timetable_db):
    from timetable.operations import open_pending_session

    db = golden_timetable_db
    row = db.execute(
        "SELECT id, teacher_id FROM assignments WHERE slot_type = 'regular' LIMIT 1"
    ).fetchone()
    assignment_id, old_teacher_id = row

    session = open_pending_session(db)
    session.stage(assignment_id)

    assert session.touched_ids == [assignment_id]
    (current_teacher_id,) = db.execute(
        "SELECT teacher_id FROM assignments WHERE id = ?", (assignment_id,)
    ).fetchone()
    assert current_teacher_id == old_teacher_id
    session.cancel()


def test_round_trip_commit_matches_pre_commit_validation(golden_timetable_db):
    from timetable.operations import open_pending_session
    from timetable.validation import run_all_validations

    db = golden_timetable_db
    row = db.execute(
        "SELECT id, teacher_id, day, period FROM assignments "
        "WHERE slot_type = 'regular' AND group_type = 'single' LIMIT 1"
    ).fetchone()
    assignment_id, old_teacher_id, day, period = row
    other_teacher_id = db.execute(
        "SELECT teacher_id FROM assignments WHERE day = ? AND period = ? "
        "AND teacher_id != ? AND teacher_id != 0 LIMIT 1",
        (day, period, old_teacher_id),
    ).fetchone()[0]

    session = open_pending_session(db)
    session.stage(assignment_id, teacher_id=other_teacher_id)
    pre_commit_violations = session.validate()
    session.commit()

    post_commit_violations = run_all_validations(db)
    assert post_commit_violations == pre_commit_violations


def test_round_trip_cancel_matches_pre_session_state(golden_timetable_db):
    from timetable.operations import open_pending_session
    from timetable.validation import run_all_validations

    db = golden_timetable_db
    before_violations = run_all_validations(db)

    row = db.execute(
        "SELECT id, teacher_id FROM assignments WHERE slot_type = 'regular' LIMIT 1"
    ).fetchone()
    assignment_id, old_teacher_id = row
    other_teacher_id = db.execute(
        "SELECT id FROM teachers WHERE id != ? AND id != 0", (old_teacher_id,)
    ).fetchone()[0]

    session = open_pending_session(db)
    session.stage(assignment_id, teacher_id=other_teacher_id)
    session.validate()
    session.cancel()

    after_violations = run_all_validations(db)
    assert after_violations == before_violations
