"""Builder screen (docs/specs/FEAT-051.md §2.1).

Teacher → class-section → subject (canonical-id pickers, CLAUDE.md law 4.4)
→ 'Add', calling auto_place_weekly. A class-master checkbox sits alongside.

This is the bulk path: one action lays a subject across all five days. It
does NOT reach the extras — auto_place_weekly only ever writes
slot_type='regular' and stops at capacity — so the per-day extras are
filled from the Class Editor instead. Both write to the same table; this
screen is the fast way to lay down a class's regular subjects, the Class
Editor is the precise way to finish and correct them.

Every mutation notifies the refresh bus, so the grid, the status bar and the
validation panel all update on the spot. (Before the audit this screen's own
docstring claimed it re-rendered them, and nothing did.)
"""

from __future__ import annotations

import sqlite3

import flet as ft

from timetable.operations import auto_place_weekly, set_class_master
from timetable.ui.pickers import (
    class_section_options,
    subject_picker,
    teacher_options,
)
from timetable.ui.refresh import RefreshBus


def build_builder_screen(
    page: ft.Page, db: sqlite3.Connection, bus: RefreshBus
) -> ft.Control:
    """docs/specs/FEAT-051.md §2.1."""
    teacher_dd = ft.Dropdown(label="Teacher", options=teacher_options(db))
    class_section_dd = ft.Dropdown(
        label="Class-section", options=class_section_options(db)
    )

    def _chosen_class() -> int | None:
        return int(class_section_dd.value) if class_section_dd.value else None

    # Defined after _chosen_class: subject_picker resolves the callable
    # immediately, to build the dropdown's opening options.
    subject_dd, subject_show_all = subject_picker(
        db, class_section_id=_chosen_class, page=page
    )

    def refresh_subjects() -> None:
        """Until a class is chosen the full list is right — no class is known
        yet, so there is nothing to filter by.

        Delegated to the picker's own rebuild so the "Show all subjects" tick
        survives a change of class (FEAT-100 §3)."""
        subject_show_all.on_change(None)
        subject_dd.value = None

    def on_class_chosen(e) -> None:
        refresh_subjects()
        page.update()

    # on_select: ft.Dropdown has no on_change, and assigning one silently
    # creates an inert attribute that nothing ever calls (CLAUDE.md §8).
    # Without this the builder would keep offering all 16 subjects however
    # many times the class changed.
    class_section_dd.on_select = on_class_chosen
    is_master_checkbox = ft.Checkbox(label="Set as class master (pins period 1, all days)")
    status_text = ft.Text("")

    def refresh_options() -> None:
        # The teacher list changes when the Teachers panel adds, removes or
        # reactivates someone; without this the builder would keep offering
        # a departed teacher until restart.
        teacher_dd.options = teacher_options(db)
        class_section_dd.options = class_section_options(db)
        refresh_subjects()

    bus.subscribe(refresh_options)

    def on_add(e) -> None:
        if not (teacher_dd.value and class_section_dd.value and subject_dd.value):
            status_text.value = "Pick a teacher, class-section, and subject first."
            page.update()
            return
        teacher_id = int(teacher_dd.value)
        class_section_id = int(class_section_dd.value)
        subject_id = int(subject_dd.value)
        try:
            if is_master_checkbox.value:
                set_class_master(db, teacher_id, class_section_id, subject_id)
                status_text.value = "Class master set — period 1 pinned on all 5 days."
            else:
                placed = auto_place_weekly(db, class_section_id, subject_id, teacher_id)
                status_text.value = f"Added — {len(placed)} periods placed (one per day)."
        except ValueError as exc:
            status_text.value = f"Error: {exc}"
            page.update()
            return
        bus.notify()

    add_button = ft.ElevatedButton(content="Add", on_click=on_add)

    return ft.Column(
        # Short content today, but without this the form is clipped with no way
        # to reach the Add button on a small window — the same defect that made
        # the Grid tab unusable.
        scroll=ft.ScrollMode.AUTO,
        controls=[
            ft.Text(
                "Lays one subject across all five days, into each day's "
                "lowest open period. Use the Class Editor for extras, "
                "split periods and corrections.",
                size=11,
            ),
            teacher_dd,
            class_section_dd,
            subject_dd,
            subject_show_all,
            is_master_checkbox,
            add_button,
            status_text,
        ]
    )
