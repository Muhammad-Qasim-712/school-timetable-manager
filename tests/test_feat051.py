"""RED-phase tests for FEAT-051 (place_assignment, auto_place_weekly,
set_class_master -- the pure operations behind the builder screen; the
screen itself, per CLAUDE.md §6, is exercised manually, not via pytest).

None of these exist yet in timetable/operations.py -- every test here is
expected to fail with ImportError until FEAT-051 is implemented. Imports are
function-local so each test fails individually.

class_section_id=1 ("6-A") has capacity=7, extras=0. class_section_id=15
("1") has capacity=5, extras=2.
"""


def test_place_assignment_inserts_regular_row(db):
    from timetable.operations import place_assignment

    (subject_id,) = db.execute("SELECT id FROM subjects LIMIT 1").fetchone()

    place_assignment(
        db, class_section_id=1, day=1, period=1, teacher_id=1, subject_id=subject_id
    )

    row = db.execute(
        "SELECT teacher_id, slot_type, subject_id, group_type FROM assignments "
        "WHERE class_section_id = 1 AND day = 1 AND period = 1"
    ).fetchone()
    assert row == (1, "regular", subject_id, "single")


def test_place_assignment_occupied_cell_raises(db):
    import pytest

    from timetable.operations import place_assignment

    (subject_id,) = db.execute("SELECT id FROM subjects LIMIT 1").fetchone()
    place_assignment(
        db, class_section_id=1, day=1, period=1, teacher_id=1, subject_id=subject_id
    )

    with pytest.raises(ValueError):
        place_assignment(
            db, class_section_id=1, day=1, period=1, teacher_id=2, subject_id=subject_id
        )

    row = db.execute(
        "SELECT teacher_id FROM assignments WHERE class_section_id = 1 AND day = 1 AND period = 1"
    ).fetchone()
    assert row == (1,)


def test_auto_place_weekly_places_five_rows_lowest_open_period(db):
    from timetable.operations import auto_place_weekly

    (subject_id,) = db.execute("SELECT id FROM subjects LIMIT 1").fetchone()

    auto_place_weekly(db, class_section_id=1, subject_id=subject_id, teacher_id=1)

    rows = db.execute(
        "SELECT day, period FROM assignments WHERE class_section_id = 1 ORDER BY day"
    ).fetchall()
    assert rows == [(1, 1), (2, 1), (3, 1), (4, 1), (5, 1)]


def test_auto_place_weekly_skips_already_filled_periods(db):
    from timetable.operations import auto_place_weekly, place_assignment

    (subject_a,) = db.execute("SELECT id FROM subjects LIMIT 1").fetchone()
    (subject_b,) = db.execute(
        "SELECT id FROM subjects WHERE id != ?", (subject_a,)
    ).fetchone()

    for day in range(1, 6):
        place_assignment(
            db,
            class_section_id=1,
            day=day,
            period=1,
            teacher_id=1,
            subject_id=subject_a,
        )

    auto_place_weekly(db, class_section_id=1, subject_id=subject_b, teacher_id=2)

    rows = db.execute(
        "SELECT day, period FROM assignments WHERE class_section_id = 1 AND subject_id = ? ORDER BY day",
        (subject_b,),
    ).fetchall()
    assert rows == [(1, 2), (2, 2), (3, 2), (4, 2), (5, 2)]


def test_auto_place_weekly_capacity_met_day_raises_no_partial_insert(db):
    import pytest

    from timetable.operations import auto_place_weekly, place_assignment

    subject_ids = [
        r[0] for r in db.execute("SELECT id FROM subjects LIMIT 5").fetchall()
    ]
    # class_section_id=15 has capacity=5 -- fill all 5 regular periods for
    # day=3 only (deliberately NOT day=1: DAYS iterates 1..5, so if day=3's
    # failure were only checked after days 1-2 were already inserted, an
    # 'insert-as-you-go' implementation would leave a partial 2-day insert
    # behind -- placing the full day at day=1 instead would make every
    # implementation raise on the very first day checked, unable to
    # distinguish 'pre-compute all targets, then insert' from 'insert as
    # you go', which is exactly the claim this test exists to prove).
    for period, sid in enumerate(subject_ids, start=1):
        place_assignment(
            db, class_section_id=15, day=3, period=period, teacher_id=1, subject_id=sid
        )

    (new_subject_id,) = db.execute("SELECT id FROM subjects LIMIT 1").fetchone()
    with pytest.raises(ValueError):
        auto_place_weekly(
            db, class_section_id=15, subject_id=new_subject_id, teacher_id=2
        )

    count = db.execute(
        "SELECT COUNT(*) FROM assignments WHERE class_section_id = 15 AND teacher_id = 2"
    ).fetchone()[0]
    assert count == 0


