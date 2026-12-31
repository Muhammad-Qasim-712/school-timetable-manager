"""Tests for FEAT-012 (check_split_regular) — docs/specs/FEAT-012.md.

Red phase: check_split_regular does not exist in timetable.validation yet,
so importing it below must fail (ImportError), causing every test in this
file to error at collection rather than pass or skip. That failure is the
correct, expected state until the build phase implements it.

Self-contained: does not import fixture helpers from tests/test_validation.py
(that file, and check_conservation's implementation, are untouched by this
task).
"""

from timetable.db import init_db
from timetable.models import (
    VIOLATION_DOUBLE_BOOKED_CELL,
    VIOLATION_SPLIT_REGULAR_GAP,
    VIOLATION_SPLIT_REGULAR_OVERLAP,
    VIOLATION_UNASSIGNED_CELL,
)
from timetable.validation import check_conservation, check_split_regular

DAYS = range(1, 6)


def _add_teacher(conn, teacher_id, short_name="A"):
    conn.execute(
        "INSERT INTO teachers "
        "(id, full_name, short_name, designation, target_periods, active, left_date) "
        "VALUES (?, ?, ?, ?, ?, 1, NULL)",
        (teacher_id, f"Teacher {teacher_id}", short_name, None, 35),
    )


def _add_subject(conn, subject_id, name="Subj"):
    conn.execute(
        "INSERT INTO subjects (id, canonical_name, short_form) VALUES (?, ?, ?)",
        (subject_id, name, name[:12]),
    )


