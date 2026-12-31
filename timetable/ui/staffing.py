"""Staffing changes — docs/specs/FEAT-091.md §5.

The counterpart to `chain_move`: that screen answers "when is this taught",
this one answers "who teaches it". Both end in the same two dialogs, because
`build_plan_chooser_dialog` and `build_plan_walkthrough_dialog` only ever ask
a plan to describe itself — they were already shape-agnostic, so nothing
about the approval flow had to be rebuilt for staffing.

What the old "Change teacher / subject" dialog got wrong, and this fixes:

    it edited one day          → a regular subject is a five-day column
    all 26 teachers, no info   → each one labelled free or busy, and where
    all 16 subjects            → this class's own subjects only
    a flat violations blob     → ranked plans, approved step by step

The teacher list deliberately keeps busy teachers in it. The tukra picker
filters them out and is right to — an extra period is one day's slack and a
busy teacher simply cannot take it — but here a busy teacher is the whole
point: the plan exists to clear them.
"""

from __future__ import annotations

import sqlite3
from typing import Optional

import flet as ft

from timetable.operations import list_orphaned_columns
from timetable.resolver import find_staffing_plans
from timetable.ui.chain_move import build_plan_chooser_dialog
from timetable.ui.pickers import (
    class_section_name,
    teacher_options_for_period,
)
from timetable.ui.refresh import RefreshBus


def _subject_options(
    db: sqlite3.Connection, class_section_id: int, period: int
) -> list[ft.dropdown.Option]:
    """This class's subjects: the one already in the cell, plus every other
    period of this class that is currently unstaffed.

    The key is the PERIOD the subject sits in, not the subject id, because
    choosing a different unstaffed subject is really choosing a different
    column to staff — a class's subject set is fixed, so a subject cannot be
    moved into this period without taking another one out.
    """
    rows = db.execute(
        "SELECT DISTINCT COALESCE(s.short_form, s.canonical_name) "
        "FROM assignments a LEFT JOIN subjects s ON s.id = a.subject_id "
        "WHERE a.class_section_id = ? AND a.period = ? AND a.slot_type = 'regular'",
        (class_section_id, period),
    ).fetchall()
    here = " / ".join(sorted(r[0] for r in rows if r[0])) or "this period"

    options = [ft.dropdown.Option(key=str(period), text=f"{here} (period {period})")]
    for column in list_orphaned_columns(db, class_section_id):
        if column.period == period:
            continue
        options.append(
            ft.dropdown.Option(
                key=str(column.period),
                text=f"{column.subject_label} (period {column.period}, no teacher)",
            )
        )
    return options


def open_staffing_flow(
    page: ft.Page,
    db: sqlite3.Connection,
    bus: RefreshBus,
    class_section_id: int,
    period: int,
) -> None:
    """Give a class-period to a different teacher, with the chain it needs."""
    class_name = class_section_name(db, class_section_id)
    subject_dd = ft.Dropdown(
        label="Subject to staff",
        options=_subject_options(db, class_section_id, period),
        value=str(period),
    )
    teacher_dd = ft.Dropdown(
        label="Teacher to take it",
        options=teacher_options_for_period(db, period),
    )
    status_text = ft.Text(
        "Pick a teacher. If they are already busy then, the app will look "
        "for ways to free them.",
        size=11,
    )

    def target_period() -> int:
        return int(subject_dd.value or period)

    def on_subject(e) -> None:
        # A different subject means a different period, so who is busy
        # changes with it.
        teacher_dd.options = teacher_options_for_period(db, target_period())
        teacher_dd.value = None
        page.update()

    def on_show(e) -> None:
        if not teacher_dd.value:
            status_text.value = "Choose a teacher first."
            page.update()
            return
        try:
            plans = find_staffing_plans(
                db, class_section_id, target_period(), int(teacher_dd.value)
            )
        except ValueError as exc:
            status_text.value = f"Cannot do that: {exc}"
            page.update()
            return
        if not plans:
            status_text.value = (
                "No simple way to give this period to that teacher — nothing "
                "within eight moves leaves the timetable valid. Try another "
                "teacher, or free them first by unassigning something."
            )
            page.update()
            return
        page.pop_dialog()
        page.show_dialog(
            build_plan_chooser_dialog(page, db, bus, plans, describe_cost=workload_note)
        )

    # ft.Dropdown has no on_change; assigning one silently creates an inert
    # attribute that nothing ever calls (CLAUDE.md §8).
    subject_dd.on_select = on_subject

    page.show_dialog(
        ft.AlertDialog(
            title=ft.Text(f"{class_name} · change who teaches this"),
            content=ft.Column(
                tight=True, controls=[subject_dd, teacher_dd, status_text]
            ),
            actions=[
                ft.TextButton(content="Cancel", on_click=lambda e: page.pop_dialog()),
                ft.TextButton(content="Show me the ways", on_click=on_show),
            ],
        )
    )


def workload_note(db: sqlite3.Connection, plan) -> Optional[str]:
    """What this plan costs each teacher, in words.

    Every teacher in the school's roster is exactly on target and the targets
    sum to exactly 630, so a staffing change always puts one person over and
    another under. The search deliberately does not refuse on that
    (FEAT-091 §3.3); refusing would reject the feature and hiding it would be
    dishonest, so it is said out loud instead.
    """
    from timetable.resolver import StaffStep

    staffed = [step for step in plan.steps if isinstance(step, StaffStep)]
    if not staffed:
        return None

    parts = []
    for step in staffed:
        for teacher_id, delta in (
            (step.to_teacher_id, len(step.slot.assignment_ids)),
            (step.from_teacher_id, -len(step.slot.assignment_ids)),
        ):
            if teacher_id == 0:
                continue
            row = db.execute(
                "SELECT t.short_name, t.target_periods, "
                "       (SELECT COUNT(*) FROM assignments WHERE teacher_id = t.id) "
                "FROM teachers t WHERE t.id = ?",
                (teacher_id,),
            ).fetchone()
            if row is None:
                continue
            name, target, now = row
            parts.append(f"{name} {now} → {now + delta} of {target}")
    return " · ".join(parts) if parts else None
