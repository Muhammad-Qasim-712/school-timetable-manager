"""Importers — audit remediation Stage 0 + Stage 4.

Two problems this solves.

Stage 0: the seed is placeholder data (invented teacher names, a class
structure reverse-engineered to make the arithmetic land). The real roster
has to be loadable without editing SQL by hand.

Stage 4: the school already has a working timetable, in Google Sheets and on
paper. Re-entering ~630 slots through any UI is not a plan. Importing the
existing timetable in one step turns this app into what it is actually good
at — validating, re-arranging and exporting a timetable that already exists.

Pure functions only: file in, structured data out, then a preview, then an
explicit apply (CLAUDE.md law 4.2 and 4.3 — nothing here both computes and
commits). No Flet imports.

Two shapes are accepted for the timetable itself:

  LONG  one row per slot — class_section, day, period, teacher, subject
        Unambiguous, and what the exporter round-trips to.

  WIDE  a teacher-wise grid, the layout the school's own sheets use: one
        row per teacher, one column per period, each cell holding something
        like "Math 9-A" or "Isl 6-B(1,2,3)".

Names are resolved case-insensitively against both full and short forms,
because a real sheet says "Bilal" where the roster says
"Mr. Muhammad Bilal, C/Ins". Nothing is guessed silently: every row that
cannot be resolved is reported, with its line number, and the import refuses
to apply until they are dealt with.
"""

from __future__ import annotations

import csv
import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Optional

from timetable.operations import recorded_action
from timetable.views import DAYS, PERIODS

_DAY_ALIASES = {
    "1": 1, "mon": 1, "monday": 1,
    "2": 2, "tue": 2, "tues": 2, "tuesday": 2,
    "3": 3, "wed": 3, "weds": 3, "wednesday": 3,
    "4": 4, "thu": 4, "thur": 4, "thurs": 4, "thursday": 4,
    "5": 5, "fri": 5, "friday": 5,
}

# "Isl 6-B(1,2,3)" -> subject "Isl", class "6-B", days {1,2,3}
_CELL_PATTERN = re.compile(
    r"^\s*(?P<subject>.+?)\s+(?P<klass>[0-9]{1,2}(?:\s*-\s*[A-Za-z])?)\s*"
    r"(?:\(\s*(?P<days>[1-5](?:\s*,\s*[1-5])*)\s*\))?\s*$"
)


class ImportError_(ValueError):
    """Raised only for unusable input (missing file, missing columns) — a
    row that merely fails to resolve is reported as data, not raised
    (CLAUDE.md law 4.7)."""


def _norm(value: object) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _norm_key(value: object) -> str:
    """Comparison key: case-folded, punctuation-light, whitespace-collapsed.
    'Mr. Muhammad Bilal, C/Ins' and 'muhammad bilal' converge far enough to
    match on the short name without matching the wrong person."""
    return re.sub(r"[^a-z0-9]+", "", _norm(value).lower())


def parse_day(value: object) -> Optional[int]:
    return _DAY_ALIASES.get(_norm(value).lower())


# ---------------------------------------------------------------------------
# Roster import (Stage 0) — teachers, subjects, class-sections
# ---------------------------------------------------------------------------


@dataclass
class RosterRow:
    line: int
    values: dict


@dataclass
class RosterImport:
    """Parsed roster, not yet applied."""

    teachers: list[RosterRow] = field(default_factory=list)
    subjects: list[RosterRow] = field(default_factory=list)
    class_sections: list[RosterRow] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def expected_total(self) -> int:
        """Σ (capacity + extras) × 5 — the conservation total this roster
        implies. CLAUDE.md law 5: derived, never assumed to be 630."""
        return sum(
            int(r.values["capacity"]) + int(r.values["extras"])
            for r in self.class_sections
        ) * len(list(DAYS))


def _read_csv(path: str | Path, required: Iterable[str]) -> list[RosterRow]:
    p = Path(path)
    if not p.exists():
        raise ImportError_(f"No such file: {p}")
    with p.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            raise ImportError_(f"{p.name} is empty")
        headers = {_norm(h).lower() for h in reader.fieldnames}
        missing = [c for c in required if c not in headers]
        if missing:
            raise ImportError_(
                f"{p.name} is missing required column(s): {', '.join(missing)}. "
                f"Found: {', '.join(sorted(headers))}"
            )
        rows = []
        for line, raw in enumerate(reader, start=2):
            rows.append(
                RosterRow(
                    line=line,
                    values={_norm(k).lower(): _norm(v) for k, v in raw.items() if k},
                )
            )
        return rows


