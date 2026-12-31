"""RED-phase tests for FEAT-030 (the four export shape functions).

Every test here traces to a specific line in docs/specs/FEAT-030.md (cited
in each test's docstring) — §6 (Acceptance Criteria) or §3 (Edge Cases).
build_concise_teacher_shape, build_concise_class_shape,
build_detailed_class_shape, build_detailed_teacher_shape, and their
dataclasses do not exist yet (timetable/exports.py doesn't exist at all)
— every test in this file is expected to fail with
ImportError/ModuleNotFoundError until FEAT-030 is implemented. Imports are
function-local so pytest collection succeeds and each test fails
individually and visibly, rather than the whole module erroring out at
collection time.

Seed ids used throughout (tests/fixtures/test_seed.sql, verified against the
live DB — same ids tests/test_feat020.py already established, plus 10-A/
10-B confirmed here):
  Teachers: Bilal=1, Maryam=2, Umair=3, Zulfiqar=4, Haroon=5, Farida=6,
            Hassan=7, Irfan=8, Sadia=12
  Subjects: Urdu=2(Urdu), Maths=3(Math), Biology=7(BIO), Computer=8(Comp),
            Islamiat=9(Isl), Pakistan Studies=11(P.St), TJQ=13(TJQ)
  Class-sections: 6-A=1, 6-B=2, 9-A=7, 9-B=8, 10-A=9, 10-B=10
"""

import subprocess
import sys
from pathlib import Path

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


def _row_by_teacher(rows, teacher_id):
    return next(r for r in rows if r.teacher_id == teacher_id)


def _sheet_by_class_section(sheets, class_section_id):
    return next(s for s in sheets if s.class_section_id == class_section_id)


def _sheet_by_teacher(sheets, teacher_id):
    return next(s for s in sheets if s.teacher_id == teacher_id)


# ---------------------------------------------------------------------------
# Regression gate (§2.3/§6) — must hold before any new FEAT-030 behavior is
# meaningful. Imports from timetable.exports so it participates in this
# file's RED-phase ImportError set like every other test; once GREEN, the
# subprocess check is what actually proves _elective_pair_text's extraction
# left _elective_fragment's behavior byte-for-byte unchanged.
# ---------------------------------------------------------------------------


def test_feat020_suite_still_green_after_elective_pair_text_extraction():
    """FEAT-030.md §2.3/§6: all 29 tests in tests/test_feat020.py must pass
    unmodified after the _elective_pair_text extraction from
    _elective_fragment in timetable/views.py."""
    from timetable.exports import build_concise_teacher_shape  # noqa: F401

    project_root = Path(__file__).resolve().parent.parent
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "tests/test_feat020.py", "-q"],
        capture_output=True,
        text=True,
        cwd=project_root,
    )
    assert result.returncode == 0, result.stdout + result.stderr


# ---------------------------------------------------------------------------
# Shape structure and row-set/order — FEAT-030.md §6
# ---------------------------------------------------------------------------


def test_build_concise_teacher_shape_matches_generate_teacher_view_fields(db):
    """FEAT-030.md §6: ConciseTeacherRow.cells/weekly_total byte-identical
    to the corresponding TeacherViewRow fields for the same teacher."""
    from timetable.exports import build_concise_teacher_shape
    from timetable.views import generate_teacher_view

    rows = build_concise_teacher_shape(db)
    view_rows = generate_teacher_view(db)
    assert len(rows) == len(view_rows)
    for r, v in zip(rows, view_rows):
        assert r.teacher_id == v.teacher_id
        assert r.cells == v.cells
        assert r.weekly_total == v.weekly_total


def test_build_concise_class_shape_matches_generate_class_view_fields(db):
    """FEAT-030.md §6: ConciseClassRow.cells byte-identical to
    ClassViewRow.cells for the same section."""
    from timetable.exports import build_concise_class_shape
    from timetable.views import generate_class_view

    rows = build_concise_class_shape(db)
    view_rows = {v.class_section_id: v for v in generate_class_view(db)}
    assert len(rows) == len(view_rows)
    # Paired by id rather than by position: FEAT-098 §7 orders the export
    # 10 -> 1 to match the design samples, while generate_class_view keeps its
    # own order. The cells must still be byte-identical, which is what this
    # test is actually about.
    for r in rows:
        assert r.cells == view_rows[r.class_section_id].cells


def test_build_concise_teacher_shape_seq_and_order(db):
    """FEAT-030.md §2.6/§2.12/§6: 27 rows, seq 1-indexed, id-ascending
    order (no new ordering logic beyond generate_teacher_view's own)."""
    from timetable.exports import build_concise_teacher_shape

    rows = build_concise_teacher_shape(db)
    assert len(rows) == 27
    assert [r.seq for r in rows] == list(range(1, 28))
    assert [r.teacher_id for r in rows] == list(range(1, 28))


