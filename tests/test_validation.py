"""Tests for FEAT-011 (check_conservation) — docs/specs/FEAT-011.md.

Red phase: timetable.validation does not exist yet, so importing it below
must fail (ImportError/ModuleNotFoundError), causing every test in this
file to error at collection rather than pass or skip. That failure is the
correct, expected state until the build phase implements validation.py.
"""

from timetable.db import init_db
from timetable.models import (
    SENTINEL_TEACHER_ID,
    VIOLATION_DOUBLE_BOOKED_CELL,
    VIOLATION_UNASSIGNED_CELL,
)
from timetable.validation import check_conservation, format_conservation_status

# Not yet defined in timetable.models — FEAT-011.md §2.3 introduces this kind.
# The build phase must add VIOLATION_COMPOSITION_MISMATCH to models.py; this
# test file uses a local constant so it doesn't depend on production code
# that doesn't exist yet.
VIOLATION_COMPOSITION_MISMATCH = "composition_mismatch"

DAYS = range(1, 6)


def _add_teacher(conn, teacher_id, short_name="A"):
    conn.execute(
        "INSERT INTO teachers "
        "(id, full_name, short_name, designation, target_periods, active, left_date) "
        "VALUES (?, ?, ?, ?, ?, 1, NULL)",
        (teacher_id, f"Teacher {teacher_id}", short_name, None, 35),
    )


def _add_subject(conn, subject_id, name="Math"):
    conn.execute(
        "INSERT INTO subjects (id, canonical_name, short_form) VALUES (?, ?, ?)",
        (subject_id, name, name[:12]),
    )


