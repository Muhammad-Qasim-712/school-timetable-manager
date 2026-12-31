"""Drag-and-drop on the teacher grid — docs/specs/FEAT-092.md §1-§3,
amended by FEAT-093 §4 and FEAT-099 §2.5 (a plan selection no longer starts
the blink; a clicked step does).

This module is the only place that decides what a *drop* means. A teacher-grid
cell is (teacher, period), and which planner answers depends on which half of
that pair changed:

    same teacher      a pure period change. find_resolution_plans answers it
                      exactly, target period included.
    another teacher   two intents at once, and no single call takes both.
                      find_staffing_plans takes the teacher; its `period`
                      argument is the ORIGIN column, and family (b) picks the
                      destination itself.

For the second case, settled with the user: the **teacher wins and the period
is advisory**. It is not discarded silently — `advisory_note` names the
dropped-on period in every branch alongside the period the plan really uses.
Honouring it as a constraint would need a `target_period` parameter on
`find_staffing_plans`, a backend change, and stays out of scope.

FEAT-092 refused the first case outright and sent the user to the Class Editor.
That refusal protected nothing — the app could already answer it perfectly —
and doing the same job in two places with two gestures was the confusion the
user reported.

Nothing here plans anything itself. It resolves what was dragged, asks the
existing planner, and hands the answer to the existing chooser.
"""

from __future__ import annotations

import sqlite3
from typing import Callable, Optional

import flet as ft

from timetable.resolver import (
    StaffStep,
    find_resolution_plans,
    find_staffing_plans,
    lock_reason,
)
from timetable.ui.blink import cells_for_step
from timetable.ui.chain_move import (
    ChooserHooks,
    build_plan_chooser_body,
    build_plan_walkthrough_body,
)
from timetable.ui.pickers import class_section_name
from timetable.ui.refresh import RefreshBus

DRAG_GROUP = "tt-slot"


# ---------------------------------------------------------------------------
# Wrapping a cell
# ---------------------------------------------------------------------------


def attach_drag_source(cell: ft.Control, teacher_id: int, period: int) -> ft.Control:
    """A filled cell becomes draggable. `on_click` stays on the wrapped
    container, so clicking still opens the cell editor."""
    return ft.Draggable(
        group=DRAG_GROUP,
        content=cell,
        content_feedback=ft.Container(
            content=ft.Text(_cell_text(cell), size=11),
            padding=ft.Padding.symmetric(horizontal=8, vertical=4),
            bgcolor=ft.Colors.SECONDARY_CONTAINER,
        ),
        data=(teacher_id, period),
    )


def attach_drop_target(cell: ft.Control, on_drop: Callable) -> ft.Control:
    """An EMPTY cell becomes a drop target. Filled cells deliberately are not:
    a drop onto an occupied cell asks a different question ("swap these two?")
    that this feature does not answer, so the drag simply springs back."""
    return ft.DragTarget(group=DRAG_GROUP, content=cell, on_accept=on_drop)


def dragged_from(event) -> Optional[tuple[int, int]]:
    """The (teacher_id, period) a DragTargetEvent came from.

    Flet 0.86's event carries the source control itself as `src`, so the
    payload is read directly rather than looked up by id.
    """
    source = getattr(event, "src", None)
    data = getattr(source, "data", None)
    if isinstance(data, tuple) and len(data) == 2:
        return data
    return None


def _cell_text(cell: ft.Control) -> str:
    label = getattr(cell, "content", None)
    return getattr(label, "value", "") or ""


# ---------------------------------------------------------------------------
# The advisory sentence
# ---------------------------------------------------------------------------


def advisory_note(dropped_period: int, teacher_name: str) -> Callable:
    """Say what became of the period the user dropped on.

    Re-evaluated per selection, because it describes the SELECTED plan: one
    plan may keep the column where it is and clear the teacher's way, another
    may bring the column to a period they are already free at.
    """

    def note(plan) -> Optional[str]:
        # Guarded exactly as _one_of_each_approach guards it (resolver.py:852).
        # ChooserHooks is shared, and a plan from the MOVE flow has no
        # StaffStep at all; a bare next() would raise StopIteration inside a
        # Flet event handler, where it surfaces as a dead button.
        where = next(
            (step.period for step in plan.steps if isinstance(step, StaffStep)), None
        )
        if where is None:
            return None
        if where == dropped_period:
            return f"You dropped on period {dropped_period}, and this plan uses it."
        return (
            f"You dropped on period {dropped_period}. This plan puts it at "
            f"period {where} instead — the teacher, not the period, is what a "
            f"drop asks for."
        )

    return note


