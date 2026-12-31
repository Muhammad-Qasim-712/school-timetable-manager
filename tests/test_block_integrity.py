"""Tests for FEAT-015 (check_block_integrity) — docs/specs/FEAT-015.md.

Red phase: check_block_integrity does not exist in timetable.validation
yet, so importing it below must fail (ImportError), causing every test in
this file to error at collection rather than pass or skip.

Self-contained: does not import fixture helpers from other test files.
"""

from timetable.db import init_db
from timetable.models import (
    VIOLATION_BLOCK_INTEGRITY,
    VIOLATION_DOUBLE_BOOKED_CELL,
    VIOLATION_TEACHER_CLASH,
    VIOLATION_UNASSIGNED_CELL,
)
from timetable.validation import (
    check_block_integrity,
    check_conservation,
    check_teacher_clashes,
)


def _add_teacher(conn, teacher_id, short_name="A", target_periods=35, active=1):
    conn.execute(
        "INSERT INTO teachers "
        "(id, full_name, short_name, designation, target_periods, active, left_date) "
        "VALUES (?, ?, ?, ?, ?, ?, NULL)",
        (teacher_id, f"Teacher {teacher_id}", short_name, None, target_periods, active),
    )


def _add_subject(conn, subject_id, name="Subj"):
    conn.execute(
        "INSERT INTO subjects (id, canonical_name, short_form) VALUES (?, ?, ?)",
        (subject_id, name, name[:12]),
    )


def _add_section(conn, section_id, name, grade="9", section="A", capacity=7, extras=0):
    conn.execute(
        "INSERT INTO class_sections (id, name, grade, section, capacity, extras) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (section_id, name, grade, section, capacity, extras),
    )


def _add_assignment(
    conn,
    teacher_id,
    section_id,
    day,
    period,
    slot_type,
    subject_id=None,
    custom_subject=None,
    custom_short=None,
    group_type="single",
    block_id=None,
):
    cur = conn.execute(
        "INSERT INTO assignments "
        "(teacher_id, class_section_id, day, period, slot_type, subject_id, "
        "custom_subject, custom_short, group_type, block_id) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            teacher_id,
            section_id,
            day,
            period,
            slot_type,
            subject_id,
            custom_subject,
            custom_short,
            group_type,
            block_id,
        ),
    )
    return cur.lastrowid


def _add_elective_block(
    conn,
    block_id,
    grade,
    day,
    period,
    computer_teacher_id,
    bio_teacher_id,
    computer_room_id,
    bio_room_id,
):
    conn.execute(
        "INSERT INTO elective_blocks "
        "(id, grade, day, period, computer_teacher_id, bio_teacher_id, "
        "computer_room_id, bio_room_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            block_id,
            grade,
            day,
            period,
            computer_teacher_id,
            bio_teacher_id,
            computer_room_id,
            bio_room_id,
        ),
    )


def _base_db():
    return init_db(":memory:")


# ---------------------------------------------------------------------------
# §4.1 Valid 9/10 block — clean
# ---------------------------------------------------------------------------


def test_check_block_integrity_valid_block_is_clean():
    conn = _base_db()
    _add_teacher(conn, 1, "Bilal")
    _add_teacher(conn, 2, "Sadia")
    _add_subject(conn, 1, "Comp")
    _add_subject(conn, 2, "Bio")
    _add_section(conn, 100, "9-A", grade="9")
    _add_section(conn, 101, "9-B", grade="9")
    _add_elective_block(conn, 1, "9", 3, 6, 1, 2, 100, 101)
    _add_assignment(
        conn,
        1,
        100,
        3,
        6,
        "regular",
        subject_id=1,
        group_type="elective_block",
        block_id=1,
    )
    _add_assignment(
        conn,
        2,
        101,
        3,
        6,
        "regular",
        subject_id=2,
        group_type="elective_block",
        block_id=1,
    )
    conn.commit()

    assert check_block_integrity(conn) == []


