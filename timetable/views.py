"""Rendering primitives shared by teacher-view, class-view, and exports.

Pure formatting only — no Flet imports. compress_days/ResolvedDayCell (below)
perform zero DB access, per FEAT-010.md. generate_teacher_view/
generate_class_view (bottom of file) are the P2 view generators, per
docs/specs/FEAT-020.md — read-only SQL queries only, no writes/commits.
"""

import sqlite3
from dataclasses import dataclass
from typing import TYPE_CHECKING, Optional

from timetable.models import Violation
from timetable.validation import (
    VIOLATION_BLOCK_INTEGRITY,
    VIOLATION_COMPOSITION_MISMATCH,
    VIOLATION_COUNT_OVER,
    VIOLATION_COUNT_UNDER,
    VIOLATION_DOUBLE_BOOKED_CELL,
    VIOLATION_MASTER_LOCK_MISSING,
    VIOLATION_MASTER_LOCK_WRONG_TEACHER,
    VIOLATION_OPEN_SLOT,
    VIOLATION_SPLIT_REGULAR_GAP,
    VIOLATION_SPLIT_REGULAR_OVERLAP,
    VIOLATION_TEACHER_CLASH,
    VIOLATION_UNASSIGNED_CELL,
    VIOLATION_VACANCY,
    group_violations_by_kind,
    run_all_validations,
)

if TYPE_CHECKING:
    from timetable.operations import MoveSession

DAYS = range(1, 6)
PERIODS = range(1, 8)
SENTINEL_TEACHER_ID = 0


@dataclass
class ResolvedDayCell:
    """One day's worth of one cell, pre-resolved for display by the caller
    (P2 query/view layer) via a single join per Assignment row. compress_days
    itself performs zero DB access and zero joins. See FEAT-010.md §2.1."""

    day: int  # 1-5, Assignment.day passed through verbatim
    teacher_id: int  # canonical identity, used for grouping, never for display text
    teacher_short: str  # resolved teachers.short_name for teacher_id
    label: str  # resolved subject/tukra display label (short form)


def compress_days(assignments_for_cell: list[ResolvedDayCell]) -> str:
    """Render one cell's per-day rows as display text with (1,2,3)-style
    day-split notation; omit the suffix when one teacher/label group covers
    all 5 weekdays. See FEAT-010.md §2.4-§2.5 for the exact format."""
    if not assignments_for_cell:
        return ""

    groups: dict[tuple[int, str], set[int]] = {}
    for cell in assignments_for_cell:
        key = (cell.teacher_id, cell.label)
        groups.setdefault(key, set()).add(cell.day)

    if len(groups) == 1:
        (((teacher_id, label), days),) = groups.items()
        if days == {1, 2, 3, 4, 5}:
            teacher_short = next(
                c.teacher_short
                for c in assignments_for_cell
                if c.teacher_id == teacher_id
            )
            return f"{label}/{teacher_short}"

    ordered_keys = sorted(groups, key=lambda key: min(groups[key]))
    parts = []
    for teacher_id, label in ordered_keys:
        teacher_short = next(
            c.teacher_short for c in assignments_for_cell if c.teacher_id == teacher_id
        )
        days_str = ",".join(str(d) for d in sorted(groups[(teacher_id, label)]))
        parts.append(f"{label}/{teacher_short}({days_str})")

    return ", ".join(parts)


@dataclass
class TeacherViewRow:
    """One teacher-wise grid row. See FEAT-020.md §2.1."""

    teacher_id: int
    full_name: str
    designation: Optional[str]
    cells: dict[int, str]  # period (1-7) -> display string, "" if open
    daily_totals: dict[int, int]  # day (1-5) -> count of assigned rows that day
    weekly_total: int  # count of assigned rows, all days/periods


@dataclass
class ClassViewRow:
    """One class-wise grid row. See FEAT-020.md §2.1."""

    class_section_id: int
    name: str
    cells: dict[int, str]  # period (1-7) -> display string, "" if open


