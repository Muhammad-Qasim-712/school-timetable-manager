"""Generate screen — FEAT-060's user-facing surface.

The audit's central lesson was that a tested module nobody can reach is not
a feature. So the solver ships with the screen that reaches it, in the same
change.

Pick a class-section, name the subject/teacher pairs that belong in its
week, and generate. The result is a *draft*: it is shown for review and
written only on an explicit Apply, through the same place_assignment verb
every hand-made entry uses (FEAT-060.md §2.6 — the solver never becomes a
second path into the database).
"""

from __future__ import annotations

import sqlite3

import flet as ft

from timetable.operations import place_assignment
from timetable.solver import (
    SOLVER_AVAILABLE,
    RosterEntry,
    generate_timetable,
)
from timetable.ui.pickers import (
    DAY_NAMES,
    class_section_options,
    subject_picker,
    teacher_options,
)
from timetable.ui.refresh import RefreshBus


def build_solver_screen(
    page: ft.Page, db: sqlite3.Connection, bus: RefreshBus
) -> ft.Control:
    if not SOLVER_AVAILABLE:
        # Scrolls for the same reason the available branch does: a tab whose
        # body neither scrolls nor bounds a scroller clips whatever does not
        # fit (FEAT-087). OR-Tools is optional, so this branch is a real
        # shipping configuration, not a can't-happen fallback.
        return ft.Column(
            scroll=ft.ScrollMode.AUTO,
            controls=[
                ft.Text("Automatic generation is unavailable", weight=ft.FontWeight.BOLD),
                ft.Text(
                    "OR-Tools is not installed in this build. Everything else "
                    "in the app works without it; you can still build and edit "
                    "the timetable by hand.",
                    size=11,
                ),
            ]
        )

    options = class_section_options(db)
    class_dd = ft.Dropdown(
        label="Class-section",
        options=options,
        value=options[0].key if options else None,
    )
    roster_area = ft.Column(tight=True)
    output = ft.Column(tight=True)
    state: dict = {"rows": [], "proposal": None}

    def rebuild_roster_rows() -> None:
        """One row per regular subject the class needs — `capacity` of them,
        read from the class-section itself (CLAUDE.md law 5)."""
        state["proposal"] = None
        output.controls = []
        if not class_dd.value:
            roster_area.controls = []
            return
        capacity, _extras = db.execute(
            "SELECT capacity, extras FROM class_sections WHERE id = ?",
            (int(class_dd.value),),
        ).fetchone()
        already = db.execute(
            "SELECT COUNT(*) FROM assignments WHERE class_section_id = ? "
            "AND slot_type = 'regular'",
            (int(class_dd.value),),
        ).fetchone()[0]
        rows = []
        controls: list[ft.Control] = [
            ft.Text(
                f"This class needs {capacity} regular subjects per day. "
                f"{already} regular period(s) already placed.",
                size=11,
            )
        ]
        for index in range(capacity):
            subject_dd, subject_show_all = subject_picker(
                db,
                class_section_id=int(class_dd.value),
                page=page,
                label=f"Subject {index + 1}",
            )
            teacher_dd = ft.Dropdown(label="Teacher", options=teacher_options(db))
            rows.append((subject_dd, teacher_dd))
            controls.append(
                ft.Row(controls=[subject_dd, teacher_dd, subject_show_all])
            )
        state["rows"] = rows
        roster_area.controls = controls

    def on_generate(e) -> None:
        if not class_dd.value:
            return
        roster: list[RosterEntry] = []
        for subject_dd, teacher_dd in state["rows"]:
            if not (subject_dd.value and teacher_dd.value):
                output.controls = [
                    ft.Text(
                        "Fill in every subject and teacher first.",
                        color=ft.Colors.ERROR,
                    )
                ]
                page.update()
                return
            roster.append(
                RosterEntry(
                    class_section_id=int(class_dd.value),
                    subject_id=int(subject_dd.value),
                    teacher_id=int(teacher_dd.value),
                )
            )
        output.controls = [ft.Text("Solving…")]
        page.update()
        try:
            result = generate_timetable(db, roster, time_limit_seconds=30)
        except (ValueError, RuntimeError) as exc:
            state["proposal"] = None
            output.controls = [ft.Text(str(exc), color=ft.Colors.ERROR)]
            page.update()
            return

        if not result.feasible:
            state["proposal"] = None
            output.controls = [
                ft.Text(
                    "No conflict-free timetable exists for this roster.",
                    color=ft.Colors.ERROR,
                ),
                ft.Text(result.solver_status, size=11),
                ft.Text(
                    "Try a different teacher for one of the subjects, or raise "
                    "a teacher's target in the Teachers tab.",
                    size=11,
                ),
            ]
            page.update()
            return

        state["proposal"] = result.proposed_assignments
        names = {
            sid: name
            for sid, name in db.execute("SELECT id, canonical_name FROM subjects")
        }
        teachers = {
            tid: name for tid, name in db.execute("SELECT id, short_name FROM teachers")
        }
        lines = [
            ft.Text(
                f"Draft ready — {len(result.proposed_assignments)} periods. "
                f"Nothing is saved until you apply it.",
                weight=ft.FontWeight.BOLD,
            )
        ]
        for _cs, day, period, teacher_id, subject_id in result.proposed_assignments:
            lines.append(
                ft.Text(
                    f"{DAY_NAMES.get(day, day)} P{period} — "
                    f"{names.get(subject_id, subject_id)} / "
                    f"{teachers.get(teacher_id, teacher_id)}",
                    size=11,
                )
            )
        output.controls = lines
        page.update()

    def on_apply(e) -> None:
        proposal = state.get("proposal")
        if not proposal:
            output.controls = [ft.Text("Generate a draft first.", color=ft.Colors.ERROR)]
            page.update()
            return
        try:
            for cs_id, day, period, teacher_id, subject_id in proposal:
                place_assignment(db, cs_id, day, period, teacher_id, subject_id)
        except ValueError as exc:
            output.controls = [
                ft.Text(f"Stopped: {exc}", color=ft.Colors.ERROR),
                ft.Text(
                    "Some periods may already have been placed — check the "
                    "Class Editor.",
                    size=11,
                ),
            ]
            page.update()
            return
        state["proposal"] = None
        output.controls = [ft.Text(f"Applied {len(proposal)} periods.")]
        bus.notify()

    def on_class_change(e) -> None:
        rebuild_roster_rows()
        page.update()

    # on_select, not on_change — see class_editor.py. Without it the roster
    # rows kept the previous class's subject count.
    class_dd.on_select = on_class_change

    def refresh_all() -> None:
        rebuild_roster_rows()

    bus.subscribe(refresh_all)
    rebuild_roster_rows()

    return ft.Column(
        scroll=ft.ScrollMode.AUTO,
        controls=[
            ft.Text("Generate a timetable", weight=ft.FontWeight.BOLD),
            ft.Text(
                "Name the subjects and teachers this class needs; the solver "
                "arranges them into the open periods without clashes. The "
                "result is a draft you review before anything is saved.",
                size=11,
            ),
            class_dd,
            roster_area,
            ft.Row(
                controls=[
                    ft.ElevatedButton(content="Generate draft", on_click=on_generate),
                    ft.ElevatedButton(content="Apply draft", on_click=on_apply),
                ]
            ),
            output,
        ],
    )
