# CLAUDE.md — Engineering Constitution

Project: **School Timetable Manager** — offline single-user desktop app for a secondary school.
Authoritative requirements: `MY_REQUIREMENTS.md`. Authoritative build spec: `SPEC.md`. Seed data: `data/demo_seed.sql` (invented) or, on the maintainer's computer only, `data/private/seed_data.sql` (real).

**This repository is public.** Never write a real staff name, the school's name or a real schedule into code, tests, docs or commit messages; use the invented names in `tests/fixtures/test_seed.sql` and `data/demo_seed.sql`. Real data lives only in `data/private/`, which git ignores. `tools/check_names.py` runs from `.githooks/` and blocks a commit that breaks this; never bypass it with `--no-verify`.
When this file and SPEC.md ever conflict, SPEC.md wins for *what* to build; this file governs *how* to build it.

---

## 1. Tech stack (fixed — do not substitute)

- **Language:** Python 3.11+
- **Database:** SQLite via stdlib `sqlite3` (one local `.db` file). No ORM unless it earns its place; raw SQL is fine and preferred for clarity.
- **UI:** Flet (pure-Python desktop; packaged with `flet pack` to a single `.exe`).
- **Solver (optional layers only):** Google OR-Tools (`ortools`) — used ONLY for auto-generation and the auto-resolver. Never on the hot path of ordinary edits.
- **Exports:** pandas + openpyxl (XLSX), reportlab (PDF), stdlib `csv` + `zipfile` (CSV).
- **Tests:** pytest.
- **No web server, no cloud, no network calls at runtime, no browser storage.** The app must run fully offline.

Do NOT introduce: Django/Flask/FastAPI, Postgres, a JS/TS frontend, Docker, or any cloud SDK. If a task seems to need one, stop and flag it — it probably means the requirement was misread.

---

## 2. Build, run & test commands

```bash
# Environment
python -m venv .venv
.venv\Scripts\activate            # Windows
pip install -r requirements.txt

# Run the app (dev)
python -m timetable.app

# Tests (run often; green before moving to next layer)
pytest -q                          # all tests
pytest tests/test_validation.py -q # one module
pytest -q -k conservation          # one topic

# Lint & format
ruff check .
ruff format .

# Package to single .exe (final step)
python build.py                    # NOT a bare `flet pack` — see below
dist\TimetableManager.exe --diagnose   # verify the build actually loaded everything
```

**From a WSL/bash shell the bare commands above do not work**, and finding that
out one failed command at a time wastes a session. There is no `python` on PATH,
and the system `python3` has neither pytest nor flet. The project venv is a
*Windows* venv that runs fine through WSL interop, and `ruff` is a dev tool that
lives outside it:

```bash
PY=./.venv/Scripts/python.exe                              # Python 3.12.7, flet 0.86.5, pytest 9.1.1
RUFF=ruff         # not in .venv, not in requirements.txt

$PY -m pytest -q
$PY -m timetable.app
$RUFF check .
```

**`ruff check .` is the gate, not `ruff format --check .`.** The repo has no
ruff config, so `format` assumes the default 88-column line length while 21
existing files were written wider. That drift predates FEAT-091 and reformatting
them would swamp every diff; new code is written to fit 88 columns instead. If
the drift is ever worth fixing, it is its own commit — and it should come with a
`pyproject.toml` pinning the line length so it cannot silently return.

Keep a real `requirements.txt`. Pin major versions.

**Packaging is scripted for a reason.** `build.py` exists because two things
about this build are non-obvious and both produce an .exe that looks fine and
fails on the user's machine: OR-Tools needs `--collect-all=ortools` or its
native libraries are silently omitted (the solver then reports itself
unavailable at runtime), and a conda-based Python needs `sqlite3.dll`/`ffi.dll`
and friends added explicitly or the .exe dies on startup before the window
opens. Note also that `flet pack --onefile` no longer exists — onefile is the
default, `-D/--onedir` is the alternative. **Always run `--diagnose` on a fresh
build**: a build nobody launched is a build nobody has verified.

---

## 3. Directory layout

