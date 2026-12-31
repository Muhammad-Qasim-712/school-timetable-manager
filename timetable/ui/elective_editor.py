"""Elective block editor (docs/specs/FEAT-054.md §2.1).

Grade → shared day/period → Computer teacher + room, Biology teacher + room
→ Create. Existing blocks are listed with Edit and Move actions.

Req 1 calls this out as the feature that should be "prominent in the
project": in 9th and 10th, Computer and Biology occupy the SAME period —
Computer students gather in one section's room, Biology students in the
other — so moving the period means moving both teachers and both sections
together, as one unit.

Audit fixes: day/period were TextFields despite this module's own docstring
claiming canonical dropdowns; edit_elective_block was unreachable; and
build_move_block_dialog was defined here but called by nothing, so the whole
move-as-one-unit path — the point of the feature — was dead code.
"""

from __future__ import annotations

import sqlite3

import flet as ft

from timetable.operations import (
    create_elective_block,
    edit_elective_block,
    move_block,
    preview_move_block,
)
from timetable.ui.pickers import (
    DAY_NAMES,
    day_options,
    period_options,
    teacher_options,
)
from timetable.ui.refresh import RefreshBus


def _grade_options(db: sqlite3.Connection) -> list[ft.dropdown.Option]:
    rows = db.execute(
        "SELECT grade FROM class_sections GROUP BY grade HAVING COUNT(*) = 2 "
        "ORDER BY grade + 0"
    ).fetchall()
    return [ft.dropdown.Option(key=g, text=f"Grade {g}") for (g,) in rows]


def _room_options(db: sqlite3.Connection, grade: str) -> list[ft.dropdown.Option]:
    rows = db.execute(
        "SELECT id, name FROM class_sections WHERE grade = ? ORDER BY name", (grade,)
    ).fetchall()
    return [ft.dropdown.Option(key=str(cid), text=name) for cid, name in rows]


def build_move_block_dialog(
    page: ft.Page,
    db: sqlite3.Connection,
    block_id: int,
    bus: RefreshBus | None = None,
) -> ft.AlertDialog:
    """docs/specs/FEAT-054.md §2.4. Live preview via preview_move_block,
    Apply commits via move_block, Cancel just closes."""
    day_dd = ft.Dropdown(label="New day", options=day_options())
    period_dd = ft.Dropdown(label="New period", options=period_options())
    violations_text = ft.Text("")

    def on_change(e) -> None:
        if day_dd.value and period_dd.value:
            violations = preview_move_block(
                db, block_id, int(day_dd.value), int(period_dd.value)
            )
            violations_text.value = (
                "\n".join(v.detail for v in violations)
                or "No violations — safe to move."
            )
            page.update()

    # on_select: ft.Dropdown has no on_change, so the clash preview never
    # refreshed as the target day/period were chosen.
    day_dd.on_select = on_change
    period_dd.on_select = on_change

    dialog = ft.AlertDialog(title=ft.Text("Move elective block"))

    def on_apply(e) -> None:
        if not (day_dd.value and period_dd.value):
            violations_text.value = "Pick a day and a period."
            page.update()
            return
        try:
            move_block(db, block_id, int(day_dd.value), int(period_dd.value))
        except ValueError as exc:
            violations_text.value = f"Error: {exc}"
            page.update()
            return
        page.pop_dialog()
        if bus is not None:
            bus.notify()

    dialog.content = ft.Column(
        tight=True,
        controls=[
            ft.Text("Both teachers and both sections move together."),
            day_dd,
            period_dd,
            violations_text,
        ],
    )
    dialog.actions = [
        ft.TextButton(content="Cancel", on_click=lambda e: page.pop_dialog()),
        ft.ElevatedButton(content="Apply", on_click=on_apply),
    ]
    return dialog


def build_edit_block_dialog(
    page: ft.Page, db: sqlite3.Connection, block_id: int, bus: RefreshBus
) -> ft.AlertDialog:
    """docs/specs/FEAT-054.md §2.3. Swap either teacher or either room
    without moving the block's day/period."""
    grade, comp_teacher, bio_teacher, comp_room, bio_room = db.execute(
        "SELECT grade, computer_teacher_id, bio_teacher_id, computer_room_id, bio_room_id "
        "FROM elective_blocks WHERE id = ?",
        (block_id,),
    ).fetchone()
    rooms = _room_options(db, grade)
    comp_teacher_dd = ft.Dropdown(
        label="Computer teacher", options=teacher_options(db), value=str(comp_teacher)
    )
    bio_teacher_dd = ft.Dropdown(
        label="Biology teacher", options=teacher_options(db), value=str(bio_teacher)
    )
    comp_room_dd = ft.Dropdown(
        label="Computer room", options=rooms, value=str(comp_room)
    )
    bio_room_dd = ft.Dropdown(label="Biology room", options=rooms, value=str(bio_room))
    status_text = ft.Text("")
    dialog = ft.AlertDialog(title=ft.Text(f"Edit grade {grade} elective block"))

    def on_apply(e) -> None:
        try:
            edit_elective_block(
                db,
                block_id,
                computer_teacher_id=int(comp_teacher_dd.value),
                bio_teacher_id=int(bio_teacher_dd.value),
                computer_room_id=int(comp_room_dd.value),
                bio_room_id=int(bio_room_dd.value),
            )
        except ValueError as exc:
            status_text.value = f"Error: {exc}"
            page.update()
            return
        page.pop_dialog()
        bus.notify()

    dialog.content = ft.Column(
        tight=True,
        controls=[
            comp_teacher_dd,
            comp_room_dd,
            bio_teacher_dd,
            bio_room_dd,
            status_text,
        ],
    )
    dialog.actions = [
        ft.TextButton(content="Cancel", on_click=lambda e: page.pop_dialog()),
        ft.ElevatedButton(content="Save", on_click=on_apply),
    ]
    return dialog


