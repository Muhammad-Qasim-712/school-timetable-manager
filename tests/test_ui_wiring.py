"""UI wiring tests — audit remediation Stage 6.

The audit's root cause was that 412 tests passed while the application was
unusable: no test imported timetable.ui or timetable.app, so nothing checked
that the tested core was actually *reachable*. CLAUDE.md §6 excused the UI
from coverage ("exercised manually"), and the manual pass never happened.

These tests close that hole. They deliberately do NOT chase UI coverage —
they assert the three properties whose absence made the app hollow:

  1. every mutation the core exposes is reachable from some screen;
  2. the operations the UI exposes are sufficient to fill every one of the
     630 slots, extras included;
  3. the shell builds, and a write refreshes every view derived from it.
"""

from __future__ import annotations

import ast
import sqlite3
from pathlib import Path

import pytest

from timetable.operations import fill_tukra, place_assignment
from timetable.ui.refresh import RefreshBus
from timetable.validation import check_conservation

_PACKAGE_ROOT = Path(__file__).resolve().parent.parent / "timetable"
_UI_FILES = sorted((_PACKAGE_ROOT / "ui").glob("*.py")) + [_PACKAGE_ROOT / "app.py"]


# ---------------------------------------------------------------------------
# 1. The refresh bus itself
# ---------------------------------------------------------------------------


def test_refresh_bus_notify_calls_every_subscriber_in_order():
    bus = RefreshBus()
    calls: list[str] = []
    bus.subscribe(lambda: calls.append("panel"))
    bus.subscribe(lambda: calls.append("status"))
    bus.subscribe(lambda: calls.append("repaint"))

    bus.notify()

    # Order matters: app.py subscribes page.update last, so every panel must
    # already have rebuilt by the time the repaint runs.
    assert calls == ["panel", "status", "repaint"]


def test_refresh_bus_notify_is_repeatable():
    bus = RefreshBus()
    calls: list[int] = []
    bus.subscribe(lambda: calls.append(1))
    bus.notify()
    bus.notify()
    assert len(calls) == 2


def test_refresh_bus_unsubscribe_stops_further_rebuilds():
    bus = RefreshBus()
    calls: list[int] = []

    def rebuild() -> None:
        calls.append(1)

    bus.subscribe(rebuild)
    bus.notify()
    bus.unsubscribe(rebuild)
    bus.notify()

    assert len(calls) == 1
    assert bus.subscriber_count == 0


def test_refresh_bus_subscriber_may_unsubscribe_itself_during_notify():
    bus = RefreshBus()
    calls: list[str] = []

    def once() -> None:
        calls.append("once")
        bus.unsubscribe(once)

    bus.subscribe(once)
    bus.subscribe(lambda: calls.append("other"))

    bus.notify()
    bus.notify()

    assert calls == ["once", "other", "other"]


# ---------------------------------------------------------------------------
# 2. Reachability — the test that would have caught the hollow app
# ---------------------------------------------------------------------------


def _public_names_in(module_filename: str) -> set[str]:
    tree = ast.parse((_PACKAGE_ROOT / module_filename).read_text(encoding="utf-8"))
    return {
        node.name
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and not node.name.startswith("_")
    }


def _public_operation_names() -> set[str]:
    # solver.py is included deliberately: FEAT-060/061 are exactly the kind
    # of well-tested module that the audit found sitting unreachable, so the
    # guard covers them from the day they land.
    return _public_names_in("operations.py") | _public_names_in("solver.py")


def _names_referenced_by_ui() -> set[str]:
    referenced: set[str] = set()
    for path in _UI_FILES:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Name):
                referenced.add(node.id)
            elif isinstance(node, ast.Attribute):
                referenced.add(node.attr)
            elif isinstance(node, ast.alias):
                referenced.add(node.asname or node.name.split(".")[-1])
    return referenced


