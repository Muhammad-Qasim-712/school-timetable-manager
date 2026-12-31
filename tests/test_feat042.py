"""RED-phase tests for FEAT-042 (tukra operations: fill_tukra, rename_tukra,
clear_tukra, list_open_tukry).

None of these exist yet in timetable/operations.py -- every test here is
expected to fail with ImportError until FEAT-042 is implemented. Imports are
function-local so each test fails individually.

class_section_id=11 is a real seed grade-4/5 section: capacity=6, extras=1
(tests/golden_fixture.py's own _SECTION_CAPACITY table) -- period 7 is its
one tukra period, guaranteed open on a fresh, unfilled `db` fixture.
class_section_id=1 is capacity=7, extras=0 (no tukra periods at all).
"""


def test_fill_tukra_reteach_inserts_correct_row(db):
    from timetable.operations import fill_tukra

    (subject_id,) = db.execute("SELECT id FROM subjects LIMIT 1").fetchone()

    fill_tukra(
        db, class_section_id=11, day=1, period=7, teacher_id=1, subject_id=subject_id
    )

    row = db.execute(
        "SELECT teacher_id, slot_type, subject_id, custom_subject, custom_short, group_type "
        "FROM assignments WHERE class_section_id = 11 AND day = 1 AND period = 7"
    ).fetchone()
    assert row == (1, "tukra", subject_id, None, None, "single")


def test_fill_tukra_custom_label_auto_suggests_short_from_dict(db):
    from timetable.operations import fill_tukra

    fill_tukra(
        db, class_section_id=11, day=1, period=7, teacher_id=1, label="Writing Skill"
    )

    row = db.execute(
        "SELECT subject_id, custom_subject, custom_short FROM assignments "
        "WHERE class_section_id = 11 AND day = 1 AND period = 7"
    ).fetchone()
    assert row == (None, "Writing Skill", "W.Skill")


def test_fill_tukra_custom_label_fallback_truncates_to_twelve_chars(db):
    from timetable.operations import fill_tukra

    fill_tukra(
        db,
        class_section_id=11,
        day=1,
        period=7,
        teacher_id=1,
        label="A Very Long Custom Label",
    )

    (custom_short,) = db.execute(
        "SELECT custom_short FROM assignments WHERE class_section_id = 11 AND day = 1 AND period = 7"
    ).fetchone()
    assert custom_short == "A Very Long "
    assert len(custom_short) == 12


def test_fill_tukra_both_subject_and_label_raises(db):
    import pytest

    from timetable.operations import fill_tukra

    (subject_id,) = db.execute("SELECT id FROM subjects LIMIT 1").fetchone()
    with pytest.raises(ValueError):
        fill_tukra(
            db,
            class_section_id=11,
            day=1,
            period=7,
            teacher_id=1,
            subject_id=subject_id,
            label="Writing Skill",
        )
    row = db.execute(
        "SELECT id FROM assignments WHERE class_section_id = 11 AND day = 1 AND period = 7"
    ).fetchone()
    assert row is None


def test_fill_tukra_neither_subject_nor_label_raises(db):
    import pytest

    from timetable.operations import fill_tukra

    with pytest.raises(ValueError):
        fill_tukra(db, class_section_id=11, day=1, period=7, teacher_id=1)


def test_fill_tukra_occupied_cell_raises_no_mutation(golden_timetable_db):
    import pytest

    from timetable.operations import fill_tukra

    db = golden_timetable_db
    (subject_id,) = db.execute("SELECT id FROM subjects LIMIT 1").fetchone()
    before = db.execute(
        "SELECT teacher_id, subject_id FROM assignments "
        "WHERE class_section_id = 11 AND day = 1 AND period = 7"
    ).fetchone()

    with pytest.raises(ValueError):
        fill_tukra(
            db,
            class_section_id=11,
            day=1,
            period=7,
            teacher_id=1,
            subject_id=subject_id,
        )

    after = db.execute(
        "SELECT teacher_id, subject_id FROM assignments "
        "WHERE class_section_id = 11 AND day = 1 AND period = 7"
    ).fetchone()
    assert after == before


