"""Import screen — audit remediation Stage 0 + Stage 4.

Two imports, both preview-then-apply (CLAUDE.md law 4.3):

  Roster     the school's real teachers, subjects and class-sections,
             replacing the placeholder seed. Refused while a timetable
             exists, because those rows reference the ids being replaced.

  Timetable  the existing Google Sheets / paper timetable, in either the
             long (one row per slot) or wide (teacher grid) shape.

This is the screen that makes the app usable at all: the alternative was
114 Add operations through the Builder to enter a timetable the school
already has written down.

All parsing lives in timetable/importer.py, which is pure and tested; this
file only collects paths, shows what the import would do, and applies it on
an explicit click.
"""

from __future__ import annotations

import csv
import sqlite3
from pathlib import Path

import flet as ft

from timetable.importer import (
    ImportError_,
    apply_roster,
    apply_timetable_import,
    parse_roster,
    parse_timetable_long,
    parse_timetable_wide,
    preview_timetable_import,
)
from timetable.ui.refresh import RefreshBus

_MONO = "Consolas, monospace"


def _file_row(
    page: ft.Page, label: str
) -> tuple[ft.Control, ft.TextField, ft.FilePicker]:
    """A path field with a Browse button. The field stays editable — pasting
    a path is often faster than navigating to it.

    FilePicker is a *Service* in Flet 0.86, not a Control. Constructing it is
    all that is required: BaseControl.__post_init__ calls init(), and
    Service.init() registers the instance with the current page. Adding it to
    page.overlay instead — as this function first did — hands the client a
    service where it expects a control, and it renders a full-height orange
    "Unknown Control: FilePicker" placeholder across the window.

    pick_files() is async and RETURNS the chosen files; there is no on_result
    event on this class. The handler must therefore be a coroutine and await
    it, or the call just builds a coroutine nobody runs and no dialog opens.
    """
    field = ft.TextField(label=label, expand=True)
    picker = ft.FilePicker()

    async def on_browse(e) -> None:
        files = await picker.pick_files(
            dialog_title=f"Choose {label}",
            allow_multiple=False,
            file_type=ft.FilePickerFileType.CUSTOM,
            allowed_extensions=["csv"],
        )
        if files:
            field.value = files[0].path
            page.update()

    row = ft.Row(
        controls=[
            field,
            ft.TextButton(content="Browse…", on_click=on_browse),
        ]
    )
    return row, field, picker


def _report(lines: list[str], *, error: bool = False) -> ft.Control:
    return ft.Column(
        tight=True,
        controls=[
            ft.Text(
                line,
                size=11,
                font_family=_MONO,
                color=ft.Colors.ERROR if error else None,
            )
            for line in lines
        ],
    )


