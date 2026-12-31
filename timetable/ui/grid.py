"""Grid + teacher/class toggle (docs/specs/FEAT-050.md §2.2).

Read-only rendering of generate_teacher_view(db)/generate_class_view(db)
(FEAT-020, unmodified). Filled cells are clickable and resolve to FEAT-052's
cell-edit dialog (a cell may be compress_days output spanning multiple days,
so the click handlers in cell_edit.py resolve the actual day first).

Deliberately NOT an ft.DataTable. A DataTable renders its rows as one
indivisible widget, and placing that inside a scroller here would not scroll
at all — with 26 teachers built, only the first ~8 were reachable and neither
the mouse wheel nor Page Down moved it. The rows are therefore the ListView's
own children, which is the arrangement Flutter's scrolling is built around
and the same one class_editor.py already uses successfully.

Columns are fixed-width and cell text wraps, so the whole table fits the
window width and no horizontal scrolling is needed — one axis of scrolling,
owned by one control, is what makes this reliable. The header sits outside
the ListView so it stays visible while the rows scroll.
"""

from __future__ import annotations

import sqlite3
from typing import Literal

import flet as ft

from timetable.ui.blink import BlinkController
from timetable.ui.cell_edit import (
    open_cell_edit_from_class_cell,
    open_cell_edit_from_teacher_cell,
)
from timetable.ui.grid_dnd import (
    attach_drag_source,
    attach_drop_target,
    dragged_from,
    open_drop_flow,
)
from timetable.ui.refresh import RefreshBus
from timetable.views import PERIODS, generate_class_view, generate_teacher_view

GridMode = Literal["teacher", "class"]

# Widths chosen so both layouts total under ~1230px and fit a 1280-wide
# screen without sideways scrolling:
#   teacher: 36 + 150 + 7x132 + 56 = 1166
#   class:   36 +  70 + 7x160      = 1226
_W_INDEX = 36
_W_TEACHER_NAME = 150
_W_TEACHER_PERIOD = 132
_W_TOTAL = 56
_W_CLASS_NAME = 70
_W_CLASS_PERIOD = 160

# The plan panel (FEAT-094). The grid is a fixed 1166px, so a 420px panel needs
# ~1600px of window before it can sit beside it; below that it goes underneath.
_PANEL_WIDTH = 420
_PANEL_HEIGHT = 280
_SIDE_PANEL_MIN_WIDTH = 1600

_CELL_SIZE = 11
_ROW_PADDING = 6
_MAX_LINES = 3


def _cell(
    text: str, width: int, *, on_click=None, bold: bool = False
) -> ft.Control:
    """One grid cell. Long compress_days output wraps rather than forcing the
    table wider than the screen."""
    label = ft.Text(
        text,
        size=_CELL_SIZE,
        weight=ft.FontWeight.BOLD if bold else None,
        max_lines=_MAX_LINES,
        overflow=ft.TextOverflow.ELLIPSIS,
        tooltip=text if text else None,
    )
    return ft.Container(
        content=label,
        width=width,
        padding=ft.Padding.symmetric(horizontal=6, vertical=_ROW_PADDING),
        on_click=on_click,
        ink=on_click is not None,
    )


class PlanHost:
    """Where the Grid tab puts a plan so it sits BESIDE the timetable.

    An ft.AlertDialog is an overlay — drawn above the page, always — so a
    dialog can never let the grid and the plan be seen at once, whatever it is
    anchored to (FEAT-094 §1). Both panels are built up front and exactly one
    is ever visible, so showing a plan is a `visible` flag rather than a
    re-parenting: a running blink keeps its grip on the cells throughout.
    """

    def __init__(self, page, side: ft.Container, bottom: ft.Container) -> None:
        self.page = page
        self.side = side
        self.bottom = bottom

    def _fits_beside(self) -> bool:
        width = getattr(self.page, "width", None)
        if width is None:
            width = getattr(getattr(self.page, "window", None), "width", None)
        # An unknown width docks beside: that is the stated preference, and a
        # maximised window on any modern screen has the room.
        return width is None or width >= _SIDE_PANEL_MIN_WIDTH

    def show(self, controls: list) -> None:
        target = self.side if self._fits_beside() else self.bottom
        other = self.bottom if target is self.side else self.side
        other.visible = False
        other.content = None
        target.content = ft.Column(
            tight=True, scroll=ft.ScrollMode.AUTO, controls=controls
        )
        target.visible = True
        self._update()

    def hide(self) -> None:
        for panel in (self.side, self.bottom):
            panel.visible = False
            panel.content = None
        self._update()

    def _update(self) -> None:
        try:
            self.page.update()
        except Exception:  # pragma: no cover - depends on Flet's page state
            pass


def _drop_handler(on_drop, dst_teacher: int, dst_period: int):
    """The handler for one empty teacher-grid cell.

    Built here rather than inline in the row loop because a closure defined in
    that loop is also *defined* in class mode, where a row has no teacher_id at
    all — the shape of the row, not the mode, decided whether it blew up.
    """

    def handler(e) -> None:
        origin = dragged_from(e)
        if origin is not None:
            on_drop(origin[0], origin[1], dst_teacher, dst_period)

    return handler