def test_fill_tukra_day_split_renders_via_compress_days(db):
    from timetable.operations import fill_tukra
    from timetable.views import generate_class_view

    (urdu_id,) = db.execute(
        "SELECT id FROM subjects WHERE canonical_name = 'Urdu'"
    ).fetchone()
    (pt_id,) = db.execute(
        "SELECT id FROM subjects WHERE canonical_name = 'PT (Physical Training)'"
    ).fetchone()

    for day in (1, 2):
        fill_tukra(
            db, class_section_id=11, day=day, period=7, teacher_id=1, subject_id=urdu_id
        )
    for day in (3, 4, 5):
        fill_tukra(
            db, class_section_id=11, day=day, period=7, teacher_id=1, subject_id=pt_id
        )

    rows = generate_class_view(db)
    row = next(r for r in rows if r.class_section_id == 11)
    assert row.cells[7] == "Urdu/Bilal(1,2), PT/Bilal(3,4,5)"


def test_rename_tukra_label_change_resuggests_short(db):
    from timetable.operations import fill_tukra, rename_tukra

    fill_tukra(
        db, class_section_id=11, day=1, period=7, teacher_id=1, label="Writing Skill"
    )
    (assignment_id,) = db.execute(
        "SELECT id FROM assignments WHERE class_section_id = 11 AND day = 1 AND period = 7"
    ).fetchone()

    rename_tukra(db, assignment_id, label="Maths Tables")

    row = db.execute(
        "SELECT custom_subject, custom_short FROM assignments WHERE id = ?",
        (assignment_id,),
    ).fetchone()
    assert row == ("Maths Tables", "Tables")


def test_rename_tukra_explicit_short_overrides_suggestion(db):
    from timetable.operations import fill_tukra, rename_tukra

    fill_tukra(db, class_section_id=11, day=1, period=7, teacher_id=1, label="X")
    (assignment_id,) = db.execute(
        "SELECT id FROM assignments WHERE class_section_id = 11 AND day = 1 AND period = 7"
    ).fetchone()

    rename_tukra(db, assignment_id, label="Writing Skill", short="WS")

    (custom_short,) = db.execute(
        "SELECT custom_short FROM assignments WHERE id = ?", (assignment_id,)
    ).fetchone()
    assert custom_short == "WS"


def test_rename_tukra_short_only_leaves_label_unchanged(db):
    from timetable.operations import fill_tukra, rename_tukra

    fill_tukra(
        db, class_section_id=11, day=1, period=7, teacher_id=1, label="Writing Skill"
    )
    (assignment_id,) = db.execute(
        "SELECT id FROM assignments WHERE class_section_id = 11 AND day = 1 AND period = 7"
    ).fetchone()

    rename_tukra(db, assignment_id, short="XYZ")

    row = db.execute(
        "SELECT custom_subject, custom_short FROM assignments WHERE id = ?",
        (assignment_id,),
    ).fetchone()
    assert row == ("Writing Skill", "XYZ")


def test_rename_tukra_on_regular_slot_raises(golden_timetable_db):
    import pytest

    from timetable.operations import rename_tukra

    db = golden_timetable_db
    (assignment_id,) = db.execute(
        "SELECT id FROM assignments WHERE slot_type = 'regular' LIMIT 1"
    ).fetchone()

    with pytest.raises(ValueError):
        rename_tukra(db, assignment_id, label="Anything")


def test_rename_tukra_on_reteach_tukra_raises(db):
    import pytest

    from timetable.operations import fill_tukra, rename_tukra

    (subject_id,) = db.execute("SELECT id FROM subjects LIMIT 1").fetchone()
    fill_tukra(
        db, class_section_id=11, day=1, period=7, teacher_id=1, subject_id=subject_id
    )
    (assignment_id,) = db.execute(
        "SELECT id FROM assignments WHERE class_section_id = 11 AND day = 1 AND period = 7"
    ).fetchone()

    with pytest.raises(ValueError):
        rename_tukra(db, assignment_id, label="Anything")


