"""RED-phase tests for FEAT-092 — drag-and-drop staffing, and the on-grid blink.

The planner is finished and is not re-tested here. What these pin is the UI
layer's own three jobs: projecting a plan step onto grid cells, sequencing the
blink without leaving anything stuck, and deciding what a drop *means*.

No `async def` test functions anywhere. `BlinkController` takes injectable
`sleep` and `spawn` seams precisely so the suite can drive its coroutine with
stdlib `asyncio.run` — `pytest-asyncio` is not a dependency of this project and
is not being made one (FEAT-092 §5.4).
"""

from tests.test_resolver import put_column, put_tukra_column  # noqa: F401

SENTINEL = 0


# ---------------------------------------------------------------------------
# 1. Projecting a step onto grid cells
#
# A teacher-grid cell is (teacher_id, period). A MoveStep therefore pairs two
# periods of ONE row, and a StaffStep pairs two rows at ONE period — the
# visual difference between changing when and changing who.
# ---------------------------------------------------------------------------


def _slot(db, class_section_id, period):
    from timetable.resolver import load_weekly_slots

    return load_weekly_slots(db)[(class_section_id, period)]


def test_a_move_step_pairs_two_periods_of_one_row(db):
    from timetable.resolver import MoveStep
    from timetable.ui.blink import cells_for_step

    put_column(db, 9, 4, 7, 11)
    db.commit()
    step = MoveStep(_slot(db, 9, 4), from_period=4, to_period=6, reason="x")

    sources, destinations = cells_for_step(step)

    assert sources == {(7, 4)}, "a move's source is the teacher at the old period"
    assert destinations == {(7, 6)}, "and its destination is the same teacher, later"


def test_a_staff_step_pairs_two_rows_at_one_period(db):
    from timetable.resolver import StaffStep
    from timetable.ui.blink import cells_for_step

    put_column(db, 9, 4, 7, 11)
    db.commit()
    slot = _slot(db, 9, 4)
    step = StaffStep(
        slot=slot,
        period=4,
        to_teacher_id=12,
        to_subject_id=11,
        from_teachers=tuple((i, 7) for i in slot.assignment_ids),
        from_subject_id=11,
        reason="x",
    )

    sources, destinations = cells_for_step(step)

    assert sources == {(7, 4)}, "the teacher losing the column"
    assert destinations == {(12, 4)}, "the teacher taking it, at the same period"


def test_a_split_regular_column_puts_both_teachers_on_the_same_side(db):
    """One column, two teachers partitioning the week (Req 12a). Blinking one
    of them would show half the truth."""
    from timetable.resolver import MoveStep
    from timetable.ui.blink import cells_for_step

    put_column(db, 9, 4, 7, 11, days=(1, 2, 3))
    put_column(db, 9, 4, 12, 11, days=(4, 5))
    db.commit()
    step = MoveStep(_slot(db, 9, 4), from_period=4, to_period=6, reason="x")

    sources, destinations = cells_for_step(step)

    assert sources == {(7, 4), (12, 4)}, "only half the split column was projected"
    assert destinations == {(7, 6), (12, 6)}


def test_the_sentinel_never_appears_as_a_cell(db):
    """`generate_teacher_view` excludes teacher 0, so an unstaffed column has
    no grid row at all. Projecting one would look up a key that is never in
    the registry, and fail silently."""
    from timetable.resolver import MoveStep
    from timetable.ui.blink import cells_for_step

    put_column(db, 9, 4, SENTINEL, 11)
    db.commit()
    step = MoveStep(_slot(db, 9, 4), from_period=4, to_period=6, reason="x")

    sources, destinations = cells_for_step(step)

    assert sources == set(), "the unassigned sentinel was projected as a teacher"
    assert destinations == set()


# ---------------------------------------------------------------------------
# 2. The blink controller
#
# Two things have to be true and neither is obvious. Switching plans must not
# leave two sequences interleaved, and restoring a cell must put back what was
# THERE — the dragged cell is provisional red underneath its blink, and one
# cell can be step 1's destination and step 2's source.
# ---------------------------------------------------------------------------


class _FakeRows:
    """Stands in for the grid's ListView. Records scroll requests.

    `scroll_to` is `async def` because Flet 0.86's really is. A sync stand-in
    let the controller call it without `await` and still look correct here,
    while in the app it returned a coroutine, warned to stderr and scrolled
    nothing.
    """

    def __init__(self) -> None:
        self.scrolled: list = []

    async def scroll_to(self, *, scroll_key=None, duration=None, **kw) -> None:
        self.scrolled.append(scroll_key)


def _controller(db, registry, *, sleep=None, spawn=None, rows=None, row_keys=None):
    from tests.test_ui_wiring import FakePage
    from timetable.ui.blink import BlinkController

    return BlinkController(
        FakePage(),
        registry,
        rows or _FakeRows(),
        {} if row_keys is None else row_keys,
        sleep=sleep,
        spawn=spawn,
    )


def _cell_containers(keys):
    import flet as ft

    return {key: ft.Container(content=ft.Text("x")) for key in keys}


def _two_step_plan(db):
    """Two moves sharing one cell: step 1 lands on (7, 6) and step 2 leaves
    from it. Restoring by blanket reset would be indistinguishable from
    restoring correctly until exactly this shape appears."""
    from timetable.resolver import MoveStep, ResolutionPlan

    put_column(db, 9, 4, 7, 11)
    put_column(db, 10, 6, 7, 12)
    db.commit()
    return ResolutionPlan(
        steps=(
            MoveStep(_slot(db, 9, 4), from_period=4, to_period=6, reason="a"),
            MoveStep(_slot(db, 10, 6), from_period=6, to_period=4, reason="b"),
        ),
        teachers_touched=(7,),
        class_sections_touched=(9, 10),
    )


def _texts(n):
    import flet as ft

    return [ft.Text(f"{i + 1}. step") for i in range(n)]


def test_a_second_start_cancels_the_first_sequence(db):
    import asyncio

    plan = _two_step_plan(db)
    registry = _cell_containers([(7, 4), (7, 6)])
    spawned: list = []
    controller = _controller(
        db, registry, sleep=_noop_sleep, spawn=lambda fn, *a: spawned.append(fn(*a))
    )

    controller.start(plan, _texts(2))
    controller.start(plan, _texts(2))  # the user clicked Plan B
    asyncio.run(spawned[0])            # the abandoned sequence runs anyway
    spawned[1].close()

    assert all(c.bgcolor is None for c in registry.values()), (
        "the cancelled sequence painted the grid after being replaced"
    )


def test_stop_restores_the_cell_it_found_not_the_cell_it_wants(db):
    """The dragged cell is provisional red BEFORE the blink starts. A blanket
    restore to bgcolor=None would silently wipe it."""
    import asyncio

    import flet as ft

    plan = _two_step_plan(db)
    registry = _cell_containers([(7, 4), (7, 6)])
    spawned: list = []
    controller = _controller(
        db, registry, sleep=None, spawn=lambda fn, *a: spawned.append(fn(*a))
    )
    controller.set_provisional((7, 4))

    stopped: list = []

    async def stop_during_the_first_lit_window(seconds):
        stopped.append(seconds)
        if len(stopped) == 1:
            controller.stop()

    controller._sleep = stop_during_the_first_lit_window
    controller.start(plan, _texts(2))
    asyncio.run(spawned[0])

    assert registry[(7, 4)].bgcolor == ft.Colors.ERROR_CONTAINER, (
        "stopping mid-blink wiped the provisional colour off the dragged cell"
    )
    assert registry[(7, 6)].bgcolor is None, "a blinked cell was left tinted"
    assert all(c.badge is None for c in registry.values()), "a step badge was left on"


