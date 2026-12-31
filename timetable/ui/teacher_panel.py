"""Teacher management panel (docs/specs/FEAT-055.md §2.3).

Teacher list (active + inactive) with per-row Remove/Reactivate, an
Add-teacher form, bulk handover, and the open-slots picker.

Stage 3 of the audit remediation replaced this screen's raw-id TextFields
("Hand over FROM teacher_id", "Assign open slots to teacher_id") with
canonical dropdowns — a school administrator has no way to know a database
id, which made all three flows unusable as built.

Removal now asks keep-vs-delete each time, per Req 11 ("ask me each time —
some teachers may come back some time, some may not"), instead of silently
assuming keep_record=True.
"""

from __future__ import annotations

import sqlite3

import flet as ft

from timetable.operations import (
    add_teacher,
    preview_reassign_all,
    preview_update_teacher,
    reactivate_teacher,
    reassign_all,
    remove_teacher,
    update_teacher,
)
from timetable.ui.assignment_picker import build_assignment_picker
from timetable.ui.pickers import class_section_name, teacher_options
from timetable.ui.refresh import RefreshBus


def build_edit_teacher_dialog(
    page: ft.Page, db: sqlite3.Connection, bus: RefreshBus, teacher_id: int
) -> ft.AlertDialog:
    """docs/specs/FEAT-095.md §4. Edit one teacher's record.

    Four fields, a live preview of what the new target would cost, and nothing
    else. `active` and `left_date` are absent on purpose: they belong to
    Remove/Reactivate, which also orphan assignments and delete the
    class_masters row (§8).
    """
    row = db.execute(
        "SELECT full_name, short_name, designation, target_periods "
        "FROM teachers WHERE id = ?",
        (teacher_id,),
    ).fetchone()
    if row is None:
        return ft.AlertDialog(
            title=ft.Text("Teacher not found"),
            content=ft.Text("That teacher no longer exists.", size=11),
            actions=[
                ft.TextButton(content="Close", on_click=lambda e: page.pop_dialog())
            ],
        )
    current_full, current_short, current_designation, current_target = row

    full_name_field = ft.TextField(label="Full name", value=current_full)
    short_name_field = ft.TextField(label="Short name", value=current_short)
    designation_field = ft.TextField(
        label="Designation", value=current_designation or ""
    )
    target_field = ft.TextField(label="Target periods", value=str(current_target))
    status = ft.Text("", size=11)

    def entered() -> tuple:
        """The four values as typed. `target_periods` is handed over as the raw
        string when it is not a number, so the ONE guard in operations.py
        decides — the screen does not get its own opinion about what is valid."""
        raw = (target_field.value or "").strip()
        try:
            target = int(raw)
        except (TypeError, ValueError):
            target = raw
        return (
            (full_name_field.value or "").strip(),
            (short_name_field.value or "").strip(),
            (designation_field.value or "").strip() or None,
            target,
        )

    def refresh_preview() -> None:
        full, short, designation, target = entered()
        try:
            violations = preview_update_teacher(
                db,
                teacher_id,
                full_name=full,
                short_name=short,
                designation=designation,
                target_periods=target,
            )
        except ValueError as exc:
            status.value = str(exc)
            page.update()
            return
        mine = [v for v in violations if teacher_id in (v.refs or [])]
        status.value = (
            "\n".join(v.detail for v in mine)
            if mine
            else "This teacher reconciles against their target."
        )
        page.update()

    def on_change(e) -> None:
        refresh_preview()

    # on_change is correct for TextField; the on_select rule is Dropdown-only
    # (CLAUDE.md §8).
    for field in (full_name_field, short_name_field, designation_field, target_field):
        field.on_change = on_change

    def on_save(e) -> None:
        full, short, designation, target = entered()
        try:
            update_teacher(
                db,
                teacher_id,
                full_name=full,
                short_name=short,
                designation=designation,
                target_periods=target,
            )
        except ValueError as exc:
            status.value = str(exc)
            page.update()
            return
        page.pop_dialog()
        bus.notify()

    refresh_preview()
    return ft.AlertDialog(
        title=ft.Text("Edit teacher"),
        content=ft.Column(
            tight=True,
            controls=[
                full_name_field,
                short_name_field,
                designation_field,
                target_field,
                status,
            ],
        ),
        actions=[
            ft.TextButton(content="Cancel", on_click=lambda e: page.pop_dialog()),
            ft.ElevatedButton(content="Save", on_click=on_save),
        ],
    )


