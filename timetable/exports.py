"""Data-shaping functions and writers for the four export formats.

No Flet imports anywhere in this module (CLAUDE.md law 4.2) — the four
build_* shape functions (FEAT-030.md) are pure formatting/query logic;
to_xlsx/to_csv/to_pdf/export_all (FEAT-031.md) are the file-I/O writers,
still Flet-free, directly callable ahead of FEAT-055's UI wiring.
"""

import sqlite3
import zipfile
from dataclasses import dataclass
from pathlib import Path
from collections.abc import Sequence
from typing import Literal, Optional

import pandas as pd
import reportlab
from openpyxl.cell.cell import MergedCell
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.worksheet.pagebreak import Break
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    KeepTogether,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from timetable.views import (
    DAYS,
    PERIODS,
    SENTINEL_TEACHER_ID,
    _elective_pair_text,
    _fetch_class_names_by_id,
    _fetch_subjects_by_id,
    _fetch_teachers_by_id,
    _resolve_label,
    _teacher_short,
    elective_rooms_label,
    generate_class_view,
    generate_teacher_view,
)


@dataclass
class ConciseTeacherRow:
    """SPEC.md §6 format 1. See FEAT-030.md §2.1."""

    seq: int  # S.#, 1-indexed row position
    teacher_id: int
    name_and_designation: str  # see §2.10
    cells: dict[int, str]  # period -> TeacherViewRow.cells value, verbatim
    weekly_total: int  # TeacherViewRow.weekly_total, verbatim


@dataclass
class ConciseClassRow:
    """SPEC.md §6 format 2. See FEAT-030.md §2.1."""

    seq: int
    class_section_id: int
    name: str  # class_sections.name, e.g. "10-A"
    cells: dict[int, str]  # period -> ClassViewRow.cells value, verbatim


@dataclass
class DetailedClassSheet:
    """SPEC.md §6 format 3. See FEAT-030.md §2.1."""

    class_section_id: int
    heading: str  # class_sections.name (SPEC.md §6: "heading = class name")
    grid: dict[int, dict[int, str]]  # period -> day -> text, "" if open (period-major)


@dataclass
class DetailedTeacherSheet:
    """SPEC.md §6 format 4. See FEAT-030.md §2.1."""

    teacher_id: int
    heading: str  # name_and_designation, same format as §2.10
    grid: dict[int, dict[int, str]]  # day -> period -> text, "" if open (day-major)
    daily_totals: dict[int, int]  # TeacherViewRow.daily_totals, verbatim
    weekly_total: int  # TeacherViewRow.weekly_total, verbatim


@dataclass
class DiaryEntry:
    """One line of a diary block. See FEAT-101.md §2."""

    teacher_name: str  # full name, designation stripped; "Unassigned" for id 0
    subject: str  # "Maths", or "Maths (1,2)" when it runs only on those days
    period: int


@dataclass
class DiaryClassBlock:
    """One class's block in the diary export. See FEAT-101.md §2."""

    class_section_id: int
    grade: int
    heading: str  # "Timetable for Class 10 A" / "Timetable for Class 1"
    entries: list[DiaryEntry]


def _format_name_and_designation(full_name: str, designation: Optional[str]) -> str:
    """FEAT-030.md §2.10. Shared by concise-teacher's own column and
    detailed-teacher's heading (§2.11) — computed once, not duplicated."""
    if designation is None:
        return full_name
    return f"{full_name} ({designation})"


def _detailed_class_cell(
    db: sqlite3.Connection,
    class_section_id: int,
    day: int,
    period: int,
    subjects_by_id: dict[int, str],
    teachers_by_id: dict[int, str],
) -> str:
    """FEAT-030.md §2.4."""
    ordinary = db.execute(
        """SELECT teacher_id, subject_id, custom_short FROM assignments
           WHERE class_section_id = ? AND day = ? AND period = ?
             AND group_type != 'elective_block'
           ORDER BY teacher_id ASC""",
        (class_section_id, day, period),
    ).fetchall()
    ordinary_parts = [
        f"{_resolve_label(subject_id, custom_short, subjects_by_id)}/{_teacher_short(teacher_id, teachers_by_id)}"
        for teacher_id, subject_id, custom_short in ordinary
    ]

    (block_id,) = db.execute(
        """SELECT block_id FROM assignments
           WHERE class_section_id = ? AND day = ? AND period = ?
             AND group_type = 'elective_block' LIMIT 1""",
        (class_section_id, day, period),
    ).fetchone() or (None,)
    elective_parts = (
        [_elective_pair_text(db, block_id, subjects_by_id, teachers_by_id)]
        if block_id
        else []
    )

    return ", ".join(ordinary_parts + elective_parts)


