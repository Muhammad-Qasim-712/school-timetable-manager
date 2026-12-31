"""Tests for FEAT-016 (run_all_validations + golden regression fixture) —
docs/specs/FEAT-016.md.

Red phase: run_all_validations and group_violations_by_kind do not exist
in timetable.validation yet, so importing them below must fail
(ImportError), causing every test in this file to error at collection
rather than pass or skip.
"""

from timetable.db import init_db
from timetable.models import (
    VIOLATION_COUNT_UNDER,
    VIOLATION_SPLIT_REGULAR_GAP,
    VIOLATION_UNASSIGNED_CELL,
    VIOLATION_VACANCY,
    Violation,
)
from timetable.validation import (
    check_block_integrity,
    check_class_master_locks,
    check_conservation,
    check_period_counts,
    check_split_regular,
    check_teacher_clashes,
    check_vacancies,
    group_violations_by_kind,
    run_all_validations,
)

# Exact pinned check_period_counts output against golden_timetable_db —
# derived by actually running check_period_counts (FEAT-013, already
# implemented) against tests/golden_fixture.py's build_golden_timetable().
# See docs/specs/FEAT-016.md §2.4.5/§2.9 step 6: this specific distribution
# (which 6 of 27 teachers absorb the +15 gap) is an implementation choice
# of tests/golden_fixture.py, not a value FEAT-016.md mandates.
GOLDEN_PERIOD_COUNTS_PINNED = [
    Violation(
        kind="count_over_target",
        day=None,
        period=None,
        detail="Mr. Muhammad Bilal, C/Ins: 31 assigned periods, target 27 (over by 4)",
        refs=[1],
    ),
    Violation(
        kind="count_over_target",
        day=None,
        period=None,
        detail="Mr. Umair Ahmed: 29 assigned periods, target 27 (over by 2)",
        refs=[3],
    ),
    Violation(
        kind="count_over_target",
        day=None,
        period=None,
        detail="Mr. Haroon Ali: 28 assigned periods, target 27 (over by 1)",
        refs=[5],
    ),
    Violation(
        kind="count_over_target",
        day=None,
        period=None,
        detail="Ms. Irfan Begum: 27 assigned periods, target 26 (over by 1)",
        refs=[8],
    ),
    Violation(
        kind="count_over_target",
        day=None,
        period=None,
        detail="Mr. Waleed Maqsood: 26 assigned periods, target 25 (over by 1)",
        refs=[9],
    ),
    Violation(
        kind="count_over_target",
        day=None,
        period=None,
        detail="Mrs. Rabia Khan: 33 assigned periods, target 27 (over by 6)",
        refs=[20],
    ),
]


def _add_teacher(conn, teacher_id, short_name="A", target_periods=35, active=1):
    conn.execute(
        "INSERT INTO teachers "
        "(id, full_name, short_name, designation, target_periods, active, left_date) "
        "VALUES (?, ?, ?, ?, ?, ?, NULL)",
        (teacher_id, f"Teacher {teacher_id}", short_name, None, target_periods, active),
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
        (section_id, name, "10", "A", capacity, extras),
    )


def _add_assignment(conn, teacher_id, section_id, day, period, slot_type, subject_id):
    cur = conn.execute(
        "INSERT INTO assignments "
        "(teacher_id, class_section_id, day, period, slot_type, subject_id) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (teacher_id, section_id, day, period, slot_type, subject_id),
    )
    return cur.lastrowid


def _gap_scenario_db():
    """A synthetic DB reproducing FEAT-012.md §4.3's gap scenario: a
    split-regular pair (2 distinct combos) with day 3 missing entirely.
    Both check_conservation (hole) and check_split_regular (gap) fire on
    the identical cell — exactly the coincident-violation case §2.2
    requires run_all_validations to never deduplicate.
    """
    conn = init_db(":memory:")
    _add_teacher(conn, 1, "A")
    _add_teacher(conn, 2, "B")
    _add_subject(conn, 1, "X")
    _add_subject(conn, 2, "Y")
    _add_section(conn, 100, "10-A")
    for day in (1, 2):
        _add_assignment(conn, 1, 100, day, 4, "regular", 1)
    for day in (4, 5):
        _add_assignment(conn, 2, 100, day, 4, "regular", 2)
    conn.commit()
    return conn


# ===========================================================================
# PART A — run_all_validations: algorithm and policy
# ===========================================================================