def test_a_cell_missing_from_the_registry_does_not_stop_the_sequence(db):
    """A row filtered out by the search box simply is not there. The step must
    still take its turn, so the written list stays in step with the grid."""
    import asyncio

    plan = _two_step_plan(db)
    registry = _cell_containers([(7, 4)])  # (7, 6) deliberately absent
    spawned: list = []
    slept: list = []

    async def record(seconds):
        slept.append(seconds)

    controller = _controller(
        db, registry, sleep=record, spawn=lambda fn, *a: spawned.append(fn(*a))
    )
    # One pass, so the count stays about the step and not about the loop
    # (FEAT-093 §3). The assertion is unchanged: one full turn per step.
    controller.start(plan, _texts(2), passes=1)
    asyncio.run(spawned[0])

    assert len([s for s in slept if s == 0.4]) == 2, (
        "a step whose cells are off-screen did not take its full turn"
    )


async def _noop_sleep(seconds):
    return None


# ---------------------------------------------------------------------------
# 3. The chooser's seams
#
# The chooser already ranks plans, numbers their steps in plain language and
# hands off to the walkthrough. It is extended, never duplicated — so the first
# thing pinned here is that its existing callers see no change at all.
# ---------------------------------------------------------------------------


def _walk(control, found=None):
    found = [] if found is None else found
    found.append(control)
    # `title` is walked too: an AlertDialog keeps its heading there, not in
    # `content`, so a traversal without it cannot see what a dialog is called.
    for attr in ("controls", "actions", "content", "title"):
        child = getattr(control, attr, None)
        if isinstance(child, list):
            for item in child:
                _walk(item, found)
        elif child is not None and not isinstance(child, str):
            _walk(child, found)
    return found


def _rendered(dialog):
    parts = []
    for control in _walk(dialog):
        for attr in ("value", "label", "content"):
            child = getattr(control, attr, None)
            if isinstance(child, str):
                parts.append(child)
    return " | ".join(parts)


def _chooser(db, plans, **kw):
    from tests.test_ui_wiring import FakePage
    from timetable.ui.chain_move import build_plan_chooser_dialog
    from timetable.ui.refresh import RefreshBus

    return build_plan_chooser_dialog(FakePage(), db, RefreshBus(), plans, **kw)


def test_the_plan_chooser_is_unchanged_for_its_existing_callers(db):
    """The move and staffing flows pass no hooks. If extending the chooser
    changed what they render, the seam would have cost more than it saved."""
    plan = _two_step_plan(db)

    dialog = _chooser(db, [plan])

    rendered = _rendered(dialog)
    assert "Option 1" in rendered, "the existing option label changed"
    assert "periods move" in rendered, "the existing option label changed"
    assert "Plan A" not in rendered, "the new labelling leaked into the old callers"
    assert "Step by step:" in rendered, "the existing step list changed"


def test_the_drop_labels_its_plans_a_b_c(db):
    from timetable.ui.chain_move import ChooserHooks

    plan = _two_step_plan(db)
    hooks = ChooserHooks(
        plan_label=lambda i, p: f"Plan {chr(65 + i)} — {len(p.steps)} step(s)"
    )

    dialog = _chooser(db, [plan, plan], hooks=hooks)

    rendered = _rendered(dialog)
    assert "Plan A — 2 step(s)" in rendered
    assert "Plan B — 2 step(s)" in rendered
    radio_group = next(
        c for c in _walk(dialog) if type(c).__name__ == "RadioGroup"
    )
    assert radio_group.value == "0", "Plan A was not preselected"


def test_selecting_a_plan_hands_over_the_freshly_built_step_lines(db):
    """`show_detail` rebuilds the step Texts on every selection, so a caller
    that kept the first batch would be highlighting dead widgets."""
    from timetable.ui.chain_move import ChooserHooks

    plan = _two_step_plan(db)
    seen: list = []
    hooks = ChooserHooks(
        on_plan_selected=lambda i, p, texts: seen.append((i, tuple(texts)))
    )

    dialog = _chooser(db, [plan, plan], hooks=hooks)
    assert len(seen) == 1, "the hook did not fire when the dialog was built"

    radio_group = next(c for c in _walk(dialog) if type(c).__name__ == "RadioGroup")
    radio_group.value = "1"
    radio_group.on_change(None)

    assert len(seen) == 2, "the hook did not fire when the plan changed"
    assert seen[1][0] == 1, "the hook was told the wrong plan index"
    # Identity, not equality: ft.Text is a dataclass with value equality, and
    # two rebuilt lines carrying the same sentence compare equal while being
    # different controls. Freshness is exactly the identity question.
    assert all(
        first is not second
        for first, second in zip(seen[0][1], seen[1][1])
    ), "the same step Texts were handed over twice"


def test_the_note_is_the_first_line_and_follows_the_selection(db):
    from timetable.ui.chain_move import ChooserHooks

    plan = _two_step_plan(db)
    hooks = ChooserHooks(note=lambda p: f"note for {len(p.steps)} steps")

    dialog = _chooser(db, [plan], hooks=hooks)

    body = [c for c in dialog.content.controls if getattr(c, "value", None)]
    assert body and body[0].value == "note for 2 steps", (
        "the advisory sentence is not the first thing in the dialog"
    )


def test_a_note_returning_none_renders_nothing(db):
    """A plan with no staffing step has nothing to advise. Rendering an empty
    line for it would be worse than rendering none."""
    from timetable.ui.chain_move import ChooserHooks

    plan = _two_step_plan(db)

    dialog = _chooser(db, [plan], hooks=ChooserHooks(note=lambda p: None))

    assert "None" not in _rendered(dialog), "a null note was rendered as text"


def test_cancel_and_handoff_both_report_themselves(db):
    from timetable.ui.chain_move import ChooserHooks

    plan = _two_step_plan(db)
    closed: list = []

    dialog = _chooser(db, [plan], hooks=ChooserHooks(on_close=closed.append))
    cancel = next(
        a for a in dialog.actions if getattr(a, "content", None) == "Cancel"
    )
    cancel.on_click(None)
    assert closed == [False], "Cancel did not report a teardown"

    assert dialog.on_dismiss is not None, "Escape would leave the grid coloured"


def test_extra_actions_reach_the_dialog(db):
    import flet as ft

    from timetable.ui.chain_move import ChooserHooks

    plan = _two_step_plan(db)
    replay = ft.TextButton(content="Replay")

    dialog = _chooser(db, [plan], hooks=ChooserHooks(extra_actions=(replay,)))

    assert replay in dialog.actions, "the Replay button was dropped"


# ---------------------------------------------------------------------------
# 4. Addressing the grid by cell
#
# A grid cell carries no identity today: _cell returns a bare Container and the
# rows are rebuilt wholesale on every refresh. The blink needs to find a cell
# by (teacher, period) and still be pointing at a live control afterwards.
# ---------------------------------------------------------------------------


