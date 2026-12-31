"""RED-phase tests for FEAT-045 (teacher lifecycle: add_teacher,
remove_teacher, reactivate_teacher, preview_reassign_all, reassign_all,
list_open_slots).

None of these exist yet in timetable/operations.py -- every test here is
expected to fail with ImportError until FEAT-045 is implemented. Imports are
function-local so each test fails individually.

Real golden-fixture facts: teacher_id=1 is class-master of class_section_id=1
("6-A") and the Computer-side participant of both elective blocks;
teacher_id=12 is the Biology-side participant of elective block id=1
(class_section_id=8, "9-B"); teacher_id=8 has no special structural role
(plain regular/tukra rows only). class_section_id=7 is "9-A", capacity=7,
extras=0. class_section_id=11 is "4-A", capacity=6, extras=1 (one tukra
period, day/period as filled by the golden fixture).
"""


def test_add_teacher_inserts_active_no_left_date(db):
    from timetable.operations import add_teacher

    new_id = add_teacher(db, "Test Teacher", "TT", "TGT", 20)

    row = db.execute(
        "SELECT full_name, short_name, designation, target_periods, active, left_date "
        "FROM teachers WHERE id = ?",
        (new_id,),
    ).fetchone()
    assert row == ("Test Teacher", "TT", "TGT", 20, 1, None)


def test_add_teacher_visible_to_check_period_counts(db):
    from timetable.operations import add_teacher
    from timetable.validation import check_period_counts

    new_id = add_teacher(db, "Test Teacher", "TT", "TGT", 20)

    violations = check_period_counts(db)
    assert any(
        v.kind == "count_under_target" and v.refs == [new_id] for v in violations
    )


def test_remove_teacher_orphans_all_rows_preserving_fields(golden_timetable_db):
    from timetable.operations import remove_teacher

    db = golden_timetable_db
    before = db.execute(
        "SELECT id, class_section_id, day, period, subject_id, slot_type "
        "FROM assignments WHERE teacher_id = 8"
    ).fetchall()
    assert before  # teacher_id=8 must actually have rows for this test to mean anything

    remove_teacher(db, 8, keep_record=True)

    after = db.execute(
        "SELECT id, class_section_id, day, period, subject_id, slot_type "
        "FROM assignments WHERE id IN ({})".format(",".join(str(r[0]) for r in before))
    ).fetchall()
    assert sorted(after) == sorted(before)
    orphaned_count = db.execute(
        "SELECT COUNT(*) FROM assignments WHERE teacher_id = 0 AND id IN ({})".format(
            ",".join(str(r[0]) for r in before)
        )
    ).fetchone()[0]
    assert orphaned_count == len(before)


def test_remove_teacher_deletes_class_master_row_returns_affected_sections(
    golden_timetable_db,
):
    from timetable.operations import remove_teacher

    db = golden_timetable_db
    result = remove_teacher(db, 1, keep_record=True)

    assert result.needs_new_master_for == [1]
    # Checked by class_section_id, not teacher_id -- an implementation that
    # orphaned the row to the sentinel (UPDATE teacher_id=0) instead of
    # deleting it would also show zero rows WHERE teacher_id=1, so that
    # would not actually distinguish "deleted" from "orphaned."
    remaining = db.execute(
        "SELECT COUNT(*) FROM class_masters WHERE class_section_id = 1"
    ).fetchone()[0]
    assert remaining == 0


def test_remove_teacher_orphans_elective_block_columns(golden_timetable_db):
    from timetable.operations import remove_teacher

    db = golden_timetable_db
    remove_teacher(db, 1, keep_record=True)

    rows = db.execute(
        "SELECT computer_teacher_id FROM elective_blocks WHERE id IN (1, 2)"
    ).fetchall()
    assert all(r[0] == 0 for r in rows)


def test_remove_teacher_keep_record_sets_inactive_with_left_date(golden_timetable_db):
    from timetable.operations import remove_teacher

    db = golden_timetable_db
    remove_teacher(db, 8, keep_record=True)

    active, left_date = db.execute(
        "SELECT active, left_date FROM teachers WHERE id = 8"
    ).fetchone()
    assert active == 0
    assert left_date is not None


def test_remove_teacher_full_delete_succeeds_for_former_master(golden_timetable_db):
    from timetable.operations import remove_teacher

    db = golden_timetable_db
    remove_teacher(db, 1, keep_record=False)

    row = db.execute("SELECT id FROM teachers WHERE id = 1").fetchone()
    assert row is None


