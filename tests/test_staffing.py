"""RED-phase tests for FEAT-091 — staffing changes with chain resolution.

Where FEAT-090 answers "when is this taught", this feature answers "who
teaches it". The two halves share one search and one approval machinery, so
most of what is tested here is that the existing machinery has been *seeded*
differently — not re-derived.

Fixture builders are reused from `tests/test_resolver.py` rather than
duplicated: a weekly column is a weekly column, and two definitions of it
would be two chances to get it wrong.
"""

import pytest

from tests.test_resolver import put_column, put_tukra_column  # noqa: F401

DAYS = range(1, 6)
SENTINEL = 0


# ---------------------------------------------------------------------------
# 1. The sentinel is not a teacher
#
# An orphaned column has no teacher, so it can neither be kept busy nor keep
# anyone else busy. `_Board` indexes `busy` by (teacher_id, day, period) over
# every regular row including teacher 0, which makes every orphan look like
# the same very over-committed person.
# ---------------------------------------------------------------------------


def test_two_orphaned_columns_do_not_block_each_other(db):
    """THE regression anchor for §2.3.

    10-A and 10-B both have an unstaffed period 4. Neither has a teacher, so
    neither can possibly clash with the other — but both write the key
    (0, day, 4) into `_Board.busy`, so the second silently overwrites the
    first and `blockers()` reports a clash between two columns that have
    nobody in them.

    Reachable today: removing a teacher orphans their whole workload (the
    PTI's departure orphaned 19 periods), and any two of those sharing a
    period are enough. It is invisible only because no fixture has orphans.
    """
    from timetable.resolver import _Board, load_weekly_slots

    put_column(db, 9, 4, SENTINEL, 11)
    put_column(db, 10, 4, SENTINEL, 12)
    db.commit()

    board = _Board(load_weekly_slots(db))

    assert board.blockers((9, 4), 4) == set(), (
        "an unstaffed column was reported as blocking another unstaffed column"
    )
    assert board.blockers((10, 4), 4) == set()


def test_lifting_an_orphaned_column_leaves_the_other_one_intact(db):
    """The same bug's second face, and the more damaging one.

    Because both orphans share the key (0, day, 4), `lift()`'s
    `del self.busy[...]` removes the *other* column's entry. The index is
    then wrong for the rest of the search, and lifting the second column
    raises KeyError — a crash in the middle of finding a plan.
    """
    from timetable.resolver import _Board, load_weekly_slots

    put_column(db, 9, 4, SENTINEL, 11)
    put_column(db, 10, 4, SENTINEL, 12)
    db.commit()

    board = _Board(load_weekly_slots(db))
    board.lift((9, 4))
    board.lift((10, 4))  # KeyError before the fix

    board.drop((10, 4), 5)
    board.drop((9, 4), 6)
    assert board.at[(9, 4)] == 6 and board.at[(10, 4)] == 5


def test_a_real_teacher_still_blocks(db):
    """The fix must exempt the sentinel and nothing else. Teacher 7 really is
    in both classes at period 4, and that really is a clash."""
    from timetable.resolver import _Board, load_weekly_slots

    put_column(db, 9, 4, 7, 11)
    put_column(db, 10, 4, 7, 12)
    db.commit()

    board = _Board(load_weekly_slots(db))

    assert board.blockers((9, 4), 4) == {(10, 4)}


def test_an_orphan_still_occupies_its_cell(db):
    """It has no teacher, but the class-section's period is still taken —
    10-A cannot have a second subject at period 4 just because the first one
    is unstaffed. The cell index must be untouched by the fix."""
    from timetable.resolver import _Board, load_weekly_slots

    put_column(db, 9, 4, SENTINEL, 11)
    db.commit()

    board = _Board(load_weekly_slots(db))

    assert board.cell[(9, 4)] == (9, 4)
    assert board.at[(9, 4)] == 4


def test_a_plan_may_move_an_unstaffed_column(db):
    """End to end, and it fails for a SECOND, independent reason worth
    naming: even with `_Board` fixed, the search finds six good plans here
    and the validation gate rejects every one of them.

    An open-slot violation carries the period of the row it describes, and
    `_violation_keys` includes the period, so relocating an unstaffed column
    turns five existing violations into five keys the baseline has never
    seen. The gate reads a violation that merely travelled with its own
    column as brand-new damage. The effect on the shipped app: a class with
    one unstaffed period could not be rearranged at all.
    """
    from timetable.resolver import find_resolution_plans

    for period, teacher in ((1, 1), (2, 2), (3, 3), (5, 5), (6, 6), (7, 7)):
        put_column(db, 9, period, teacher, 11)
    put_column(db, 9, 4, SENTINEL, 12)
    for period, teacher in ((1, 8), (2, 9), (3, 10), (5, 11), (6, 12), (7, 13)):
        put_column(db, 10, period, teacher, 11)
    put_column(db, 10, 4, SENTINEL, 12)
    db.commit()

    plans = find_resolution_plans(db, 9, 4, 6)

    assert plans, "no plan offered for moving an unstaffed column"
    assert all(len(step.slot.assignment_ids) == 5 for step in plans[0].steps)


