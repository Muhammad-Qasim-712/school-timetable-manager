"""FEAT-102 — period 1 and the 9th/10th Comp/Bio pair are never touched by a
generated plan, and the pair reads as one split period of both sections.

Synthetic fixture roster only (tests/fixtures/test_seed.sql): 9-A=7, 9-B=8,
10-A=9, 10-B=10; subjects Biology=7, Computer=8; teacher 1 is Bilal and 12 is
Sadia.
"""

import pytest

from tests.test_resolver import put_column

DAYS = range(1, 6)
NINE_A, NINE_B, TEN_A, TEN_B = 7, 8, 9, 10
BIOLOGY, COMPUTER, MATHS = 7, 8, 3


def _full_class(db, class_section_id, teachers, subject=MATHS):
    for period, teacher in enumerate(teachers, start=1):
        put_column(db, class_section_id, period, teacher, subject)


@pytest.fixture
def grade_nine(db):
    """9-A and 9-B, full weeks, with period 5 entered the way the live
    timetable has it: Computer in 9-A, Biology in 9-B, as two ordinary
    subjects."""
    for period, teacher in enumerate([2, 3, 4, 5, None, 6, 7], start=1):
        if teacher:
            put_column(db, NINE_A, period, teacher, MATHS)
    for period, teacher in enumerate([13, 14, 15, 16, None, 17, 18], start=1):
        if teacher:
            put_column(db, NINE_B, period, teacher, MATHS)
    put_column(db, NINE_A, 5, 1, COMPUTER)
    put_column(db, NINE_B, 5, 12, BIOLOGY)
    db.commit()
    return db


def _pair(db):
    from timetable.operations import find_unpaired_comp_bio, pair_comp_bio

    (pair,) = find_unpaired_comp_bio(db)
    pair_comp_bio(db, pair)
    return pair


# ---------------------------------------------------------------------------
# 1. Period 1 is locked in every class, class master or not
# ---------------------------------------------------------------------------


def test_period_one_is_protected_without_a_class_master(grade_nine):
    from timetable.resolver import load_weekly_slots

    db = grade_nine
    assert db.execute("SELECT COUNT(*) FROM class_masters").fetchone() == (0,)
    slots = load_weekly_slots(db)
    assert slots[(NINE_A, 1)].protected
    assert slots[(NINE_B, 1)].protected
    assert not slots[(NINE_A, 2)].protected


def test_no_plan_moves_period_one_away(grade_nine):
    from timetable.resolver import find_resolution_plans

    assert find_resolution_plans(grade_nine, NINE_A, 1, 3) == []


def test_no_plan_moves_anything_onto_period_one(grade_nine):
    from timetable.resolver import find_resolution_plans

    assert find_resolution_plans(grade_nine, NINE_A, 3, 1) == []


def test_no_staffing_plan_restaffs_period_one(grade_nine):
    from timetable.resolver import find_staffing_plans

    assert find_staffing_plans(grade_nine, NINE_A, 1, 20) == []


def test_is_cell_protected_locks_period_one_without_a_master(grade_nine):
    from timetable.operations import is_cell_protected

    assert is_cell_protected(grade_nine, NINE_A, 3, 1)
    assert not is_cell_protected(grade_nine, NINE_A, 3, 2)


def test_auto_resolve_refuses_period_one(golden_timetable_db):
    pytest.importorskip("ortools")
    from timetable.solver import auto_resolve_move

    db = golden_timetable_db
    (row_id,) = db.execute(
        "SELECT id FROM assignments WHERE class_section_id = 2 AND day = 1 AND period = 1"
    ).fetchone()
    result = auto_resolve_move(db, row_id, 1, 3, time_limit_seconds=5)
    assert not result.feasible and result.solver_status.startswith("LOCKED")

    (row_id,) = db.execute(
        "SELECT id FROM assignments WHERE class_section_id = 2 AND day = 1 AND period = 3"
    ).fetchone()
    result = auto_resolve_move(db, row_id, 1, 1, time_limit_seconds=5)
    assert not result.feasible and result.solver_status.startswith("LOCKED")


def test_touches_lock_discards_a_plan_through_period_one(grade_nine):
    """The final safety net: whatever the search produces, a step from or to
    period 1 discards the whole plan."""
    from timetable.resolver import MoveStep, _touches_lock, load_weekly_slots

    slot = load_weekly_slots(grade_nine)[(NINE_A, 2)]
    assert _touches_lock([MoveStep(slot, 2, 1, "x")])
    assert _touches_lock([MoveStep(slot, 1, 2, "x")])
    assert not _touches_lock([MoveStep(slot, 2, 3, "x")])


# ---------------------------------------------------------------------------
# 2. Finding and pairing the Comp/Bio period
# ---------------------------------------------------------------------------