def test_rename_tukra_empty_args_is_noop(db):
    from timetable.operations import fill_tukra, rename_tukra

    fill_tukra(
        db, class_section_id=11, day=1, period=7, teacher_id=1, label="Writing Skill"
    )
    (assignment_id,) = db.execute(
        "SELECT id FROM assignments WHERE class_section_id = 11 AND day = 1 AND period = 7"
    ).fetchone()

    rename_tukra(db, assignment_id)

    row = db.execute(
        "SELECT custom_subject, custom_short FROM assignments WHERE id = ?",
        (assignment_id,),
    ).fetchone()
    assert row == ("Writing Skill", "W.Skill")


def test_clear_tukra_deletes_row(db):
    from timetable.operations import clear_tukra, fill_tukra

    fill_tukra(
        db, class_section_id=11, day=1, period=7, teacher_id=1, label="Writing Skill"
    )
    (assignment_id,) = db.execute(
        "SELECT id FROM assignments WHERE class_section_id = 11 AND day = 1 AND period = 7"
    ).fetchone()

    clear_tukra(db, assignment_id)

    row = db.execute(
        "SELECT id FROM assignments WHERE id = ?", (assignment_id,)
    ).fetchone()
    assert row is None


def test_clear_tukra_on_regular_slot_raises(golden_timetable_db):
    import pytest

    from timetable.operations import clear_tukra

    db = golden_timetable_db
    (assignment_id,) = db.execute(
        "SELECT id FROM assignments WHERE slot_type = 'regular' LIMIT 1"
    ).fetchone()

    with pytest.raises(ValueError):
        clear_tukra(db, assignment_id)

    row = db.execute(
        "SELECT id FROM assignments WHERE id = ?", (assignment_id,)
    ).fetchone()
    assert row is not None


def test_clear_tukra_nonexistent_id_raises(db):
    import pytest

    from timetable.operations import clear_tukra

    with pytest.raises(ValueError):
        clear_tukra(db, 999999)


def test_list_open_tukry_reports_open_cell_when_capacity_met(golden_timetable_db):
    from timetable.operations import list_open_tukry

    db = golden_timetable_db
    db.execute(
        "DELETE FROM assignments WHERE class_section_id = 11 AND day = 1 AND period = 7"
    )
    db.commit()

    open_slots = list_open_tukry(db)

    assert any(
        s.class_section_id == 11 and s.day == 1 and s.period == 7 for s in open_slots
    )


def test_list_open_tukry_omits_cell_when_capacity_not_yet_met(db):
    from timetable.operations import list_open_tukry

    open_slots = list_open_tukry(db)

    assert open_slots == []


def test_list_open_tukry_excludes_zero_extras_sections(db):
    from timetable.operations import list_open_tukry

    (subject_id,) = db.execute("SELECT id FROM subjects LIMIT 1").fetchone()
    for period in range(1, 8):
        db.execute(
            "INSERT INTO assignments (teacher_id, class_section_id, day, period, "
            "slot_type, subject_id, group_type) VALUES (1, 1, 1, ?, 'regular', ?, 'single')",
            (period, subject_id),
        )
    db.commit()

    open_slots = list_open_tukry(db)

    assert not any(s.class_section_id == 1 for s in open_slots)


def test_list_open_tukry_empty_on_full_golden_fixture(golden_timetable_db):
    from timetable.operations import list_open_tukry

    assert list_open_tukry(golden_timetable_db) == []


def test_unfilled_tukra_is_conservation_hole_not_vacancy(golden_timetable_db):
    from timetable.validation import check_conservation, check_vacancies

    db = golden_timetable_db
    db.execute(
        "DELETE FROM assignments WHERE class_section_id = 11 AND day = 1 AND period = 7"
    )
    db.commit()

    conservation_violations = check_conservation(db)
    vacancy_violations = check_vacancies(db)

    assert any(
        v.kind == "unassigned_cell" and v.day == 1 and v.period == 7
        for v in conservation_violations
    )
    assert not any(
        v.kind == "vacancy" and v.day == 1 and v.refs == [11]
        for v in vacancy_violations
    )