# Core functions that legitimately have no direct UI caller, each with the
# reason. Anything NOT on this list must be reachable from a screen.
_ALLOWED_UNREACHABLE = {
    # Internal to the preview/commit machinery; screens use the preview_*
    # and commit verbs built on top of it, never the session directly.
    "open_pending_session",
    # Consulted by _relocate inside the chain-move cascade, which is the
    # only context where cell protection is a decision.
    "is_cell_protected",
    # FEAT-097 plumbing. Screens use list_actions and rollback_last_action;
    # these are how operations.py records itself, and no screen should be
    # opening or pruning the history by hand.
    "recorded_action",
    "open_action",
    "close_action",
    "records",
    "prune_actions",
    # Superseded by list_actions; kept until change_log is fully retired.
    "list_change_history",
}


def test_every_public_operation_is_reachable_from_the_ui():
    """The audit found fill_tukra, rename_tukra, clear_tukra, list_open_tukry,
    set_split_regular and edit_elective_block fully built and tested but
    called by nothing — 60 of the 630 slots and Req 12a had no user-facing
    surface at all. This asserts that can never silently recur."""
    unreachable = _public_operation_names() - _names_referenced_by_ui()
    unexpected = sorted(unreachable - _ALLOWED_UNREACHABLE)
    assert not unexpected, (
        "These operations are built and tested but no screen calls them, so "
        f"the user cannot reach them: {unexpected}"
    )


def test_tukra_fill_is_reachable_specifically():
    """Pinned separately from the sweep above, because this single omission
    is what made a complete timetable structurally impossible."""
    assert "fill_tukra" in _names_referenced_by_ui()


def test_no_screen_asks_the_user_to_type_a_database_id():
    """Stage 3. 'Assignment id to move' and 'Hand over FROM teacher_id' were
    real TextField labels; ids are canonical and must be picked, never
    typed (CLAUDE.md law 4.4)."""
    offenders: list[str] = []
    for path in _UI_FILES:
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "TextField"):
                continue
            for keyword in node.keywords:
                if keyword.arg != "label" or not isinstance(keyword.value, ast.Constant):
                    continue
                label = str(keyword.value.value).lower()
                if "_id" in label or label.endswith(" id"):
                    offenders.append(f"{path.name}: {keyword.value.value!r}")
    assert not offenders, f"Raw-id text inputs found: {offenders}"


# ---------------------------------------------------------------------------
# 3. End-to-end — the assertion that would have failed on day one
# ---------------------------------------------------------------------------


def _fill_every_slot_using_ui_operations(db: sqlite3.Connection) -> None:
    """Fill a whole timetable from empty using ONLY the two placement verbs
    the UI actually exposes on a cell — place_assignment for a regular slot
    and fill_tukra for an extra. Teacher n takes class-section n throughout,
    so no teacher is ever double-booked."""
    sections = db.execute(
        "SELECT id, capacity, extras FROM class_sections ORDER BY id"
    ).fetchall()
    teacher_ids = [
        tid
        for (tid,) in db.execute(
            "SELECT id FROM teachers WHERE id != 0 ORDER BY id"
        ).fetchall()
    ]
    subject_id = db.execute("SELECT id FROM subjects ORDER BY id").fetchone()[0]
    days = range(1, 6)

    for index, (cs_id, capacity, extras) in enumerate(sections):
        teacher_id = teacher_ids[index % len(teacher_ids)]
        for day in days:
            for period in range(1, capacity + extras + 1):
                if period <= capacity:
                    place_assignment(db, cs_id, day, period, teacher_id, subject_id)
                else:
                    # The path that did not exist in the UI before Stage 2.
                    fill_tukra(
                        db, cs_id, day, period, teacher_id, label="Writing Skill"
                    )


def test_ui_reachable_operations_can_fill_every_slot(db):
    """Empty database → complete timetable, using only what a user can click.

    Before Stage 2 this was impossible at any effort: auto_place_weekly (the
    single bulk path) writes slot_type='regular' only and stops at capacity,
    and nothing in the UI called fill_tukra — so the extras could never be
    filled and the app's ceiling was 570 of 630.
    """
    assert db.execute("SELECT COUNT(*) FROM assignments").fetchone()[0] == 0

    _fill_every_slot_using_ui_operations(db)

    expected_total = db.execute(
        "SELECT SUM(capacity + extras) * 5 FROM class_sections"
    ).fetchone()[0]
    actual_total = db.execute("SELECT COUNT(*) FROM assignments").fetchone()[0]
    assert actual_total == expected_total

    assert check_conservation(db) == []


