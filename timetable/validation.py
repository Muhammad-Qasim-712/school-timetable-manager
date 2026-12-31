"""Validation layer — the heart of the app (CLAUDE.md §6).

Pure, read-only functions: sqlite3.Connection in, list[Violation] out. No
Flet imports, no writes/commits (CLAUDE.md law 4.2/4.3). See
docs/specs/P1-OVERVIEW.md for the shared contract and
docs/specs/FEAT-011.md for check_conservation's full spec.
"""

from __future__ import annotations

import sqlite3
from collections import defaultdict

from timetable.models import (
    DAYS,
    PERIODS,
    SENTINEL_TEACHER_ID,
    VIOLATION_BLOCK_INTEGRITY,
    VIOLATION_COMPOSITION_MISMATCH,
    VIOLATION_COUNT_OVER,
    VIOLATION_COUNT_UNDER,
    VIOLATION_DOUBLE_BOOKED_CELL,
    VIOLATION_FRAGMENTED_COLUMN,
    VIOLATION_MASTER_LOCK_MISSING,
    VIOLATION_MASTER_LOCK_WRONG_TEACHER,
    VIOLATION_OPEN_SLOT,
    VIOLATION_SPLIT_REGULAR_GAP,
    VIOLATION_SPLIT_REGULAR_OVERLAP,
    VIOLATION_TEACHER_CLASH,
    VIOLATION_UNASSIGNED_CELL,
    VIOLATION_VACANCY,
    Violation,
)


def check_conservation(db: sqlite3.Connection) -> list[Violation]:
    """The master invariant. Derive expected totals from class_sections
    (P1-OVERVIEW.md §3); verify every (class_section, day, period) cell is
    assigned exactly once, and that the regular-vs-tukra composition holds.
    See docs/specs/FEAT-011.md.
    """
    cur = db.cursor()

    sections = cur.execute("SELECT id, name FROM class_sections").fetchall()
    if not sections:
        return []

    regular_total, extra_total, _grand_total = cur.execute(
        "SELECT SUM(capacity) * 5, SUM(extras) * 5, SUM(capacity + extras) * 5 "
        "FROM class_sections"
    ).fetchone()

    rows = cur.execute(
        "SELECT id, class_section_id, day, period FROM assignments"
    ).fetchall()
    by_cell: dict[tuple[int, int, int], list[int]] = defaultdict(list)
    for row_id, cs_id, day, period in rows:
        by_cell[(cs_id, day, period)].append(row_id)

    violations: list[Violation] = []
    for cs_id, cs_name in sections:
        for day in DAYS:
            for period in PERIODS:
                cell_rows = by_cell.get((cs_id, day, period), [])
                if len(cell_rows) == 0:
                    violations.append(
                        Violation(
                            kind=VIOLATION_UNASSIGNED_CELL,
                            day=day,
                            period=period,
                            detail=f"{cs_name} day {day} period {period}: "
                            f"unassigned (0 of 1 expected)",
                            refs=[cs_id],
                        )
                    )
                elif len(cell_rows) >= 2:
                    violations.append(
                        Violation(
                            kind=VIOLATION_DOUBLE_BOOKED_CELL,
                            day=day,
                            period=period,
                            detail=f"{cs_name} day {day} period {period}: "
                            f"double-booked ({len(cell_rows)} of 1 expected)",
                            refs=sorted(cell_rows),
                        )
                    )

    if not violations:
        reg_count, tuk_count = cur.execute(
            "SELECT "
            "(SELECT COUNT(*) FROM assignments WHERE slot_type='regular'), "
            "(SELECT COUNT(*) FROM assignments WHERE slot_type='tukra')"
        ).fetchone()
        if reg_count != regular_total or tuk_count != extra_total:
            violations.append(
                Violation(
                    kind=VIOLATION_COMPOSITION_MISMATCH,
                    day=None,
                    period=None,
                    detail=f"Composition mismatch: {reg_count} regular assignments "
                    f"(expected {regular_total}), {tuk_count} tukra assignments "
                    f"(expected {extra_total})",
                    refs=[],
                )
            )

    return violations