def parse_roster(
    teachers_csv: str | Path,
    subjects_csv: str | Path,
    classes_csv: str | Path,
) -> RosterImport:
    """Read the three roster files. Reports every problem it finds rather
    than stopping at the first."""
    result = RosterImport()
    result.teachers = _read_csv(teachers_csv, ["full_name", "short_name"])
    result.subjects = _read_csv(subjects_csv, ["canonical_name", "short_form"])
    result.class_sections = _read_csv(
        classes_csv, ["name", "grade", "capacity", "extras"]
    )

    seen_teacher_shorts: dict[str, int] = {}
    for row in result.teachers:
        if not row.values.get("full_name"):
            result.problems.append(f"teachers.csv line {row.line}: full_name is blank")
        short = row.values.get("short_name", "")
        if not short:
            result.problems.append(f"teachers.csv line {row.line}: short_name is blank")
        elif short.lower() in seen_teacher_shorts:
            result.problems.append(
                f"teachers.csv line {row.line}: short_name {short!r} already used on "
                f"line {seen_teacher_shorts[short.lower()]} — short names appear in "
                f"the printed timetable and must be unique"
            )
        else:
            seen_teacher_shorts[short.lower()] = row.line
        target = row.values.get("target_periods") or "0"
        if not target.isdigit():
            result.problems.append(
                f"teachers.csv line {row.line}: target_periods {target!r} is not a number"
            )

    for row in result.class_sections:
        for column in ("capacity", "extras"):
            value = row.values.get(column, "")
            if not value.isdigit():
                result.problems.append(
                    f"classes.csv line {row.line}: {column} {value!r} is not a number"
                )
        # The schema constrains these; catch it here with a readable message
        # rather than as a CHECK-constraint failure mid-import.
        capacity = row.values.get("capacity", "")
        if capacity.isdigit() and int(capacity) not in (5, 6, 7):
            result.problems.append(
                f"classes.csv line {row.line}: capacity {capacity} — the schema "
                f"allows 5, 6 or 7 periods of regular subjects per day"
            )
        extras = row.values.get("extras", "")
        if extras.isdigit() and int(extras) not in (0, 1, 2):
            result.problems.append(
                f"classes.csv line {row.line}: extras {extras} — the schema allows 0, 1 or 2"
            )
        if capacity.isdigit() and extras.isdigit():
            total = int(capacity) + int(extras)
            if total != len(list(PERIODS)):
                result.problems.append(
                    f"classes.csv line {row.line}: capacity {capacity} + extras "
                    f"{extras} = {total}, but the school day has "
                    f"{len(list(PERIODS))} periods"
                )

    for row in result.subjects:
        if not row.values.get("canonical_name"):
            result.problems.append(
                f"subjects.csv line {row.line}: canonical_name is blank"
            )
        if _norm_key(row.values.get("canonical_name")) == "library":
            result.problems.append(
                f"subjects.csv line {row.line}: Library is not a subject and is "
                f"never counted in the timetable total (Req 14) — remove this row"
            )
    return result