def test_extras_are_actually_reachable_not_just_counted(db):
    """The 60 extras specifically — the slots the old UI could never touch."""
    _fill_every_slot_using_ui_operations(db)

    expected_tukra = db.execute(
        "SELECT SUM(extras) * 5 FROM class_sections"
    ).fetchone()[0]
    actual_tukra = db.execute(
        "SELECT COUNT(*) FROM assignments WHERE slot_type = 'tukra'"
    ).fetchone()[0]
    assert actual_tukra == expected_tukra > 0


# ---------------------------------------------------------------------------
# 4. The shell actually builds, and a write refreshes it
# ---------------------------------------------------------------------------


class FakePage:
    """Minimal stand-in for ft.Page: records what the app does to it. The
    screens only ever touch these members, so this is enough to build the
    whole shell headlessly."""

    class _Window:
        """app.py maximises the window at startup so the lists are bounded by
        the real screen; the fake just records it."""

        maximized = False
        width = None
        height = None

    def __init__(self) -> None:
        self.window = FakePage._Window()
        self.controls: list = []
        self.dialogs: list = []
        # Controls only. A Service put here renders as Flet's orange
        # "Unknown Control" placeholder — see the overlay test below.
        self.overlay: list = []
        self.update_count = 0
        self.title = None
        self.appbar = None

    def add(self, *controls) -> None:
        self.controls.extend(controls)

    def update(self) -> None:
        self.update_count += 1

    def show_dialog(self, dialog) -> None:
        self.dialogs.append(dialog)

    def pop_dialog(self) -> None:
        if self.dialogs:
            self.dialogs.pop()


@pytest.fixture
def app_db_path(tmp_path):
    return str(tmp_path / "timetable.db")


def test_app_shell_builds_every_screen(app_db_path):
    """Every tab is constructed at startup. If any screen raises — a bad
    Flet API, a missing import, a renamed operation — this fails, where
    previously it would only have surfaced when the user clicked that tab."""
    from timetable.app import main

    page = FakePage()
    main(page, db_path=app_db_path)

    assert page.title == "School Timetable Manager"
    assert page.controls, "the shell added no controls to the page"
    assert page.appbar is not None


def test_open_slots_screen_lists_and_reassigns_a_departed_teachers_periods(db):
    """The real scenario: deleting a teacher orphans their whole load, and the
    user needs one screen listing those periods where each can be given to
    somebody. Removing the PTI stranded 19 periods this way."""
    from timetable.operations import remove_teacher
    from timetable.ui.open_slots import build_open_slots_screen

    # Give one teacher a few periods, then delete them.
    victim = db.execute("SELECT id FROM teachers WHERE id != 0 LIMIT 1").fetchone()[0]
    section = db.execute("SELECT id FROM class_sections LIMIT 1").fetchone()[0]
    subject = db.execute("SELECT id FROM subjects LIMIT 1").fetchone()[0]
    for day in (1, 2, 3):
        place_assignment(db, section, day, 1, victim, subject)
    remove_teacher(db, victim, keep_record=True)

    orphaned = db.execute(
        "SELECT COUNT(*) FROM assignments WHERE teacher_id = 0"
    ).fetchone()[0]
    assert orphaned == 3, "removing a teacher must orphan their periods, not delete"

    page = FakePage()
    bus = RefreshBus()
    screen = build_open_slots_screen(page, db, bus)

    heading = next(
        c
        for c in _walk_controls(screen)
        if type(c).__name__ == "Text" and "need a teacher" in (c.value or "")
    )
    assert "3" in heading.value

    # Every orphan must be individually assignable: each row carries its own
    # teacher picker and Assign button.
    buttons = [
        c
        for c in _walk_controls(screen)
        if type(c).__name__ == "TextButton" and c.content == "Assign"
    ]
    assert len(buttons) >= orphaned, (
        f"{orphaned} open slots but only {len(buttons)} Assign actions"
    )

    # Assigning through the screen clears the orphan.
    replacement = db.execute(
        "SELECT id FROM teachers WHERE id != 0 AND id != ? LIMIT 1", (victim,)
    ).fetchone()[0]
    dropdown = next(
        c for c in _walk_controls(screen) if type(c).__name__ == "Dropdown"
        and (c.label or "").startswith("Give ALL")
    )
    dropdown.value = str(replacement)
    give_all = next(
        c
        for c in _walk_controls(screen)
        if type(c).__name__ == "ElevatedButton" and c.content == "Give all"
    )
    give_all.on_click(None)

    assert db.execute(
        "SELECT COUNT(*) FROM assignments WHERE teacher_id = 0"
    ).fetchone()[0] == 0
    assert db.execute(
        "SELECT COUNT(*) FROM assignments WHERE teacher_id = ?", (replacement,)
    ).fetchone()[0] >= orphaned