def check_split_regular(db: sqlite3.Connection) -> list[Violation]:
    """For every (class_section_id, period) pair with 2+ distinct
    (teacher_id, subject_id) combinations among its slot_type='regular'
    rows, verify the combinations' claimed days partition {1,2,3,4,5}
    exactly. Slots with 0 or 1 distinct combination are not splits and are
    not inspected further. See docs/specs/FEAT-012.md.
    """
    cur = db.cursor()
    rows = cur.execute(
        "SELECT a.id, a.class_section_id, a.day, a.period, a.teacher_id, a.subject_id, "
        "       cs.name "
        "FROM assignments a JOIN class_sections cs ON cs.id = a.class_section_id "
        "WHERE a.slot_type = 'regular'"
    ).fetchall()

    slots: dict[tuple[int, int], dict[int, list[tuple[int, int, int]]]] = defaultdict(
        lambda: defaultdict(list)
    )
    cs_names: dict[int, str] = {}
    for row_id, cs_id, day, period, teacher_id, subject_id, cs_name in rows:
        slots[(cs_id, period)][day].append((row_id, teacher_id, subject_id))
        cs_names[cs_id] = cs_name

    violations: list[Violation] = []
    for (cs_id, period), day_rows in slots.items():
        combos_present = {
            (t, s) for rows_today in day_rows.values() for (_, t, s) in rows_today
        }
        if len(combos_present) <= 1:
            continue

        cs_name = cs_names[cs_id]
        for day in DAYS:
            rows_today = day_rows.get(day, [])
            combos_today = {(t, s) for (_, t, s) in rows_today}
            if len(combos_today) == 0:
                violations.append(
                    Violation(
                        kind=VIOLATION_SPLIT_REGULAR_GAP,
                        day=day,
                        period=period,
                        detail=f"{cs_name} day {day} period {period}: "
                        f"split-regular partition gap — no part covers this day",
                        refs=[cs_id],
                    )
                )
            elif len(combos_today) >= 2:
                conflict_ids = sorted(row_id for (row_id, _, _) in rows_today)
                violations.append(
                    Violation(
                        kind=VIOLATION_SPLIT_REGULAR_OVERLAP,
                        day=day,
                        period=period,
                        detail=f"{cs_name} day {day} period {period}: split-regular "
                        f"partition overlap — {len(combos_today)} parts claim this day",
                        refs=conflict_ids,
                    )
                )

    return violations


def check_teacher_clashes(db: sqlite3.Connection) -> list[Violation]:
    """No teacher assigned to more than one place at the same (day, period),
    excluding the sentinel. Groups by the teacher-slot grain (teacher_id,
    day, period) — the only P1 check on this grain. A group of exactly 2
    rows, both group_type='combined_AB', with distinct class_section_ids,
    is a legitimate combined-section teaching pattern, not a clash. See
    docs/specs/FEAT-013.md Part A.
    """
    cur = db.cursor()
    rows = cur.execute(
        "SELECT a.id, a.teacher_id, a.day, a.period, a.class_section_id, "
        "       a.group_type, t.short_name "
        "FROM assignments a "
        "JOIN teachers t ON t.id = a.teacher_id "
        "WHERE a.teacher_id != ?",
        (SENTINEL_TEACHER_ID,),
    ).fetchall()

    groups: dict[tuple[int, int, int], list[tuple]] = defaultdict(list)
    for row in rows:
        _, teacher_id, day, period, _, _, _ = row
        groups[(teacher_id, day, period)].append(row)

    violations: list[Violation] = []
    for (teacher_id, day, period), group_rows in groups.items():
        if len(group_rows) < 2:
            continue
        if (
            len(group_rows) == 2
            and all(r[5] == "combined_AB" for r in group_rows)
            and group_rows[0][4] != group_rows[1][4]
        ):
            continue

        ids = sorted(r[0] for r in group_rows)
        t_name = group_rows[0][6]
        violations.append(
            Violation(
                kind=VIOLATION_TEACHER_CLASH,
                day=day,
                period=period,
                detail=f"{t_name} double-booked day {day} period {period}: "
                f"appears in {len(group_rows)} cells",
                refs=ids,
            )
        )
    return violations