def _widths(mode: GridMode) -> list[int]:
    if mode == "teacher":
        return (
            [_W_INDEX, _W_TEACHER_NAME]
            + [_W_TEACHER_PERIOD] * len(list(PERIODS))
            + [_W_TOTAL]
        )
    return [_W_INDEX, _W_CLASS_NAME] + [_W_CLASS_PERIOD] * len(list(PERIODS))


def build_grid_header(mode: GridMode) -> ft.Control:
    """The column headings, kept OUTSIDE the scrolling list so they stay put."""
    labels = (
        ["S.#", "Name"] + [f"P{p}" for p in PERIODS] + ["Total"]
        if mode == "teacher"
        else ["S.#", "Class"] + [f"P{p}" for p in PERIODS]
    )
    return ft.Container(
        content=ft.Row(
            spacing=0,
            controls=[
                _cell(text, width, bold=True)
                for text, width in zip(labels, _widths(mode))
            ],
        ),
        border=ft.Border.only(bottom=ft.BorderSide(2, ft.Colors.OUTLINE)),
    )


def build_grid_rows(
    page: ft.Page,
    db: sqlite3.Connection,
    mode: GridMode,
    bus: RefreshBus | None = None,
    search: str | None = None,
    registry: dict | None = None,
    row_keys: dict | None = None,
    on_drop=None,
) -> list[ft.Control]:
    """One control per teacher / class-section — the ListView's children.

    `search` filters by teacher or class name. With 26 teachers and 18
    classes the list is longer than most windows, and typing "10B" is a
    direct way to reach a row that does not depend on scrolling working
    perfectly on a given screen size.

    `registry` and `row_keys` make the grid addressable for FEAT-092's blink:
    (teacher_id, period) -> the Container to colour, and teacher_id -> the
    ScrollKey of its row. Both are **cleared and refilled in place** rather
    than replaced, because the blink controller holds them by reference and a
    rebuild mid-sequence would otherwise leave it colouring detached controls.
    A row filtered out by `search` is simply absent, which is what the blink's
    "not visible in this view" branch reads.

    `on_drop(src_teacher_id, src_period, dst_teacher_id, dst_period)` turns
    teacher-mode cells into drag sources (filled) and drop targets (empty).
    The grid only *reports* the gesture; what a drop means is `grid_dnd`'s
    decision, not a widget's.
    """
    widths = _widths(mode)
    controls: list[ft.Control] = []
    if registry is not None:
        registry.clear()
    if row_keys is not None:
        row_keys.clear()

    if mode == "teacher":
        rows = generate_teacher_view(db)
    else:
        rows = generate_class_view(db)

    if search:
        needle = search.strip().lower()
        rows = [
            r
            for r in rows
            if needle in (r.full_name if mode == "teacher" else r.name).lower()
        ]

    for index, row in enumerate(rows, start=1):
        cells: list[ft.Control] = [_cell(str(index), widths[0])]
        if mode == "teacher":
            cells.append(_cell(row.full_name, widths[1]))
        else:
            cells.append(_cell(row.name, widths[1]))

        for offset, period in enumerate(PERIODS):
            text = row.cells[period]

            def make_on_click(p=period, r=row):
                def on_click(e) -> None:
                    if mode == "teacher":
                        open_cell_edit_from_teacher_cell(
                            page, db, r.teacher_id, p, bus=bus
                        )
                    else:
                        open_cell_edit_from_class_cell(
                            page, db, r.class_section_id, p, bus=bus
                        )

                return on_click

            cell = _cell(
                text,
                widths[2 + offset],
                on_click=make_on_click() if text else None,
            )
            if mode == "teacher" and registry is not None:
                registry[(row.teacher_id, period)] = cell

            control = cell
            if mode == "teacher" and on_drop is not None:
                # Filled cells drag; EMPTY cells receive. An occupied cell is
                # deliberately not a target — that drop asks "swap these two?",
                # a different question this feature does not answer, so the
                # drag simply springs back.
                control = (
                    attach_drag_source(cell, row.teacher_id, period)
                    if text
                    else attach_drop_target(
                        cell, _drop_handler(on_drop, row.teacher_id, period)
                    )
                )
            cells.append(control)

        if mode == "teacher":
            cells.append(_cell(str(row.weekly_total), widths[-1]))

        row_container = ft.Container(
            content=ft.Row(spacing=0, controls=cells),
            border=ft.Border.only(bottom=ft.BorderSide(1, ft.Colors.OUTLINE_VARIANT)),
        )
        if mode == "teacher" and row_keys is not None:
            # A ScrollKey is the only handle ListView.scroll_to accepts, so a
            # row the blink may need to reach has to carry one.
            scroll_key = ft.ScrollKey(f"teacher-{row.teacher_id}")
            row_container.key = scroll_key
            row_keys[row.teacher_id] = scroll_key
        controls.append(row_container)
    return controls