def test_run_all_validations_calls_all_seven_in_canonical_order(monkeypatch):
    calls = []
    for i, name in enumerate(
        [
            "check_conservation",
            "check_split_regular",
            "check_teacher_clashes",
            "check_vacancies",
            "check_period_counts",
            "check_class_master_locks",
            "check_block_integrity",
        ],
        start=1,
    ):
        stub_kind = f"STUB_{i}"

        def make_stub(kind):
            def stub(db):
                return [Violation(kind=kind, day=None, period=None, detail="", refs=[])]

            return stub

        monkeypatch.setattr(f"timetable.validation.{name}", make_stub(stub_kind))
        calls.append(stub_kind)

    result = run_all_validations(init_db(":memory:"))

    assert [v.kind for v in result] == calls


def test_run_all_validations_does_not_deduplicate_coincident_violations():
    conn = _gap_scenario_db()

    result = run_all_validations(conn)

    assert any(
        v.kind == VIOLATION_UNASSIGNED_CELL and v.day == 3 and v.period == 4
        for v in result
    )
    assert any(
        v.kind == VIOLATION_SPLIT_REGULAR_GAP and v.day == 3 and v.period == 4
        for v in result
    )


def test_run_all_validations_propagates_exception_from_broken_check(monkeypatch):
    def broken(db):
        raise RuntimeError("simulated bug")

    monkeypatch.setattr("timetable.validation.check_teacher_clashes", broken)

    try:
        run_all_validations(init_db(":memory:"))
        assert False, "expected RuntimeError to propagate"
    except RuntimeError as e:
        assert str(e) == "simulated bug"


def test_run_all_validations_never_raises_on_well_formed_db(db):
    assert isinstance(run_all_validations(db), list)
    assert isinstance(run_all_validations(_gap_scenario_db()), list)


def test_group_violations_by_kind_groups_in_order():
    violations = [
        Violation(kind="a", day=None, period=None, detail="1", refs=[]),
        Violation(kind="b", day=None, period=None, detail="2", refs=[]),
        Violation(kind="a", day=None, period=None, detail="3", refs=[]),
        Violation(kind="c", day=None, period=None, detail="4", refs=[]),
        Violation(kind="a", day=None, period=None, detail="5", refs=[]),
    ]

    grouped = group_violations_by_kind(violations)

    assert set(grouped.keys()) == {"a", "b", "c"}
    assert [v.detail for v in grouped["a"]] == ["1", "3", "5"]
    assert [v.detail for v in grouped["b"]] == ["2"]
    assert [v.detail for v in grouped["c"]] == ["4"]


# ===========================================================================
# PART B — golden fixture: the regression anchor itself
# ===========================================================================


def test_run_all_validations_golden_fixture_is_clean(golden_timetable_db):
    assert check_conservation(golden_timetable_db) == []
    assert check_split_regular(golden_timetable_db) == []
    assert check_teacher_clashes(golden_timetable_db) == []
    assert check_vacancies(golden_timetable_db) == []
    assert check_class_master_locks(golden_timetable_db) == []
    assert check_block_integrity(golden_timetable_db) == []

    period_counts_result = check_period_counts(golden_timetable_db)
    assert period_counts_result == GOLDEN_PERIOD_COUNTS_PINNED

    over_sum = sum(
        int(v.detail.rsplit("over by ", 1)[1].rstrip(")")) for v in period_counts_result
    )
    under_sum = 0
    assert over_sum - under_sum == 15

    assert run_all_validations(golden_timetable_db) == GOLDEN_PERIOD_COUNTS_PINNED


def test_golden_fixture_totals_570_60_630(golden_timetable_db):
    cur = golden_timetable_db.cursor()
    reg, tuk, tot = cur.execute(
        "SELECT (SELECT COUNT(*) FROM assignments WHERE slot_type='regular'), "
        "(SELECT COUNT(*) FROM assignments WHERE slot_type='tukra'), "
        "(SELECT COUNT(*) FROM assignments)"
    ).fetchone()
    assert reg == 570
    assert tuk == 60
    assert tot == 630


def test_golden_fixture_broken_variant_is_not_clean(golden_timetable_db):
    baseline = run_all_validations(golden_timetable_db)
    golden_timetable_db.execute(
        "DELETE FROM assignments WHERE id = (SELECT MIN(id) FROM assignments)"
    )
    golden_timetable_db.commit()

    broken = run_all_validations(golden_timetable_db)

    assert broken != baseline