def _detailed_teacher_cell(
    db: sqlite3.Connection,
    teacher_id: int,
    day: int,
    period: int,
    subjects_by_id: dict[int, str],
    class_names_by_id: dict[int, str],
) -> str:
    """FEAT-030.md §2.5 — the one genuinely new join (combined_AB same-day
    multi-row cell on the teacher axis)."""
    rows = db.execute(
        """SELECT class_section_id, subject_id, custom_short, block_id FROM assignments
           WHERE teacher_id = ? AND day = ? AND period = ?
           ORDER BY class_section_id ASC""",
        (teacher_id, day, period),
    ).fetchall()
    # A Comp/Bio teacher teaches half of BOTH sections (FEAT-102).
    parts = [
        f"{_resolve_label(subject_id, custom_short, subjects_by_id)}/"
        + (
            elective_rooms_label(db, block_id, class_names_by_id)
            if block_id
            else class_names_by_id[class_section_id]
        )
        for class_section_id, subject_id, custom_short, block_id in rows
    ]
    return ", ".join(parts)


def build_concise_teacher_shape(db: sqlite3.Connection) -> list[ConciseTeacherRow]:
    """SPEC.md §6 format 1. Thin wrapper over generate_teacher_view (FEAT-020,
    §2.6's row-set/order already resolved there — no new logic here beyond
    S.# and the Name+designation concatenation, §2.10)."""
    rows = generate_teacher_view(db)
    return [
        ConciseTeacherRow(
            seq=i,
            teacher_id=r.teacher_id,
            name_and_designation=_format_name_and_designation(
                r.full_name, r.designation
            ),
            cells=r.cells,
            weekly_total=r.weekly_total,
        )
        for i, r in enumerate(rows, start=1)
    ]


def _sample_class_name(name: str) -> str:
    """The samples' own naming: "10-A" becomes "Class 10 - Section A".

    Purely presentational — class_sections.name is untouched, and every screen
    still shows the short form. Only the exported documents change (FEAT-098
    §7).
    """
    raw = name.strip()
    grade = "".join(c for c in raw if c.isdigit())
    section = "".join(c for c in raw if c.isalpha())
    if not grade:
        return raw
    if not section:
        return f"Class {grade}"
    return f"Class {grade} - Section {section}"


def _class_sort_key(name: str) -> tuple:
    """Descending by grade, then by section — the sample's subtitle says
    "ONE ROW PER CLASS, CLASS 10 TO CLASS 1"."""
    grade = "".join(c for c in name if c.isdigit())
    section = "".join(c for c in name if c.isalpha())
    return (-int(grade or 0), section)


def build_concise_class_shape(db: sqlite3.Connection) -> list[ConciseClassRow]:
    """SPEC.md §6 format 2. Thin wrapper over generate_class_view (FEAT-020,
    §2.4's row-set/order already resolved there) — adds only S.#."""
    rows = sorted(generate_class_view(db), key=lambda r: _class_sort_key(r.name))
    return [
        ConciseClassRow(
            seq=i,
            class_section_id=r.class_section_id,
            name=_sample_class_name(r.name),
            cells=r.cells,
        )
        for i, r in enumerate(rows, start=1)
    ]


def build_detailed_class_shape(db: sqlite3.Connection) -> list[DetailedClassSheet]:
    """SPEC.md §6 format 3, amended by FEAT-098 §7.

    Grids are still built fresh per §2.2/§2.4, never from ClassViewRow.cells.
    The ORDER BY is now DESCENDING by grade: the design sample's page 1 is
    "Class 10 - Section A" and page 2 "Class 3 - Section A", so the detailed
    export runs 10 -> 1 exactly as the concise one does. The spec's §7 table
    named only the concise builder; reading the detailed sample during the
    build showed it applies to both.
    """
    subjects_by_id = _fetch_subjects_by_id(db)
    teachers_by_id = _fetch_teachers_by_id(db)
    sections = db.execute(
        """SELECT id, name FROM class_sections
           ORDER BY CAST(grade AS INTEGER) DESC, (section IS NOT NULL) ASC, section ASC"""
    ).fetchall()
    sheets = []
    for class_section_id, name in sections:
        grid = {
            period: {
                day: _detailed_class_cell(
                    db, class_section_id, day, period, subjects_by_id, teachers_by_id
                )
                for day in DAYS
            }
            for period in PERIODS
        }
        sheets.append(
            DetailedClassSheet(
                class_section_id=class_section_id,
                heading=_sample_class_name(name),
                grid=grid,
            )
        )
    return sheets


def build_detailed_teacher_shape(db: sqlite3.Connection) -> list[DetailedTeacherSheet]:
    """SPEC.md §6 format 4. Same teacher row-set/order/totals as
    generate_teacher_view (FEAT-020.md §2.6, reused directly — weekly_total/
    daily_totals are raw COUNT(*) queries, independent of the .cells
    compression problem §2.2 identifies, so reuse is safe) — grid built
    fresh per §2.2/§2.5."""
    class_names_by_id = _fetch_class_names_by_id(db)
    subjects_by_id = _fetch_subjects_by_id(db)
    teacher_rows = generate_teacher_view(db)
    sheets = []
    for r in teacher_rows:
        grid = {
            day: {
                period: _detailed_teacher_cell(
                    db, r.teacher_id, day, period, subjects_by_id, class_names_by_id
                )
                for period in PERIODS
            }
            for day in DAYS
        }
        sheets.append(
            DetailedTeacherSheet(
                teacher_id=r.teacher_id,
                heading=(
                    f"{_format_name_and_designation(r.full_name, r.designation)}"
                    f" \u2014 {r.weekly_total} periods/week"
                ),
                grid=grid,
                daily_totals=r.daily_totals,
                weekly_total=r.weekly_total,
            )
        )
    return sheets