def check_vacancies(db: sqlite3.Connection) -> list[Violation]:
    """Per class-section, per day: filled slot_type='regular' rows must meet
    that section's capacity. combined_AB/elective_block rows count exactly
    like any other row. Orphaned (sentinel-owned) rows count as filled but
    are separately flagged VIOLATION_OPEN_SLOT. Empty tukra is never a
    vacancy. See docs/specs/FEAT-013.md Part B.
    """
    cur = db.cursor()

    sections = cur.execute("SELECT id, name, capacity FROM class_sections").fetchall()

    regular_rows = cur.execute(
        "SELECT class_section_id, day, COUNT(*) FROM assignments "
        "WHERE slot_type = 'regular' GROUP BY class_section_id, day"
    ).fetchall()
    regular_count: dict[tuple[int, int], int] = {
        (cs_id, day): count for cs_id, day, count in regular_rows
    }

    orphans = cur.execute(
        "SELECT a.id, a.class_section_id, a.day, a.period, cs.name, "
        "       COALESCE(s.short_form, a.custom_short, 'tukra') "
        "FROM assignments a "
        "JOIN class_sections cs ON cs.id = a.class_section_id "
        "LEFT JOIN subjects s ON s.id = a.subject_id "
        "WHERE a.teacher_id = ?",
        (SENTINEL_TEACHER_ID,),
    ).fetchall()

    violations: list[Violation] = []

    for cs_id, cs_name, capacity in sections:
        for day in DAYS:
            count = regular_count.get((cs_id, day), 0)
            if count < capacity:
                violations.append(
                    Violation(
                        kind=VIOLATION_VACANCY,
                        day=day,
                        period=None,
                        detail=f"{cs_name} day {day}: {count} of {capacity} regular "
                        f"periods filled (short by {capacity - count})",
                        refs=[cs_id],
                    )
                )

    for row_id, cs_id, day, period, cs_name, subject_label in orphans:
        violations.append(
            Violation(
                kind=VIOLATION_OPEN_SLOT,
                day=day,
                period=period,
                detail=f"{cs_name} day {day} period {period}: open — orphaned, "
                f"needs a teacher ({subject_label})",
                refs=[row_id],
            )
        )

    return violations


def check_period_counts(db: sqlite3.Connection) -> list[Violation]:
    """Per teacher (excluding the sentinel by id, regardless of active
    flag), total assigned rows (regular + tukra) vs. target_periods; flag
    over/under with the exact delta. See docs/specs/FEAT-013.md Part C.
    """
    cur = db.cursor()

    teachers = cur.execute(
        "SELECT id, full_name, target_periods FROM teachers WHERE id != ?",
        (SENTINEL_TEACHER_ID,),
    ).fetchall()

    counts = dict(
        cur.execute(
            "SELECT teacher_id, COUNT(*) FROM assignments GROUP BY teacher_id"
        ).fetchall()
    )

    violations: list[Violation] = []
    for teacher_id, full_name, target in teachers:
        count = counts.get(teacher_id, 0)
        if count < target:
            violations.append(
                Violation(
                    kind=VIOLATION_COUNT_UNDER,
                    day=None,
                    period=None,
                    detail=f"{full_name}: {count} assigned periods, target {target} "
                    f"(under by {target - count})",
                    refs=[teacher_id],
                )
            )
        elif count > target:
            violations.append(
                Violation(
                    kind=VIOLATION_COUNT_OVER,
                    day=None,
                    period=None,
                    detail=f"{full_name}: {count} assigned periods, target {target} "
                    f"(over by {count - target})",
                    refs=[teacher_id],
                )
            )
    return violations