```
timetable/
  __init__.py
  db.py            # connection, schema init, seed loading
  models.py        # dataclasses: Assignment, Teacher, Subject, ClassSection, ElectiveBlock
  validation.py    # ALL check_* functions (pure; db in, list[Violation] out)
  views.py         # generate_teacher_view, generate_class_view, compress_days
  operations.py    # mutations: reassign, move sessions, tukra ops, teacher lifecycle
  exports.py       # 4 formats × 3 writers (to_xlsx/to_csv/to_pdf)
  importer.py      # CSV roster + existing timetable in; pure, preview-then-apply
  solver.py        # OR-Tools: generate + auto-resolve (optional layers)
  app.py           # Flet UI entry point
  ui/              # Flet screens/components
    refresh.py       # RefreshBus — Flet-free; every screen subscribes
    pickers.py       # canonical dropdowns; the reason no screen asks for an id
    class_editor.py  # day × period grid per class — where the tukry live
    open_slots.py    # every period still needing a teacher, slot-first
    grid.py  builder.py  cell_edit.py  chain_move.py  elective_editor.py
    teacher_panel.py  validation_panel.py  assignment_picker.py
    solver_screen.py  import_screen.py  export_screen.py
data/
  timetable.db     # runtime SQLite file (gitignored)
  demo_seed.sql  demo_timetable.csv  # an invented school, committed
  private/         # the school's REAL roster and timetable (gitignored)
tests/
  fixtures/test_seed.sql  # the suite's stable synthetic roster — never the real one
  test_validation.py  test_views.py  test_operations.py  test_exports.py
  test_importer.py  test_solver.py  test_ui_wiring.py
docs/specs/        # one spec per feature; P8-OVERVIEW.md is the audit remediation
SPEC.md  MY_REQUIREMENTS.md  FEATURES_BACKLOG.md  PROGRESS.MD
CLAUDE.md
build.py           # the packaging script — see §2
tools/check_names.py  .githooks/  # keep real names out of commits
requirements.txt
```

**Tests never seed from `data/private/seed_data.sql`.** That file is the real roster and
changes when a teacher joins or leaves; every test naming a teacher id would
break each time it did. `reseed_for_test()` uses `tests/fixtures/test_seed.sql`.
A fixture has to be stable to be a fixture at all.

---

## 4. Architecture laws

1. **Single source of truth.** Everything derives from the `assignments` table (+ `elective_blocks`, `class_masters`). Teacher-view and class-view are *rendered*, never separately stored. No feature may create a second copy of schedule state.
2. **Pure core, thin UI.** `validation.py`, `views.py`, and the compute part of `operations.py` are pure Python functions: take a db connection (or plain data), return values. NO Flet imports in these modules. The UI layer calls them and renders results. This keeps the logic fully testable without a UI.
3. **Every mutation goes through transactional preview.** Compute the full effect in memory → return the resulting violations → the UI shows them → write to the DB only on explicit approval. No function both computes AND commits silently. Cancel must leave the DB untouched.
4. **Canonical IDs, never free text** for teachers and regular subjects (dropter-selected `teacher_id` / `subject_id`). The only free text allowed is a tukra's `custom_subject`/`custom_short`.
5. **Never hard-code 630.** Always derive expected totals from `class_sections` (Σ capacity + Σ extras × 5). The number is a consequence, not a constant.
6. **Assignment grain is (teacher × day × period).** One row per weekday. Day-splits and split-regular slots fall out of this naturally; never model a "week" as one row.
7. **Errors are values, not surprises.** Validation returns `list[Violation]`; it never raises for a *timetable* problem (a clash is data, not an exception). Reserve exceptions for genuine programming/IO errors. UI decides how to display violations.

---

## 5. Code style

- **Formatting/linting:** `ruff format` + `ruff check` are law. No manual style debates.
- **Naming:** `snake_case` for functions, variables, modules; `PascalCase` for classes/dataclasses; `UPPER_SNAKE` for constants. Validation functions are `check_<thing>`; mutations are verbs (`reassign`, `fill_tukra`, `remove_teacher`).
- **Functions:** small and single-purpose. A function that computes must not also commit (law 4.3).
- **Types:** type-hint all public functions. Use `dataclass` for domain objects. A `Violation` is a small dataclass `{kind, day, period, detail, refs}`.
- **SQL:** parameterized queries always (`?` placeholders) — never string-format values into SQL.
- **No magic numbers** for structure (7 periods, 5 days, capacities) — define them once (`DAYS = range(1,6)`, `PERIODS = range(1,8)`) or read from `class_sections`.
- **Comments** explain *why*, not *what*. The domain is unusual (tukry, split-regular, 630 law) — annotate those, briefly.

---

## 6. Testing mandates

