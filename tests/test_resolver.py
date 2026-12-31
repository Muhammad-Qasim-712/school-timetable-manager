"""RED-phase tests for FEAT-090 — the whole-week chain-of-clashes resolver.

`timetable/resolver.py` does not exist yet; every test here is expected to
fail with ImportError until it does. Imports are function-local so each test
fails on its own.

The unit under test is the WEEKLY COLUMN, not the single cell. A regular
subject is taught by one teacher for the whole week, so class 10-A period 4
is five assignment rows that move together. Moving one day of one of them is
not a smaller version of this operation — it is a corruption of the
timetable's structure, and `test_a_plan_never_moves_a_single_day` pins that.
"""

import pytest

DAYS = range(1, 6)


# ---------------------------------------------------------------------------
# Fixture builders — small, explicit timetables with real weekly columns.
#
# The golden fixture cannot be reused here: build_golden_timetable picks a
# teacher per CELL, so its columns hold five different teachers and no
# weekly column exists to move. That is fine for the conservation checks it
# was built for and useless for this feature.
# ---------------------------------------------------------------------------


def put_column(db, class_section_id, period, teacher_id, subject_id, days=DAYS):
    """One whole-week regular column: the same teacher and subject on every
    day of `days`."""
    for day in days:
        db.execute(
            "INSERT INTO assignments (teacher_id, class_section_id, day, period, "
            "slot_type, subject_id, group_type) VALUES (?, ?, ?, ?, 'regular', ?, 'single')",
            (teacher_id, class_section_id, day, period, subject_id),
        )


def put_tukra_column(db, class_section_id, period, teacher_by_day, label="Writing Skill"):
    for day, teacher_id in teacher_by_day.items():
        db.execute(
            "INSERT INTO assignments (teacher_id, class_section_id, day, period, "
            "slot_type, custom_subject, custom_short, group_type) "
            "VALUES (?, ?, ?, ?, 'tukra', ?, ?, 'single')",
            (teacher_id, class_section_id, day, period, label, label[:12]),
        )


@pytest.fixture
def two_sections(db):
    """10-A (id 9) and 10-B (id 10), both full, seven whole-week columns each.

    Teachers are arranged so that 10-A period 6 and 10-B period 4 are the
    same teacher (7) — the collision that forces a cascade out of 10-A and
    into 10-B, which is the shape of the real 10-A/10-B Maths/Physics case.
    """
    for period, teacher in enumerate([1, 2, 3, 4, 5, 7, 6], start=1):
        put_column(db, 9, period, teacher, 3)
    for period, teacher in enumerate([8, 9, 10, 7, 11, 12, 13], start=1):
        # 10-B period 4 is teacher 7, who also holds 10-A period 6.
        if period == 4:
            continue
        put_column(db, 10, period, teacher, 3)
    put_column(db, 10, 4, 7, 3)
    db.commit()
    return db


@pytest.fixture
def blocked_section(two_sections):
    """Every other 10-A teacher is also busy at period 4 somewhere else, so
    no rotation confined to 10-A can work and the chain is forced out of the
    class — which is where both shipped resolvers give up.

    Each blocker class holds two columns, at periods 4 and 5, so it has a
    rotation of its own available; a class with a single column could not
    free anything without leaving a hole.
    """
    db = two_sections
    for class_section_id, blocked, spare in (
        (1, 1, 14), (2, 2, 15), (3, 3, 16), (4, 5, 17), (5, 6, 18),
    ):
        put_column(db, class_section_id, 4, blocked, 3)
        put_column(db, class_section_id, 5, spare, 3)
    db.commit()
    return db


# ---------------------------------------------------------------------------
# 1. The unit: a weekly column
# ---------------------------------------------------------------------------


def test_load_weekly_slots_groups_five_days_into_one_slot(two_sections):
    from timetable.resolver import load_weekly_slots

    slots = load_weekly_slots(two_sections)

    slot = slots[(9, 4)]
    assert len(slot.assignment_ids) == 5, "a weekly column is five rows"
    assert len(slot.parts) == 1
    assert slot.parts[0].teacher_id == 4
    assert set(slot.parts[0].days) == set(DAYS)