def build_import_screen(
    page: ft.Page, db: sqlite3.Connection, bus: RefreshBus
) -> ft.Control:
    # ---------------- roster ----------------
    # ServiceRegistry.unregister_services() drops services by refcount, so
    # every picker needs a reference that outlives this function; they are
    # parked on the returned Column's `data` at the bottom of this builder.
    pickers: list[ft.FilePicker] = []
    teachers_row, teachers_field, teachers_picker = _file_row(page, "teachers.csv")
    subjects_row, subjects_field, subjects_picker = _file_row(page, "subjects.csv")
    classes_row, classes_field, classes_picker = _file_row(page, "classes.csv")
    pickers += [teachers_picker, subjects_picker, classes_picker]
    roster_output = ft.Column(tight=True)
    roster_state: dict = {"parsed": None}

    def on_check_roster(e) -> None:
        paths = (teachers_field.value, subjects_field.value, classes_field.value)
        if not all(paths):
            roster_output.controls = [
                _report(["Choose all three files first."], error=True)
            ]
            page.update()
            return
        try:
            roster = parse_roster(*paths)
        except ImportError_ as exc:
            roster_state["parsed"] = None
            roster_output.controls = [_report([str(exc)], error=True)]
            page.update()
            return
        roster_state["parsed"] = roster
        summary = [
            f"{len(roster.teachers)} teachers, {len(roster.subjects)} subjects, "
            f"{len(roster.class_sections)} class-sections.",
            f"A complete timetable would be {roster.expected_total} slots.",
        ]
        roster_output.controls = [_report(summary)]
        if roster.problems:
            roster_output.controls.append(
                _report(
                    [f"{len(roster.problems)} problem(s) to fix:"] + roster.problems,
                    error=True,
                )
            )
        page.update()

    def on_apply_roster(e) -> None:
        roster = roster_state.get("parsed")
        if roster is None:
            roster_output.controls = [_report(["Check the files first."], error=True)]
            page.update()
            return
        try:
            apply_roster(db, roster)
        except ImportError_ as exc:
            roster_output.controls = [_report([str(exc)], error=True)]
            page.update()
            return
        roster_output.controls = [
            _report(["Roster imported. The placeholder data is gone."])
        ]
        bus.notify()

    # ---------------- timetable ----------------
    timetable_row, timetable_field, timetable_picker = _file_row(
        page, "Timetable file (.csv)"
    )
    pickers.append(timetable_picker)
    shape_group = ft.RadioGroup(
        value="long",
        content=ft.Row(
            controls=[
                ft.Radio(value="long", label="One row per slot"),
                ft.Radio(value="wide", label="Teacher grid"),
            ]
        ),
    )
    timetable_output = ft.Column(tight=True)
    timetable_state: dict = {"parsed": None}

    def on_check_timetable(e) -> None:
        path = timetable_field.value
        if not path:
            timetable_output.controls = [_report(["Choose a file first."], error=True)]
            page.update()
            return
        parser = (
            parse_timetable_long if shape_group.value == "long" else parse_timetable_wide
        )
        try:
            parsed = parser(db, path)
        except ImportError_ as exc:
            timetable_state["parsed"] = None
            timetable_output.controls = [_report([str(exc)], error=True)]
            page.update()
            return
        timetable_state["parsed"] = parsed
        timetable_output.controls = [_report(preview_timetable_import(db, parsed))]
        if parsed.problems:
            shown = parsed.problems[:25]
            more = len(parsed.problems) - len(shown)
            timetable_output.controls.append(
                _report(
                    [f"{len(parsed.problems)} row(s) could not be read:"]
                    + shown
                    + ([f"…and {more} more."] if more else []),
                    error=True,
                )
            )
        page.update()

    def on_apply_timetable(e) -> None:
        parsed = timetable_state.get("parsed")
        if parsed is None:
            timetable_output.controls = [
                _report(["Check the file first."], error=True)
            ]
            page.update()
            return
        try:
            written = apply_timetable_import(db, parsed)
        except (ImportError_, sqlite3.Error) as exc:
            timetable_output.controls = [_report([str(exc)], error=True)]
            page.update()
            return
        timetable_output.controls = [
            _report(
                [
                    f"Imported {written} slots.",
                    "Check the Validation tab for anything that needs attention.",
                ]
            )
        ]
        bus.notify()

    def on_make_templates(e) -> None:
        # Next to the database, which is where the user's own data already
        # lives and the one directory guaranteed to be writable.
        target = Path(
            db.execute("PRAGMA database_list").fetchall()[0][2] or "."
        ).parent / "roster_templates"
        try:
            written = write_roster_templates(target)
        except OSError as exc:
            roster_output.controls = [_report([f"Could not write: {exc}"], error=True)]
            page.update()
            return
        teachers_field.value = str(target / "teachers.csv")
        subjects_field.value = str(target / "subjects.csv")
        classes_field.value = str(target / "classes.csv")
        roster_output.controls = [
            _report(
                ["Wrote blank templates — fill them in, then Check files:"]
                + [str(p) for p in written]
            )
        ]
        page.update()

    format_help = ft.ExpansionTile(
        title=ft.Text("What should the file look like?"),
        controls=[
            ft.Text(
                "One row per slot — columns: class_section, day, period, "
                "teacher, subject\n"
                "  6-A,Mon,1,Bilal,English\n"
                "  6-A,Tue,1,Bilal,English\n"
                "\n"
                "Teacher grid — columns: teacher, P1..P7; each cell "
                '"Subject Class", with the (1,2,3) day-suffix when it is not '
                "the whole week\n"
                '  Bilal,"Eng 6-A","Isl 6-B(1,2,3)"\n'
                "\n"
                "Days accept 1-5 or Mon..Fri. Teachers and subjects match on "
                "either their full name or their short name, so the "
                "abbreviations already in your sheet will resolve.\n"
                "Anything that cannot be matched is listed with its line "
                "number, and nothing is written until you fix it.",
                size=11,
                font_family=_MONO,
            )
        ],
    )

    screen = ft.Column(
        scroll=ft.ScrollMode.AUTO,
        controls=[
            ft.Text("Import the existing timetable", weight=ft.FontWeight.BOLD),
            ft.Text(
                "The school already has a timetable. Load it here rather than "
                "re-entering it by hand.",
                size=11,
            ),
            format_help,
            timetable_row,
            shape_group,
            ft.Row(
                controls=[
                    ft.ElevatedButton(content="Check file", on_click=on_check_timetable),
                    ft.ElevatedButton(content="Import", on_click=on_apply_timetable),
                ]
            ),
            timetable_output,
            ft.Divider(),
            ft.Text("Import the roster", weight=ft.FontWeight.BOLD),
            ft.Text(
                "Replaces the teachers, subjects and class-sections wholesale. "
                "Only possible while the timetable is empty — otherwise every "
                "assignment would be orphaned.",
                size=11,
            ),
            ft.Row(
                controls=[
                    ft.TextButton(
                        content="Create blank template files…",
                        on_click=on_make_templates,
                    )
                ]
            ),
            teachers_row,
            subjects_row,
            classes_row,
            ft.Row(
                controls=[
                    ft.ElevatedButton(content="Check files", on_click=on_check_roster),
                    ft.ElevatedButton(
                        content="Replace roster", on_click=on_apply_roster
                    ),
                ]
            ),
            roster_output,
        ],
    )
    # Keeps the four FilePicker services strongly referenced for as long as
    # this screen is in the control tree; see the note where `pickers` is
    # declared. `data` is BaseControl's own free-form slot, so this costs
    # nothing and travels with the screen.
    screen.data = pickers
    return screen