def test_status_bar_never_claims_complete_while_work_is_outstanding(db):
    """It read '630/630 assigned · 19 open', which is a contradiction to any
    reader. It wasn't wrong — an orphaned row still occupies its cell, so it is
    'assigned', while its teacher is gone so it is 'open' — but a status line
    that needs explaining is broken. Each number must now name what it counts.
    """
    from timetable.app import build_status_bar
    from timetable.views import compute_status_summary

    # Orphan a slot the way a departing teacher does (CLAUDE.md §7).
    row = db.execute("SELECT id FROM assignments LIMIT 1").fetchone()
    if row is None:
        place_assignment(
            db,
            db.execute("SELECT id FROM class_sections LIMIT 1").fetchone()[0],
            1,
            1,
            db.execute("SELECT id FROM teachers WHERE id != 0 LIMIT 1").fetchone()[0],
            db.execute("SELECT id FROM subjects LIMIT 1").fetchone()[0],
        )
        row = db.execute("SELECT id FROM assignments LIMIT 1").fetchone()
    db.execute("UPDATE assignments SET teacher_id = 0 WHERE id = ?", (row[0],))
    db.commit()

    bus = RefreshBus()
    status = build_status_bar(db, bus)
    summary = compute_status_summary(db)

    assert summary.unstaffed_count >= 1
    assert "needs a teacher" in status.value or "need a teacher" in status.value, (
        f"orphaned slots are not described: {status.value!r}"
    )
    # The substance of the objection: the headline must not count a period
    # nobody teaches. It has to drop below the total, not merely be annotated.
    assert status.value.startswith(
        f"{summary.total_expected - summary.unstaffed_count - summary.empty_count}/"
        f"{summary.total_expected}"
    ), f"headline still counts unstaffed periods as done: {status.value!r}"
    # The word 'open' alone was the ambiguity; it must not reappear bare.
    assert " open" not in status.value, f"ambiguous wording is back: {status.value!r}"
    # Never green while anything is outstanding.
    assert status.color != __import__("flet").Colors.GREEN


def test_status_bar_reflects_writes_without_a_restart(db):
    """Stage 1's whole point. The status bar used to be a plain ft.Text built
    once in main(), so it kept showing the startup count forever."""
    from timetable.app import build_status_bar

    bus = RefreshBus()
    status = build_status_bar(db, bus)
    before = status.value

    place_assignment(
        db,
        db.execute("SELECT id FROM class_sections ORDER BY id").fetchone()[0],
        1,
        1,
        db.execute("SELECT id FROM teachers WHERE id != 0 ORDER BY id").fetchone()[0],
        db.execute("SELECT id FROM subjects ORDER BY id").fetchone()[0],
    )
    bus.notify()

    assert status.value != before, (
        "status bar did not change after a write — it is not subscribed to "
        "the refresh bus"
    )


def _walk_controls(node, seen=None):
    """Yield every control reachable from a screen, depth-first."""
    if seen is None:
        seen = set()
    if id(node) in seen:
        return
    seen.add(id(node))
    yield node
    for attr in ("controls", "actions"):
        for child in getattr(node, attr, None) or []:
            yield from _walk_controls(child, seen)
    content = getattr(node, "content", None)
    if content is not None and not isinstance(content, str):
        yield from _walk_controls(content, seen)


def _grid_screen(db):
    from timetable.ui.grid import build_grid_with_toggle

    return build_grid_with_toggle(FakePage(), db, RefreshBus())