def test_build_concise_class_shape_seq_and_order(db):
    """FEAT-030.md §2.7/§2.12/§6, amended by FEAT-098 §7: 18 rows, seq
    1-indexed, and now ordered 10 -> 1 with the samples' long class names.

    The old expectation ("1", "2-A", … ascending) pinned behaviour the design
    samples deliberately changed — their own subtitle reads "ONE ROW PER CLASS,
    CLASS 10 TO CLASS 1".
    """
    from timetable.exports import build_concise_class_shape

    rows = build_concise_class_shape(db)
    assert len(rows) == 18
    assert [r.seq for r in rows] == list(range(1, 19))
    assert rows[0].name == "Class 10 - Section A"
    assert rows[-1].name == "Class 1"
    grades = [int("".join(c for c in r.name if c.isdigit())) for r in rows]
    assert grades == sorted(grades, reverse=True)


def test_build_detailed_class_shape_split_regular_no_special_casing(db):
    """FEAT-030.md §4.1: 10-A's period-4 split-regular slot (P.St/Zulfiqar
    days 1-3, TJQ/Haroon days 4-5) renders correctly per day, no day
    suffix, zero special-casing — the "falls out for free" claim."""
    from timetable.exports import build_detailed_class_shape

    for d in (1, 2, 3):
        _insert_assignment(
            db, teacher_id=4, class_section_id=9, day=d, period=4, subject_id=11
        )
    for d in (4, 5):
        _insert_assignment(
            db, teacher_id=5, class_section_id=9, day=d, period=4, subject_id=13
        )

    sheets = build_detailed_class_shape(db)
    sheet = _sheet_by_class_section(sheets, 9)
    assert sheet.grid[4][1] == "P.St/Zulfiqar"
    assert sheet.grid[4][2] == "P.St/Zulfiqar"
    assert sheet.grid[4][3] == "P.St/Zulfiqar"
    assert sheet.grid[4][4] == "TJQ/Haroon"
    assert sheet.grid[4][5] == "TJQ/Haroon"


def test_build_detailed_class_shape_elective_block_combined_no_day_suffix(db):
    """FEAT-030.md §4.2: elective block cell, both sections render the
    identical combined string, Computer-before-Biology, no day suffix."""
    from timetable.exports import build_detailed_class_shape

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

    sheets = build_detailed_class_shape(db)
    sheet_9a = _sheet_by_class_section(sheets, 7)
    sheet_9b = _sheet_by_class_section(sheets, 8)
    expected = "Comp/Bilal, BIO/Sadia"
    assert sheet_9a.grid[6][3] == expected
    assert sheet_9b.grid[6][3] == expected


def test_build_detailed_class_shape_malformed_double_booked_cell_renders_both(db):
    """FEAT-030.md §2.4/§3/§6: a malformed double-booked cell (two
    ordinary rows, same class_section/day/period — a conservation-
    invariant violation, not this spec's job to catch) renders both,
    joined, teacher_id ASC order, never crashes. Fixture and expected
    string derived directly from §2.4's documented algorithm; not quoted
    from the spec, since none is given there."""
    from timetable.exports import build_detailed_class_shape

    _insert_assignment(
        db, teacher_id=6, class_section_id=1, day=1, period=1, subject_id=9
    )
    _insert_assignment(
        db, teacher_id=3, class_section_id=1, day=1, period=1, subject_id=3
    )

    sheets = build_detailed_class_shape(db)
    sheet = _sheet_by_class_section(sheets, 1)
    assert sheet.grid[1][1] == "Math/Umair, Isl/Farida"


def test_build_detailed_class_shape_orphaned_cell_renders_unassigned(db):
    """FEAT-030.md §3: sentinel-owned row renders '{label}/Unassigned',
    reusing FEAT-020's _teacher_short sentinel handling verbatim."""
    from timetable.exports import build_detailed_class_shape

    _insert_assignment(
        db, teacher_id=0, class_section_id=2, day=1, period=4, subject_id=9
    )

    sheets = build_detailed_class_shape(db)
    sheet = _sheet_by_class_section(sheets, 2)
    assert sheet.grid[4][1] == "Isl/Unassigned"