def apply_roster(db: sqlite3.Connection, roster: RosterImport) -> None:
    """Replace teachers, subjects and class_sections wholesale. Refuses while
    any assignment exists: those rows reference the very ids being replaced,
    and silently orphaning a whole timetable is not something an import
    should ever do on its own."""
    if roster.problems:
        raise ImportError_(
            f"Refusing to apply a roster with {len(roster.problems)} unresolved "
            f"problem(s); fix them and re-import"
        )
    existing = db.execute("SELECT COUNT(*) FROM assignments").fetchone()[0]
    if existing:
        raise ImportError_(
            f"There are {existing} assignments in this database. Importing a new "
            f"roster would orphan them. Export a backup, clear the timetable, "
            f"then import."
        )
    db.execute("DELETE FROM class_masters")
    db.execute("DELETE FROM elective_blocks")
    db.execute("DELETE FROM class_sections")
    db.execute("DELETE FROM subjects")
    db.execute("DELETE FROM teachers WHERE id != 0")

    for index, row in enumerate(roster.teachers, start=1):
        db.execute(
            "INSERT INTO teachers (id, full_name, short_name, designation, "
            "target_periods, active, left_date) VALUES (?, ?, ?, ?, ?, 1, NULL)",
            (
                index,
                row.values["full_name"],
                row.values["short_name"],
                row.values.get("designation") or None,
                int(row.values.get("target_periods") or 0),
            ),
        )
    for index, row in enumerate(roster.subjects, start=1):
        db.execute(
            "INSERT INTO subjects (id, canonical_name, short_form) VALUES (?, ?, ?)",
            (index, row.values["canonical_name"], row.values["short_form"]),
        )
    for index, row in enumerate(roster.class_sections, start=1):
        db.execute(
            "INSERT INTO class_sections (id, name, grade, section, capacity, extras) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                index,
                row.values["name"],
                row.values["grade"],
                row.values.get("section") or None,
                int(row.values["capacity"]),
                int(row.values["extras"]),
            ),
        )
    db.commit()


# ---------------------------------------------------------------------------
# Timetable import (Stage 4)
# ---------------------------------------------------------------------------


@dataclass
class ResolvedSlot:
    line: int
    class_section_id: int
    day: int
    period: int
    teacher_id: int
    slot_type: str
    subject_id: Optional[int] = None
    custom_subject: Optional[str] = None
    custom_short: Optional[str] = None


@dataclass
class TimetableImport:
    slots: list[ResolvedSlot] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


class _Resolver:
    """Name → id, tolerant of the abbreviations a real sheet uses."""

    def __init__(self, db: sqlite3.Connection) -> None:
        self.teachers: dict[str, int] = {}
        for tid, full, short in db.execute(
            "SELECT id, full_name, short_name FROM teachers WHERE id != 0"
        ):
            self.teachers.setdefault(_norm_key(full), tid)
            self.teachers.setdefault(_norm_key(short), tid)
        self.subjects: dict[str, int] = {}
        for sid, canonical, short in db.execute(
            "SELECT id, canonical_name, short_form FROM subjects"
        ):
            self.subjects.setdefault(_norm_key(canonical), sid)
            self.subjects.setdefault(_norm_key(short), sid)
        self.classes: dict[str, int] = {}
        for cid, name in db.execute("SELECT id, name FROM class_sections"):
            self.classes.setdefault(_norm_key(name), cid)

    def teacher(self, value: str) -> Optional[int]:
        return self.teachers.get(_norm_key(value))

    def subject(self, value: str) -> Optional[int]:
        return self.subjects.get(_norm_key(value))

    def class_section(self, value: str) -> Optional[int]:
        return self.classes.get(_norm_key(value))


