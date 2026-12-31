"""RED-phase tests for FEAT-053 (assign_open_slot -- the one piece of logic
this spec introduces, a thin dispatch over reassign/place_assignment/
fill_tukra; the picker screen itself, per CLAUDE.md §6, is exercised
manually, not via pytest).

assign_open_slot does not exist yet in timetable/operations.py -- every
test here is expected to fail with ImportError until FEAT-053 is
implemented. Imports are function-local so each test fails individually.
"""


def test_assign_open_slot_orphan_reassigns_teacher(golden_timetable_db):
    from timetable.operations import assign_open_slot, list_open_slots

    db = golden_timetable_db
    db.execute(
        "UPDATE assignments SET teacher_id = 0 WHERE class_section_id = 3 AND day = 1 AND period = 1"
    )
    db.commit()
    (slot,) = [s for s in list_open_slots(db) if s.source == "orphan"]

    assign_open_slot(db, slot, teacher_id=9)

    (current_teacher_id,) = db.execute(
        "SELECT teacher_id FROM assignments WHERE id = ?", (slot.assignment_id,)
    ).fetchone()
    assert current_teacher_id == 9


def test_assign_open_slot_orphan_with_subject_change(golden_timetable_db):
    from timetable.operations import assign_open_slot, list_open_slots

    db = golden_timetable_db
    db.execute(
        "UPDATE assignments SET teacher_id = 0 WHERE class_section_id = 3 AND day = 1 AND period = 1"
    )
    db.commit()
    (slot,) = [s for s in list_open_slots(db) if s.source == "orphan"]
    (new_subject_id,) = db.execute("SELECT id FROM subjects LIMIT 1").fetchone()

    assign_open_slot(db, slot, teacher_id=9, subject_id=new_subject_id)

    row = db.execute(
        "SELECT teacher_id, subject_id FROM assignments WHERE id = ?",
        (slot.assignment_id,),
    ).fetchone()
    assert row == (9, new_subject_id)


def test_assign_open_slot_regular_gap_places_assignment(golden_timetable_db):
    from timetable.operations import assign_open_slot, list_open_slots

    db = golden_timetable_db
    db.execute(
        "DELETE FROM assignments WHERE class_section_id = 4 AND day = 1 AND period = 1"
    )
    db.commit()
    (slot,) = [
        s
        for s in list_open_slots(db)
        if s.source == "regular_gap"
        and s.class_section_id == 4
        and s.day == 1
        and s.period == 1
    ]
    (subject_id,) = db.execute("SELECT id FROM subjects LIMIT 1").fetchone()

    assign_open_slot(db, slot, teacher_id=9, subject_id=subject_id)

    row = db.execute(
        "SELECT teacher_id, subject_id, slot_type FROM assignments "
        "WHERE class_section_id = 4 AND day = 1 AND period = 1"
    ).fetchone()
    assert row == (9, subject_id, "regular")


def test_assign_open_slot_regular_gap_missing_subject_raises(golden_timetable_db):
    import pytest

    from timetable.operations import assign_open_slot, list_open_slots

    db = golden_timetable_db
    db.execute(
        "DELETE FROM assignments WHERE class_section_id = 4 AND day = 1 AND period = 1"
    )
    db.commit()
    (slot,) = [
        s
        for s in list_open_slots(db)
        if s.source == "regular_gap"
        and s.class_section_id == 4
        and s.day == 1
        and s.period == 1
    ]

    with pytest.raises(ValueError):
        assign_open_slot(db, slot, teacher_id=9)


def test_assign_open_slot_tukra_gap_fills_tukra(golden_timetable_db):
    from timetable.operations import assign_open_slot, list_open_slots

    db = golden_timetable_db
    db.execute(
        "DELETE FROM assignments WHERE class_section_id = 11 AND day = 1 AND period = 7"
    )
    db.commit()
    (slot,) = [s for s in list_open_slots(db) if s.source == "tukra_gap"]
    (subject_id,) = db.execute("SELECT id FROM subjects LIMIT 1").fetchone()

    assign_open_slot(db, slot, teacher_id=9, subject_id=subject_id)

    row = db.execute(
        "SELECT teacher_id, subject_id, slot_type FROM assignments "
        "WHERE class_section_id = ? AND day = ? AND period = ?",
        (slot.class_section_id, slot.day, slot.period),
    ).fetchone()
    assert row == (9, subject_id, "tukra")


def test_assign_open_slot_tukra_gap_missing_subject_raises(golden_timetable_db):
    import pytest

    from timetable.operations import assign_open_slot, list_open_slots

    db = golden_timetable_db
    db.execute(
        "DELETE FROM assignments WHERE class_section_id = 11 AND day = 1 AND period = 7"
    )
    db.commit()
    (slot,) = [s for s in list_open_slots(db) if s.source == "tukra_gap"]

    with pytest.raises(ValueError):
        assign_open_slot(db, slot, teacher_id=9)