- **TDD, green-first, layer by layer.** Follow SPEC.md §8 build order. Write failing tests for a layer, make them pass, then move on. Do not start a layer whose predecessor isn't green.
- **The validation layer is the heart — test it hardest.** `check_conservation`, `check_split_regular`, `check_class_master_locks`, `check_vacancies`, clashes: each needs tests for the clean case AND each failure mode (hole, double-book, partial partition, overlap, missing master P1).
- **Golden invariant test:** load `tests/fixtures/test_seed.sql`, build a known-good full timetable fixture, assert `check_conservation` returns zero violations and totals 570 regular + 60 tukra = 630. This is the regression anchor.
- **Every mutation gets a round-trip test:** apply via preview → approve → re-run all validations → assert still consistent (or the expected violation appears). Especially the chain-move: assert it commits atomically and that cancel reverts fully.
- **Pure functions need no mocking** (that's the point of law 4.2). Use a real in-memory SQLite (`:memory:`) seeded per test — fast and realistic. Mock only true externals (filesystem for exports if needed).
- **Test naming:** `test_<function>_<condition>_<expected>` e.g. `test_conservation_double_booked_slot_reports_violation`.
- **Coverage:** aim high on `validation.py`, `views.py`, `operations.py` (the logic). Don't chase *rendering* coverage in `app.py`/`ui/` — but see the reachability rule below, which is not optional.
- **Reachability is a test, not a hope.** This rule exists because the project once shipped 412 green tests over a core the user could not reach: `fill_tukra`, `set_split_regular`, `clear_tukra`, `list_open_tukry` and `edit_elective_block` were all built, specced and tested while no screen called any of them — 60 of the 630 slots had no user-facing surface, so a complete timetable was structurally impossible. Green tests said nothing about it because no test imported the UI. `tests/test_ui_wiring.py` now asserts that every public function in `operations.py` and `solver.py` is referenced from `timetable/ui/` or `app.py` (or is on an explicit, justified allow-list), that no screen asks the user to type a database id, that every screen subscribes to the refresh bus, and that the shell builds end-to-end. **A layer is not done when its own tests pass — it is done when a user can reach it.** Any new mutation must ship with the screen that reaches it, in the same change.

---

## 7. Domain invariants Claude must never break

These are non-negotiable and every change must preserve them:

- The 630 slots are each assigned **exactly once** (0 = hole, ≥2 = clash).
- **A regular subject is taught the whole week by the same teacher.** Class 10-A
  period 4 is one teacher's Maths on all five days — five rows that move
  together. Moving one day of it is not a smaller edit, it is damage: the
  subject ends up split across two periods, and `check_split_regular` will
  *pass* it because the days still partition cleanly. The only sanctioned
  exception is a split-regular recorded in `split_regular_slots` (Req 12a).
  This invariant was unwritten until FEAT-090, which is exactly why every move
  path in the app broke it.
- A **split-regular** slot covers all 5 days exactly once — no gap, no overlap.
- A **class master** holds period 1 on all 5 days of their class.
- **No generated plan touches period 1 or the 9th/10th Comp/Bio pair.**
  Period 1 is the class teacher's in every class, recorded master or not;
  the Comp/Bio period splits each section between lab and Biology, so it
  moves only as a pair. Changing the class teacher is a manual Class Editor
  action (FEAT-102).
- **Tukry** are the extras (60 total); an empty tukra is slack, NOT a vacancy.
- **Library** is not a subject and is never counted in the 630.
- A departing teacher's slots are **orphaned to "Unassigned"**, never deleted.
- Teacher-view and class-view are always regenerated from one source and can never disagree.

If a requested change would violate one of these, stop and say so rather than implementing it.

---

## 8. Flet 0.86 — platform facts that have already caused defects

Written down because each of these produced a bug that looked like a logic bug.
Full detail in `docs/specs/P8-OVERVIEW.md` §5.

- **`ft.Dropdown` has no `on_change`. The selection event is `on_select`.** Flet
  controls are dataclasses, so `dd.on_change = handler` silently creates an
  inert attribute. This was wrong in seven places at once, and three were worse
  than cosmetic — an elective block could not be created at all, and a clash
  preview could read "No violations" while a clashing change was applied.
  `on_change` **is** correct for `TextField`, `RadioGroup`, `Checkbox`,
  `SegmentedButton`.
- **`ft.FilePicker` is a `Service`, not a `Control`.** Constructing it registers
  it; never append it to `page.overlay` (that draws an orange "Unknown Control"
  band). It has no `on_result`, and `pick_files()` is **async and returns the
  files** — the handler must be a coroutine that awaits it. Keep a reference
  (e.g. on a Column's `.data`); the registry drops services by refcount.
- **A scrollable `Column` scrolls only when its height is bounded**, and
  `expand=True` bounds it **only when the direct parent is a
  `Column`/`Row`/`View`/`Page`**. An `ft.DataTable` renders its rows as one
  indivisible widget, so a scroller wrapping one cannot scroll incrementally —
  use a `ListView` whose children are the rows.
- **`ft.Badge`'s caption is `label`, not `text`.** The constructor rejects
  `text` outright rather than ignoring it, so this fails loudly — but only at
  the moment the badge is first built, which in an animation is not startup.
- **Verification caveat on this machine:** synthetic mouse/keyboard input does
  not reach the Flutter window — a simulated tab click does not even switch
  tabs. Never report interactive behaviour (scrolling, clicking) as verified on
  the strength of a screenshot taken after synthetic input; say it needs a human.

The first three are guarded by tests
(`test_no_screen_wires_a_handler_to_a_nonexistent_event`,
`test_no_service_is_added_to_page_overlay`, `test_browse_handlers_are_awaited`,
`test_every_tab_can_reach_all_of_its_content`), so they are enforced rather than
remembered.