def _diary_teacher_name(full_name: str, designation: Optional[str]) -> str:
    """FEAT-101.md §3: the whole name without the designation.

    The roster bakes the designation into full_name in a dozen spellings
    ("Mr.Waleed Maqsood, SST", "Mrs. Naila Raheem, (SST)", "Mr.Omar Mahmood lab
    Asst"), but always at the end. Only a trailing match is removed, so a name
    whose designation is spelt differently comes out unchanged, never mangled.
    """
    name = full_name.strip()
    if designation:
        target = designation.strip().lower()
        core = name.rstrip(" ,()")
        if target and core.lower().endswith(target):
            stripped = core[: -len(target)].rstrip(" ,(")
            if stripped:
                return stripped
    return name


def _diary_heading(name: str) -> str:
    """ "10-A" becomes "Timetable for Class 10 A"; "1" becomes "Timetable for
    Class 1" — the diary sample's own wording."""
    grade = "".join(c for c in name if c.isdigit())
    section = "".join(c for c in name if c.isalpha())
    if not grade:
        return f"Timetable for {name.strip()}"
    return f"Timetable for Class {grade}" + (f" {section}" if section else "")


def build_diary_shape(db: sqlite3.Connection) -> list[DiaryClassBlock]:
    """FEAT-101.md §3. One block per class, grade 10 -> 1; within a block one
    entry per (teacher, subject) per period, carrying its days when it does
    not run all week — the diary lists day-splits and tukry as separate lines
    rather than packing them into one cell."""
    names = {
        tid: _diary_teacher_name(full_name, designation)
        for tid, full_name, designation in db.execute(
            "SELECT id, full_name, designation FROM teachers"
        )
    }
    names[SENTINEL_TEACHER_ID] = "Unassigned"
    canonical = dict(db.execute("SELECT id, canonical_name FROM subjects"))

    def label(subject_id, custom_subject, custom_short) -> str:
        if subject_id is not None:
            return canonical[subject_id]
        return custom_subject or custom_short or ""

    sections = db.execute(
        """SELECT id, name, grade FROM class_sections
           ORDER BY CAST(grade AS INTEGER) DESC, (section IS NOT NULL) ASC, section ASC"""
    ).fetchall()
    blocks = []
    for class_section_id, name, grade in sections:
        rows = db.execute(
            """SELECT period, day, teacher_id, subject_id, custom_subject, custom_short
               FROM assignments
               WHERE class_section_id = ? AND group_type != 'elective_block'""",
            (class_section_id,),
        ).fetchall()
        # An elective block puts half the class in each room, so the class
        # attends BOTH subjects: expand every block it is part of to both of
        # its rows, whichever room this section happens to be recorded in.
        rows += db.execute(
            """SELECT a.period, a.day, a.teacher_id, a.subject_id,
                      a.custom_subject, a.custom_short
               FROM assignments a
               WHERE a.block_id IN (
                   SELECT block_id FROM assignments
                   WHERE class_section_id = ? AND group_type = 'elective_block')""",
            (class_section_id,),
        ).fetchall()

        groups: dict[int, dict[tuple[int, str], set[int]]] = {}
        for period, day, teacher_id, subject_id, custom_subject, custom_short in rows:
            key = (teacher_id, label(subject_id, custom_subject, custom_short))
            groups.setdefault(period, {}).setdefault(key, set()).add(day)

        entries = []
        for period in PERIODS:
            by_key = groups.get(period, {})
            for (teacher_id, text), days in sorted(
                by_key.items(), key=lambda kv: (min(kv[1]), kv[0][0], kv[0][1])
            ):
                if days != set(DAYS):
                    text = f"{text} ({','.join(str(d) for d in sorted(days))})"
                entries.append(
                    DiaryEntry(
                        teacher_name=names[teacher_id], subject=text, period=period
                    )
                )
        blocks.append(
            DiaryClassBlock(
                class_section_id=class_section_id,
                grade=int(grade),
                heading=_diary_heading(name),
                entries=entries,
            )
        )
    return blocks


def _diary_bands(blocks: list[DiaryClassBlock]) -> list[list[DiaryClassBlock]]:
    """Sections of one grade side by side, two to a band (FEAT-101.md §4). A
    grade with a single section fills the left half only; a grade with three
    would wrap to a second band rather than run off the page."""
    by_grade: dict[int, list[DiaryClassBlock]] = {}
    for block in blocks:
        by_grade.setdefault(block.grade, []).append(block)
    bands = []
    for grade_blocks in by_grade.values():
        for i in range(0, len(grade_blocks), 2):
            bands.append(grade_blocks[i : i + 2])
    return bands