def _add_section(conn, section_id, name, capacity=7, extras=0):
    conn.execute(
        "INSERT INTO class_sections (id, name, grade, section, capacity, extras) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (section_id, name, "10", "A", capacity, extras),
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


def _base_db():
    """Schema + sentinel teacher only, no class_sections — each test adds its
    own section/teachers/subjects/rows for the exact pair under test."""
    return init_db(":memory:")


# ---------------------------------------------------------------------------
# §4.1 Normal all-week regular slot — single combo, never enters partition logic
# ---------------------------------------------------------------------------


def test_check_split_regular_single_combo_slot_produces_no_violation():
    conn = _base_db()
    _add_teacher(conn, 1, "Bilal")
    _add_subject(conn, 1, "Comp")
    _add_section(conn, 100, "10-A")
    for day in DAYS:
        _add_assignment(conn, 1, 100, day, 1, "regular", subject_id=1)
    conn.commit()

    assert check_split_regular(conn) == []


# ---------------------------------------------------------------------------
# §4.2 Golden P.St(1,2,3)/TJQ(4,5) split — the canonical Req 12a example
# ---------------------------------------------------------------------------


def test_check_split_regular_clean_two_way_partition_is_valid():
    conn = _base_db()
    _add_teacher(conn, 1, "Zulfiqar")
    _add_teacher(conn, 2, "Haroon")
    _add_subject(conn, 1, "P.St")
    _add_subject(conn, 2, "TJQ")
    _add_section(conn, 100, "10-A")
    for day in (1, 2, 3):
        _add_assignment(conn, 1, 100, day, 4, "regular", subject_id=1)
    for day in (4, 5):
        _add_assignment(conn, 2, 100, day, 4, "regular", subject_id=2)
    conn.commit()

    assert check_split_regular(conn) == []


# ---------------------------------------------------------------------------
# §4.3 Gap on day 3
# ---------------------------------------------------------------------------


def test_check_split_regular_gap_day_reports_violation():
    conn = _base_db()
    _add_teacher(conn, 1, "Zulfiqar")
    _add_teacher(conn, 2, "Haroon")
    _add_subject(conn, 1, "P.St")
    _add_subject(conn, 2, "TJQ")
    _add_section(conn, 100, "10-A")
    for day in (1, 2):
        _add_assignment(conn, 1, 100, day, 4, "regular", subject_id=1)
    # day 3 deliberately absent
    for day in (4, 5):
        _add_assignment(conn, 2, 100, day, 4, "regular", subject_id=2)
    conn.commit()

    violations = check_split_regular(conn)

    assert len(violations) == 1
    v = violations[0]
    assert v.kind == VIOLATION_SPLIT_REGULAR_GAP
    assert v.day == 3
    assert v.period == 4
    assert v.refs == [100]
    assert v.detail == (
        "10-A day 3 period 4: split-regular partition gap — no part covers this day"
    )


# ---------------------------------------------------------------------------
# §4.4 Overlap on day 3
# ---------------------------------------------------------------------------


def test_check_split_regular_overlap_day_reports_violation():
    conn = _base_db()
    _add_teacher(conn, 1, "Zulfiqar")
    _add_teacher(conn, 2, "Haroon")
    _add_subject(conn, 1, "P.St")
    _add_subject(conn, 2, "TJQ")
    _add_section(conn, 100, "10-A")
    for day in (1, 2, 3):
        _add_assignment(conn, 1, 100, day, 4, "regular", subject_id=1)
    for day in (3, 4, 5):
        _add_assignment(conn, 2, 100, day, 4, "regular", subject_id=2)
    conn.commit()

    violations = check_split_regular(conn)

    assert len(violations) == 1
    v = violations[0]
    assert v.kind == VIOLATION_SPLIT_REGULAR_OVERLAP
    assert v.day == 3
    assert v.period == 4
    assert len(v.refs) == 2
    assert v.refs == sorted(v.refs)
    assert v.detail == (
        "10-A day 3 period 4: split-regular partition overlap — 2 parts claim this day"
    )


# ---------------------------------------------------------------------------
# §4.5 3-way clean split — no maximum on part count
# ---------------------------------------------------------------------------


def test_check_split_regular_three_way_split_is_valid():
    conn = _base_db()
    _add_teacher(conn, 1, "A")
    _add_teacher(conn, 2, "B")
    _add_teacher(conn, 3, "C")
    _add_subject(conn, 1, "X")
    _add_subject(conn, 2, "Y")
    _add_subject(conn, 3, "Z")
    _add_section(conn, 100, "10-A")
    for day in (1, 2):
        _add_assignment(conn, 1, 100, day, 2, "regular", subject_id=1)
    _add_assignment(conn, 2, 100, 3, 2, "regular", subject_id=2)
    for day in (4, 5):
        _add_assignment(conn, 3, 100, day, 2, "regular", subject_id=3)
    conn.commit()

    assert check_split_regular(conn) == []


# ---------------------------------------------------------------------------
# §5 5-way split, one combo per day — technically valid per literal rule text
# ---------------------------------------------------------------------------


def test_check_split_regular_five_way_split_is_valid():
    conn = _base_db()
    _add_section(conn, 100, "10-A")
    for i, day in enumerate(DAYS, start=1):
        _add_teacher(conn, i, f"T{i}")
        _add_subject(conn, i, f"S{i}")
        _add_assignment(conn, i, 100, day, 3, "regular", subject_id=i)
    conn.commit()

    assert check_split_regular(conn) == []


# ---------------------------------------------------------------------------
# §5 Mid-build: only 1 combo present across fewer than 5 days
# ---------------------------------------------------------------------------


def test_check_split_regular_mid_build_single_combo_produces_no_violation():
    conn = _base_db()
    _add_teacher(conn, 1, "Zulfiqar")
    _add_subject(conn, 1, "P.St")
    _add_section(conn, 100, "10-A")
    for day in (1, 2):
        _add_assignment(conn, 1, 100, day, 4, "regular", subject_id=1)
    # days 3, 4, 5 deliberately absent — builder hasn't added the second part yet
    conn.commit()

    assert check_split_regular(conn) == []

    # Contrast: check_conservation independently reports holes for the same
    # missing cells (days 3-5, period 4) — proving the two functions' views
    # are independent, per FEAT-012.md §5.
    conservation_violations = check_conservation(conn)
    target_holes = [
        v
        for v in conservation_violations
        if v.kind == VIOLATION_UNASSIGNED_CELL and v.period == 4 and v.day in (3, 4, 5)
    ]
    assert len(target_holes) == 3


# ---------------------------------------------------------------------------
# Tukra exclusion — never evaluated for 5-day completeness, regardless of shape
# ---------------------------------------------------------------------------


def test_check_split_regular_ignores_tukra_rows():
    conn = _base_db()
    _add_teacher(conn, 1, "Irfan")
    _add_subject(conn, 1, "Urdu")
    _add_subject(conn, 2, "PT")
    _add_section(conn, 100, "10-A")
    # A tukra day-split with 2 distinct combos, spanning all 5 days — would
    # trip the partition rule if it were regular, but tukra rows must be
    # excluded entirely.
    for day in (1, 2):
        _add_assignment(conn, 1, 100, day, 6, "tukra", subject_id=1)
    for day in (3, 4, 5):
        _add_assignment(conn, 1, 100, day, 6, "tukra", subject_id=2)
    conn.commit()

    assert check_split_regular(conn) == []


# ---------------------------------------------------------------------------
# §3 Pathological: same combo twice on one day is not an overlap
# ---------------------------------------------------------------------------


def test_check_split_regular_same_combo_twice_one_day_is_not_overlap():
    conn = _base_db()
    _add_teacher(conn, 1, "Bilal")
    _add_subject(conn, 1, "Comp")
    _add_section(conn, 100, "10-A")
    # Day 1 has the same (teacher, subject) combo inserted twice (a
    # double-booked cell); every other day has the same single combo once.
    _add_assignment(conn, 1, 100, 1, 1, "regular", subject_id=1)
    _add_assignment(conn, 1, 100, 1, 1, "regular", subject_id=1)
    for day in (2, 3, 4, 5):
        _add_assignment(conn, 1, 100, day, 1, "regular", subject_id=1)
    conn.commit()

    assert check_split_regular(conn) == []

    # The double-booking is check_conservation's finding alone.
    conservation_violations = check_conservation(conn)
    double_bookings = [
        v
        for v in conservation_violations
        if v.kind == VIOLATION_DOUBLE_BOOKED_CELL and v.day == 1 and v.period == 1
    ]
    assert len(double_bookings) == 1


# ---------------------------------------------------------------------------
# Dual-reporting: gap scenario reported by both functions independently
# ---------------------------------------------------------------------------


def test_check_split_regular_and_check_conservation_both_report_gap_cell():
    conn = _base_db()
    _add_teacher(conn, 1, "Zulfiqar")
    _add_teacher(conn, 2, "Haroon")
    _add_subject(conn, 1, "P.St")
    _add_subject(conn, 2, "TJQ")
    _add_section(conn, 100, "10-A")
    for day in (1, 2):
        _add_assignment(conn, 1, 100, day, 4, "regular", subject_id=1)
    for day in (4, 5):
        _add_assignment(conn, 2, 100, day, 4, "regular", subject_id=2)
    conn.commit()

    split_violations = check_split_regular(conn)
    conservation_violations = check_conservation(conn)

    assert any(
        v.kind == VIOLATION_SPLIT_REGULAR_GAP and v.day == 3 and v.period == 4
        for v in split_violations
    )
    assert any(
        v.kind == VIOLATION_UNASSIGNED_CELL and v.day == 3 and v.period == 4
        for v in conservation_violations
    )


# ---------------------------------------------------------------------------
# Dual-reporting: overlap scenario reported by both functions independently
# ---------------------------------------------------------------------------


def test_check_split_regular_and_check_conservation_both_report_overlap_cell():
    conn = _base_db()
    _add_teacher(conn, 1, "Zulfiqar")
    _add_teacher(conn, 2, "Haroon")
    _add_subject(conn, 1, "P.St")
    _add_subject(conn, 2, "TJQ")
    _add_section(conn, 100, "10-A")
    for day in (1, 2, 3):
        _add_assignment(conn, 1, 100, day, 4, "regular", subject_id=1)
    for day in (3, 4, 5):
        _add_assignment(conn, 2, 100, day, 4, "regular", subject_id=2)
    conn.commit()

    split_violations = check_split_regular(conn)
    conservation_violations = check_conservation(conn)

    assert any(
        v.kind == VIOLATION_SPLIT_REGULAR_OVERLAP and v.day == 3 and v.period == 4
        for v in split_violations
    )
    double_booked = [
        v
        for v in conservation_violations
        if v.kind == VIOLATION_DOUBLE_BOOKED_CELL and v.day == 3 and v.period == 4
    ]
    assert len(double_booked) == 1
    assert len(double_booked[0].refs) == 2
