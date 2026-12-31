"""Tests for FEAT-013 (check_teacher_clashes / check_vacancies /
check_period_counts) — docs/specs/FEAT-013.md.

Red phase: none of the three functions exists in timetable.validation yet,
so importing them below must fail (ImportError), causing every test in
this file to error at collection rather than pass or skip.

Self-contained: does not import fixture helpers from tests/test_validation.py
or tests/test_split_regular.py (untouched by this task).
"""

from timetable.db import init_db
from timetable.models import (
    SENTINEL_TEACHER_ID,
    VIOLATION_COUNT_OVER,
    VIOLATION_COUNT_UNDER,
    VIOLATION_DOUBLE_BOOKED_CELL,
    VIOLATION_TEACHER_CLASH,
    VIOLATION_UNASSIGNED_CELL,
    VIOLATION_VACANCY,
)
from timetable.validation import (
    check_conservation,
    check_period_counts,
    check_teacher_clashes,
    check_vacancies,
)

# Not yet defined in timetable.models — FEAT-013.md §B.3 introduces this kind.
# The build phase must add VIOLATION_OPEN_SLOT to models.py.
VIOLATION_OPEN_SLOT = "open_slot"

DAYS = range(1, 6)


def _add_teacher(
    conn, teacher_id, short_name="A", target_periods=35, active=1, full_name=None
):
    if full_name is None:
        full_name = f"Teacher {teacher_id}"
    conn.execute(
        "INSERT INTO teachers "
        "(id, full_name, short_name, designation, target_periods, active, left_date) "
        "VALUES (?, ?, ?, ?, ?, ?, NULL)",
        (teacher_id, full_name, short_name, None, target_periods, active),
    )


def _add_subject(conn, subject_id, name="Subj"):
    conn.execute(
        "INSERT INTO subjects (id, canonical_name, short_form) VALUES (?, ?, ?)",
        (subject_id, name, name[:12]),
    )


def _add_section(conn, section_id, name, capacity=7, extras=0):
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


def _add_elective_block(
    conn,
    block_id,
    grade,
    day,
    period,
    computer_teacher_id,
    bio_teacher_id,
    comp_room,
    bio_room,
):
    conn.execute(
        "INSERT INTO elective_blocks "
        "(id, grade, day, period, computer_teacher_id, bio_teacher_id, "
        "computer_room_id, bio_room_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            block_id,
            grade,
            day,
            period,
            computer_teacher_id,
            bio_teacher_id,
            comp_room,
            bio_room,
        ),
    )


def _base_db():
    return init_db(":memory:")


# ===========================================================================
# PART A — check_teacher_clashes
# ===========================================================================


def test_check_teacher_clashes_clean_no_violation():
    conn = _base_db()
    _add_teacher(conn, 1, "Bilal")
    _add_subject(conn, 1, "Comp")
    _add_section(conn, 100, "6-A")
    _add_assignment(conn, 1, 100, 1, 1, "regular", subject_id=1)
    conn.commit()

    assert check_teacher_clashes(conn) == []


def test_check_teacher_clashes_two_single_rows_reports_clash():
    conn = _base_db()
    _add_teacher(conn, 1, "Umair")
    _add_subject(conn, 1, "Comp")
    _add_section(conn, 100, "8-A")
    _add_section(conn, 101, "8-B")
    id1 = _add_assignment(
        conn, 1, 100, 1, 5, "regular", subject_id=1, group_type="single"
    )
    id2 = _add_assignment(
        conn, 1, 101, 1, 5, "regular", subject_id=1, group_type="single"
    )
    conn.commit()

    violations = check_teacher_clashes(conn)

    assert len(violations) == 1
    v = violations[0]
    assert v.kind == VIOLATION_TEACHER_CLASH
    assert v.day == 1
    assert v.period == 5
    assert v.refs == sorted([id1, id2])


def test_check_teacher_clashes_combined_ab_pair_not_flagged():
    conn = _base_db()
    _add_teacher(conn, 1, "Bilal")
    _add_subject(conn, 1, "Comp")
    _add_section(conn, 100, "10-A")
    _add_section(conn, 101, "10-B")
    _add_assignment(
        conn, 1, 100, 1, 3, "regular", subject_id=1, group_type="combined_AB"
    )
    _add_assignment(
        conn, 1, 101, 1, 3, "regular", subject_id=1, group_type="combined_AB"
    )
    conn.commit()

    assert check_teacher_clashes(conn) == []