# ---------------------------------------------------------------------------
# FEAT-031 — writers (to_xlsx, to_csv, to_pdf, export_all)
# ---------------------------------------------------------------------------

ExportKind = Literal[
    "concise_teacher", "concise_class", "detailed_class", "detailed_teacher", "diary"
]

EXPORTS_DIR = Path(
    "exports"
)  # FEAT-031.md §2.3 — production callers pass this explicitly

PERIOD_LABELS: dict[int, str] = {
    1: "I",
    2: "II",
    3: "III",
    4: "IV",
    5: "V",
    6: "VI",
    7: "VII",
}
DAY_LABELS: dict[int, str] = {1: "Mon", 2: "Tue", 3: "Wed", 4: "Thu", 5: "Fri"}

_FILENAME_STEMS: dict[ExportKind, str] = {
    "concise_teacher": "concise_teacherwise",
    "concise_class": "concise_classwise",
    "detailed_class": "detailed_by_class",
    "detailed_teacher": "detailed_by_teacher",
    "diary": "diary_timetable",
}

_FORBIDDEN_EXPORT_CHARS = frozenset(":\\/?*[]")

# The samples embed DejaVu Sans, which is not available anywhere — not in the
# venv, not in reportlab/fonts/, not in C:\\Windows\\Fonts. Bitstream Vera IS
# shipped inside reportlab, and DejaVu Sans is its direct descendant, so the
# Latin letterforms are the same design. No new package, no new binary in the
# repository (FEAT-098 §3).
EXPORT_FONT = "Vera"
EXPORT_FONT_BOLD = "Vera-Bold"

_fonts_registered = False


def ensure_fonts() -> None:
    """Register the export fonts. Idempotent, and safe to call from anywhere.

    Reads them out of the installed reportlab package rather than from a file
    in this repository — which is why build.py must pass
    `--collect-data=reportlab`, or the frozen app has the code and not the
    font.
    """
    global _fonts_registered
    if _fonts_registered:
        return
    fonts = Path(reportlab.__file__).parent / "fonts"
    pdfmetrics.registerFont(TTFont(EXPORT_FONT, str(fonts / "Vera.ttf")))
    pdfmetrics.registerFont(TTFont(EXPORT_FONT_BOLD, str(fonts / "VeraBd.ttf")))
    _fonts_registered = True


# Monochrome, matching the samples: a content-stream scan of all four finds no
# fill-colour operator at all. The old style painted a light-grey header band
# that appears in none of them.
def _pdf_table_style(body_size: int) -> TableStyle:
    return TableStyle(
        [
            ("GRID", (0, 0), (-1, -1), 0.5, colors.black),
            ("FONTNAME", (0, 0), (-1, 0), EXPORT_FONT_BOLD),
            ("FONTNAME", (0, 1), (-1, -1), EXPORT_FONT),
            ("FONTSIZE", (0, 0), (-1, -1), body_size),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            # reportlab's 6pt default padding pushed the 26-teacher concise
            # list onto a second page; the sample fits it on one.
            ("TOPPADDING", (0, 0), (-1, -1), 2),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
            ("LEFTPADDING", (0, 0), (-1, -1), 3),
            ("RIGHTPADDING", (0, 0), (-1, -1), 3),
        ]
    )


# Concise landscape, detailed portrait — the samples split by type; the old
# code used landscape for everything. Sizes are the samples' own.
_PAGE_SETUP: dict[str, dict] = {
    "concise_teacher": {"landscape": True, "title": 22, "subtitle": 11, "body": 9},
    "concise_class": {"landscape": True, "title": 22, "subtitle": 11, "body": 9},
    "detailed_class": {"landscape": False, "title": 16, "subtitle": 11, "body": 8},
    "detailed_teacher": {"landscape": False, "title": 16, "subtitle": 11, "body": 8},
    "diary": {"landscape": False, "title": 16, "subtitle": 11, "body": 9},
}

_SUBTITLES: dict[str, str] = {
    "concise_teacher": "TEACHER-WISE WEEKLY PERIOD ALLOCATION \u2014 SUMMARY",
    "concise_class": (
        "CLASSWISE-CONCISED \u2014 ONE ROW PER CLASS, CLASS 10 TO CLASS 1"
    ),
    "detailed_class": "CLASSWISE TIMETABLE (DETAILED)",
    "detailed_teacher": "TEACHERWISE TIMETABLE (DETAILED)",
    "diary": "DIARY TIMETABLE — WHO TEACHES WHAT, CLASS BY CLASS",
}

_PAGE_MARGIN = 15 * mm


def _title_style(size: int, bold: bool = True):
    return ParagraphStyle(
        name=f"tt{size}{bold}",
        fontName=EXPORT_FONT_BOLD if bold else EXPORT_FONT,
        fontSize=size,
        leading=size * 1.2,
        alignment=1,  # centred, as in the samples
        spaceAfter=6,
    )