def _resolve_label(
    subject_id: Optional[int],
    custom_short: Optional[str],
    subjects_by_id: dict[int, str],
) -> str:
    """FEAT-020.md §2.3: regular row or tukra re-teach (subject_id set) ->
    subject's short_form; tukra custom (subject_id None) -> custom_short."""
    if subject_id is not None:
        return subjects_by_id[subject_id]
    return custom_short


def _teacher_short(teacher_id: int, teachers_by_id: dict[int, str]) -> str:
    """FEAT-020.md §2.5: sentinel resolves to the literal "Unassigned",
    never the DB's own '—' short_name, which is never displayed."""
    if teacher_id == SENTINEL_TEACHER_ID:
        return "Unassigned"
    return teachers_by_id[teacher_id]


def _fetch_subjects_by_id(db: sqlite3.Connection) -> dict[int, str]:
    return {row[0]: row[1] for row in db.execute("SELECT id, short_form FROM subjects")}


def _fetch_teachers_by_id(db: sqlite3.Connection) -> dict[int, str]:
    return {row[0]: row[1] for row in db.execute("SELECT id, short_name FROM teachers")}


def _fetch_class_names_by_id(db: sqlite3.Connection) -> dict[int, str]:
    return {row[0]: row[1] for row in db.execute("SELECT id, name FROM class_sections")}


def _elective_pair_text(
    db: sqlite3.Connection,
    block_id: int,
    subjects_by_id: dict[int, str],
    teachers_by_id: dict[int, str],
) -> str:
    """FEAT-020.md §2.7 / FEAT-030.md §2.3: the Computer-before-Biology
    combined text for one elective_blocks row, with no day suffix — the
    shared core both _elective_fragment (compressed, day-suffixed) and
    FEAT-030's detailed shapes (uncompressed, no suffix) build on."""
    _, comp_teacher_id, bio_teacher_id = db.execute(
        "SELECT day, computer_teacher_id, bio_teacher_id FROM elective_blocks WHERE id = ?",
        (block_id,),
    ).fetchone()

    block_rows = db.execute(
        "SELECT teacher_id, subject_id, custom_short FROM assignments WHERE block_id = ?",
        (block_id,),
    ).fetchall()
    by_teacher = {
        teacher_id: (subject_id, custom_short)
        for teacher_id, subject_id, custom_short in block_rows
    }

    comp_subject_id, comp_custom_short = by_teacher[comp_teacher_id]
    bio_subject_id, bio_custom_short = by_teacher[bio_teacher_id]

    comp_label = _resolve_label(comp_subject_id, comp_custom_short, subjects_by_id)
    bio_label = _resolve_label(bio_subject_id, bio_custom_short, subjects_by_id)
    comp_short = _teacher_short(comp_teacher_id, teachers_by_id)
    bio_short = _teacher_short(bio_teacher_id, teachers_by_id)

    return f"{comp_label}/{comp_short}, {bio_label}/{bio_short}"


def _elective_fragment(
    db: sqlite3.Connection,
    block_id: int,
    subjects_by_id: dict[int, str],
    teachers_by_id: dict[int, str],
) -> tuple[int, str]:
    """Unchanged public contract (FEAT-020.md §2.7) — now composed from
    _elective_pair_text plus the day-suffix."""
    (day,) = db.execute(
        "SELECT day FROM elective_blocks WHERE id = ?", (block_id,)
    ).fetchone()
    text = _elective_pair_text(db, block_id, subjects_by_id, teachers_by_id)
    return (day, f"{text}({day})")


def elective_rooms_label(
    db: sqlite3.Connection, block_id: int, class_names_by_id: dict[int, str]
) -> str:
    """Both sections of a Comp/Bio block, e.g. "9A,9B" (FEAT-102). Half of
    EACH section is in each room, so the teacher teaches both — not just the
    one whose row happens to carry the assignment."""
    rooms = db.execute(
        "SELECT computer_room_id, bio_room_id FROM elective_blocks WHERE id = ?",
        (block_id,),
    ).fetchone()
    names = sorted(class_names_by_id[r] for r in rooms if r is not None)
    return ",".join(names)


