"""Chain-move UI (docs/specs/FEAT-055.md §2.2, rewritten by FEAT-090).

Req 5's core case: shifting a period into an occupied slot displaces its
occupant, relocating that one displaces another, and a chain of clashes
erupts until it resolves.

FEAT-090 changed both the unit and the shape of this screen:

  the unit    a regular subject is taught by one teacher for the WHOLE WEEK,
              so period 4 of a class is five rows that move together. The
              old flow moved one day, which quietly fragmented the subject
              across two periods and passed validation.
  the shape   the user is shown complete, written plans FIRST — usually
              several — and approves them a step at a time, with nothing
              written until the last step and an undo afterwards.

An extra period is not part of any of that: it is one day's slack and simply
goes to a teacher who is free then, which is `open_extra_period_flow`.

The per-day guided cascade (FEAT-044) is kept as "resolve it myself".
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from typing import Callable, Optional

import flet as ft

from timetable.models import VIOLATION_DOUBLE_BOOKED_CELL, VIOLATION_TEACHER_CLASH
from timetable.operations import (
    LockedCellError,
    MoveSession,
    approve_next_step,
    cancel_move_session,
    cancel_plan,
    commit_move_session,
    commit_plan,
    open_pending_session,
    open_plan_session,
    reassign,
    resolve_displaced_slot,
    start_move,
    step_back,
    teachers_free_at,
    undo_change,
)
from timetable.resolver import (
    describe_plan,
    find_resolution_plans,
    load_weekly_slots,
    lock_reason,
)
from timetable.solver import auto_resolve_move
from timetable.ui.pickers import (
    DAY_NAMES,
    class_section_name,
    day_options,
    describe_cell,
    period_options,
    teacher_options_for_period,
)
from timetable.ui.refresh import RefreshBus
from timetable.views import DAYS, PERIODS, compute_move_cell_color

_COLOR_MAP = {
    "yellow": ft.Colors.YELLOW_200,
    "red": ft.Colors.RED_200,
    "grey": ft.Colors.GREY_300,
}


def build_chain_move_grid(move_session: MoveSession) -> ft.Control:
    """docs/specs/FEAT-055.md §2.2. Every cell of the moving row's own
    class-section, coloured by compute_move_cell_color: yellow = staged
    change, red = unresolved displacement, grey = untouched."""
    rows = []
    for day in DAYS:
        cells = [
            ft.Container(
                content=ft.Text(DAY_NAMES[day], size=11, weight=ft.FontWeight.BOLD),
                width=44,
                height=34,
                alignment=ft.Alignment.CENTER_LEFT,
            )
        ]
        for period in PERIODS:
            color = compute_move_cell_color(move_session, day, period)
            cells.append(
                ft.Container(
                    content=ft.Text(f"P{period}", size=11),
                    width=44,
                    height=34,
                    alignment=ft.Alignment.CENTER,
                    bgcolor=_COLOR_MAP.get(color),
                    border=ft.Border.all(1, ft.Colors.OUTLINE_VARIANT),
                )
            )
        rows.append(ft.Row(controls=cells, spacing=2))
    return ft.Column(controls=rows, spacing=2)


def build_chain_move_dialog(
    page: ft.Page,
    db: sqlite3.Connection,
    bus: RefreshBus,
    assignment_id: int,
    target_day: int,
    target_period: int,
) -> ft.AlertDialog | None:
    """Opens the cascade and returns the dialog driving it, or None if the
    move was refused outright (a locked cell), in which case the caller has
    already been told why."""
    try:
        session = start_move(db, assignment_id, target_day, target_period)
    except (LockedCellError, ValueError) as exc:
        page.show_dialog(
            ft.AlertDialog(
                title=ft.Text("Cannot start this move"),
                content=ft.Text(str(exc)),
                actions=[
                    ft.TextButton(content="Close", on_click=lambda e: page.pop_dialog())
                ],
            )
        )
        return None

    grid_area = ft.Column(controls=[build_chain_move_grid(session)])
    status_text = ft.Text("")
    resolve_day_dd = ft.Dropdown(label="Move it to day", options=day_options())
    resolve_period_dd = ft.Dropdown(label="Period", options=period_options())
    resolve_row = ft.Row(controls=[resolve_day_dd, resolve_period_dd])
    resolve_button = ft.ElevatedButton(content="Place displaced period")
    commit_button = ft.ElevatedButton(content="Commit all changes")

    dialog = ft.AlertDialog(title=ft.Text("Move period — resolving clashes"))

    def refresh() -> None:
        grid_area.controls = [build_chain_move_grid(session)]
        pending = session.pending_displacement is not None
        commit_button.disabled = pending
        resolve_row.visible = pending
        resolve_button.visible = pending
        if pending:
            row = db.execute(
                "SELECT a.class_section_id, a.day, a.period, t.full_name, "
                "       COALESCE(s.canonical_name, a.custom_subject, '') "
                "FROM assignments a JOIN teachers t ON t.id = a.teacher_id "
                "LEFT JOIN subjects s ON s.id = a.subject_id WHERE a.id = ?",
                (session.pending_displacement,),
            ).fetchone()
            if row:
                cs_id, d, p, teacher, subject = row
                status_text.value = (
                    f"{subject} / {teacher} was in {describe_cell(db, cs_id, d, p)} "
                    f"and needs a new slot."
                )
            else:
                status_text.value = "A period was displaced and needs a new slot."
        else:
            status_text.value = "No clashes outstanding — ready to commit."
        page.update()

    def on_resolve(e) -> None:
        if not (resolve_day_dd.value and resolve_period_dd.value):
            status_text.value = "Pick a day and a period for the displaced period."
            page.update()
            return
        try:
            resolve_displaced_slot(
                session, int(resolve_day_dd.value), int(resolve_period_dd.value)
            )
        except (LockedCellError, ValueError) as exc:
            status_text.value = f"Error: {exc}"
            page.update()
            return
        resolve_day_dd.value = None
        resolve_period_dd.value = None
        refresh()

    def on_commit(e) -> None:
        commit_move_session(session)
        page.pop_dialog()
        bus.notify()

    def on_cancel(e) -> None:
        # Law 4.3: cancel must leave the DB exactly as it was.
        cancel_move_session(session)
        page.pop_dialog()
        bus.notify()

    resolve_button.on_click = on_resolve
    commit_button.on_click = on_commit

    dialog.content = ft.Column(
        tight=True,
        controls=[
            ft.Text(
                "Yellow = staged move · Red = still clashing · Grey = untouched",
                size=11,
            ),
            grid_area,
            status_text,
            resolve_row,
            resolve_button,
        ],
    )
    dialog.actions = [
        ft.TextButton(content="Cancel", on_click=on_cancel),
        commit_button,
    ]
    refresh()
    return dialog


def open_move_flow(
    page: ft.Page,
    db: sqlite3.Connection,
    bus: RefreshBus,
    assignment_id: int,
    class_section_id: int,
    day: int,
    period: int,
) -> None:
    """Entry point used by the Class Editor.

    Which flow you get depends on what kind of period was clicked, because
    they are genuinely different problems (FEAT-090.md §1):

      regular  a whole-week column. Moving it sets off the chain of clashes,
               so the resolver proposes complete plans to choose from.
      extra    a single day's tukra. No chain — it simply goes to a teacher
               whose that period is vacant.
    """
    row = db.execute(
        "SELECT slot_type FROM assignments WHERE id = ?", (assignment_id,)
    ).fetchone()
    if row is not None and row[0] == "regular":
        open_weekly_move_flow(page, db, bus, class_section_id, period)
        return
    open_extra_period_flow(page, db, bus, assignment_id, class_section_id, day, period)


def open_weekly_move_flow(
    page: ft.Page,
    db: sqlite3.Connection,
    bus: RefreshBus,
    class_section_id: int,
    period: int,
) -> None:
    """Move a regular subject to another period — all five days together."""
    slots = load_weekly_slots(db)
    slot = slots.get((class_section_id, period))
    if slot is None:
        page.show_dialog(
            _message_dialog(page, "Not a weekly period", "This period has no regular subject to move.")
        )
        return

    reason = lock_reason(db, class_section_id, period)
    if reason:
        # Period 1 and the Comp/Bio pair are never moved by a plan (FEAT-102).
        page.show_dialog(_message_dialog(page, "This period is locked", reason))
        return

    class_name = class_section_name(db, class_section_id)
    first_day_id = db.execute(
        "SELECT id FROM assignments WHERE class_section_id = ? AND period = ? "
        "ORDER BY day LIMIT 1",
        (class_section_id, period),
    ).fetchone()[0]
    # A locked period is never a destination either, so it is not offered.
    targets = sorted(
        p
        for (cs, p), other in slots.items()
        if cs == class_section_id and p != period and not other.protected
    )
    period_dd = ft.Dropdown(
        label="Move to period",
        options=[ft.dropdown.Option(key=str(p), text=f"Period {p}") for p in targets],
        value=str(targets[0]) if targets else None,
    )
    status_text = ft.Text("", size=11)

    def on_find(e) -> None:
        if not period_dd.value:
            status_text.value = "Pick a period."
            page.update()
            return
        target_period = int(period_dd.value)
        status_text.value = "Working out the ways this can be done…"
        page.update()
        plans = find_resolution_plans(db, class_section_id, period, target_period)
        if not plans:
            status_text.value = (
                "No clash-free way to do that was found within eight moves. "
                "Plans never move period 1 or the 9th/10th Comp/Bio pair, and "
                "the teachers involved may have no room left in the week. "
                "You can still steer it by hand, one day at a time."
            )
            manual_button.visible = True
            page.update()
            return
        page.pop_dialog()
        page.show_dialog(build_plan_chooser_dialog(page, db, bus, plans))

    def on_manual(e) -> None:
        """The escape hatch, and the honest label for it: FEAT-044's cascade
        moves ONE day, so it can leave a subject split across two periods.
        That is occasionally what is wanted and is never what the resolver
        does on its own."""
        page.pop_dialog()
        open_manual_move_flow(
            page, db, bus, first_day_id, class_section_id, 1, period
        )

    manual_button = ft.TextButton(
        content="Move a single day instead", on_click=on_manual, visible=False
    )

    page.show_dialog(
        ft.AlertDialog(
            title=ft.Text(f"Move {class_name} · period {period} (all 5 days)"),
            content=ft.Column(
                tight=True,
                controls=[
                    ft.Text(
                        _describe_slot(db, slot),
                        size=11,
                    ),
                    ft.Text(
                        "A regular subject is taught the whole week, so all five "
                        "days move together.",
                        size=11,
                        italic=True,
                    ),
                    period_dd,
                    status_text,
                ],
            ),
            actions=[
                ft.TextButton(content="Cancel", on_click=lambda e: page.pop_dialog()),
                manual_button,
                ft.ElevatedButton(content="Show me the ways", on_click=on_find),
            ],
        )
    )


def _describe_slot(db: sqlite3.Connection, slot) -> str:
    teachers = dict(db.execute("SELECT id, short_name FROM teachers"))
    subjects = dict(db.execute("SELECT id, short_form FROM subjects"))
    return " / ".join(
        f"{subjects.get(part.subject_id, 'extra')} ({teachers.get(part.teacher_id, '?')})"
        for part in slot.parts
    )


def _message_dialog(page: ft.Page, title: str, body: str) -> ft.AlertDialog:
    return ft.AlertDialog(
        title=ft.Text(title),
        content=ft.Text(body, size=11),
        actions=[ft.TextButton(content="Close", on_click=lambda e: page.pop_dialog())],
    )


def _as_step_link(text: ft.Text, index: int, on_click) -> ft.Control:
    """Wrap a step's sentence so clicking it blinks that step's cells.

    The `ft.Text` stays the child and is handed to the blink unchanged: the
    controller mutates `value`/`weight`/`color` on those very objects
    (blink.py `_highlight`/`_restore`), so wrapping rather than replacing keeps
    that seam untouched.

    With no handler the container is inert and renders as it always did — the
    Class Editor's dialogs have no grid to blink against.
    """
    if on_click is None:
        return text
    # Only colour a line that has no colour of its own. The walkthrough already
    # spends colour on ✓ done / ▶ current / · pending, and overwriting that
    # would trade the more useful signal for the less useful one.
    if text.color is None:
        text.color = ft.Colors.PRIMARY
    container = ft.Container(
        content=text,
        on_click=lambda e, i=index: on_click(i),
        ink=True,
        padding=ft.Padding.symmetric(horizontal=4, vertical=2),
        border_radius=4,
        tooltip="Show this step on the grid",
    )
    return container


def _mark_selected_step(links: list, selected: int) -> None:
    """Tint the clicked step and clear the others.

    The blink bolds and un-bolds the sentence every 400 ms, so the text alone
    cannot say which step is selected — during the off-phase it looks like
    every other line. The tint is on the container, which the blink never
    touches.
    """
    for index, link in enumerate(links):
        if isinstance(link, ft.Container):
            link.bgcolor = (
                ft.Colors.SECONDARY_CONTAINER if index == selected else None
            )


@dataclass
class PlanBody:
    """A plan's controls and buttons, with no container around them.

    The Grid tab renders these into a docked panel beside the timetable; the
    Class Editor puts the same objects into an AlertDialog. An overlay is
    always drawn above the page, so a dialog could never let the grid and the
    plan be seen at once (FEAT-094 §1) — separating the two is what lets one
    flow serve both places.
    """

    controls: list
    actions: list
    on_dismiss: object = None


@dataclass(frozen=True)
class ChooserHooks:
    """Optional seams on the plan chooser — docs/specs/FEAT-092.md §3.1.

    Carried as one dataclass rather than five keyword arguments so the seam is
    named in a single place, and so a caller that passes nothing (the move flow
    and the staffing flow both do) provably gets the dialog exactly as it was.

    plan_label        replace the radio label; the drop flow reads "Plan A".
    note              a sentence for the top of the dialog, re-evaluated per
                      selection because it describes the SELECTED plan. May
                      return None, which renders nothing.
    on_plan_selected  (index, plan, step_texts) at build and on every change.
                      The Texts are rebuilt each selection, so they are handed
                      over each time rather than once.
    on_close          True when handing off to the walkthrough, False when the
                      user cancelled or dismissed. Lets a caller undo whatever
                      it painted before opening this.
    extra_actions     appended to the action row (the drop flow's Replay).
    on_use            take over "Use this plan" entirely. The Grid tab swaps
                      the walkthrough into its own panel; without it the
                      chooser opens the walkthrough dialog as it always has.
    on_step_clicked   (step_index, plan, step_texts) when a step's sentence
                      is clicked. The texts go with it for the same reason
                      on_plan_selected carries them: they are rebuilt on every
                      selection, so a caller holding an older batch would be
                      colouring widgets nothing renders.
                      Supplying it is what turns the steps into links; without
                      it they are plain text, which is right for the Class
                      Editor's dialogs — they have no grid to blink against.
    """

    plan_label: Optional[Callable[[int, object], str]] = None
    note: Optional[Callable[[object], Optional[str]]] = None
    on_plan_selected: Optional[Callable[[int, object, list], None]] = None
    on_close: Optional[Callable[[bool], None]] = None
    extra_actions: tuple = field(default_factory=tuple)
    on_use: Optional[Callable[[object], None]] = None
    on_step_clicked: Optional[Callable[[int, object, list], None]] = None


def build_plan_chooser_dialog(
    page: ft.Page,
    db: sqlite3.Connection,
    bus: RefreshBus,
    plans,
    describe_cost=None,
    *,
    hooks: Optional[ChooserHooks] = None,
) -> ft.AlertDialog:
    """The chooser, in a dialog — what the Class Editor's flows use."""
    body = build_plan_chooser_body(page, db, bus, plans, describe_cost, hooks=hooks)
    dialog = ft.AlertDialog(
        title=ft.Text("Ways to resolve this"),
        content=ft.Column(
            tight=True, scroll=ft.ScrollMode.AUTO, controls=body.controls
        ),
        actions=body.actions,
    )
    if body.on_dismiss is not None:
        # Escape and a scrim tap have to tear down exactly as Cancel does, or
        # the caller keeps whatever it painted before opening this.
        dialog.on_dismiss = body.on_dismiss
    return dialog


def build_plan_chooser_body(
    page: ft.Page,
    db: sqlite3.Connection,
    bus: RefreshBus,
    plans,
    describe_cost=None,
    *,
    hooks: Optional[ChooserHooks] = None,
) -> PlanBody:
    """The written plan the user asked for: every way of doing it, each with
    its full list of steps, before anything is written.

    `describe_cost` is an optional (db, plan) -> str|None used by the
    staffing flow to state what a plan costs each teacher's workload. A pure
    period move cannot change anybody's total, so the move flow passes
    nothing and the line simply does not appear.

    `hooks` is FEAT-092's seam; with none, this renders exactly what it always
    did.
    """
    detail = ft.Column(tight=True)
    note_text = ft.Text("", size=11, visible=False)

    def label_for(index: int, plan) -> str:
        if hooks is not None and hooks.plan_label is not None:
            return hooks.plan_label(index, plan)
        return (
            f"Option {index + 1} — {len(plan.steps)} periods move, "
            f"{len(plan.teachers_touched)} teachers, "
            f"{len(plan.class_sections_touched)} classes"
        )

    choice = ft.RadioGroup(
        value="0",
        content=ft.Column(
            tight=True,
            controls=[
                ft.Radio(value=str(index), label=label_for(index, plan))
                for index, plan in enumerate(plans)
            ],
        ),
    )

    def show_detail() -> None:
        index = int(choice.value or 0)
        plan = plans[index]
        # Kept as their own list: the blink highlights these controls, and
        # show_detail rebuilds them on every selection, so a caller that held
        # on to an earlier batch would be colouring widgets nothing renders.
        step_texts = [
            ft.Text(f"{n}. {line}", size=11)
            for n, line in enumerate(describe_plan(db, plan), start=1)
        ]
        clicked = (
            hooks.on_step_clicked if hooks is not None else None
        )

        def on_step(step_index: int, plan=plan, texts=step_texts) -> None:
            _mark_selected_step(links, step_index)
            clicked(step_index, plan, texts)
            page.update()

        links = [
            _as_step_link(text, index, on_step if clicked else None)
            for index, text in enumerate(step_texts)
        ]
        detail.controls = [
            ft.Text(
                "Step by step:" if not clicked else "Step by step — click one "
                "to see it on the grid:",
                weight=ft.FontWeight.BOLD,
                size=11,
            ),
            *links,
        ]
        cost = describe_cost(db, plan) if describe_cost else None
        if cost:
            detail.controls.append(ft.Divider())
            detail.controls.append(
                ft.Text(f"Teaching load: {cost}", size=11, italic=True)
            )
        note = hooks.note(plan) if hooks is not None and hooks.note else None
        note_text.value = note or ""
        note_text.visible = bool(note)
        if hooks is not None and hooks.on_plan_selected is not None:
            hooks.on_plan_selected(index, plan, step_texts)

    def on_choice(e) -> None:
        show_detail()
        page.update()

    choice.on_change = on_choice
    show_detail()

    def close(handed_off: bool) -> None:
        if hooks is not None and hooks.on_close is not None:
            hooks.on_close(handed_off)

    def on_use(e) -> None:
        plan = plans[int(choice.value or 0)]
        close(True)
        if hooks is not None and hooks.on_use is not None:
            hooks.on_use(plan)
            return
        page.pop_dialog()
        page.show_dialog(build_plan_walkthrough_dialog(page, db, bus, plan))

    def on_cancel(e) -> None:
        close(False)
        page.pop_dialog()

    return PlanBody(
        controls=[
            note_text,
            ft.Text(
                "Nothing is saved until you approve the final step.",
                size=11,
                italic=True,
            ),
            choice,
            ft.Divider(),
            detail,
        ],
        actions=[
            ft.TextButton(content="Cancel", on_click=on_cancel),
            *(hooks.extra_actions if hooks is not None else ()),
            ft.ElevatedButton(content="Use this plan", on_click=on_use),
        ],
        on_dismiss=(lambda e: close(False)) if hooks is not None else None,
    )


def build_plan_walkthrough_dialog(
    page: ft.Page, db: sqlite3.Connection, bus: RefreshBus, plan
) -> ft.AlertDialog:
    """The walkthrough, in a dialog — what the Class Editor's flows use."""
    body = build_plan_walkthrough_body(page, db, bus, plan)
    return ft.AlertDialog(
        title=ft.Text("Approve each step"),
        content=ft.Column(tight=True, controls=body.controls),
        actions=body.actions,
    )


def build_plan_walkthrough_body(
    page: ft.Page,
    db: sqlite3.Connection,
    bus: RefreshBus,
    plan,
    on_finish=None,
    *,
    on_step_clicked=None,
) -> PlanBody:
    """One step at a time. Every approved step is staged, not written; the
    single atomic commit happens only when the last one is approved.

    `on_finish` lets a host (the Grid tab's panel) close itself when the plan
    is committed or cancelled. The dialog form does not pass one: popping the
    dialog is already its own teardown.

    `on_step_clicked` makes the steps links here too — this is the screen where
    the user actually commits, so being able to re-check which two slots a step
    touches before approving it matters more here than in the chooser. Safe
    mid-walkthrough: approved steps are staged, not committed, and `bus.notify`
    only fires at commit, so the grid is never rebuilt under a running blink.
    """
    session = open_plan_session(db, plan)
    lines = describe_plan(db, plan)
    body = ft.Column(tight=True, scroll=ft.ScrollMode.AUTO)
    status_text = ft.Text("", size=11)
    approve_button = ft.ElevatedButton(content="Approve step")
    back_button = ft.TextButton(content="Back")

    def refresh(violations=None) -> None:
        done = len(session.approved)
        step_texts = []
        for index, line in enumerate(lines):
            if index < done:
                mark, colour = "✓", ft.Colors.GREEN
            elif index == done:
                mark, colour = "▶", None
            else:
                mark, colour = "·", ft.Colors.OUTLINE
            step_texts.append(
                ft.Text(f"{mark} {index + 1}. {line}", size=11, color=colour)
            )

        # Rebuilt on every approve/back, so the links are re-wrapped with them;
        # a batch held from an earlier refresh would be colouring dead controls.
        def on_step(step_index: int, texts=step_texts) -> None:
            _mark_selected_step(links, step_index)
            on_step_clicked(step_index, plan, texts)
            page.update()

        links = [
            _as_step_link(text, index, on_step if on_step_clicked else None)
            for index, text in enumerate(step_texts)
        ]
        body.controls = links
        outstanding = [
            v
            for v in (violations or [])
            if v.kind in (VIOLATION_TEACHER_CLASH, VIOLATION_DOUBLE_BOOKED_CELL)
        ]
        if session.remaining:
            status_text.value = (
                f"{done} of {len(lines)} approved · nothing saved yet"
                + (f" · {len(outstanding)} clash(es) still to clear" if outstanding else "")
            )
            approve_button.content = (
                "Approve step" if len(session.remaining) > 1 else "Approve & save"
            )
        else:
            status_text.value = "All steps approved."
        back_button.disabled = not session.approved

    def finish() -> None:
        if on_finish is not None:
            on_finish()
        else:
            page.pop_dialog()

    def on_approve(e) -> None:
        last = len(session.remaining) == 1
        violations = approve_next_step(session)
        if last:
            batch_id = commit_plan(session, description=lines[0])
            finish()
            bus.notify()
            page.show_dialog(build_saved_dialog(page, db, bus, batch_id, len(lines)))
            return
        refresh(violations)
        page.update()

    def on_back(e) -> None:
        refresh(step_back(session))
        page.update()

    def on_cancel(e) -> None:
        cancel_plan(session)
        finish()
        bus.notify()

    approve_button.on_click = on_approve
    back_button.on_click = on_back
    refresh()
    return PlanBody(
        controls=[body, ft.Divider(), status_text],
        actions=[
            ft.TextButton(content="Cancel", on_click=on_cancel),
            back_button,
            approve_button,
        ],
    )


def build_saved_dialog(
    page: ft.Page, db: sqlite3.Connection, bus: RefreshBus, batch_id: int, moves: int
) -> ft.AlertDialog:
    """The undo offered at the moment it is most likely to be wanted."""

    def on_undo(e) -> None:
        undo_change(db, batch_id)
        page.pop_dialog()
        bus.notify()

    return ft.AlertDialog(
        title=ft.Text("Saved"),
        content=ft.Text(
            f"{moves} periods moved. You can put this back at any time from "
            f"Undo / History.",
            size=11,
        ),
        actions=[
            ft.TextButton(content="Undo this change", on_click=on_undo),
            ft.ElevatedButton(content="Done", on_click=lambda e: page.pop_dialog()),
        ],
    )


def open_extra_period_flow(
    page: ft.Page,
    db: sqlite3.Connection,
    bus: RefreshBus,
    assignment_id: int,
    class_section_id: int,
    day: int,
    period: int,
) -> None:
    """An extra period is one day's slack, not part of any chain — it goes to
    whoever is free at that day and period (FEAT-090.md §4).

    The pickers used to list every teacher, free or not, which is precisely
    the fact the user needed and could not see.
    """
    # The busy-teacher branch here was unreachable: the comprehension
    # filtered to free teachers first, so the "busy with ..." text it built
    # could never be shown. FEAT-091 lifted the availability logic into
    # pickers.teacher_options_for_period, which both callers now share —
    # this one filtering busy teachers out, the staffing flow keeping them.
    options = teacher_options_for_period(db, period, day=day, free_only=True)
    free_ids = teachers_free_at(db, day, period)
    total = db.execute(
        "SELECT COUNT(*) FROM teachers WHERE id != 0 AND active = 1"
    ).fetchone()[0]
    teacher_dd = ft.Dropdown(
        label="Give this period to",
        options=options,
        value=options[0].key if options else None,
    )
    status_text = ft.Text(
        f"{len(free_ids)} of {total} teachers are free on "
        f"{DAY_NAMES.get(day, day)} period {period}.",
        size=11,
    )

    def on_assign(e) -> None:
        if not teacher_dd.value:
            status_text.value = "Nobody is free at that time."
            page.update()
            return
        reassign(db, assignment_id, teacher_id=int(teacher_dd.value))
        page.pop_dialog()
        bus.notify()

    page.show_dialog(
        ft.AlertDialog(
            title=ft.Text(f"Extra period · {describe_cell(db, class_section_id, day, period)}"),
            content=ft.Column(tight=True, controls=[teacher_dd, status_text]),
            actions=[
                ft.TextButton(content="Cancel", on_click=lambda e: page.pop_dialog()),
                ft.ElevatedButton(content="Assign", on_click=on_assign),
            ],
        )
    )


def open_manual_move_flow(
    page: ft.Page,
    db: sqlite3.Connection,
    bus: RefreshBus,
    assignment_id: int,
    class_section_id: int,
    day: int,
    period: int,
) -> None:
    """The original per-day cascade, kept as 'resolve it myself'."""
    day_dd = ft.Dropdown(label="Move to day", options=day_options())
    period_dd = ft.Dropdown(label="Move to period", options=period_options())
    status_text = ft.Text("")

    def _target() -> tuple[int, int] | None:
        if not (day_dd.value and period_dd.value):
            status_text.value = "Pick a day and a period."
            page.update()
            return None
        target = (int(day_dd.value), int(period_dd.value))
        if target == (day, period):
            status_text.value = "That is where it already is."
            page.update()
            return None
        return target

    def on_go(e) -> None:
        target = _target()
        if target is None:
            return
        page.pop_dialog()
        dialog = build_chain_move_dialog(page, db, bus, assignment_id, *target)
        if dialog is not None:
            page.show_dialog(dialog)

    def on_auto(e) -> None:
        """Req 5's second resolution mode: let the solver find the whole
        chain, then approve or reject it in one click (FEAT-061)."""
        target = _target()
        if target is None:
            return
        status_text.value = "Working out the shortest chain…"
        page.update()
        try:
            result = auto_resolve_move(db, assignment_id, *target)
        except (RuntimeError, ValueError) as exc:
            status_text.value = str(exc)
            page.update()
            return
        if not result.feasible:
            status_text.value = (
                "No clash-free arrangement exists for that move. "
                "Try 'Resolve by hand' to steer it yourself."
            )
            page.update()
            return
        page.pop_dialog()
        page.show_dialog(build_auto_resolve_dialog(page, db, bus, result))

    page.show_dialog(
        ft.AlertDialog(
            title=ft.Text(f"Move {describe_cell(db, class_section_id, day, period)}"),
            content=ft.Column(
                tight=True, controls=[day_dd, period_dd, status_text]
            ),
            actions=[
                ft.TextButton(content="Cancel", on_click=lambda e: page.pop_dialog()),
                ft.TextButton(content="Resolve by hand", on_click=on_go),
                ft.ElevatedButton(content="Resolve automatically", on_click=on_auto),
            ],
        )
    )


def build_auto_resolve_dialog(
    page: ft.Page, db: sqlite3.Connection, bus: RefreshBus, result
) -> ft.AlertDialog:
    """FEAT-061.md §2.2. The solver's plan, shown in full before anything is
    written, applied through the same PendingSession machinery Mode A uses so
    there is exactly one commit path."""
    lines: list[ft.Control] = [
        ft.Text(
            f"{len(result.proposed_moves)} period(s) would move:",
            weight=ft.FontWeight.BOLD,
        )
    ]
    for aid, new_day, new_period in result.proposed_moves:
        row = db.execute(
            "SELECT a.class_section_id, a.day, a.period, t.short_name, "
            "       COALESCE(s.short_form, a.custom_short, '') "
            "FROM assignments a JOIN teachers t ON t.id = a.teacher_id "
            "LEFT JOIN subjects s ON s.id = a.subject_id WHERE a.id = ?",
            (aid,),
        ).fetchone()
        if row is None:
            continue
        cs_id, old_day, old_period, teacher, subject = row
        lines.append(
            ft.Text(
                f"{subject}/{teacher}: {DAY_NAMES.get(old_day, old_day)} "
                f"P{old_period} → {DAY_NAMES.get(new_day, new_day)} P{new_period}",
                size=11,
            )
        )
    status_text = ft.Text("")
    dialog = ft.AlertDialog(title=ft.Text("Proposed resolution"))

    def on_apply(e) -> None:
        session = open_pending_session(db)
        try:
            for aid, new_day, new_period in result.proposed_moves:
                session.stage(aid, day=new_day, period=new_period)
        except ValueError as exc:
            session.cancel()
            status_text.value = f"Error: {exc}"
            page.update()
            return
        session.commit()
        page.pop_dialog()
        bus.notify()

    dialog.content = ft.Column(tight=True, scroll=ft.ScrollMode.AUTO, controls=lines + [status_text])
    dialog.actions = [
        ft.TextButton(content="Reject", on_click=lambda e: page.pop_dialog()),
        ft.ElevatedButton(content="Apply plan", on_click=on_apply),
    ]
    return dialog
