"""Shared canonical-id dropdowns — audit remediation Stage 3.

CLAUDE.md law 4.4 allows exactly one kind of free text in the whole app (a
tukra's custom_subject/custom_short); teachers, subjects, classes, days and
periods are all canonical and must be *picked*. The option builders were
being copy-pasted into builder.py, cell_edit.py and elective_editor.py, and
the screens that had no copy fell back to TextFields asking the user to type
raw database ids. One module, imported everywhere, removes both problems.
"""

from __future__ import annotations

import sqlite3
from typing import Callable, Optional, Union

import flet as ft

from timetable.operations import list_class_subjects
from timetable.views import DAYS, PERIODS

DAY_NAMES = {1: "Mon", 2: "Tue", 3: "Wed", 4: "Thu", 5: "Fri"}


def teacher_options(
    db: sqlite3.Connection, *, active_only: bool = True, include_unassigned: bool = False
) -> list[ft.dropdown.Option]:
    """Teachers as dropdown options. `include_unassigned` exposes the id-0
    sentinel, which is a legitimate assignment target only where a slot is
    deliberately being orphaned (CLAUDE.md §7), never in the builder."""
    clause = "WHERE active = 1" if active_only else "WHERE 1=1"
    if not include_unassigned:
        clause += " AND id != 0"
    rows = db.execute(
        f"SELECT id, full_name FROM teachers {clause} ORDER BY full_name"
    ).fetchall()
    return [ft.dropdown.Option(key=str(tid), text=name) for tid, name in rows]


def subject_options(
    db: sqlite3.Connection,
    *,
    class_section_id: Optional[int] = None,
    include_all: bool = False,
) -> list[ft.dropdown.Option]:
    """docs/specs/FEAT-096.md §4. Subjects as dropdown options.

    With no `class_section_id` this is what it always was: all subjects. Naming
    a class narrows it to that class's own — except in the one case that would
    otherwise be a dead end.

    **The filter is a default, not a cage.** A class whose timetable has not
    been built yet teaches nothing, so filtering would offer an empty dropdown
    and make starting a timetable impossible — which is precisely what the
    Builder is for. An empty derived set therefore falls back to the full list,
    silently, because there is no "this class's subjects" to honour yet.
    `include_all` is the deliberate escape: it is how a class gains a subject it
    has never taught, and how a class that lost a column entirely gets it back.
    """
    rows = None
    if class_section_id is not None and not include_all:
        rows = list_class_subjects(db, class_section_id)
    if not rows:
        rows = db.execute(
            "SELECT id, canonical_name FROM subjects ORDER BY canonical_name"
        ).fetchall()
    return [ft.dropdown.Option(key=str(sid), text=name) for sid, name in rows]


def subject_picker(
    db: sqlite3.Connection,
    class_section_id: Union[int, None, Callable[[], Optional[int]]] = None,
    *,
    page: Optional[ft.Page] = None,
    show_all: bool = False,
    label: str = "Subject",
    value: Optional[str] = None,
) -> tuple[ft.Dropdown, ft.Checkbox]:
    """docs/specs/FEAT-100.md §3. A class-filtered subject dropdown and the
    checkbox that widens it to every subject.

    FEAT-096 §4.1 specified this pair and only half of it was built: the
    `include_all` escape has existed in `subject_options` ever since and no
    screen ever passed it, which left the filter a cage after all. A class
    cannot be taught a subject it has never been taught — the school adding
    Computer Science to the primary classes is exactly that case, and there
    was no way through it.

    Returns both controls so the caller decides the layout; put them together
    or the checkbox explains nothing.

    `class_section_id` may be a callable for screens whose class is chosen in
    another dropdown and can change while this one lives — the Builder is the
    case. It is then resolved on every rebuild rather than captured once.
    Calling `checkbox.on_change(None)` rebuilds the options from the current
    class and the current checkbox state, which is what such a screen wants
    when its class changes.

    `page` is what makes the checkbox *work*. Rewriting `dropdown.options`
    changes the model and repaints nothing; Flet needs to be told. Every other
    dynamic dropdown in this app is refreshed from the bus, and app.py
    subscribes `page.update` last so the repaint follows — a dialog's own
    checkbox is outside that path and has to ask. Without it the list silently
    stays as it was, which is indistinguishable from the feature not existing
    (and was: the first cut of FEAT-100 shipped exactly that).

    `show_all` opens the picker already widened, for the one dialog whose
    whole purpose is giving a class a subject it has never been taught.
    """

    def _section() -> Optional[int]:
        return class_section_id() if callable(class_section_id) else class_section_id

    dropdown = ft.Dropdown(
        label=label,
        value=value,
        options=subject_options(
            db, class_section_id=_section(), include_all=show_all
        ),
    )

    def on_toggle(_event: object) -> None:
        chosen = dropdown.value
        dropdown.options = subject_options(
            db, class_section_id=_section(), include_all=checkbox.value
        )
        # Keep the selection when it survives the switch; narrowing back to
        # the class's own subjects can legitimately drop it.
        keys = {option.key for option in dropdown.options}
        dropdown.value = chosen if chosen in keys else None
        if page is not None:
            page.update()

    # ft.Checkbox is one of the controls that really does take on_change —
    # ft.Dropdown is not (CLAUDE.md §8).
    checkbox = ft.Checkbox(
        label="Show all subjects", value=show_all, on_change=on_toggle
    )
    return dropdown, checkbox