def _page_footer(canvas, doc) -> None:
    """`Page N of M` — not in the samples, but a multi-page detailed export
    without it is hard to collate (FEAT-098 §5)."""
    canvas.saveState()
    canvas.setFont(EXPORT_FONT, 8)
    canvas.drawRightString(
        doc.pagesize[0] - _PAGE_MARGIN, _PAGE_MARGIN * 0.6, f"Page {doc.page}"
    )
    canvas.restoreState()


def _sheet_heading_style():
    """The per-sheet heading. Built on Vera rather than reportlab's default
    Heading2, which is Helvetica-Bold — measuring a generated file showed that
    default embedding a second typeface the samples never use."""
    return _title_style(11)


def _build_safe_export_names(items: list[tuple[int, str]]) -> dict[int, str]:
    """FEAT-031.md §2.4: sanitize + dedupe short identifiers used for XLSX
    sheet names and CSV zip-entry filenames. Excel forbids `: \\ / ? * [ ]`
    in sheet names and caps them at 31 characters — teacher id=1's real
    name_and_designation ("Mr. Muhammad Bilal, C/Ins (CST)") is exactly 31
    chars and contains '/', so this is not a hypothetical. short_name has
    no UNIQUE constraint in the schema, so post-sanitization collisions
    are handled defensively even though today's real seed has none."""
    result: dict[int, str] = {}
    seen: dict[str, int] = {}
    for item_id, raw_name in items:
        cleaned = "".join(c for c in raw_name if c not in _FORBIDDEN_EXPORT_CHARS)
        cleaned = cleaned[:31] or f"item_{item_id}"
        if cleaned in seen and seen[cleaned] != item_id:
            cleaned = f"{cleaned}_{item_id}"[:31]
        seen[cleaned] = item_id
        result[item_id] = cleaned
    return result


def _concise_dataframe(data, kind: ExportKind) -> pd.DataFrame:
    if kind == "concise_teacher":
        columns = (
            ["S.#", "Name+Designation"]
            + [PERIOD_LABELS[p] for p in PERIODS]
            + ["Total Ps"]
        )
        rows = [
            [r.seq, r.name_and_designation]
            + [r.cells[p] for p in PERIODS]
            + [r.weekly_total]
            for r in data
        ]
    else:  # concise_class
        columns = ["S.#", "Class"] + [PERIOD_LABELS[p] for p in PERIODS]
        rows = [[r.seq, r.name] + [r.cells[p] for p in PERIODS] for r in data]
    return pd.DataFrame(rows, columns=columns)


def _detailed_class_dataframe(sheet: DetailedClassSheet) -> pd.DataFrame:
    """Period-major, per DetailedClassSheet.grid's own orientation
    (FEAT-030.md §2.1) — rows = periods, columns = days."""
    columns = ["Period"] + [DAY_LABELS[d] for d in DAYS]
    rows = [[PERIOD_LABELS[p]] + [sheet.grid[p][d] for d in DAYS] for p in PERIODS]
    return pd.DataFrame(rows, columns=columns)


def _detailed_teacher_dataframe(sheet: DetailedTeacherSheet) -> pd.DataFrame:
    """Day-major, per DetailedTeacherSheet.grid's own orientation
    (FEAT-030.md §2.1) — rows = days, columns = periods, trailing Total Ps
    per day; a final "Week Total" row carries weekly_total (FEAT-031.md
    §2.8)."""
    columns = ["Day"] + [PERIOD_LABELS[p] for p in PERIODS] + ["Total Ps"]
    rows = [
        [DAY_LABELS[d]] + [sheet.grid[d][p] for p in PERIODS] + [sheet.daily_totals[d]]
        for d in DAYS
    ]
    rows.append(["Week Total"] + [""] * len(PERIODS) + [sheet.weekly_total])
    return pd.DataFrame(rows, columns=columns)


def _detailed_sheet_id(sheet, kind: ExportKind) -> int:
    return sheet.class_section_id if kind == "detailed_class" else sheet.teacher_id


def _detailed_dataframe(sheet, kind: ExportKind) -> pd.DataFrame:
    if kind == "detailed_class":
        return _detailed_class_dataframe(sheet)
    return _detailed_teacher_dataframe(sheet)


def _detailed_safe_names(
    data, kind: ExportKind, teacher_short_names: Optional[dict[int, str]]
) -> dict[int, str]:
    if kind == "detailed_class":
        return _build_safe_export_names([(s.class_section_id, s.heading) for s in data])
    return _build_safe_export_names(list(teacher_short_names.items()))


