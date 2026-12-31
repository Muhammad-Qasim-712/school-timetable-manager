"""FEAT-101 — the diary timetable, the fifth export.

The design reference is a hand-made printout: per class, one line per
(teacher, subject, period), the sections of a grade side by side. These tests
run on the synthetic fixture roster (tests/fixtures/test_seed.sql), never the
real one.
"""

import csv

import openpyxl
import pytest

from timetable.exports import (
    DIARY_HEADERS,
    _diary_teacher_name,
    build_diary_shape,
    export_selected,
)

# Fixture ids (tests/fixtures/test_seed.sql).
CLASS_10A, CLASS_10B, CLASS_1, CLASS_3 = 9, 10, 15, 18
MATHS, URDU, BIOLOGY, COMPUTER = 3, 2, 7, 8


def _insert(db, teacher, cs, day, period, subject, **kw):
    db.execute(
        "INSERT INTO assignments (teacher_id, class_section_id, day, period, "
        "slot_type, subject_id, custom_subject, custom_short, group_type, block_id) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            teacher,
            cs,
            day,
            period,
            kw.get("slot_type", "regular"),
            subject,
            kw.get("custom_subject"),
            kw.get("custom_short"),
            kw.get("group_type", "single"),
            kw.get("block_id"),
        ),
    )


def _block(db, class_section_id):
    return next(
        b for b in build_diary_shape(db) if b.class_section_id == class_section_id
    )


def _entries(block):
    return [(e.teacher_name, e.subject, e.period) for e in block.entries]


# ---------------------------------------------------------------------------
# Teacher name: whole name, designation removed
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "full_name, designation, expected",
    [
        ("Mr.Waleed Maqsood, SST", "SST", "Mr.Waleed Maqsood"),
        ("Mrs. Naila Raheem, (SST)", "SST", "Mrs. Naila Raheem"),
        ("Muhammad Javaid Ali (SST)", "SST", "Muhammad Javaid Ali"),
        ("Mrs. Rukhsar Bukhari EST", "EST", "Mrs. Rukhsar Bukhari"),
        ("Mr.Omar Mahmood lab Asst", "Lab Asst", "Mr.Omar Mahmood"),
        ("Mr.Aziz lab attendant", "Lab Attendant", "Mr.Aziz"),
        ("Mrs.Sana Rauf Vice Principal", "Vice Principal", "Mrs.Sana Rauf"),
        ("MS Sadia (Intern)", "Intern", "MS Sadia"),
        ("Mr.Haroon Baig H/T", "H/T", "Mr.Haroon Baig"),
        ("Miss Robina Yousaf", None, "Miss Robina Yousaf"),
    ],
)
def test_diary_teacher_name_strips_each_designation_form(
    full_name, designation, expected
):
    assert _diary_teacher_name(full_name, designation) == expected


def test_diary_teacher_name_unknown_designation_left_unchanged():
    # Designation spelt differently from the name's own suffix: never mangle.
    assert (
        _diary_teacher_name("Mr. Muhammad Bilal, C/Ins", "CST")
        == "Mr. Muhammad Bilal, C/Ins"
    )


def test_diary_teacher_name_designation_that_is_the_whole_name_is_kept():
    assert _diary_teacher_name("Intern", "Intern") == "Intern"


# ---------------------------------------------------------------------------
# Shape
# ---------------------------------------------------------------------------


def test_build_diary_shape_orders_grade_ten_to_one(db):
    headings = [b.heading for b in build_diary_shape(db)]
    assert headings[:2] == ["Timetable for Class 10 A", "Timetable for Class 10 B"]
    assert headings[-1] == "Timetable for Class 1"
    assert "Timetable for Class 3" in headings
    assert len(headings) == 18


def test_build_diary_shape_full_week_subject_has_no_day_suffix(db):
    for day in range(1, 6):
        _insert(db, 3, CLASS_10A, day, 4, MATHS)
    assert _entries(_block(db, CLASS_10A)) == [("Mr. Umair Ahmed", "Maths", 4)]


def test_build_diary_shape_uses_canonical_subject_names(db):
    for day in range(1, 6):
        _insert(db, 3, CLASS_10A, day, 1, 4)  # General Science, short G.Sc
    assert _entries(_block(db, CLASS_10A))[0][1] == "General Science"


def test_build_diary_shape_day_split_lists_one_row_per_part_with_days(db):
    for day in (1, 2, 3):
        _insert(db, 4, CLASS_10A, day, 3, 11)  # Pakistan Studies
    for day in (4, 5):
        _insert(db, 5, CLASS_10A, day, 3, 13)  # TJQ
    assert _entries(_block(db, CLASS_10A)) == [
        ("Mr. Zulfiqar Hussein", "Pakistan Studies (1,2,3)", 3),
        ("Mr. Haroon Ali", "TJQ (Tarjum-tul-Quran) (4,5)", 3),
    ]


def test_build_diary_shape_entries_follow_period_order(db):
    _insert(db, 3, CLASS_1, 1, 7, MATHS)
    _insert(db, 2, CLASS_1, 1, 2, URDU)
    assert [e.period for e in _block(db, CLASS_1).entries] == [2, 7]


def test_build_diary_shape_custom_tukra_uses_custom_subject(db):
    _insert(
        db,
        2,
        CLASS_1,
        2,
        6,
        None,
        slot_type="tukra",
        custom_subject="Drawing",
        custom_short="Draw",
    )
    assert _entries(_block(db, CLASS_1)) == [("Ms. Maryam Khan", "Drawing (2)", 6)]