# ---------------------------------------------------------------------------
# The drop
# ---------------------------------------------------------------------------


def open_drop_flow(
    page: ft.Page,
    db: sqlite3.Connection,
    bus: RefreshBus,
    controller,
    *,
    src_teacher_id: int,
    src_period: int,
    dst_teacher_id: int,
    dst_period: int,
    host=None,
    reveal=None,
) -> None:
    """Everything between letting go of the mouse and seeing the plans.

    The source column is resolved FIRST, for both kinds of drop, and only then
    is the planner chosen. FEAT-092 refused a same-teacher drop here and sent
    the user to the Class Editor; that refusal protected nothing, and it meant
    the ambiguity check below never ran for that path at all.
    """
    rows = db.execute(
        "SELECT DISTINCT class_section_id, slot_type FROM assignments "
        "WHERE teacher_id = ? AND period = ? ORDER BY class_section_id",
        (src_teacher_id, src_period),
    ).fetchall()
    regular = [cs_id for cs_id, slot_type in rows if slot_type == "regular"]

    if not regular:
        page.show_dialog(
            _message(
                page,
                "Not a weekly column",
                "An extra period is one day's slack, not a subject taught all "
                "week, so there is no week to hand to somebody else.",
            )
        )
        return

    def go(class_section_id: int) -> None:
        _offer_plans(
            page,
            db,
            bus,
            controller,
            class_section_id=class_section_id,
            src_teacher_id=src_teacher_id,
            src_period=src_period,
            dst_teacher_id=dst_teacher_id,
            dst_period=dst_period,
            host=host,
            reveal=reveal,
        )

    if len(regular) == 1:
        go(regular[0])
        return

    # A teacher's period cell is compress_days output and may hold two classes
    # across the week. Which column was dragged is a question only the user can
    # answer, and a gesture cannot be interrupted mid-flight — so it is asked
    # immediately after the drop instead.
    def pick(class_section_id: int):
        def on_pick(e) -> None:
            page.pop_dialog()
            go(class_section_id)

        return on_pick

    page.show_dialog(
        ft.AlertDialog(
            title=ft.Text("Which one?"),
            content=ft.Column(
                tight=True,
                controls=[
                    ft.TextButton(
                        content=class_section_name(db, cs_id), on_click=pick(cs_id)
                    )
                    for cs_id in regular
                ],
            ),
            actions=[
                ft.TextButton(content="Cancel", on_click=lambda e: page.pop_dialog())
            ],
        )
    )


