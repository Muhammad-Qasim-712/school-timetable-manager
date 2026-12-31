"""Undo / History — docs/specs/FEAT-097.md §11, superseding FEAT-090 §3.

Every change to the timetable is journalled now, not only committed plans:
recording happens in triggers on `assignments`, so the list covers the
builder, cell edits, extras, splits, blocks, teacher removal and imports as
well as the planner.

**Rollback is strict LIFO.** Only the newest un-undone action can be reversed.
That is deliberately narrower than what this screen used to offer — every batch
had its own Undo button, in any order — and it is what makes a pop provably
safe: each one returns the database to a state that was previously valid, so no
rollback needs a validation gate of its own.

The list is read from `action_log`; the timetable is never reconstructed from
it (CLAUDE.md law 4.1).
"""

from __future__ import annotations

import sqlite3

import flet as ft

from timetable.operations import (
    list_actions,
    rollback_blocked_reason,
    rollback_last_action,
)
from timetable.ui.refresh import RefreshBus


def _top_action_id_or_none(db: sqlite3.Connection):
    """The action a LIFO pop would take, or None.

    Not `list_actions(db, limit=1)`: the newest ROW may already be undone, in
    which case the top of the stack is further down the list.
    """
    return next((a.action_id for a in list_actions(db) if a.is_top), None)


def build_history_dialog(
    page: ft.Page, db: sqlite3.Connection, bus: RefreshBus
) -> ft.AlertDialog:
    body = ft.Column(tight=True, scroll=ft.ScrollMode.AUTO)
    status_text = ft.Text("", size=11)
    dialog = ft.AlertDialog(title=ft.Text("Undo / History"))

    def rebuild() -> None:
        actions = list_actions(db)
        if not actions:
            body.controls = [
                ft.Text("No changes have been recorded yet.", size=11, italic=True)
            ]
            return
        blocked = rollback_blocked_reason(db)
        rows: list[ft.Control] = []
        for action in actions:
            roll_button = ft.TextButton(content="Roll back")
            # Strict LIFO: only the top of the stack, and only when nothing has
            # been written outside the history since it (FEAT-097 §4.3).
            roll_button.disabled = not action.is_top or blocked is not None

            # `expected` is bound per row rather than closed over the loop
            # variable. Only the top row's button is enabled, so today every
            # handler would pop the same action anyway — but a handler that
            # silently means "whatever action is newest when you click me" is
            # the wrong thing to leave behind a strict-LIFO stack.
            def on_roll(e, expected: int = action.action_id) -> None:
                try:
                    if expected != _top_action_id_or_none(db):
                        raise ValueError(
                            "The history moved on since this screen was drawn. "
                            "Reopen it and try again."
                        )
                    rollback_last_action(db)
                except ValueError as exc:
                    status_text.value = str(exc)
                else:
                    status_text.value = "Rolled back."
                    bus.notify()
                rebuild()
                page.update()

            roll_button.on_click = on_roll
            rows.append(
                ft.Row(
                    controls=[
                        ft.Column(
                            tight=True,
                            expand=True,
                            controls=[
                                ft.Text(
                                    action.description,
                                    size=11,
                                    color=ft.Colors.OUTLINE if action.undone else None,
                                ),
                                ft.Text(
                                    f"{action.committed_at} · "
                                    f"{action.step_count} change(s)"
                                    + (" · already rolled back" if action.undone else ""),
                                    size=10,
                                    color=ft.Colors.OUTLINE,
                                ),
                            ],
                        ),
                        roll_button,
                    ]
                )
            )
        if blocked is not None:
            rows.append(ft.Divider())
            rows.append(ft.Text(blocked, size=11, italic=True))
        body.controls = rows

    rebuild()
    dialog.content = ft.Column(tight=True, controls=[body, status_text])
    dialog.actions = [
        ft.TextButton(content="Close", on_click=lambda e: page.pop_dialog())
    ]
    return dialog


def build_history_button(
    page: ft.Page, db: sqlite3.Connection, bus: RefreshBus
) -> ft.Control:
    """App-bar action, so undo is reachable from anywhere rather than only
    from the dialog that happened to create the change."""

    def on_click(e) -> None:
        page.show_dialog(build_history_dialog(page, db, bus))

    return ft.TextButton(content="Undo / History", on_click=on_click)