# ---------------------------------------------------------------------------
# 2. Taking a subject off a teacher
#
# The period is not deleted. 10-A still owes Biology at period 4; it simply
# has nobody to teach it. That is a first-class state (CLAUDE.md §7 — a
# departing teacher's slots are orphaned, never deleted), and it is how a
# class keeps its subject, since no table records a class's subject set.
# ---------------------------------------------------------------------------


def put_elective_column(db, class_section_id, period, teacher_id, subject_id):
    for day in DAYS:
        db.execute(
            "INSERT INTO assignments (teacher_id, class_section_id, day, period, "
            "slot_type, subject_id, group_type) "
            "VALUES (?, ?, ?, ?, 'regular', ?, 'elective_block')",
            (teacher_id, class_section_id, day, period, subject_id),
        )


def test_unassign_orphans_all_five_days_and_keeps_the_subject(db):
    from timetable.operations import unassign_column

    put_column(db, 9, 4, 7, 11)
    db.commit()

    unassign_column(db, 9, 4)

    rows = db.execute(
        "SELECT day, teacher_id, subject_id, period, slot_type FROM assignments "
        "WHERE class_section_id = 9 AND period = 4 ORDER BY day"
    ).fetchall()
    assert len(rows) == 5, "the period was deleted instead of orphaned"
    assert [r[0] for r in rows] == [1, 2, 3, 4, 5]
    assert {r[1] for r in rows} == {SENTINEL}
    assert {r[2] for r in rows} == {11}, "the class lost its subject"
    assert {r[3] for r in rows} == {4}
    assert {r[4] for r in rows} == {"regular"}


def test_unassign_keeps_every_row_and_adds_no_clash(db):
    """Conservation is untouched: an unstaffed period is still a filled
    period. What appears is an open-slot report, which is the whole point."""
    from timetable.operations import unassign_column
    from timetable.validation import check_teacher_clashes, check_vacancies
    from timetable.models import VIOLATION_OPEN_SLOT

    put_column(db, 9, 4, 7, 11)
    put_column(db, 10, 4, 8, 12)
    db.commit()
    before = db.execute("SELECT COUNT(*) FROM assignments").fetchone()[0]

    unassign_column(db, 9, 4)

    assert db.execute("SELECT COUNT(*) FROM assignments").fetchone()[0] == before
    assert check_teacher_clashes(db) == [], "'Unassigned' was treated as a person"
    open_slots = [v for v in check_vacancies(db) if v.kind == VIOLATION_OPEN_SLOT]
    assert len(open_slots) == 5, "the unstaffed week was not reported"


def test_preview_unassign_leaves_the_database_untouched(db):
    """CLAUDE.md law 4.3 — a function that computes must not commit."""
    from timetable.operations import preview_unassign_column

    put_column(db, 9, 4, 7, 11)
    db.commit()

    violations = preview_unassign_column(db, 9, 4)

    assert any(v.kind == "open_slot" for v in violations), (
        "the preview did not report what unassigning would cause"
    )
    assert (
        db.execute(
            "SELECT COUNT(*) FROM assignments WHERE class_section_id = 9 "
            "AND period = 4 AND teacher_id = ?",
            (SENTINEL,),
        ).fetchone()[0]
        == 0
    ), "the preview wrote to the database"


def test_unassign_is_refused_on_an_elective_block(db):
    """Req 1 — a block spans two sections and moves as a unit; the block
    editor owns it."""
    import pytest

    from timetable.operations import unassign_column

    put_elective_column(db, 9, 4, 7, 11)
    db.commit()

    with pytest.raises(ValueError, match="elective block"):
        unassign_column(db, 9, 4)


def test_unassign_is_refused_on_a_class_master_period(db):
    """A class master holds period 1 on all five days; taking their subject
    away there would break the lock rather than record a staffing change."""
    import pytest

    from timetable.operations import unassign_column

    db.execute(
        "INSERT INTO class_masters (teacher_id, class_section_id, subject_id) "
        "VALUES (?, ?, ?)",
        (7, 9, 11),
    )
    put_column(db, 9, 1, 7, 11)
    db.commit()

    with pytest.raises(ValueError, match="class master"):
        unassign_column(db, 9, 1)


def test_unassign_is_refused_on_an_extra_period(db):
    """A tukra is one day's slack, not a weekly column — clear_tukra owns
    it, and it is cleared per day."""
    import pytest

    from timetable.operations import unassign_column

    put_tukra_column(db, 11, 7, {1: 5, 2: 5, 3: 5, 4: 5, 5: 5})
    db.commit()

    with pytest.raises(ValueError, match="extra period"):
        unassign_column(db, 11, 7)