def test_find_unpaired_comp_bio_finds_the_live_pattern(grade_nine):
    from timetable.operations import find_unpaired_comp_bio

    (pair,) = find_unpaired_comp_bio(grade_nine)
    assert (pair.grade, pair.period) == ("9", 5)
    assert (pair.computer_room_id, pair.bio_room_id) == (NINE_A, NINE_B)
    assert (pair.computer_teacher_id, pair.bio_teacher_id) == (1, 12)


def test_find_unpaired_comp_bio_ignores_grade_eight(db):
    """Computer in 6-8 is a whole-class subject; nothing there is a pair."""
    from timetable.operations import find_unpaired_comp_bio

    put_column(db, 5, 3, 1, COMPUTER)  # 8-A
    put_column(db, 6, 3, 12, BIOLOGY)  # 8-B
    db.commit()
    assert find_unpaired_comp_bio(db) == []


def test_find_unpaired_comp_bio_ignores_a_partial_week(db):
    from timetable.operations import find_unpaired_comp_bio

    put_column(db, NINE_A, 5, 1, COMPUTER, days=(1, 2, 3))
    put_column(db, NINE_B, 5, 12, BIOLOGY)
    db.commit()
    assert find_unpaired_comp_bio(db) == []


def test_pairing_is_clean_and_changes_no_teacher_or_count(grade_nine):
    from timetable.operations import find_unpaired_comp_bio, preview_pair_comp_bio
    from timetable.validation import run_all_validations

    db = grade_nine

    def keys(vs):
        return {(v.kind, v.day, v.period, v.detail) for v in vs}

    before = keys(run_all_validations(db))
    rows_before = db.execute(
        "SELECT id, teacher_id, class_section_id, day, period, subject_id "
        "FROM assignments ORDER BY id"
    ).fetchall()
    (pair,) = find_unpaired_comp_bio(db)

    assert not (keys(preview_pair_comp_bio(db, pair)) - before)
    assert db.execute("SELECT COUNT(*) FROM elective_blocks").fetchone() == (0,)

    _pair(db)
    assert db.execute("SELECT COUNT(*) FROM elective_blocks").fetchone() == (5,)
    assert db.execute(
        "SELECT COUNT(*) FROM assignments WHERE group_type = 'elective_block'"
    ).fetchone() == (10,)
    assert (
        db.execute(
            "SELECT id, teacher_id, class_section_id, day, period, subject_id "
            "FROM assignments ORDER BY id"
        ).fetchall()
        == rows_before
    )
    assert not (keys(run_all_validations(db)) - before)
    assert find_unpaired_comp_bio(db) == []


def test_undoing_a_pairing_removes_the_blocks_too(grade_nine):
    from timetable.operations import list_actions, rollback_last_action

    db = grade_nine
    _pair(db)
    assert list_actions(db, 1)[0].description == (
        "Paired Computer/Biology, class 9 period 5"
    )

    rollback_last_action(db)

    assert db.execute("SELECT COUNT(*) FROM elective_blocks").fetchone() == (0,)
    assert db.execute(
        "SELECT COUNT(*) FROM assignments WHERE group_type != 'single'"
    ).fetchone() == (0,)


def test_undoing_a_block_move_restores_its_day_and_period(grade_nine):
    """The update half of the block journal: before FEAT-102 undo reverted a
    moved block's rows but left the block itself at its new place."""
    from timetable.operations import move_block, rollback_last_action

    db = grade_nine
    _pair(db)
    (block_id,) = db.execute("SELECT id FROM elective_blocks WHERE day = 1").fetchone()
    # Free 9-A/9-B period 6 on Monday so the block has somewhere to go.
    db.execute(
        "DELETE FROM assignments WHERE day = 1 AND period = 6 "
        "AND class_section_id IN (?, ?)",
        (NINE_A, NINE_B),
    )
    db.commit()

    move_block(db, block_id, 1, 6)
    assert db.execute(
        "SELECT day, period FROM elective_blocks WHERE id = ?", (block_id,)
    ).fetchone() == (1, 6)

    rollback_last_action(db)
    assert db.execute(
        "SELECT day, period FROM elective_blocks WHERE id = ?", (block_id,)
    ).fetchone() == (1, 5)


def test_pair_all_runs_once_and_does_not_redo_an_undone_pairing(grade_nine):
    from timetable.operations import pair_all_comp_bio_once, rollback_last_action

    db = grade_nine
    assert pair_all_comp_bio_once(db) == 1
    rollback_last_action(db)
    assert pair_all_comp_bio_once(db) == 0, "the user's undo was silently redone"
    assert db.execute("SELECT COUNT(*) FROM elective_blocks").fetchone() == (0,)


def test_the_paired_period_is_never_moved_by_a_plan(grade_nine):
    from timetable.resolver import find_resolution_plans, load_weekly_slots

    db = grade_nine
    _pair(db)
    slots = load_weekly_slots(db)
    assert slots[(NINE_A, 5)].protected and slots[(NINE_B, 5)].protected
    assert find_resolution_plans(db, NINE_A, 5, 3) == []
    assert find_resolution_plans(db, NINE_A, 3, 5) == []


