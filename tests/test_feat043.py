"""RED-phase tests for FEAT-043 (set_split_regular — split-regular builder
operation).

Neither set_split_regular nor SplitPart exist yet in timetable/operations.py
-- every test here is expected to fail with ImportError until FEAT-043 is
implemented. Imports are function-local so each test fails individually.

Real seed facts: teacher_id=4 short_name='Zulfiqar', subject_id=11 is
"Pakistan Studies" (short_form 'P.St'); teacher_id=5 short_name='Haroon',
subject_id=13 is "TJQ (Tarjum-tul-Quran)" (short_form 'TJQ') -- MY_REQUIREMENTS
§F.12a's own worked example, reproduced exactly.
"""


def test_set_split_regular_valid_two_part_partition_inserts_five_rows(db):
    from timetable.operations import SplitPart, set_split_regular

    parts = [
        SplitPart(days=frozenset({1, 2, 3}), teacher_id=4, subject_id=11),
        SplitPart(days=frozenset({4, 5}), teacher_id=5, subject_id=13),
    ]
    set_split_regular(db, class_section_id=9, period=4, parts=parts)

    rows = db.execute(
        "SELECT day, teacher_id, subject_id FROM assignments "
        "WHERE class_section_id = 9 AND period = 4 ORDER BY day"
    ).fetchall()
    assert rows == [
        (1, 4, 11),
        (2, 4, 11),
        (3, 4, 11),
        (4, 5, 13),
        (5, 5, 13),
    ]

    from timetable.validation import check_split_regular

    assert check_split_regular(db) == []


def test_set_split_regular_valid_three_part_partition_accepted(db):
    from timetable.operations import SplitPart, set_split_regular

    parts = [
        SplitPart(days=frozenset({1, 2}), teacher_id=4, subject_id=11),
        SplitPart(days=frozenset({3}), teacher_id=5, subject_id=13),
        SplitPart(days=frozenset({4, 5}), teacher_id=6, subject_id=2),
    ]
    set_split_regular(db, class_section_id=9, period=4, parts=parts)

    rows = db.execute(
        "SELECT day, teacher_id FROM assignments WHERE class_section_id = 9 AND period = 4 ORDER BY day"
    ).fetchall()
    assert rows == [(1, 4), (2, 4), (3, 5), (4, 6), (5, 6)]


def test_set_split_regular_overlapping_days_raises_no_mutation(db):
    import pytest

    from timetable.operations import SplitPart, set_split_regular

    parts = [
        SplitPart(days=frozenset({1, 2, 3}), teacher_id=4, subject_id=11),
        SplitPart(days=frozenset({3, 4, 5}), teacher_id=5, subject_id=13),
    ]
    with pytest.raises(ValueError):
        set_split_regular(db, class_section_id=9, period=4, parts=parts)

    count = db.execute(
        "SELECT COUNT(*) FROM assignments WHERE class_section_id = 9 AND period = 4"
    ).fetchone()[0]
    assert count == 0


def test_set_split_regular_gap_raises_no_mutation(db):
    import pytest

    from timetable.operations import SplitPart, set_split_regular

    parts = [
        SplitPart(days=frozenset({1, 2}), teacher_id=4, subject_id=11),
        SplitPart(days=frozenset({4, 5}), teacher_id=5, subject_id=13),
    ]
    with pytest.raises(ValueError):
        set_split_regular(db, class_section_id=9, period=4, parts=parts)

    count = db.execute(
        "SELECT COUNT(*) FROM assignments WHERE class_section_id = 9 AND period = 4"
    ).fetchone()[0]
    assert count == 0


def test_set_split_regular_single_part_raises_no_mutation(db):
    import pytest

    from timetable.operations import SplitPart, set_split_regular

    parts = [SplitPart(days=frozenset({1, 2, 3, 4, 5}), teacher_id=4, subject_id=11)]
    with pytest.raises(ValueError):
        set_split_regular(db, class_section_id=9, period=4, parts=parts)

    count = db.execute(
        "SELECT COUNT(*) FROM assignments WHERE class_section_id = 9 AND period = 4"
    ).fetchone()[0]
    assert count == 0