def test_list_orphaned_columns_returns_one_entry_per_column(db):
    """Column-grained, unlike list_open_slots, which is row-grained and
    right to be — the Open Slots screen is deliberately slot-first."""
    from timetable.operations import list_orphaned_columns

    put_column(db, 9, 4, SENTINEL, 11)
    put_column(db, 9, 6, SENTINEL, 12)
    put_column(db, 10, 4, SENTINEL, 11)
    put_column(db, 9, 2, 7, 13)
    db.commit()

    columns = list_orphaned_columns(db)

    assert len(columns) == 3, "an orphaned column was reported once per day"
    assert {(c.class_section_id, c.period) for c in columns} == {
        (9, 4),
        (9, 6),
        (10, 4),
    }
    one = next(c for c in columns if c.key == (9, 4))
    assert len(one.assignment_ids) == 5
    assert one.days == (1, 2, 3, 4, 5)
    assert one.subject_id == 11
    assert one.subject_label, "no readable subject name for the dropdown"
    assert one.class_section_name == "10-A"


def test_list_orphaned_columns_can_be_scoped_to_one_class(db):
    """What the staffing dialog's subject dropdown asks for: this class's
    own orphaned subjects, never the global subject list."""
    from timetable.operations import list_orphaned_columns

    put_column(db, 9, 4, SENTINEL, 11)
    put_column(db, 10, 4, SENTINEL, 12)
    db.commit()

    columns = list_orphaned_columns(db, class_section_id=9)

    assert [c.key for c in columns] == [(9, 4)]


def _click(dialog, label):
    """The button in a dialog whose visible text is `label`, or None."""
    for control in dialog.content.controls:
        if getattr(control, "content", None) == label:
            return control
    for control in dialog.actions:
        if getattr(control, "content", None) == label:
            return control
    return None


def test_the_class_editor_offers_unassign_separately_from_delete(db):
    """Reachability (CLAUDE.md §6): the operation ships with the screen that
    reaches it. Delete removes the rows; unassign keeps the subject and drops
    only the teacher — two different decisions that must not share a button.
    """
    from tests.test_ui_wiring import FakePage
    from timetable.ui.class_editor import _load_cells, build_cell_actions_dialog
    from timetable.ui.refresh import RefreshBus

    put_column(db, 9, 4, 7, 11)
    db.commit()
    cell = _load_cells(db, 9)[(1, 4)]

    dialog = build_cell_actions_dialog(
        FakePage(), db, RefreshBus(), 9, 1, 4, cell, lambda *a: None
    )

    labels = [
        getattr(c, "content", None)
        for c in dialog.content.controls
        if isinstance(getattr(c, "content", None), str)
    ]
    assert "Unassign the teacher (keep the subject)" in labels
    assert "Delete (leave the slot open)" in labels


def test_confirming_unassign_orphans_the_whole_week_and_refreshes(db):
    """End to end through the screen, not just the operation: the button
    actually writes, and the bus is notified so every panel repaints without
    a restart (FEAT-080)."""
    from tests.test_ui_wiring import FakePage
    from timetable.ui.class_editor import build_unassign_dialog
    from timetable.ui.refresh import RefreshBus

    put_column(db, 9, 4, 7, 11)
    db.commit()

    page, bus = FakePage(), RefreshBus()
    repaints = []
    bus.subscribe(lambda: repaints.append(1))
    dialog = build_unassign_dialog(page, db, bus, 9, 4)
    _click(dialog, "Unassign for the whole week").on_click(None)

    teachers = {
        row[0]
        for row in db.execute(
            "SELECT teacher_id FROM assignments WHERE class_section_id = 9 "
            "AND period = 4"
        )
    }
    assert teachers == {SENTINEL}
    assert repaints, "the screens were not told to repaint"


def test_the_unassign_dialog_refuses_a_protected_period_before_the_click(db):
    """A class-master period cannot be unassigned, and the dialog says so
    instead of offering a button that will raise."""
    from tests.test_ui_wiring import FakePage
    from timetable.ui.class_editor import build_unassign_dialog
    from timetable.ui.refresh import RefreshBus

    db.execute(
        "INSERT INTO class_masters (teacher_id, class_section_id, subject_id) "
        "VALUES (?, ?, ?)",
        (7, 9, 11),
    )
    put_column(db, 9, 1, 7, 11)
    db.commit()

    dialog = build_unassign_dialog(FakePage(), db, RefreshBus(), 9, 1)

    assert _click(dialog, "Unassign for the whole week").disabled is True


# ---------------------------------------------------------------------------
# 3. Giving a class-period to a different teacher
#
# The teacher you want is almost always teaching somewhere else at that
# period — that is the whole difficulty, and the reason a dropdown is not an
# answer. There are two honest ways out and the app offers both:
#
#   (a) clear the teacher's way   — relocate what keeps them busy
#   (b) move the work to them     — relocate this column to a period they
#                                   are already free for
# ---------------------------------------------------------------------------


@pytest.fixture
def two_full_sections(db):
    """10-A and 10-B, both exactly full. Teacher 11 is the interesting one:
    they hold 10-B period 4, so asking them to take 10-A period 4 is a real
    clash with more than one way to resolve it."""
    for period, teacher in enumerate(range(1, 8), start=1):
        put_column(db, 9, period, teacher, 11)
    for period, teacher in enumerate(range(8, 15), start=1):
        put_column(db, 10, period, teacher, 12)
    db.commit()
    return db