def test_load_weekly_slots_keeps_a_split_regular_as_one_slot_with_two_parts(db):
    """Req 12a. P.St Mon-Wed, TJQ Thu-Fri is ONE slot with two parts, and it
    has to move as one unit or the partition breaks."""
    from timetable.resolver import load_weekly_slots

    put_column(db, 9, 3, 4, 11, days=(1, 2, 3))
    put_column(db, 9, 3, 5, 13, days=(4, 5))
    db.commit()

    slot = load_weekly_slots(db)[(9, 3)]

    assert len(slot.parts) == 2
    assert len(slot.assignment_ids) == 5
    assert {p.teacher_id for p in slot.parts} == {4, 5}
    assert dict(slot.teacher_days)[1] == 4 and dict(slot.teacher_days)[5] == 5


def test_load_weekly_slots_ignores_extra_periods(db):
    """Tukry are per-day and are a different problem entirely (FEAT-090 §4);
    they must never appear as a movable column."""
    from timetable.resolver import load_weekly_slots

    put_column(db, 11, 1, 1, 3)  # 4-A: capacity 6, extras 1
    put_tukra_column(db, 11, 7, {1: 2, 2: 3, 3: 4, 4: 5, 5: 6})
    db.commit()

    slots = load_weekly_slots(db)

    assert (11, 1) in slots
    assert (11, 7) not in slots


# ---------------------------------------------------------------------------
# 2. The plans
# ---------------------------------------------------------------------------


def test_a_plan_never_moves_a_single_day(two_sections):
    """The invariant the app has no validator for today: a regular subject
    moves as a whole week or not at all."""
    from timetable.resolver import find_resolution_plans

    plans = find_resolution_plans(two_sections, 9, 2, 3)

    assert plans
    for plan in plans:
        for step in plan.steps:
            assert len(step.slot.assignment_ids) == 5


def test_a_free_swap_is_two_moves(two_sections):
    """10-A periods 2 and 3 are held by teachers who teach nowhere else, so
    the whole cascade is a straight exchange. (Periods 2/3 rather than 1/2:
    period 1 is the class teacher's and never moves, FEAT-102.)"""
    from timetable.resolver import find_resolution_plans

    plans = find_resolution_plans(two_sections, 9, 2, 3)

    assert len(plans[0].steps) == 2
    moved = {(s.slot.class_section_id, s.from_period, s.to_period) for s in plans[0].steps}
    assert moved == {(9, 2, 3), (9, 3, 2)}


def test_cross_class_cascade_is_found(blocked_section):
    """THE regression anchor. No rotation inside 10-A can work, so the chain
    has to continue into another class-section. Mode A cannot express this
    (`_relocate` filters on one class_section_id) and Mode B refuses it
    (`outside_busy` freezes other sections), which is why the user's cascade
    dead-ends in the shipped app."""
    from timetable.resolver import find_resolution_plans

    plans = find_resolution_plans(blocked_section, 9, 4, 6)

    assert plans, "no plan found for a move that a human resolves by hand"
    best = plans[0]
    touched = {s.slot.class_section_id for s in best.steps}
    assert touched != {9}, f"plan never left 10-A: {touched}"


def test_shortest_plan_is_offered_first(two_sections):
    from timetable.resolver import find_resolution_plans

    plans = find_resolution_plans(two_sections, 9, 4, 6)

    lengths = [len(p.steps) for p in plans]
    assert lengths == sorted(lengths)


def test_at_least_two_distinct_options_are_offered(two_sections):
    """'Two or more possible ways' is the user's actual ask, so it is a
    property of the output, not a nice-to-have."""
    from timetable.resolver import find_resolution_plans

    plans = find_resolution_plans(two_sections, 9, 4, 6, max_plans=4)

    assert len(plans) >= 2
    signatures = {
        tuple((s.slot.class_section_id, s.from_period, s.to_period) for s in p.steps)
        for p in plans
    }
    assert len(signatures) == len(plans), "the same plan was offered twice"


