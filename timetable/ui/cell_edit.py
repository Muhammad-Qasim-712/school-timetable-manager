"""Cell edit dialog (docs/specs/FEAT-052.md §2.1/§2.2).

Click a filled cell -> resolve 1 or 2+ rows. Two dropdowns (teacher,
subject; canonical ids only, CLAUDE.md law 4.4), live preview via
preview_reassign on every change, Apply commits via reassign, Cancel just
closes (preview_reassign already rolled back internally every call).
"""

from __future__ import annotations

import sqlite3

import flet as ft

from timetable.operations import preview_reassign, reassign
from timetable.ui import staffing
from timetable.ui.pickers import DAY_NAMES
from timetable.ui.pickers import subject_picker as _subject_picker
from timetable.ui.pickers import teacher_options
from timetable.ui.refresh import RefreshBus


def _teacher_options(db: sqlite3.Connection) -> list[ft.dropdown.Option]:
    # Reassignment is the one flow that may legitimately target the id-0
    # "Unassigned" sentinel and inactive teachers: a slot can be handed back
    # to Unassigned, and a slot may still be shown against a teacher who has
    # already left (CLAUDE.md §7 orphans them, never deletes them).
    return teacher_options(db, active_only=False, include_unassigned=True)


def build_reassign_dialog(
    page: ft.Page,
    db: sqlite3.Connection,
    assignment_id: int,
    bus: RefreshBus | None = None,
) -> ft.AlertDialog:
    """docs/specs/FEAT-052.md §2.2, amended by FEAT-091 §5.

    This dialog edits ONE DAY. For a regular subject that is one day of a
    five-day column, and changing one day of a column is not a smaller edit —
    it splits the subject across two teachers (CLAUDE.md §7). The dialog is
    kept, because the Grid tab genuinely needs a single-cell edit and an
    extra period has no column at all, but it now says which day it is on and
    offers the week, so the per-day edit is chosen rather than fallen into.
    """
    row = db.execute(
        "SELECT teacher_id, subject_id, class_section_id, day, period, slot_type "
        "FROM assignments WHERE id = ?",
        (assignment_id,),
    ).fetchone()
    (
        current_teacher_id,
        current_subject_id,
        class_section_id,
        day,
        period,
        slot_type,
    ) = row

    teacher_dd = ft.Dropdown(
        label="Teacher", options=_teacher_options(db), value=str(current_teacher_id)
    )
    # The class is known here, so only its own subjects are offered — with
    # the checkbox that widens the list to every subject (FEAT-100 §3).
    subject_dd, subject_show_all = _subject_picker(
        db, class_section_id, page=page, value=str(current_subject_id)
    )
    violations_text = ft.Text("")
    day_banner = ft.Text(
        f"{DAY_NAMES.get(day, day)} only — period {period}."
        + (
            " This subject is taught by one teacher all week; changing"
            " just today splits it in two."
            if slot_type == "regular"
            else " An extra period is one day's slack."
        ),
        size=11,
    )

    def refresh_preview() -> None:
        violations = preview_reassign(
            db,
            assignment_id,
            teacher_id=int(teacher_dd.value),
            subject_id=int(subject_dd.value),
        )
        violations_text.value = (
            "\n".join(v.detail for v in violations) or "No violations."
        )
        page.update()

    def on_change(e) -> None:
        refresh_preview()

    # on_select: ft.Dropdown has no on_change. This preview is FEAT-041's
    # whole point — showing clashes BEFORE Apply — and it was never
    # refreshing, so a clashing change could be applied while the panel
    # still read "No violations."
    teacher_dd.on_select = on_change
    subject_dd.on_select = on_change

    dialog = ft.AlertDialog(title=ft.Text("Edit cell"))

    def on_apply(e) -> None:
        reassign(
            db,
            assignment_id,
            teacher_id=int(teacher_dd.value),
            subject_id=int(subject_dd.value),
        )
        page.pop_dialog()
        if bus is not None:
            bus.notify()

    def on_cancel(e) -> None:
        page.pop_dialog()

    def on_whole_week(e) -> None:
        page.pop_dialog()
        # Called through the module so the routing stays observable — and
        # so a monkeypatched flow in the wiring tests is the one that runs.
        staffing.open_staffing_flow(page, db, bus, class_section_id, period)

    controls = [day_banner, teacher_dd, subject_dd, subject_show_all, violations_text]
    # Only a regular column has a week to change, and the staffing flow
    # notifies the bus when it commits — without one there is nothing to tell
    # the screens the timetable moved, so the offer is not made.
    if slot_type == "regular" and bus is not None:
        controls.append(
            ft.TextButton(content="Do this for the whole week…", on_click=on_whole_week)
        )

    dialog.content = ft.Column(controls=controls)
    dialog.actions = [
        ft.TextButton(content="Cancel", on_click=on_cancel),
        ft.ElevatedButton(content="Apply", on_click=on_apply),
    ]
    return dialog