def test_a_teacher_who_is_free_needs_no_moves(two_full_sections):
    """Teacher 20 teaches nothing, so the plan is the staffing step alone.
    The surface is the same whether or not a cascade is needed."""
    from timetable.resolver import StaffStep, find_staffing_plans

    plans = find_staffing_plans(two_full_sections, 9, 4, 20)

    assert plans, "no plan offered for a teacher who is completely free"
    best = plans[0]
    assert len(best.steps) == 1
    assert isinstance(best.steps[0], StaffStep)
    assert best.steps[0].to_teacher_id == 20
    assert best.steps[0].period == 4


def test_the_staffing_step_carries_the_whole_week(two_full_sections):
    """A regular subject is taught the whole week by one teacher
    (CLAUDE.md §7), so staffing is a five-row change, never one day."""
    from timetable.resolver import find_staffing_plans

    plans = find_staffing_plans(two_full_sections, 9, 4, 20)

    assert len(plans[0].steps[0].slot.assignment_ids) == 5


def test_the_subject_stays_with_the_class(two_full_sections):
    """Changing who teaches a period must not change what the class is
    taught — a class-section's subject set is fixed (FEAT-091 §1)."""
    from timetable.resolver import find_staffing_plans

    step = find_staffing_plans(two_full_sections, 9, 4, 20)[0].steps[0]

    assert step.to_subject_id == step.from_subject_id == 11


def test_a_busy_teacher_gets_a_plan_that_clears_their_way(two_full_sections):
    """Teacher 11 holds 10-B period 4. Taking 10-A period 4 means something
    of 10-B's has to move, and that displacement cascades inside 10-B."""
    from timetable.resolver import MoveStep, find_staffing_plans

    plans = find_staffing_plans(two_full_sections, 9, 4, 11)

    assert plans, "no plan offered for a teacher who is merely busy"
    crossing = [p for p in plans if 10 in p.class_sections_touched]
    assert crossing, "no plan ever cleared 10-B, where the clash actually is"
    assert any(isinstance(s, MoveStep) for s in crossing[0].steps)


def test_the_work_can_move_to_the_teacher_instead(two_full_sections):
    """The other family, and often the shorter answer: leave 10-B alone and
    move 10-A's own column to a period teacher 11 is already free for. A
    search that only knew how to push other people out of the way would
    never find this."""
    from timetable.resolver import StaffStep, find_staffing_plans

    plans = find_staffing_plans(two_full_sections, 9, 4, 11)

    in_class_only = [p for p in plans if p.class_sections_touched == (9,)]
    assert in_class_only, "the app never considered moving the work itself"
    staffed = [s for s in in_class_only[0].steps if isinstance(s, StaffStep)]
    assert staffed and staffed[0].period != 4, (
        "the column was staffed where the teacher is still busy"
    )


def test_the_shortest_plan_is_offered_first(two_full_sections):
    from timetable.resolver import find_staffing_plans

    plans = find_staffing_plans(two_full_sections, 9, 4, 11)

    lengths = [len(p.steps) for p in plans]
    assert lengths == sorted(lengths)


def test_no_staffing_plan_introduces_a_structural_violation(two_full_sections):
    """The search proposes, the validator disposes — unchanged from
    FEAT-090. What differs is only WHICH kinds count as damage (§3.3)."""
    from timetable.models import (
        VIOLATION_COUNT_OVER,
        VIOLATION_COUNT_UNDER,
        VIOLATION_OPEN_SLOT,
    )
    from timetable.resolver import StaffStep, find_staffing_plans
    from timetable.validation import run_all_validations

    db = two_full_sections
    advisory = {VIOLATION_COUNT_UNDER, VIOLATION_COUNT_OVER, VIOLATION_OPEN_SLOT}

    def structural():
        return {
            (v.kind, v.day, v.period, v.detail)
            for v in run_all_validations(db)
            if v.kind not in advisory
        }

    before = structural()
    for plan in find_staffing_plans(db, 9, 4, 11):
        try:
            for step in plan.steps:
                ids = step.slot.assignment_ids
                marks = ",".join("?" * len(ids))
                if isinstance(step, StaffStep):
                    db.execute(
                        f"UPDATE assignments SET teacher_id = ? WHERE id IN ({marks})",
                        (step.to_teacher_id, *ids),
                    )
                else:
                    db.execute(
                        f"UPDATE assignments SET period = ? WHERE id IN ({marks})",
                        (step.to_period, *ids),
                    )
            assert not (structural() - before), f"plan added damage: {plan.steps}"
        finally:
            db.rollback()


def test_a_staffing_plan_may_change_workload(two_full_sections):
    """§3.3 — every target_periods in the school's roster is already met
    exactly, so ANY staffing change puts one teacher over and another under.
    Refusing on that would refuse the feature; hiding it would be dishonest.
    Plans are offered, and the delta is the caller's to display."""
    from timetable.resolver import find_staffing_plans

    plans = find_staffing_plans(two_full_sections, 9, 4, 20)

    assert plans, "workload counts were treated as structural damage"


