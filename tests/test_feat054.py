"""RED-phase tests for FEAT-054 (create_elective_block, edit_elective_block,
preview_move_block/move_block -- the pure operations behind the elective
block editor; the screen itself, per CLAUDE.md §6, is exercised manually,
not via pytest).

None of these exist yet in timetable/operations.py -- every test here is
expected to fail with ImportError until FEAT-054 is implemented. Imports are
function-local so each test fails individually.

class_section_id=1/2 ("6-A"/"6-B") have no existing elective block in the
golden fixture -- safe for create/edit tests. Real elective block id=1
(golden fixture): grade '9', day=3, period=6, rooms cs=7 ("9-A") comp,
cs=8 ("9-B") bio.
"""


def test_create_elective_block_inserts_block_and_two_assignments(db):
    from timetable.operations import create_elective_block

    block_id = create_elective_block(
        db,
        grade="6",
        day=1,
        period=1,
        computer_teacher_id=1,
        bio_teacher_id=2,
        computer_room_id=1,
        bio_room_id=2,
    )

    block = db.execute(
        "SELECT grade, day, period, computer_teacher_id, bio_teacher_id, "
        "computer_room_id, bio_room_id FROM elective_blocks WHERE id = ?",
        (block_id,),
    ).fetchone()
    assert block == ("6", 1, 1, 1, 2, 1, 2)
    rows = db.execute(
        "SELECT class_section_id, teacher_id, group_type, block_id FROM assignments "
        "WHERE block_id = ? ORDER BY class_section_id",
        (block_id,),
    ).fetchall()
    assert rows == [
        (1, 1, "elective_block", block_id),
        (2, 2, "elective_block", block_id),
    ]


def test_create_elective_block_clean_under_check_block_integrity(db):
    from timetable.operations import create_elective_block
    from timetable.validation import check_block_integrity

    create_elective_block(
        db,
        grade="6",
        day=1,
        period=1,
        computer_teacher_id=1,
        bio_teacher_id=2,
        computer_room_id=1,
        bio_room_id=2,
    )

    assert check_block_integrity(db) == []


def test_create_elective_block_wrong_section_count_raises(db):
    import pytest

    from timetable.operations import create_elective_block

    with pytest.raises(ValueError):
        create_elective_block(
            db,
            grade="1",
            day=1,
            period=1,
            computer_teacher_id=1,
            bio_teacher_id=2,
            computer_room_id=15,
            bio_room_id=16,
        )


def test_create_elective_block_same_room_twice_raises(db):
    import pytest

    from timetable.operations import create_elective_block

    with pytest.raises(ValueError):
        create_elective_block(
            db,
            grade="6",
            day=1,
            period=1,
            computer_teacher_id=1,
            bio_teacher_id=2,
            computer_room_id=1,
            bio_room_id=1,
        )


def test_create_elective_block_occupied_computer_room_raises_no_mutation(db):
    import pytest

    from timetable.operations import create_elective_block, place_assignment

    (subject_id,) = db.execute("SELECT id FROM subjects LIMIT 1").fetchone()
    place_assignment(
        db, class_section_id=1, day=1, period=1, teacher_id=9, subject_id=subject_id
    )

    with pytest.raises(ValueError):
        create_elective_block(
            db,
            grade="6",
            day=1,
            period=1,
            computer_teacher_id=1,
            bio_teacher_id=2,
            computer_room_id=1,
            bio_room_id=2,
        )
    assert db.execute("SELECT COUNT(*) FROM elective_blocks").fetchone()[0] == 0


def test_create_elective_block_occupied_bio_room_raises_no_mutation(db):
    import pytest

    from timetable.operations import create_elective_block, place_assignment

    (subject_id,) = db.execute("SELECT id FROM subjects LIMIT 1").fetchone()
    place_assignment(
        db, class_section_id=2, day=1, period=1, teacher_id=9, subject_id=subject_id
    )

    with pytest.raises(ValueError):
        create_elective_block(
            db,
            grade="6",
            day=1,
            period=1,
            computer_teacher_id=1,
            bio_teacher_id=2,
            computer_room_id=1,
            bio_room_id=2,
        )
    assert db.execute("SELECT COUNT(*) FROM elective_blocks").fetchone()[0] == 0


def test_create_elective_block_missing_subject_raises(db_with_schema_only):
    import pytest

    from timetable.operations import create_elective_block

    db = db_with_schema_only
    db.execute(
        "INSERT INTO teachers (id, full_name, short_name, designation, target_periods, active, left_date) "
        "VALUES (0, 'Unassigned', '—', NULL, 0, 1, NULL), "
        "(1, 'A', 'A', NULL, 20, 1, NULL), (2, 'B', 'B', NULL, 20, 1, NULL)"
    )
    db.execute(
        "INSERT INTO class_sections (id, name, grade, section, capacity, extras) "
        "VALUES (1, '6-A', '6', 'A', 7, 0), (2, '6-B', '6', 'B', 7, 0)"
    )
    db.commit()

    with pytest.raises(ValueError):
        create_elective_block(
            db,
            grade="6",
            day=1,
            period=1,
            computer_teacher_id=1,
            bio_teacher_id=2,
            computer_room_id=1,
            bio_room_id=2,
        )


def test_edit_elective_block_replaces_both_sides_keeps_day_period(db):
    from timetable.operations import create_elective_block, edit_elective_block

    block_id = create_elective_block(
        db,
        grade="6",
        day=1,
        period=1,
        computer_teacher_id=1,
        bio_teacher_id=2,
        computer_room_id=1,
        bio_room_id=2,
    )

    edit_elective_block(
        db,
        block_id,
        computer_teacher_id=9,
        bio_teacher_id=10,
        computer_room_id=1,
        bio_room_id=2,
    )

    block = db.execute(
        "SELECT day, period, computer_teacher_id, bio_teacher_id FROM elective_blocks WHERE id = ?",
        (block_id,),
    ).fetchone()
    assert block == (1, 1, 9, 10)
    rows = db.execute(
        "SELECT teacher_id FROM assignments WHERE block_id = ? ORDER BY class_section_id",
        (block_id,),
    ).fetchall()
    assert rows == [(9,), (10,)]