def parse_timetable_long(
    db: sqlite3.Connection, path: str | Path
) -> TimetableImport:
    """One row per slot: class_section, day, period, teacher, subject.

    Optional columns: slot_type ('regular'/'tukra'; inferred from the class's
    own capacity when absent) and custom_short.
    """
    rows = _read_csv(path, ["class_section", "day", "period", "teacher"])
    resolver = _Resolver(db)
    result = TimetableImport()
    capacities = dict(
        db.execute("SELECT id, capacity FROM class_sections").fetchall()
    )
    regular_seen: dict[tuple[int, int], int] = {}
    occupied: dict[tuple[int, int, int], int] = {}

    for row in rows:
        values = row.values
        class_section_id = resolver.class_section(values.get("class_section", ""))
        if class_section_id is None:
            result.problems.append(
                f"line {row.line}: unknown class-section "
                f"{values.get('class_section')!r}"
            )
            continue
        day = parse_day(values.get("day"))
        if day is None:
            result.problems.append(f"line {row.line}: unrecognised day {values.get('day')!r}")
            continue
        period_raw = values.get("period", "")
        if not period_raw.isdigit() or int(period_raw) not in PERIODS:
            result.problems.append(
                f"line {row.line}: period {period_raw!r} is outside 1-{max(PERIODS)}"
            )
            continue
        period = int(period_raw)
        teacher_id = resolver.teacher(values.get("teacher", ""))
        if teacher_id is None:
            result.problems.append(
                f"line {row.line}: unknown teacher {values.get('teacher')!r}"
            )
            continue

        key = (class_section_id, day, period)
        if key in occupied:
            result.problems.append(
                f"line {row.line}: this slot is already filled on line "
                f"{occupied[key]} — one slot cannot be assigned twice"
            )
            continue
        occupied[key] = row.line

        subject_text = values.get("subject", "")
        subject_id = resolver.subject(subject_text) if subject_text else None

        declared = (values.get("slot_type") or "").lower()
        if declared in ("regular", "tukra"):
            slot_type = declared
        else:
            # Infer: the first `capacity` slots of a day are the regular
            # subjects; anything beyond is one of that class's extras.
            used = regular_seen.get((class_section_id, day), 0)
            slot_type = "regular" if used < capacities[class_section_id] else "tukra"
        if slot_type == "regular":
            regular_seen[(class_section_id, day)] = (
                regular_seen.get((class_section_id, day), 0) + 1
            )

        if slot_type == "regular" and subject_id is None:
            result.problems.append(
                f"line {row.line}: {subject_text!r} is not a known subject, and a "
                f"regular period must use one (only extras may carry a free-text name)"
            )
            continue

        result.slots.append(
            ResolvedSlot(
                line=row.line,
                class_section_id=class_section_id,
                day=day,
                period=period,
                teacher_id=teacher_id,
                slot_type=slot_type,
                subject_id=subject_id,
                custom_subject=None if subject_id else (subject_text or "Extra"),
                custom_short=(values.get("custom_short") or subject_text or "Extra")[:12]
                if subject_id is None
                else None,
            )
        )
    return result


def parse_cell(text: str) -> Optional[tuple[str, str, set[int]]]:
    """'Isl 6-B(1,2,3)' → ('Isl', '6-B', {1,2,3}); no bracket → all five days.

    Req 9's notation: the numbers say which weekdays the teacher takes that
    period, 1 = Monday.
    """
    match = _CELL_PATTERN.match(_norm(text))
    if not match:
        return None
    days_text = match.group("days")
    days = (
        {int(d) for d in re.split(r"\s*,\s*", days_text)}
        if days_text
        else set(DAYS)
    )
    return match.group("subject"), _norm(match.group("klass")).replace(" ", ""), days


def parse_timetable_wide(
    db: sqlite3.Connection, path: str | Path
) -> TimetableImport:
    """A teacher-wise grid: one row per teacher, one column per period.

    Required columns: teacher, then P1..P7 (or 1..7). Each cell holds
    "Subject Class" with the optional (1,2,3) day-suffix — the exact
    notation the school's own sheets already use.
    """
    p = Path(path)
    if not p.exists():
        raise ImportError_(f"No such file: {p}")
    with p.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            raise ImportError_(f"{p.name} is empty")
        headers = {_norm(h).lower(): h for h in reader.fieldnames}
        if "teacher" not in headers:
            raise ImportError_(
                f"{p.name} needs a 'teacher' column plus one column per period"
            )
        period_columns: dict[int, str] = {}
        for period in PERIODS:
            for candidate in (f"p{period}", str(period), f"period {period}"):
                if candidate in headers:
                    period_columns[period] = headers[candidate]
                    break
        if not period_columns:
            raise ImportError_(
                f"{p.name} has no period columns — expected P1..P{max(PERIODS)}"
            )
        raw_rows = list(reader)

    resolver = _Resolver(db)
    result = TimetableImport()
    capacities = dict(db.execute("SELECT id, capacity FROM class_sections").fetchall())
    occupied: dict[tuple[int, int, int], int] = {}
    regular_seen: dict[tuple[int, int], int] = {}

    for line, raw in enumerate(raw_rows, start=2):
        teacher_text = _norm(raw.get(headers["teacher"]))
        if not teacher_text:
            continue
        teacher_id = resolver.teacher(teacher_text)
        if teacher_id is None:
            result.problems.append(f"line {line}: unknown teacher {teacher_text!r}")
            continue
        for period, column in period_columns.items():
            cell = _norm(raw.get(column))
            if not cell:
                continue
            for chunk in re.split(r"\s*,(?![^()]*\))\s*", cell) if "(" in cell else [cell]:
                parsed = parse_cell(chunk)
                if parsed is None:
                    result.problems.append(
                        f"line {line}, P{period}: cannot read {chunk!r} — expected "
                        f"something like 'Math 9-A' or 'Isl 6-B(1,2,3)'"
                    )
                    continue
                subject_text, class_text, days = parsed
                class_section_id = resolver.class_section(class_text)
                if class_section_id is None:
                    result.problems.append(
                        f"line {line}, P{period}: unknown class-section {class_text!r}"
                    )
                    continue
                subject_id = resolver.subject(subject_text)
                for day in sorted(days):
                    key = (class_section_id, day, period)
                    if key in occupied:
                        result.problems.append(
                            f"line {line}, P{period}: {class_text} day {day} is "
                            f"already taken on line {occupied[key]}"
                        )
                        continue
                    occupied[key] = line
                    used = regular_seen.get((class_section_id, day), 0)
                    slot_type = (
                        "regular"
                        if subject_id is not None
                        and used < capacities[class_section_id]
                        else "tukra"
                    )
                    if slot_type == "regular":
                        regular_seen[(class_section_id, day)] = used + 1
                    result.slots.append(
                        ResolvedSlot(
                            line=line,
                            class_section_id=class_section_id,
                            day=day,
                            period=period,
                            teacher_id=teacher_id,
                            slot_type=slot_type,
                            subject_id=subject_id,
                            custom_subject=None if subject_id else subject_text,
                            custom_short=None if subject_id else subject_text[:12],
                        )
                    )
    return result