def check_class_master_locks(db: sqlite3.Connection) -> list[Violation]:
    """For every class_masters row, period 1 on all 5 days of that
    class-section must be that teacher teaching that subject. Missing,
    wrong-teacher, or wrong-subject P1 = violation. See
    docs/specs/FEAT-014.md.
    """
    cur = db.cursor()

    masters = cur.execute(
        "SELECT cm.teacher_id, cm.class_section_id, cm.subject_id, "
        "       t.short_name, s.short_form, cs.name "
        "FROM class_masters cm "
        "JOIN teachers t ON t.id = cm.teacher_id "
        "JOIN subjects s ON s.id = cm.subject_id "
        "JOIN class_sections cs ON cs.id = cm.class_section_id"
    ).fetchall()
    if not masters:
        return []

    violations: list[Violation] = []

    for (
        master_teacher_id,
        cs_id,
        master_subject_id,
        master_name,
        master_subject_name,
        cs_name,
    ) in masters:
        for day in DAYS:
            rows = cur.execute(
                "SELECT id, teacher_id, subject_id FROM assignments "
                "WHERE class_section_id = ? AND day = ? AND period = 1",
                (cs_id, day),
            ).fetchall()

            if len(rows) == 0:
                violations.append(
                    Violation(
                        kind=VIOLATION_MASTER_LOCK_MISSING,
                        day=day,
                        period=1,
                        detail=f"{cs_name} day {day} period 1: class-master lock "
                        f"missing — {master_name} should be teaching "
                        f"{master_subject_name} (P1 is reserved for the "
                        f"class master)",
                        refs=[cs_id],
                    )
                )
                continue

            if len(rows) == 1:
                row_id, actual_teacher_id, actual_subject_id = rows[0]
                if (
                    actual_teacher_id == master_teacher_id
                    and actual_subject_id == master_subject_id
                ):
                    continue

                if actual_teacher_id == SENTINEL_TEACHER_ID:
                    detail = (
                        f"{cs_name} day {day} period 1: class-master lock "
                        f"broken — master {master_name} is no longer assigned "
                        f"(P1 orphaned to Unassigned); needs a new master or "
                        f"reassignment"
                    )
                elif actual_teacher_id == master_teacher_id:
                    detail = (
                        f"{cs_name} day {day} period 1: class-master lock "
                        f"violated — {master_name} is teaching the wrong "
                        f"subject at P1 (expected {master_subject_name})"
                    )
                else:
                    detail = (
                        f"{cs_name} day {day} period 1: class-master lock "
                        f"violated — expected {master_name}/{master_subject_name}, "
                        f"found a different teacher"
                    )
                violations.append(
                    Violation(
                        kind=VIOLATION_MASTER_LOCK_WRONG_TEACHER,
                        day=day,
                        period=1,
                        detail=detail,
                        refs=[row_id],
                    )
                )
                continue

            ids = sorted(r[0] for r in rows)
            master_row_present = any(
                r[1] == master_teacher_id and r[2] == master_subject_id for r in rows
            )
            presence_note = (
                "the master's correct row is present but not exclusive"
                if master_row_present
                else "the master's correct row is absent entirely"
            )
            violations.append(
                Violation(
                    kind=VIOLATION_MASTER_LOCK_WRONG_TEACHER,
                    day=day,
                    period=1,
                    detail=f"{cs_name} day {day} period 1: class-master lock "
                    f"violated — the reserved cell is double-booked "
                    f"({len(rows)} rows); {presence_note}",
                    refs=ids,
                )
            )

    return violations