def test_every_plan_closes_into_a_cycle(two_sections):
    """The user's own observation, asserted structurally: within each class
    the periods vacated and the periods filled are the same set, so no
    period is left empty and none is double-booked."""
    from timetable.resolver import find_resolution_plans

    for plan in find_resolution_plans(two_sections, 9, 4, 6, max_plans=5):
        by_class = {}
        for step in plan.steps:
            out_in = by_class.setdefault(step.slot.class_section_id, (set(), set()))
            out_in[0].add(step.from_period)
            out_in[1].add(step.to_period)
        for class_section_id, (vacated, filled) in by_class.items():
            assert vacated == filled, (
                f"class {class_section_id}: left {vacated}, filled {filled}"
            )


def test_split_regular_column_moves_as_one_unit(db):
    from timetable.resolver import find_resolution_plans

    for period, teacher in enumerate([1, 2, 3, 4, 5, 6, 7], start=1):
        if period == 3:
            continue
        put_column(db, 9, period, teacher, 3)
    put_column(db, 9, 3, 20, 11, days=(1, 2, 3))
    put_column(db, 9, 3, 21, 13, days=(4, 5))
    db.commit()

    plans = find_resolution_plans(db, 9, 3, 2)

    assert plans
    first = plans[0].steps[0]
    assert first.slot.class_section_id == 9 and first.from_period == 3
    assert len(first.slot.parts) == 2, "the split was torn apart"
    assert len(first.slot.assignment_ids) == 5


def test_no_plan_is_offered_when_the_target_is_a_class_master_lock(two_sections):
    """A locked period is a real reason for 'this cannot be done', and the
    honest answer is no plan — not a plan that quietly breaks the lock."""
    from timetable.resolver import find_resolution_plans

    db = two_sections
    db.execute(
        "INSERT INTO class_masters (teacher_id, class_section_id, subject_id) "
        "VALUES (1, 9, 3)"
    )
    db.commit()

    assert find_resolution_plans(db, 9, 4, 1) == []


def test_no_plan_ever_introduces_a_violation(two_sections):
    """The search proposes; run_all_validations disposes. Applying any
    offered plan must leave the timetable no worse than it started."""
    from timetable.operations import open_plan_session, cancel_plan
    from timetable.resolver import find_resolution_plans
    from timetable.validation import run_all_validations

    db = two_sections
    before = {(v.kind, v.day, v.period, v.detail) for v in run_all_validations(db)}

    for plan in find_resolution_plans(db, 9, 4, 6, max_plans=5):
        session = open_plan_session(db, plan)
        from timetable.operations import approve_next_step

        while session.remaining:
            approve_next_step(session)
        after = {(v.kind, v.day, v.period, v.detail) for v in run_all_validations(db)}
        cancel_plan(session)
        assert not (after - before), f"plan added violations: {after - before}"


def test_describe_plan_names_the_class_teacher_and_periods(two_sections):
    from timetable.resolver import describe_plan, find_resolution_plans

    plan = find_resolution_plans(two_sections, 9, 2, 3)[0]
    lines = describe_plan(two_sections, plan)

    assert len(lines) == len(plan.steps)
    assert "10-A" in lines[0]
    assert "period 2" in lines[0] and "period 3" in lines[0]
    assert "all 5 days" in lines[0] or "whole week" in lines[0]


# ---------------------------------------------------------------------------
# 3. Regressions found by running against the school's real timetable
# ---------------------------------------------------------------------------


