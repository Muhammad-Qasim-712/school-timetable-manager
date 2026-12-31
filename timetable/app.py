"""App shell — Flet entry point (docs/specs/FEAT-050.md §2.1).

Run via `python -m timetable.app` (CLAUDE.md §2). Opens the real, on-disk DB
(creating it via create_fresh_db on first run), builds the persistent shell
(status bar + tabs), and assembles every screen behind them.

Audit remediation Stage 1 lives here: the status bar and every tab body used
to be built exactly once, so any successful write left the whole window
showing pre-mutation data until restart. Everything now registers with a
RefreshBus, and every mutation anywhere calls notify() — so one write
repaints the grid, the status bar, the validation panel and the class
editor together. page.update is subscribed LAST, so every panel has already
rebuilt its controls by the time the repaint runs.

This is one of the only two places a Flet import is expected (the other
being timetable/ui/), per CLAUDE.md law 4.2.
"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import flet as ft

from timetable.db import (
    create_fresh_db,
    ensure_action_log,
    ensure_block_log,
    ensure_capacity_log,
    ensure_change_log,
    ensure_seed_subjects,
    ensure_split_registry,
)
from timetable.operations import pair_all_comp_bio_once
from timetable.ui.builder import build_builder_screen
from timetable.ui.chain_move import open_move_flow
from timetable.ui.class_editor import build_class_editor
from timetable.ui.elective_editor import build_elective_editor
from timetable.ui.grid import build_grid_with_toggle
from timetable.ui.history import build_history_button
from timetable.ui.export_screen import build_export_screen
from timetable.ui.import_screen import build_import_screen
from timetable.ui.open_slots import build_open_slots_screen
from timetable.ui.refresh import RefreshBus
from timetable.ui.solver_screen import build_solver_screen
from timetable.ui.teacher_panel import build_teacher_panel
from timetable.ui.validation_panel import build_validation_panel
from timetable.views import compute_status_summary


def _app_base_dir() -> Path:
    # Frozen (PyInstaller onefile): __file__ resolves inside the ephemeral
    # _MEIPASS extraction dir, which is wiped after the process exits — the
    # DB must live next to the real .exe instead, or it can never persist.
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


DEFAULT_DB_PATH = str(_app_base_dir() / "data" / "timetable.db")


def _open_db(db_path: str) -> sqlite3.Connection:
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    if Path(db_path).exists():
        conn = sqlite3.connect(db_path)
        conn.execute("PRAGMA foreign_keys = ON")
        # The school's live timetable predates the undo journal (FEAT-090),
        # and rebuilding it is not an option — so the table is added in
        # place, idempotently, on every open.
        ensure_change_log(conn)
        ensure_split_registry(conn)
        # The live timetable is at schema version 1; FEAT-097's history and
        # its triggers are added in place on open, idempotently.
        ensure_action_log(conn)
        # After ensure_action_log, never before: the trigger reads
        # action_recording, which that migration creates.
        ensure_capacity_log(conn)
        ensure_block_log(conn)
        # A subject added to the seed after this database was created would
        # otherwise never reach it — the seed runs once, on creation only.
        ensure_seed_subjects(conn)
        conn.commit()
        return conn
    return create_fresh_db(db_path)


def build_status_bar(db: sqlite3.Connection, bus: RefreshBus) -> ft.Control:
    """docs/specs/FEAT-050.md §2.3. Live headline: 'X/630 assigned · N open
    · M clashes' — where the total is derived from class_sections, never
    hard-coded (CLAUDE.md law 5)."""
    text = ft.Text(weight=ft.FontWeight.BOLD)

    def rebuild() -> None:
        summary = compute_status_summary(db)
        # "630/630 assigned · 19 open" read as a contradiction. It wasn't —
        # the two count different things (see StatusSummary) — but a status
        # bar that needs explaining is a broken status bar. Each number is now
        # named for what it is, and only the ones that apply are shown.
        # Leads with staffed_count, not assigned_count: a period whose teacher
        # left still occupies its cell, but it is not finished work, and a
        # headline that counted it overstated how ready the timetable was.
        parts = [f"{summary.staffed_count}/{summary.total_expected} filled"]
        if summary.empty_count:
            parts.append(f"{summary.empty_count} empty")
        if summary.unstaffed_count:
            # An orphan: the period exists but its teacher left. The Open
            # Slots tab lists every one of these with its own teacher picker.
            parts.append(
                f"{summary.unstaffed_count} need a teacher"
                if summary.unstaffed_count != 1
                else "1 needs a teacher"
            )
        parts.append(f"{summary.clash_count} clashes")
        text.value = " · ".join(parts)

        complete = (
            summary.staffed_count == summary.total_expected
            and not summary.clash_count
        )
        text.color = (
            ft.Colors.ERROR
            if summary.clash_count
            else (ft.Colors.GREEN if complete else None)
        )

    bus.subscribe(rebuild)
    rebuild()
    return text


def main(page: ft.Page, db_path: str = DEFAULT_DB_PATH) -> None:
    """docs/specs/FEAT-050.md §2.1."""
    page.title = "School Timetable Manager"
    # Flet's default window is larger than a 1280x720 screen on this machine,
    # which pushes the bottom of every long list off the display — and a
    # scroller whose viewport is taller than the screen believes its content
    # fits, so it will not scroll to what you cannot see. Maximising pins the
    # window to the working area so the lists are bounded by something real.
    page.window.maximized = True
    db = _open_db(db_path)
    # 9th/10th Comp/Bio was entered as two separate subjects; record it once
    # as the split period it really is (FEAT-102). Undoable from History.
    pair_all_comp_bio_once(db)
    bus = RefreshBus()

    status_bar = build_status_bar(db, bus)

    def start_move(assignment_id: int, class_section_id: int, day: int, period: int) -> None:
        open_move_flow(page, db, bus, assignment_id, class_section_id, day, period)

    tab_labels = [
        "Class Editor",
        "Grid",
        "Builder",
        "Elective Blocks",
        "Teachers",
        "Open Slots",
        "Validation",
        "Generate",
        "Import",
        "Export",
    ]
    tab_bodies = [
        build_class_editor(page, db, bus, start_move),
        build_grid_with_toggle(page, db, bus),
        build_builder_screen(page, db, bus),
        build_elective_editor(page, db, bus),
        build_teacher_panel(page, db, bus),
        build_open_slots_screen(page, db, bus),
        build_validation_panel(page, db, bus),
        build_solver_screen(page, db, bus),
        build_import_screen(page, db, bus),
        build_export_screen(page, db, bus),
    ]
    tabs = ft.Tabs(
        length=len(tab_labels),
        expand=True,
        content=ft.Column(
            expand=True,
            controls=[
                ft.TabBar(tabs=[ft.Tab(label=label) for label in tab_labels]),
                ft.TabBarView(expand=True, controls=tab_bodies),
            ],
        ),
    )

    page.appbar = ft.AppBar(
        title=ft.Text("School Timetable Manager"),
        actions=[build_history_button(page, db, bus)],
    )

    # Subscribed last: by the time this runs, every panel above has already
    # rebuilt its own controls for the new database state.
    bus.subscribe(page.update)

    page.add(ft.Column(controls=[status_bar, tabs], expand=True))


def diagnose(db_path: str = DEFAULT_DB_PATH) -> str:
    """Environment report for a packaged build.

    A frozen .exe fails in ways a source checkout never does — a native DLL
    that PyInstaller did not collect makes an import blow up at startup, on
    the user's machine, with no console to read. This prints what actually
    loaded so that can be diagnosed without a debugger. Run it as:

        TimetableManager.exe --diagnose
    """
    lines = [
        f"frozen: {bool(getattr(sys, 'frozen', False))}",
        f"base dir: {_app_base_dir()}",
        f"db path: {db_path}",
    ]
    try:
        import sqlite3 as _sqlite3

        lines.append(f"sqlite3: OK ({_sqlite3.sqlite_version})")
    except Exception as exc:  # pragma: no cover - only fails in a bad build
        lines.append(f"sqlite3: FAILED — {exc}")

    try:
        from timetable.solver import SOLVER_AVAILABLE

        if SOLVER_AVAILABLE:
            from ortools.sat.python import cp_model

            model = cp_model.CpModel()
            var = model.NewIntVar(0, 3, "v")
            model.Add(var == 2)
            solver = cp_model.CpSolver()
            status = solver.StatusName(solver.Solve(model))
            lines.append(f"ortools: OK (test solve {status})")
        else:
            lines.append("ortools: NOT BUNDLED — generation and auto-resolve are off")
    except Exception as exc:  # pragma: no cover
        lines.append(f"ortools: FAILED — {exc}")

    try:
        from timetable.exports import EXPORT_FONT, ensure_fonts

        ensure_fonts()
        lines.append(f"fonts: OK ({EXPORT_FONT} registered)")
    except Exception as exc:  # pragma: no cover - only fails in a bad build
        # reportlab's fonts are data files; a build that did not collect them
        # has the code and not the font, and every export would raise.
        lines.append(f"fonts: FAILED — {exc}")

    for module in ("pandas", "openpyxl", "reportlab", "flet"):
        try:
            __import__(module)
            lines.append(f"{module}: OK")
        except Exception as exc:  # pragma: no cover
            lines.append(f"{module}: FAILED — {exc}")
    return "\n".join(lines)


if __name__ == "__main__":
    if "--diagnose" in sys.argv:
        report = diagnose()
        print(report)
        # A windowed build has no console, so leave the report on disk too.
        try:
            (_app_base_dir() / "diagnose.txt").write_text(report, encoding="utf-8")
        except OSError:
            pass
    else:
        ft.run(main)