def _style_worksheet(sheet, kind: ExportKind, session: str = "") -> None:
    """Make a written sheet look like its PDF — FEAT-098 §6.

    `df.to_excel` produces no styling at all: no fonts, borders, widths, freeze
    panes or print setup. That is why the Excel output did not look
    professional, and it means this is additive rather than a rewrite.
    """
    thin = Side(style="thin", color="000000")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    if session and sheet.max_column:
        sheet.insert_rows(1, 2)
        sheet.cell(row=1, column=1).value = (
            f"TIMETABLE FOR THE ACADEMIC SESSION {session}"
        )
        sheet.cell(row=2, column=1).value = _SUBTITLES[kind]
        for row in (1, 2):
            cell = sheet.cell(row=row, column=1)
            cell.font = Font(bold=True, size=14 if row == 1 else 10)
            cell.alignment = Alignment(horizontal="center")
            sheet.merge_cells(
                start_row=row, start_column=1, end_row=row, end_column=sheet.max_column
            )
    header_row = 3 if session else 1

    for cell in sheet[header_row]:
        cell.font = Font(bold=True)
        cell.alignment = Alignment(horizontal="center", vertical="center")
    for row in sheet.iter_rows(min_row=header_row):
        for cell in row:
            cell.border = border

    for column in sheet.columns:
        letter = None
        longest = 0
        for cell in column:
            if letter is None and not isinstance(cell, MergedCell):
                letter = cell.column_letter
            longest = max(longest, len(str(cell.value or "")))
        if letter:
            sheet.column_dimensions[letter].width = min(max(longest + 2, 10), 40)

    # Frozen below the header, so it stays visible while scrolling.
    sheet.freeze_panes = sheet.cell(row=header_row + 1, column=1)

    setup = _PAGE_SETUP[kind]
    sheet.page_setup.orientation = "landscape" if setup["landscape"] else "portrait"
    sheet.page_setup.paperSize = sheet.PAPERSIZE_A4
    sheet.page_setup.fitToWidth = 1
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.print_title_rows = f"{header_row}:{header_row}"


def to_xlsx(
    data,
    kind: ExportKind,
    output_dir: Path,
    teacher_short_names: Optional[dict[int, str]] = None,
    session: str = "",
) -> Path:
    """FEAT-031.md §2.10."""
    output_dir.mkdir(parents=True, exist_ok=True)
    if kind == "diary":
        return _diary_to_xlsx(data, output_dir, session)
    path = output_dir / f"{_FILENAME_STEMS[kind]}.xlsx"

    if kind in ("concise_teacher", "concise_class"):
        df = _concise_dataframe(data, kind)
        with pd.ExcelWriter(path, engine="openpyxl") as writer:
            df.to_excel(writer, index=False)
            _style_worksheet(writer.book.active, kind, session)
        return path

    if kind == "detailed_teacher" and teacher_short_names is None:
        raise ValueError("teacher_short_names is required for kind='detailed_teacher'")

    safe_names = _detailed_safe_names(data, kind, teacher_short_names)
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        for sheet in data:
            sheet_name = safe_names[_detailed_sheet_id(sheet, kind)]
            _detailed_dataframe(sheet, kind).to_excel(
                writer, sheet_name=sheet_name, index=False
            )
            _style_worksheet(writer.book[sheet_name], kind, session)
    return path


def to_csv(
    data,
    kind: ExportKind,
    output_dir: Path,
    teacher_short_names: Optional[dict[int, str]] = None,
) -> Path:
    """FEAT-031.md §2.11."""
    output_dir.mkdir(parents=True, exist_ok=True)
    if kind == "diary":
        return _diary_to_csv(data, output_dir)

    if kind in ("concise_teacher", "concise_class"):
        path = output_dir / f"{_FILENAME_STEMS[kind]}.csv"
        _concise_dataframe(data, kind).to_csv(path, index=False)
        return path

    if kind == "detailed_teacher" and teacher_short_names is None:
        raise ValueError("teacher_short_names is required for kind='detailed_teacher'")

    path = output_dir / f"{_FILENAME_STEMS[kind]}_csv.zip"
    safe_names = _detailed_safe_names(data, kind, teacher_short_names)
    with zipfile.ZipFile(path, "w") as zf:
        for sheet in data:
            csv_text = _detailed_dataframe(sheet, kind).to_csv(index=False)
            zf.writestr(f"{safe_names[_detailed_sheet_id(sheet, kind)]}.csv", csv_text)
    return path