def build_teacher_panel(
    page: ft.Page, db: sqlite3.Connection, bus: RefreshBus
) -> ft.Control:
    """docs/specs/FEAT-055.md §2.3."""
    status_text = ft.Text("")
    # No fixed height and no inner scroll: a 220px box showed about 5 of 26
    # teachers. expand=True would NOT help here — this Column sits inside a
    # Column that is itself scrolling, where children have unbounded height and
    # expand has no effect. Letting the list size to its content and relying on
    # the panel's own outer scroll is what actually reveals the whole roster.
    teacher_list = ft.Column()

    # -- removal, with the keep-vs-delete question Req 11 asks for ----------
    def confirm_remove(teacher_id: int, name: str) -> None:
        def do_remove(keep_record: bool):
            def handler(e) -> None:
                try:
                    result = remove_teacher(db, teacher_id, keep_record=keep_record)
                except ValueError as exc:
                    status_text.value = f"Error: {exc}"
                    page.pop_dialog()
                    page.update()
                    return
                if result.needs_new_master_for:
                    names = ", ".join(
                        class_section_name(db, cid) for cid in result.needs_new_master_for
                    )
                    status_text.value = (
                        f"{name} removed. These class-sections now NEED A NEW "
                        f"CLASS MASTER: {names}"
                    )
                else:
                    status_text.value = (
                        f"{name} removed — their slots are now open, not deleted."
                    )
                page.pop_dialog()
                bus.notify()

            return handler

        dialog = ft.AlertDialog(
            title=ft.Text(f"Remove {name}?"),
            content=ft.Column(
                tight=True,
                controls=[
                    ft.Text(
                        "Their assignments are never deleted — they become open "
                        "slots owed to the timetable, ready to give to someone else."
                    ),
                    ft.Text("Might they come back?"),
                ],
            ),
            actions=[
                ft.TextButton(content="Cancel", on_click=lambda e: page.pop_dialog()),
                ft.TextButton(
                    content="Delete the record", on_click=do_remove(keep_record=False)
                ),
                ft.ElevatedButton(
                    content="Keep as inactive", on_click=do_remove(keep_record=True)
                ),
            ],
        )
        page.show_dialog(dialog)

    def rebuild_teacher_list() -> None:
        rows = db.execute(
            "SELECT t.id, t.full_name, t.designation, t.target_periods, t.active, "
            "       (SELECT COUNT(*) FROM assignments a WHERE a.teacher_id = t.id) "
            "FROM teachers t WHERE t.id != 0 ORDER BY t.active DESC, t.full_name"
        ).fetchall()
        controls: list[ft.Control] = []
        for tid, name, designation, target, active, assigned in rows:
            def make_remove(t_id: int, t_name: str):
                return lambda e: confirm_remove(t_id, t_name)

            def make_reactivate(t_id: int):
                def on_reactivate(e) -> None:
                    reactivate_teacher(db, t_id)
                    status_text.value = "Reactivated."
                    bus.notify()

                return on_reactivate

            def make_edit(t_id: int):
                def on_edit(e) -> None:
                    page.show_dialog(
                        build_edit_teacher_dialog(page, db, bus, t_id)
                    )

                return on_edit

            # Every row, inactive included: a departed teacher's name still
            # appears in exports and in violation text (FEAT-095 §4).
            trailing: list[ft.Control] = [
                ft.TextButton(content="Edit", on_click=make_edit(tid))
            ]
            if active:
                trailing.append(
                    ft.TextButton(content="Remove", on_click=make_remove(tid, name))
                )
            else:
                trailing.append(
                    ft.TextButton(content="Reactivate", on_click=make_reactivate(tid))
                )
            controls.append(
                ft.Row(
                    controls=[
                        ft.Text(
                            f"{name}"
                            + (f" · {designation}" if designation else "")
                            + f" · {assigned}/{target} periods"
                            + ("" if active else "  (inactive)"),
                            expand=True,
                            color=None if active else ft.Colors.OUTLINE,
                        ),
                        *trailing,
                    ]
                )
            )
        teacher_list.controls = controls or [ft.Text("No teachers yet.")]

    # -- add ----------------------------------------------------------------
    full_name_field = ft.TextField(label="Full name")
    short_name_field = ft.TextField(label="Short name")
    designation_field = ft.TextField(label="Designation")
    target_periods_field = ft.TextField(label="Target periods", value="25")

    def on_add(e) -> None:
        if not (full_name_field.value and short_name_field.value):
            status_text.value = "Full name and short name are required."
            page.update()
            return
        try:
            target = int(target_periods_field.value)
        except (TypeError, ValueError):
            status_text.value = "Target periods must be a whole number."
            page.update()
            return
        try:
            add_teacher(
                db,
                full_name_field.value,
                short_name_field.value,
                designation_field.value or None,
                target,
            )
        except (ValueError, sqlite3.IntegrityError) as exc:
            status_text.value = f"Error: {exc}"
            page.update()
            return
        status_text.value = f"Added {full_name_field.value}."
        full_name_field.value = ""
        short_name_field.value = ""
        designation_field.value = ""
        bus.notify()

    # -- handover -----------------------------------------------------------
    from_teacher_dd = ft.Dropdown(label="Hand over FROM", options=teacher_options(db, active_only=False))
    to_teacher_dd = ft.Dropdown(label="Hand over TO", options=teacher_options(db))
    handover_preview_text = ft.Text("")

    def _handover_ids() -> tuple[int, int] | None:
        if not (from_teacher_dd.value and to_teacher_dd.value):
            handover_preview_text.value = "Pick both teachers first."
            page.update()
            return None
        if from_teacher_dd.value == to_teacher_dd.value:
            handover_preview_text.value = "Pick two different teachers."
            page.update()
            return None
        return int(from_teacher_dd.value), int(to_teacher_dd.value)

    def on_preview_handover(e) -> None:
        ids = _handover_ids()
        if ids is None:
            return
        violations = preview_reassign_all(db, *ids)
        handover_preview_text.value = (
            "\n".join(v.detail for v in violations)
            or "No violations — safe to apply."
        )
        page.update()

    def on_apply_handover(e) -> None:
        ids = _handover_ids()
        if ids is None:
            return
        reassign_all(db, *ids)
        status_text.value = "Handover complete."
        handover_preview_text.value = ""
        bus.notify()

    # -- open-slot picker ---------------------------------------------------
    picker_teacher_dd = ft.Dropdown(label="Assign open slots to", options=teacher_options(db))
    picker_area = ft.Column()

    def on_open_picker(e) -> None:
        if not picker_teacher_dd.value:
            status_text.value = "Pick a teacher to assign slots to."
            page.update()
            return
        picker_area.controls = [
            build_assignment_picker(page, db, int(picker_teacher_dd.value), bus)
        ]
        page.update()

    def refresh_all() -> None:
        rebuild_teacher_list()
        from_teacher_dd.options = teacher_options(db, active_only=False)
        to_teacher_dd.options = teacher_options(db)
        picker_teacher_dd.options = teacher_options(db)

    bus.subscribe(refresh_all)
    refresh_all()

    return ft.Column(
        scroll=ft.ScrollMode.AUTO,
        controls=[
            status_text,
            ft.Text("Teachers", weight=ft.FontWeight.BOLD),
            teacher_list,
            ft.Divider(),
            ft.Text("Add a teacher", weight=ft.FontWeight.BOLD),
            ft.Row(controls=[full_name_field, short_name_field]),
            ft.Row(controls=[designation_field, target_periods_field]),
            ft.ElevatedButton(content="Add teacher", on_click=on_add),
            ft.Divider(),
            ft.Text("Bulk handover", weight=ft.FontWeight.BOLD),
            ft.Row(controls=[from_teacher_dd, to_teacher_dd]),
            ft.Row(
                controls=[
                    ft.ElevatedButton(
                        content="Preview handover", on_click=on_preview_handover
                    ),
                    ft.ElevatedButton(
                        content="Apply handover", on_click=on_apply_handover
                    ),
                ]
            ),
            handover_preview_text,
            ft.Divider(),
            ft.Text("Assign open slots", weight=ft.FontWeight.BOLD),
            ft.Row(
                controls=[
                    picker_teacher_dd,
                    ft.ElevatedButton(content="Show open slots", on_click=on_open_picker),
                ]
            ),
            picker_area,
        ],
    )