def test_no_plan_is_offered_for_a_protected_period(db):
    """A class master owns period 1 on all five days; that is a lock, not a
    staffing decision."""
    from timetable.resolver import find_staffing_plans

    db.execute(
        "INSERT INTO class_masters (teacher_id, class_section_id, subject_id) "
        "VALUES (?, ?, ?)",
        (7, 9, 11),
    )
    for period, teacher in enumerate(range(1, 8), start=1):
        put_column(db, 9, period, teacher, 11)
    db.commit()

    assert find_staffing_plans(db, 9, 1, 20) == []


def test_describe_plan_names_the_teacher_taking_over(two_full_sections):
    from timetable.resolver import describe_plan, find_staffing_plans

    db = two_full_sections
    lines = describe_plan(db, find_staffing_plans(db, 9, 4, 20)[0])

    assert lines, "a plan with no description is not a plan a user can approve"
    assert "10-A" in lines[0]
    assert any("P.St" in line for line in lines)


def test_both_approaches_are_offered_not_six_spellings_of_one(two_full_sections):
    """Ranking alone hides one of the two families.

    Every "move the work" plan touches one class-section and every "clear
    their way" plan touches two, so the ranking's fewest-classes tie-break
    sorts the whole first family ahead of the whole second. On this fixture
    each family yields six plans of identical length, so the default five
    options were six variants of one idea and the user would never have
    learned the other approach existed.
    """
    from timetable.resolver import StaffStep, find_staffing_plans

    plans = find_staffing_plans(two_full_sections, 9, 4, 11)

    staffed_at = {s.period for p in plans for s in p.steps if isinstance(s, StaffStep)}
    assert 4 in staffed_at, "the literal answer — leave it here — was not offered"
    assert len(staffed_at) > 1, "every option was the same approach"


def test_the_asked_for_period_is_offered_first(two_full_sections):
    """Leaving the column where it is and clearing the teacher's way is what
    the user actually asked for; bringing the work to another period is the
    compromise, however short."""
    from timetable.resolver import StaffStep, find_staffing_plans

    plans = find_staffing_plans(two_full_sections, 9, 4, 11)
    first = next(s for s in plans[0].steps if isinstance(s, StaffStep))

    assert first.period == 4


# ---------------------------------------------------------------------------
# 4. Approving and undoing a staffing change
#
# The same PlanSession that walks a move plan walks this one: nothing reaches
# disk until the last step is approved, Back reverses one step, Cancel leaves
# the database untouched. What had to grow is the journal, which recorded
# periods only and so could not have reversed a change of teacher.
# ---------------------------------------------------------------------------


def _snapshot(db):
    return db.execute(
        "SELECT id, teacher_id, subject_id, class_section_id, day, period "
        "FROM assignments ORDER BY id"
    ).fetchall()


@pytest.fixture
def staffing_plan(two_full_sections):
    from timetable.resolver import find_staffing_plans

    db = two_full_sections
    return db, find_staffing_plans(db, 9, 4, 11)[0]


def test_a_staffing_step_changes_all_five_days_together(staffing_plan):
    from timetable.operations import approve_next_step, cancel_plan, open_plan_session
    from timetable.resolver import StaffStep

    db, plan = staffing_plan
    session = open_plan_session(db, plan)
    step = plan.steps[0]
    assert isinstance(step, StaffStep)

    approve_next_step(session)

    teachers = {
        row[0]
        for row in db.execute(
            "SELECT teacher_id FROM assignments WHERE id IN "
            f"({','.join('?' * len(step.slot.assignment_ids))})",
            step.slot.assignment_ids,
        )
    }
    assert teachers == {11}, "the column did not change hands as one week"
    cancel_plan(session)


def test_approving_part_of_a_staffing_plan_writes_nothing(staffing_plan):
    from timetable.operations import approve_next_step, cancel_plan, open_plan_session

    db, plan = staffing_plan
    before = _snapshot(db)

    session = open_plan_session(db, plan)
    approve_next_step(session)
    cancel_plan(session)

    assert _snapshot(db) == before


def test_step_back_reverses_a_staffing_step(staffing_plan):
    from timetable.operations import (
        approve_next_step,
        cancel_plan,
        open_plan_session,
        step_back,
    )

    db, plan = staffing_plan
    before = _snapshot(db)
    session = open_plan_session(db, plan)

    approve_next_step(session)
    step_back(session)

    assert _snapshot(db) == before
    assert not session.approved and len(session.remaining) == len(plan.steps)
    cancel_plan(session)


def test_commit_then_undo_restores_the_teacher(staffing_plan):
    """The journal recorded from_period/to_period only, so a change of
    teacher could be committed and never reversed."""
    from timetable.operations import (
        approve_next_step,
        commit_plan,
        open_plan_session,
        undo_change,
    )

    db, plan = staffing_plan
    before = _snapshot(db)

    session = open_plan_session(db, plan)
    while session.remaining:
        approve_next_step(session)
    batch_id = commit_plan(session, description="give 10-A P4 to teacher 11")

    assert _snapshot(db) != before, "the plan changed nothing"
    undo_change(db, batch_id)
    assert _snapshot(db) == before