def to_pdf(
    data, kind: ExportKind, output_dir: Path, session: str = ""
) -> Path:
    """FEAT-031.md §2.12, restyled by FEAT-098 §2 to follow the design samples.

    Concise types print landscape and detailed types portrait — the samples
    split that way, where this used to be landscape for everything. Monochrome
    throughout: no sample contains a single fill-colour operator.
    """
    ensure_fonts()
    output_dir.mkdir(parents=True, exist_ok=True)
    if kind == "diary":
        return _diary_to_pdf(data, output_dir, session)
    path = output_dir / f"{_FILENAME_STEMS[kind]}.pdf"
    setup = _PAGE_SETUP[kind]
    doc = SimpleDocTemplate(
        str(path),
        pagesize=landscape(A4) if setup["landscape"] else A4,
        leftMargin=_PAGE_MARGIN,
        rightMargin=_PAGE_MARGIN,
        topMargin=_PAGE_MARGIN,
        bottomMargin=_PAGE_MARGIN,
    )

    story: list = []
    if session:
        story.append(
            Paragraph(
                f"TIMETABLE FOR THE ACADEMIC SESSION {session}",
                _title_style(setup["title"]),
            )
        )
    story.append(Paragraph(_SUBTITLES[kind], _title_style(setup["subtitle"])))
    story.append(Spacer(1, 6))

    if kind in ("concise_teacher", "concise_class"):
        df = _concise_dataframe(data, kind)
        table = Table([list(df.columns)] + df.values.tolist(), repeatRows=1)
        table.setStyle(_pdf_table_style(setup["body"]))
        story.append(table)
        doc.build(story, onFirstPage=_page_footer, onLaterPages=_page_footer)
        return path

    for i, sheet in enumerate(data):
        df = (
            _detailed_class_dataframe(sheet)
            if kind == "detailed_class"
            else _detailed_teacher_dataframe(sheet)
        )
        story.append(Paragraph(sheet.heading, _sheet_heading_style()))
        table = Table([list(df.columns)] + df.values.tolist(), repeatRows=1)
        table.setStyle(_pdf_table_style(setup["body"]))
        story.append(table)
        if i < len(data) - 1:
            story.append(PageBreak())
    doc.build(story, onFirstPage=_page_footer, onLaterPages=_page_footer)
    return path


# FEAT-101 — the diary export. It is a list per class laid out two classes to a
# band, not one header over a grid, so it has its own writers rather than being
# forced through _style_worksheet / _pdf_table_style.

DIARY_HEADERS = ("Teachers' name", "subjects", "periods")
# The two fills of the hand-made sample: peach
# title, light-blue column header. The only coloured export, because the only
# one whose design reference is coloured.
_DIARY_TITLE_FILL = "FCE4D6"
_DIARY_HEADER_FILL = "DDEBF7"
# Block | spacer | block, the sample's own widths.
_DIARY_COLUMN_WIDTHS = (24, 20, 10, 4, 24, 20, 10)
_DIARY_BLOCK_COLUMNS = (1, 5)  # first column of the left and right block
_DIARY_BAND_GAP = 2  # blank rows between bands, as in the sample
_DIARY_ROWS_PER_PAGE = 40  # landscape A4 at the sample's 15.75pt rows


def _diary_block_rows(block: DiaryClassBlock) -> list[list[str]]:
    return [[e.teacher_name, e.subject, PERIOD_LABELS[e.period]] for e in block.entries]


def _diary_to_xlsx(
    data: list[DiaryClassBlock], output_dir: Path, session: str = ""
) -> Path:
    path = output_dir / f"{_FILENAME_STEMS['diary']}.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.title = "Diary Time Table"
    for i, width in enumerate(_DIARY_COLUMN_WIDTHS, start=1):
        ws.column_dimensions[chr(ord("A") + i - 1)].width = width

    title_fill = PatternFill("solid", fgColor=_DIARY_TITLE_FILL)
    header_fill = PatternFill("solid", fgColor=_DIARY_HEADER_FILL)

    row = 1
    if session:
        ws.cell(row=1, column=1).value = f"TIMETABLE FOR THE ACADEMIC SESSION {session}"
        ws.cell(row=1, column=1).font = Font(bold=True, size=14)
        ws.cell(row=1, column=1).alignment = Alignment(horizontal="center")
        ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=7)
        row = 3

    page_start = 1
    for band in _diary_bands(data):
        height = 2 + max(len(b.entries) for b in band)
        # Never let a band straddle a printed page: break before it instead.
        if row > page_start and row + height - page_start > _DIARY_ROWS_PER_PAGE:
            ws.row_breaks.append(Break(id=row - 1))
            page_start = row
        for block, col in zip(band, _DIARY_BLOCK_COLUMNS):
            title = ws.cell(row=row, column=col, value=block.heading)
            title.font = Font(bold=True, size=12)
            ws.merge_cells(
                start_row=row, start_column=col, end_row=row, end_column=col + 2
            )
            for offset in range(3):
                ws.cell(row=row, column=col + offset).fill = title_fill
                header = ws.cell(
                    row=row + 1, column=col + offset, value=DIARY_HEADERS[offset]
                )
                header.font = Font(bold=True)
                header.fill = header_fill
            for r, values in enumerate(_diary_block_rows(block), start=row + 2):
                for offset, value in enumerate(values):
                    ws.cell(row=r, column=col + offset, value=value)
        row += height + _DIARY_BAND_GAP

    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    wb.save(path)
    return path


def _diary_to_csv(data: list[DiaryClassBlock], output_dir: Path) -> Path:
    """Flat, one line per entry — side-by-side bands mean nothing in CSV."""
    path = output_dir / f"{_FILENAME_STEMS['diary']}.csv"
    rows = [
        [block.heading.removeprefix("Timetable for "), *values]
        for block in data
        for values in _diary_block_rows(block)
    ]
    pd.DataFrame(rows, columns=["Class", *DIARY_HEADERS]).to_csv(path, index=False)
    return path


