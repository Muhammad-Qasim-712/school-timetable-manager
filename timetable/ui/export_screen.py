"""Export tab — docs/specs/FEAT-098.md §8.

Replaces the AppBar's "Export All" button, which produced twelve files every
time with no choice at all. Two export surfaces with different behaviour is the
confusion the user already reported about the grid, so there is now exactly
one.

Nothing here decides how a document looks or what a shape contains; it collects
a selection and hands it to `exports.export_selected`.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path

import flet as ft

from timetable.exports import EXPORTS_DIR, export_selected
from timetable.ui.refresh import RefreshBus

# Label per output type, in the order the user reads them.
_TYPES: list[tuple[str, str]] = [
    ("concise_teacher", "Teacher-wise concise"),
    ("concise_class", "Class-wise concise"),
    ("detailed_class", "Detailed by class"),
    ("detailed_teacher", "Detailed by teacher"),
    ("diary", "Diary (who teaches what, per class)"),
]

_FORMATS: list[tuple[str, str]] = [
    ("pdf", "PDF"),
    ("xlsx", "Excel"),
    ("csv", "CSV"),
]


def _default_session(today: date | None = None) -> str:
    """A sensible pre-fill, editable. The school year is taken to start in
    August, which is when this school's does; the field exists precisely so a
    guess that is wrong can be corrected."""
    today = today or date.today()
    start = today.year if today.month >= 8 else today.year - 1
    return f"{start}-{str(start + 1)[-2:]}"


def build_export_screen(
    page: ft.Page,
    db: sqlite3.Connection,
    bus: RefreshBus,
    output_dir: Path | None = None,
) -> ft.Control:
    """docs/specs/FEAT-098.md §8."""
    out = output_dir or EXPORTS_DIR
    status_text = ft.Text("", size=11)

    session_field = ft.TextField(
        label="Academic session",
        value=_default_session(),
        width=200,
        helper="Printed at the top of the concise timetables",
    )

    # on_change is correct for Checkbox and RadioGroup; the on_select rule is
    # ft.Dropdown-only (CLAUDE.md §8).
    boxes = {
        kind: ft.Checkbox(label=label, value=True) for kind, label in _TYPES
    }
    format_group = ft.RadioGroup(
        value="pdf",
        content=ft.Column(
            tight=True,
            controls=[ft.Radio(value=key, label=label) for key, label in _FORMATS],
        ),
    )

    def on_export(e) -> None:
        kinds = [kind for kind, box in boxes.items() if box.value]
        try:
            written = export_selected(
                db,
                Path(out),
                kinds,
                [format_group.value],
                session=(session_field.value or "").strip(),
            )
        except ValueError as exc:
            status_text.value = str(exc)
            page.update()
            return
        names = ", ".join(sorted(p.name for p in written.values()))
        status_text.value = f"Wrote {len(written)} file(s) to {out}: {names}"
        page.update()

    return ft.Column(
        expand=True,
        scroll=ft.ScrollMode.AUTO,
        controls=[
            ft.Text("Export timetables", weight=ft.FontWeight.BOLD),
            session_field,
            ft.Divider(),
            ft.Row(
                vertical_alignment=ft.CrossAxisAlignment.START,
                controls=[
                    ft.Column(
                        tight=True,
                        controls=[
                            ft.Text("Which timetables?", weight=ft.FontWeight.BOLD),
                            *boxes.values(),
                        ],
                    ),
                    ft.Column(
                        tight=True,
                        controls=[
                            ft.Text("Which format?", weight=ft.FontWeight.BOLD),
                            format_group,
                        ],
                    ),
                ],
            ),
            ft.ElevatedButton(content="Export", on_click=on_export),
            status_text,
        ],
    )