def _row_lists(screen):
    """The ListView holding one control per teacher / class-section."""
    import flet as ft

    return [
        c
        for c in _walk_controls(screen)
        if isinstance(c, ft.ListView) and not c.horizontal
    ]


def test_grid_can_scroll_vertically(db):
    """The reported bug: the Grid tab showed only ~8 rows top-to-bottom with no
    way to scroll to the rest.

    A scrollable Column can only scroll when its height is BOUNDED; given an
    unbounded height it just grows to fit its content and everything past the
    window edge is clipped with no scrollbar. `expand=True` is what bounds it
    to the space left under the toggle — and it was missing.
    """
    import flet as ft

    screen = _grid_screen(db)
    vertical = [
        c
        for c in _walk_controls(screen)
        if (isinstance(c, ft.ListView) and not c.horizontal)
        or (isinstance(c, ft.Column) and getattr(c, "scroll", None) is not None)
    ]  # ListView is the scroller; Column(scroll=...) accepted for other screens
    assert vertical, "the Grid has no vertical scroller at all"
    assert any(c.expand for c in vertical), (
        "the Grid's vertical scroller has no expand=True, so its height is "
        "unbounded and it cannot scroll — rows past the window edge are clipped"
    )


def test_grid_row_fits_the_screen_width(db):
    """Class-view cells reach 62 characters. Rather than add a second,
    horizontal scroller — nesting two scrollers is what stopped the vertical
    one working — the columns are fixed-width and cell text wraps, so the row
    fits the window and only ONE axis ever scrolls."""
    screen = _grid_screen(db)
    # No horizontal scrolling by design: columns are fixed-width and cell text
    # wraps, so the table fits the window. Nesting a second scroller was what
    # stopped the vertical one from working at all.
    widths = _widths_of_first_row(screen)
    assert widths, "grid rows have no fixed column widths"
    assert sum(widths) <= 1280, (
        f"the row is {sum(widths)}px wide and will not fit a 1280px screen"
    )


def _widths_of_first_row(screen):
    import flet as ft

    lists = _row_lists(screen)
    if not lists or not lists[0].controls:
        return []
    first = lists[0].controls[0]
    row = first.content
    return [c.width for c in row.controls if isinstance(c, ft.Container)]


def test_grid_builds_a_row_for_every_teacher_and_class(db):
    """Pins that the rows were always built and the defect was layout only — so
    a future regression is identifiable as layout vs. missing data."""
    from timetable.views import generate_class_view, generate_teacher_view

    screen = _grid_screen(db)
    lists = _row_lists(screen)
    assert len(lists) == 1, f"expected one row list, found {len(lists)}"
    assert len(lists[0].controls) == len(generate_teacher_view(db))

    # Toggling to class-wise must rebuild with one row per class-section.
    toggle = next(
        c
        for c in _walk_controls(screen)
        if type(c).__name__ == "SegmentedButton"
    )

    class _Evt:
        control = toggle

    toggle.selected = ["class"]
    toggle.on_change(_Evt())
    assert len(_row_lists(screen)[0].controls) == len(generate_class_view(db))


def _capture_tab_bodies(app_db_path):
    """Build the whole shell and hand back the eight tab bodies."""
    import timetable.app as app_module

    captured: dict = {}
    original = app_module.ft.TabBarView

    class RecordingTabBarView(original):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            captured["bodies"] = list(kwargs.get("controls") or [])

    app_module.ft.TabBarView = RecordingTabBarView
    try:
        app_module.main(FakePage(), db_path=app_db_path)
    finally:
        app_module.ft.TabBarView = original
    return captured.get("bodies") or []


