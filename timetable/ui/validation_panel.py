"""Live validation panel (docs/specs/FEAT-052.md §2.4).

run_all_validations(db) -> group_violations_by_kind (FEAT-016, both reused
unmodified) -> one section per kind -> one row per violation, its own
.detail text plus a 'jump to cell' affordance built from
resolve_violation_highlights when non-empty.
"""

from __future__ import annotations

import sqlite3

import flet as ft

from timetable.ui.refresh import RefreshBus
from timetable.validation import (
    check_weekly_regular_columns,
    group_violations_by_kind,
    run_all_validations,
)
from timetable.views import resolve_violation_highlights


def build_validation_panel(
    page: ft.Page, db: sqlite3.Connection, bus: RefreshBus
) -> ft.Control:
    """docs/specs/FEAT-052.md §2.4. Re-runs on every notify: a validation
    list that still shows pre-mutation violations is worse than none."""
    container = ft.Column(scroll=ft.ScrollMode.AUTO)

    def rebuild() -> None:
        violations = run_all_validations(db)
        # A structural check, kept out of run_all_validations because it asks
        # a different question — not "is this timetable valid" but "was a
        # whole-week subject broken up" (FEAT-090 §5). It has to be visible
        # somewhere, and this is the screen for it.
        structural = check_weekly_regular_columns(db)
        by_kind = group_violations_by_kind(violations)
        if not violations and not structural:
            container.controls = [ft.Text("No violations.")]
            return
        sections: list[ft.Control] = []
        if structural:
            sections.append(
                ft.ExpansionTile(
                    title=ft.Text(f"broken-up weekly subjects ({len(structural)})"),
                    controls=[ft.Text(v.detail) for v in structural],
                )
            )
        for kind, kind_violations in by_kind.items():
            rows: list[ft.Control] = []
            for v in kind_violations:
                highlights = resolve_violation_highlights(db, v)
                label = v.detail
                if highlights:
                    label += f"  [{len(highlights)} cell(s)]"
                rows.append(ft.Text(label))
            sections.append(
                ft.ExpansionTile(
                    title=ft.Text(f"{kind} ({len(kind_violations)})"),
                    controls=rows,
                )
            )
        container.controls = sections

    bus.subscribe(rebuild)
    rebuild()
    return container