def test_check_teacher_clashes_elective_block_different_teachers_not_flagged():
    conn = _base_db()
    _add_teacher(conn, 1, "Bilal")
    _add_teacher(conn, 2, "Sadia")
    _add_subject(conn, 1, "Comp")
    _add_subject(conn, 2, "Bio")
    _add_section(conn, 100, "9-A")
    _add_section(conn, 101, "9-B")
    _add_elective_block(conn, 1, "9", 1, 2, 1, 2, 100, 101)
    _add_assignment(
        conn,
        1,
        100,
        1,
        2,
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
        2,
        "regular",
        subject_id=2,
        group_type="elective_block",
        block_id=1,
    )
    conn.commit()

    assert check_teacher_clashes(conn) == []


def test_check_teacher_clashes_sentinel_excluded_no_false_positive():
    conn = _base_db()
    _add_subject(conn, 1, "Comp")
    for cs_id in (100, 101, 102, 103, 104):
        _add_section(conn, cs_id, f"S-{cs_id}")
        _add_assignment(
            conn,
            SENTINEL_TEACHER_ID,
            cs_id,
            1,
            1,
            "regular",
            subject_id=1,
            group_type="single",
        )
    conn.commit()

    assert check_teacher_clashes(conn) == []


def test_check_teacher_clashes_broken_pairing_with_extra_row_flagged():
    conn = _base_db()
    _add_teacher(conn, 1, "Bilal")
    _add_subject(conn, 1, "Comp")
    _add_section(conn, 100, "10-A")
    _add_section(conn, 101, "10-B")
    _add_section(conn, 102, "10-C")
    id1 = _add_assignment(
        conn, 1, 100, 1, 3, "regular", subject_id=1, group_type="combined_AB"
    )
    id2 = _add_assignment(
        conn, 1, 101, 1, 3, "regular", subject_id=1, group_type="combined_AB"
    )
    id3 = _add_assignment(
        conn, 1, 102, 1, 3, "regular", subject_id=1, group_type="single"
    )
    conn.commit()

    violations = check_teacher_clashes(conn)

    assert len(violations) == 1
    v = violations[0]
    assert v.kind == VIOLATION_TEACHER_CLASH
    assert v.refs == sorted([id1, id2, id3])


def test_check_teacher_clashes_combined_ab_same_section_flagged():
    conn = _base_db()
    _add_teacher(conn, 1, "Bilal")
    _add_subject(conn, 1, "Comp")
    _add_section(conn, 100, "10-A")
    id1 = _add_assignment(
        conn, 1, 100, 1, 3, "regular", subject_id=1, group_type="combined_AB"
    )
    id2 = _add_assignment(
        conn, 1, 100, 1, 3, "regular", subject_id=1, group_type="combined_AB"
    )
    conn.commit()

    clash_violations = check_teacher_clashes(conn)
    assert len(clash_violations) == 1
    assert clash_violations[0].kind == VIOLATION_TEACHER_CLASH
    assert clash_violations[0].refs == sorted([id1, id2])

    conservation_violations = check_conservation(conn)
    double_booked = [
        v
        for v in conservation_violations
        if v.kind == VIOLATION_DOUBLE_BOOKED_CELL and v.day == 1 and v.period == 3
    ]
    assert len(double_booked) == 1


def test_check_teacher_clashes_never_raises_and_always_returns_list():
    assert isinstance(check_teacher_clashes(_base_db()), list)
    conn = _base_db()
    _add_teacher(conn, 1, "A")
    _add_subject(conn, 1, "X")
    _add_section(conn, 100, "1-A")
    _add_assignment(conn, 1, 100, 1, 1, "regular", subject_id=1)
    conn.commit()
    assert isinstance(check_teacher_clashes(conn), list)


# ===========================================================================
# PART B — check_vacancies
# ===========================================================================