# ---------------------------------------------------------------------------
# §4.2 NULL room — incomplete-block violation
# ---------------------------------------------------------------------------


def test_check_block_integrity_null_room_reports_incomplete():
    conn = _base_db()
    _add_teacher(conn, 1, "Bilal")
    _add_teacher(conn, 2, "Sadia")
    _add_subject(conn, 1, "Comp")
    _add_section(conn, 100, "9-A", grade="9")
    _add_elective_block(conn, 1, "9", 3, 6, 1, 2, 100, None)
    _add_assignment(
        conn,
        1,
        100,
        3,
        6,
        "regular",
        subject_id=1,
        group_type="elective_block",
        block_id=1,
    )
    conn.commit()

    violations = check_block_integrity(conn)

    assert len(violations) == 1
    v = violations[0]
    assert v.kind == VIOLATION_BLOCK_INTEGRITY
    assert v.day == 3
    assert v.period == 6
    assert v.refs == [1]
    assert (
        v.detail == "Block 1 (grade 9): Biology room not yet set — block is incomplete"
    )


# ---------------------------------------------------------------------------
# Both-rooms-NULL test
# ---------------------------------------------------------------------------


def test_check_block_integrity_both_rooms_null_reports_two_violations():
    conn = _base_db()
    _add_teacher(conn, 1, "Bilal")
    _add_teacher(conn, 2, "Sadia")
    _add_elective_block(conn, 1, "9", 3, 6, 1, 2, None, None)
    conn.commit()

    violations = check_block_integrity(conn)

    assert len(violations) == 2
    for v in violations:
        assert v.kind == VIOLATION_BLOCK_INTEGRITY
        assert v.refs == [1]
    details = {v.detail for v in violations}
    assert details == {
        "Block 1 (grade 9): Computer room not yet set — block is incomplete",
        "Block 1 (grade 9): Biology room not yet set — block is incomplete",
    }


# ---------------------------------------------------------------------------
# §4.3 Missing assignments row for one side
# ---------------------------------------------------------------------------


def test_check_block_integrity_missing_row_reports_violation():
    conn = _base_db()
    _add_teacher(conn, 1, "Bilal")
    _add_teacher(conn, 2, "Sadia")
    _add_subject(conn, 1, "Comp")
    _add_section(conn, 100, "9-A", grade="9")
    _add_section(conn, 101, "9-B", grade="9")
    _add_elective_block(conn, 1, "9", 3, 6, 1, 2, 100, 101)
    _add_assignment(
        conn,
        1,
        100,
        3,
        6,
        "regular",
        subject_id=1,
        group_type="elective_block",
        block_id=1,
    )
    # Bio side's row was never written.
    conn.commit()

    violations = check_block_integrity(conn)

    assert len(violations) == 1
    v = violations[0]
    assert v.kind == VIOLATION_BLOCK_INTEGRITY
    assert v.refs == [1, 101]
    assert v.detail == (
        "Block 1 (grade 9): Biology room has no assignment row for this "
        "block (expected teacher_id=2)"
    )


def test_check_block_integrity_missing_row_also_reported_by_conservation():
    conn = _base_db()
    _add_teacher(conn, 1, "Bilal")
    _add_teacher(conn, 2, "Sadia")
    _add_subject(conn, 1, "Comp")
    _add_section(conn, 100, "9-A", grade="9")
    _add_section(conn, 101, "9-B", grade="9")
    _add_elective_block(conn, 1, "9", 3, 6, 1, 2, 100, 101)
    _add_assignment(
        conn,
        1,
        100,
        3,
        6,
        "regular",
        subject_id=1,
        group_type="elective_block",
        block_id=1,
    )
    conn.commit()

    block_violations = check_block_integrity(conn)
    conservation_violations = check_conservation(conn)

    assert any(v.kind == VIOLATION_BLOCK_INTEGRITY for v in block_violations)
    assert any(
        v.kind == VIOLATION_UNASSIGNED_CELL
        and v.day == 3
        and v.period == 6
        and v.refs == [101]
        for v in conservation_violations
    )