def test_run_all_validations_injected_split_regular_gap_returns_four_violations_across_four_functions(
    golden_timetable_db,
):
    baseline = run_all_validations(golden_timetable_db)
    row_id = golden_timetable_db.execute(
        "SELECT id FROM assignments WHERE class_section_id=9 AND day=3 AND period=4"
    ).fetchone()[0]
    golden_timetable_db.execute("DELETE FROM assignments WHERE id = ?", (row_id,))
    golden_timetable_db.commit()

    after = run_all_validations(golden_timetable_db)

    assert len(after) == len(baseline) + 4

    new_kinds = [v.kind for v in after if v not in baseline]
    assert sorted(new_kinds) == sorted(
        [
            VIOLATION_UNASSIGNED_CELL,
            VIOLATION_SPLIT_REGULAR_GAP,
            VIOLATION_VACANCY,
            VIOLATION_COUNT_UNDER,
        ]
    )

    zulfiqar_after = [v for v in after if v.refs == [4]]
    assert len(zulfiqar_after) == 1
    assert zulfiqar_after[0].kind == VIOLATION_COUNT_UNDER
    assert zulfiqar_after[0].detail == (
        "Mr. Zulfiqar Hussein: 26 assigned periods, target 27 (under by 1)"
    )


def test_golden_timetable_db_includes_split_regular_slot(golden_timetable_db):
    rows = golden_timetable_db.execute(
        "SELECT day, teacher_id, subject_id, group_type FROM assignments "
        "WHERE class_section_id = 9 AND period = 4 ORDER BY day"
    ).fetchall()
    assert len(rows) == 5
    assert [r[0] for r in rows] == [1, 2, 3, 4, 5]
    for day, teacher_id, subject_id, group_type in rows:
        assert group_type == "combined_AB"
        if day in (1, 2, 3):
            assert (teacher_id, subject_id) == (4, 11)  # Zulfiqar / P.St
        else:
            assert (teacher_id, subject_id) == (5, 13)  # Haroon / TJQ


def test_golden_timetable_db_includes_both_elective_blocks(golden_timetable_db):
    blocks = golden_timetable_db.execute(
        "SELECT id, grade, day, period, computer_teacher_id, bio_teacher_id, "
        "computer_room_id, bio_room_id FROM elective_blocks ORDER BY id"
    ).fetchall()
    assert len(blocks) == 2
    assert blocks[0] == (1, "9", 3, 6, 1, 12, 7, 8)
    assert blocks[1] == (2, "10", 2, 5, 1, 2, 9, 10)

    for block_id, cs_id, day, period, expected_teacher in (
        (1, 7, 3, 6, 1),
        (1, 8, 3, 6, 12),
        (2, 9, 2, 5, 1),
        (2, 10, 2, 5, 2),
    ):
        row = golden_timetable_db.execute(
            "SELECT teacher_id, group_type, block_id FROM assignments "
            "WHERE class_section_id=? AND day=? AND period=?",
            (cs_id, day, period),
        ).fetchone()
        assert row == (expected_teacher, "elective_block", block_id)


def test_golden_timetable_db_includes_three_class_masters_including_single_section_grade(
    golden_timetable_db,
):
    masters = golden_timetable_db.execute(
        "SELECT teacher_id, class_section_id, subject_id FROM class_masters ORDER BY id"
    ).fetchall()
    assert masters == [(1, 1, 9), (6, 11, 2), (7, 15, 1)]

    single_section_grade = golden_timetable_db.execute(
        "SELECT section FROM class_sections WHERE id = 15"
    ).fetchone()[0]
    assert single_section_grade is None


def test_golden_timetable_db_fixture_reusable_across_tests_setup(golden_timetable_db):
    # Mutate this test's own instance of the fixture -- if golden_timetable_db
    # leaked state between tests, the next test (same fixture name, different
    # test function) would inherit this deletion.
    golden_timetable_db.execute("DELETE FROM assignments WHERE id = 1")
    golden_timetable_db.commit()
    assert run_all_validations(golden_timetable_db) != []


def test_golden_timetable_db_fixture_reusable_across_tests(golden_timetable_db):
    # A fresh fixture instance for this test function -- if the previous
    # test's deletion leaked, this would show a hole that isn't in the
    # pinned baseline.
    assert run_all_validations(golden_timetable_db) == GOLDEN_PERIOD_COUNTS_PINNED


# ===========================================================================
# Fresh-DB cross-check (§5.1)
# ===========================================================================


def test_run_all_validations_fresh_db_returns_747_violations(db):
    assert len(run_all_validations(db)) == 747


def test_run_all_validations_fresh_db_kind_breakdown_matches_cross_check(db):
    grouped = group_violations_by_kind(run_all_validations(db))

    assert len(grouped.get(VIOLATION_UNASSIGNED_CELL, [])) == 630
    assert len(grouped.get(VIOLATION_VACANCY, [])) == 90
    assert len(grouped.get(VIOLATION_COUNT_UNDER, [])) == 27
    assert sum(len(v) for v in grouped.values()) == 747
    assert set(grouped.keys()) == {
        VIOLATION_UNASSIGNED_CELL,
        VIOLATION_VACANCY,
        VIOLATION_COUNT_UNDER,
    }