def build_elective_editor(
    page: ft.Page, db: sqlite3.Connection, bus: RefreshBus
) -> ft.Control:
    """docs/specs/FEAT-054.md §2.1."""
    grade_dd = ft.Dropdown(label="Grade", options=_grade_options(db))
    day_dd = ft.Dropdown(label="Day", options=day_options())
    period_dd = ft.Dropdown(label="Period", options=period_options())
    comp_teacher_dd = ft.Dropdown(label="Computer teacher", options=teacher_options(db))
    comp_room_dd = ft.Dropdown(label="Computer room")
    bio_teacher_dd = ft.Dropdown(label="Biology teacher", options=teacher_options(db))
    bio_room_dd = ft.Dropdown(label="Biology room")
    status_text = ft.Text("")
    block_list = ft.Column()

    def on_grade_change(e) -> None:
        options = _room_options(db, grade_dd.value) if grade_dd.value else []
        comp_room_dd.options = options
        bio_room_dd.options = options
        comp_room_dd.value = None
        bio_room_dd.value = None
        page.update()

    # on_select: without this, choosing a grade never populated the two
    # room dropdowns, which made creating an elective block impossible.
    grade_dd.on_select = on_grade_change

    def on_create(e) -> None:
        required = (
            grade_dd.value,
            day_dd.value,
            period_dd.value,
            comp_teacher_dd.value,
            bio_teacher_dd.value,
            comp_room_dd.value,
            bio_room_dd.value,
        )
        if not all(required):
            status_text.value = "Fill every field first."
            page.update()
            return
        try:
            create_elective_block(
                db,
                grade=grade_dd.value,
                day=int(day_dd.value),
                period=int(period_dd.value),
                computer_teacher_id=int(comp_teacher_dd.value),
                bio_teacher_id=int(bio_teacher_dd.value),
                computer_room_id=int(comp_room_dd.value),
                bio_room_id=int(bio_room_dd.value),
            )
        except ValueError as exc:
            status_text.value = f"Error: {exc}"
            page.update()
            return
        status_text.value = "Elective block created."
        bus.notify()

    def rebuild_block_list() -> None:
        rows = db.execute(
            "SELECT b.id, b.grade, b.day, b.period, "
            "       ct.full_name, bt.full_name, cr.name, br.name "
            "FROM elective_blocks b "
            "JOIN teachers ct ON ct.id = b.computer_teacher_id "
            "JOIN teachers bt ON bt.id = b.bio_teacher_id "
            "LEFT JOIN class_sections cr ON cr.id = b.computer_room_id "
            "LEFT JOIN class_sections br ON br.id = b.bio_room_id "
            "ORDER BY b.grade + 0, b.day, b.period"
        ).fetchall()
        controls: list[ft.Control] = []
        for bid, grade, day, period, ct, bt, cr, br in rows:

            def make_edit(block_id: int):
                return lambda e: page.show_dialog(
                    build_edit_block_dialog(page, db, block_id, bus)
                )

            def make_move(block_id: int):
                return lambda e: page.show_dialog(
                    build_move_block_dialog(page, db, block_id, bus)
                )

            controls.append(
                ft.Row(
                    controls=[
                        ft.Text(
                            f"Grade {grade} · {DAY_NAMES.get(day, day)} Period {period}"
                            f" — Computer: {ct} ({cr}) · Biology: {bt} ({br})",
                            expand=True,
                        ),
                        ft.TextButton(content="Edit", on_click=make_edit(bid)),
                        ft.TextButton(content="Move", on_click=make_move(bid)),
                    ]
                )
            )
        block_list.controls = controls or [ft.Text("No elective blocks yet.")]

    def refresh_all() -> None:
        comp_teacher_dd.options = teacher_options(db)
        bio_teacher_dd.options = teacher_options(db)
        rebuild_block_list()

    bus.subscribe(refresh_all)
    refresh_all()

    return ft.Column(
        scroll=ft.ScrollMode.AUTO,
        controls=[
            ft.Text("Existing blocks", weight=ft.FontWeight.BOLD),
            block_list,
            ft.Divider(),
            ft.Text("Create a block", weight=ft.FontWeight.BOLD),
            ft.Text(
                "Computer and Biology share one period: Computer students "
                "move into one room, Biology students into the other.",
                size=11,
            ),
            ft.Row(controls=[grade_dd, day_dd, period_dd]),
            ft.Row(controls=[comp_teacher_dd, comp_room_dd]),
            ft.Row(controls=[bio_teacher_dd, bio_room_dd]),
            ft.ElevatedButton(content="Create", on_click=on_create),
            status_text,
        ],
    )