def _class_view_cell(
    db: sqlite3.Connection,
    class_section_id: int,
    period: int,
    subjects_by_id: dict[int, str],
    teachers_by_id: dict[int, str],
) -> str:
    others = db.execute(
        """SELECT day, teacher_id, subject_id, custom_short FROM assignments
           WHERE class_section_id = ? AND period = ? AND group_type != 'elective_block'
           ORDER BY day ASC, teacher_id ASC""",
        (class_section_id, period),
    ).fetchall()

    resolved = [
        ResolvedDayCell(
            day=day,
            teacher_id=teacher_id,
            teacher_short=_teacher_short(teacher_id, teachers_by_id),
            label=_resolve_label(subject_id, custom_short, subjects_by_id),
        )
        for day, teacher_id, subject_id, custom_short in others
    ]

    fragments: list[tuple[int, str]] = []
    if resolved:
        fragments.append((min(c.day for c in resolved), compress_days(resolved)))

    block_ids = db.execute(
        """SELECT DISTINCT block_id FROM assignments
           WHERE class_section_id = ? AND period = ? AND group_type = 'elective_block'
           ORDER BY block_id ASC""",
        (class_section_id, period),
    ).fetchall()
    # One elective block per day, so a Comp/Bio pair that runs all week is
    # five blocks. Rendered one by one it read "Comp/Bilal, BIO/Sadia(1),
    # Comp/Bilal, BIO/Sadia(2), ..." — group them by pair text and compress
    # the days exactly as compress_days does for ordinary rows (FEAT-102).
    pair_days: dict[str, set[int]] = {}
    for (block_id,) in block_ids:
        (day,) = db.execute(
            "SELECT day FROM elective_blocks WHERE id = ?", (block_id,)
        ).fetchone()
        text = _elective_pair_text(db, block_id, subjects_by_id, teachers_by_id)
        pair_days.setdefault(text, set()).add(day)
    for text, days in pair_days.items():
        if days != set(DAYS):
            text = f"{text}({','.join(str(d) for d in sorted(days))})"
        fragments.append((min(days), text))

    fragments.sort(key=lambda item: item[0])
    return ", ".join(text for _, text in fragments)


def generate_class_view(db: sqlite3.Connection) -> list[ClassViewRow]:
    """One row per class-section (all 18, grade-then-section order); cols =
    periods 1-7; cells are compress_days output grouped by teacher, with
    elective-block slots rendered as a combined two-teacher cell identical
    on both of the block's sections. See FEAT-020.md."""
    subjects_by_id = _fetch_subjects_by_id(db)
    teachers_by_id = _fetch_teachers_by_id(db)

    sections = db.execute(
        """SELECT id, name FROM class_sections
           ORDER BY CAST(grade AS INTEGER) ASC, (section IS NOT NULL) ASC, section ASC"""
    ).fetchall()

    rows = []
    for class_section_id, name in sections:
        cells = {
            period: _class_view_cell(
                db, class_section_id, period, subjects_by_id, teachers_by_id
            )
            for period in PERIODS
        }
        rows.append(
            ClassViewRow(class_section_id=class_section_id, name=name, cells=cells)
        )
    return rows