# ---------------------------------------------------------------------------
# §4.4 Wrong teacher on one side's row
# ---------------------------------------------------------------------------


def test_check_block_integrity_wrong_teacher_reports_violation():
    conn = _base_db()
    _add_teacher(conn, 1, "Bilal")
    _add_teacher(conn, 2, "Sadia")
    _add_teacher(conn, 3, "Maryam")
    _add_subject(conn, 1, "Comp")
    _add_subject(conn, 2, "Bio")
    _add_section(conn, 100, "9-A", grade="9")
    _add_section(conn, 101, "9-B", grade="9")
    _add_elective_block(conn, 1, "9", 3, 6, 1, 2, 100, 101)
    _add_assignment(
        conn,
        1,
        100,
        3,
        6,
        "regular",
        subject_id=1,
        group_type="elective_block",
        block_id=1,
    )
    wrong_id = _add_assignment(
        conn,
        3,
        101,
        3,
        6,
        "regular",
        subject_id=2,
        group_type="elective_block",
        block_id=1,
    )
    conn.commit()

    violations = check_block_integrity(conn)

    assert len(violations) == 1
    v = violations[0]
    assert v.kind == VIOLATION_BLOCK_INTEGRITY
    assert v.refs == [1, wrong_id]
    assert v.detail == (
        "Block 1 (grade 9): Biology room row does not match — expected "
        "teacher_id=2, group_type='elective_block', block_id=1; found "
        "teacher_id=3, group_type='elective_block', block_id=1"
    )


# ---------------------------------------------------------------------------
# Over-subscribed room test
# ---------------------------------------------------------------------------


def test_check_block_integrity_oversubscribed_room_reports_violation_and_conservation_agrees():
    conn = _base_db()
    _add_teacher(conn, 1, "Bilal")
    _add_teacher(conn, 2, "Sadia")
    _add_teacher(conn, 3, "Umair")
    _add_subject(conn, 1, "Comp")
    _add_subject(conn, 2, "Bio")
    _add_section(conn, 100, "9-A", grade="9")
    _add_section(conn, 101, "9-B", grade="9")
    _add_elective_block(conn, 1, "9", 3, 6, 1, 2, 100, 101)
    correct_id = _add_assignment(
        conn,
        1,
        100,
        3,
        6,
        "regular",
        subject_id=1,
        group_type="elective_block",
        block_id=1,
    )
    extra_id = _add_assignment(
        conn, 3, 100, 3, 6, "regular", subject_id=1, group_type="single"
    )
    _add_assignment(
        conn,
        2,
        101,
        3,
        6,
        "regular",
        subject_id=2,
        group_type="elective_block",
        block_id=1,
    )
    conn.commit()

    block_violations = check_block_integrity(conn)
    conservation_violations = check_conservation(conn)

    assert len(block_violations) == 1
    v = block_violations[0]
    assert v.kind == VIOLATION_BLOCK_INTEGRITY
    assert v.refs == [1] + sorted([correct_id, extra_id])
    assert v.detail == (
        "Block 1 (grade 9): Computer room is double-booked (2 rows) — "
        "this room's slot must be exclusively the block's"
    )

    double_booked = [
        cv
        for cv in conservation_violations
        if cv.kind == VIOLATION_DOUBLE_BOOKED_CELL and cv.day == 3 and cv.period == 6
    ]
    assert len(double_booked) == 1


# ---------------------------------------------------------------------------
# Rooms-swapped test
# ---------------------------------------------------------------------------