def _rows(db, registry=None, row_keys=None, search=None):
    from tests.test_ui_wiring import FakePage
    from timetable.ui.grid import build_grid_rows

    return build_grid_rows(
        FakePage(),
        db,
        "teacher",
        registry=registry,
        row_keys=row_keys,
        search=search,
    )


def test_the_registry_points_at_the_container_the_blink_will_colour(db):
    import flet as ft

    put_column(db, 9, 4, 7, 11)
    db.commit()
    registry: dict = {}

    controls = _rows(db, registry=registry)

    assert (7, 4) in registry, "the teacher's period cell was not registered"
    cell = registry[(7, 4)]
    assert isinstance(cell, ft.Container), "the registry holds something uncolourable"
    assert any(cell in _walk(control) for control in controls), (
        "the registered cell is not the one actually on the page"
    )


def test_every_visible_teacher_row_has_a_scroll_key(db):
    put_column(db, 9, 4, 7, 11)
    db.commit()
    row_keys: dict = {}

    _rows(db, row_keys=row_keys)

    assert 7 in row_keys, "a row the blink may need to scroll to has no key"


def test_rebuilding_refills_the_same_registry(db):
    """The controller holds this dict by reference. If a rebuild handed back a
    NEW dict, a running sequence would go on colouring detached controls."""
    put_column(db, 9, 4, 7, 11)
    db.commit()
    registry: dict = {("stale", "entry"): object()}
    original = registry

    _rows(db, registry=registry)

    assert registry is original, "the registry was replaced rather than refilled"
    assert ("stale", "entry") not in registry, "a stale cell survived the rebuild"
    assert (7, 4) in registry


def test_a_filtered_out_row_is_simply_absent(db):
    """This is what the blink's "(not visible in this view)" branch reacts to,
    so it has to be a real absence rather than a stale entry."""
    put_column(db, 9, 4, 7, 11)
    db.commit()
    registry: dict = {}

    _rows(db, registry=registry, search="zzz-no-such-teacher")

    assert registry == {}, "a filtered-out row was still addressable"


# ---------------------------------------------------------------------------
# 5. What a drop means
#
# A teacher-grid cell is (teacher, period), so a diagonal drop says two things
# at once and no planner call accepts both. Settled with the user: the TEACHER
# wins and the period is advisory — and the dialog says so rather than
# discarding half the gesture in silence.
# ---------------------------------------------------------------------------


def _drop(db, controller, src, dst, monkeypatch=None):
    from tests.test_ui_wiring import FakePage
    from timetable.ui import grid_dnd
    from timetable.ui.refresh import RefreshBus

    page = FakePage()
    grid_dnd.open_drop_flow(
        page,
        db,
        RefreshBus(),
        controller,
        src_teacher_id=src[0],
        src_period=src[1],
        dst_teacher_id=dst[0],
        dst_period=dst[1],
    )
    return page


def _no_plans_allowed(db):
    """Any call to the planner in these tests is itself the failure."""
    from timetable.ui import grid_dnd

    called: list = []
    original = grid_dnd.find_staffing_plans

    def spy(*args, **kwargs):
        called.append((args, kwargs))
        return []

    grid_dnd.find_staffing_plans = spy
    return called, original


# `test_dropping_on_the_same_teacher_is_refused_not_planned` lived here and was
# deleted by FEAT-093, not broken by it: that drop is now a period move, and
# `test_a_same_teacher_drop_moves_the_period` in section 9 asserts what it does
# instead. Leaving it would have pinned behaviour the feature deliberately
# removed.


def test_dropping_an_extra_period_is_refused_not_planned(db):
    """A tukra is one day's slack. load_weekly_slots excludes it, so there is
    no week to re-staff and no plan to be had."""
    from timetable.ui import grid_dnd

    put_tukra_column(db, 9, 7, {1: 7})
    db.commit()
    registry = _cell_containers([(7, 7), (12, 7)])
    controller = _controller(db, registry)
    called, original = _no_plans_allowed(db)
    try:
        page = _drop(db, controller, (7, 7), (12, 7))
    finally:
        grid_dnd.find_staffing_plans = original

    assert called == [], "the planner was handed a tukra"
    assert "extra period" in _rendered(page.dialogs[-1]).lower()


def test_an_ambiguous_source_is_resolved_before_any_plan_is_offered(db):
    """A teacher's period cell can hold two classes across the week. Which
    column was dragged is a question only the user can answer."""
    from timetable.ui import grid_dnd

    put_column(db, 9, 4, 7, 11, days=(1, 2))
    put_column(db, 10, 4, 7, 12, days=(3, 4, 5))
    db.commit()
    registry = _cell_containers([(7, 4), (12, 4)])
    controller = _controller(db, registry)
    called, original = _no_plans_allowed(db)
    try:
        page = _drop(db, controller, (7, 4), (12, 4))
    finally:
        grid_dnd.find_staffing_plans = original

    assert called == [], "a plan was offered before the ambiguity was resolved"
    assert "which one" in _rendered(page.dialogs[-1]).lower()


def test_the_drop_plans_from_the_origin_period_not_the_dropped_on_period(db):
    """The decision, pinned. `find_staffing_plans` has no target-period
    argument at all; passing the dropped-on period would silently plan the
    wrong column."""
    from timetable.ui import grid_dnd

    put_column(db, 9, 4, 7, 11)
    db.commit()
    registry = _cell_containers([(7, 4), (12, 2)])
    controller = _controller(db, registry)
    called, original = _no_plans_allowed(db)
    try:
        _drop(db, controller, (7, 4), (12, 2))
    finally:
        grid_dnd.find_staffing_plans = original

    assert called, "the planner was never called"
    args, kwargs = called[0]
    assert args[1:4] == (9, 4, 12), (
        "the drop planned the wrong column, teacher, or period"
    )


def test_zero_plans_is_stated_plainly_with_only_a_way_out(db):
    from timetable.ui import grid_dnd

    put_column(db, 9, 4, 7, 11)
    db.commit()
    registry = _cell_containers([(7, 4), (12, 2)])
    controller = _controller(db, registry)
    called, original = _no_plans_allowed(db)
    try:
        page = _drop(db, controller, (7, 4), (12, 2))
    finally:
        grid_dnd.find_staffing_plans = original

    dialog = page.dialogs[-1]
    assert len(dialog.actions) == 1, "a no-plans dialog offered more than a way out"
    assert registry[(7, 4)].bgcolor is None, (
        "the provisional colour was left on a drop that produced nothing"
    )


def test_the_note_names_the_dropped_period_and_the_period_the_plan_uses(db):
    from timetable.resolver import StaffStep
    from timetable.ui.grid_dnd import advisory_note

    put_column(db, 9, 4, 7, 11)
    db.commit()
    slot = _slot(db, 9, 4)
    plan = _plan_with(
        StaffStep(
            slot=slot,
            period=4,
            to_teacher_id=12,
            to_subject_id=11,
            from_teachers=tuple((i, 7) for i in slot.assignment_ids),
            from_subject_id=11,
            reason="x",
        )
    )

    said = advisory_note(dropped_period=2, teacher_name="WaleedM")(plan)

    assert "period 2" in said, "the period the user dropped on went unmentioned"
    assert "period 4" in said, "the period the plan actually uses went unmentioned"


