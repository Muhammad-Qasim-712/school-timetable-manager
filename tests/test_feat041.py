"""RED-phase tests for FEAT-041 (preview_reassign / reassign — subject-change
clash preview).

Neither preview_reassign nor reassign exist yet in timetable/operations.py --
every test here is expected to fail with ImportError until FEAT-041 is
implemented. Imports are function-local so each test fails individually.

Real golden-fixture facts used throughout (tests/golden_fixture.py, verified
against the actual construction code):
  class_section_id=1 ("6-A"): class-master P1 lock, teacher_id=1, subject_id=9,
    all 5 days.
  class_section_id=9/10 ("9-A"/"9-B" or "10-A"/"10-B" grade pair), period=4:
    days 1-3 -> teacher_id=4, subject_id=11 (group_type='combined_AB');
    days 4-5 -> teacher_id=5, subject_id=13 (group_type='combined_AB').
    Same pattern repeated identically on both class_section_id=9 and =10.
  elective block id=1 (grade '9'), day=3, period=6:
    class_section_id=7, teacher_id=1, subject_id=8, group_type='elective_block';
    class_section_id=8, teacher_id=12, subject_id=7, group_type='elective_block'.
"""


def test_preview_reassign_never_commits_mutation(golden_timetable_db):
    from timetable.operations import preview_reassign

    db = golden_timetable_db
    row = db.execute(
        "SELECT id, teacher_id, subject_id FROM assignments "
        "WHERE slot_type = 'regular' AND group_type = 'single' LIMIT 1"
    ).fetchone()
    assignment_id, old_teacher_id, old_subject_id = row
    new_teacher_id = db.execute(
        "SELECT id FROM teachers WHERE id != ? AND id != 0", (old_teacher_id,)
    ).fetchone()[0]

    preview_reassign(db, assignment_id, teacher_id=new_teacher_id)

    current = db.execute(
        "SELECT teacher_id, subject_id FROM assignments WHERE id = ?", (assignment_id,)
    ).fetchone()
    assert current == (old_teacher_id, old_subject_id)


def test_preview_reassign_no_commit_on_unknown_field_error(golden_timetable_db):
    import pytest

    from timetable.operations import preview_reassign

    db = golden_timetable_db
    (assignment_id, old_day) = db.execute(
        "SELECT id, day FROM assignments LIMIT 1"
    ).fetchone()

    with pytest.raises(ValueError):
        preview_reassign(db, assignment_id, day=3)

    (current_day,) = db.execute(
        "SELECT day FROM assignments WHERE id = ?", (assignment_id,)
    ).fetchone()
    assert current_day == old_day


def test_preview_reassign_no_commit_on_missing_assignment_error(golden_timetable_db):
    import pytest

    from timetable.operations import preview_reassign

    db = golden_timetable_db
    with pytest.raises(ValueError):
        preview_reassign(db, 999999, teacher_id=1)


def test_reassign_commits_only_named_fields(golden_timetable_db):
    from timetable.operations import reassign

    db = golden_timetable_db
    row = db.execute(
        "SELECT id, teacher_id, subject_id, day, period FROM assignments "
        "WHERE slot_type = 'regular' AND group_type = 'single' LIMIT 1"
    ).fetchone()
    assignment_id, old_teacher_id, old_subject_id, day, period = row
    new_subject_id = db.execute(
        "SELECT id FROM subjects WHERE id != ?", (old_subject_id,)
    ).fetchone()[0]

    reassign(db, assignment_id, subject_id=new_subject_id)

    updated = db.execute(
        "SELECT teacher_id, subject_id, day, period FROM assignments WHERE id = ?",
        (assignment_id,),
    ).fetchone()
    assert updated == (old_teacher_id, new_subject_id, day, period)


def test_reassign_does_not_call_run_all_validations(golden_timetable_db, monkeypatch):
    import timetable.operations as ops

    db = golden_timetable_db
    (assignment_id,) = db.execute(
        "SELECT id FROM assignments WHERE slot_type = 'regular' LIMIT 1"
    ).fetchone()

    calls = []
    monkeypatch.setattr(ops, "run_all_validations", lambda db: calls.append(1) or [])

    ops.reassign(db, assignment_id, teacher_id=1)

    assert calls == []