def _diary_to_pdf(
    data: list[DiaryClassBlock], output_dir: Path, session: str = ""
) -> Path:
    path = output_dir / f"{_FILENAME_STEMS['diary']}.pdf"
    setup = _PAGE_SETUP["diary"]
    doc = SimpleDocTemplate(
        str(path),
        pagesize=A4,
        leftMargin=_PAGE_MARGIN,
        rightMargin=_PAGE_MARGIN,
        topMargin=_PAGE_MARGIN,
        bottomMargin=_PAGE_MARGIN,
    )
    story: list = []
    if session:
        story.append(
            Paragraph(
                f"TIMETABLE FOR THE ACADEMIC SESSION {session}",
                _title_style(setup["title"]),
            )
        )
    story.append(Paragraph(_SUBTITLES["diary"], _title_style(setup["subtitle"])))
    story.append(Spacer(1, 6))

    usable = A4[0] - 2 * _PAGE_MARGIN
    scale = usable / sum(_DIARY_COLUMN_WIDTHS)
    col_widths = [w * scale for w in _DIARY_COLUMN_WIDTHS]
    title_fill = colors.HexColor(f"#{_DIARY_TITLE_FILL}")
    header_fill = colors.HexColor(f"#{_DIARY_HEADER_FILL}")

    for band in _diary_bands(data):
        height = 2 + max(len(b.entries) for b in band)
        grid = [[""] * 7 for _ in range(height)]
        style = [
            ("FONTNAME", (0, 0), (-1, -1), EXPORT_FONT),
            ("FONTSIZE", (0, 0), (-1, -1), setup["body"]),
            ("TOPPADDING", (0, 0), (-1, -1), 2),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
            ("LEFTPADDING", (0, 0), (-1, -1), 3),
            ("RIGHTPADDING", (0, 0), (-1, -1), 3),
        ]
        for block, col in zip(band, (0, 4)):
            last = col + 2
            grid[0][col] = block.heading
            grid[1][col : col + 3] = DIARY_HEADERS
            for r, values in enumerate(_diary_block_rows(block), start=2):
                grid[r][col : col + 3] = values
            style += [
                ("SPAN", (col, 0), (last, 0)),
                ("BACKGROUND", (col, 0), (last, 0), title_fill),
                ("BACKGROUND", (col, 1), (last, 1), header_fill),
                ("FONTNAME", (col, 0), (last, 1), EXPORT_FONT_BOLD),
                ("FONTSIZE", (col, 0), (last, 0), setup["body"] + 2),
                ("GRID", (col, 1), (last, 1 + len(block.entries)), 0.5, colors.black),
            ]
        table = Table(grid, colWidths=col_widths)
        table.setStyle(TableStyle(style))
        story.append(KeepTogether([table, Spacer(1, 12)]))

    doc.build(story, onFirstPage=_page_footer, onLaterPages=_page_footer)
    return path


ExportFormat = Literal["xlsx", "csv", "pdf"]

_SHAPE_BUILDERS: dict[str, str] = {
    "concise_teacher": "build_concise_teacher_shape",
    "concise_class": "build_concise_class_shape",
    "detailed_class": "build_detailed_class_shape",
    "detailed_teacher": "build_detailed_teacher_shape",
    "diary": "build_diary_shape",
}


def export_selected(
    db: sqlite3.Connection,
    output_dir: Path,
    kinds: "Sequence[ExportKind]",
    formats: "Sequence[ExportFormat]",
    *,
    session: str = "",
) -> dict[str, Path]:
    """docs/specs/FEAT-098.md §4. Build only the requested shapes, write only
    the requested formats.

    Only the requested shapes are built: building all four and writing one
    would still pay for four full reads of the timetable.

    An empty selection is refused rather than silently doing nothing — a button
    that appears to work and produces no file is worse than one that says why.
    """
    if not kinds:
        raise ValueError("Tick at least one timetable to export")
    if not formats:
        raise ValueError("Choose a format to export in")
    unknown = [k for k in kinds if k not in _SHAPE_BUILDERS]
    if unknown:
        raise ValueError(f"Unknown export type(s): {unknown}")

    teacher_short_names = _fetch_teachers_by_id(db)
    results: dict[str, Path] = {}
    for kind in kinds:
        data = globals()[_SHAPE_BUILDERS[kind]](db)
        for fmt in formats:
            if fmt == "xlsx":
                path = to_xlsx(data, kind, output_dir, teacher_short_names, session)
            elif fmt == "csv":
                path = to_csv(data, kind, output_dir, teacher_short_names)
            elif fmt == "pdf":
                path = to_pdf(data, kind, output_dir, session)
            else:
                raise ValueError(f"Unknown format: {fmt}")
            results[f"{kind}_{fmt}"] = path
    return results


def export_all(db: sqlite3.Connection, output_dir: Path) -> dict[str, Path]:
    """FEAT-031.md §2.13, now delegating to export_selected so there is one
    definition of how an export runs. Everything, in all three formats."""
    return export_selected(
        db, output_dir, list(_SHAPE_BUILDERS), ["xlsx", "csv", "pdf"]
    )