def test_auto_place_weekly_two_subjects_no_collision(db):
    from timetable.operations import auto_place_weekly

    (subject_a,) = db.execute("SELECT id FROM subjects LIMIT 1").fetchone()
    (subject_b,) = db.execute(
        "SELECT id FROM subjects WHERE id != ?", (subject_a,)
    ).fetchone()

    auto_place_weekly(db, class_section_id=1, subject_id=subject_a, teacher_id=1)
    auto_place_weekly(db, class_section_id=1, subject_id=subject_b, teacher_id=2)

    total = db.execute(
        "SELECT COUNT(*) FROM assignments WHERE class_section_id = 1"
    ).fetchone()[0]
    assert total == 10
    periods_b = db.execute(
        "SELECT DISTINCT period FROM assignments WHERE class_section_id = 1 AND subject_id = ?",
        (subject_b,),
    ).fetchall()
    assert periods_b == [(2,)]


def test_set_class_master_creates_row_and_five_p1_rows(db):
    from timetable.operations import set_class_master

    (subject_id,) = db.execute("SELECT id FROM subjects LIMIT 1").fetchone()

    set_class_master(db, teacher_id=1, class_section_id=1, subject_id=subject_id)

    master = db.execute(
        "SELECT teacher_id, class_section_id, subject_id FROM class_masters WHERE class_section_id = 1"
    ).fetchone()
    assert master == (1, 1, subject_id)
    rows = db.execute(
        "SELECT day, teacher_id, subject_id FROM assignments "
        "WHERE class_section_id = 1 AND period = 1 ORDER BY day"
    ).fetchall()
    assert rows == [(d, 1, subject_id) for d in range(1, 6)]


def test_set_class_master_check_class_master_locks_clean_after(db):
    from timetable.operations import set_class_master
    from timetable.validation import check_class_master_locks

    (subject_id,) = db.execute("SELECT id FROM subjects LIMIT 1").fetchone()
    set_class_master(db, teacher_id=1, class_section_id=1, subject_id=subject_id)

    assert check_class_master_locks(db) == []


def test_set_class_master_existing_master_raises_no_mutation(db):
    import pytest

    from timetable.operations import set_class_master

    (subject_id,) = db.execute("SELECT id FROM subjects LIMIT 1").fetchone()
    set_class_master(db, teacher_id=1, class_section_id=1, subject_id=subject_id)

    with pytest.raises(ValueError):
        set_class_master(db, teacher_id=2, class_section_id=1, subject_id=subject_id)

    count = db.execute(
        "SELECT COUNT(*) FROM class_masters WHERE class_section_id = 1"
    ).fetchone()[0]
    assert count == 1


def test_set_class_master_occupied_p1_cell_raises_no_partial_insert(db):
    import pytest

    from timetable.operations import place_assignment, set_class_master

    (subject_id,) = db.execute("SELECT id FROM subjects LIMIT 1").fetchone()
    place_assignment(
        db, class_section_id=1, day=3, period=1, teacher_id=9, subject_id=subject_id
    )

    with pytest.raises(ValueError):
        set_class_master(db, teacher_id=1, class_section_id=1, subject_id=subject_id)

    master_count = db.execute(
        "SELECT COUNT(*) FROM class_masters WHERE class_section_id = 1"
    ).fetchone()[0]
    assert master_count == 0
    p1_rows = db.execute(
        "SELECT day FROM assignments WHERE class_section_id = 1 AND period = 1"
    ).fetchall()
    assert p1_rows == [(3,)]  # only the pre-existing row, no partial insert