def preview_timetable_import(db: sqlite3.Connection, imported: TimetableImport) -> list[str]:
    """What applying this would mean, in plain sentences. Law 4.3: compute
    the whole effect first, show it, commit only on approval."""
    lines: list[str] = []
    existing = db.execute("SELECT COUNT(*) FROM assignments").fetchone()[0]
    expected = db.execute(
        "SELECT SUM(capacity + extras) * 5 FROM class_sections"
    ).fetchone()[0] or 0
    regular = sum(1 for s in imported.slots if s.slot_type == "regular")
    tukra = len(imported.slots) - regular
    if existing:
        lines.append(f"This REPLACES the {existing} assignment(s) already stored.")
    lines.append(
        f"{len(imported.slots)} slots to import — {regular} regular + {tukra} extra."
    )
    lines.append(f"The roster expects {expected} slots in a complete timetable.")
    if len(imported.slots) < expected:
        lines.append(
            f"{expected - len(imported.slots)} slot(s) would still be open "
            f"afterwards — fill them in the Class Editor."
        )
    elif len(imported.slots) > expected:
        lines.append(
            "More slots than the roster allows — check for duplicated rows."
        )
    if imported.problems:
        lines.append(
            f"{len(imported.problems)} row(s) could not be read and will be skipped."
        )
    return lines


def apply_timetable_import(
    db: sqlite3.Connection, imported: TimetableImport, *, replace: bool = True
) -> int:
    """Write the imported slots. Atomic: one transaction, so a constraint
    failure part-way leaves the existing timetable untouched rather than
    half-overwritten. Returns the number of rows written."""
    if imported.problems:
        raise ImportError_(
            f"Refusing to import while {len(imported.problems)} row(s) are "
            f"unresolved — fix or remove them first"
        )
    # A `with` block rather than the @records decorator: the description
    # carries the row count, which a static string cannot. Unwrapped, the whole
    # import landed as untracked writes, and untracked writes disable every
    # Roll back button from then on (FEAT-097 §4.3, §5).
    with recorded_action(db, f"Imported a timetable ({len(imported.slots)} periods)"):
        try:
            if replace:
                db.execute("DELETE FROM assignments")
            for slot in imported.slots:
                db.execute(
                    "INSERT INTO assignments (teacher_id, class_section_id, day, "
                    "period, slot_type, subject_id, custom_subject, custom_short, "
                    "group_type) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'single')",
                    (
                        slot.teacher_id,
                        slot.class_section_id,
                        slot.day,
                        slot.period,
                        slot.slot_type,
                        slot.subject_id,
                        slot.custom_subject,
                        slot.custom_short,
                    ),
                )
        except sqlite3.Error:
            db.rollback()
            raise
        db.commit()
    return len(imported.slots)