def test_no_screen_wires_a_handler_to_a_nonexistent_event(app_db_path):
    """Guard for the class of bug, not the one instance.

    Flet controls are dataclasses, so assigning `dd.on_change = handler` to a
    control that has no `on_change` field silently creates an ordinary Python
    attribute that nothing ever calls. That is how every dropdown in this app
    ended up inert: ft.Dropdown's selection event is `on_select`, and seven
    handlers were attached to `on_change` instead — the Class Editor ignored
    its class picker, the elective editor never populated its room dropdowns,
    and the cell-edit clash preview never refreshed.

    Nothing complained, so this asserts it directly: every `on_*` attribute set
    on a control must be a real field of that control.
    """
    offenders: list[str] = []
    for body in _capture_tab_bodies(app_db_path):
        for control in _walk_controls(body):
            fields = getattr(type(control), "__dataclass_fields__", {})
            if not fields:
                continue
            for attr in vars(control):
                if not attr.startswith("on_"):
                    continue
                if attr not in fields and getattr(control, attr, None) is not None:
                    offenders.append(f"{type(control).__name__}.{attr}")
    assert not offenders, (
        "handlers attached to events these controls do not have, so Flet will "
        f"never call them: {sorted(set(offenders))}"
    )


def test_class_editor_follows_the_dropdown(db):
    """Picking a different class must redraw the timetable and restate that
    class's own regular/extra split — the whole point of the picker."""
    from timetable.ui.class_editor import build_class_editor

    page = FakePage()
    screen = build_class_editor(page, db, RefreshBus(), lambda *a: None)

    dropdown = next(
        c for c in _walk_controls(screen) if type(c).__name__ == "Dropdown"
    )
    summary = next(
        c
        for c in _walk_controls(screen)
        if type(c).__name__ == "Text" and "slots filled" in (c.value or "")
    )

    handler = getattr(dropdown, "on_select", None)
    assert handler is not None, (
        "the class dropdown has no on_select handler, so Flet never tells the "
        "screen the selection changed"
    )

    first_summary = summary.value

    # Pick a class with a DIFFERENT capacity/extras split from the first one.
    first_id = int(dropdown.value)
    first_capacity, first_extras = db.execute(
        "SELECT capacity, extras FROM class_sections WHERE id = ?", (first_id,)
    ).fetchone()
    other_id, other_name, other_capacity, other_extras = db.execute(
        "SELECT id, name, capacity, extras FROM class_sections "
        "WHERE capacity != ? OR extras != ? LIMIT 1",
        (first_capacity, first_extras),
    ).fetchone()

    dropdown.value = str(other_id)
    handler(None)

    assert summary.value != first_summary, "the summary did not follow the picker"
    assert other_name in summary.value, (
        f"the status line does not name the displayed class: {summary.value!r}"
    )
    assert f"{other_capacity} regular + {other_extras} extra" in summary.value, (
        f"wrong regular/extra split for {other_name}: {summary.value!r}"
    )


def test_every_tab_can_reach_all_of_its_content(app_db_path):
    """Guard for the class of bug, not just the Grid instance.

    A tab is reachable end-to-end if it either scrolls at the top level (where
    TabBarView bounds its height directly) or contains a scroller that is
    explicitly bounded with expand=True. A tab meeting neither renders as much
    as fits the window and silently clips the rest — 26 teachers built, 8
    visible, no scrollbar.
    """
    import flet as ft

    import timetable.app as app_module

    captured: dict = {}
    original = app_module.ft.TabBarView

    class RecordingTabBarView(original):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            captured["bodies"] = list(kwargs.get("controls") or [])

    app_module.ft.TabBarView = RecordingTabBarView
    try:
        app_module.main(FakePage(), db_path=app_db_path)
    finally:
        app_module.ft.TabBarView = original

    labels = [
        "Class Editor", "Grid", "Builder", "Elective Blocks",
        "Teachers", "Open Slots", "Validation", "Generate", "Import",
        "Export",
    ]
    bodies = captured.get("bodies") or []
    assert len(bodies) == len(labels), "tab list changed; update this test"

    unreachable = []
    for label, body in zip(labels, bodies):
        if getattr(body, "scroll", None) is not None:
            continue
        bounded_scroller = any(
            getattr(c, "expand", None)
            and (
                isinstance(c, ft.ListView)
                or getattr(c, "scroll", None) is not None
            )
            for c in _walk_controls(body)
            if isinstance(c, (ft.Column, ft.ListView))
        )
        if not bounded_scroller:
            unreachable.append(label)

    assert not unreachable, (
        f"these tabs clip their content with no way to scroll: {unreachable}"
    )