def _add_section(conn, section_id, name, capacity, extras):
    conn.execute(
        "INSERT INTO class_sections (id, name, grade, section, capacity, extras) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (section_id, name, "9", "A", capacity, extras),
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


def _fill_section_grid(conn, section_id, teacher_id, subject_id, capacity, extras):
    """Insert a correctly-labeled full-week grid for one section: periods
    1..capacity as regular, capacity+1..capacity+extras as tukra (re-teaching
    the same subject) — satisfies both cell occupancy and composition."""
    for day in DAYS:
        period = 1
        for _ in range(capacity):
            _add_assignment(
                conn,
                teacher_id,
                section_id,
                day,
                period,
                "regular",
                subject_id=subject_id,
            )
            period += 1
        for _ in range(extras):
            _add_assignment(
                conn,
                teacher_id,
                section_id,
                day,
                period,
                "tukra",
                subject_id=subject_id,
            )
            period += 1


def _golden_two_section_db():
    """A small, fully-correct synthetic timetable: 2 sections, capacity/extras
    (5,2) and (7,0) -> grand_total=70, regular_total=60, extra_total=10."""
    conn = init_db(":memory:")
    _add_teacher(conn, 1, "A")
    _add_subject(conn, 1, "Math")
    _add_section(conn, 100, "9-A", capacity=5, extras=2)
    _add_section(conn, 101, "9-B", capacity=7, extras=0)
    _fill_section_grid(conn, 100, teacher_id=1, subject_id=1, capacity=5, extras=2)
    _fill_section_grid(conn, 101, teacher_id=1, subject_id=1, capacity=7, extras=0)
    conn.commit()
    return conn


# ---------------------------------------------------------------------------
# §4.1 Fresh, freshly-seeded, empty-of-assignments DB (real seed data)
# ---------------------------------------------------------------------------


def test_check_conservation_fresh_db_reports_630_holes(db):
    violations = check_conservation(db)
    assert len(violations) == 630
    assert all(v.kind == VIOLATION_UNASSIGNED_CELL for v in violations)


def test_format_conservation_status_matches_spec_example(db):
    violations = check_conservation(db)
    assert (
        format_conservation_status(violations, 630)
        == "0/630 assigned — 630 open, 0 clashes"
    )


# ---------------------------------------------------------------------------
# §4.2 Golden fully-correct timetable (regression anchor)
# ---------------------------------------------------------------------------


def test_check_conservation_golden_fixture_is_clean():
    conn = _golden_two_section_db()
    assert check_conservation(conn) == []


def test_format_conservation_status_golden_fixture():
    conn = _golden_two_section_db()
    violations = check_conservation(conn)
    assert (
        format_conservation_status(violations, 70)
        == "70/70 assigned — 0 open, 0 clashes"
    )


# ---------------------------------------------------------------------------
# §4.3 One hole
# ---------------------------------------------------------------------------


def test_check_conservation_one_hole_reports_single_violation():
    conn = _golden_two_section_db()
    conn.execute(
        "DELETE FROM assignments WHERE class_section_id=100 AND day=1 AND period=1"
    )
    conn.commit()

    violations = check_conservation(conn)

    assert len(violations) == 1
    v = violations[0]
    assert v.kind == VIOLATION_UNASSIGNED_CELL
    assert v.refs == [100]
    assert (
        format_conservation_status(violations, 70)
        == "69/70 assigned — 1 open, 0 clashes"
    )


# ---------------------------------------------------------------------------
# §4.4 One double-booking — exact headline arithmetic (not "71/70")
# ---------------------------------------------------------------------------


def test_check_conservation_one_double_booking_reports_single_violation():
    conn = _golden_two_section_db()
    _add_teacher(conn, 2, "B")
    extra_id = _add_assignment(conn, 2, 100, 1, 1, "regular", subject_id=1)
    conn.commit()

    violations = check_conservation(conn)

    assert len(violations) == 1
    v = violations[0]
    assert v.kind == VIOLATION_DOUBLE_BOOKED_CELL
    assert len(v.refs) == 2
    assert v.refs == sorted(v.refs)
    assert extra_id in v.refs
    assert (
        format_conservation_status(violations, 70)
        == "70/70 assigned — 0 open, 1 clashes"
    )


# ---------------------------------------------------------------------------
# §4.5 / §3 Split-regular slot — zero special-casing needed
# ---------------------------------------------------------------------------


def test_check_conservation_split_regular_slot_produces_no_violation():
    conn = _golden_two_section_db()
    _add_teacher(conn, 2, "B")
    conn.execute("DELETE FROM assignments WHERE class_section_id=100 AND period=1")
    for day in (1, 2, 3):
        _add_assignment(conn, 1, 100, day, 1, "regular", subject_id=1)
    for day in (4, 5):
        _add_assignment(conn, 2, 100, day, 1, "regular", subject_id=1)
    conn.commit()

    assert check_conservation(conn) == []


# ---------------------------------------------------------------------------
# §5 Boundary: class_sections table is empty
# ---------------------------------------------------------------------------


def test_check_conservation_empty_class_sections_returns_empty_list():
    conn = init_db(":memory:")
    violations = check_conservation(conn)
    assert violations == []
    assert (
        format_conservation_status(violations, 0) == "0/0 assigned — 0 open, 0 clashes"
    )


# ---------------------------------------------------------------------------
# Never-hard-codes-630 test — derives totals from a different class_sections
# composition entirely
# ---------------------------------------------------------------------------


def test_check_conservation_derives_totals_not_hardcoded():
    conn = init_db(":memory:")
    _add_teacher(conn, 1, "A")
    _add_subject(conn, 1, "Math")
    _add_section(conn, 1, "1-A", capacity=6, extras=1)
    _add_section(conn, 2, "1-B", capacity=6, extras=1)
    _add_section(conn, 3, "1-C", capacity=7, extras=0)
    _fill_section_grid(conn, 1, teacher_id=1, subject_id=1, capacity=6, extras=1)
    _fill_section_grid(conn, 2, teacher_id=1, subject_id=1, capacity=6, extras=1)
    _fill_section_grid(conn, 3, teacher_id=1, subject_id=1, capacity=7, extras=0)
    conn.commit()

    # grand_total = (7 + 7 + 7) * 5 = 105, not 630 — must not be hard-coded.
    # Every section's capacity+extras sums to 7 (FEAT-011.md §2.2's domain
    # invariant: all classes run 7 daily periods, uniformly).
    violations = check_conservation(conn)
    assert violations == []
    assert (
        format_conservation_status(violations, 105)
        == "105/105 assigned — 0 open, 0 clashes"
    )


# ---------------------------------------------------------------------------
# §2.3(c) / §2.3.1 Composition mismatch — detection and gating
# ---------------------------------------------------------------------------


def test_check_conservation_composition_mismatch_detected_when_cells_clean():
    conn = _golden_two_section_db()
    # Flip one tukra row to regular: cell occupancy is still exactly 1-per-
    # cell everywhere, but the whole-table regular/tukra split now disagrees
    # with capacity/extras (61 regular vs expected 60, 9 tukra vs expected 10).
    conn.execute(
        "UPDATE assignments SET slot_type='regular' "
        "WHERE class_section_id=100 AND day=1 AND period=6"
    )
    conn.commit()

    violations = check_conservation(conn)

    assert len(violations) == 1
    v = violations[0]
    assert v.kind == VIOLATION_COMPOSITION_MISMATCH
    assert v.day is None
    assert v.period is None
    assert v.refs == []
    assert v.detail == (
        "Composition mismatch: 61 regular assignments (expected 60), "
        "9 tukra assignments (expected 10)"
    )


def test_check_conservation_composition_suppressed_when_holes_present():
    conn = _golden_two_section_db()
    conn.execute(
        "UPDATE assignments SET slot_type='regular' "
        "WHERE class_section_id=100 AND day=1 AND period=6"
    )
    conn.execute(
        "DELETE FROM assignments WHERE class_section_id=101 AND day=2 AND period=3"
    )
    conn.commit()

    violations = check_conservation(conn)

    assert len(violations) == 1
    assert violations[0].kind == VIOLATION_UNASSIGNED_CELL
    assert not any(v.kind == VIOLATION_COMPOSITION_MISMATCH for v in violations)


# ---------------------------------------------------------------------------
# Orphaned (sentinel-owned) assignment — filled cell, not a hole
# ---------------------------------------------------------------------------


def test_check_conservation_orphaned_assignment_not_a_hole():
    conn = _golden_two_section_db()
    conn.execute(
        "UPDATE assignments SET teacher_id=? "
        "WHERE class_section_id=100 AND day=1 AND period=1",
        (SENTINEL_TEACHER_ID,),
    )
    conn.commit()

    assert check_conservation(conn) == []


# ---------------------------------------------------------------------------
# Elective block — each of the two rows satisfies its own cell independently
# ---------------------------------------------------------------------------


def test_check_conservation_elective_block_rows_each_satisfy_own_cell():
    conn = _golden_two_section_db()
    _add_teacher(conn, 2, "B")
    conn.execute(
        "INSERT INTO elective_blocks "
        "(id, grade, day, period, computer_teacher_id, bio_teacher_id, "
        "computer_room_id, bio_room_id) VALUES (1, '9', 1, 1, 1, 2, 100, 101)"
    )
    conn.execute(
        "DELETE FROM assignments WHERE day=1 AND period=1 AND class_section_id IN (100, 101)"
    )
    _add_assignment(
        conn,
        1,
        100,
        1,
        1,
        "regular",
        subject_id=1,
        group_type="elective_block",
        block_id=1,
    )
    _add_assignment(
        conn,
        2,
        101,
        1,
        1,
        "regular",
        subject_id=1,
        group_type="elective_block",
        block_id=1,
    )
    conn.commit()

    assert check_conservation(conn) == []


# ---------------------------------------------------------------------------
# Contract: always list[Violation], never raises
# ---------------------------------------------------------------------------


def test_check_conservation_never_raises_and_always_returns_list(db):
    assert isinstance(check_conservation(db), list)
    assert isinstance(check_conservation(_golden_two_section_db()), list)
    assert isinstance(check_conservation(init_db(":memory:")), list)