def test_the_requested_move_is_itself_checked_for_clashes(db):
    """The first version placed the requested column without checking its
    own teacher, so plan step 1 could put that teacher in two classes at
    once. Caught only by running against the real 630-slot timetable.
    """
    from timetable.resolver import find_resolution_plans

    for period, teacher in enumerate([1, 2, 3, 4, 5, 6, 7], start=1):
        put_column(db, 9, period, teacher, 3)
    put_column(db, 10, 3, 2, 3)  # teacher 2 is ALSO busy at period 3
    put_column(db, 10, 5, 20, 3)  # ...and 10-B has a rotation of its own
    db.commit()

    plans = find_resolution_plans(db, 9, 2, 3)

    assert plans, "no plan for a move whose own teacher is blocked"
    for plan in plans:
        moved = {(s.slot.class_section_id, s.from_period) for s in plan.steps}
        assert (10, 3) in moved, (
            "the column blocking the requested teacher was never moved: " f"{moved}"
        )


def test_both_the_displaced_and_the_blocked_column_are_moved(db):
    """Landing on an occupied period creates TWO debts at once — the
    occupant needs a home, and the arriving teacher may now be double-booked
    elsewhere. Tracking only one produced plans with an invisible clash."""
    from timetable.resolver import find_resolution_plans
    from timetable.validation import run_all_validations

    for period, teacher in enumerate([1, 2, 3, 4, 5, 6, 7], start=1):
        put_column(db, 9, period, teacher, 3)
    put_column(db, 10, 3, 2, 3)
    put_column(db, 10, 5, 20, 3)
    db.commit()
    before = len(run_all_validations(db))

    plan = find_resolution_plans(db, 9, 2, 3)[0]
    for step in plan.steps:
        db.execute(
            "UPDATE assignments SET period = ? WHERE id IN "
            f"({','.join('?' * len(step.slot.assignment_ids))})",
            (step.to_period, *step.slot.assignment_ids),
        )

    assert len(run_all_validations(db)) == before, "applying the plan left a clash"
    db.rollback()


def test_a_tukra_blocks_a_destination_it_occupies(db):
    """An extra period is not movable by this cascade, but it still occupies
    its teacher. A search that could not see tukry proposed plans that put a
    teacher in two places."""
    from timetable.resolver import find_resolution_plans

    for period, teacher in enumerate([1, 2, 3, 4, 5, 6, 7], start=1):
        put_column(db, 9, period, teacher, 3)
    db.commit()
    assert find_resolution_plans(db, 9, 2, 4), "control case should be solvable"

    # Teacher 2 now has an extra period on Monday at period 4.
    db.execute(
        "INSERT INTO assignments (teacher_id, class_section_id, day, period, "
        "slot_type, custom_subject, custom_short, group_type) "
        "VALUES (2, 11, 1, 4, 'tukra', 'Writing Skill', 'W.Skill', 'single')"
    )
    db.commit()

    assert find_resolution_plans(db, 9, 2, 4) == [], (
        "a plan was offered that moves a teacher on top of their own extra period"
    )


def test_check_weekly_regular_columns_reports_a_broken_up_subject(db):
    """The invariant that had no validator: `check_split_regular` passes a
    fragmented subject because its days happen to partition cleanly."""
    from timetable.validation import check_split_regular, check_weekly_regular_columns

    put_column(db, 9, 1, 1, 3, days=(1, 2, 3))
    put_column(db, 9, 1, 2, 4, days=(4, 5))
    db.commit()

    assert check_split_regular(db) == [], "this is the blind spot being covered"
    reported = check_weekly_regular_columns(db)
    assert len(reported) == 1
    assert reported[0].period == 1


def test_a_registered_split_is_not_reported(db):
    """Req 12a's real P.St/TJQ slots are deliberate and must stay silent."""
    from timetable.operations import SplitPart, set_split_regular
    from timetable.validation import check_weekly_regular_columns

    set_split_regular(
        db,
        9,
        1,
        [
            SplitPart(teacher_id=1, subject_id=3, days={1, 2, 3}),
            SplitPart(teacher_id=2, subject_id=4, days={4, 5}),
        ],
    )

    assert check_weekly_regular_columns(db) == []