def test_the_note_says_so_when_the_plan_uses_the_dropped_period(db):
    from timetable.resolver import StaffStep
    from timetable.ui.grid_dnd import advisory_note

    put_column(db, 9, 4, 7, 11)
    db.commit()
    slot = _slot(db, 9, 4)
    plan = _plan_with(
        StaffStep(
            slot=slot,
            period=4,
            to_teacher_id=12,
            to_subject_id=11,
            from_teachers=tuple((i, 7) for i in slot.assignment_ids),
            from_subject_id=11,
            reason="x",
        )
    )

    said = advisory_note(dropped_period=4, teacher_name="WaleedM")(plan)

    assert "period 4" in said, "the one period involved went unmentioned"


def test_the_note_is_silent_on_a_plan_with_no_staffing_step(db):
    """ChooserHooks is shared. The first caller to pass hooks from the MOVE
    flow would hit a bare next() and raise StopIteration inside an event
    handler, where it shows up as a dead button rather than a traceback."""
    from timetable.ui.grid_dnd import advisory_note

    plan = _two_step_plan(db)

    assert advisory_note(dropped_period=2, teacher_name="WaleedM")(plan) is None


def _plan_with(*steps):
    from timetable.resolver import ResolutionPlan

    return ResolutionPlan(
        steps=tuple(steps), teachers_touched=(), class_sections_touched=()
    )


# ---------------------------------------------------------------------------
# 6. Labelling, and the gesture actually reaching the flow
# ---------------------------------------------------------------------------


def test_a_pure_staffing_plan_is_one_step_not_zero(db):
    """Checked against the real dataclass rather than assumed. Family (a) with
    nobody in the way returns a single StaffStep, so "1 step(s)" is the honest
    label — it is the OLD label ("n periods move") that would mislead here,
    because a staffing step moves no periods at all."""
    from timetable.resolver import find_staffing_plans
    from timetable.ui.chain_move import ChooserHooks

    put_column(db, 9, 4, 7, 11)
    db.commit()

    plans = find_staffing_plans(db, 9, 4, 12)

    assert plans, "a teacher who is free needs no cascade, so a plan must exist"
    assert len(plans[0].steps) == 1, "a pure staffing change is one step"

    dialog = _chooser(
        db,
        plans,
        hooks=ChooserHooks(
            plan_label=lambda i, p: f"Plan {chr(65 + i)} — {len(p.steps)} step(s)"
        ),
    )
    assert "Plan A — 1 step(s)" in _rendered(dialog)


def test_dropping_on_another_teacher_reaches_the_staffing_flow(db):
    """The gesture end to end: an empty teacher cell accepts a drop and reports
    it as (source teacher, source period, this teacher, this period)."""
    import flet as ft

    from tests.test_ui_wiring import FakePage
    from timetable.ui.grid import build_grid_rows

    put_column(db, 9, 4, 7, 11)
    db.commit()
    dropped: list = []

    controls = build_grid_rows(
        FakePage(),
        db,
        "teacher",
        registry={},
        row_keys={},
        on_drop=lambda *args: dropped.append(args),
    )

    sources = [c for c in _walk_all(controls) if isinstance(c, ft.Draggable)]
    targets = [c for c in _walk_all(controls) if isinstance(c, ft.DragTarget)]
    assert sources, "no filled cell was draggable"
    assert targets, "no empty cell could receive a drop"

    dragged = next(c for c in sources if c.data == (7, 4))
    target = targets[0]

    class _Event:
        src = dragged

    target.on_accept(_Event())

    assert dropped, "the drop never reached the staffing flow"
    assert dropped[0][:2] == (7, 4), "the dragged column was misidentified"


def test_a_filled_cell_is_not_a_drop_target(db):
    """An occupied cell asks a different question — "swap these two?" — which
    this feature does not answer, so it must not accept a drop at all."""
    import flet as ft

    from tests.test_ui_wiring import FakePage
    from timetable.ui.grid import build_grid_rows

    put_column(db, 9, 4, 7, 11)
    db.commit()

    controls = build_grid_rows(
        FakePage(), db, "teacher", registry={}, row_keys={}, on_drop=lambda *a: None
    )

    for target in [c for c in _walk_all(controls) if isinstance(c, ft.DragTarget)]:
        assert not _cell_label(target.content), (
            "a cell with a subject in it was offered as a drop target"
        )


def _cell_label(container):
    label = getattr(container, "content", None)
    return getattr(label, "value", "") or ""


def _walk_all(controls):
    found: list = []
    for control in controls:
        _walk(control, found)
    return found


# ---------------------------------------------------------------------------
# 7. The blink loops until the user acts (FEAT-093 §3)
#
# One pass was over before the user had found the row. It now cycles for as
# long as the plan window is open — which needs no new teardown, because the
# generation counter already ends it from all four exits.
# ---------------------------------------------------------------------------


def test_the_blink_keeps_cycling_until_it_is_stopped(db):
    import asyncio

    plan = _two_step_plan(db)
    registry = _cell_containers([(7, 4), (7, 6)])
    spawned: list = []
    controller = _controller(
        db, registry, spawn=lambda fn, *a: spawned.append(fn(*a))
    )

    lit: list = []

    async def count_lit_windows(seconds):
        if seconds == 0.4:
            lit.append(seconds)
            if len(lit) >= 30:
                controller.stop()

    controller._sleep = count_lit_windows
    controller.start(plan, _texts(2))
    asyncio.run(spawned[0])

    # 30 lit windows over a two-step plan is fifteen passes — comfortably past
    # the "at least ten times" the user asked for, and it stopped on demand.
    assert len(lit) == 30, "the sequence did not keep cycling"
    assert all(c.bgcolor is None for c in registry.values()), (
        "stopping mid-cycle left a cell lit"
    )


def test_a_single_pass_can_be_asked_for(db):
    """The tests need determinism; the app does not pass this."""
    import asyncio

    plan = _two_step_plan(db)
    registry = _cell_containers([(7, 4), (7, 6)])
    spawned: list = []
    lit: list = []

    async def record(seconds):
        if seconds == 0.4:
            lit.append(seconds)

    controller = _controller(
        db, registry, sleep=record, spawn=lambda fn, *a: spawned.append(fn(*a))
    )
    controller.start(plan, _texts(2), passes=1)
    asyncio.run(spawned[0])

    assert len(lit) == 2, "one pass over a two-step plan is two lit windows"


def test_a_cycle_is_separated_from_the_next(db):
    """Without a pause between passes, step 1 of pass 2 follows step 2 of
    pass 1 at the same rhythm and the loop reads as one long sequence."""
    import asyncio

    plan = _two_step_plan(db)
    registry = _cell_containers([(7, 4), (7, 6)])
    spawned: list = []
    slept: list = []

    async def record(seconds):
        slept.append(seconds)

    controller = _controller(
        db, registry, sleep=record, spawn=lambda fn, *a: spawned.append(fn(*a))
    )
    controller.start(plan, _texts(2), passes=2)
    asyncio.run(spawned[0])

    assert 0.7 in slept, "there is no pause between one cycle and the next"


