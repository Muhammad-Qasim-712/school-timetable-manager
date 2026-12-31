"""RED-phase tests for FEAT-020 (generate_teacher_view / generate_class_view).

Every test here traces to a specific line in docs/specs/FEAT-020.md (cited in
each test's docstring) — §6 (Acceptance Criteria) or §3 (Edge Cases & Domain
Rules). generate_teacher_view, generate_class_view, TeacherViewRow, and
ClassViewRow do not exist yet in timetable/views.py (only compress_days and
ResolvedDayCell, from FEAT-010, exist there) — every test in this file is
expected to fail with ImportError/AttributeError until FEAT-020 is
implemented. Imports are function-local (not module-level) so pytest
collection succeeds and each test fails individually and visibly, rather
than the whole module erroring out at collection time.

Seed ids used throughout (tests/fixtures/test_seed.sql, verified against the
live DB, not guessed):
  Teachers: Bilal=1, Maryam=2, Umair=3, Farida=6, Hassan=7, Irfan=8, Sadia=12
  Subjects: Urdu=2(short 'Urdu'), Maths=3(short 'Math'), Biology=7(short 'BIO'),
            Computer=8(short 'Comp'), Islamiat=9(short 'Isl'), PT=15(short 'PT')
  Class-sections: 6-A=1, 6-B=2, 7-B=4, 9-A=7, 9-B=8, 5-B=14
"""

PERIODS = range(1, 8)
DAYS = range(1, 6)