def test_check_vacancies_true_vacancy_reports_violation():
    conn = _base_db()
    _add_teacher(conn, 1, "A")
    _add_subject(conn, 1, "Comp")
    _add_section(conn, 100, "6-A", capacity=7, extras=0)
    # Wednesday (day=3): only 6 of 7 regular periods filled — period 7 is a hole.
    for period in range(1, 7):
        _add_assignment(conn, 1, 100, 3, period, "regular", subject_id=1)
    conn.commit()

    violations = check_vacancies(conn)
    vacancy = [v for v in violations if v.kind == VIOLATION_VACANCY and v.day == 3]

    assert len(vacancy) == 1
    v = vacancy[0]
    assert v.refs == [100]
    assert v.detail == "6-A day 3: 6 of 7 regular periods filled (short by 1)"


def test_check_vacancies_orphaned_slot_reports_open_not_vacancy():
    conn = _base_db()
    _add_subject(conn, 1, "Islamiat")
    conn.execute("UPDATE subjects SET short_form='Isl' WHERE id=1")
    _add_section(conn, 100, "7-A", capacity=7, extras=0)
    # Fill all 7 regular periods on Tuesday (day=2); period 2 is orphaned
    # (sentinel-owned) but still present, so capacity is fully met.
    _add_teacher(conn, 1, "A")
    for period in range(1, 8):
        teacher = SENTINEL_TEACHER_ID if period == 2 else 1
        _add_assignment(conn, teacher, 100, 2, period, "regular", subject_id=1)
    conn.commit()

    violations = check_vacancies(conn)

    open_slots = [v for v in violations if v.kind == VIOLATION_OPEN_SLOT]
    assert len(open_slots) == 1
    v = open_slots[0]
    assert v.day == 2
    assert v.period == 2
    assert v.detail == "7-A day 2 period 2: open — orphaned, needs a teacher (Isl)"

    vacancies_for_day2 = [
        v
        for v in violations
        if v.kind == VIOLATION_VACANCY and v.day == 2 and v.refs == [100]
    ]
    assert vacancies_for_day2 == []


def test_check_vacancies_empty_tukra_not_a_vacancy():
    conn = _base_db()
    _add_teacher(conn, 1, "A")
    _add_subject(conn, 1, "Comp")
    _add_section(conn, 100, "2-A", capacity=5, extras=2)
    for day in DAYS:
        for period in range(1, 6):
            _add_assignment(conn, 1, 100, day, period, "regular", subject_id=1)
        # Only one of the two daily tukra periods filled; period 7 tukra is
        # completely empty (0 rows) every day.
        _add_assignment(conn, 1, 100, day, 6, "tukra", subject_id=1)
    conn.commit()

    assert check_vacancies(conn) == []


def test_check_vacancies_independent_of_conservation_when_cells_full():
    conn = _base_db()
    _add_teacher(conn, 1, "A")
    _add_subject(conn, 1, "Comp")
    _add_section(conn, 100, "3-A", capacity=5, extras=2)
    # Day 1: all 7 cells filled (conservation-clean for this section/day),
    # but only 3 rows are labeled 'regular' against capacity=5 (4 mislabeled
    # as 'tukra' instead of the expected 2).
    for period in range(1, 4):
        _add_assignment(conn, 1, 100, 1, period, "regular", subject_id=1)
    for period in range(4, 8):
        _add_assignment(conn, 1, 100, 1, period, "tukra", subject_id=1)
    conn.commit()

    vacancy_violations = check_vacancies(conn)
    day1_vacancy = [
        v for v in vacancy_violations if v.kind == VIOLATION_VACANCY and v.day == 1
    ]
    assert len(day1_vacancy) == 1
    assert (
        day1_vacancy[0].detail
        == "3-A day 1: 3 of 5 regular periods filled (short by 2)"
    )

    conservation_violations = check_conservation(conn)
    day1_conservation = [
        v for v in conservation_violations if v.refs and 100 in v.refs and v.day == 1
    ]
    assert day1_conservation == []


def test_check_vacancies_runs_regardless_of_holes_present():
    conn = _base_db()
    _add_teacher(conn, 1, "A")
    _add_subject(conn, 1, "Comp")
    _add_section(conn, 100, "4-A", capacity=5, extras=2)
    # Day 1: period 7 is a genuine hole (0 rows); of the remaining 6 filled
    # cells, only 3 are labeled 'regular' against capacity=5.
    for period in range(1, 4):
        _add_assignment(conn, 1, 100, 1, period, "regular", subject_id=1)
    for period in range(4, 7):
        _add_assignment(conn, 1, 100, 1, period, "tukra", subject_id=1)
    conn.commit()

    conservation_violations = check_conservation(conn)
    hole = [
        v
        for v in conservation_violations
        if v.kind == VIOLATION_UNASSIGNED_CELL and v.day == 1 and v.period == 7
    ]
    assert len(hole) == 1

    vacancy_violations = check_vacancies(conn)
    day1_vacancy = [
        v for v in vacancy_violations if v.kind == VIOLATION_VACANCY and v.day == 1
    ]
    assert len(day1_vacancy) == 1
    assert (
        day1_vacancy[0].detail
        == "4-A day 1: 3 of 5 regular periods filled (short by 2)"
    )