def write_roster_templates(directory: str | Path) -> list[Path]:
    """Write correctly-headed CSVs the user can fill in from their own records
    — the fastest path from "I have the real data" to "it is loaded".

    Written through csv.writer rather than string formatting: a real teacher
    name like "Mr. Muhammad Bilal, C/Ins" contains a comma, and a hand-built
    line would silently produce a malformed file that the importer then
    rejects for reasons that look like the user's fault.
    """
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    written = []
    for name, header, examples in (
        (
            "teachers.csv",
            ["full_name", "short_name", "designation", "target_periods"],
            [
                ["Mr. Muhammad Bilal, C/Ins", "Bilal", "CST", "27"],
                ["Ms. Example Teacher", "Example", "TGT", "25"],
            ],
        ),
        (
            "subjects.csv",
            ["canonical_name", "short_form"],
            [["English", "Eng"], ["Pakistan Studies", "P.St"]],
        ),
        (
            "classes.csv",
            ["name", "grade", "section", "capacity", "extras"],
            [
                ["6-A", "6", "A", "7", "0"],
                ["4-A", "4", "A", "6", "1"],
                ["1", "1", "", "5", "2"],
            ],
        ),
    ):
        path = directory / name
        with path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(header)
            writer.writerows(examples)
        written.append(path)
    return written