def test_undo_restores_each_row_of_a_split_regular(db):
    """Req 12a: P.St on days 1-3, TJQ on days 4-5 is ONE column with two
    teachers. A single from_teacher_id could not put that back, which is why
    the journal records the teacher per row."""
    from timetable.operations import (
        approve_next_step,
        commit_plan,
        open_plan_session,
        undo_change,
    )
    from timetable.resolver import find_staffing_plans

    put_column(db, 9, 4, 4, 11, days=(1, 2, 3))
    put_column(db, 9, 4, 5, 13, days=(4, 5))
    for period, teacher in ((1, 1), (2, 2), (3, 3), (5, 5), (6, 6), (7, 7)):
        put_column(db, 9, period, teacher, 11)
    db.commit()
    before = _snapshot(db)

    plans = find_staffing_plans(db, 9, 4, 20)
    assert plans, "a split-regular column could not be restaffed at all"

    session = open_plan_session(db, plans[0])
    while session.remaining:
        approve_next_step(session)
    batch_id = commit_plan(session)
    undo_change(db, batch_id)

    assert _snapshot(db) == before, "the split's two teachers were not restored"


def test_ensure_change_log_upgrades_a_database_from_before_this_feature(tmp_path):
    """The school's live timetable predates the journal's teacher columns and
    rebuilding it is not an acceptable upgrade, so the migration is additive
    and idempotent — the same treatment ensure_split_registry already gets."""
    import sqlite3

    from timetable.db import ensure_change_log

    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    old.executescript(
        "CREATE TABLE change_log ("
        " id INTEGER PRIMARY KEY, batch_id INTEGER NOT NULL, seq INTEGER NOT NULL,"
        " assignment_id INTEGER NOT NULL, from_period INTEGER, to_period INTEGER,"
        " description TEXT NOT NULL, committed_at TEXT NOT NULL, undone_at TEXT);"
    )
    old.execute(
        "INSERT INTO change_log (batch_id, seq, assignment_id, from_period, "
        "to_period, description, committed_at) VALUES (1, 1, 7, 3, 5, 'old', 'x')"
    )
    old.commit()

    ensure_change_log(old)
    ensure_change_log(old)  # idempotent

    columns = {row[1] for row in old.execute("PRAGMA table_info(change_log)")}
    assert {"from_teacher_id", "to_teacher_id", "from_subject_id", "to_subject_id"} <= (
        columns
    )
    kept = old.execute(
        "SELECT assignment_id, from_period, description FROM change_log"
    ).fetchall()
    assert kept == [(7, 3, "old")], "the existing journal was disturbed"
    old.close()


# ---------------------------------------------------------------------------
# 5. The screen
#
# CLAUDE.md §6: a layer is done when a user can reach it. The plan flow that
# FEAT-090 built for "when" is reused wholesale for "who" — the chooser and
# the walkthrough are already plan-shape agnostic — so what these pin is the
# routing and the two dropdowns, which are where the old dialog was wrong.
# ---------------------------------------------------------------------------


def _dropdowns(control, found=None):
    import flet as ft

    found = [] if found is None else found
    if isinstance(control, ft.Dropdown):
        found.append(control)
    for attr in ("controls", "content", "actions"):
        child = getattr(control, attr, None)
        if isinstance(child, list):
            for item in child:
                _dropdowns(item, found)
        elif child is not None and not isinstance(child, str):
            _dropdowns(child, found)
    return found


def test_the_class_editor_sends_change_teacher_to_the_staffing_flow(db):
    """The old dialog edited ONE DAY, listed all 26 teachers with no
    availability and all 16 subjects regardless of the class. A regular
    period must reach the whole-week, plan-driven flow instead."""
    from tests.test_ui_wiring import FakePage
    from timetable.ui import staffing
    from timetable.ui.class_editor import _load_cells, build_cell_actions_dialog
    from timetable.ui.refresh import RefreshBus

    put_column(db, 9, 4, 7, 11)
    db.commit()
    cell = _load_cells(db, 9)[(1, 4)]
    dialog = build_cell_actions_dialog(
        FakePage(), db, RefreshBus(), 9, 1, 4, cell, lambda *a: None
    )
    button = next(
        c
        for c in dialog.content.controls
        if getattr(c, "content", None) == "Change teacher / subject…"
    )

    seen = {}
    original = staffing.open_staffing_flow
    staffing.open_staffing_flow = lambda *a, **k: seen.setdefault("staffing", a)
    try:
        button.on_click(None)
    finally:
        staffing.open_staffing_flow = original

    assert "staffing" in seen, "a regular period was sent to the per-day dialog"


def test_the_subject_list_offers_only_this_class_subjects(db):
    """A class-section's subject set is fixed, so offering all 16 invites
    changing it by accident. What belongs here is this class's own unstaffed
    subjects, plus the one already in the cell."""
    from tests.test_ui_wiring import FakePage
    from timetable.ui.refresh import RefreshBus
    from timetable.ui.staffing import open_staffing_flow

    put_column(db, 9, 4, 7, 11)  # P.St, staffed — the cell we open
    put_column(db, 9, 6, SENTINEL, 12)  # Nazra, unstaffed — a real option
    put_column(db, 10, 3, SENTINEL, 7)  # BIO, another class — must not appear
    db.commit()

    page = FakePage()
    open_staffing_flow(page, db, RefreshBus(), 9, 4)
    subject_dd = next(
        dd for dd in _dropdowns(page.dialogs[-1]) if "ubject" in (dd.label or "")
    )

    texts = " ".join(option.text for option in subject_dd.options)
    assert "P.St" in texts, "the subject already in the cell was not offered"
    assert "Nazra" in texts, "the class's own unstaffed subject was not offered"
    assert "BIO" not in texts, "another class's subject was offered"