def test_edit_elective_block_clean_under_check_block_integrity(db):
    from timetable.operations import create_elective_block, edit_elective_block
    from timetable.validation import check_block_integrity

    block_id = create_elective_block(
        db,
        grade="6",
        day=1,
        period=1,
        computer_teacher_id=1,
        bio_teacher_id=2,
        computer_room_id=1,
        bio_room_id=2,
    )
    edit_elective_block(
        db,
        block_id,
        computer_teacher_id=9,
        bio_teacher_id=10,
        computer_room_id=1,
        bio_room_id=2,
    )

    assert check_block_integrity(db) == []


def test_edit_elective_block_nonexistent_raises(db):
    import pytest

    from timetable.operations import edit_elective_block

    with pytest.raises(ValueError):
        edit_elective_block(
            db,
            999999,
            computer_teacher_id=1,
            bio_teacher_id=2,
            computer_room_id=1,
            bio_room_id=2,
        )


def test_edit_elective_block_same_room_twice_raises(db):
    import pytest

    from timetable.operations import create_elective_block, edit_elective_block

    block_id = create_elective_block(
        db,
        grade="6",
        day=1,
        period=1,
        computer_teacher_id=1,
        bio_teacher_id=2,
        computer_room_id=1,
        bio_room_id=2,
    )

    with pytest.raises(ValueError):
        edit_elective_block(
            db,
            block_id,
            computer_teacher_id=9,
            bio_teacher_id=10,
            computer_room_id=1,
            bio_room_id=1,
        )


def test_preview_move_block_never_commits(golden_timetable_db):
    from timetable.operations import preview_move_block

    db = golden_timetable_db
    before_block = db.execute(
        "SELECT day, period FROM elective_blocks WHERE id = 1"
    ).fetchone()
    before_rows = db.execute(
        "SELECT day, period FROM assignments WHERE block_id = 1 ORDER BY class_section_id"
    ).fetchall()

    preview_move_block(db, block_id=1, new_day=1, new_period=2)

    after_block = db.execute(
        "SELECT day, period FROM elective_blocks WHERE id = 1"
    ).fetchone()
    after_rows = db.execute(
        "SELECT day, period FROM assignments WHERE block_id = 1 ORDER BY class_section_id"
    ).fetchall()
    assert after_block == before_block
    assert after_rows == before_rows


def test_move_block_relocates_both_sides_atomically_durable(tmp_path):
    import sqlite3

    from tests.golden_fixture import build_golden_timetable
    from timetable.db import create_fresh_db
    from timetable.operations import move_block

    db_path = str(tmp_path / "moveblock.db")
    db = create_fresh_db(db_path)
    build_golden_timetable(db)

    move_block(db, block_id=1, new_day=1, new_period=2)
    db.close()

    fresh = sqlite3.connect(db_path)
    block = fresh.execute(
        "SELECT day, period FROM elective_blocks WHERE id = 1"
    ).fetchone()
    rows = fresh.execute(
        "SELECT day, period FROM assignments WHERE block_id = 1"
    ).fetchall()
    fresh.close()
    assert block == (1, 2)
    assert all(r == (1, 2) for r in rows)


def test_move_block_target_collision_visible_not_blocking(golden_timetable_db):
    from timetable.operations import move_block, preview_move_block

    db = golden_timetable_db
    # (day=1, period=1) is already occupied for both cs=7 and cs=8 by
    # ordinary rows in the fully-packed golden fixture.
    violations = preview_move_block(db, block_id=1, new_day=1, new_period=1)
    assert len(violations) > 0

    move_block(db, block_id=1, new_day=1, new_period=1)  # must NOT raise

    block = db.execute(
        "SELECT day, period FROM elective_blocks WHERE id = 1"
    ).fetchone()
    assert block == (1, 1)


def test_move_block_null_room_relocates_existing_side_only(golden_timetable_db):
    from timetable.operations import move_block

    db = golden_timetable_db
    cur = db.execute(
        "INSERT INTO elective_blocks (grade, day, period, computer_teacher_id, "
        "bio_teacher_id, computer_room_id, bio_room_id) VALUES ('7', 4, 2, 1, 12, 3, NULL)"
    )
    db.commit()
    new_block_id = cur.lastrowid
    cur2 = db.execute(
        "INSERT INTO assignments (teacher_id, class_section_id, day, period, "
        "slot_type, subject_id, group_type, block_id) VALUES "
        "(1, 3, 4, 2, 'regular', 8, 'elective_block', ?)",
        (new_block_id,),
    )
    assignment_id = cur2.lastrowid
    db.commit()

    move_block(db, block_id=new_block_id, new_day=5, new_period=3)

    row = db.execute(
        "SELECT day, period FROM assignments WHERE id = ?", (assignment_id,)
    ).fetchone()
    assert row == (5, 3)
    block = db.execute(
        "SELECT day, period FROM elective_blocks WHERE id = ?", (new_block_id,)
    ).fetchone()
    assert block == (5, 3)


def test_move_block_nonexistent_raises(golden_timetable_db):
    import pytest

    from timetable.operations import move_block, preview_move_block

    db = golden_timetable_db
    with pytest.raises(ValueError):
        preview_move_block(db, block_id=999999, new_day=1, new_period=1)
    with pytest.raises(ValueError):
        move_block(db, block_id=999999, new_day=1, new_period=1)
