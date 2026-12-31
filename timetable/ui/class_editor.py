"""Editable class grid — audit remediation Stages 2-4.

The FEAT-050 grid renders compress_days output: display-oriented, one cell
per (row, period) spanning up to five days. That is the right shape for the
four export formats and the wrong shape for editing — which is why every
click there has to ask "which day?" first, and why 60 of the 630 slots (the
tukry) had no reachable surface at all.

This screen is the editing counterpart: one class-section, days down the
side, periods across the top, one cell per (day, period) — exactly the
grain of the assignments table (CLAUDE.md law 4.6). Every slot of the 630
is therefore directly clickable, extras included, and every mutation P4
already built and tested becomes reachable from the cell it applies to:

    empty cell  → place_assignment (regular) · fill_tukra (extra)
    filled cell → reassign · remove_assignment · rename_tukra
                  · set_split_regular · start_move

No raw ids are typed anywhere. The cell supplies class_section_id, day and
period; teacher and subject come from canonical-id dropdowns (law 4.4). The
only free text is a tukra's label and short form, which is the one place
law 4.4 permits it.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Optional

import flet as ft

from timetable.operations import (
    SplitPart,
    clear_tukra,
    fill_tukra,
    find_unpaired_comp_bio,
    list_mergeable_columns,
    list_open_tukry,
    list_orphaned_columns,
    merge_extras_into_regular,
    pair_comp_bio,
    place_assignment,
    preview_merge_extras,
    preview_pair_comp_bio,
    preview_set_class_teacher,
    preview_unassign_column,
    preview_unmerge_regular,
    remove_assignment,
    rename_tukra,
    set_class_teacher,
    set_split_regular,
    teachers_free_at,
    unassign_column,
    unmerge_regular_into_extras,
)
from timetable.models import (
    VIOLATION_COUNT_OVER,
    VIOLATION_COUNT_UNDER,
    VIOLATION_OPEN_SLOT,
)
from timetable.validation import group_violations_by_kind
from timetable.ui import staffing
from timetable.ui.cell_edit import build_reassign_dialog
from timetable.ui.pickers import (
    DAY_NAMES,
    class_section_name,
    class_section_options,
    describe_cell,
    subject_picker,
    teacher_options,
)
from timetable.ui.refresh import RefreshBus
from timetable.views import (
    DAYS,
    PERIODS,
    _elective_pair_text,
    _fetch_subjects_by_id,
    _fetch_teachers_by_id,
)

_EMPTY_BORDER = ft.Border.all(1, ft.Colors.OUTLINE_VARIANT)
_CELL_WIDTH = 108
_CELL_HEIGHT = 46


@dataclass(frozen=True)
class _Cell:
    """One (day, period) slot of one class-section, already rendered."""

    assignment_id: Optional[int]
    label: str
    slot_type: Optional[str]
    group_type: Optional[str]
    has_custom_label: bool


def _load_cells(db: sqlite3.Connection, class_section_id: int) -> dict[tuple[int, int], _Cell]:
    """One query for the whole class. Reads the assignments table directly
    rather than going through generate_class_view, because this screen needs
    the *uncompressed* per-day grain that view deliberately collapses."""
    rows = db.execute(
        "SELECT a.id, a.day, a.period, a.slot_type, a.group_type, "
        "       a.custom_subject, a.custom_short, s.short_form, t.short_name, "
        "       a.block_id "
        "FROM assignments a "
        "LEFT JOIN subjects s ON s.id = a.subject_id "
        "JOIN teachers t ON t.id = a.teacher_id "
        "WHERE a.class_section_id = ?",
        (class_section_id,),
    ).fetchall()
    subjects_by_id = teachers_by_id = None
    cells: dict[tuple[int, int], _Cell] = {}
    for (
        assignment_id,
        day,
        period,
        slot_type,
        group_type,
        custom_subject,
        custom_short,
        short_form,
        teacher_short,
        block_id,
    ) in rows:
        subject_label = custom_short or custom_subject or short_form or "?"
        label = f"{subject_label}/{teacher_short}"
        if block_id is not None:
            # The Comp/Bio pair is both subjects for both sections (half of
            # each in each room), so both sections show the pair (FEAT-102).
            if subjects_by_id is None:
                subjects_by_id = _fetch_subjects_by_id(db)
                teachers_by_id = _fetch_teachers_by_id(db)
            label = _elective_pair_text(db, block_id, subjects_by_id, teachers_by_id)
        cells[(day, period)] = _Cell(
            assignment_id=assignment_id,
            label=label,
            slot_type=slot_type,
            group_type=group_type,
            has_custom_label=custom_subject is not None,
        )
    return cells


@dataclass(frozen=True)
class DayQuota:
    """How many of a day's slots are spoken for. capacity regular + extras
    tukra always equals the 7 periods, so a day is complete exactly when
    both are met — the arithmetic CLAUDE.md law 5 forbids hard-coding."""

    capacity: int
    extras: int
    regular_used: int
    tukra_used: int

    @property
    def regular_full(self) -> bool:
        return self.regular_used >= self.capacity

    @property
    def extras_full(self) -> bool:
        return self.tukra_used >= self.extras


def day_quota(db: sqlite3.Connection, class_section_id: int, day: int) -> DayQuota:
    capacity, extras = db.execute(
        "SELECT capacity, extras FROM class_sections WHERE id = ?", (class_section_id,)
    ).fetchone()
    counts = dict(
        db.execute(
            "SELECT slot_type, COUNT(*) FROM assignments "
            "WHERE class_section_id = ? AND day = ? GROUP BY slot_type",
            (class_section_id, day),
        ).fetchall()
    )
    return DayQuota(
        capacity=capacity,
        extras=extras,
        regular_used=counts.get("regular", 0),
        tukra_used=counts.get("tukra", 0),
    )


def _cell_color(cell: Optional[_Cell]) -> Optional[str]:
    if cell is None:
        return None
    if cell.group_type == "elective_block":
        return ft.Colors.BLUE_100
    if cell.slot_type == "tukra":
        return ft.Colors.AMBER_100
    return ft.Colors.GREEN_50


# ---------------------------------------------------------------------------
# Filling an empty cell — the path that reaches the 60 tukry
# ---------------------------------------------------------------------------


def build_fill_dialog(
    page: ft.Page,
    db: sqlite3.Connection,
    bus: RefreshBus,
    class_section_id: int,
    day: int,
    period: int,
) -> ft.AlertDialog:
    """Empty cell → a filled one. Offers 'Regular' and 'Extra (tukra)' and
    lets the day's own quota decide which are still legal, so the user can
    never overfill a day past capacity and can always reach the extras that
    auto_place_weekly structurally refused to touch."""
    quota = day_quota(db, class_section_id, day)

    teacher_dd = ft.Dropdown(label="Teacher", options=teacher_options(db))
    subject_dd, subject_show_all = subject_picker(db, class_section_id, page=page)
    label_field = ft.TextField(label="Extra period name (e.g. Writing Skill)")
    short_field = ft.TextField(label="Short form (auto-suggested; editable)")
    status_text = ft.Text("")

    slot_type_group = ft.RadioGroup(
        value="regular" if not quota.regular_full else "tukra",
        content=ft.Row(
            controls=[
                ft.Radio(value="regular", label="Regular", disabled=quota.regular_full),
                ft.Radio(
                    value="tukra",
                    label="Extra (tukra)",
                    disabled=quota.extras == 0 or quota.extras_full,
                ),
            ]
        ),
    )
    tukra_source_group = ft.RadioGroup(
        value="custom",
        content=ft.Row(
            controls=[
                ft.Radio(value="custom", label="Custom name"),
                ft.Radio(value="subject", label="Re-teach a subject"),
            ]
        ),
    )

    def sync_visibility() -> None:
        is_tukra = slot_type_group.value == "tukra"
        use_subject = tukra_source_group.value == "subject"
        tukra_source_group.visible = is_tukra
        label_field.visible = is_tukra and not use_subject
        short_field.visible = is_tukra and not use_subject
        subject_dd.visible = (not is_tukra) or use_subject
        subject_show_all.visible = subject_dd.visible
        page.update()

    def on_label_change(e) -> None:
        # Req 10: the short form is auto-suggested but stays editable, so
        # only overwrite while the user has not typed their own.
        if not short_field.value:
            short_field.value = (label_field.value or "")[:12]
        page.update()

    slot_type_group.on_change = lambda e: sync_visibility()
    tukra_source_group.on_change = lambda e: sync_visibility()
    label_field.on_change = on_label_change

    dialog = ft.AlertDialog(
        title=ft.Text(f"Fill {describe_cell(db, class_section_id, day, period)}")
    )

    def on_place(e) -> None:
        if not teacher_dd.value:
            status_text.value = "Pick a teacher first."
            page.update()
            return
        teacher_id = int(teacher_dd.value)
        try:
            if slot_type_group.value == "regular":
                if not subject_dd.value:
                    status_text.value = "Pick a subject first."
                    page.update()
                    return
                place_assignment(
                    db, class_section_id, day, period, teacher_id, int(subject_dd.value)
                )
            elif tukra_source_group.value == "subject":
                if not subject_dd.value:
                    status_text.value = "Pick a subject to re-teach."
                    page.update()
                    return
                fill_tukra(
                    db,
                    class_section_id,
                    day,
                    period,
                    teacher_id,
                    subject_id=int(subject_dd.value),
                )
            else:
                if not label_field.value:
                    status_text.value = "Name the extra period first."
                    page.update()
                    return
                fill_tukra(
                    db,
                    class_section_id,
                    day,
                    period,
                    teacher_id,
                    label=label_field.value,
                )
                if short_field.value:
                    row = db.execute(
                        "SELECT id FROM assignments WHERE class_section_id = ? "
                        "AND day = ? AND period = ?",
                        (class_section_id, day, period),
                    ).fetchone()
                    rename_tukra(db, row[0], short=short_field.value)
        except ValueError as exc:
            status_text.value = f"Error: {exc}"
            page.update()
            return
        page.pop_dialog()
        bus.notify()

    quota_line = (
        f"Regular {quota.regular_used}/{quota.capacity}"
        f" · Extras {quota.tukra_used}/{quota.extras}"
    )
    dialog.content = ft.Column(
        tight=True,
        controls=[
            ft.Text(quota_line),
            slot_type_group,
            tukra_source_group,
            teacher_dd,
            subject_dd,
            subject_show_all,
            label_field,
            short_field,
            status_text,
        ],
    )
    dialog.actions = [
        ft.TextButton(content="Cancel", on_click=lambda e: page.pop_dialog()),
        ft.ElevatedButton(content="Place", on_click=on_place),
    ]
    sync_visibility()
    return dialog


# ---------------------------------------------------------------------------
# Split-regular — Req 12a, previously unreachable
# ---------------------------------------------------------------------------


def build_split_regular_dialog(
    page: ft.Page,
    db: sqlite3.Connection,
    bus: RefreshBus,
    class_section_id: int,
    period: int,
) -> ft.AlertDialog:
    """Req 12a / FEAT-043: two or three teachers sharing ONE weekly regular
    slot by splitting the days (the real P.St/Zulfiqar(1,2,3) +
    TJQ/Haroon(4,5) case). set_split_regular is period-scoped — it rewrites
    all five days of this period at once — so this dialog is too. A part
    with no days ticked is simply left out, which is how the same form
    serves both two-way and three-way splits."""
    status_text = ft.Text("")

    def make_part_row(index: int, optional: bool) -> tuple[ft.Control, dict]:
        day_boxes = {
            d: ft.Checkbox(label=DAY_NAMES[d], value=False) for d in DAYS
        }
        teacher_dd = ft.Dropdown(label="Teacher", options=teacher_options(db))
        subject_dd, subject_show_all = subject_picker(db, class_section_id, page=page)
        title = f"Part {index}" + (" (optional)" if optional else "")
        control = ft.Column(
            tight=True,
            controls=[
                ft.Text(title, weight=ft.FontWeight.BOLD),
                ft.Row(controls=list(day_boxes.values())),
                teacher_dd,
                subject_dd,
                subject_show_all,
                ft.Divider(),
            ],
        )
        return control, {
            "days": day_boxes,
            "teacher": teacher_dd,
            "subject": subject_dd,
        }

    part_controls = []
    part_fields = []
    for i in (1, 2, 3):
        control, fields = make_part_row(i, optional=i == 3)
        part_controls.append(control)
        part_fields.append(fields)

    dialog = ft.AlertDialog(title=ft.Text("Split this period across the week"))

    def on_apply(e) -> None:
        parts: list[SplitPart] = []
        for fields in part_fields:
            days = frozenset(d for d, box in fields["days"].items() if box.value)
            if not days:
                continue
            if not (fields["teacher"].value and fields["subject"].value):
                status_text.value = "Every part with days ticked needs a teacher and a subject."
                page.update()
                return
            parts.append(
                SplitPart(
                    days=days,
                    teacher_id=int(fields["teacher"].value),
                    subject_id=int(fields["subject"].value),
                )
            )
        try:
            set_split_regular(db, class_section_id, period, parts)
        except ValueError as exc:
            # The 5-day partition rule (no gap, no overlap) is enforced in
            # operations.py before any write; surface its message verbatim.
            status_text.value = f"Error: {exc}"
            page.update()
            return
        page.pop_dialog()
        bus.notify()

    dialog.content = ft.Column(
        tight=True,
        scroll=ft.ScrollMode.AUTO,
        controls=[
            ft.Text(
                "The parts together must cover Mon–Fri exactly once — "
                "no gap, no overlap. This replaces the regular rows on all "
                "five days of this period."
            ),
            *part_controls,
            status_text,
        ],
    )
    dialog.actions = [
        ft.TextButton(content="Cancel", on_click=lambda e: page.pop_dialog()),
        ft.ElevatedButton(content="Apply split", on_click=on_apply),
    ]
    return dialog


# ---------------------------------------------------------------------------
# Acting on a filled cell
# ---------------------------------------------------------------------------


def build_rename_tukra_dialog(
    page: ft.Page, db: sqlite3.Connection, bus: RefreshBus, assignment_id: int
) -> ft.AlertDialog:
    """Req 7: an extra period's name changes with the situation, so renaming
    must be available at any time."""
    current_label, current_short = db.execute(
        "SELECT custom_subject, custom_short FROM assignments WHERE id = ?",
        (assignment_id,),
    ).fetchone()
    label_field = ft.TextField(label="Name", value=current_label or "")
    short_field = ft.TextField(label="Short form", value=current_short or "")
    status_text = ft.Text("")
    dialog = ft.AlertDialog(title=ft.Text("Rename extra period"))

    def on_apply(e) -> None:
        try:
            rename_tukra(
                db,
                assignment_id,
                label=label_field.value or None,
                short=short_field.value or None,
            )
        except ValueError as exc:
            status_text.value = f"Error: {exc}"
            page.update()
            return
        page.pop_dialog()
        bus.notify()

    dialog.content = ft.Column(tight=True, controls=[label_field, short_field, status_text])
    dialog.actions = [
        ft.TextButton(content="Cancel", on_click=lambda e: page.pop_dialog()),
        ft.ElevatedButton(content="Save", on_click=on_apply),
    ]
    return dialog


def build_unassign_dialog(
    page: ft.Page,
    db: sqlite3.Connection,
    bus: RefreshBus,
    class_section_id: int,
    period: int,
) -> ft.AlertDialog:
    """Take the subject off whoever teaches it — the whole week, not one day.

    Deliberately separate from "Delete (leave the slot open)", which removes
    the rows. Here the class KEEPS the subject and loses only the teacher,
    which is what a staffing change actually is: 10-A still owes Biology at
    period 4, it just has nobody to teach it (FEAT-091 §2).

    The dialog also names what this class already has unstaffed, because
    creating the third open period in a class is a different decision from
    creating the first, and nothing else on this screen would say so.
    """
    status_text = ft.Text("", size=11)
    dialog = ft.AlertDialog(title=ft.Text("Unassign the teacher"))
    confirm_button = ft.TextButton(content="Unassign for the whole week")

    body: list[ft.Control] = []
    try:
        violations = preview_unassign_column(db, class_section_id, period)
    except ValueError as exc:
        body.append(ft.Text(f"This period cannot be unassigned: {exc}"))
        confirm_button.disabled = True
    else:
        opened = sum(1 for v in violations if v.kind == VIOLATION_OPEN_SLOT)
        body.append(
            ft.Text(
                f"{class_section_name(db, class_section_id)} period {period} "
                f"keeps its subject on all {len(list(DAYS))} days and will "
                "need a teacher."
            )
        )
        body.append(
            ft.Text(
                f"{opened} open slot(s) will be reported until someone takes it.",
                size=11,
            )
        )
        already = [
            column
            for column in list_orphaned_columns(db, class_section_id)
            if column.period != period
        ]
        if already:
            listed = ", ".join(f"{c.subject_label} (P{c.period})" for c in already)
            body.append(
                ft.Text(
                    f"This class already has {len(already)} unstaffed: {listed}",
                    size=11,
                    color=ft.Colors.ERROR,
                )
            )

    def on_confirm(e) -> None:
        try:
            unassign_column(db, class_section_id, period)
        except ValueError as exc:
            status_text.value = f"Error: {exc}"
            page.update()
            return
        page.pop_dialog()
        bus.notify()

    confirm_button.on_click = on_confirm
    dialog.content = ft.Column(tight=True, controls=[*body, status_text])
    dialog.actions = [
        ft.TextButton(content="Cancel", on_click=lambda e: page.pop_dialog()),
        confirm_button,
    ]
    return dialog


def _teachers_free_all_week(db: sqlite3.Connection, period: int) -> list[int]:
    """Who is free at this period on every one of the five days.

    A weekly subject is one teacher for the whole week, so the intersection is
    the only honest list — offering someone free on four days out of five
    would be offering a clash.
    """
    free = set(teachers_free_at(db, min(DAYS), period))
    for day in DAYS:
        free &= set(teachers_free_at(db, day, period))
    return sorted(free)


def _can_unmerge(db: sqlite3.Connection, class_section_id: int) -> bool:
    """Whether this class could give a weekly subject back to its extras.

    capacity + extras is fixed at the length of the school day, so a class
    already carrying its full allowance of extras has nothing to give.
    """
    row = db.execute(
        "SELECT capacity, extras FROM class_sections WHERE id = ?",
        (class_section_id,),
    ).fetchone()
    return row is not None and row[0] > 5 and row[1] < 2


def build_merge_dialog(
    page: ft.Page,
    db: sqlite3.Connection,
    bus: RefreshBus,
    class_section_id: int,
    period: int,
) -> ft.AlertDialog:
    """docs/specs/FEAT-100.md §6. Turn a whole column of extras into one
    teacher's weekly subject.

    This is how a class gains a subject it has never been taught — the school
    adding Computer Science to the primary classes is the case it was built
    for. The class keeps all seven periods and the school keeps its weekly
    total; what changes is that one of this class's extras stops being slack.

    The period-count drift is shown rather than hidden. Every teacher in this
    school is at exactly their target, so handing five periods to one of them
    necessarily takes five off the others — that is the real cost of the
    decision, and the user settles it in the Teachers tab.
    """
    status_text = ft.Text("", size=11)
    dialog = ft.AlertDialog(title=ft.Text("Make this a weekly subject"))
    confirm_button = ft.TextButton(content="Merge the week")

    body: list[ft.Control] = []
    column = next(
        (
            c
            for c in list_mergeable_columns(db, class_section_id)
            if c.period == period
        ),
        None,
    )
    free = _teachers_free_all_week(db, period)
    subject_dd, show_all = subject_picker(
        db, class_section_id, page=page, show_all=True
    )
    teacher_dd = ft.Dropdown(
        label="Teacher for all five days",
        options=[
            ft.dropdown.Option(key=str(tid), text=name)
            for tid, name in db.execute(
                "SELECT id, full_name FROM teachers WHERE id IN "
                f"({','.join('?' * len(free))}) ORDER BY full_name",
                free,
            ).fetchall()
        ]
        if free
        else [],
    )

    if column is None:
        body.append(
            ft.Text(
                f"Period {period} is not a full column of extra periods, so "
                "there is nothing here to merge."
            )
        )
        confirm_button.disabled = True
    else:
        capacity, extras = db.execute(
            "SELECT capacity, extras FROM class_sections WHERE id = ?",
            (class_section_id,),
        ).fetchone()
        body.append(
            ft.Text(
                f"{class_section_name(db, class_section_id)} period {period} "
                f"is currently {', '.join(column.labels)}."
            )
        )
        body.append(
            ft.Text(
                f"After merging, this class has {capacity + 1} weekly subjects "
                f"and {extras - 1} extra period(s).",
                size=11,
            )
        )
        if extras - 1 == 0:
            body.append(
                ft.Text(
                    "That uses up this class's last extra period — there will "
                    "be no slack left for adjusting teachers' totals.",
                    size=11,
                    color=ft.Colors.ERROR,
                )
            )
        if not free:
            body.append(
                ft.Text(
                    "Nobody is free at this period on all five days. Move "
                    "another subject first to free someone up.",
                    size=11,
                    color=ft.Colors.ERROR,
                )
            )
            confirm_button.disabled = True
        body.append(ft.Row(tight=True, controls=[subject_dd, show_all]))
        body.append(teacher_dd)

    preview_text = ft.Text("", size=11)

    def _chosen() -> Optional[tuple[int, int]]:
        if not teacher_dd.value or not subject_dd.value:
            status_text.value = "Pick a subject and a teacher first."
            page.update()
            return None
        return int(teacher_dd.value), int(subject_dd.value)

    def on_check(e) -> None:
        chosen = _chosen()
        if chosen is None:
            return
        teacher_id, subject_id = chosen
        try:
            violations = preview_merge_extras(
                db, class_section_id, period, teacher_id, subject_id
            )
        except ValueError as exc:
            status_text.value = f"Cannot merge: {exc}"
            page.update()
            return
        grouped = group_violations_by_kind(violations)
        drift = grouped.get(VIOLATION_COUNT_OVER, []) + grouped.get(
            VIOLATION_COUNT_UNDER, []
        )
        blocking = [
            v
            for kind, items in grouped.items()
            if kind not in (VIOLATION_COUNT_OVER, VIOLATION_COUNT_UNDER)
            for v in items
        ]
        lines = []
        if blocking:
            lines.append(f"{len(blocking)} problem(s) this would cause:")
            lines += [f"  • {v.detail}" for v in blocking[:6]]
        else:
            lines.append("No clashes, no holes — the weekly total is unchanged.")
        if drift:
            lines.append(f"{len(drift)} teacher(s) would be off their target:")
            lines += [f"  • {v.detail}" for v in drift[:6]]
        preview_text.value = "\n".join(lines)
        status_text.value = ""
        page.update()

    def on_confirm(e) -> None:
        chosen = _chosen()
        if chosen is None:
            return
        teacher_id, subject_id = chosen
        try:
            merge_extras_into_regular(
                db, class_section_id, period, teacher_id, subject_id
            )
        except ValueError as exc:
            status_text.value = f"Error: {exc}"
            page.update()
            return
        page.pop_dialog()
        bus.notify()

    confirm_button.on_click = on_confirm
    dialog.content = ft.Column(
        tight=True, controls=[*body, preview_text, status_text]
    )
    dialog.actions = [
        ft.TextButton(content="Cancel", on_click=lambda e: page.pop_dialog()),
        ft.TextButton(content="Check", on_click=on_check),
        confirm_button,
    ]
    return dialog


def build_unmerge_dialog(
    page: ft.Page,
    db: sqlite3.Connection,
    bus: RefreshBus,
    class_section_id: int,
    period: int,
) -> ft.AlertDialog:
    """The reverse of a merge: give the class back an extra period.

    The rows keep their subject — an extra may re-teach a regular subject
    (Req 8) — so the column reads the same until the user renames it. What
    changes is that it is slack again.
    """
    status_text = ft.Text("", size=11)
    dialog = ft.AlertDialog(title=ft.Text("Turn back into extra periods"))
    confirm_button = ft.TextButton(content="Turn into extras")

    body: list[ft.Control] = []
    try:
        violations = preview_unmerge_regular(db, class_section_id, period)
    except ValueError as exc:
        body.append(ft.Text(f"This period cannot become extras: {exc}"))
        confirm_button.disabled = True
    else:
        capacity, extras = db.execute(
            "SELECT capacity, extras FROM class_sections WHERE id = ?",
            (class_section_id,),
        ).fetchone()
        body.append(
            ft.Text(
                f"{class_section_name(db, class_section_id)} period {period} "
                f"stops being a weekly subject: {capacity - 1} weekly subjects "
                f"and {extras + 1} extra period(s) afterwards."
            )
        )
        grouped = group_violations_by_kind(violations)
        blocking = [
            v
            for kind, items in grouped.items()
            if kind not in (VIOLATION_COUNT_OVER, VIOLATION_COUNT_UNDER)
            for v in items
        ]
        body.append(
            ft.Text(
                f"{len(blocking)} problem(s) this would cause."
                if blocking
                else "No clashes, no holes — the weekly total is unchanged.",
                size=11,
                color=ft.Colors.ERROR if blocking else None,
            )
        )

    def on_confirm(e) -> None:
        try:
            unmerge_regular_into_extras(db, class_section_id, period)
        except ValueError as exc:
            status_text.value = f"Error: {exc}"
            page.update()
            return
        page.pop_dialog()
        bus.notify()

    confirm_button.on_click = on_confirm
    dialog.content = ft.Column(tight=True, controls=[*body, status_text])
    dialog.actions = [
        ft.TextButton(content="Cancel", on_click=lambda e: page.pop_dialog()),
        confirm_button,
    ]
    return dialog


def build_class_teacher_dialog(
    page: ft.Page,
    db: sqlite3.Connection,
    bus: RefreshBus,
    class_section_id: int,
) -> ft.AlertDialog:
    """Change who holds period 1 — by hand, never by a generated plan.

    Period 1 is the class teacher's, so no plan the app suggests may move or
    restaff it (FEAT-102). Changing a class teacher is still sometimes needed,
    and this is where the user does it: only teachers free at period 1 on all
    five days are offered, so the change cannot create a clash.
    """
    status_text = ft.Text("", size=11)
    confirm_button = ft.TextButton(content="Change class teacher", disabled=True)
    free = set(_teachers_free_all_week(db, 1))
    teacher_dd = ft.Dropdown(
        label="New class teacher (free at period 1 all week)",
        options=[o for o in teacher_options(db) if int(o.key) in free],
    )

    def on_pick(e) -> None:
        try:
            violations = preview_set_class_teacher(
                db, class_section_id, int(teacher_dd.value)
            )
        except ValueError as exc:
            status_text.value = f"Cannot change it: {exc}"
            confirm_button.disabled = True
            page.update()
            return
        blocking = [
            v
            for kind, items in group_violations_by_kind(violations).items()
            if kind not in (VIOLATION_COUNT_OVER, VIOLATION_COUNT_UNDER)
            for v in items
        ]
        status_text.value = (
            f"{len(blocking)} problem(s) this would cause."
            if blocking
            else "No clashes. Each teacher's week changes by five periods."
        )
        confirm_button.disabled = False
        page.update()

    def on_confirm(e) -> None:
        try:
            set_class_teacher(db, class_section_id, int(teacher_dd.value))
        except ValueError as exc:
            status_text.value = f"Error: {exc}"
            page.update()
            return
        page.pop_dialog()
        bus.notify()

    # ft.Dropdown's selection event is on_select, never on_change (CLAUDE.md §8).
    teacher_dd.on_select = on_pick
    confirm_button.on_click = on_confirm
    return ft.AlertDialog(
        title=ft.Text(f"{class_section_name(db, class_section_id)} · class teacher"),
        content=ft.Column(
            tight=True,
            controls=[
                ft.Text(
                    "Period 1 stays the class teacher's period; only who takes "
                    "it changes, on all five days.",
                    size=11,
                ),
                teacher_dd,
                status_text,
            ],
        ),
        actions=[
            ft.TextButton(content="Cancel", on_click=lambda e: page.pop_dialog()),
            confirm_button,
        ],
    )


def _unpaired_here(db: sqlite3.Connection, class_section_id: int, period: int):
    """The unpaired 9th/10th Comp/Bio period this cell belongs to, if any."""
    return next(
        (
            pair
            for pair in find_unpaired_comp_bio(db)
            if pair.period == period
            and class_section_id in (pair.computer_room_id, pair.bio_room_id)
        ),
        None,
    )


def build_pair_comp_bio_dialog(
    page: ft.Page,
    db: sqlite3.Connection,
    bus: RefreshBus,
    pair,
) -> ft.AlertDialog:
    """Record a 9th/10th Computer + Biology period as the split period it is:
    half of each section in the lab, half staying for Biology (FEAT-102)."""
    names = " and ".join(
        class_section_name(db, cs) for cs in (pair.computer_room_id, pair.bio_room_id)
    )
    status_text = ft.Text("", size=11)
    blocking = [
        v
        for kind, items in group_violations_by_kind(
            preview_pair_comp_bio(db, pair)
        ).items()
        if kind not in (VIOLATION_COUNT_OVER, VIOLATION_COUNT_UNDER)
        for v in items
    ]

    def on_confirm(e) -> None:
        try:
            pair_comp_bio(db, pair)
        except ValueError as exc:
            status_text.value = f"Error: {exc}"
            page.update()
            return
        page.pop_dialog()
        bus.notify()

    return ft.AlertDialog(
        title=ft.Text(f"Class {pair.grade} period {pair.period} · Comp/Bio"),
        content=ft.Column(
            tight=True,
            controls=[
                ft.Text(
                    f"{names} will both show Computer AND Biology at period "
                    f"{pair.period}: half of each section goes to the lab, half "
                    "stays for Biology. The pair is then locked, and no "
                    "suggested plan will ever move it."
                ),
                ft.Text(
                    f"{len(blocking)} problem(s) this would cause."
                    if blocking
                    else "No clashes; same teachers, same periods.",
                    size=11,
                    color=ft.Colors.ERROR if blocking else None,
                ),
                status_text,
            ],
        ),
        actions=[
            ft.TextButton(content="Cancel", on_click=lambda e: page.pop_dialog()),
            ft.TextButton(content="Pair them", on_click=on_confirm),
        ],
    )


def build_cell_actions_dialog(
    page: ft.Page,
    db: sqlite3.Connection,
    bus: RefreshBus,
    class_section_id: int,
    day: int,
    period: int,
    cell: _Cell,
    on_start_move,
) -> ft.AlertDialog:
    """Filled cell → every action that applies to it. Replaces the old
    behaviour where a filled cell could only ever be reassigned."""
    status_text = ft.Text("")
    dialog = ft.AlertDialog(
        title=ft.Text(describe_cell(db, class_section_id, day, period))
    )

    def open_replacement(build) -> None:
        page.pop_dialog()
        page.show_dialog(build())

    def on_delete(e) -> None:
        try:
            # An extra goes through FEAT-042's own clear verb, which refuses
            # anything that is not slot_type='tukra' — a guard worth keeping
            # on the path where it applies. Regular slots have no such
            # tukra-specific invariant and use the general remover.
            if cell.slot_type == "tukra":
                clear_tukra(db, cell.assignment_id)
            else:
                remove_assignment(db, cell.assignment_id)
        except ValueError as exc:
            status_text.value = f"Error: {exc}"
            page.update()
            return
        page.pop_dialog()
        bus.notify()

    def on_move(e) -> None:
        page.pop_dialog()
        on_start_move(cell.assignment_id, class_section_id, day, period)

    def on_change_staffing(e) -> None:
        # A regular subject is a five-day column, so changing who teaches it
        # goes through the whole-week, plan-driven flow. The per-day dialog
        # survives for extras and for the Grid tab's single-cell edits.
        page.pop_dialog()
        staffing.open_staffing_flow(page, db, bus, class_section_id, period)

    actions: list[ft.Control] = [ft.Text(cell.label, weight=ft.FontWeight.BOLD)]
    if cell.group_type == "elective_block":
        # A split period of both sections: nothing here may change it one
        # cell at a time (FEAT-102).
        actions.append(
            ft.Text(
                "Comp/Bio pair: half of each section in the lab, half for "
                "Biology. It moves and changes only as a pair, on the "
                "Electives tab."
            )
        )
        dialog.content = ft.Column(tight=True, controls=actions)
        dialog.actions = [
            ft.TextButton(content="Close", on_click=lambda e: page.pop_dialog())
        ]
        return dialog
    pair = _unpaired_here(db, class_section_id, period)
    if pair is not None:
        actions.append(
            ft.TextButton(
                content="Pair as Comp/Bio (half to the lab)…",
                on_click=lambda e: open_replacement(
                    lambda: build_pair_comp_bio_dialog(page, db, bus, pair)
                ),
            )
        )
    if cell.slot_type == "regular" and period == 1:
        # Generated plans never touch period 1; the class teacher is changed
        # here, by hand (FEAT-102).
        actions.append(
            ft.TextButton(
                content="Change class teacher…",
                on_click=lambda e: open_replacement(
                    lambda: build_class_teacher_dialog(page, db, bus, class_section_id)
                ),
            )
        )
    elif cell.slot_type == "regular":
        actions.append(
            ft.TextButton(
                content="Change teacher / subject…", on_click=on_change_staffing
            )
        )
    else:
        actions.append(
            ft.TextButton(
                content="Change teacher / subject",
                on_click=lambda e: open_replacement(
                    lambda: build_reassign_dialog(page, db, cell.assignment_id, bus=bus)
                ),
            )
        )
    if cell.slot_type == "tukra" and any(
        c.period == period for c in list_mergeable_columns(db, class_section_id)
    ):
        # Only offered when the whole column is extras — merging is a
        # week-shaped decision, and a single amber cell in a regular column
        # is a different problem.
        actions.append(
            ft.TextButton(
                content="Make this a weekly subject…",
                on_click=lambda e: open_replacement(
                    lambda: build_merge_dialog(
                        page, db, bus, class_section_id, period
                    )
                ),
            )
        )
    if cell.has_custom_label:
        actions.append(
            ft.TextButton(
                content="Rename extra period",
                on_click=lambda e: open_replacement(
                    lambda: build_rename_tukra_dialog(page, db, bus, cell.assignment_id)
                ),
            )
        )
    if cell.slot_type == "regular":
        actions.append(
            ft.TextButton(
                content="Split this period across the week",
                on_click=lambda e: open_replacement(
                    lambda: build_split_regular_dialog(
                        page, db, bus, class_section_id, period
                    )
                ),
            )
        )
        actions.append(
            ft.TextButton(
                content="Unassign the teacher (keep the subject)",
                on_click=lambda e: open_replacement(
                    lambda: build_unassign_dialog(
                        page, db, bus, class_section_id, period
                    )
                ),
            )
        )
        if _can_unmerge(db, class_section_id):
            actions.append(
                ft.TextButton(
                    content="Turn back into extra periods…",
                    on_click=lambda e: open_replacement(
                        lambda: build_unmerge_dialog(
                            page, db, bus, class_section_id, period
                        )
                    ),
                )
            )
    if period != 1:
        # Period 1 is the class teacher's and never moves (FEAT-102).
        actions.append(
            ft.TextButton(content="Move to another slot…", on_click=on_move)
        )
    actions.append(
        ft.TextButton(
            content="Delete (leave the slot open)",
            style=ft.ButtonStyle(color=ft.Colors.ERROR),
            on_click=on_delete,
        )
    )
    actions.append(status_text)

    dialog.content = ft.Column(tight=True, controls=actions)
    dialog.actions = [ft.TextButton(content="Close", on_click=lambda e: page.pop_dialog())]
    return dialog


# ---------------------------------------------------------------------------
# The screen
# ---------------------------------------------------------------------------


def build_class_editor(
    page: ft.Page, db: sqlite3.Connection, bus: RefreshBus, on_start_move
) -> ft.Control:
    """Days down, periods across, for one class-section at a time."""
    options = class_section_options(db)
    class_dd = ft.Dropdown(
        label="Class-section",
        options=options,
        value=options[0].key if options else None,
    )
    grid_area = ft.Column(tight=True)
    summary_text = ft.Text("")
    open_extras_area = ft.Column(tight=True)

    def open_cell(day: int, period: int, cell: Optional[_Cell]) -> None:
        class_section_id = int(class_dd.value)
        if cell is None:
            page.show_dialog(
                build_fill_dialog(page, db, bus, class_section_id, day, period)
            )
        else:
            page.show_dialog(
                build_cell_actions_dialog(
                    page, db, bus, class_section_id, day, period, cell, on_start_move
                )
            )

    def make_cell_control(day: int, period: int, cell: Optional[_Cell]) -> ft.Control:
        def on_click(e) -> None:
            open_cell(day, period, cell)

        return ft.Container(
            content=ft.Text(
                cell.label if cell else "+",
                size=11,
                color=None if cell else ft.Colors.OUTLINE,
                text_align=ft.TextAlign.CENTER,
            ),
            width=_CELL_WIDTH,
            height=_CELL_HEIGHT,
            padding=4,
            alignment=ft.Alignment.CENTER,
            bgcolor=_cell_color(cell),
            border=_EMPTY_BORDER,
            on_click=on_click,
            ink=True,
            tooltip="Click to fill" if cell is None else "Click for actions",
        )

    def rebuild() -> None:
        if not class_dd.value:
            grid_area.controls = [ft.Text("No class-sections in the database.")]
            return
        class_section_id = int(class_dd.value)
        cells = _load_cells(db, class_section_id)

        header = ft.Row(
            controls=[
                ft.Container(width=52, height=_CELL_HEIGHT),
                *[
                    ft.Container(
                        content=ft.Text(f"P{p}", weight=ft.FontWeight.BOLD),
                        width=_CELL_WIDTH,
                        height=_CELL_HEIGHT,
                        alignment=ft.Alignment.CENTER,
                    )
                    for p in PERIODS
                ],
            ]
        )
        rows: list[ft.Control] = [header]
        for day in DAYS:
            quota = day_quota(db, class_section_id, day)
            rows.append(
                ft.Row(
                    controls=[
                        ft.Container(
                            content=ft.Text(DAY_NAMES[day], weight=ft.FontWeight.BOLD),
                            width=52,
                            height=_CELL_HEIGHT,
                            alignment=ft.Alignment.CENTER_LEFT,
                            tooltip=(
                                f"Regular {quota.regular_used}/{quota.capacity} · "
                                f"Extras {quota.tukra_used}/{quota.extras}"
                            ),
                        ),
                        *[
                            make_cell_control(day, p, cells.get((day, p)))
                            for p in PERIODS
                        ],
                    ]
                )
            )
        grid_area.controls = rows

        filled = len(cells)
        total = len(list(DAYS)) * len(list(PERIODS))
        tukra_filled = sum(1 for c in cells.values() if c.slot_type == "tukra")
        # Name the class in the line itself: the grid below has no other label,
        # and the counts differ by grade (7+0 for 6-10, 6+1 for 4-5, 5+2 for
        # 1-3), so it must be obvious which class they describe.
        name, capacity, extras = db.execute(
            "SELECT name, capacity, extras FROM class_sections WHERE id = ?",
            (class_section_id,),
        ).fetchone()
        summary_text.value = (
            f"{name} · {filled}/{total} slots filled · "
            f"extras {tukra_filled}/{extras * len(list(DAYS))} · "
            f"{capacity} regular + {extras} extra per day"
        )

        # FEAT-042 §4: an empty cell on a day whose regular quota is already
        # met is an *open extra*, not a hole — slack that still has to be
        # named and staffed before the timetable is complete. Listing them
        # is the only way to see what is left without hunting the grid.
        open_here = [
            t for t in list_open_tukry(db) if t.class_section_id == class_section_id
        ]
        if open_here:
            def make_open(d: int, p: int):
                return lambda e: open_cell(d, p, None)

            open_extras_area.controls = [
                ft.Text(
                    f"{len(open_here)} extra period(s) still open in this class",
                    size=11,
                    weight=ft.FontWeight.BOLD,
                ),
                ft.Row(
                    wrap=True,
                    controls=[
                        ft.TextButton(
                            content=f"{DAY_NAMES[t.day]} P{t.period}",
                            on_click=make_open(t.day, t.period),
                        )
                        for t in open_here
                    ],
                ),
            ]
        else:
            open_extras_area.controls = [
                ft.Text("No extra periods left open in this class.", size=11)
            ]

    bus.subscribe(rebuild)

    def on_class_change(e) -> None:
        rebuild()
        page.update()

    # Flet 0.86: ft.Dropdown's selection event is on_select. Assigning
    # on_change here silently created a dead attribute Flet never called,
    # so the grid and the summary stayed on whichever class was drawn
    # first no matter what was picked.
    class_dd.on_select = on_class_change
    rebuild()

    legend = ft.Row(
        controls=[
            ft.Text("Legend:", size=11),
            ft.Container(width=14, height=14, bgcolor=ft.Colors.GREEN_50, border=_EMPTY_BORDER),
            ft.Text("regular", size=11),
            ft.Container(width=14, height=14, bgcolor=ft.Colors.AMBER_100, border=_EMPTY_BORDER),
            ft.Text("extra (tukra)", size=11),
            ft.Container(width=14, height=14, bgcolor=ft.Colors.BLUE_100, border=_EMPTY_BORDER),
            ft.Text("elective block", size=11),
        ]
    )

    return ft.Column(
        scroll=ft.ScrollMode.AUTO,
        controls=[
            class_dd,
            summary_text,
            legend,
            ft.Row(controls=[grid_area], scroll=ft.ScrollMode.AUTO),
            ft.Divider(),
            open_extras_area,
        ],
    )
