"""Assignment picker (docs/specs/FEAT-053.md §2.1).

A search box (re-queries list_open_slots(db, search=current_text)) above a
scrollable list of results, each with a single 'Assign' action. Only
unassigned slots of the 630 ever appear here — structurally impossible to
double-book, per SPEC.md §5f/§7.

Audit fix: this screen used to assign only slots whose source was 'orphan'
and answer every other one with "A subject is required for this slot." while
offering no way to supply a subject — a dead end covering both gap kinds.
assign_open_slot already accepted subject_id for exactly this; the picker
now provides it, so all three sources (orphan, regular_gap, tukra_gap) are
assignable.
"""

from __future__ import annotations

import sqlite3

import flet as ft

from timetable.operations import OpenSlot, assign_open_slot, list_open_slots
from timetable.ui.pickers import DAY_NAMES, subject_picker
from timetable.ui.refresh import RefreshBus

_SOURCE_LABEL = {
    "orphan": "unassigned (teacher left)",
    "regular_gap": "empty regular period",
    "tukra_gap": "empty extra period",
}


def _slot_label(slot: OpenSlot) -> str:
    label = (
        f"{slot.class_section_name} · {DAY_NAMES.get(slot.day, slot.day)} · "
        f"Period {slot.period}"
    )
    if slot.subject_label:
        label += f" — {slot.subject_label}"
    kind = _SOURCE_LABEL.get(slot.source)
    if kind:
        label += f"  ({kind})"
    return label


def build_assignment_picker(
    page: ft.Page, db: sqlite3.Connection, teacher_id: int, bus: RefreshBus
) -> ft.Control:
    """docs/specs/FEAT-053.md §2.1."""
    results_column = ft.Column(scroll=ft.ScrollMode.AUTO, height=260)
    status_text = ft.Text("")

    def render_results(search: str | None) -> None:
        slots = list_open_slots(db, search=search)
        rows: list[ft.Control] = []
        for slot in slots:
            # One dropdown PER ROW, not one above the list. These slots come
            # from different class-sections, so a single shared picker had no
            # class to be filtered by (FEAT-096 §5.2) — which is the same
            # arrangement open_slots.py already uses.
            row_subject_dd, row_subject_show_all = (
                (None, None)
                if slot.source == "orphan"
                else subject_picker(db, slot.class_section_id, page=page)
            )
            if row_subject_dd is not None:
                row_subject_dd.width = 170

            def make_assign(s: OpenSlot, dd=row_subject_dd):
                def on_assign(e) -> None:
                    # Only an orphan already carries its subject; a gap has
                    # no row yet, so one must be chosen.
                    subject_id = int(dd.value) if dd and dd.value else None
                    if s.source != "orphan" and subject_id is None:
                        status_text.value = (
                            "Pick a subject for that slot — it is empty, so it "
                            "needs one."
                        )
                        page.update()
                        return
                    try:
                        assign_open_slot(db, s, teacher_id=teacher_id, subject_id=subject_id)
                    except ValueError as exc:
                        status_text.value = f"Error: {exc}"
                        page.update()
                        return
                    status_text.value = f"Assigned {_slot_label(s)}."
                    bus.notify()
                    render_results(search_field.value or None)

                return on_assign

            controls: list[ft.Control] = [ft.Text(_slot_label(slot), expand=True)]
            if row_subject_dd is not None:
                controls.append(row_subject_dd)
                controls.append(row_subject_show_all)
            controls.append(
                ft.TextButton(content="Assign", on_click=make_assign(slot))
            )
            rows.append(ft.Row(controls=controls))
        results_column.controls = rows or [ft.Text("No matching open slots.")]
        page.update()

    def on_search_change(e) -> None:
        render_results(search_field.value or None)

    search_field = ft.TextField(
        label="Search (e.g. '9-A', 'Islamiat', 'period 3')",
        on_change=on_search_change,
    )
    render_results(None)

    return ft.Column(
        controls=[search_field, results_column, status_text]
    )