def test_the_loop_cannot_spin_forever_if_a_teardown_is_missed(db):
    """Cancellation is sound, but an unbounded loop in a coroutine that
    outlived a missed teardown would burn a core. The cap turns that bug into
    a stopped animation."""
    import asyncio

    from timetable.ui import blink

    plan = _two_step_plan(db)
    registry = _cell_containers([(7, 4), (7, 6)])
    spawned: list = []
    lit: list = []

    async def record(seconds):
        if seconds == 0.4:
            lit.append(seconds)

    controller = _controller(
        db, registry, sleep=record, spawn=lambda fn, *a: spawned.append(fn(*a))
    )
    original = blink._MAX_PASSES
    blink._MAX_PASSES = 3
    try:
        controller.start(plan, _texts(2))  # nobody ever stops it
        asyncio.run(spawned[0])
    finally:
        blink._MAX_PASSES = original

    assert len(lit) == 6, "the safety cap did not bound the loop"


# ---------------------------------------------------------------------------
# 8. The plan window stops covering the grid (FEAT-093 §2)
#
# The window describes blinking that was happening behind it, dimmed by its own
# modal barrier. Anchoring it to the top and clearing the barrier is what makes
# "see the plan rather than read it" actually true.
# ---------------------------------------------------------------------------


# `test_the_plan_window_sits_above_the_grid_when_asked` and
# `test_a_long_plan_scrolls_inside_the_window_instead_of_growing_over_the_grid`
# were deleted by FEAT-094: they pinned anchor_top, and a docked panel
# supersedes anchoring a dialog. Section 11 asserts what replaces them.


def test_the_plan_window_is_unchanged_for_the_class_editor_flows(db):
    """The move flow and the staffing flow pass no hooks and must look exactly
    as they always have."""
    plan = _two_step_plan(db)

    dialog = _chooser(db, [plan])

    assert dialog.alignment is None, "an existing caller's window moved"
    assert dialog.barrier_color is None, "an existing caller's backdrop changed"
    assert dialog.content.height is None, "an existing caller's window got capped"


# ---------------------------------------------------------------------------
# 9. Both moves live on the teacher grid (FEAT-093 §4)
#
# FEAT-092 refused a same-teacher drop and pointed at the Class Editor. That
# refusal protected nothing: a same-teacher drop is a PURE PERIOD CHANGE, which
# is precisely and only what find_resolution_plans answers — and unlike the
# staffing path, it honours the dropped-on period exactly.
# ---------------------------------------------------------------------------


def _spy_on_both_planners():
    from timetable.ui import grid_dnd

    calls: dict = {"move": [], "staff": []}
    originals = (grid_dnd.find_resolution_plans, grid_dnd.find_staffing_plans)

    def move_spy(*args, **kwargs):
        calls["move"].append((args, kwargs))
        return []

    def staff_spy(*args, **kwargs):
        calls["staff"].append((args, kwargs))
        return []

    grid_dnd.find_resolution_plans = move_spy
    grid_dnd.find_staffing_plans = staff_spy
    return calls, originals


def _restore_planners(originals):
    from timetable.ui import grid_dnd

    grid_dnd.find_resolution_plans, grid_dnd.find_staffing_plans = originals


def test_a_same_teacher_drop_moves_the_period(db):
    """The dropped-on period is honoured EXACTLY here — there is a target-period
    argument to pass it to, which is the whole difference from the staffing
    path."""
    put_column(db, 9, 4, 7, 11)
    db.commit()
    registry = _cell_containers([(7, 4), (7, 2)])
    controller = _controller(db, registry)
    calls, originals = _spy_on_both_planners()
    try:
        _drop(db, controller, (7, 4), (7, 2))
    finally:
        _restore_planners(originals)

    assert calls["staff"] == [], "a same-teacher drop was sent to the staffing planner"
    assert calls["move"], "the move planner was never called"
    args, _ = calls["move"][0]
    assert args[1:4] == (9, 4, 2), (
        "the move planner was given the wrong class, origin or target period"
    )


def test_a_same_teacher_drop_is_no_longer_refused(db):
    put_column(db, 9, 4, 7, 11)
    db.commit()
    registry = _cell_containers([(7, 4), (7, 2)])
    controller = _controller(db, registry)
    calls, originals = _spy_on_both_planners()
    try:
        page = _drop(db, controller, (7, 4), (7, 2))
    finally:
        _restore_planners(originals)

    rendered = _rendered(page.dialogs[-1]).lower()
    assert "class editor" not in rendered, (
        "the grid still sends the user to another screen for a job it can do"
    )


def test_an_ambiguous_same_teacher_drop_still_asks_which_one(db):
    """This check used to sit BELOW the refusal, so a same-teacher drop never
    reached it. Moving the refusal out puts this path under it for the first
    time."""
    put_column(db, 9, 4, 7, 11, days=(1, 2))
    put_column(db, 10, 4, 7, 12, days=(3, 4, 5))
    db.commit()
    registry = _cell_containers([(7, 4), (7, 2)])
    controller = _controller(db, registry)
    calls, originals = _spy_on_both_planners()
    try:
        page = _drop(db, controller, (7, 4), (7, 2))
    finally:
        _restore_planners(originals)

    assert calls["move"] == [], "a plan was offered before the ambiguity was resolved"
    assert "which one" in _rendered(page.dialogs[-1]).lower()


def test_a_different_teacher_drop_still_reaches_the_staffing_planner(db):
    """The FEAT-092 anchor: restructuring the flow must not reroute this."""
    put_column(db, 9, 4, 7, 11)
    db.commit()
    registry = _cell_containers([(7, 4), (12, 2)])
    controller = _controller(db, registry)
    calls, originals = _spy_on_both_planners()
    try:
        _drop(db, controller, (7, 4), (12, 2))
    finally:
        _restore_planners(originals)

    assert calls["move"] == [], "a staffing change was sent to the move planner"
    args, _ = calls["staff"][0]
    assert args[1:4] == (9, 4, 12)


def test_the_two_paths_report_different_dead_ends(db):
    """Telling someone "no way to give this period to that teacher" after they
    dropped on the SAME teacher describes something they did not ask for."""
    put_column(db, 9, 4, 7, 11)
    db.commit()
    registry = _cell_containers([(7, 4), (7, 2), (12, 2)])
    controller = _controller(db, registry)
    calls, originals = _spy_on_both_planners()
    try:
        same = _rendered(_drop(db, controller, (7, 4), (7, 2)).dialogs[-1]).lower()
        other = _rendered(_drop(db, controller, (7, 4), (12, 2)).dialogs[-1]).lower()
    finally:
        _restore_planners(originals)

    assert "teacher" not in same, "a period move was explained as a staffing change"
    assert "teacher" in other, "a staffing change was explained as a period move"


# `test_the_drop_flow_actually_asks_for_the_anchored_window` was deleted by
# FEAT-094 — the drop no longer opens a window at all.
# `test_a_drop_opens_the_panel_and_not_a_dialog` in section 11 is its heir.