def test_check_vacancies_combined_ab_counts_like_single():
    conn = _base_db()
    _add_teacher(conn, 1, "A")
    _add_teacher(conn, 2, "B")
    _add_subject(conn, 1, "Comp")
    _add_section(conn, 100, "10-A", capacity=5, extras=0)
    _add_section(conn, 101, "10-B", capacity=5, extras=0)
    # 4 ordinary regular rows + 1 combined_AB regular row = capacity(5) met.
    for period in range(1, 5):
        _add_assignment(conn, 1, 100, 1, period, "regular", subject_id=1)
    _add_assignment(
        conn, 1, 100, 1, 5, "regular", subject_id=1, group_type="combined_AB"
    )
    _add_assignment(
        conn, 1, 101, 1, 5, "regular", subject_id=1, group_type="combined_AB"
    )
    for period in range(1, 5):
        _add_assignment(conn, 1, 101, 1, period, "regular", subject_id=1)
    conn.commit()

    violations = check_vacancies(conn)
    day1_vacancies = [
        v
        for v in violations
        if v.kind == VIOLATION_VACANCY and v.day == 1 and v.refs[0] in (100, 101)
    ]
    assert day1_vacancies == []


def test_check_vacancies_derives_capacity_not_hardcoded():
    conn = _base_db()
    _add_teacher(conn, 1, "A")
    _add_subject(conn, 1, "Comp")
    _add_section(conn, 100, "1-A", capacity=6, extras=1)
    for period in range(1, 5):
        _add_assignment(conn, 1, 100, 1, period, "regular", subject_id=1)
    conn.commit()

    violations = check_vacancies(conn)
    day1_vacancy = [v for v in violations if v.kind == VIOLATION_VACANCY and v.day == 1]

    assert len(day1_vacancy) == 1
    assert (
        day1_vacancy[0].detail
        == "1-A day 1: 4 of 6 regular periods filled (short by 2)"
    )


def test_check_vacancies_never_raises_and_always_returns_list():
    assert isinstance(check_vacancies(_base_db()), list)
    conn = _base_db()
    _add_section(conn, 100, "1-A")
    conn.commit()
    assert isinstance(check_vacancies(conn), list)


# ===========================================================================
# PART C — check_period_counts
# ===========================================================================