def _insert_assignment(
    db,
    *,
    teacher_id,
    class_section_id,
    day,
    period,
    slot_type="regular",
    subject_id=None,
    custom_subject=None,
    custom_short=None,
    group_type="single",
    block_id=None,
):
    db.execute(
        """INSERT INTO assignments
           (teacher_id, class_section_id, day, period, slot_type,
            subject_id, custom_subject, custom_short, group_type, block_id)
           VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (
            teacher_id,
            class_section_id,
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
    db.commit()


def _insert_elective_block(
    db,
    *,
    grade,
    day,
    period,
    computer_teacher_id,
    bio_teacher_id,
    computer_room_id,
    bio_room_id,
):
    cur = db.execute(
        """INSERT INTO elective_blocks
           (grade, day, period, computer_teacher_id, bio_teacher_id,
            computer_room_id, bio_room_id)
           VALUES (?,?,?,?,?,?,?)""",
        (
            grade,
            day,
            period,
            computer_teacher_id,
            bio_teacher_id,
            computer_room_id,
            bio_room_id,
        ),
    )
    db.commit()
    return cur.lastrowid


def _empty_cells():
    return {p: "" for p in PERIODS}


def _row_by_class_section(rows, class_section_id):
    return next(r for r in rows if r.class_section_id == class_section_id)


def _row_by_teacher(rows, teacher_id):
    return next(r for r in rows if r.teacher_id == teacher_id)


# ---------------------------------------------------------------------------
# Shared join/label resolution (§2.3) — FEAT-020.md §6 "Shared join/label
# resolution" bullets (not individually named in §6's naming block; named
# here per CLAUDE.md §5/§6 convention, per the goal's own instruction to
# name anything not pre-named).
# ---------------------------------------------------------------------------


def test_generate_class_view_regular_row_label_matches_short_form(db):
    """FEAT-020.md §6: 'Regular row -> label == the subject's short_form.'"""
    from timetable.views import generate_class_view

    _insert_assignment(
        db, teacher_id=3, class_section_id=1, day=1, period=1, subject_id=3
    )
    rows = generate_class_view(db)
    row = _row_by_class_section(rows, 1)
    assert row.cells[1] == "Math/Umair(1)"


def test_generate_class_view_tukra_reteach_label_matches_short_form(db):
    """FEAT-020.md §6: 'Tukra re-teach row (subject_id set) -> label == that
    subject's short_form, identical rule to regular.'"""
    from timetable.views import generate_class_view

    _insert_assignment(
        db,
        teacher_id=8,
        class_section_id=14,
        day=1,
        period=7,
        slot_type="tukra",
        subject_id=15,
    )
    rows = generate_class_view(db)
    row = _row_by_class_section(rows, 14)
    assert row.cells[7] == "PT/Irfan(1)"


def test_generate_class_view_tukra_custom_label_matches_custom_short(db):
    """FEAT-020.md §6: 'Tukra custom row (custom_subject set) -> label ==
    custom_short.'"""
    from timetable.views import generate_class_view

    _insert_assignment(
        db,
        teacher_id=8,
        class_section_id=14,
        day=1,
        period=6,
        slot_type="tukra",
        custom_subject="Writing Skill",
        custom_short="W.Skill",
    )
    rows = generate_class_view(db)
    row = _row_by_class_section(rows, 14)
    assert row.cells[6] == "W.Skill/Irfan(1)"


# The fourth "shared join" bullet (sentinel -> teacher_short == "Unassigned")
# is the same claim as the §4.4 worked example and already has a dedicated
# named test below: test_generate_class_view_orphaned_cell_renders_unassigned.


# ---------------------------------------------------------------------------
# generate_class_view — FEAT-020.md §6 "generate_class_view" block
# ---------------------------------------------------------------------------


def test_generate_class_view_returns_18_rows_grade_section_order(db):
    """FEAT-020.md §6: 'Returns exactly 18 rows on the real seed, one per
    class_sections row, ordered grade-ascending then section-ascending with
    NULL-section first (§2.4).'"""
    from timetable.views import generate_class_view, ClassViewRow

    rows = generate_class_view(db)
    assert len(rows) == 18
    assert all(isinstance(r, ClassViewRow) for r in rows)
    expected_order = [
        "1",
        "2-A",
        "2-B",
        "3",
        "4-A",
        "4-B",
        "5-A",
        "5-B",
        "6-A",
        "6-B",
        "7-A",
        "7-B",
        "8-A",
        "8-B",
        "9-A",
        "9-B",
        "10-A",
        "10-B",
    ]
    assert [r.name for r in rows] == expected_order


def test_generate_class_view_full_week_cell_no_suffix(db):
    """FEAT-020.md §6/§4.1: 'Full-week single-teacher cell renders with no
    day suffix.'"""
    from timetable.views import generate_class_view

    for d in DAYS:
        _insert_assignment(
            db, teacher_id=3, class_section_id=1, day=d, period=2, subject_id=3
        )
    rows = generate_class_view(db)
    row = _row_by_class_section(rows, 1)
    assert row.cells[2] == "Math/Umair"


def test_generate_class_view_tukra_split_matches_quoted_example(db):
    """FEAT-020.md §6/§4.2: 'Tukra split cell reproduces MY_REQUIREMENTS.md
    §D.9's exact string via the real DB join.'"""
    from timetable.views import generate_class_view

    for d in (1, 2):
        _insert_assignment(
            db,
            teacher_id=8,
            class_section_id=14,
            day=d,
            period=7,
            slot_type="tukra",
            subject_id=2,
        )
    for d in (3, 4, 5):
        _insert_assignment(
            db,
            teacher_id=8,
            class_section_id=14,
            day=d,
            period=7,
            slot_type="tukra",
            subject_id=15,
        )
    rows = generate_class_view(db)
    row = _row_by_class_section(rows, 14)
    assert row.cells[7] == "Urdu/Irfan(1,2), PT/Irfan(3,4,5)"


def test_generate_class_view_elective_block_both_sections_identical_combined_cell(db):
    """FEAT-020.md §6/§4.3/§2.7: 'Elective-block cell: both of the block's
    two sections render the identical combined string for the block's day
    ... the non-block four days of that same period render normally via
    compress_days and are correctly merged in day order.'"""
    from timetable.views import generate_class_view

    blk = _insert_elective_block(
        db,
        grade="9",
        day=3,
        period=6,
        computer_teacher_id=1,
        bio_teacher_id=12,
        computer_room_id=7,
        bio_room_id=8,
    )
    _insert_assignment(
        db,
        teacher_id=1,
        class_section_id=7,
        day=3,
        period=6,
        subject_id=8,
        group_type="elective_block",
        block_id=blk,
    )
    _insert_assignment(
        db,
        teacher_id=12,
        class_section_id=8,
        day=3,
        period=6,
        subject_id=7,
        group_type="elective_block",
        block_id=blk,
    )
    for d in (1, 2, 4, 5):
        _insert_assignment(
            db, teacher_id=6, class_section_id=7, day=d, period=6, subject_id=9
        )
        _insert_assignment(
            db, teacher_id=6, class_section_id=8, day=d, period=6, subject_id=9
        )
    rows = generate_class_view(db)
    row_9a = _row_by_class_section(rows, 7)
    row_9b = _row_by_class_section(rows, 8)
    expected = "Isl/Farida(1,2,4,5), Comp/Bilal, BIO/Sadia(3)"
    assert row_9a.cells[6] == expected
    assert row_9b.cells[6] == expected


def test_generate_class_view_elective_block_computer_before_biology(db):
    """FEAT-020.md §6/§2.7: 'the string names Computer-side before
    Biology-side.'"""
    from timetable.views import generate_class_view

    blk = _insert_elective_block(
        db,
        grade="9",
        day=3,
        period=6,
        computer_teacher_id=1,
        bio_teacher_id=12,
        computer_room_id=7,
        bio_room_id=8,
    )
    _insert_assignment(
        db,
        teacher_id=1,
        class_section_id=7,
        day=3,
        period=6,
        subject_id=8,
        group_type="elective_block",
        block_id=blk,
    )
    _insert_assignment(
        db,
        teacher_id=12,
        class_section_id=8,
        day=3,
        period=6,
        subject_id=7,
        group_type="elective_block",
        block_id=blk,
    )
    rows = generate_class_view(db)
    row_9a = _row_by_class_section(rows, 7)
    assert row_9a.cells[6] == "Comp/Bilal, BIO/Sadia(3)"
    assert row_9a.cells[6].index("Comp/Bilal") < row_9a.cells[6].index("BIO/Sadia")


def test_generate_class_view_elective_only_cell_no_stray_comma(db):
    """FEAT-020.md §6/§3: 'Elective-only cell (other four days genuinely
    open): renders the bare combined fragment with no leading/trailing ", "
    artifact.'"""
    from timetable.views import generate_class_view

    blk = _insert_elective_block(
        db,
        grade="9",
        day=3,
        period=6,
        computer_teacher_id=1,
        bio_teacher_id=12,
        computer_room_id=7,
        bio_room_id=8,
    )
    _insert_assignment(
        db,
        teacher_id=1,
        class_section_id=7,
        day=3,
        period=6,
        subject_id=8,
        group_type="elective_block",
        block_id=blk,
    )
    _insert_assignment(
        db,
        teacher_id=12,
        class_section_id=8,
        day=3,
        period=6,
        subject_id=7,
        group_type="elective_block",
        block_id=blk,
    )
    rows = generate_class_view(db)
    row_9a = _row_by_class_section(rows, 7)
    assert row_9a.cells[6] == "Comp/Bilal, BIO/Sadia(3)"
    assert not row_9a.cells[6].startswith(",")
    assert not row_9a.cells[6].endswith(", ")
    assert not row_9a.cells[6].startswith(", ")


def test_generate_class_view_two_blocks_same_grade_different_days_both_render(db):
    """FEAT-020.md §6/§2.7: 'Two elective_blocks rows for the same grade at
    the same period on two different days ... both fragments render,
    uncombined, in day order — neither silently dropped.'"""
    from timetable.views import generate_class_view

    blk1 = _insert_elective_block(
        db,
        grade="9",
        day=2,
        period=6,
        computer_teacher_id=1,
        bio_teacher_id=12,
        computer_room_id=7,
        bio_room_id=8,
    )
    blk2 = _insert_elective_block(
        db,
        grade="9",
        day=3,
        period=6,
        computer_teacher_id=1,
        bio_teacher_id=2,
        computer_room_id=7,
        bio_room_id=8,
    )
    _insert_assignment(
        db,
        teacher_id=1,
        class_section_id=7,
        day=2,
        period=6,
        subject_id=8,
        group_type="elective_block",
        block_id=blk1,
    )
    _insert_assignment(
        db,
        teacher_id=12,
        class_section_id=8,
        day=2,
        period=6,
        subject_id=7,
        group_type="elective_block",
        block_id=blk1,
    )
    _insert_assignment(
        db,
        teacher_id=1,
        class_section_id=7,
        day=3,
        period=6,
        subject_id=8,
        group_type="elective_block",
        block_id=blk2,
    )
    _insert_assignment(
        db,
        teacher_id=2,
        class_section_id=8,
        day=3,
        period=6,
        subject_id=7,
        group_type="elective_block",
        block_id=blk2,
    )
    rows = generate_class_view(db)
    row_9a = _row_by_class_section(rows, 7)
    assert row_9a.cells[6] == "Comp/Bilal, BIO/Sadia(2), Comp/Bilal, BIO/Maryam(3)"


def test_generate_class_view_combined_ab_no_cross_section_merge(db):
    """FEAT-020.md §6/§2.8: 'combined_AB cell: each of the two sections
    independently renders its own correct full string, with no
    cross-section combination logic invoked.'"""
    from timetable.views import generate_class_view

    for d in DAYS:
        _insert_assignment(
            db,
            teacher_id=1,
            class_section_id=1,
            day=d,
            period=3,
            subject_id=8,
            group_type="combined_AB",
        )
        _insert_assignment(
            db,
            teacher_id=1,
            class_section_id=2,
            day=d,
            period=3,
            subject_id=8,
            group_type="combined_AB",
        )
    rows = generate_class_view(db)
    row_6a = _row_by_class_section(rows, 1)
    row_6b = _row_by_class_section(rows, 2)
    assert row_6a.cells[3] == "Comp/Bilal"
    assert row_6b.cells[3] == "Comp/Bilal"


def test_generate_class_view_orphaned_cell_renders_unassigned(db):
    """FEAT-020.md §6/§2.5/§4.4: sentinel-owned row -> class-view's
    teacher_short == literal "Unassigned"; 6-B's period-4 Islamiat slot
    orphaned to the sentinel renders "Isl/Unassigned"."""
    from timetable.views import generate_class_view

    for d in DAYS:
        _insert_assignment(
            db, teacher_id=0, class_section_id=2, day=d, period=4, subject_id=9
        )
    rows = generate_class_view(db)
    row = _row_by_class_section(rows, 2)
    assert row.cells[4] == "Isl/Unassigned"


def test_generate_class_view_fresh_db_all_cells_empty(db):
    """FEAT-020.md §6/§5.1: 'Fresh-DB boundary: all 18 rows present, every
    cell "".'"""
    from timetable.views import generate_class_view

    rows = generate_class_view(db)
    assert len(rows) == 18
    for row in rows:
        assert row.cells == _empty_cells()


# ---------------------------------------------------------------------------
# generate_teacher_view — FEAT-020.md §6 "generate_teacher_view" block
# ---------------------------------------------------------------------------


def test_generate_teacher_view_returns_27_rows_id_order(db):
    """FEAT-020.md §6/§2.6: 'Returns exactly 27 rows on the real seed
    (sentinel excluded) ... ordered by id ascending.'"""
    from timetable.views import generate_teacher_view, TeacherViewRow

    rows = generate_teacher_view(db)
    assert len(rows) == 27
    assert all(isinstance(r, TeacherViewRow) for r in rows)
    assert [r.teacher_id for r in rows] == list(range(1, 28))


def test_generate_teacher_view_excludes_sentinel(db):
    """FEAT-020.md §6/§2.5: sentinel (teacher_id=0) never appears as a
    generate_teacher_view row."""
    from timetable.views import generate_teacher_view

    rows = generate_teacher_view(db)
    assert 0 not in [r.teacher_id for r in rows]


def test_generate_teacher_view_excludes_inactive_teacher_with_zero_rows(db):
    """FEAT-020.md §6/§2.6: 'An inactive teacher (active=0) with zero
    remaining assignments (post-orphaning) does not appear in the returned
    list.'"""
    from timetable.views import generate_teacher_view

    db.execute("UPDATE teachers SET active = 0 WHERE id = 7")
    db.commit()
    rows = generate_teacher_view(db)
    assert 7 not in [r.teacher_id for r in rows]


def test_generate_teacher_view_includes_inactive_teacher_with_residual_rows(db):
    """FEAT-020.md §6/§2.6: 'An inactive teacher (active=0) with >=1
    remaining assignment row ... DOES appear in the returned list, with
    cells/weekly_total reflecting those real rows — not silently dropped.'"""
    from timetable.views import generate_teacher_view

    db.execute("UPDATE teachers SET active = 0 WHERE id = 7")
    db.commit()
    _insert_assignment(
        db, teacher_id=7, class_section_id=1, day=1, period=1, subject_id=9
    )
    rows = generate_teacher_view(db)
    assert 7 in [r.teacher_id for r in rows]
    row = _row_by_teacher(rows, 7)
    assert row.cells[1] == "Isl/6-A(1)"
    assert row.weekly_total == 1


def test_generate_teacher_view_multi_class_same_period_two_day_suffixed_groups(db):
    """FEAT-020.md §6/§2.2: 'A teacher covering two different class-sections
    at the same period on different days renders two explicitly
    day-suffixed groups, ordered by first day of appearance.'"""
    from timetable.views import generate_teacher_view

    for d in (1, 2):
        _insert_assignment(
            db, teacher_id=7, class_section_id=1, day=d, period=5, subject_id=9
        )
    for d in (3, 4, 5):
        _insert_assignment(
            db, teacher_id=7, class_section_id=4, day=d, period=5, subject_id=9
        )
    rows = generate_teacher_view(db)
    row = _row_by_teacher(rows, 7)
    assert row.cells[5] == "Isl/6-A(1,2), Isl/7-B(3,4,5)"


def test_generate_teacher_view_elective_block_shows_both_sections(db):
    """FEAT-020.md §6/§4.3/§2.7, amended by FEAT-102: an elective-block
    teacher cell still renders only that teacher's own SUBJECT, but names
    BOTH sections. Half of each section is in each room, so the Computer
    teacher teaches 9-A and 9-B, not just the section the row is filed under."""
    from timetable.views import generate_teacher_view

    blk = _insert_elective_block(
        db,
        grade="9",
        day=3,
        period=6,
        computer_teacher_id=1,
        bio_teacher_id=12,
        computer_room_id=7,
        bio_room_id=8,
    )
    _insert_assignment(
        db,
        teacher_id=1,
        class_section_id=7,
        day=3,
        period=6,
        subject_id=8,
        group_type="elective_block",
        block_id=blk,
    )
    _insert_assignment(
        db,
        teacher_id=12,
        class_section_id=8,
        day=3,
        period=6,
        subject_id=7,
        group_type="elective_block",
        block_id=blk,
    )
    rows = generate_teacher_view(db)
    bilal_row = _row_by_teacher(rows, 1)
    sadia_row = _row_by_teacher(rows, 12)
    assert bilal_row.cells[6] == "Comp/9-A,9-B(3)"
    assert sadia_row.cells[6] == "BIO/9-A,9-B(3)"


def test_generate_teacher_view_combined_ab_two_full_week_groups(db):
    """FEAT-020.md §6/§2.8: 'combined_AB teacher cell renders two full-week
    groups, each with an explicit (1,2,3,4,5) suffix — verified as the
    accepted, documented behavior, not patched to collapse into one
    group.'"""
    from timetable.views import generate_teacher_view

    for d in DAYS:
        _insert_assignment(
            db,
            teacher_id=1,
            class_section_id=1,
            day=d,
            period=3,
            subject_id=8,
            group_type="combined_AB",
        )
        _insert_assignment(
            db,
            teacher_id=1,
            class_section_id=2,
            day=d,
            period=3,
            subject_id=8,
            group_type="combined_AB",
        )
    rows = generate_teacher_view(db)
    bilal_row = _row_by_teacher(rows, 1)
    assert bilal_row.cells[3] == "Comp/6-A(1,2,3,4,5), Comp/6-B(1,2,3,4,5)"


def test_generate_teacher_view_weekly_total_matches_check_period_counts(db):
    """FEAT-020.md §6/§3: 'weekly_total for a given teacher ==
    SELECT COUNT(*) FROM assignments WHERE teacher_id = ? ... cross-checked
    against check_period_counts's own count for that same teacher.' Per
    FEAT-013.md §C.1/§C.4, check_period_counts's own count IS exactly that
    raw SQL COUNT(*) — asserted directly here rather than parsed out of a
    Violation's detail string."""
    from timetable.views import generate_teacher_view

    for d in DAYS:
        _insert_assignment(
            db,
            teacher_id=1,
            class_section_id=1,
            day=d,
            period=3,
            subject_id=8,
            group_type="combined_AB",
        )
        _insert_assignment(
            db,
            teacher_id=1,
            class_section_id=2,
            day=d,
            period=3,
            subject_id=8,
            group_type="combined_AB",
        )
    _insert_assignment(
        db,
        teacher_id=1,
        class_section_id=3,
        day=1,
        period=4,
        slot_type="tukra",
        custom_subject="Extra",
        custom_short="Extra",
    )
    raw_count = db.execute(
        "SELECT COUNT(*) FROM assignments WHERE teacher_id = 1"
    ).fetchone()[0]
    assert raw_count == 11

    rows = generate_teacher_view(db)
    bilal_row = _row_by_teacher(rows, 1)
    assert bilal_row.weekly_total == raw_count


def test_generate_teacher_view_daily_totals_sum_to_weekly_total(db):
    """FEAT-020.md §6/§3: 'daily_totals[d] for a given teacher sums, across
    d in 1..5, to exactly weekly_total (an internal consistency check).'"""
    from timetable.views import generate_teacher_view

    for d in DAYS:
        _insert_assignment(
            db,
            teacher_id=1,
            class_section_id=1,
            day=d,
            period=3,
            subject_id=8,
            group_type="combined_AB",
        )
        _insert_assignment(
            db,
            teacher_id=1,
            class_section_id=2,
            day=d,
            period=3,
            subject_id=8,
            group_type="combined_AB",
        )
    _insert_assignment(
        db,
        teacher_id=1,
        class_section_id=3,
        day=1,
        period=4,
        slot_type="tukra",
        custom_subject="Extra",
        custom_short="Extra",
    )
    rows = generate_teacher_view(db)
    bilal_row = _row_by_teacher(rows, 1)
    assert sum(bilal_row.daily_totals.values()) == bilal_row.weekly_total


def test_generate_teacher_view_fresh_db_all_totals_zero(db):
    """FEAT-020.md §6/§5.1: 'Fresh-DB boundary: all 27 rows present
    (sentinel excluded), every cell "", every total 0.'"""
    from timetable.views import generate_teacher_view

    rows = generate_teacher_view(db)
    assert len(rows) == 27
    for row in rows:
        assert row.cells == _empty_cells()
        assert row.weekly_total == 0
        assert row.daily_totals == {d: 0 for d in DAYS}


# ---------------------------------------------------------------------------
# Cross-view consistency — FEAT-020.md §6 "Cross-view consistency" block
# ---------------------------------------------------------------------------


def _build_cross_consistency_fixture(db):
    """One full-week regular cell, one tukra split, one elective block, one
    combined_AB pair, one inactive-but-still-assigned teacher, and one
    orphaned (sentinel-owned) row — the exact composite FEAT-020.md §6's
    cross-view consistency criterion specifies."""
    for d in DAYS:
        _insert_assignment(
            db, teacher_id=3, class_section_id=5, day=d, period=1, subject_id=3
        )
    for d in (1, 2):
        _insert_assignment(
            db,
            teacher_id=8,
            class_section_id=14,
            day=d,
            period=7,
            slot_type="tukra",
            subject_id=2,
        )
    for d in (3, 4, 5):
        _insert_assignment(
            db,
            teacher_id=8,
            class_section_id=14,
            day=d,
            period=7,
            slot_type="tukra",
            subject_id=15,
        )
    blk = _insert_elective_block(
        db,
        grade="9",
        day=3,
        period=6,
        computer_teacher_id=1,
        bio_teacher_id=12,
        computer_room_id=7,
        bio_room_id=8,
    )
    _insert_assignment(
        db,
        teacher_id=1,
        class_section_id=7,
        day=3,
        period=6,
        subject_id=8,
        group_type="elective_block",
        block_id=blk,
    )
    _insert_assignment(
        db,
        teacher_id=12,
        class_section_id=8,
        day=3,
        period=6,
        subject_id=7,
        group_type="elective_block",
        block_id=blk,
    )
    for d in DAYS:
        _insert_assignment(
            db,
            teacher_id=2,
            class_section_id=1,
            day=d,
            period=3,
            subject_id=8,
            group_type="combined_AB",
        )
        _insert_assignment(
            db,
            teacher_id=2,
            class_section_id=2,
            day=d,
            period=3,
            subject_id=8,
            group_type="combined_AB",
        )
    db.execute("UPDATE teachers SET active = 0 WHERE id = 7")
    db.commit()
    _insert_assignment(
        db, teacher_id=7, class_section_id=4, day=1, period=2, subject_id=9
    )
    # Full week (all 5 days), not a single day: the sibling test
    # test_generate_class_view_orphaned_cell_renders_unassigned already
    # establishes that the no-day-suffix "Isl/Unassigned" rendering this
    # fixture's own consumer asserts (§2.5/§4.4) requires full-week
    # coverage, per compress_days's unchanged, already-verified contract
    # (FEAT-010.md §2.5 step 4) — a single day would correctly render
    # "Isl/Unassigned(1)" instead. This was a fixture construction bug
    # (only day=1 was inserted), not an assertion change.
    for d in DAYS:
        _insert_assignment(
            db, teacher_id=0, class_section_id=6, day=d, period=4, subject_id=9
        )


def test_views_cross_consistency_every_non_sentinel_class_view_row_reachable_from_teacher_view(
    db,
):
    """FEAT-020.md §6: 'every non-sentinel-owned Assignment row (teacher_id
    != 0) that appears in generate_class_view's output also appears, in
    some form, in generate_teacher_view's output for its own teacher.'"""
    from timetable.views import generate_class_view, generate_teacher_view

    _build_cross_consistency_fixture(db)
    class_rows = generate_class_view(db)
    teacher_rows = generate_teacher_view(db)

    non_sentinel = db.execute(
        "SELECT DISTINCT teacher_id, class_section_id, subject_id, custom_short, period "
        "FROM assignments WHERE teacher_id != 0"
    ).fetchall()
    subjects_by_id = {
        r[0]: r[1] for r in db.execute("SELECT id, short_form FROM subjects")
    }
    class_names_by_id = {
        r[0]: r[1] for r in db.execute("SELECT id, name FROM class_sections")
    }

    for teacher_id, class_section_id, subject_id, custom_short, period in non_sentinel:
        label = subjects_by_id[subject_id] if subject_id is not None else custom_short
        class_cell = _row_by_class_section(class_rows, class_section_id).cells[period]
        assert label in class_cell

        teacher_row = _row_by_teacher(teacher_rows, teacher_id)
        teacher_cell = teacher_row.cells[period]
        assert label in teacher_cell
        assert class_names_by_id[class_section_id] in teacher_cell


def test_views_cross_consistency_every_teacher_view_row_reachable_from_class_view(db):
    """FEAT-020.md §6: 'The converse ... every Assignment row with
    teacher_id != 0 that appears in generate_teacher_view's output also
    appears, in some form, in generate_class_view's output for its own
    class-section.'"""
    from timetable.views import generate_class_view, generate_teacher_view

    _build_cross_consistency_fixture(db)
    class_rows = generate_class_view(db)
    teacher_rows = generate_teacher_view(db)

    non_sentinel = db.execute(
        "SELECT DISTINCT teacher_id, class_section_id, subject_id, custom_short, period "
        "FROM assignments WHERE teacher_id != 0"
    ).fetchall()
    subjects_by_id = {
        r[0]: r[1] for r in db.execute("SELECT id, short_form FROM subjects")
    }
    teacher_shorts_by_id = {
        r[0]: r[1] for r in db.execute("SELECT id, short_name FROM teachers")
    }

    for teacher_id, class_section_id, subject_id, custom_short, period in non_sentinel:
        label = subjects_by_id[subject_id] if subject_id is not None else custom_short
        teacher_cell = _row_by_teacher(teacher_rows, teacher_id).cells[period]
        assert label in teacher_cell

        class_cell = _row_by_class_section(class_rows, class_section_id).cells[period]
        assert label in class_cell
        assert teacher_shorts_by_id[teacher_id] in class_cell


def test_views_cross_consistency_sentinel_owned_row_has_no_teacher_view_counterpart(db):
    """FEAT-020.md §6: 'Sentinel-owned rows remain the one explicit,
    by-design exemption ... an orphaned row correctly appears in
    generate_class_view's output with no counterpart anywhere in
    generate_teacher_view's.'"""
    from timetable.views import generate_class_view, generate_teacher_view

    _build_cross_consistency_fixture(db)
    class_rows = generate_class_view(db)
    teacher_rows = generate_teacher_view(db)

    row_for_orphan = _row_by_class_section(class_rows, 6)
    assert row_for_orphan.cells[4] == "Isl/Unassigned"
    assert 0 not in [r.teacher_id for r in teacher_rows]


# ---------------------------------------------------------------------------
# §3 Edge Cases & Domain Rules — bullets not already covered by a §6-named
# test above (open cells, active-unscheduled, inactive-with-rows, empty
# period, no elective_blocks yet, counting rule, elective-only cell, and
# multi-block are all already covered by named tests above; the three
# remaining bullets get CLAUDE.md-convention names here).
# ---------------------------------------------------------------------------


def test_generate_teacher_view_active_unscheduled_teacher_all_empty_row(db):
    """FEAT-020.md §3: 'A teacher with every cell empty but active=1: valid
    and expected mid-build (a freshly added teacher via add_teacher ...)
    weekly_total=0, all seven cells entries "", all daily_totals entries 0.
    Not an error.'"""
    from timetable.views import generate_teacher_view

    for d in DAYS:
        _insert_assignment(
            db, teacher_id=3, class_section_id=1, day=d, period=2, subject_id=3
        )
    rows = generate_teacher_view(db)
    assert 7 in [r.teacher_id for r in rows]
    hassan_row = _row_by_teacher(rows, 7)
    assert hassan_row.cells == _empty_cells()
    assert hassan_row.weekly_total == 0
    assert hassan_row.daily_totals == {d: 0 for d in DAYS}


def test_generate_class_view_period_entirely_unfilled_renders_empty_string(db):
    """FEAT-020.md §3: 'A class-section with a period entirely unfilled
    across all 5 days: cells[period] == "", same as any other open cell —
    no special handling.'"""
    from timetable.views import generate_class_view

    _insert_assignment(
        db, teacher_id=3, class_section_id=1, day=1, period=1, subject_id=3
    )
    rows = generate_class_view(db)
    row = _row_by_class_section(rows, 2)
    assert row.cells[1] == ""


def test_generate_class_view_no_elective_blocks_ordinary_path_used(db):
    """FEAT-020.md §3: 'No elective_blocks rows exist yet (fresh seed,
    before P5's block editor runs): generate_class_view's elective-detection
    step simply finds no group_type=\\'elective_block\\' rows for any cell —
    every cell resolves via the ordinary §2.2/§2.3 path ... No error, no
    special fresh-state handling needed.'"""
    from timetable.views import generate_class_view

    block_count = db.execute("SELECT COUNT(*) FROM elective_blocks").fetchone()[0]
    assert block_count == 0

    for d in DAYS:
        _insert_assignment(
            db, teacher_id=3, class_section_id=1, day=d, period=2, subject_id=3
        )
    rows = generate_class_view(db)
    row = _row_by_class_section(rows, 1)
    assert row.cells[2] == "Math/Umair"
