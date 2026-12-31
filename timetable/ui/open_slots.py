"""Open Slots screen — every period that still needs a teacher, in one place.

When a teacher leaves, their periods are orphaned to the "Unassigned"
sentinel rather than deleted (CLAUDE.md §7): the period is still owed to the
timetable, so losing it silently would be worse than leaving it visibly
unstaffed. Deleting one teacher can therefore strand a whole workload at
once — removing the PTI left 19 periods with no teacher.

Until now the only way to reach them was Teachers → "Assign open slots",
which asks for a teacher FIRST and then lists what they could take. That is
backwards for the actual job: you have a pile of orphaned periods and need to
find someone for each. This screen is slot-first — every open slot listed,
each with its own teacher picker.

Three kinds of slot appear here, all from list_open_slots (FEAT-045):

    orphan       the period exists, its teacher left — just needs a teacher
    regular_gap  an empty regular period — needs a teacher AND a subject
    tukra_gap    an empty extra period — needs a teacher AND a subject
"""

from __future__ import annotations

import sqlite3

import flet as ft

from timetable.operations import (
    OpenSlot,
    assign_open_slot,
    list_open_slots,
    reassign_all,
)
from timetable.ui.pickers import DAY_NAMES, subject_picker, teacher_options
from timetable.ui.refresh import RefreshBus

SENTINEL_TEACHER_ID = 0

_SOURCE_LABEL = {
    "orphan": "teacher left",
    "regular_gap": "empty regular period",
    "tukra_gap": "empty extra period",
}


def describe_slot(slot: OpenSlot) -> str:
    text = (
        f"{slot.class_section_name} · {DAY_NAMES.get(slot.day, slot.day)} · "
        f"P{slot.period}"
    )
    if slot.subject_label:
        text += f" — {slot.subject_label}"
    return text


def build_open_slots_screen(
    page: ft.Page, db: sqlite3.Connection, bus: RefreshBus
) -> ft.Control:
    heading = ft.Text(weight=ft.FontWeight.BOLD)
    status_text = ft.Text("")
    rows_view = ft.ListView(expand=True, spacing=2, padding=ft.Padding.only(bottom=16))

    search_field = ft.TextField(
        label="Search (class, subject, day)", dense=True, width=260
    )

    # Bulk path for the common case: one teacher left, a replacement takes the
    # lot. reassign_all moves every row off a teacher in one transaction, and
    # the sentinel is a legitimate source here — that is precisely "everything
    # the departed teacher left behind".
    bulk_teacher_dd = ft.Dropdown(
        label="Give ALL unstaffed periods to", options=teacher_options(db), width=260
    )

    def on_bulk_assign(e) -> None:
        if not bulk_teacher_dd.value:
            status_text.value = "Pick a teacher first."
            page.update()
            return
        orphan_count = db.execute(
            "SELECT COUNT(*) FROM assignments WHERE teacher_id = ?",
            (SENTINEL_TEACHER_ID,),
        ).fetchone()[0]
        if not orphan_count:
            status_text.value = "No unstaffed periods to hand over."
            page.update()
            return
        reassign_all(db, SENTINEL_TEACHER_ID, int(bulk_teacher_dd.value))
        status_text.value = (
            f"Moved {orphan_count} period(s). Check Validation — one teacher "
            f"taking this many at once may now clash."
        )
        bus.notify()

    def build_row(slot: OpenSlot) -> ft.Control:
        teacher_dd = ft.Dropdown(label="Teacher", options=teacher_options(db), width=200)
        # Only an orphan already knows its subject; a gap has no row yet.
        subject_dd, subject_show_all = (
            (None, None)
            if slot.source == "orphan"
            else subject_picker(db, slot.class_section_id, page=page)
        )
        if subject_dd is not None:
            subject_dd.width = 170

        def on_assign(e) -> None:
            if not teacher_dd.value:
                status_text.value = "Pick a teacher for that slot."
                page.update()
                return
            subject_id = (
                int(subject_dd.value) if subject_dd and subject_dd.value else None
            )
            if subject_dd is not None and subject_id is None:
                status_text.value = "This slot is empty, so it needs a subject too."
                page.update()
                return
            try:
                assign_open_slot(
                    db, slot, teacher_id=int(teacher_dd.value), subject_id=subject_id
                )
            except ValueError as exc:
                status_text.value = f"Error: {exc}"
                page.update()
                return
            status_text.value = f"Assigned {describe_slot(slot)}."
            bus.notify()

        controls: list[ft.Control] = [
            ft.Text(describe_slot(slot), size=12, expand=True),
            ft.Text(_SOURCE_LABEL.get(slot.source, slot.source), size=11, width=140),
            teacher_dd,
        ]
        if subject_dd is not None:
            controls.append(subject_dd)
            controls.append(subject_show_all)
        controls.append(ft.TextButton(content="Assign", on_click=on_assign))
        return ft.Container(
            content=ft.Row(controls=controls, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            border=ft.Border.only(bottom=ft.BorderSide(1, ft.Colors.OUTLINE_VARIANT)),
            padding=ft.Padding.symmetric(vertical=2),
        )

    def rebuild() -> None:
        bulk_teacher_dd.options = teacher_options(db)
        slots = list_open_slots(db, search=search_field.value or None)
        rows_view.controls = [build_row(s) for s in slots] or [
            ft.Text("Nothing outstanding — every period has a teacher.", size=12)
        ]
        total = len(list_open_slots(db))
        heading.value = (
            f"{total} period(s) still need a teacher"
            if total
            else "No open slots — every period has a teacher"
        )
        if search_field.value and len(slots) != total:
            heading.value += f"  (showing {len(slots)})"

    def on_search(e) -> None:
        rebuild()
        page.update()

    search_field.on_change = on_search
    bus.subscribe(rebuild)
    rebuild()

    return ft.Column(
        expand=True,
        controls=[
            heading,
            ft.Text(
                "A teacher who leaves has their periods kept, not deleted — they "
                "land here until someone takes them.",
                size=11,
            ),
            ft.Row(
                controls=[
                    search_field,
                    bulk_teacher_dd,
                    ft.ElevatedButton(content="Give all", on_click=on_bulk_assign),
                ],
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
            status_text,
            rows_view,
        ],
    )
