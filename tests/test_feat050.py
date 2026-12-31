"""RED-phase tests for FEAT-050 (compute_status_summary — the one pure,
testable unit of the app shell/grid/status bar feature; the Flet screen
itself, per CLAUDE.md §6, is exercised manually, not via pytest).

compute_status_summary/StatusSummary do not exist yet in timetable/views.py
-- every test here is expected to fail with ImportError until FEAT-050 is
implemented. Imports are function-local so each test fails individually.
"""


def test_compute_status_summary_total_expected_derived_not_hardcoded(
    db_with_schema_only,
):
    from timetable.views import compute_status_summary

    db = db_with_schema_only
    db.execute(
        "INSERT INTO teachers (id, full_name, short_name, designation, target_periods, active, left_date) "
        "VALUES (0, 'Unassigned', '—', NULL, 0, 1, NULL)"
    )
    db.execute(
        "INSERT INTO class_sections (id, name, grade, section, capacity, extras) "
        "VALUES (1, 'X', '5', NULL, 5, 0)"
    )
    db.commit()

    summary = compute_status_summary(db)

    assert summary.total_expected == 25  # 5 * 5 days, NOT the real seed's 630


def test_compute_status_summary_golden_fixture_all_zero_open_zero_clash(
    golden_timetable_db,
):
    from timetable.views import compute_status_summary

    summary = compute_status_summary(golden_timetable_db)

    assert summary.total_expected == 630
    assert summary.assigned_count == 630
    assert summary.open_count == 0
    assert summary.clash_count == 0


def test_compute_status_summary_holes_counted_as_open(golden_timetable_db):
    from timetable.views import compute_status_summary

    db = golden_timetable_db
    db.execute(
        "DELETE FROM assignments WHERE class_section_id = 2 AND day = 1 AND period = 1"
    )
    db.commit()

    summary = compute_status_summary(db)

    assert summary.open_count == 1
    assert summary.assigned_count == 629


def test_compute_status_summary_orphan_counted_as_open_not_unassigned(
    golden_timetable_db,
):
    from timetable.views import compute_status_summary

    db = golden_timetable_db
    db.execute(
        "UPDATE assignments SET teacher_id = 0 WHERE class_section_id = 2 AND day = 1 AND period = 1"
    )
    db.commit()

    summary = compute_status_summary(db)

    assert summary.open_count == 1
    assert summary.assigned_count == 630  # the cell still has a row


def test_compute_status_summary_double_booked_and_teacher_clash_counted(
    golden_timetable_db,
):
    from timetable.views import compute_status_summary

    db = golden_timetable_db
    # Double-booked cell: insert a second row at an already-filled cell.
    row = db.execute(
        "SELECT class_section_id, day, period, subject_id FROM assignments "
        "WHERE class_section_id = 2 AND day = 1 AND period = 1"
    ).fetchone()
    cs_id, day, period, subject_id = row
    db.execute(
        "INSERT INTO assignments (teacher_id, class_section_id, day, period, "
        "slot_type, subject_id, group_type) VALUES (9, ?, ?, ?, 'regular', ?, 'single')",
        (cs_id, day, period, subject_id),
    )
    # Teacher clash: teacher_id=9 (just inserted above at cs=2,day1,period1)
    # already teaches somewhere else at that exact (day, period) too, since
    # the golden fixture is fully packed.
    db.commit()

    summary = compute_status_summary(db)

    assert summary.clash_count >= 1


def test_compute_status_summary_staffed_excludes_orphans(golden_timetable_db):
    """`assigned_count` and `staffed_count` measure different things on purpose.

    A period whose teacher left still occupies its cell — conservation is
    satisfied, nothing was lost — but it is not finished work. The status bar
    leads with `staffed_count` so it never claims more readiness than exists.
    """
    from timetable.views import compute_status_summary

    db = golden_timetable_db
    db.execute(
        "UPDATE assignments SET teacher_id = 0 "
        "WHERE class_section_id = 2 AND day = 1 AND period = 1"
    )
    db.commit()

    summary = compute_status_summary(db)

    assert summary.assigned_count == 630  # the cell still has a row
    assert summary.staffed_count == 629  # but nobody teaches it


def test_staffed_count_always_equals_total_minus_outstanding(golden_timetable_db):
    """The rule is a subtraction, not a number.

    Parametrised over several sizes and over BOTH kinds of outstanding work, so
    a fix that merely happened to produce the right answer for one scenario
    cannot pass: staffed + empty + unstaffed must equal the total every time.
    """
    from timetable.views import compute_status_summary

    db = golden_timetable_db
    total = compute_status_summary(db).total_expected

    columns = [
        "id", "teacher_id", "class_section_id", "day", "period", "slot_type",
        "subject_id", "custom_subject", "custom_short", "group_type", "block_id",
    ]
    snapshot = db.execute(f"SELECT {', '.join(columns)} FROM assignments").fetchall()

    def restore() -> None:
        # Rebuilding the fixture would collide on elective_blocks ids, so put
        # the exact same assignment rows back instead.
        db.execute("DELETE FROM assignments")
        db.executemany(
            f"INSERT INTO assignments ({', '.join(columns)}) "
            f"VALUES ({', '.join('?' * len(columns))})",
            snapshot,
        )
        db.commit()

    for orphans, holes in ((1, 0), (7, 0), (40, 0), (5, 3), (0, 11)):
        restore()

        ids = [
            row[0]
            for row in db.execute(
                "SELECT id FROM assignments ORDER BY id LIMIT ?", (orphans + holes,)
            )
        ]
        for row_id in ids[:orphans]:
            db.execute(
                "UPDATE assignments SET teacher_id = 0 WHERE id = ?", (row_id,)
            )
        for row_id in ids[orphans : orphans + holes]:
            db.execute("DELETE FROM assignments WHERE id = ?", (row_id,))
        db.commit()

        summary = compute_status_summary(db)
        assert summary.total_expected == total
        assert summary.unstaffed_count == orphans
        assert summary.empty_count == holes
        assert summary.staffed_count == total - orphans - holes
        assert (
            summary.staffed_count + summary.empty_count + summary.unstaffed_count
            == summary.total_expected
        )


def test_compute_status_summary_other_violation_kinds_excluded_from_clash_and_open(
    golden_timetable_db,
):
    from timetable.views import compute_status_summary

    db = golden_timetable_db
    db.execute("UPDATE teachers SET target_periods = 40 WHERE id = 8")
    db.commit()

    summary = compute_status_summary(db)

    assert summary.open_count == 0
    assert summary.clash_count == 0