# ---------------------------------------------------------------------------
# 10. A plan's body, separable from its dialog (FEAT-094 §3)
#
# The Grid tab needs the plan's controls without a dialog around them. The
# Class Editor still wants the dialog. So the body is extracted and the dialog
# becomes a wrapper — and the first thing pinned is that the wrapper renders
# what it always did.
# ---------------------------------------------------------------------------


def test_the_chooser_dialog_is_unchanged_by_the_extraction(db):
    from timetable.ui.chain_move import ChooserHooks

    plan = _two_step_plan(db)

    plain = _rendered(_chooser(db, [plan]))
    hooked = _rendered(
        _chooser(db, [plan], hooks=ChooserHooks(plan_label=lambda i, p: "Plan A"))
    )

    assert "Option 1" in plain and "periods move" in plain
    assert "Step by step:" in plain
    assert "Nothing is saved until you approve the final step." in plain
    assert "Cancel" in plain and "Use this plan" in plain
    assert "Plan A" in hooked, "the hooks stopped reaching the dialog"


def test_the_walkthrough_dialog_is_unchanged_by_the_extraction(db):
    from tests.test_ui_wiring import FakePage
    from timetable.ui.chain_move import build_plan_walkthrough_dialog
    from timetable.ui.refresh import RefreshBus

    plan = _two_step_plan(db)

    dialog = build_plan_walkthrough_dialog(FakePage(), db, RefreshBus(), plan)

    rendered = _rendered(dialog)
    assert "Approve each step" in rendered, "the walkthrough lost its title"
    assert "nothing saved yet" in rendered, "the walkthrough lost its reassurance"
    assert [getattr(a, "content", None) for a in dialog.actions] == [
        "Cancel",
        "Back",
        "Approve step",
    ], "the walkthrough's actions changed"


def test_a_chooser_body_can_be_had_without_a_dialog(db):
    from timetable.ui.chain_move import build_plan_chooser_body

    plan = _two_step_plan(db)

    body = _body(db, build_plan_chooser_body, [plan])

    assert body.controls, "a body with nothing in it"
    assert [getattr(a, "content", None) for a in body.actions] == [
        "Cancel",
        "Use this plan",
    ]


def test_a_walkthrough_body_can_be_had_without_a_dialog(db):
    from timetable.ui.chain_move import build_plan_walkthrough_body

    plan = _two_step_plan(db)

    body = _body(db, build_plan_walkthrough_body, plan)

    assert body.controls, "a body with nothing in it"
    assert [getattr(a, "content", None) for a in body.actions] == [
        "Cancel",
        "Back",
        "Approve step",
    ]


def _body(db, builder, *args, **kw):
    from tests.test_ui_wiring import FakePage
    from timetable.ui.refresh import RefreshBus

    return builder(FakePage(), db, RefreshBus(), *args, **kw)


# ---------------------------------------------------------------------------
# 11. The grid hosts a plan beside itself (FEAT-094 §2)
#
# Two panels exist from the start and exactly one is ever visible, so showing a
# plan is a `visible` flag rather than a re-parenting — nothing for a running
# blink to lose its grip on.
# ---------------------------------------------------------------------------


def _grid_screen(db, width=1920):
    from tests.test_ui_wiring import FakePage
    from timetable.ui.grid import build_grid_with_toggle
    from timetable.ui.refresh import RefreshBus

    page = FakePage()
    page.width = width
    bus = RefreshBus()
    return page, bus, build_grid_with_toggle(page, db, bus)


def _panels(screen):
    from timetable.ui.grid import PlanHost

    host = screen.data
    assert isinstance(host, PlanHost), "the grid screen exposes no plan host"
    return host


def test_the_plan_panel_starts_hidden(db):
    put_column(db, 9, 4, 7, 11)
    db.commit()

    _page, _bus, screen = _grid_screen(db)
    host = _panels(screen)

    assert not host.side.visible and not host.bottom.visible, (
        "the grid opened with an empty plan panel taking up room"
    )


def test_a_wide_window_docks_the_plan_beside_the_grid(db):
    import flet as ft

    put_column(db, 9, 4, 7, 11)
    db.commit()
    _page, _bus, screen = _grid_screen(db, width=1920)
    host = _panels(screen)

    host.show([ft.Text("a plan")])

    assert host.side.visible, "a wide window did not dock the plan beside the grid"
    assert not host.bottom.visible


def test_a_narrow_window_drops_the_plan_underneath(db):
    """1166px of grid plus 420px of panel does not fit in 1366."""
    import flet as ft

    put_column(db, 9, 4, 7, 11)
    db.commit()
    _page, _bus, screen = _grid_screen(db, width=1366)
    host = _panels(screen)

    host.show([ft.Text("a plan")])

    assert host.bottom.visible, "a narrow window squeezed the grid instead"
    assert not host.side.visible


def test_an_unknown_window_width_docks_it_beside(db):
    """The user's stated preference is the side panel, so an unknown width
    gets it rather than the fallback."""
    import flet as ft

    put_column(db, 9, 4, 7, 11)
    db.commit()
    _page, _bus, screen = _grid_screen(db, width=None)
    host = _panels(screen)

    host.show([ft.Text("a plan")])

    assert host.side.visible


def test_refreshing_the_grid_hides_a_stale_plan(db):
    """A commit fires bus.notify(); a panel describing the timetable as it WAS
    must not outlive the rows it was describing."""
    import flet as ft

    put_column(db, 9, 4, 7, 11)
    db.commit()
    _page, bus, screen = _grid_screen(db)
    host = _panels(screen)
    host.show([ft.Text("a plan")])

    bus.notify()

    assert not host.side.visible and not host.bottom.visible, (
        "a stale plan survived the refresh that invalidated it"
    )


def test_the_teacher_list_is_still_bounded_by_a_legal_parent(db):
    """CLAUDE.md §8: a ListView's expand=True bounds its height only when the
    direct parent is a Column/Row/View/Page. Wrapping the grid in a Row is
    where that guarantee could quietly break, and it once left only the first
    eight teachers reachable."""
    import flet as ft

    put_column(db, 9, 4, 7, 11)
    db.commit()
    _page, _bus, screen = _grid_screen(db)

    lists = [c for c in _walk(screen) if isinstance(c, ft.ListView)]
    assert lists, "the grid has no ListView at all"
    for view in lists:
        parent = _parent_of(screen, view)
        assert isinstance(parent, (ft.Column, ft.Row, ft.View)), (
            f"a scrolling list is bounded by {type(parent).__name__}, which "
            f"does not bound expand=True"
        )


def _parent_of(root, target, parent=None):
    if root is target:
        return parent
    for attr in ("controls", "actions", "content"):
        child = getattr(root, attr, None)
        children = child if isinstance(child, list) else ([child] if child else [])
        for item in children:
            if isinstance(item, str):
                continue
            found = _parent_of(item, target, root)
            if found is not None or item is target:
                return found if found is not None else root
    return None


def test_the_grid_row_stretches_so_the_list_keeps_a_bounded_height(db):
    """A Row centres its children vertically by default, which would let the
    grid Column size to its content and leave the ListView unbounded — and a
    scroller that believes everything fits refuses to scroll. This is the
    single real risk in docking a panel beside the grid."""
    import flet as ft

    put_column(db, 9, 4, 7, 11)
    db.commit()
    _page, _bus, screen = _grid_screen(db)

    view = next(c for c in _walk(screen) if isinstance(c, ft.ListView))
    grid_column = _parent_of(screen, view)
    row = _parent_of(screen, grid_column)

    assert isinstance(row, ft.Row), "the grid column is no longer in a Row"
    assert row.vertical_alignment == ft.CrossAxisAlignment.STRETCH, (
        "the grid row does not stretch, so the teacher list has no bounded "
        "height and will refuse to scroll"
    )