def test_the_teacher_list_shows_busy_teachers_with_where_they_are(db):
    """Unlike the tukra picker, which filters to free teachers and is right
    to, a busy teacher is the INTERESTING case here — a plan can clear them.
    Hiding them would hide the feature."""
    from tests.test_ui_wiring import FakePage
    from timetable.ui.refresh import RefreshBus
    from timetable.ui.staffing import open_staffing_flow

    put_column(db, 9, 4, 7, 11)
    put_column(db, 10, 4, 8, 12)  # teacher 8 is busy at period 4, in 10-B
    db.commit()

    page = FakePage()
    open_staffing_flow(page, db, RefreshBus(), 9, 4)
    teacher_dd = next(
        dd for dd in _dropdowns(page.dialogs[-1]) if "eacher" in (dd.label or "")
    )

    offered = {int(option.key) for option in teacher_dd.options}
    assert 8 in offered, "the busy teacher was filtered out of their own use case"
    busy_text = next(o.text for o in teacher_dd.options if int(o.key) == 8)
    assert "10-B" in busy_text, "the picker did not say where the teacher is"


def test_the_staffing_walkthrough_writes_nothing_until_the_last_step(
    two_full_sections,
):
    from tests.test_ui_wiring import FakePage
    from timetable.resolver import find_staffing_plans
    from timetable.ui.chain_move import build_plan_walkthrough_dialog
    from timetable.ui.refresh import RefreshBus

    db = two_full_sections
    before = _snapshot(db)
    plan = find_staffing_plans(db, 9, 4, 11)[0]

    page = FakePage()
    dialog = build_plan_walkthrough_dialog(page, db, RefreshBus(), plan)
    approve = next(c for c in dialog.actions if getattr(c, "content", "") is not None)
    approve = dialog.actions[-1]
    approve.on_click(None)
    cancel = dialog.actions[0]
    cancel.on_click(None)

    assert _snapshot(db) == before


def test_the_chooser_states_what_the_change_costs_each_teacher(two_full_sections):
    """§3.3 — the workload change is real and is not enforced, so it has to
    be said. Neither refusing on it nor hiding it would be honest."""
    from tests.test_ui_wiring import FakePage
    from timetable.resolver import find_staffing_plans
    from timetable.ui.chain_move import build_plan_chooser_dialog
    from timetable.ui.refresh import RefreshBus
    from timetable.ui.staffing import workload_note

    db = two_full_sections
    plans = find_staffing_plans(db, 9, 4, 11)

    dialog = build_plan_chooser_dialog(
        FakePage(), db, RefreshBus(), plans, describe_cost=workload_note
    )

    shown = " ".join(t.value or "" for t in _texts(dialog))
    assert "Teaching load" in shown, "the cost of the change was never shown"
    assert "→" in shown


def _texts(control, found=None):
    import flet as ft

    found = [] if found is None else found
    if isinstance(control, ft.Text):
        found.append(control)
    for attr in ("controls", "content", "actions"):
        child = getattr(control, attr, None)
        if isinstance(child, list):
            for item in child:
                _texts(item, found)
        elif child is not None and not isinstance(child, str):
            _texts(child, found)
    return found


def test_a_pure_move_plan_shows_no_workload_line(two_full_sections):
    """A period move cannot change anybody's total, so the line must not
    appear where it would be noise."""
    from timetable.resolver import find_resolution_plans
    from timetable.ui.staffing import workload_note

    db = two_full_sections
    plan = find_resolution_plans(db, 9, 4, 6)[0]

    assert workload_note(db, plan) is None


# ---------------------------------------------------------------------------
# 6. Regressions found by running against the school's real timetable
# ---------------------------------------------------------------------------


def test_the_target_column_does_not_mask_its_own_blocker(db):
    """`_Board.busy` maps a (teacher, day, period) to exactly ONE column.

    Restaffing the target before asking who is in the way therefore
    overwrites the entry for the very blocker being looked for: `blockers()`
    reports nobody, and the entire "clear the teacher's way" family produces
    nothing at any budget. Whether it happens depends on nothing more than
    which class-section was loaded last, which is why no fixture caught it.

    Against the real timetable it hid the BETTER answer: giving 10A's
    unstaffed Maths to Sana took three steps at the period actually asked
    for, and all the app would offer was five-step plans that moved the
    subject to a different period instead.
    """
    from timetable.resolver import StaffStep, find_staffing_plans

    # Teacher 15 is busy at period 4 in the LOWER class id, which is what
    # decides the masking: class 9 is loaded first, so restaffing class 10
    # overwrites its index entry.
    for period, teacher in enumerate([1, 2, 3, 15, 5, 6, 7], start=1):
        put_column(db, 9, period, teacher, 11)
    for period, teacher in enumerate([16, 17, 18, 19, 20, 21, 22], start=1):
        put_column(db, 10, period, teacher, 12)
    db.commit()

    plans = find_staffing_plans(db, 10, 4, 15)

    kept = [
        p
        for p in plans
        if any(isinstance(s, StaffStep) and s.period == 4 for s in p.steps)
    ]
    assert kept, "the blocker was masked, so clearing the teacher's way found nothing"
    assert 9 in kept[0].class_sections_touched, "the real blocker was never moved"