def build_grid_with_toggle(
    page: ft.Page, db: sqlite3.Connection, bus: RefreshBus
) -> ft.Control:
    """docs/specs/FEAT-050.md §2.2. Two-state toggle re-invokes the row
    builder and replaces the list contents -- no cached, UI-owned copy of the
    grid data between toggles.
    """
    # expand=True bounds the list's height to the space left under the toggle
    # and header; a scroller with an unbounded height believes everything fits
    # and refuses to scroll, which is what stranded the last classes.
    rows_view = ft.ListView(expand=True, padding=ft.Padding.only(bottom=16))
    header_area = ft.Column(spacing=0)
    current_mode: dict[str, GridMode] = {"mode": "teacher"}
    count_text = ft.Text(size=11)

    # Held for the lifetime of the screen and refilled in place on every
    # rebuild, so one BlinkController can outlive any number of refreshes.
    registry: dict = {}
    row_keys: dict = {}
    controller = BlinkController(page, registry, rows_view, row_keys)

    side_panel = ft.Container(
        width=_PANEL_WIDTH,
        visible=False,
        padding=8,
        border=ft.Border.only(left=ft.BorderSide(1, ft.Colors.OUTLINE_VARIANT)),
    )
    bottom_panel = ft.Container(
        height=_PANEL_HEIGHT,
        visible=False,
        padding=8,
        border=ft.Border.only(top=ft.BorderSide(1, ft.Colors.OUTLINE_VARIANT)),
    )
    host = PlanHost(page, side_panel, bottom_panel)

    def handle_drop(
        src_teacher_id: int, src_period: int, dst_teacher_id: int, dst_period: int
    ) -> None:
        open_drop_flow(
            page,
            db,
            bus,
            controller,
            src_teacher_id=src_teacher_id,
            src_period=src_period,
            dst_teacher_id=dst_teacher_id,
            dst_period=dst_period,
            host=host,
            reveal=reveal,
        )

    search_field = ft.TextField(
        label="Find a teacher or class (e.g. 10B)",
        dense=True,
        width=280,
    )

    def rebuild_rows() -> None:
        """Redraw the header and rows only, leaving any open plan panel and any
        running blink alone. `reveal` needs exactly this: widening the search
        filter to bring a step's row back must not tear down the plan that
        asked for it."""
        mode = current_mode["mode"]
        header_area.controls = [build_grid_header(mode)]
        rows_view.controls = build_grid_rows(
            page,
            db,
            mode,
            bus=bus,
            search=search_field.value,
            registry=registry,
            row_keys=row_keys,
            on_drop=handle_drop,
        )
        total = len(
            generate_teacher_view(db) if mode == "teacher" else generate_class_view(db)
        )
        shown = len(rows_view.controls)
        count_text.value = (
            f"showing {shown} of {total}" if shown != total else f"{total} rows"
        )

    def rebuild() -> None:
        # Whatever the blink was painting is about to be detached from the
        # page; stopping first is what keeps it from colouring dead controls.
        # A plan describing the timetable as it WAS goes with it — a commit
        # fires bus.notify(), and a stale panel must not outlive its rows.
        controller.stop()
        host.hide()
        rebuild_rows()

    def reveal() -> None:
        """Bring a filtered-out row back so a clicked step has something to
        blink. Deliberately NOT `rebuild()`: that would hide the very panel the
        user just clicked in."""
        if search_field.value:
            search_field.value = ""
            rebuild_rows()
            page.update()

    def on_search(e) -> None:
        rebuild()
        page.update()

    search_field.on_change = on_search

    bus.subscribe(rebuild)
    rebuild()

    def on_change(e) -> None:
        current_mode["mode"] = (
            "teacher" if list(e.control.selected) == ["teacher"] else "class"
        )
        rebuild()
        page.update()

    toggle = ft.SegmentedButton(
        selected=["teacher"],
        allow_multiple_selection=False,
        segments=[
            ft.Segment(value="teacher", label="Teacher-wise"),
            ft.Segment(value="class", label="Class-wise"),
        ],
        on_change=on_change,
    )
    grid_area = ft.Column(
        controls=[
            ft.Row(
                controls=[toggle, search_field, count_text],
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
            header_area,
            rows_view,
        ],
        expand=True,
        spacing=4,
    )
    screen = ft.Column(
        expand=True,
        controls=[
            ft.Row(
                expand=True,
                controls=[grid_area, side_panel],
                # STRETCH, not the default CENTER: a Row centres its children
                # vertically, which would let grid_area size to its content and
                # leave rows_view's height unbounded — and a scroller that
                # believes everything fits refuses to scroll (CLAUDE.md §8).
                # That is the bug that once left only the first eight teachers
                # reachable.
                vertical_alignment=ft.CrossAxisAlignment.STRETCH,
            ),
            bottom_panel,
        ],
    )
    # How grid_dnd reaches the panel without the grid having to know what a
    # plan is.
    screen.data = host
    return screen