def open_cell_edit_dialog(
    page: ft.Page,
    db: sqlite3.Connection,
    class_section_id: int,
    day: int,
    period: int,
    bus: RefreshBus | None = None,
) -> None:
    """docs/specs/FEAT-052.md §2.1. Zero rows: not this flow. One row:
    opens the dialog directly. Two+ rows (combined_AB/elective_block):
    shows a 'which one?' chooser first.
    """
    rows = db.execute(
        "SELECT a.id, t.full_name, "
        "       COALESCE(s.canonical_name, a.custom_subject, '(no subject)') "
        "FROM assignments a "
        "JOIN teachers t ON t.id = a.teacher_id "
        "LEFT JOIN subjects s ON s.id = a.subject_id "
        "WHERE a.class_section_id = ? AND a.day = ? AND a.period = ?",
        (class_section_id, day, period),
    ).fetchall()
    if not rows:
        return
    if len(rows) == 1:
        dialog = build_reassign_dialog(page, db, rows[0][0], bus=bus)
        page.show_dialog(dialog)
        return

    def make_picker(assignment_id: int):
        def on_pick(e) -> None:
            page.pop_dialog()
            page.show_dialog(build_reassign_dialog(page, db, assignment_id, bus=bus))

        return on_pick

    chooser = ft.AlertDialog(
        title=ft.Text("Which one?"),
        content=ft.Column(
            controls=[
                ft.TextButton(
                    content=f"{subject_name} — {teacher_full_name}",
                    on_click=make_picker(row_id),
                )
                for row_id, teacher_full_name, subject_name in rows
            ]
        ),
    )
    page.show_dialog(chooser)


def open_cell_edit_from_class_cell(
    page: ft.Page,
    db: sqlite3.Connection,
    class_section_id: int,
    period: int,
    bus: RefreshBus | None = None,
) -> None:
    """Grid click entry point for the class-wise view. A class-view cell is
    compress_days output and may span multiple days; resolve the actual
    day(s) present first, then delegate to open_cell_edit_dialog (which
    already handles the 1-row/2+-row split for a fixed day+period)."""
    days = [
        day
        for (day,) in db.execute(
            "SELECT DISTINCT day FROM assignments "
            "WHERE class_section_id = ? AND period = ? ORDER BY day",
            (class_section_id, period),
        ).fetchall()
    ]
    if not days:
        return
    if len(days) == 1:
        open_cell_edit_dialog(page, db, class_section_id, days[0], period, bus=bus)
        return

    def make_picker(day: int):
        def on_pick(e) -> None:
            page.pop_dialog()
            open_cell_edit_dialog(page, db, class_section_id, day, period, bus=bus)

        return on_pick

    chooser = ft.AlertDialog(
        title=ft.Text("Which day?"),
        content=ft.Column(
            controls=[
                ft.TextButton(content=DAY_NAMES.get(day, str(day)), on_click=make_picker(day))
                for day in days
            ]
        ),
    )
    page.show_dialog(chooser)


def open_cell_edit_from_teacher_cell(
    page: ft.Page,
    db: sqlite3.Connection,
    teacher_id: int,
    period: int,
    bus: RefreshBus | None = None,
) -> None:
    """Grid click entry point for the teacher-wise view. A teacher-view cell
    is compress_days output grouped by class-section and may span multiple
    days/classes; resolve the actual (day, class_section_id) pair(s) first,
    then delegate to open_cell_edit_dialog."""
    rows = db.execute(
        "SELECT DISTINCT day, class_section_id FROM assignments "
        "WHERE teacher_id = ? AND period = ? ORDER BY day",
        (teacher_id, period),
    ).fetchall()
    if not rows:
        return
    if len(rows) == 1:
        day, class_section_id = rows[0]
        open_cell_edit_dialog(page, db, class_section_id, day, period, bus=bus)
        return

    class_names = {
        cid: name for cid, name in db.execute("SELECT id, name FROM class_sections")
    }

    def make_picker(day: int, class_section_id: int):
        def on_pick(e) -> None:
            page.pop_dialog()
            open_cell_edit_dialog(page, db, class_section_id, day, period, bus=bus)

        return on_pick

    chooser = ft.AlertDialog(
        title=ft.Text("Which one?"),
        content=ft.Column(
            controls=[
                ft.TextButton(
                    content=f"{DAY_NAMES.get(day, day)} — {class_names[class_section_id]}",
                    on_click=make_picker(day, class_section_id),
                )
                for day, class_section_id in rows
            ]
        ),
    )
    page.show_dialog(chooser)