# ---------------------------------------------------------------------------
# 7. The per-day dialog is a deliberate choice, not the default
#
# The Class Editor routes a regular cell to the whole-week flow, but the Grid
# tab still opens `build_reassign_dialog` — and that dialog looks exactly like
# a full edit while changing one day of a five-day column. Silently editing
# one day is the damage CLAUDE.md §7 names; the dialog has to say which day it
# is on, and offer the week.
# ---------------------------------------------------------------------------


def _labels(control, found=None):
    """Every string a dialog puts in front of the user — Text values and
    button labels alike, since Flet 0.86 carries both on `.content`."""
    found = [] if found is None else found
    for attr in ("value", "content"):
        child = getattr(control, attr, None)
        if isinstance(child, str):
            found.append(child)
        elif isinstance(child, list):
            for item in child:
                _labels(item, found)
        elif child is not None:
            _labels(child, found)
    for item in getattr(control, "controls", None) or []:
        _labels(item, found)
    for item in getattr(control, "actions", None) or []:
        _labels(item, found)
    return found


def _button(dialog, label):
    for control in _walk(dialog):
        if getattr(control, "content", None) == label:
            return control
    return None


def _walk(control, found=None):
    found = [] if found is None else found
    found.append(control)
    for attr in ("controls", "actions", "content"):
        child = getattr(control, attr, None)
        if isinstance(child, list):
            for item in child:
                _walk(item, found)
        elif child is not None and not isinstance(child, str):
            _walk(child, found)
    return found


def test_the_per_day_dialog_says_which_day_it_edits(db):
    """It edits Monday. Nothing on it ever said so, and the column it belongs
    to runs all five days."""
    from tests.test_ui_wiring import FakePage
    from timetable.ui.cell_edit import build_reassign_dialog
    from timetable.ui.pickers import DAY_NAMES
    from timetable.ui.refresh import RefreshBus

    put_column(db, 9, 4, 7, 11)
    db.commit()
    (assignment_id,) = db.execute(
        "SELECT id FROM assignments WHERE class_section_id = 9 AND period = 4 "
        "AND day = 1"
    ).fetchone()

    dialog = build_reassign_dialog(FakePage(), db, assignment_id, bus=RefreshBus())

    # DAY_NAMES is the app's one day vocabulary ("Mon"); a banner spelling it
    # differently would be a second one.
    said = " ".join(_labels(dialog))
    assert DAY_NAMES[1] in said, "the dialog never says which day it changes"
    assert "period 4" in said, "it never says which period it changes"
    assert "week" in said.lower(), "it never says the column runs all week"


def test_the_per_day_dialog_offers_the_whole_week_instead(db):
    """The escape hatch runs both ways: from the single day back up to the
    column, so a per-day edit is chosen rather than fallen into."""
    from tests.test_ui_wiring import FakePage
    from timetable.ui import staffing
    from timetable.ui.cell_edit import build_reassign_dialog
    from timetable.ui.refresh import RefreshBus

    put_column(db, 9, 4, 7, 11)
    db.commit()
    (assignment_id,) = db.execute(
        "SELECT id FROM assignments WHERE class_section_id = 9 AND period = 4 "
        "AND day = 1"
    ).fetchone()

    page = FakePage()
    bus = RefreshBus()
    dialog = build_reassign_dialog(page, db, assignment_id, bus=bus)
    button = _button(dialog, "Do this for the whole week…")
    assert button is not None, "the per-day dialog offers no way up to the column"

    seen = {}
    original = staffing.open_staffing_flow
    staffing.open_staffing_flow = lambda *a, **k: seen.setdefault("args", a)
    try:
        button.on_click(None)
    finally:
        staffing.open_staffing_flow = original

    assert seen.get("args"), "the whole-week button did not reach the staffing flow"
    assert seen["args"][3:] == (9, 4), "it opened the wrong class-section or period"


def test_an_extra_period_is_not_offered_a_whole_week_edit(db):
    """A tukra is one day's slack, not a column. Offering to change 'the whole
    week' of one would be offering something that does not exist."""
    from tests.test_ui_wiring import FakePage
    from timetable.ui.cell_edit import build_reassign_dialog
    from timetable.ui.refresh import RefreshBus

    put_tukra_column(db, 9, 7, {1: 7})
    db.commit()
    (assignment_id,) = db.execute(
        "SELECT id FROM assignments WHERE class_section_id = 9 AND period = 7"
    ).fetchone()

    dialog = build_reassign_dialog(FakePage(), db, assignment_id, bus=RefreshBus())

    assert _button(dialog, "Do this for the whole week…") is None, (
        "an extra period was offered a whole-week edit"
    )