# ---------------------------------------------------------------------------
# 12. The plan sits beside the grid, not on it (FEAT-094 §4)
# ---------------------------------------------------------------------------


class _FakeHost:
    """Records what the grid would have shown, without a window anywhere."""

    def __init__(self) -> None:
        self.shown: list = []
        self.hidden = 0

    def show(self, controls) -> None:
        self.shown.append(controls)

    def hide(self) -> None:
        self.hidden += 1


def _drop_into_panel(db, controller, src, dst, host, reveal=None):
    from tests.test_ui_wiring import FakePage
    from timetable.ui import grid_dnd
    from timetable.ui.refresh import RefreshBus

    page = FakePage()
    grid_dnd.open_drop_flow(
        page,
        db,
        RefreshBus(),
        controller,
        src_teacher_id=src[0],
        src_period=src[1],
        dst_teacher_id=dst[0],
        dst_period=dst[1],
        host=host,
        reveal=reveal,
    )
    return page


def _staffed_drop(db, host, spawned):
    from timetable.resolver import find_staffing_plans
    from timetable.ui import grid_dnd

    put_column(db, 9, 4, 7, 11)
    db.commit()
    registry = _cell_containers([(7, 4), (12, 2)])
    controller = _controller(
        db, registry, sleep=_noop_sleep, spawn=lambda fn, *a: spawned.append(fn(*a))
    )
    real = grid_dnd.find_staffing_plans
    grid_dnd.find_staffing_plans = lambda *a, **k: find_staffing_plans(db, 9, 4, 12)
    try:
        page = _drop_into_panel(db, controller, (7, 4), (12, 2), host)
    finally:
        grid_dnd.find_staffing_plans = real
    return page, registry, controller


def test_a_drop_opens_the_panel_and_not_a_dialog(db):
    """The whole point of the feature, so it is asserted directly."""
    spawned: list = []
    host = _FakeHost()

    page, _registry, _controller_ = _staffed_drop(db, host, spawned)
    for coro in spawned:
        coro.close()

    assert host.shown, "the drop put nothing in the panel"
    assert page.dialogs == [], "the drop opened a window over the grid"


def test_the_panel_shows_the_plans_and_their_steps(db):
    spawned: list = []
    host = _FakeHost()

    _page, _registry, _controller_ = _staffed_drop(db, host, spawned)
    for coro in spawned:
        coro.close()

    rendered = " | ".join(
        part for control in host.shown[-1] for part in _labels_of(control)
    )
    assert "Plan A" in rendered, "the panel does not label its plans"
    assert "Give" in rendered or "Move" in rendered, "the panel shows no steps"


def test_selecting_a_plan_does_not_start_the_blink(db):
    """The blink used to begin the moment a plan was shown and cycle every
    step forever, so there was no way to hold one step still and read it
    against the grid. Steps are links now: nothing animates until one is
    clicked."""
    spawned: list = []
    host = _FakeHost()

    _staffed_drop(db, host, spawned)

    assert spawned == [], "showing a plan started the blink on its own"


def _step_links(controls):
    """The clickable step containers, in step order. A step is an ft.Container
    wrapping the ft.Text the blink colours."""
    import flet as ft

    out = []
    for control in controls:
        for item in _walk(control):
            if not isinstance(item, ft.Container) or item.on_click is None:
                continue
            # The walkthrough prefixes its lines with ✓ / ▶ / ·, so matching on
            # a leading digit would have found the chooser's steps only.
            text = getattr(item, "content", None)
            if isinstance(getattr(text, "value", None), str):
                out.append(item)
    return out


def test_clicking_a_step_blinks_only_that_step(db):
    """Two steps, one clicked: only its own cells are painted, and the badge
    keeps the real step number rather than restarting at 1."""
    import asyncio

    from timetable.ui.blink import cells_for_step

    plan = _two_step_plan(db)
    registry = _cell_containers([(7, 4), (7, 6)])
    spawned: list = []
    controller = _controller(
        db, registry, sleep=_noop_sleep, spawn=lambda fn, *a: spawned.append(fn(*a))
    )
    painted: list = []
    real_paint = controller._paint

    def spy(key, colour, number):
        painted.append((key, number))
        real_paint(key, colour, number)

    controller._paint = spy

    controller.start(plan, _texts(2), passes=1, only=1)
    asyncio.run(spawned[0])

    wanted = set()
    for side in cells_for_step(plan.steps[1]):
        wanted |= side
    assert {key for key, _ in painted} == wanted, (
        "clicking step 2 painted cells belonging to another step"
    )
    assert {number for _, number in painted} == {2}, (
        "a clicked step was renumbered from 1 instead of keeping its own number"
    )


def test_clicking_another_step_cancels_the_first(db):
    """Cancellation rides the generation counter, so a second click stops the
    first step's pulse without any extra bookkeeping."""
    import asyncio

    plan = _two_step_plan(db)
    registry = _cell_containers([(7, 4), (7, 6)])
    spawned: list = []
    controller = _controller(
        db, registry, sleep=_noop_sleep, spawn=lambda fn, *a: spawned.append(fn(*a))
    )

    controller.start(plan, _texts(2), only=0)
    first = controller._generation
    controller.start(plan, _texts(2), only=1)

    assert controller._generation != first, "the second click did not cancel the first"
    asyncio.run(spawned[0])  # the abandoned pulse runs anyway
    assert all(c.bgcolor is None for c in registry.values()), (
        "the cancelled step kept painting after another step was clicked"
    )
    spawned[1].close()


def test_a_single_step_keeps_repeating(db):
    """'Blink consistently until we click on next step' — one step, many
    passes, not one flash."""
    import asyncio

    from timetable.ui.blink import cells_for_step

    plan = _two_step_plan(db)
    cells = set()
    for side in cells_for_step(plan.steps[0]):
        cells |= side
    registry = _cell_containers(sorted(cells))
    spawned: list = []
    controller = _controller(
        db, registry, sleep=_noop_sleep, spawn=lambda fn, *a: spawned.append(fn(*a))
    )
    painted: list = []
    real_paint = controller._paint

    def spy(key, colour, number):
        painted.append(key)
        real_paint(key, colour, number)

    controller._paint = spy

    controller.start(plan, _texts(2), passes=3, only=0)
    asyncio.run(spawned[0])

    assert len(painted) == 3 * len(cells), "a clicked step blinked once, not repeatedly"


def test_the_panel_offers_play_all_steps(db):
    """The whole-plan walkthrough the user asked to keep, behind a button."""
    spawned: list = []
    host = _FakeHost()

    _staffed_drop(db, host, spawned)
    assert spawned == []

    button = _button_in(host.shown[-1], "Play all steps")
    assert button is not None, "the panel has no way to play the whole plan"
    button.on_click(None)
    assert spawned, "'Play all steps' did not start the blink"
    for coro in spawned:
        coro.close()