def generate_teacher_view(db: sqlite3.Connection) -> list[TeacherViewRow]:
    """One row per non-sentinel teacher who is either active or still has at
    least one assignments row (§2.6); cols = periods 1-7; cells are
    compress_days output grouped by class-section (not by teacher — the
    teacher is already the row); includes per-day and weekly totals. See
    FEAT-020.md."""
    subjects_by_id = _fetch_subjects_by_id(db)
    class_names_by_id = _fetch_class_names_by_id(db)

    teachers = db.execute(
        """SELECT id, full_name, designation FROM teachers
           WHERE id != 0 AND (
               active = 1 OR id IN (SELECT DISTINCT teacher_id FROM assignments)
           )
           ORDER BY id ASC"""
    ).fetchall()

    rows = []
    for teacher_id, full_name, designation in teachers:
        cells = {}
        for period in PERIODS:
            day_rows = db.execute(
                """SELECT day, class_section_id, subject_id, custom_short, block_id
                   FROM assignments
                   WHERE teacher_id = ? AND period = ?
                   ORDER BY day ASC, class_section_id ASC""",
                (teacher_id, period),
            ).fetchall()
            resolved = [
                ResolvedDayCell(
                    day=day,
                    # An elective row teaches both sections: show both, and
                    # group on a key that cannot collide with a real class id.
                    teacher_id=-class_section_id if block_id else class_section_id,
                    teacher_short=(
                        elective_rooms_label(db, block_id, class_names_by_id)
                        if block_id
                        else class_names_by_id[class_section_id]
                    ),
                    label=_resolve_label(subject_id, custom_short, subjects_by_id),
                )
                for day, class_section_id, subject_id, custom_short, block_id in day_rows
            ]
            cells[period] = compress_days(resolved)

        weekly_total = db.execute(
            "SELECT COUNT(*) FROM assignments WHERE teacher_id = ?", (teacher_id,)
        ).fetchone()[0]
        daily_totals = {
            day: db.execute(
                "SELECT COUNT(*) FROM assignments WHERE teacher_id = ? AND day = ?",
                (teacher_id, day),
            ).fetchone()[0]
            for day in DAYS
        }

        rows.append(
            TeacherViewRow(
                teacher_id=teacher_id,
                full_name=full_name,
                designation=designation,
                cells=cells,
                daily_totals=daily_totals,
                weekly_total=weekly_total,
            )
        )
    return rows


@dataclass
class StatusSummary:
    """docs/specs/FEAT-050.md §2.3.

    `assigned_count` and `open_count` measure DIFFERENT things, which is why
    "630/630 assigned · 19 open" is not the contradiction it looks like:

      assigned_count  cells that have a row at all (an orphaned row still
                      occupies its cell, so it counts as assigned)
      open_count      work still outstanding — empty cells PLUS rows whose
                      teacher is the Unassigned sentinel

    A teacher who leaves has their slots orphaned rather than deleted
    (CLAUDE.md §7), so a complete timetable can legitimately have every cell
    filled while some of those cells still need a teacher.

    The total therefore splits three ways, and the three ALWAYS sum to it:

      empty_count      no row at all
      unstaffed_count  a row, but its teacher is the Unassigned sentinel
      staffed_count    genuinely finished — filled AND staffed

    `staffed_count` is what the status bar leads with. `assigned_count` stays
    the conservation measure (a cell is occupied, so nothing was lost), which
    is a different and still-useful question; leading with it made the app
    report 630/630 while 19 periods had nobody to teach them.
    """

    total_expected: int
    assigned_count: int
    open_count: int
    clash_count: int
    empty_count: int = 0
    unstaffed_count: int = 0
    staffed_count: int = 0


def compute_status_summary(db: sqlite3.Connection) -> StatusSummary:
    """docs/specs/FEAT-050.md §2.3. Built entirely from run_all_validations
    (FEAT-016) plus the same class_sections aggregate check_conservation
    already computes -- no new SQL invented, no violation re-derived by a
    parallel path.
    """
    total_expected = (
        db.execute("SELECT SUM(capacity + extras) * 5 FROM class_sections").fetchone()[
            0
        ]
        or 0
    )
    violations = run_all_validations(db)
    by_kind = group_violations_by_kind(violations)
    unassigned_count = len(by_kind.get(VIOLATION_UNASSIGNED_CELL, []))
    open_slot_count = len(by_kind.get(VIOLATION_OPEN_SLOT, []))
    clash_count = len(by_kind.get(VIOLATION_DOUBLE_BOOKED_CELL, [])) + len(
        by_kind.get(VIOLATION_TEACHER_CLASH, [])
    )
    return StatusSummary(
        total_expected=total_expected,
        assigned_count=total_expected - unassigned_count,
        open_count=unassigned_count + open_slot_count,
        clash_count=clash_count,
        empty_count=unassigned_count,
        unstaffed_count=open_slot_count,
        # A subtraction, never a stored number: whatever is outstanding right
        # now comes off the derived total, so this holds for any roster, any
        # number of departures, without anyone editing it.
        staffed_count=total_expected - unassigned_count - open_slot_count,
    )