def test_build_detailed_class_shape_combined_ab_renders_single_fragment_no_join(db):
    """FEAT-030.md §3: combined_AB's two rows live on different
    class_sections, so a single section's own per-day cell has at most one
    ordinary row -- no class-axis join needed, unlike the teacher axis
    (§2.5). Named here since §6's list doesn't give this negative claim
    its own test, per CLAUDE.md convention for un-named §3 bullets."""
    from timetable.exports import build_detailed_class_shape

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

    sheets = build_detailed_class_shape(db)
    sheet_6a = _sheet_by_class_section(sheets, 1)
    sheet_6b = _sheet_by_class_section(sheets, 2)
    assert sheet_6a.grid[3][1] == "Comp/Bilal"
    assert sheet_6b.grid[3][1] == "Comp/Bilal"


def test_build_detailed_class_shape_multiple_elective_blocks_different_days_both_render(
    db,
):
    """FEAT-030.md §3: multiple elective_blocks for the same grade on
    different days is trivial in a per-day grid -- each day independently
    shows its own block's combined text, no merge logic needed. Named here
    since §6's list doesn't give this its own test either."""
    from timetable.exports import build_detailed_class_shape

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

    sheets = build_detailed_class_shape(db)
    sheet_9a = _sheet_by_class_section(sheets, 7)
    assert sheet_9a.grid[6][2] == "Comp/Bilal, BIO/Sadia"
    assert sheet_9a.grid[6][3] == "Comp/Bilal, BIO/Maryam"


# ---------------------------------------------------------------------------
# Detailed-teacher cell resolution — FEAT-030.md §2.5, the load-bearing new join
# ---------------------------------------------------------------------------


def test_build_detailed_teacher_shape_combined_ab_same_day_joined_no_day_suffix(db):
    """FEAT-030.md §4.3/§2.5/§6: combined_AB same-day cell joins both
    fragments, class_section_id ASC order, no day suffix -- the one
    genuinely new, mutation-check-worthy behavior this spec adds."""
    from timetable.exports import build_detailed_teacher_shape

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

    sheets = build_detailed_teacher_shape(db)
    bilal = _sheet_by_teacher(sheets, 1)
    assert bilal.grid[1][3] == "Comp/6-A, Comp/6-B"


def test_build_detailed_teacher_shape_elective_block_shows_both_sections(db):
    """FEAT-030.md §4.2/§2.5, amended by FEAT-102: the teacher's own subject
    only, no day suffix, naming both sections the split period serves."""
    from timetable.exports import build_detailed_teacher_shape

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

    sheets = build_detailed_teacher_shape(db)
    bilal = _sheet_by_teacher(sheets, 1)
    sadia = _sheet_by_teacher(sheets, 12)
    assert bilal.grid[3][6] == "Comp/9-A,9-B"
    assert sadia.grid[3][6] == "BIO/9-A,9-B"


def test_build_detailed_teacher_shape_split_regular_cell(db):
    """FEAT-030.md §6: teacher-axis split-regular cell, asserted for
    symmetry with the class-axis case (§4.1) — reuses the same 10-A
    period-4 fixture; no fixture/expected string given in the spec itself
    for this specific test, derived directly from §2.5's documented
    single-row-per-day algorithm."""
    from timetable.exports import build_detailed_teacher_shape

    for d in (1, 2, 3):
        _insert_assignment(
            db, teacher_id=4, class_section_id=9, day=d, period=4, subject_id=11
        )
    for d in (4, 5):
        _insert_assignment(
            db, teacher_id=5, class_section_id=9, day=d, period=4, subject_id=13
        )

    sheets = build_detailed_teacher_shape(db)
    zulfiqar = _sheet_by_teacher(sheets, 4)
    haroon = _sheet_by_teacher(sheets, 5)
    assert zulfiqar.grid[1][4] == "P.St/10-A"
    assert haroon.grid[4][4] == "TJQ/10-A"


# ---------------------------------------------------------------------------
# "Name+designation" formatting — FEAT-030.md §2.10
# ---------------------------------------------------------------------------


def test_format_name_and_designation_seed_anomaly_no_double_comma(db):
    """FEAT-030.md §2.10/§4.4: teacher id=1's real, comma-bearing
    full_name renders via parentheses, not a comma -- no double-comma
    artifact on the very first real row of any export."""
    from timetable.exports import build_concise_teacher_shape

    rows = build_concise_teacher_shape(db)
    bilal = _row_by_teacher(rows, 1)
    assert bilal.name_and_designation == "Mr. Muhammad Bilal, C/Ins (CST)"


def test_format_name_and_designation_none_designation_falls_back_to_full_name(db):
    """FEAT-030.md §2.10: designation is None -> bare full_name, no
    trailing empty parentheses."""
    from timetable.exports import build_concise_teacher_shape

    db.execute("UPDATE teachers SET designation = NULL WHERE id = 3")
    db.commit()

    rows = build_concise_teacher_shape(db)
    umair = _row_by_teacher(rows, 3)
    assert umair.name_and_designation == "Mr. Umair Ahmed"