def test_grid_search_reaches_any_row_without_scrolling(db):
    """A direct route to a row that does not depend on scrolling behaving on a
    given screen size. Typing a class name narrows the list to it — which is
    how '10B is missing' stops being possible whatever the window height."""
    from timetable.views import generate_class_view

    screen = _grid_screen(db)
    search = next(
        c
        for c in _walk_controls(screen)
        if type(c).__name__ == "TextField" and "Find" in (c.label or "")
    )
    toggle = next(
        c for c in _walk_controls(screen) if type(c).__name__ == "SegmentedButton"
    )

    class _Evt:
        control = toggle

    toggle.selected = ["class"]
    toggle.on_change(_Evt())

    last_class = generate_class_view(db)[-1].name
    search.value = last_class
    search.on_change(None)

    remaining = _row_lists(screen)[0].controls
    assert remaining, f"searching for {last_class!r} returned nothing"
    assert len(remaining) < len(generate_class_view(db)), "search did not filter"


def test_no_service_is_added_to_page_overlay(app_db_path):
    """page.overlay renders controls. A Service placed there makes the client
    draw a full-height orange 'Unknown Control: FilePicker' band across the
    window — which is exactly what shipped when the Import tab appended its
    FilePicker to the overlay. In Flet 0.86 a Service registers itself simply
    by being constructed, so it belongs in no collection at all."""
    from flet.controls.services.service import Service

    from timetable.app import main

    page = FakePage()
    main(page, db_path=app_db_path)

    offenders = [c for c in page.overlay if isinstance(c, Service)]
    assert not offenders, (
        f"{[type(c).__name__ for c in offenders]} placed in page.overlay; "
        "services must not be added to the control tree"
    )


def test_browse_handlers_are_awaited(app_db_path):
    """FilePicker.pick_files is async and returns the chosen files. A sync
    handler would build a coroutine nobody runs, so no dialog would open and
    Python would warn 'coroutine was never awaited'."""
    import inspect
    import sqlite3

    from timetable.ui.import_screen import build_import_screen
    from timetable.ui.refresh import RefreshBus

    page = FakePage()
    db = sqlite3.connect(":memory:")
    try:
        from timetable.db import TEST_SEED_PATH, init_db, load_seed

        db.close()
        db = init_db(":memory:")
        load_seed(db, seed_file=TEST_SEED_PATH)
        screen = build_import_screen(page, db, RefreshBus())

        browse = [
            c
            for c in _walk_controls(screen)
            if getattr(c, "content", None) == "Browse…"
        ]
        assert browse, "no Browse buttons found on the Import screen"
        for button in browse:
            assert inspect.iscoroutinefunction(button.on_click), (
                "Browse handler must be async so pick_files() is awaited"
            )
    finally:
        db.close()


def test_diagnose_reports_every_runtime_dependency(app_db_path):
    """A packaged .exe has no console, so `--diagnose` is the only way to
    find out which native library a build silently failed to bundle. This
    was written after a build shipped that crashed on startup because
    _sqlite3's DLL was missing."""
    from timetable.app import diagnose

    report = diagnose(app_db_path)

    for expected in ("sqlite3", "ortools", "pandas", "flet", "frozen"):
        assert expected in report, f"{expected} missing from the diagnostic report"
    # Running from source, every dependency in requirements.txt is installed.
    assert "FAILED" not in report, report


def test_every_screen_subscribes_to_the_refresh_bus(app_db_path):
    """A screen that never subscribes is a screen that shows stale data."""
    from timetable.app import main

    page = FakePage()
    # main() builds six screens plus the status bar plus page.update.
    import timetable.app as app_module

    created: list[RefreshBus] = []
    original_bus_cls = app_module.RefreshBus

    class RecordingBus(original_bus_cls):
        def __init__(self) -> None:
            super().__init__()
            created.append(self)

    app_module.RefreshBus = RecordingBus
    try:
        main(page, db_path=app_db_path)
    finally:
        app_module.RefreshBus = original_bus_cls

    assert created, "main() built no RefreshBus"
    # status bar + class editor + grid + builder + elective + teachers +
    # validation + page.update
    assert created[0].subscriber_count >= 8, (
        f"only {created[0].subscriber_count} subscribers registered — a "
        "screen is not wired to refresh"
    )