def test_set_split_regular_converts_unsplit_slot_to_split(db):
    from timetable.operations import SplitPart, set_split_regular

    for day in range(1, 6):
        db.execute(
            "INSERT INTO assignments (teacher_id, class_section_id, day, period, "
            "slot_type, subject_id, group_type) VALUES (6, 9, ?, 4, 'regular', 2, 'single')",
            (day,),
        )
    db.commit()

    parts = [
        SplitPart(days=frozenset({1, 2, 3}), teacher_id=4, subject_id=11),
        SplitPart(days=frozenset({4, 5}), teacher_id=5, subject_id=13),
    ]
    set_split_regular(db, class_section_id=9, period=4, parts=parts)

    rows = db.execute(
        "SELECT day, teacher_id FROM assignments WHERE class_section_id = 9 AND period = 4 ORDER BY day"
    ).fetchall()
    assert rows == [(1, 4), (2, 4), (3, 4), (4, 5), (5, 5)]


def test_set_split_regular_repartitions_existing_split(db):
    from timetable.operations import SplitPart, set_split_regular

    first_parts = [
        SplitPart(days=frozenset({1, 2, 3}), teacher_id=4, subject_id=11),
        SplitPart(days=frozenset({4, 5}), teacher_id=5, subject_id=13),
    ]
    set_split_regular(db, class_section_id=9, period=4, parts=first_parts)

    second_parts = [
        SplitPart(days=frozenset({1, 2}), teacher_id=4, subject_id=11),
        SplitPart(days=frozenset({3, 4, 5}), teacher_id=5, subject_id=13),
    ]
    set_split_regular(db, class_section_id=9, period=4, parts=second_parts)

    rows = db.execute(
        "SELECT day, teacher_id FROM assignments WHERE class_section_id = 9 AND period = 4 ORDER BY day"
    ).fetchall()
    assert rows == [(1, 4), (2, 4), (3, 5), (4, 5), (5, 5)]


def test_set_split_regular_nonexistent_teacher_raises_integrity_error(db):
    import sqlite3

    import pytest

    from timetable.operations import SplitPart, set_split_regular

    parts = [
        SplitPart(days=frozenset({1, 2, 3}), teacher_id=999999, subject_id=11),
        SplitPart(days=frozenset({4, 5}), teacher_id=5, subject_id=13),
    ]
    with pytest.raises(sqlite3.IntegrityError):
        set_split_regular(db, class_section_id=9, period=4, parts=parts)


def test_set_split_regular_master_locked_cell_visibility_not_enforcement(
    golden_timetable_db,
):
    from timetable.operations import SplitPart, set_split_regular
    from timetable.validation import check_class_master_locks

    db = golden_timetable_db
    # class_section_id=1 has a class-master lock at period=1 (teacher_id=1, subject_id=9).
    parts = [
        SplitPart(days=frozenset({1, 2, 3}), teacher_id=4, subject_id=11),
        SplitPart(days=frozenset({4, 5}), teacher_id=5, subject_id=13),
    ]
    set_split_regular(db, class_section_id=1, period=1, parts=parts)

    violations = check_class_master_locks(db)
    assert len(violations) > 0


def test_set_split_regular_renders_via_generate_class_view_matching_my_requirements_example(
    db,
):
    from timetable.operations import SplitPart, set_split_regular
    from timetable.views import generate_class_view

    parts = [
        SplitPart(days=frozenset({1, 2, 3}), teacher_id=4, subject_id=11),
        SplitPart(days=frozenset({4, 5}), teacher_id=5, subject_id=13),
    ]
    set_split_regular(db, class_section_id=9, period=4, parts=parts)

    rows = generate_class_view(db)
    row = next(r for r in rows if r.class_section_id == 9)
    assert row.cells[4] == "P.St/Zulfiqar(1,2,3), TJQ/Haroon(4,5)"