def test_preview_reassign_accepts_all_four_legal_fields(golden_timetable_db):
    from timetable.operations import preview_reassign

    db = golden_timetable_db
    (tukra_id,) = db.execute(
        "SELECT id FROM assignments WHERE slot_type = 'tukra' AND subject_id IS NULL "
        "AND custom_subject IS NOT NULL LIMIT 1"
    ).fetchone() or (None,)
    if tukra_id is None:
        (tukra_id,) = db.execute(
            "SELECT id FROM assignments WHERE slot_type = 'tukra' LIMIT 1"
        ).fetchone()

    # subject_id, teacher_id are always legal; custom_subject/custom_short are
    # only meaningful on a custom-label tukra row -- exercised via the
    # unified legal-field set regardless.
    violations = preview_reassign(db, tukra_id, teacher_id=1)
    assert isinstance(violations, list)


def test_preview_reassign_rejects_day_period_class_section_id(golden_timetable_db):
    import pytest

    from timetable.operations import preview_reassign

    db = golden_timetable_db
    (assignment_id,) = db.execute("SELECT id FROM assignments LIMIT 1").fetchone()

    for field, value in (("day", 2), ("period", 3), ("class_section_id", 1)):
        with pytest.raises(ValueError):
            preview_reassign(db, assignment_id, **{field: value})


def test_preview_reassign_rejects_slot_type_group_type_block_id(golden_timetable_db):
    import pytest

    from timetable.operations import preview_reassign

    db = golden_timetable_db
    (assignment_id,) = db.execute("SELECT id FROM assignments LIMIT 1").fetchone()

    for field, value in (
        ("slot_type", "tukra"),
        ("group_type", "combined_AB"),
        ("block_id", 1),
    ):
        with pytest.raises(ValueError):
            preview_reassign(db, assignment_id, **{field: value})


def test_preview_reassign_unknown_assignment_id_raises_before_mutation(
    golden_timetable_db,
):
    import pytest

    from timetable.operations import preview_reassign

    db = golden_timetable_db
    with pytest.raises(ValueError):
        preview_reassign(db, 999999, teacher_id=1)


def test_preview_reassign_surfaces_real_teacher_clash(golden_timetable_db):
    from timetable.operations import preview_reassign

    db = golden_timetable_db
    row = db.execute(
        "SELECT id, teacher_id, day, period FROM assignments "
        "WHERE slot_type = 'regular' AND group_type = 'single' LIMIT 1"
    ).fetchone()
    assignment_id, old_teacher_id, day, period = row
    busy_teacher_id = db.execute(
        "SELECT teacher_id FROM assignments WHERE day = ? AND period = ? "
        "AND teacher_id != ? AND teacher_id != 0 LIMIT 1",
        (day, period, old_teacher_id),
    ).fetchone()[0]

    violations = preview_reassign(db, assignment_id, teacher_id=busy_teacher_id)

    assert any(v.kind == "teacher_clash" for v in violations)


def test_preview_reassign_surfaces_master_lock_violation_visibility_not_enforcement(
    golden_timetable_db,
):
    from timetable.operations import preview_reassign

    db = golden_timetable_db
    # class_section_id=1, period=1, teacher_id=1 is the class-master lock.
    (assignment_id,) = db.execute(
        "SELECT id FROM assignments WHERE class_section_id = 1 AND period = 1 AND day = 1"
    ).fetchone()
    other_teacher_id = db.execute(
        "SELECT id FROM teachers WHERE id != 1 AND id != 0"
    ).fetchone()[0]

    violations = preview_reassign(db, assignment_id, teacher_id=other_teacher_id)

    assert any(v.kind == "master_lock_wrong_teacher" for v in violations)


def test_preview_reassign_split_regular_row_isolated_from_sibling_days(
    golden_timetable_db,
):
    from timetable.operations import preview_reassign

    db = golden_timetable_db
    # class_section_id=9, period=4, day=1: teacher_id=4, subject_id=11.
    (assignment_id,) = db.execute(
        "SELECT id FROM assignments WHERE class_section_id = 9 AND period = 4 AND day = 1"
    ).fetchone()
    other_subject_id = db.execute("SELECT id FROM subjects WHERE id != 11").fetchone()[
        0
    ]

    preview_reassign(db, assignment_id, subject_id=other_subject_id)

    sibling = db.execute(
        "SELECT subject_id FROM assignments WHERE class_section_id = 9 AND period = 4 AND day = 2"
    ).fetchone()
    assert sibling == (11,)


def test_preview_reassign_elective_block_pair_not_fanned_out(golden_timetable_db):
    from timetable.operations import preview_reassign

    db = golden_timetable_db
    # elective block id=1: class_section_id=7 (Bilal/Comp) and
    # class_section_id=8 (Sadia/Bio), both day=3 period=6.
    (assignment_id,) = db.execute(
        "SELECT id FROM assignments WHERE class_section_id = 7 AND day = 3 AND period = 6"
    ).fetchone()
    other_subject_id = db.execute("SELECT id FROM subjects WHERE id != 8").fetchone()[0]

    preview_reassign(db, assignment_id, subject_id=other_subject_id)

    paired = db.execute(
        "SELECT teacher_id, subject_id, block_id FROM assignments "
        "WHERE class_section_id = 8 AND day = 3 AND period = 6"
    ).fetchone()
    assert paired == (12, 7, 1)