# ---------------------------------------------------------------------------
# 7. FEAT-090 — the chain-of-clashes flow is reachable and honest
# ---------------------------------------------------------------------------


def test_moving_a_regular_period_offers_plans_not_a_single_day(db):
    """The Class Editor's Move on a regular cell must reach the WEEKLY
    resolver. Routing it to the per-day cascade is what silently fragmented
    a subject across two periods."""
    from tests.test_resolver import put_column
    from timetable.ui import chain_move

    for period, teacher in enumerate([1, 2, 3, 4, 5, 6, 7], start=1):
        put_column(db, 9, period, teacher, 3)
    db.commit()
    assignment_id = db.execute(
        "SELECT id FROM assignments WHERE class_section_id = 9 AND period = 1 "
        "ORDER BY day LIMIT 1"
    ).fetchone()[0]

    seen = {}
    original = chain_move.open_weekly_move_flow
    chain_move.open_weekly_move_flow = lambda *a, **k: seen.setdefault("weekly", a)
    try:
        chain_move.open_move_flow(FakePage(), db, RefreshBus(), assignment_id, 9, 1, 1)
    finally:
        chain_move.open_weekly_move_flow = original

    assert "weekly" in seen, "a regular period was sent to the per-day cascade"


def test_moving_an_extra_period_offers_only_free_teachers(db):
    """The tukra half: an extra period goes to whoever is free that day and
    period, which is the fact the picker never showed."""
    from tests.test_resolver import put_column
    from timetable.operations import teachers_free_at
    from timetable.ui.chain_move import open_extra_period_flow

    put_column(db, 9, 1, 4, 3)  # teacher 4 is busy at every period 1
    db.execute(
        "INSERT INTO assignments (teacher_id, class_section_id, day, period, "
        "slot_type, custom_subject, custom_short, group_type) "
        "VALUES (5, 11, 1, 7, 'tukra', 'Writing Skill', 'W.Skill', 'single')"
    )
    db.commit()
    tukra_id = db.execute(
        "SELECT id FROM assignments WHERE slot_type = 'tukra'"
    ).fetchone()[0]

    page = FakePage()
    open_extra_period_flow(page, db, RefreshBus(), tukra_id, 11, 1, 1)

    dropdowns = [
        c for c in _walk_controls(page.dialogs[-1]) if type(c).__name__ == "Dropdown"
    ]
    assert dropdowns, "no teacher picker on the extra-period dialog"
    offered = {int(option.key) for option in dropdowns[0].options}
    assert offered == set(teachers_free_at(db, 1, 1))
    assert 4 not in offered, "a teacher already teaching then was offered"


def test_the_plan_walkthrough_writes_nothing_until_the_last_step(db):
    """Approving part of a plan and closing the dialog must leave the
    timetable exactly as it was."""
    from tests.test_resolver import put_column
    from timetable.resolver import find_resolution_plans
    from timetable.ui.chain_move import build_plan_walkthrough_dialog

    for period, teacher in enumerate([1, 2, 3, 4, 5, 6, 7], start=1):
        put_column(db, 9, period, teacher, 3)
    db.commit()
    before = db.execute(
        "SELECT id, period FROM assignments ORDER BY id"
    ).fetchall()

    plan = find_resolution_plans(db, 9, 2, 3)[0]
    page = FakePage()
    dialog = build_plan_walkthrough_dialog(page, db, RefreshBus(), plan)
    buttons = {
        str(getattr(c, "content", "")): c
        for c in dialog.actions
    }
    cancel = buttons["Cancel"]
    cancel.on_click(None)

    assert db.execute("SELECT id, period FROM assignments ORDER BY id").fetchall() == before


def test_undo_is_reachable_from_the_app_bar(app_db_path):
    """An undo nobody can find is not an undo."""
    from timetable.app import main

    page = FakePage()
    main(page, db_path=app_db_path)

    labels = [
        str(getattr(c, "content", "")) for c in (page.appbar.actions or [])
    ]
    assert any("Undo" in label for label in labels), labels