@dataclass(frozen=True)
class CellHighlight:
    """docs/specs/FEAT-052.md §2.3."""

    class_section_id: int
    day: int
    period: Optional[int]  # None = whole day (VIOLATION_VACANCY is day-scoped)


_REF_IS_CLASS_SECTION_ID = {
    VIOLATION_UNASSIGNED_CELL,
    VIOLATION_VACANCY,
    VIOLATION_SPLIT_REGULAR_GAP,
    VIOLATION_MASTER_LOCK_MISSING,
}
_REF_IS_ASSIGNMENT_ID = {
    VIOLATION_DOUBLE_BOOKED_CELL,
    VIOLATION_OPEN_SLOT,
    VIOLATION_SPLIT_REGULAR_OVERLAP,
    VIOLATION_TEACHER_CLASH,
    VIOLATION_MASTER_LOCK_WRONG_TEACHER,
}
_NOT_CELL_HIGHLIGHTABLE = {
    VIOLATION_COMPOSITION_MISMATCH,
    VIOLATION_COUNT_UNDER,
    VIOLATION_COUNT_OVER,
}
# VIOLATION_BLOCK_INTEGRITY is handled as its own explicit branch below --
# its refs[0] is always a block_id, a third, distinct ref-domain.


def resolve_violation_highlights(
    db: sqlite3.Connection, violation: Violation
) -> list[CellHighlight]:
    """docs/specs/FEAT-052.md §2.3. Deliberately NOT a generic,
    guess-the-type-of-each-int resolver -- ref values from different
    domains (class_section ids, assignment ids, elective_blocks ids,
    teacher ids) are small integers that could coincidentally collide
    across tables if interpreted under the wrong assumption. Unrecognized
    kinds fail open to an empty list rather than guessing or raising.
    """
    if violation.kind in _NOT_CELL_HIGHLIGHTABLE:
        return []
    if violation.kind == VIOLATION_BLOCK_INTEGRITY:
        block = db.execute(
            "SELECT day, period, computer_room_id, bio_room_id FROM elective_blocks WHERE id = ?",
            (violation.refs[0],),
        ).fetchone()
        if block is None:
            return []
        day, period, comp_room, bio_room = block
        return [
            CellHighlight(class_section_id=room, day=day, period=period)
            for room in (comp_room, bio_room)
            if room is not None
        ]
    if violation.kind in _REF_IS_CLASS_SECTION_ID:
        return [
            CellHighlight(cs_id, violation.day, violation.period)
            for cs_id in violation.refs
        ]
    if violation.kind in _REF_IS_ASSIGNMENT_ID:
        placeholders = ",".join("?" * len(violation.refs))
        rows = db.execute(
            f"SELECT class_section_id FROM assignments WHERE id IN ({placeholders})",
            violation.refs,
        ).fetchall()
        return [
            CellHighlight(cs_id, violation.day, violation.period) for (cs_id,) in rows
        ]
    return []


def compute_move_cell_color(
    move_session: "MoveSession", day: int, period: int
) -> Optional[str]:
    """docs/specs/FEAT-055.md §2.1. class_section_id is implicitly
    move_session's own. grey: is_cell_protected. red: the
    pending_displacement row's CURRENT (fresh-lookup) position is exactly
    this cell. yellow: any touched_ids row currently sits here (also a
    fresh lookup, since a row can be staged more than once). None:
    otherwise. Function-local import of is_cell_protected to avoid a
    circular import (timetable.operations imports DAYS/PERIODS from this
    module).
    """
    from timetable.operations import is_cell_protected

    db = move_session.session.db
    cs_id = move_session.class_section_id
    if is_cell_protected(db, cs_id, day, period):
        return "grey"
    if move_session.pending_displacement is not None:
        row = db.execute(
            "SELECT day, period FROM assignments WHERE id = ?",
            (move_session.pending_displacement,),
        ).fetchone()
        if row == (day, period):
            return "red"
    for assignment_id in move_session.session.touched_ids:
        row = db.execute(
            "SELECT day, period FROM assignments WHERE id = ?", (assignment_id,)
        ).fetchone()
        if row == (day, period):
            return "yellow"
    return None
