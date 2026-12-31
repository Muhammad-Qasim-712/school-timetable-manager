"""Tests for FEAT-014 (check_class_master_locks) — docs/specs/FEAT-014.md.

Red phase: check_class_master_locks does not exist in timetable.validation
yet, so importing it below must fail (ImportError), causing every test in
this file to error at collection rather than pass or skip.

Self-contained: does not import fixture helpers from other test files.
"""

from timetable.db import init_db
from timetable.models import (
    SENTINEL_TEACHER_ID,
    VIOLATION_DOUBLE_BOOKED_CELL,
    VIOLATION_MASTER_LOCK_MISSING,
    VIOLATION_MASTER_LOCK_WRONG_TEACHER,
    VIOLATION_UNASSIGNED_CELL,
)
from timetable.validation import check_class_master_locks, check_conservation

DAYS = range(1, 6)


def _add_teacher(
    conn, teacher_id, short_name="A", target_periods=35, active=1, full_name=None
):
    if full_name is None:
        full_name = f"Teacher {teacher_id}"
    conn.execute(
        "INSERT INTO teachers "
        "(id, full_name, short_name, designation, target_periods, active, left_date) "
        "VALUES (?, ?, ?, ?, ?, ?, NULL)",
        (teacher_id, full_name, short_name, None, target_periods, active),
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


def _add_class_master(conn, master_id, teacher_id, class_section_id, subject_id):
    conn.execute(
        "INSERT INTO class_masters (id, teacher_id, class_section_id, subject_id) "
        "VALUES (?, ?, ?, ?)",
        (master_id, teacher_id, class_section_id, subject_id),
    )


def _base_db():
    return init_db(":memory:")


# ---------------------------------------------------------------------------
# §4.1 Correct master, all 5 days — clean
# ---------------------------------------------------------------------------


def test_check_class_master_locks_correct_all_days_is_clean():
    conn = _base_db()
    _add_teacher(conn, 1, "Bilal")
    _add_subject(conn, 1, "Islamiat")
    _add_section(conn, 100, "6-A")
    _add_class_master(conn, 1, 1, 100, 1)
    for day in DAYS:
        _add_assignment(conn, 1, 100, day, 1, "regular", subject_id=1)
    conn.commit()

    assert check_class_master_locks(conn) == []


# ---------------------------------------------------------------------------
# §4.2 Missing P1 on one day
# ---------------------------------------------------------------------------


def test_check_class_master_locks_missing_p1_reports_violation():
    conn = _base_db()
    _add_teacher(conn, 1, "Bilal")
    _add_subject(conn, 1, "Islamiat")
    _add_section(conn, 100, "6-A")
    _add_class_master(conn, 1, 1, 100, 1)
    for day in DAYS:
        if day == 3:
            continue
        _add_assignment(conn, 1, 100, day, 1, "regular", subject_id=1)
    conn.commit()

    violations = check_class_master_locks(conn)

    assert len(violations) == 1
    v = violations[0]
    assert v.kind == VIOLATION_MASTER_LOCK_MISSING
    assert v.day == 3
    assert v.period == 1
    assert v.refs == [100]
    assert v.detail == (
        "6-A day 3 period 1: class-master lock missing — Bilal should be "
        "teaching Islamiat (P1 is reserved for the class master)"
    )


def test_check_class_master_locks_missing_p1_also_reported_by_conservation():
    conn = _base_db()
    _add_teacher(conn, 1, "Bilal")
    _add_subject(conn, 1, "Islamiat")
    _add_section(conn, 100, "6-A")
    _add_class_master(conn, 1, 1, 100, 1)
    for day in DAYS:
        if day == 3:
            continue
        _add_assignment(conn, 1, 100, day, 1, "regular", subject_id=1)
    conn.commit()

    lock_violations = check_class_master_locks(conn)
    conservation_violations = check_conservation(conn)

    assert any(
        v.kind == VIOLATION_MASTER_LOCK_MISSING and v.day == 3 and v.period == 1
        for v in lock_violations
    )
    assert any(
        v.kind == VIOLATION_UNASSIGNED_CELL
        and v.day == 3
        and v.period == 1
        and v.refs == [100]
        for v in conservation_violations
    )


# ---------------------------------------------------------------------------
# §4.3 Wrong teacher on P1 one day
# ---------------------------------------------------------------------------


def test_check_class_master_locks_wrong_teacher_reports_violation():
    conn = _base_db()
    _add_teacher(conn, 1, "Bilal")
    _add_teacher(conn, 2, "Umair")
    _add_subject(conn, 1, "Islamiat")
    _add_section(conn, 100, "6-A")
    _add_class_master(conn, 1, 1, 100, 1)
    wrong_id = None
    for day in DAYS:
        if day == 2:
            wrong_id = _add_assignment(conn, 2, 100, day, 1, "regular", subject_id=1)
        else:
            _add_assignment(conn, 1, 100, day, 1, "regular", subject_id=1)
    conn.commit()

    violations = check_class_master_locks(conn)

    assert len(violations) == 1
    v = violations[0]
    assert v.kind == VIOLATION_MASTER_LOCK_WRONG_TEACHER
    assert v.day == 2
    assert v.period == 1
    assert v.refs == [wrong_id]
    assert v.detail == (
        "6-A day 2 period 1: class-master lock violated — expected "
        "Bilal/Islamiat, found a different teacher"
    )


# ---------------------------------------------------------------------------
# §4.4 Correct teacher, wrong subject, one day
# ---------------------------------------------------------------------------


def test_check_class_master_locks_right_teacher_wrong_subject_reports_violation_distinct_detail():
    conn = _base_db()
    _add_teacher(conn, 1, "Bilal")
    _add_subject(conn, 1, "Islamiat")
    _add_subject(conn, 2, "Science")
    _add_section(conn, 100, "6-A")
    _add_class_master(conn, 1, 1, 100, 1)
    for day in (1, 2, 3, 5):
        _add_assignment(conn, 1, 100, day, 1, "regular", subject_id=1)
    wrong_subject_id = _add_assignment(conn, 1, 100, 4, 1, "regular", subject_id=2)
    conn.commit()

    violations = check_class_master_locks(conn)

    assert len(violations) == 1
    v = violations[0]
    assert v.kind == VIOLATION_MASTER_LOCK_WRONG_TEACHER
    assert v.day == 4
    assert v.refs == [wrong_subject_id]
    assert v.detail == (
        "6-A day 4 period 1: class-master lock violated — Bilal is teaching "
        "the wrong subject at P1 (expected Islamiat)"
    )

    # §2.5's own reference wording for a generic wrong-teacher mismatch
    # (§4.3), for direct comparison rather than re-running that scenario.
    generic_wrong_teacher_detail = (
        "6-A day 2 period 1: class-master lock violated — expected "
        "Bilal/Islamiat, found a different teacher"
    )
    assert v.detail != generic_wrong_teacher_detail


# ---------------------------------------------------------------------------
# §4.5 A departed master's orphaned P1
# ---------------------------------------------------------------------------


def test_check_class_master_locks_departed_master_orphaned_all_five_days():
    conn = _base_db()
    _add_teacher(conn, 1, "Bilal")
    _add_subject(conn, 1, "Islamiat")
    _add_section(conn, 100, "6-A")
    _add_class_master(conn, 1, 1, 100, 1)
    orphan_ids = {}
    for day in DAYS:
        orphan_ids[day] = _add_assignment(
            conn, SENTINEL_TEACHER_ID, 100, day, 1, "regular", subject_id=1
        )
    conn.commit()

    violations = check_class_master_locks(conn)

    assert len(violations) == 5
    for v in violations:
        assert v.kind == VIOLATION_MASTER_LOCK_WRONG_TEACHER
        assert v.refs == [orphan_ids[v.day]]
        assert v.detail == (
            f"6-A day {v.day} period 1: class-master lock broken — master "
            f"Bilal is no longer assigned (P1 orphaned to Unassigned); needs "
            f"a new master or reassignment"
        )
        assert "no longer assigned" in v.detail


# ---------------------------------------------------------------------------
# §4.6 Grade-1 (single-section) class-master scenario
# ---------------------------------------------------------------------------


def test_check_class_master_locks_grade_one_single_section_via_fk():
    conn = _base_db()
    _add_teacher(conn, 1, "Maryam")
    _add_subject(conn, 1, "Urdu")
    _add_section(conn, 100, "1", grade="1", section=None)
    _add_class_master(conn, 1, 1, 100, 1)
    for day in DAYS:
        _add_assignment(conn, 1, 100, day, 1, "regular", subject_id=1)
    conn.commit()

    assert check_class_master_locks(conn) == []


# ---------------------------------------------------------------------------
# Double-booked locked cell, master absent
# ---------------------------------------------------------------------------


def test_check_class_master_locks_double_booked_master_absent():
    conn = _base_db()
    _add_teacher(conn, 1, "Bilal")
    _add_teacher(conn, 2, "Umair")
    _add_teacher(conn, 3, "Haroon")
    _add_subject(conn, 1, "Islamiat")
    _add_subject(conn, 2, "Science")
    _add_section(conn, 100, "6-A")
    _add_class_master(conn, 1, 1, 100, 1)
    for day in (2, 3, 4, 5):
        _add_assignment(conn, 1, 100, day, 1, "regular", subject_id=1)
    # Day 1: two rows, neither matches (teacher=1, subject=1).
    row_a = _add_assignment(conn, 2, 100, 1, 1, "regular", subject_id=1)
    row_b = _add_assignment(conn, 3, 100, 1, 1, "regular", subject_id=2)
    conn.commit()

    violations = check_class_master_locks(conn)

    assert len(violations) == 1
    v = violations[0]
    assert v.kind == VIOLATION_MASTER_LOCK_WRONG_TEACHER
    assert v.day == 1
    assert v.refs == sorted([row_a, row_b])
    assert v.detail == (
        "6-A day 1 period 1: class-master lock violated — the reserved "
        "cell is double-booked (2 rows); the master's correct row is "
        "absent entirely"
    )


# ---------------------------------------------------------------------------
# Double-booked locked cell, master present but not exclusive
# ---------------------------------------------------------------------------


def test_check_class_master_locks_double_booked_master_present_not_exclusive():
    conn = _base_db()
    _add_teacher(conn, 1, "Bilal")
    _add_teacher(conn, 2, "Umair")
    _add_subject(conn, 1, "Islamiat")
    _add_subject(conn, 2, "Science")
    _add_section(conn, 100, "6-A")
    _add_class_master(conn, 1, 1, 100, 1)
    for day in (2, 3, 4, 5):
        _add_assignment(conn, 1, 100, day, 1, "regular", subject_id=1)
    # Day 1: master's correct row plus an intruder.
    correct_row = _add_assignment(conn, 1, 100, 1, 1, "regular", subject_id=1)
    intruder_row = _add_assignment(conn, 2, 100, 1, 1, "regular", subject_id=2)
    conn.commit()

    lock_violations = check_class_master_locks(conn)
    conservation_violations = check_conservation(conn)

    assert len(lock_violations) == 1
    v = lock_violations[0]
    assert v.kind == VIOLATION_MASTER_LOCK_WRONG_TEACHER
    assert v.day == 1
    assert v.refs == sorted([correct_row, intruder_row])
    assert v.detail == (
        "6-A day 1 period 1: class-master lock violated — the reserved "
        "cell is double-booked (2 rows); the master's correct row is "
        "present but not exclusive"
    )

    double_booked = [
        cv
        for cv in conservation_violations
        if cv.kind == VIOLATION_DOUBLE_BOOKED_CELL and cv.day == 1 and cv.period == 1
    ]
    assert len(double_booked) == 1


# ---------------------------------------------------------------------------
# Fresh DB / empty class_masters
# ---------------------------------------------------------------------------


def test_check_class_master_locks_fresh_db_empty_class_masters_returns_empty_list():
    conn = _base_db()
    assert check_class_master_locks(conn) == []


# ---------------------------------------------------------------------------
# Active-flag independence
# ---------------------------------------------------------------------------


def test_check_class_master_locks_inactive_master_still_checked():
    conn = _base_db()
    _add_teacher(conn, 1, "Bilal", active=0)
    _add_subject(conn, 1, "Islamiat")
    _add_section(conn, 100, "6-A")
    _add_class_master(conn, 1, 1, 100, 1)
    for day in DAYS:
        _add_assignment(conn, 1, 100, day, 1, "regular", subject_id=1)
    conn.commit()

    assert check_class_master_locks(conn) == []


# ---------------------------------------------------------------------------
# group_type/slot_type independence
# ---------------------------------------------------------------------------


def test_check_class_master_locks_group_type_and_slot_type_irrelevant_when_correct():
    conn = _base_db()
    _add_teacher(conn, 1, "Bilal")
    _add_subject(conn, 1, "Islamiat")
    _add_section(conn, 100, "6-A")
    _add_section(conn, 101, "6-B")
    _add_class_master(conn, 1, 1, 100, 1)
    _add_assignment(
        conn, 1, 100, 1, 1, "regular", subject_id=1, group_type="combined_AB"
    )
    _add_assignment(
        conn, 1, 101, 1, 1, "regular", subject_id=1, group_type="combined_AB"
    )
    _add_assignment(conn, 1, 100, 2, 1, "tukra", subject_id=1)
    for day in (3, 4, 5):
        _add_assignment(conn, 1, 100, day, 1, "regular", subject_id=1)
    conn.commit()

    assert check_class_master_locks(conn) == []


# ---------------------------------------------------------------------------
# Contract: always list[Violation], never raises
# ---------------------------------------------------------------------------


def test_check_class_master_locks_never_raises_and_always_returns_list():
    assert isinstance(check_class_master_locks(_base_db()), list)
    conn = _base_db()
    _add_teacher(conn, 1, "Bilal")
    _add_subject(conn, 1, "Islamiat")
    _add_section(conn, 100, "6-A")
    _add_class_master(conn, 1, 1, 100, 1)
    for day in DAYS:
        _add_assignment(conn, 1, 100, day, 1, "regular", subject_id=1)
    conn.commit()
    assert isinstance(check_class_master_locks(conn), list)