# ---------------------------------------------------------------------------
# Cross-format consistency — FEAT-030.md §5.2, §2.11
# ---------------------------------------------------------------------------


def test_weekly_total_matches_between_concise_and_detailed_teacher_shapes(db):
    """FEAT-030.md §5.2: weekly_total is identical between concise and
    detailed teacher shapes for the same teacher, guaranteed by
    construction (both reuse generate_teacher_view's same field)."""
    from timetable.exports import (
        build_concise_teacher_shape,
        build_detailed_teacher_shape,
    )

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

    concise = build_concise_teacher_shape(db)
    detailed = build_detailed_teacher_shape(db)
    for c, d_ in zip(concise, detailed):
        assert c.weekly_total == d_.weekly_total


def test_heading_matches_name_and_designation_between_detailed_and_concise_teacher_shapes(
    db,
):
    """FEAT-030.md §2.11, amended by FEAT-098 §7: the detailed heading still
    uses the identical name_and_designation, and now appends the weekly load
    the design samples show under each teacher's name.

    Asserted as a prefix rather than equality: the old exact match pinned a
    heading the samples deliberately extend.
    """
    from timetable.exports import (
        build_concise_teacher_shape,
        build_detailed_teacher_shape,
    )

    concise = build_concise_teacher_shape(db)
    detailed = build_detailed_teacher_shape(db)
    for c, d_ in zip(concise, detailed):
        assert d_.heading.startswith(c.name_and_designation)
        assert "periods/week" in d_.heading


# ---------------------------------------------------------------------------
# Inactive-with-residual-rows anomaly — FEAT-030.md §2.13
# ---------------------------------------------------------------------------


def test_build_detailed_teacher_shape_includes_inactive_with_residual_rows(db):
    """FEAT-030.md §2.13/§6: inactive-but-still-assigned teacher appears,
    unfiltered, in build_detailed_teacher_shape."""
    from timetable.exports import build_detailed_teacher_shape

    db.execute("UPDATE teachers SET active = 0 WHERE id = 7")
    db.commit()
    _insert_assignment(
        db, teacher_id=7, class_section_id=1, day=1, period=1, subject_id=9
    )

    sheets = build_detailed_teacher_shape(db)
    assert 7 in [s.teacher_id for s in sheets]
    hassan = _sheet_by_teacher(sheets, 7)
    assert hassan.grid[1][1] == "Isl/6-A"


def test_build_concise_teacher_shape_includes_inactive_with_residual_rows(db):
    """FEAT-030.md §2.13/§6: inactive-but-still-assigned teacher appears,
    unfiltered, in build_concise_teacher_shape too -- both teacher-facing
    shapes, not just the detailed one."""
    from timetable.exports import build_concise_teacher_shape

    db.execute("UPDATE teachers SET active = 0 WHERE id = 7")
    db.commit()
    _insert_assignment(
        db, teacher_id=7, class_section_id=1, day=1, period=1, subject_id=9
    )

    rows = build_concise_teacher_shape(db)
    assert 7 in [r.teacher_id for r in rows]
    hassan = _row_by_teacher(rows, 7)
    assert hassan.weekly_total == 1


# ---------------------------------------------------------------------------
# Fresh-DB boundary — FEAT-030.md §5.1
# ---------------------------------------------------------------------------


def test_all_four_shapes_fresh_db_boundary(db):
    """FEAT-030.md §5.1: fresh DB, all four shapes return correct
    row/sheet counts; every cell "" across all four; every total field 0
    in the two shapes that have one (ConciseTeacherRow, DetailedTeacherSheet)."""
    from timetable.exports import (
        build_concise_class_shape,
        build_concise_teacher_shape,
        build_detailed_class_shape,
        build_detailed_teacher_shape,
    )

    concise_teachers = build_concise_teacher_shape(db)
    concise_classes = build_concise_class_shape(db)
    detailed_classes = build_detailed_class_shape(db)
    detailed_teachers = build_detailed_teacher_shape(db)

    assert len(concise_teachers) == 27
    assert len(concise_classes) == 18
    assert len(detailed_classes) == 18
    assert len(detailed_teachers) == 27

    for r in concise_teachers:
        assert r.cells == _empty_cells()
        assert r.weekly_total == 0
    for r in concise_classes:
        assert r.cells == _empty_cells()
    for s in detailed_classes:
        assert all(s.grid[p][d] == "" for p in PERIODS for d in DAYS)
    for s in detailed_teachers:
        assert all(s.grid[d][p] == "" for d in DAYS for p in PERIODS)
        assert s.weekly_total == 0
        assert s.daily_totals == {d: 0 for d in DAYS}