def test_no_plan_anywhere_touches_period_one_or_the_pair(grade_nine):
    """The sweep the user asked for: every request, every plan offered."""
    from timetable.resolver import find_resolution_plans

    db = grade_nine
    _pair(db)
    offered = 0
    for cs in (NINE_A, NINE_B):
        for period in range(2, 8):
            for target in range(2, 8):
                if target == period:
                    continue
                for plan in find_resolution_plans(db, cs, period, target):
                    offered += 1
                    for step in plan.steps:
                        assert 1 not in (step.from_period, step.to_period)
                        assert step.slot.key not in {(NINE_A, 5), (NINE_B, 5)}
    assert offered, "the sweep must actually see some plans"


def test_lock_reason_names_each_lock(grade_nine):
    from timetable.resolver import lock_reason

    db = grade_nine
    _pair(db)
    assert "class teacher" in lock_reason(db, NINE_A, 1)
    assert "Comp/Bio" in lock_reason(db, NINE_B, 5)
    assert lock_reason(db, NINE_A, 3) is None


# ---------------------------------------------------------------------------
# 3. The pair reads as one slot
# ---------------------------------------------------------------------------


def test_class_view_shows_the_pair_once_in_both_sections(grade_nine):
    from timetable.views import generate_class_view

    db = grade_nine
    _pair(db)
    cells = {r.class_section_id: r.cells for r in generate_class_view(db)}
    assert cells[NINE_A][5] == "Comp/Bilal, BIO/Sadia"
    assert cells[NINE_B][5] == "Comp/Bilal, BIO/Sadia"


def test_teacher_view_names_both_sections_and_keeps_the_totals(grade_nine):
    from timetable.views import generate_teacher_view

    db = grade_nine
    totals_before = {r.teacher_id: r.weekly_total for r in generate_teacher_view(db)}
    _pair(db)
    rows = {r.teacher_id: r for r in generate_teacher_view(db)}
    assert rows[1].cells[5] == "Comp/9-A,9-B"
    assert rows[12].cells[5] == "BIO/9-A,9-B"
    assert {t: r.weekly_total for t, r in rows.items()} == totals_before


# ---------------------------------------------------------------------------
# 4. The class teacher is changed by hand
# ---------------------------------------------------------------------------


def test_set_class_teacher_moves_all_five_days_and_keeps_the_subject(grade_nine):
    from timetable.operations import preview_set_class_teacher, set_class_teacher
    from timetable.validation import check_teacher_clashes

    db = grade_nine
    db.execute(
        "INSERT INTO class_masters (teacher_id, class_section_id, subject_id) "
        "VALUES (2, ?, ?)",
        (NINE_A, MATHS),
    )
    db.commit()

    assert check_teacher_clashes_after(db, preview_set_class_teacher, 20) == []
    set_class_teacher(db, NINE_A, 20)

    assert db.execute(
        "SELECT DISTINCT teacher_id, subject_id FROM assignments "
        "WHERE class_section_id = ? AND period = 1",
        (NINE_A,),
    ).fetchall() == [(20, MATHS)]
    assert db.execute(
        "SELECT teacher_id FROM class_masters WHERE class_section_id = ?", (NINE_A,)
    ).fetchone() == (20,)
    assert check_teacher_clashes(db) == []


def check_teacher_clashes_after(db, preview, teacher_id):
    from timetable.models import VIOLATION_TEACHER_CLASH

    return [
        v for v in preview(db, NINE_A, teacher_id) if v.kind == VIOLATION_TEACHER_CLASH
    ]


def test_set_class_teacher_refuses_an_unfilled_period_one(db):
    from timetable.operations import set_class_teacher

    put_column(db, NINE_A, 1, 2, MATHS, days=(1, 2, 3))
    db.commit()
    with pytest.raises(ValueError, match="all five days"):
        set_class_teacher(db, NINE_A, 20)


# ---------------------------------------------------------------------------
# 5. The screens
# ---------------------------------------------------------------------------


def test_a_grid_drop_onto_period_one_is_refused_before_any_planner(db):
    from tests.test_grid_dnd import (
        _cell_containers,
        _controller,
        _drop,
        _rendered,
        _restore_planners,
        _spy_on_both_planners,
    )

    put_column(db, TEN_A, 4, 7, 11)
    db.commit()
    controller = _controller(db, _cell_containers([(7, 4), (7, 1)]))
    calls, originals = _spy_on_both_planners()
    try:
        page = _drop(db, controller, (7, 4), (7, 1))
    finally:
        _restore_planners(originals)

    assert calls["move"] == [] and calls["staff"] == []
    assert "class teacher" in _rendered(page.dialogs[-1]).lower()


def test_class_editor_labels_both_sections_with_the_pair(grade_nine):
    from timetable.ui.class_editor import _load_cells

    db = grade_nine
    _pair(db)
    for cs in (NINE_A, NINE_B):
        cell = _load_cells(db, cs)[(3, 5)]
        assert cell.label == "Comp/Bilal, BIO/Sadia"
        assert cell.group_type == "elective_block"