def check_block_integrity(db: sqlite3.Connection) -> list[Violation]:
    """For each elective_blocks row: both rooms (computer_room_id,
    bio_room_id — the grade's own two class-sections) have exactly the
    block's own correct assignment row; both block teachers are otherwise
    free at that (day, period); a NULL room means the block is still
    incomplete. See docs/specs/FEAT-015.md.
    """
    cur = db.cursor()

    blocks = cur.execute(
        "SELECT id, grade, day, period, computer_teacher_id, bio_teacher_id, "
        "       computer_room_id, bio_room_id FROM elective_blocks"
    ).fetchall()
    if not blocks:
        return []

    violations: list[Violation] = []

    for (
        block_id,
        grade,
        day,
        period,
        comp_teacher_id,
        bio_teacher_id,
        comp_room_id,
        bio_room_id,
    ) in blocks:
        for label, expected_teacher_id, room_id in (
            ("Computer", comp_teacher_id, comp_room_id),
            ("Biology", bio_teacher_id, bio_room_id),
        ):
            if room_id is None:
                violations.append(
                    Violation(
                        kind=VIOLATION_BLOCK_INTEGRITY,
                        day=day,
                        period=period,
                        detail=f"Block {block_id} (grade {grade}): {label} room not "
                        f"yet set — block is incomplete",
                        refs=[block_id],
                    )
                )
                continue

            rows = cur.execute(
                "SELECT id, teacher_id, group_type, block_id FROM assignments "
                "WHERE class_section_id = ? AND day = ? AND period = ?",
                (room_id, day, period),
            ).fetchall()

            if len(rows) == 0:
                violations.append(
                    Violation(
                        kind=VIOLATION_BLOCK_INTEGRITY,
                        day=day,
                        period=period,
                        detail=f"Block {block_id} (grade {grade}): {label} room "
                        f"has no assignment row for this block "
                        f"(expected teacher_id={expected_teacher_id})",
                        refs=[block_id, room_id],
                    )
                )
            elif len(rows) == 1:
                row_id, actual_teacher_id, group_type, actual_block_id = rows[0]
                if not (
                    actual_teacher_id == expected_teacher_id
                    and group_type == "elective_block"
                    and actual_block_id == block_id
                ):
                    violations.append(
                        Violation(
                            kind=VIOLATION_BLOCK_INTEGRITY,
                            day=day,
                            period=period,
                            detail=f"Block {block_id} (grade {grade}): {label} room "
                            f"row does not match — expected "
                            f"teacher_id={expected_teacher_id}, "
                            f"group_type='elective_block', block_id={block_id}; "
                            f"found teacher_id={actual_teacher_id}, "
                            f"group_type='{group_type}', block_id={actual_block_id}",
                            refs=[block_id, row_id],
                        )
                    )
            else:
                ids = sorted(r[0] for r in rows)
                violations.append(
                    Violation(
                        kind=VIOLATION_BLOCK_INTEGRITY,
                        day=day,
                        period=period,
                        detail=f"Block {block_id} (grade {grade}): {label} room "
                        f"is double-booked ({len(rows)} rows) — this room's "
                        f"slot must be exclusively the block's",
                        refs=[block_id] + ids,
                    )
                )

        checked: set[int] = set()
        for label, teacher_id in (
            ("Computer", comp_teacher_id),
            ("Biology", bio_teacher_id),
        ):
            if teacher_id in checked:
                continue
            checked.add(teacher_id)

            teacher_rows = cur.execute(
                "SELECT id FROM assignments WHERE teacher_id = ? AND day = ? "
                "AND period = ?",
                (teacher_id, day, period),
            ).fetchall()
            if len(teacher_rows) > 1:
                ids = sorted(r[0] for r in teacher_rows)
                role_note = (
                    "playing both Computer and Biology roles for this block"
                    if comp_teacher_id == bio_teacher_id
                    else f"{label} teacher"
                )
                violations.append(
                    Violation(
                        kind=VIOLATION_BLOCK_INTEGRITY,
                        day=day,
                        period=period,
                        detail=f"Block {block_id} (grade {grade}): teacher_id="
                        f"{teacher_id} ({role_note}) is not free at day {day} "
                        f"period {period} — appears in {len(teacher_rows)} cells",
                        refs=[block_id] + ids,
                    )
                )

    return violations