def _offer_plans(
    page: ft.Page,
    db: sqlite3.Connection,
    bus: RefreshBus,
    controller,
    *,
    class_section_id: int,
    src_teacher_id: int,
    src_period: int,
    dst_teacher_id: int,
    dst_period: int,
    host=None,
    reveal=None,
) -> None:
    source_cell = (src_teacher_id, src_period)
    moving = src_teacher_id == dst_teacher_id
    # Say exactly why before searching: period 1 and the Comp/Bio pair are
    # never touched by a suggested plan (FEAT-102).
    reason = lock_reason(db, class_section_id, src_period) or (
        lock_reason(db, class_section_id, dst_period) if moving else None
    )
    if reason:
        page.show_dialog(_message(page, "This period is locked", reason))
        return
    controller.set_provisional(source_cell)

    try:
        if moving:
            # A drop onto the SAME teacher is a pure period change, which is
            # exactly and only what this answers — and unlike the staffing
            # path it takes a target period, so the cell the user dropped on
            # is honoured precisely rather than treated as a hint.
            plans = find_resolution_plans(
                db, class_section_id, src_period, dst_period
            )
        else:
            # src_period, never dst_period: `period` names the column being
            # staffed, and there is no target-period argument to pass one to.
            plans = find_staffing_plans(
                db, class_section_id, src_period, dst_teacher_id
            )
    except ValueError as exc:
        controller.clear_provisional()
        page.show_dialog(_message(page, "Cannot do that", str(exc)))
        return

    if not plans:
        controller.clear_provisional()
        # The two dead ends have different causes, so they are explained
        # differently. Saying "no way to give this to that teacher" after a
        # same-teacher drop describes something the user did not ask for.
        page.show_dialog(
            _message(
                page,
                "No way found",
                (
                    f"No clash-free way to put this period at period "
                    f"{dst_period} was found within eight moves. That period "
                    f"may be locked, may be an extra rather than a regular "
                    f"period for this class, or the week may be too full."
                )
                if moving
                else (
                    "No clash-free way to give this period to that teacher was "
                    "found within eight moves. The period may be locked, or the "
                    "teachers involved may have no room left in the week."
                ),
            )
        )
        return

    teacher_name = _teacher_name(db, dst_teacher_id)
    selected: dict = {}

    def on_plan_selected(index, plan, step_texts) -> None:
        # Deliberately does NOT start the blink. Selecting a plan shows what it
        # would do; the animation used to begin here and cycle every step
        # forever, which left no way to hold one step still and read it against
        # the grid. A step now blinks when it is clicked, and only then.
        selected["plan"] = plan
        selected["texts"] = step_texts
        controller.stop()

    def blink_step(step_index: int, plan, texts) -> None:
        if reveal is not None and _needs_revealing(controller, plan, step_index):
            # The row is filtered out of the grid, so its cells are not in the
            # registry and the blink would have nothing to paint. Clear the
            # filter first; scrolling to the row is the blink's own job.
            reveal()
        controller.start(plan, texts, only=step_index)

    def on_replay(e) -> None:
        if selected.get("plan") is not None:
            controller.start(selected["plan"], selected["texts"])

    def on_close(handed_off: bool) -> None:
        controller.stop()
        if not handed_off:
            # The walkthrough owns the red from here; on commit the grid is
            # rebuilt and every colour goes with it.
            controller.clear_provisional()
            host.hide()

    def on_use(plan) -> None:
        # The walkthrough goes into the SAME panel. Popping a dialog over the
        # grid to approve steps would undo the whole point of docking this.
        controller.stop()
        # The walkthrough rebuilds its own step texts on every approve, so it
        # cannot reuse the chooser's — it hands its live batch to the callback,
        # the same way the chooser does.
        def finish() -> None:
            controller.stop()
            host.hide()

        def on_step_clicked(step_index: int, walk_plan, texts) -> None:
            blink_step(step_index, walk_plan, texts)

        body = build_plan_walkthrough_body(
            page,
            db,
            bus,
            plan,
            on_finish=finish,
            on_step_clicked=on_step_clicked,
        )
        host.show([*body.controls, ft.Row(controls=body.actions)])

    body = build_plan_chooser_body(
        page,
        db,
        bus,
        plans,
        hooks=ChooserHooks(
            plan_label=lambda i, p: f"Plan {chr(65 + i)} — {len(p.steps)} step(s)",
            note=advisory_note(dst_period, teacher_name),
            on_plan_selected=on_plan_selected,
            on_close=on_close,
            extra_actions=(
                ft.TextButton(content="Play all steps", on_click=on_replay),
            ),
            on_use=on_use,
            on_step_clicked=blink_step,
        ),
    )
    host.show([*body.controls, ft.Row(controls=body.actions)])


def _needs_revealing(controller, plan, step_index: int) -> bool:
    """True when this step touches a row the grid is not currently showing.

    The search box filters rows out of the grid entirely, and a filtered-out
    row has no entry in the registry — so the blink would run its full cycle
    painting nothing. Scrolling cannot fix that; only widening the filter can.
    """
    sources, destinations = cells_for_step(plan.steps[step_index])
    return bool((sources | destinations) - set(controller.registry))


def _teacher_name(db: sqlite3.Connection, teacher_id: int) -> str:
    row = db.execute(
        "SELECT short_name FROM teachers WHERE id = ?", (teacher_id,)
    ).fetchone()
    return row[0] if row else str(teacher_id)


def _message(page: ft.Page, title: str, body: str) -> ft.AlertDialog:
    return ft.AlertDialog(
        title=ft.Text(title),
        content=ft.Text(body, size=11),
        actions=[ft.TextButton(content="Close", on_click=lambda e: page.pop_dialog())],
    )