def test_a_step_in_the_panel_is_clickable_and_blinks_it(db):
    spawned: list = []
    host = _FakeHost()

    _staffed_drop(db, host, spawned)
    links = _step_links(host.shown[-1])

    assert links, "the panel's steps are not clickable"
    links[0].on_click(None)

    assert spawned, "clicking a step did not start the blink"
    for coro in spawned:
        coro.close()


def test_clicking_a_step_reveals_a_filtered_out_row(db):
    """A row filtered out of the grid has no registry entry, so the blink
    would paint nothing. Only widening the filter can fix that — scrolling
    cannot reach a row that was never built."""
    revealed: list = []
    spawned: list = []
    host = _FakeHost()

    from timetable.resolver import find_staffing_plans
    from timetable.ui import grid_dnd

    put_column(db, 9, 4, 7, 11)
    db.commit()
    # Deliberately empty: every cell the plan touches is missing, exactly as a
    # search filter leaves it.
    controller = _controller(
        db, {}, sleep=_noop_sleep, spawn=lambda fn, *a: spawned.append(fn(*a))
    )
    real = grid_dnd.find_staffing_plans
    grid_dnd.find_staffing_plans = lambda *a, **k: find_staffing_plans(db, 9, 4, 12)
    try:
        _drop_into_panel(
            db, controller, (7, 4), (12, 2), host, reveal=lambda: revealed.append(True)
        )
    finally:
        grid_dnd.find_staffing_plans = real

    _step_links(host.shown[-1])[0].on_click(None)

    assert revealed, "a step whose row is filtered out did not widen the filter"
    for coro in spawned:
        coro.close()


def test_the_walkthrough_steps_are_clickable_too(db):
    """The screen where the user actually commits — being able to re-check a
    step there matters more than in the chooser."""
    spawned: list = []
    host = _FakeHost()

    _staffed_drop(db, host, spawned)
    _button_in(host.shown[-1], "Use this plan").on_click(None)

    links = _step_links(host.shown[-1])
    assert links, "the walkthrough's steps are not clickable"
    links[0].on_click(None)

    assert spawned, "clicking a step in the walkthrough did not blink it"
    for coro in spawned:
        coro.close()


def test_using_a_plan_keeps_the_walkthrough_in_the_panel(db):
    """Approving steps must not put a dialog back over the grid."""
    spawned: list = []
    host = _FakeHost()

    page, _registry, _controller_ = _staffed_drop(db, host, spawned)
    for coro in spawned:
        coro.close()

    _button_in(host.shown[-1], "Use this plan").on_click(None)

    assert len(host.shown) == 2, "the walkthrough did not go into the panel"
    assert page.dialogs == [], "the walkthrough opened a window over the grid"
    # A one-step plan's button reads "Approve & save", not "Approve step" —
    # the walkthrough says so deliberately when the next approval is also the
    # commit. Asserting either would have hidden that.
    assert (
        _button_in(host.shown[-1], "Approve & save") is not None
        or _button_in(host.shown[-1], "Approve step") is not None
    ), "the panel is not showing the approval step"


def test_cancelling_from_the_panel_clears_the_provisional_colour(db):
    spawned: list = []
    host = _FakeHost()

    _page, registry, _c = _staffed_drop(db, host, spawned)
    for coro in spawned:
        coro.close()

    _button_in(host.shown[-1], "Cancel").on_click(None)

    assert host.hidden, "cancelling left the panel open"
    assert registry[(7, 4)].bgcolor is None, "cancelling left the cell red"


def _button_in(controls, label):
    """The panel lays its buttons out in a Row, so they are one level down
    from the list the host was handed."""
    for control in controls:
        for item in _walk(control):
            if getattr(item, "content", None) == label:
                return item
    return None


def _labels_of(control):
    out: list = []
    for item in _walk(control):
        for attr in ("value", "label", "content"):
            child = getattr(item, attr, None)
            if isinstance(child, str):
                out.append(child)
    return out


def test_the_grid_hands_its_panel_to_the_drop_flow(db):
    """The same trap as FEAT-093's inert anchor_top, and worse: with no host
    the drop would raise AttributeError rather than merely do nothing. Testing
    that open_drop_flow ACCEPTS a host is not testing that the grid gives it
    one (CLAUDE.md §6)."""
    import flet as ft

    from timetable.ui import grid as grid_module

    put_column(db, 9, 4, 7, 11)
    db.commit()
    _page, _bus, screen = _grid_screen(db)
    host = _panels(screen)

    seen: dict = {}
    original = grid_module.open_drop_flow
    grid_module.open_drop_flow = lambda *a, **kw: seen.update(kw)
    try:
        dragged = next(
            c for c in _walk(screen) if isinstance(c, ft.Draggable) and c.data == (7, 4)
        )
        target = next(c for c in _walk(screen) if isinstance(c, ft.DragTarget))

        class _Event:
            src = dragged

        target.on_accept(_Event())
    finally:
        grid_module.open_drop_flow = original

    assert seen.get("host") is host, (
        "the grid never handed its panel to the drop flow, so a drop would "
        "have nowhere to put the plan"
    )


def test_the_blink_actually_scrolls_the_row_into_view(db):
    """Flet 0.86's ListView.scroll_to is a COROUTINE. Called without await it
    returns a coroutine object, warns once to stderr and scrolls nothing — so
    "bring the row into view" silently did nothing in the real app.

    Every earlier test passed an empty row_keys, so `_bring_into_view` returned
    before ever reaching the call and the whole path went unexercised. This one
    populates it.
    """
    import asyncio

    plan = _two_step_plan(db)
    registry = _cell_containers([(7, 4), (7, 6)])
    rows = _FakeRows()
    spawned: list = []
    controller = _controller(
        db,
        registry,
        sleep=_noop_sleep,
        spawn=lambda fn, *a: spawned.append(fn(*a)),
        rows=rows,
        row_keys={7: "teacher-7"},
    )

    controller.start(plan, _texts(2), passes=1)
    asyncio.run(spawned[0])

    assert rows.scrolled == ["teacher-7"], (
        "the row was never scrolled into view — scroll_to was not awaited"
    )


def test_a_frozen_cell_does_not_kill_the_drop(db):
    """Flet marks some controls frozen and raises on any assignment. A drop
    crashed on exactly that inside set_provisional, losing the gesture, the
    plan and the panel over a colour."""
    import flet as ft

    from timetable.ui.blink import PROVISIONAL_COLOR

    class _Frozen(ft.Container):
        def __setattr__(self, name, value):
            if name in ("bgcolor", "badge") and getattr(self, "_ready", False):
                raise RuntimeError("Frozen controls cannot be updated.")
            super().__setattr__(name, value)

    frozen = _Frozen(content=ft.Text("x"))
    frozen._ready = True
    ok = ft.Container(content=ft.Text("y"))
    controller = _controller(db, {(7, 4): frozen, (7, 6): ok})

    controller.set_provisional((7, 4))   # must not raise
    controller.set_provisional((7, 6))

    assert ok.bgcolor == PROVISIONAL_COLOR, "a healthy cell was not marked"
    controller.clear_provisional()       # must not raise either
    assert ok.bgcolor is None