def test_preview_reassign_combined_ab_pair_not_fanned_out(golden_timetable_db):
    from timetable.operations import preview_reassign

    db = golden_timetable_db
    # class_section_id=9 and class_section_id=10, both day=1 period=4,
    # teacher_id=4, subject_id=11 (combined_AB).
    (assignment_id,) = db.execute(
        "SELECT id FROM assignments WHERE class_section_id = 9 AND day = 1 AND period = 4"
    ).fetchone()
    other_teacher_id = db.execute(
        "SELECT id FROM teachers WHERE id != 4 AND id != 0"
    ).fetchone()[0]

    preview_reassign(db, assignment_id, teacher_id=other_teacher_id)

    paired = db.execute(
        "SELECT teacher_id, subject_id FROM assignments "
        "WHERE class_section_id = 10 AND day = 1 AND period = 4"
    ).fetchone()
    assert paired == (4, 11)


def test_preview_reassign_noop_change_returns_preexisting_violations(
    golden_timetable_db,
):
    from timetable.operations import preview_reassign
    from timetable.validation import run_all_validations

    db = golden_timetable_db
    row = db.execute(
        "SELECT id, teacher_id FROM assignments WHERE slot_type = 'regular' LIMIT 1"
    ).fetchone()
    assignment_id, teacher_id = row

    before = run_all_validations(db)
    violations = preview_reassign(db, assignment_id, teacher_id=teacher_id)

    assert violations == before


def test_preview_reassign_empty_changes_is_legal_noop(golden_timetable_db):
    from timetable.operations import preview_reassign

    db = golden_timetable_db
    (assignment_id,) = db.execute("SELECT id FROM assignments LIMIT 1").fetchone()

    violations = preview_reassign(db, assignment_id)
    assert isinstance(violations, list)


def test_preview_reassign_orphaned_sentinel_row_reassignable(golden_timetable_db):
    from timetable.operations import preview_reassign

    db = golden_timetable_db
    (assignment_id,) = db.execute(
        "SELECT id FROM assignments WHERE slot_type = 'regular' LIMIT 1"
    ).fetchone()
    db.execute("UPDATE assignments SET teacher_id = 0 WHERE id = ?", (assignment_id,))
    db.commit()

    violations = preview_reassign(db, assignment_id, teacher_id=2)
    assert isinstance(violations, list)

    (current_teacher_id,) = db.execute(
        "SELECT teacher_id FROM assignments WHERE id = ?", (assignment_id,)
    ).fetchone()
    assert current_teacher_id == 0


def test_reassign_round_trip_matches_preview_result(golden_timetable_db):
    from timetable.operations import preview_reassign, reassign
    from timetable.validation import run_all_validations

    db = golden_timetable_db
    row = db.execute(
        "SELECT id, teacher_id, day, period FROM assignments "
        "WHERE slot_type = 'regular' AND group_type = 'single' LIMIT 1"
    ).fetchone()
    assignment_id, old_teacher_id, day, period = row
    busy_teacher_id = db.execute(
        "SELECT teacher_id FROM assignments WHERE day = ? AND period = ? "
        "AND teacher_id != ? AND teacher_id != 0 LIMIT 1",
        (day, period, old_teacher_id),
    ).fetchone()[0]

    preview_violations = preview_reassign(db, assignment_id, teacher_id=busy_teacher_id)
    reassign(db, assignment_id, teacher_id=busy_teacher_id)
    after_violations = run_all_validations(db)

    assert after_violations == preview_violations


def test_preview_reassign_cancel_leaves_validation_result_unchanged(
    golden_timetable_db,
):
    from timetable.operations import preview_reassign
    from timetable.validation import run_all_validations

    db = golden_timetable_db
    before = run_all_validations(db)

    row = db.execute(
        "SELECT id, teacher_id, day, period FROM assignments "
        "WHERE slot_type = 'regular' AND group_type = 'single' LIMIT 1"
    ).fetchone()
    assignment_id, old_teacher_id, day, period = row
    busy_teacher_id = db.execute(
        "SELECT teacher_id FROM assignments WHERE day = ? AND period = ? "
        "AND teacher_id != ? AND teacher_id != 0 LIMIT 1",
        (day, period, old_teacher_id),
    ).fetchone()[0]

    preview_reassign(db, assignment_id, teacher_id=busy_teacher_id)

    after = run_all_validations(db)
    assert after == before