def test_check_period_counts_under_target_reports_delta():
    conn = _base_db()
    _add_teacher(conn, 1, "A", target_periods=25)
    _add_subject(conn, 1, "Comp")
    _add_section(conn, 100, "1-A")
    for period in range(1, 11):
        day = ((period - 1) % 5) + 1
        _add_assignment(
            conn, 1, 100, day, ((period - 1) // 5) + 1, "regular", subject_id=1
        )
    conn.commit()

    violations = check_period_counts(conn)

    assert len(violations) == 1
    v = violations[0]
    assert v.kind == VIOLATION_COUNT_UNDER
    assert v.refs == [1]
    assert v.day is None
    assert v.period is None
    assert v.detail == "Teacher 1: 10 assigned periods, target 25 (under by 15)"


def test_check_period_counts_over_target_reports_delta():
    conn = _base_db()
    _add_teacher(conn, 1, "A", target_periods=25)
    _add_subject(conn, 1, "Comp")
    _add_section(conn, 100, "1-A", capacity=7, extras=0)
    _add_section(conn, 101, "1-B", capacity=7, extras=0)
    count = 0
    for cs_id in (100, 101):
        for day in DAYS:
            for period in range(1, 8):
                if count >= 28:
                    break
                _add_assignment(conn, 1, cs_id, day, period, "regular", subject_id=1)
                count += 1
    conn.commit()
    assert count == 28

    violations = check_period_counts(conn)

    assert len(violations) == 1
    v = violations[0]
    assert v.kind == VIOLATION_COUNT_OVER
    assert v.refs == [1]
    assert v.detail == "Teacher 1: 28 assigned periods, target 25 (over by 3)"


def test_check_period_counts_exact_target_is_clean():
    conn = _base_db()
    _add_teacher(conn, 1, "A", target_periods=10)
    _add_subject(conn, 1, "Comp")
    _add_section(conn, 100, "1-A")
    for period in range(1, 11):
        day = ((period - 1) % 5) + 1
        _add_assignment(
            conn, 1, 100, day, ((period - 1) // 5) + 1, "regular", subject_id=1
        )
    conn.commit()

    assert check_period_counts(conn) == []


def test_check_period_counts_sentinel_excluded():
    conn = _base_db()
    _add_subject(conn, 1, "Comp")
    _add_section(conn, 100, "1-A", capacity=7, extras=0)
    for day in DAYS:
        for period in range(1, 8):
            _add_assignment(
                conn, SENTINEL_TEACHER_ID, 100, day, period, "regular", subject_id=1
            )
    conn.commit()

    violations = check_period_counts(conn)

    assert not any(SENTINEL_TEACHER_ID in v.refs for v in violations)


def test_check_period_counts_inactive_teacher_still_checked():
    conn = _base_db()
    _add_teacher(conn, 1, "A", target_periods=15, active=0)
    _add_subject(conn, 1, "Comp")
    _add_section(conn, 100, "1-A")
    for period in range(1, 6):
        _add_assignment(conn, 1, 100, period, 1, "regular", subject_id=1)
    conn.commit()

    violations = check_period_counts(conn)

    assert len(violations) == 1
    v = violations[0]
    assert v.kind == VIOLATION_COUNT_UNDER
    assert v.refs == [1]
    assert v.detail == "Teacher 1: 5 assigned periods, target 15 (under by 10)"


def test_check_period_counts_teacher_departure_scenario_combined_with_open_slots():
    conn = _base_db()
    # Zulfiqar has left: active=0, target_periods unchanged, but his 5 rows
    # are already orphaned to the sentinel (simulating remove_teacher's effect).
    _add_teacher(conn, 1, "Mud", target_periods=5, active=0, full_name="Zulfiqar")
    _add_subject(conn, 1, "P.St")
    _add_section(conn, 100, "10-A", capacity=7, extras=0)
    for period in range(1, 6):
        _add_assignment(
            conn, SENTINEL_TEACHER_ID, 100, 1, period, "regular", subject_id=1
        )
    conn.commit()

    period_violations = check_period_counts(conn)
    zulfiqar_violations = [v for v in period_violations if v.refs == [1]]
    assert len(zulfiqar_violations) == 1
    assert zulfiqar_violations[0].kind == VIOLATION_COUNT_UNDER
    assert zulfiqar_violations[0].detail == (
        "Zulfiqar: 0 assigned periods, target 5 (under by 5)"
    )

    vacancy_violations = check_vacancies(conn)
    open_slots = [v for v in vacancy_violations if v.kind == VIOLATION_OPEN_SLOT]
    assert len(open_slots) == 5


def test_check_period_counts_tukra_counts_toward_total():
    conn = _base_db()
    _add_teacher(conn, 1, "A", target_periods=10)
    _add_subject(conn, 1, "Comp")
    _add_section(conn, 100, "1-A")
    # 6 regular rows: period 1 on every day, plus one extra on day 1 period 3.
    for day in DAYS:
        _add_assignment(conn, 1, 100, day, 1, "regular", subject_id=1)
    _add_assignment(conn, 1, 100, 1, 3, "regular", subject_id=1)
    # 4 tukra rows: period 2 on days 1-4.
    for day in (1, 2, 3, 4):
        _add_assignment(conn, 1, 100, day, 2, "tukra", subject_id=1)
    conn.commit()

    # 6 regular + 4 tukra = 10 total, matching target exactly.
    assert check_period_counts(conn) == []


def test_check_period_counts_never_raises_and_always_returns_list():
    assert isinstance(check_period_counts(_base_db()), list)
    conn = _base_db()
    _add_teacher(conn, 1, "A")
    conn.commit()
    assert isinstance(check_period_counts(conn), list)