def test_remove_teacher_full_delete_succeeds_for_elective_participant(
    golden_timetable_db,
):
    from timetable.operations import remove_teacher

    db = golden_timetable_db
    remove_teacher(db, 12, keep_record=False)

    row = db.execute("SELECT id FROM teachers WHERE id = 12").fetchone()
    assert row is None


def test_remove_teacher_no_master_lock_violation_after_removal_but_open_slot_violation_present(
    golden_timetable_db,
):
    from timetable.operations import remove_teacher
    from timetable.validation import check_class_master_locks, check_vacancies

    db = golden_timetable_db
    remove_teacher(db, 1, keep_record=True)

    master_violations = [
        v for v in check_class_master_locks(db) if v.refs and 1 in v.refs
    ]
    assert master_violations == []

    open_slot_violations = check_vacancies(db)
    assert any(v.kind == "open_slot" for v in open_slot_violations)


def test_remove_teacher_sentinel_or_nonexistent_raises(golden_timetable_db):
    import pytest

    from timetable.operations import remove_teacher

    db = golden_timetable_db
    with pytest.raises(ValueError):
        remove_teacher(db, 0, keep_record=True)
    with pytest.raises(ValueError):
        remove_teacher(db, 999999, keep_record=True)


def test_reactivate_teacher_sets_active_clears_left_date(golden_timetable_db):
    from timetable.operations import reactivate_teacher, remove_teacher

    db = golden_timetable_db
    remove_teacher(db, 8, keep_record=True)

    reactivate_teacher(db, 8)

    active, left_date = db.execute(
        "SELECT active, left_date FROM teachers WHERE id = 8"
    ).fetchone()
    assert active == 1
    assert left_date is None


def test_reactivate_teacher_already_active_raises(golden_timetable_db):
    import pytest

    from timetable.operations import reactivate_teacher

    db = golden_timetable_db
    with pytest.raises(ValueError):
        reactivate_teacher(db, 8)


def test_preview_reassign_all_never_commits(golden_timetable_db):
    from timetable.operations import preview_reassign_all

    db = golden_timetable_db
    before = db.execute(
        "SELECT id, teacher_id FROM assignments WHERE teacher_id = 8"
    ).fetchall()

    preview_reassign_all(db, from_teacher_id=8, to_teacher_id=9)

    after = db.execute(
        "SELECT id, teacher_id FROM assignments WHERE teacher_id = 8"
    ).fetchall()
    assert after == before


def test_reassign_all_moves_only_named_teachers_rows(golden_timetable_db):
    from timetable.operations import reassign_all

    db = golden_timetable_db
    before_ids = {
        r[0]
        for r in db.execute(
            "SELECT id FROM assignments WHERE teacher_id = 8"
        ).fetchall()
    }
    other_teacher_rows_before = db.execute(
        "SELECT COUNT(*) FROM assignments WHERE teacher_id = 9"
    ).fetchone()[0]

    reassign_all(db, from_teacher_id=8, to_teacher_id=9)

    remaining_for_8 = db.execute(
        "SELECT COUNT(*) FROM assignments WHERE teacher_id = 8"
    ).fetchone()[0]
    assert remaining_for_8 == 0
    now_for_9 = {
        r[0]
        for r in db.execute(
            "SELECT id FROM assignments WHERE teacher_id = 9"
        ).fetchall()
    }
    assert before_ids <= now_for_9
    assert len(now_for_9) == other_teacher_rows_before + len(before_ids)


def test_preview_reassign_all_surfaces_receiver_clash(golden_timetable_db):
    from timetable.operations import preview_reassign_all

    db = golden_timetable_db
    # teacher_id=8's rows and teacher_id=9's rows almost certainly collide
    # on at least one (day, period) slot in a fully-filled 630-cell fixture.
    violations = preview_reassign_all(db, from_teacher_id=8, to_teacher_id=9)

    assert any(v.kind == "teacher_clash" for v in violations)


def test_reassign_all_same_from_and_to_raises(golden_timetable_db):
    import pytest

    from timetable.operations import reassign_all

    db = golden_timetable_db
    with pytest.raises(ValueError):
        reassign_all(db, from_teacher_id=8, to_teacher_id=8)