def test_build_diary_shape_unassigned_teacher_reads_unassigned(db):
    for day in range(1, 6):
        _insert(db, 0, CLASS_10B, day, 2, URDU)
    assert _entries(_block(db, CLASS_10B)) == [("Unassigned", "Urdu", 2)]


def test_build_diary_shape_empty_period_produces_no_row(db):
    assert _block(db, CLASS_10A).entries == []


def test_build_diary_shape_elective_lists_both_subjects_in_both_sections(db):
    for day in range(1, 6):
        db.execute(
            "INSERT INTO elective_blocks (id, grade, day, period, "
            "computer_teacher_id, bio_teacher_id, computer_room_id, bio_room_id) "
            "VALUES (?, '10', ?, 2, 1, 2, ?, ?)",
            (day, day, CLASS_10A, CLASS_10B),
        )
        _insert(
            db,
            1,
            CLASS_10A,
            day,
            2,
            COMPUTER,
            group_type="elective_block",
            block_id=day,
        )
        _insert(
            db, 2, CLASS_10B, day, 2, BIOLOGY, group_type="elective_block", block_id=day
        )
    expected = [
        ("Mr. Muhammad Bilal, C/Ins", "Computer", 2),
        ("Ms. Maryam Khan", "Biology", 2),
    ]
    assert _entries(_block(db, CLASS_10A)) == expected
    assert _entries(_block(db, CLASS_10B)) == expected


def test_build_diary_shape_accounts_for_every_assignment(golden_timetable_db):
    """Conservation cross-check: every assignment row is one day of exactly
    one entry, except elective rows, which each class of the block lists."""
    db = golden_timetable_db
    covered = 0
    for block in build_diary_shape(db):
        for entry in block.entries:
            suffix = entry.subject.rsplit(" (", 1)
            days = suffix[1].rstrip(")").split(",") if len(suffix) == 2 else None
            is_days = days is not None and all(d.isdigit() for d in days)
            covered += len(days) if is_days else 5
    (total,) = db.execute("SELECT COUNT(*) FROM assignments").fetchone()
    (elective,) = db.execute(
        "SELECT COUNT(*) FROM assignments WHERE group_type = 'elective_block'"
    ).fetchone()
    # Each elective row appears in its own class and in the partner class.
    assert covered == total + elective


# ---------------------------------------------------------------------------
# Writers
# ---------------------------------------------------------------------------


def _export(db, tmp_path, fmt, **kw):
    return export_selected(db, tmp_path, ["diary"], [fmt], **kw)[f"diary_{fmt}"]


def test_diary_to_xlsx_pairs_sections_side_by_side(golden_timetable_db, tmp_path):
    path = _export(golden_timetable_db, tmp_path, "xlsx")
    assert path.name == "diary_timetable.xlsx"
    ws = openpyxl.load_workbook(path).active

    assert ws["A1"].value == "Timetable for Class 10 A"
    assert ws["E1"].value == "Timetable for Class 10 B"
    assert tuple(ws.cell(row=2, column=c).value for c in (1, 2, 3)) == DIARY_HEADERS
    assert tuple(ws.cell(row=2, column=c).value for c in (5, 6, 7)) == DIARY_HEADERS
    assert {"A1:C1", "E1:G1"} <= {str(r) for r in ws.merged_cells.ranges}
    assert ws["A1"].fill.fgColor.rgb.endswith("FCE4D6")
    assert ws["A2"].fill.fgColor.rgb.endswith("DDEBF7")
    assert ws.column_dimensions["A"].width == 24
    assert ws.column_dimensions["D"].width == 4
    assert ws["C3"].value in {"I", "II", "III", "IV", "V", "VI", "VII"}

    single = [
        c
        for c in ws["A"]
        if c.value in ("Timetable for Class 1", "Timetable for Class 3")
    ]
    assert len(single) == 2
    for cell in single:
        assert ws.cell(row=cell.row, column=5).value is None


def test_diary_to_xlsx_session_line_shifts_blocks_down(golden_timetable_db, tmp_path):
    ws = openpyxl.load_workbook(
        _export(golden_timetable_db, tmp_path, "xlsx", session="2026-27")
    ).active
    assert "2026-27" in ws["A1"].value
    assert ws["A3"].value == "Timetable for Class 10 A"


def test_diary_to_csv_flat_columns(golden_timetable_db, tmp_path):
    path = _export(golden_timetable_db, tmp_path, "csv")
    with path.open(encoding="utf-8", newline="") as f:
        rows = list(csv.reader(f))
    assert rows[0] == ["Class", *DIARY_HEADERS]
    assert rows[1][0] == "Class 10 A"
    expected = sum(len(b.entries) for b in build_diary_shape(golden_timetable_db))
    assert len(rows) - 1 == expected


def test_diary_to_pdf_writes_a_portrait_pdf(golden_timetable_db, tmp_path):
    from pypdf import PdfReader

    path = _export(golden_timetable_db, tmp_path, "pdf")
    reader = PdfReader(str(path))
    assert path.name == "diary_timetable.pdf"
    box = reader.pages[0].mediabox
    assert (round(box.width), round(box.height)) == (595, 842)
    text = "".join(page.extract_text() for page in reader.pages)
    assert "Timetable for Class 10 A" in text
    assert "Timetable for Class 1" in text


def test_export_screen_lists_diary():
    from timetable.ui.export_screen import _TYPES

    assert "diary" in dict(_TYPES)