def class_section_options(db: sqlite3.Connection) -> list[ft.dropdown.Option]:
    rows = db.execute(
        "SELECT id, name FROM class_sections ORDER BY grade + 0, name"
    ).fetchall()
    return [ft.dropdown.Option(key=str(cid), text=name) for cid, name in rows]


def day_options() -> list[ft.dropdown.Option]:
    """Replaces the 'Day (1-5)' TextFields the specs' own docstrings claimed
    were dropdowns."""
    return [ft.dropdown.Option(key=str(d), text=DAY_NAMES[d]) for d in DAYS]


def period_options() -> list[ft.dropdown.Option]:
    return [ft.dropdown.Option(key=str(p), text=f"Period {p}") for p in PERIODS]


def teacher_name(db: sqlite3.Connection, teacher_id: int) -> str:
    row = db.execute(
        "SELECT full_name FROM teachers WHERE id = ?", (teacher_id,)
    ).fetchone()
    return row[0] if row else f"teacher {teacher_id}"


def class_section_name(db: sqlite3.Connection, class_section_id: int) -> str:
    row = db.execute(
        "SELECT name FROM class_sections WHERE id = ?", (class_section_id,)
    ).fetchone()
    return row[0] if row else f"class {class_section_id}"


def describe_cell(db: sqlite3.Connection, class_section_id: int, day: int, period: int) -> str:
    """'6-A · Mon · Period 3' — the human coordinates of a slot, used as the
    title of every cell-scoped dialog so the user always knows which of the
    630 they are editing."""
    return (
        f"{class_section_name(db, class_section_id)} · "
        f"{DAY_NAMES.get(day, day)} · Period {period}"
    )


def teacher_options_for_period(
    db: sqlite3.Connection,
    period: int,
    *,
    day: Optional[int] = None,
    free_only: bool = False,
) -> list[ft.dropdown.Option]:
    """Teachers, each labelled with whether they are free at this period.

    The availability fact is the one the pickers never showed, and it is
    what the user needs before choosing anyone. Two callers want it
    differently and both are right:

    - an extra period is one day's slack, so it passes `day` and
      `free_only=True` — a teacher who is busy simply cannot take it;
    - a staffing change passes neither, because it spans the whole week AND
      because a busy teacher is the *interesting* case there: a plan can
      clear them, so filtering them out would hide the feature.
    """
    days = [day] if day is not None else list(DAYS)
    busy_where: dict[int, set[str]] = {}
    marks = ",".join("?" * len(days))
    for teacher_id, name in db.execute(
        "SELECT DISTINCT a.teacher_id, cs.name FROM assignments a "
        "JOIN class_sections cs ON cs.id = a.class_section_id "
        f"WHERE a.period = ? AND a.day IN ({marks})",
        (period, *days),
    ):
        busy_where.setdefault(teacher_id, set()).add(name)

    options = []
    for teacher_id, full_name, short_name in db.execute(
        "SELECT id, full_name, short_name FROM teachers "
        "WHERE id != 0 AND active = 1 ORDER BY full_name"
    ):
        where = busy_where.get(teacher_id)
        if where and free_only:
            continue
        text = (
            f"{full_name} — busy: {', '.join(sorted(where))}"
            if where
            else f"{full_name} ({short_name})"
        )
        options.append(ft.dropdown.Option(key=str(teacher_id), text=text))
    return options