def test_check_block_integrity_swapped_rooms_reports_two_wrong_row_violations():
    conn = _base_db()
    _add_teacher(conn, 1, "Bilal")
    _add_teacher(conn, 2, "Sadia")
    _add_subject(conn, 1, "Comp")
    _add_subject(conn, 2, "Bio")
    _add_section(conn, 100, "9-A", grade="9")
    _add_section(conn, 101, "9-B", grade="9")
    _add_elective_block(conn, 1, "9", 3, 6, 1, 2, 100, 101)
    # Rooms swapped: bio teacher's row at computer_room_id's cell, and
    # computer teacher's row at bio_room_id's cell.
    swapped_comp_side = _add_assignment(
        conn,
        2,
        100,
        3,
        6,
        "regular",
        subject_id=2,
        group_type="elective_block",
        block_id=1,
    )
    swapped_bio_side = _add_assignment(
        conn,
        1,
        101,
        3,
        6,
        "regular",
        subject_id=1,
        group_type="elective_block",
        block_id=1,
    )
    conn.commit()

    violations = check_block_integrity(conn)

    assert len(violations) == 2
    by_ref = {v.refs[1]: v for v in violations}
    assert by_ref[swapped_comp_side].detail == (
        "Block 1 (grade 9): Computer room row does not match — expected "
        "teacher_id=1, group_type='elective_block', block_id=1; found "
        "teacher_id=2, group_type='elective_block', block_id=1"
    )
    assert by_ref[swapped_bio_side].detail == (
        "Block 1 (grade 9): Biology room row does not match — expected "
        "teacher_id=2, group_type='elective_block', block_id=1; found "
        "teacher_id=1, group_type='elective_block', block_id=1"
    )


# ---------------------------------------------------------------------------
# §4.5 Same teacher, both roles
# ---------------------------------------------------------------------------


def test_check_block_integrity_same_teacher_both_roles_deduped_single_violation():
    conn = _base_db()
    _add_teacher(conn, 1, "Bilal")
    _add_subject(conn, 1, "Comp")
    _add_subject(conn, 2, "Bio")
    _add_section(conn, 100, "10-A", grade="10")
    _add_section(conn, 101, "10-B", grade="10")
    _add_elective_block(conn, 2, "10", 2, 4, 1, 1, 100, 101)
    row_a = _add_assignment(
        conn,
        1,
        100,
        2,
        4,
        "regular",
        subject_id=1,
        group_type="elective_block",
        block_id=2,
    )
    row_b = _add_assignment(
        conn,
        1,
        101,
        2,
        4,
        "regular",
        subject_id=2,
        group_type="elective_block",
        block_id=2,
    )
    conn.commit()

    violations = check_block_integrity(conn)

    assert len(violations) == 1
    v = violations[0]
    assert v.kind == VIOLATION_BLOCK_INTEGRITY
    assert v.refs == [2] + sorted([row_a, row_b])
    assert "playing both Computer and Biology roles" in v.detail


def test_check_block_integrity_same_teacher_both_roles_also_reported_by_teacher_clashes():
    conn = _base_db()
    _add_teacher(conn, 1, "Bilal")
    _add_subject(conn, 1, "Comp")
    _add_subject(conn, 2, "Bio")
    _add_section(conn, 100, "10-A", grade="10")
    _add_section(conn, 101, "10-B", grade="10")
    _add_elective_block(conn, 2, "10", 2, 4, 1, 1, 100, 101)
    row_a = _add_assignment(
        conn,
        1,
        100,
        2,
        4,
        "regular",
        subject_id=1,
        group_type="elective_block",
        block_id=2,
    )
    row_b = _add_assignment(
        conn,
        1,
        101,
        2,
        4,
        "regular",
        subject_id=2,
        group_type="elective_block",
        block_id=2,
    )
    conn.commit()

    clash_violations = check_teacher_clashes(conn)

    assert len(clash_violations) == 1
    v = clash_violations[0]
    assert v.kind == VIOLATION_TEACHER_CLASH
    assert v.refs == sorted([row_a, row_b])


# ---------------------------------------------------------------------------
# Teacher-not-free (third-party clash) test
# ---------------------------------------------------------------------------