def format_conservation_status(violations: list[Violation], expected_total: int) -> str:
    """Derive the headline status string from check_conservation's output.
    Pure, no UI, no db access — testable in isolation per CLAUDE.md law 4.2.
    """
    open_count = sum(1 for v in violations if v.kind == VIOLATION_UNASSIGNED_CELL)
    clash_count = sum(1 for v in violations if v.kind == VIOLATION_DOUBLE_BOOKED_CELL)
    assigned = expected_total - open_count
    return f"{assigned}/{expected_total} assigned — {open_count} open, {clash_count} clashes"


def check_weekly_regular_columns(db: sqlite3.Connection) -> list[Violation]:
    """docs/specs/FEAT-090.md §5. A regular subject is taught by one teacher
    for the whole week; a period holding two or more parts is either a
    deliberate split (Req 12a, recorded in `split_regular_slots`) or damage.

    This is the gap that let the shipped app fragment a subject silently.
    `check_split_regular` inspects the day-partition of any multi-part
    period and passes it when the days divide cleanly — which they do after
    a per-day move has scattered Maths across two periods. Provenance is the
    only thing that distinguishes the two cases, so provenance is recorded.

    Deliberately NOT part of `run_all_validations`: it is a structural
    check on how the timetable was built, and the fixtures that predate the
    registry are not wrong, merely unregistered. The Validation tab shows it
    as its own section.
    """
    registered = {
        (cs_id, period)
        for cs_id, period in db.execute(
            "SELECT class_section_id, period FROM split_regular_slots"
        )
    }
    rows = db.execute(
        "SELECT a.class_section_id, cs.name, a.period, a.teacher_id, a.subject_id "
        "FROM assignments a JOIN class_sections cs ON cs.id = a.class_section_id "
        "WHERE a.slot_type = 'regular'"
    ).fetchall()

    parts: dict[tuple[int, int], set] = defaultdict(set)
    names: dict[int, str] = {}
    for cs_id, cs_name, period, teacher_id, subject_id in rows:
        parts[(cs_id, period)].add((teacher_id, subject_id))
        names[cs_id] = cs_name

    violations: list[Violation] = []
    for (cs_id, period), combos in sorted(parts.items()):
        if len(combos) <= 1 or (cs_id, period) in registered:
            continue
        violations.append(
            Violation(
                kind=VIOLATION_FRAGMENTED_COLUMN,
                day=None,
                period=period,
                detail=(
                    f"{names[cs_id]} period {period}: {len(combos)} different "
                    f"subjects share this period across the week, and it is not "
                    f"a registered split — a whole-week subject has been broken up"
                ),
                refs=[cs_id],
            )
        )
    return violations


def run_all_validations(db: sqlite3.Connection) -> list[Violation]:
    """Calls check_conservation, check_split_regular, check_teacher_clashes,
    check_vacancies, check_period_counts, check_class_master_locks, and
    check_block_integrity, in that fixed order, and concatenates their
    results into one flat list. No deduplication, no re-sorting across
    functions, no filtering, no second return value. Exceptions from any
    of the seven propagate unmodified. See docs/specs/FEAT-016.md.
    """
    violations: list[Violation] = []
    violations += check_conservation(db)
    violations += check_split_regular(db)
    violations += check_teacher_clashes(db)
    violations += check_vacancies(db)
    violations += check_period_counts(db)
    violations += check_class_master_locks(db)
    violations += check_block_integrity(db)
    return violations


def group_violations_by_kind(violations: list[Violation]) -> dict[str, list[Violation]]:
    """Group a flat violation list by its `kind` field, preserving each
    group's relative order from the input list. Pure, no db access, no UI.
    See docs/specs/FEAT-016.md §2.4.
    """
    grouped: dict[str, list[Violation]] = {}
    for v in violations:
        grouped.setdefault(v.kind, []).append(v)
    return grouped
