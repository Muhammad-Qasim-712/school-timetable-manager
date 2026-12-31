"""Domain dataclasses for the School Timetable Manager.

Pure data, no I/O, no Flet imports (CLAUDE.md law 4.2). Mirrors the SQLite
schema in SPEC.md §2 / docs/specs/P0_data_foundation.md exactly — one field
per column, no derived or joined fields.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

# Sentinel teacher: orphaned assignments point here. Never a real teacher.
SENTINEL_TEACHER_ID = 0

# Structural constants of the school week (CLAUDE.md §5) — fixed shape, not
# derived quantities. Contrast with 630/570/60, which ARE derived from
# class_sections and must never be hard-coded (CLAUDE.md law 4.5).
DAYS = range(1, 6)  # 1=Mon .. 5=Fri
PERIODS = range(1, 8)  # 1=Period I .. 7=Period VII


def is_sentinel(teacher_id: int) -> bool:
    """Check if a teacher_id is the sentinel (Unassigned)."""
    return teacher_id == SENTINEL_TEACHER_ID


@dataclass
class Teacher:
    """A teacher or staff member in the school."""

    id: int
    full_name: str
    short_name: str
    designation: Optional[str]
    target_periods: int
    active: int
    left_date: Optional[str]  # ISO 8601 date (YYYY-MM-DD), or NULL if active


@dataclass
class Subject:
    """A canonical subject offered at the school."""

    id: int
    canonical_name: str
    short_form: str


@dataclass
class ClassSection:
    """A class-section (the cohort for a day/period)."""

    id: int
    name: str
    grade: str
    section: Optional[str]
    capacity: int
    extras: int


@dataclass
class Assignment:
    """A single assignment: direct mirror of the DB row.

    Class identity is via class_section_id only; join to ClassSection in the
    view layer (P2) to render display names.
    """

    id: int
    teacher_id: int
    class_section_id: int
    day: int
    period: int
    slot_type: str
    subject_id: Optional[int]
    custom_subject: Optional[str]
    custom_short: Optional[str]
    group_type: str
    block_id: Optional[int]


@dataclass
class ElectiveBlock:
    """A shared elective slot for two sections of the same grade."""

    id: int
    grade: str
    day: int
    period: int
    computer_teacher_id: int
    bio_teacher_id: int
    computer_room_id: Optional[int]
    bio_room_id: Optional[int]


@dataclass
class ClassMaster:
    """A teacher who is the class master (period-1 lock) for a class-section."""

    id: int
    teacher_id: int
    class_section_id: int
    subject_id: int


@dataclass
class Violation:
    """A domain rule violation found during validation."""

    kind: str
    day: Optional[int]
    period: Optional[int]
    detail: str
    refs: list[int] = field(default_factory=list)


# Violation kind constants (used by P1 validation)
VIOLATION_UNASSIGNED_CELL = "unassigned_cell"
VIOLATION_DOUBLE_BOOKED_CELL = "double_booked_cell"
VIOLATION_TEACHER_CLASH = "teacher_clash"
VIOLATION_VACANCY = "vacancy"
VIOLATION_COUNT_UNDER = "count_under_target"
VIOLATION_COUNT_OVER = "count_over_target"
VIOLATION_SPLIT_REGULAR_GAP = "split_regular_gap"
VIOLATION_SPLIT_REGULAR_OVERLAP = "split_regular_overlap"
VIOLATION_MASTER_LOCK_MISSING = "master_lock_missing"
VIOLATION_MASTER_LOCK_WRONG_TEACHER = "master_lock_wrong_teacher"
VIOLATION_BLOCK_INTEGRITY = "block_integrity"
VIOLATION_COMPOSITION_MISMATCH = "composition_mismatch"
VIOLATION_OPEN_SLOT = "open_slot"
# A regular subject is taught by one teacher for the whole week. A period
# holding two or more (teacher, subject) parts is either a deliberate
# split-regular (Req 12a, recorded in split_regular_slots) or damage — most
# likely from a per-day move, which is exactly what FEAT-090 replaced.
VIOLATION_FRAGMENTED_COLUMN = "fragmented_weekly_column"