def test_check_block_integrity_third_party_teacher_clash_reports_violation():
    conn = _base_db()
    _add_teacher(conn, 1, "Bilal")
    _add_teacher(conn, 2, "Sadia")
    _add_subject(conn, 1, "Comp")
    _add_subject(conn, 2, "Bio")
    _add_subject(conn, 3, "Math")
    _add_section(conn, 100, "9-A", grade="9")
    _add_section(conn, 101, "9-B", grade="9")
    _add_section(conn, 102, "8-A", grade="8")
    _add_elective_block(conn, 1, "9", 3, 6, 1, 2, 100, 101)
    block_row = _add_assignment(
        conn,
        1,
        100,
        3,
        6,
        "regular",
        subject_id=1,
        group_type="elective_block",
        block_id=1,
    )
    _add_assignment(
        conn,
        2,
        101,
        3,
        6,
        "regular",
        subject_id=2,
        group_type="elective_block",
        block_id=1,
    )
    # Bilal (computer teacher) also has an unrelated row at the same slot.
    third_party_row = _add_assignment(conn, 1, 102, 3, 6, "regular", subject_id=3)
    conn.commit()

    block_violations = check_block_integrity(conn)
    clash_violations = check_teacher_clashes(conn)

    matching = [
        v
        for v in block_violations
        if v.refs == [1] + sorted([block_row, third_party_row])
    ]
    assert len(matching) == 1
    assert matching[0].kind == VIOLATION_BLOCK_INTEGRITY

    assert len(clash_violations) == 1
    assert clash_violations[0].kind == VIOLATION_TEACHER_CLASH
    assert clash_violations[0].refs == sorted([block_row, third_party_row])


# ---------------------------------------------------------------------------
# Fresh DB / empty elective_blocks
# ---------------------------------------------------------------------------


def test_check_block_integrity_fresh_db_empty_elective_blocks_returns_empty_list():
    conn = _base_db()
    assert check_block_integrity(conn) == []


# ---------------------------------------------------------------------------
# Room-is-class-section confirmation test
# ---------------------------------------------------------------------------


def test_check_block_integrity_rooms_are_grades_own_class_sections():
    conn = _base_db()
    _add_teacher(conn, 1, "Bilal")
    _add_teacher(conn, 2, "Maryam")
    _add_subject(conn, 1, "Comp")
    _add_subject(conn, 2, "Bio")
    _add_section(conn, 200, "10-A", grade="10")
    _add_section(conn, 201, "10-B", grade="10")
    _add_elective_block(conn, 3, "10", 4, 5, 1, 2, 200, 201)
    _add_assignment(
        conn,
        1,
        200,
        4,
        5,
        "regular",
        subject_id=1,
        group_type="elective_block",
        block_id=3,
    )
    _add_assignment(
        conn,
        2,
        201,
        4,
        5,
        "regular",
        subject_id=2,
        group_type="elective_block",
        block_id=3,
    )
    conn.commit()

    assert check_block_integrity(conn) == []


# ---------------------------------------------------------------------------
# Contract: always list[Violation], never raises
# ---------------------------------------------------------------------------


def test_check_block_integrity_never_raises_and_always_returns_list():
    assert isinstance(check_block_integrity(_base_db()), list)
    conn = _base_db()
    _add_teacher(conn, 1, "Bilal")
    _add_teacher(conn, 2, "Sadia")
    _add_subject(conn, 1, "Comp")
    _add_section(conn, 100, "9-A", grade="9")
    _add_section(conn, 101, "9-B", grade="9")
    _add_elective_block(conn, 1, "9", 3, 6, 1, 2, 100, 101)
    _add_assignment(
        conn,
        1,
        100,
        3,
        6,
        "regular",
        subject_id=1,
        group_type="elective_block",
        block_id=1,
    )
    conn.commit()
    assert isinstance(check_block_integrity(conn), list)