def test_reassign_all_from_sentinel_bulk_fills_open_slots(golden_timetable_db):
    from timetable.operations import reassign_all

    db = golden_timetable_db
    db.execute("UPDATE assignments SET teacher_id = 0 WHERE teacher_id = 8")
    db.commit()
    orphan_count = db.execute(
        "SELECT COUNT(*) FROM assignments WHERE teacher_id = 0"
    ).fetchone()[0]

    reassign_all(db, from_teacher_id=0, to_teacher_id=9)

    remaining_orphans = db.execute(
        "SELECT COUNT(*) FROM assignments WHERE teacher_id = 0"
    ).fetchone()[0]
    assert remaining_orphans == 0
    assert orphan_count > 0


def test_list_open_slots_unions_three_sources_no_double_count(golden_timetable_db):
    from timetable.operations import list_open_slots

    db = golden_timetable_db
    db.execute(
        "UPDATE assignments SET teacher_id = 0 WHERE class_section_id = 3 AND day = 1 AND period = 1"
    )
    db.execute(
        "DELETE FROM assignments WHERE class_section_id = 4 AND day = 1 AND period = 1"
    )
    db.execute(
        "DELETE FROM assignments WHERE class_section_id = 11 AND day = 1 AND period = 7"
    )
    db.commit()

    slots = list_open_slots(db)

    assert any(
        s.class_section_id == 3
        and s.day == 1
        and s.period == 1
        and s.source == "orphan"
        for s in slots
    )
    assert any(
        s.class_section_id == 4
        and s.day == 1
        and s.period == 1
        and s.source == "regular_gap"
        for s in slots
    )
    assert any(
        s.class_section_id == 11
        and s.day == 1
        and s.period == 7
        and s.source == "tukra_gap"
        for s in slots
    )
    assert len(slots) == 3


def test_list_open_slots_regular_gap_vs_tukra_gap_mutually_exclusive(
    golden_timetable_db,
):
    from timetable.operations import list_open_slots

    db = golden_timetable_db
    db.execute(
        "DELETE FROM assignments WHERE class_section_id = 11 AND day = 1 AND period = 7"
    )
    db.commit()

    slots = list_open_slots(db)
    matching = [
        s for s in slots if s.class_section_id == 11 and s.day == 1 and s.period == 7
    ]
    assert len(matching) == 1
    assert matching[0].source == "tukra_gap"


def test_list_open_slots_source_field_correct_per_category(golden_timetable_db):
    from timetable.operations import list_open_slots

    db = golden_timetable_db
    db.execute(
        "UPDATE assignments SET teacher_id = 0 WHERE class_section_id = 3 AND day = 1 AND period = 1"
    )
    db.commit()

    slots = list_open_slots(db)
    orphan_slot = next(
        s for s in slots if s.class_section_id == 3 and s.day == 1 and s.period == 1
    )
    assert orphan_slot.source == "orphan"
    assert orphan_slot.assignment_id is not None
    assert orphan_slot.subject_label is not None


def test_list_open_slots_search_class_and_day_hyphen_normalization(golden_timetable_db):
    from timetable.operations import list_open_slots

    db = golden_timetable_db
    # class_section_id=7 is "9-A".
    db.execute(
        "DELETE FROM assignments WHERE class_section_id = 7 AND day = 1 AND period = 1"
    )
    db.commit()

    slots = list_open_slots(db, search="9A Mon")

    assert any(s.class_section_id == 7 and s.day == 1 for s in slots)
    assert all(s.class_section_id == 7 for s in slots)


def test_list_open_slots_search_subject_label(golden_timetable_db):
    from timetable.operations import list_open_slots

    db = golden_timetable_db
    db.execute(
        "UPDATE assignments SET teacher_id = 0 WHERE class_section_id = 3 AND day = 1 AND period = 1"
    )
    db.commit()
    (label,) = db.execute(
        "SELECT s.short_form FROM assignments a JOIN subjects s ON s.id = a.subject_id "
        "WHERE a.class_section_id = 3 AND a.day = 1 AND a.period = 1"
    ).fetchone()

    slots = list_open_slots(db, search=label)

    assert any(s.class_section_id == 3 and s.day == 1 and s.period == 1 for s in slots)


def test_list_open_slots_search_period_number_filler_word_ignored(golden_timetable_db):
    from timetable.operations import list_open_slots

    db = golden_timetable_db
    db.execute(
        "DELETE FROM assignments WHERE class_section_id = 4 AND day = 1 AND period = 3"
    )
    db.commit()

    slots = list_open_slots(db, search="period 3")

    assert all(s.period == 3 for s in slots)
    assert any(s.class_section_id == 4 and s.period == 3 for s in slots)


def test_list_open_slots_empty_on_full_golden_fixture(golden_timetable_db):
    from timetable.operations import list_open_slots

    assert list_open_slots(golden_timetable_db) == []
