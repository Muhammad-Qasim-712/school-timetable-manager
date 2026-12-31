# PROGRESS — School Timetable Manager

> **Note for readers.** This is the project's working history, written while the
> app was built for a real school. Staff names were replaced with invented ones
> before publication. `data/seed_data.sql`, `sample_files/`,
> `docs/Diary_Time_Table.xlsx` and `data/timetable_2026-27.csv` held real data
> and are not published, and commit hashes refer to a private repository.

## Current focus

**Audit remediation complete, including the real data. Nothing is
outstanding.** An audit (2026-08-08) found that all phases were "done" and
412 tests were green while the application was unusable: 60 of the 630
slots (the tukry) had no reachable UI at all, so a complete timetable was
structurally impossible; nothing on screen refreshed after a write; and
several screens asked the user to type raw database ids. The cause was
that **no test imported the UI** — the green suite proved the core and
said nothing about the product. See "Audit remediation" below.

The placeholder roster has been replaced with the school's real data,
extracted from `School Time Table 2026-27.xlsx` (sheet `Teacherwise`):
**26 teachers, 16 subjects, 18 class-sections, and all 630 slots.** The
app now opens on the actual 2026-27 timetable and reports
**630/630 assigned · 0 open · 0 clashes**, with `run_all_validations`
returning zero violations. The real P.St/TJQ split-regular in 10-A/10-B
(Req 12a) and both Computer/Biology elective slots are present in the
loaded data.

## Phase status

| Phase | Name | Status | Notes |
|-------|------|--------|-------|
| P0 | Data foundation | ✅ DONE — real data loaded | Commit `3f4a55e`. `data/seed_data.sql` is now the school's real roster (26 teachers / 16 subjects / 18 sections). The suite runs on `tests/fixtures/test_seed.sql` instead, so a roster change can never break it. |
| P1 | Core logic (validation) | ✅ DONE | FEAT-010–016 complete. Commits `3f4a55e`–`156de4b`. |
| P2 | Views | ✅ DONE | Commit `cb8e7b1`. |
| P3 | Exports | ✅ DONE | FEAT-030 (`0260787`) + FEAT-031 (`98e21eb`). |
| P4 | Mutations | ✅ DONE | FEAT-040–045. Commits `a0f0ab3`–`5011d5e`. |
| P5 | UI (Flet) | ✅ REBUILT | FEAT-050–055 were code-complete but largely unreachable; rewired in the audit remediation. |
| P6 | Solver (optional) | ✅ DONE | FEAT-060 `generate_timetable` + FEAT-061 `auto_resolve_move`, with the Generate tab and Mode-B button that reach them. |
| P7 | Package | ✅ VERIFIED | `python build.py` → 109 MB onefile. Launches, seeds its DB, and `--diagnose` reports `ortools: OK (test solve OPTIMAL)`. First time this has actually been run. |

Suite: **492 passing** (was 412; +80 covering UI wiring, the importer, the
solver, and the real production seed).

### Reading the real workbook

Two things in the source sheet needed interpretation; both are forced by the
data rather than chosen:

- **`Nazra 1` / `Nazra 2` / `Nazra 3` all belong to class 1.** Class 1's grid
  is missing exactly (Tue, P3) and (Wed, P3) — precisely where `Nazra 2` and
  `Nazra 3` sit. Reading the trailing digit as a class number would leave
  class 1 two slots short and invent two phantom sections.
- **An `AB` cell consumes one section's slot, not both.** `Comp 10AB` occupies
  10-A's period 2 and `BIO 10AB` occupies 10-B's, which is what makes 10-A,
  10-B and 9-B each reach exactly 35.

With both readings applied the sheet yields exactly 630 slots, 570 regular +
60 extras, and the teachers' own weekly totals sum to exactly 630 — the real
roster is self-consistent in a way the placeholder one never was (its targets
summed to 615, which is why the golden fixture needed an "overflow teacher").

## Audit remediation (2026-08-08)

### What the audit found

Verified against the code, not the specs:

1. **The app could never reach 630/630 — its ceiling was 570.** `fill_tukra`
   (`operations.py`) is the only code path that inserts a `slot_type='tukra'`
   row, and nothing in the UI called it. There was no tukra screen. The only
   bulk path, `auto_place_weekly`, writes `slot_type='regular'` only and stops
   at `capacity`. Requirements 7–10 had zero user-facing surface.
2. **Nothing refreshed.** `app.py` built the status bar and every tab body once
   at startup. Every successful write looked like a failure until restart.
   `builder.py`'s docstring claimed it re-rendered the grid and status bar; no
   such code existed.
3. **Raw database ids were the interface.** "Assignment id to move", "Hand over
   FROM teacher_id", "Assign open slots to teacher_id" were literal field labels.
4. **Dead ends and dead code.** `assignment_picker` refused every non-orphan slot
   with "A subject is required" and had no subject picker; `build_move_block_dialog`
   was defined and called by nothing; `edit_elective_block` and `set_split_regular`
   (Req 12a) were unreachable; no delete existed for regular slots.
5. **Root cause: no test imported the UI.** `CLAUDE.md §6` excused it, and the
   manual pass never happened.

### What was done

| Stage | Change |
|-------|--------|
| 0 | `timetable/importer.py` + Import tab + blank CSV templates. **The real roster is now loaded**: extracted from `School Time Table 2026-27.xlsx` into `data/seed_data.sql` and `data/timetable_2026-27.csv`, imported with zero violations. Test fixtures were split from production data (`tests/fixtures/test_seed.sql`), and `db.py`'s post-load checks were changed from census-taking ("expected 28 teachers … 630 slots") to structural invariants — the old ones hard-coded the very 630 that CLAUDE.md law 5 forbids, and rejected the real roster outright. |
| 1 | `timetable/ui/refresh.py` — a `RefreshBus` every screen subscribes to and every mutation notifies. `page.update` is subscribed last so panels rebuild before the repaint. |
| 2 | `timetable/ui/class_editor.py` — an editable day×period grid per class, at the exact grain of the `assignments` table. Reaches `fill_tukra`, `rename_tukra`, `clear_tukra`, `list_open_tukry`, `set_split_regular`, `place_assignment`, `remove_assignment`. `edit_elective_block` and `build_move_block_dialog` wired into the elective editor. |
| 3 | `timetable/ui/pickers.py` — shared canonical dropdowns. Every raw-id TextField replaced; chain-move now starts from a cell click. |
| 4 | Delete on every filled cell (`remove_assignment`, new); click-to-fill; the importer's long and wide (teacher-grid) formats, including Req 9's `(1,2,3)` day-suffix. |
| 5 | `timetable/solver.py` — FEAT-060 `generate_timetable` and FEAT-061 `auto_resolve_move`, plus the Generate tab and the "Resolve automatically" button that reach them. |
| 6 | `tests/test_ui_wiring.py` — reachability, no-raw-ids, refresh-subscription, shell-builds and an empty-DB→every-slot-filled end-to-end test. `CLAUDE.md §6` amended: a layer is done when a user can reach it, not when its own tests pass. |

### Post-delivery fix: "Unknown Control: FilePicker"

The Import tab drew a full-height orange band reading *"Unknown Control:
FilePicker"* across the window. `_file_row` in `timetable/ui/import_screen.py`
had three defects, of which the band was only the visible one:

1. `page.overlay.append(picker)` — `FilePicker` is a **Service** in Flet 0.86,
   not a Control, so the client rendered its unknown-control placeholder.
   A service registers itself simply by being constructed
   (`BaseControl.__post_init__` → `Service.init()` →
   `page._services.register_service`); it belongs in no collection.
2. `picker.on_result = ...` — no such event exists on this class (only
   `on_upload`), so the handler could never have fired.
3. `on_click=lambda e: picker.pick_files(...)` — `pick_files` is async and
   *returns* the files, so the sync lambda built a coroutine nobody awaited and
   no dialog ever opened.

Fixed by constructing the picker only, awaiting `pick_files()` from an async
handler, and retaining the four pickers on the screen Column's `data` (the
registry drops services by refcount). Two regression tests added in
`tests/test_ui_wiring.py` — no Service in `page.overlay`, and Browse handlers
must be coroutine functions — both verified to fail against the old code.

### New screen: Open Slots (every period that needs a teacher)

Deleting a teacher already does the right thing — `remove_teacher` orphans
every one of their assignment rows to the Unassigned sentinel rather than
deleting them (CLAUDE.md §7), so no period is silently lost. Removing the PTI
stranded his whole 19-period load that way.

What was missing was somewhere to deal with them. The only route was
Teachers → "Assign open slots", which asks for a teacher FIRST and then lists
what they could take — backwards for the actual job, where you have a pile of
orphaned periods and need someone for each.

`timetable/ui/open_slots.py` is slot-first: every open slot listed with class,
day, period and subject, each row carrying its own teacher picker and Assign
button, plus a search box and a "give ALL unstaffed periods to X" bulk action
for the common leaver/replacement case (which uses `reassign_all` from the
sentinel — a transfer the Teachers panel could not express, since its
from-dropdown excludes id 0).

Gap slots (empty regular/extra periods) also appear and get a subject picker,
since unlike an orphan they have no row yet.

Verified against the real stranded load: the screen lists all 19, offers 19
individual Assign actions, and the bulk action clears them.

### Post-delivery fix: status bar read "630/630 assigned · 19 open"

Reported as an impossibility. Both numbers were correct; the wording was not.
They count different things:

- `assigned_count` — cells that have a row. An **orphaned** row (teacher_id = 0)
  still occupies its cell, so it counts as assigned.
- `open_count` — work outstanding: empty cells **plus** rows whose teacher is
  the Unassigned sentinel.

Because a departing teacher's slots are orphaned rather than deleted
(CLAUDE.md §7), a timetable can legitimately have all 630 cells filled while
some still need a teacher. `test_compute_status_summary_orphan_counted_as_open_not_unassigned`
pins that behaviour deliberately, so the model was left alone.

A first attempt only fixed the wording, still leading with `assigned_count` —
so it read `630/630 filled · 19 need a teacher`. The user rejected that, and
rightly: a headline that counts a period nobody teaches overstates readiness,
which is the same false-completion signal this whole project has been
correcting.

`StatusSummary` now splits the total three ways, and the three always sum to it:

    empty_count      no row at all
    unstaffed_count  a row, but its teacher is the Unassigned sentinel
    staffed_count    genuinely finished — filled AND staffed

`staffed_count = total_expected - empty_count - unstaffed_count` is a
**subtraction computed on every refresh**, never a stored number: the total
itself comes from `SUM(capacity + extras) * 5` (CLAUDE.md law 5) and the two
deductions from `run_all_validations`. Delete another teacher tomorrow and the
headline drops on its own; staff them and it climbs back.

`assigned_count` keeps its spec'd meaning — the *conservation* measure, "the
cell is occupied so nothing was lost" — which is a different and still-useful
question. It simply is not what the headline should lead with.

```
630/630 filled · 0 clashes                              <- complete, green
611/630 filled · 19 need a teacher · 0 clashes          <- 19 orphaned
606/630 filled · 5 empty · 19 need a teacher · 0 clashes
```

Green is reserved for genuinely complete — previously it went green on
`assigned == total` even with orphans outstanding, i.e. it would have shown a
green "all done" while 19 periods had no teacher.

`test_staffed_count_always_equals_total_minus_outstanding` pins the invariant
across several orphan/hole combinations, so a fix that merely produced the
right answer for one scenario could not pass.

The 19 orphans in the packaged app's database were all one teacher's (Aamir,
PTI — 14 PT + 5 Urdu, exactly his 19-period load), left behind by a removal or
handover. They are reassigned from **Teachers → Assign open slots**, where they
appear as "unassigned (teacher left)".

Guarded by `test_status_bar_never_claims_complete_while_work_is_outstanding`.

### Post-delivery fix: every dropdown in the app was inert

Reported as "the Class Editor ignores the class picker": choosing a different
class-section left the timetable and the summary unchanged, permanently showing
one class's `6 regular + 1 extra`.

**`ft.Dropdown` has no `on_change` event in Flet 0.86** — its selection event is
`on_select`. Flet controls are dataclasses, so `class_dd.on_change = handler`
silently created an ordinary Python attribute that nothing ever called. The
rebuild logic was correct all along; it simply never ran after startup.

The same mistake was in **seven** places, and three of them were worse than
cosmetic:

- `class_editor.py` — the reported bug.
- `elective_editor.py` (grade) — picking a grade never populated the two room
  dropdowns, so an elective block could not be created at all (Req 1).
- `cell_edit.py` (teacher/subject) — the live clash preview never refreshed, so
  a clashing change could be applied while the panel still read "No violations".
  That defeats the entire point of FEAT-041's preview.
- `elective_editor.py` (day/period) and `solver_screen.py` (class) likewise.

`on_change` **is** correct for `TextField`, `RadioGroup`, `Checkbox` and
`SegmentedButton`, so the search box, tukra radio groups and the Teacher/Class
toggle were never affected.

The status line now names the class it describes
(`6-A · 35/35 slots filled · extras 0/0 · 7 regular + 0 extra per day`), since
the grid below it carries no other label.

Guarded by `test_no_screen_wires_a_handler_to_a_nonexistent_event`, which walks
every control in every screen and asserts each `on_*` attribute is a real field
of that control — catching this for all control types, not just Dropdown — plus
`test_class_editor_follows_the_dropdown`. Both verified to fail beforehand.

Behaviour confirmed for all 18 class-sections by invoking the handler Flet
calls: grades 1-3 report 5+2, grades 4-5 report 6+1, grades 6-10 report 7+0, and
each renders a different grid.

### Post-delivery fix: Grid tab — rows unreachable (10-B missing)

All 18 class rows and 26 teacher rows were being built, but only the first
~8–13 could be seen and the last classes (9A, 9B, 10A, **10B**) could not be
reached at all.

Rebuilt `timetable/ui/grid.py` around a `ft.ListView` whose children ARE the
rows, instead of an `ft.DataTable` inside a scroller. A DataTable renders its
rows as one indivisible widget, so the scroller had nothing it could scroll
incrementally. The header now sits outside the list and stays visible.

Columns are fixed-width with wrapping cell text, so a row fits a 1280px screen
and only ONE axis ever scrolls — an earlier attempt nested a horizontal
scroller inside the vertical one, which made things worse.

`app.py` now maximises the window at startup: Flet's default window is larger
than this machine's 1280x720 screen, and a scroller whose viewport is taller
than the display believes its content fits and will not scroll to what is off
screen.

A search box was added to the Grid ("Find a teacher or class"), giving a direct
route to any row that does not depend on scrolling behaving on a particular
screen size, plus a "showing N of M" counter.

**Verification caveat, recorded honestly:** synthetic mouse-wheel and keyboard
input do not reach the Flutter window on this machine — a simulated click on
the Grid tab did not even switch tabs. Several intermediate conclusions drawn
from those screenshots ("scrolling stops at row 14") were therefore measuring
undelivered input, not the app. What IS verified: the row counts (unit tests),
the layout structure (unit tests), the search filter (unit test), and that the
app launches and renders. Interactive scrolling still needs a human to confirm.

### Post-delivery fix: Grid tab could not scroll vertically

The Grid tab showed only ~8 rows top-to-bottom with no way to reach the rest —
26 teacher rows and 18 class rows were being built, but everything past the
window edge was clipped with no scrollbar.

Two Flet rules combined: a scrollable `Column` can only scroll when its height
is **bounded**, and `expand=True` (which bounds it) takes effect **only when the
direct parent is a `Column`/`Row`/`View`/`Page`**. Every other tab returns its
scrolling `Column` as the top-level control, so `TabBarView` bounds it directly.
`build_grid_with_toggle` alone nested its scroller one level down without
`expand`, so it grew to the full table height and clipped.

Fixed with `expand=True` on the Grid's scrolling `Column`; the table is also
wrapped in a horizontally scrolling `Row`, since a class-view cell reaches 62
characters. `teacher_panel.py`'s fixed `height=220` list (about 5 of 26
teachers) was dropped in favour of the panel's own outer scroll — `expand` does
not apply there, because that list sits inside an already-scrolling `Column`.
`builder.py` gained `scroll` for the same latent reason.

Guarded by `test_every_tab_can_reach_all_of_its_content`, which asserts each tab
either scrolls at the top level or holds a scroller bounded with `expand`, plus
tests pinning the row counts (proving the rows were always built and the defect
was layout only). All were verified to fail against the old code.

`build.py` now preserves `dist/data/` across rebuilds — PyInstaller clears the
dist directory, which is where the packaged app keeps its live database.

### Packaging finding (FEAT-060.md §1.1's flagged risk was real)

`flet pack` does **not** bundle OR-Tools by default — it collects the Python
modules but not the native libraries beside them, producing an .exe the same
size as one with no solver at all, which then reports the solver unavailable at
runtime. `--collect-all=ortools` is required (+~25 MB). Separately, this
conda-based Python needs `sqlite3.dll`, `ffi.dll`, `libexpat.dll`, `libbz2.dll`
and `liblzma.dll` added explicitly, or the .exe dies on startup with
"DLL load failed while importing _sqlite3" before the window opens — which is
exactly what an intermediate build during this work did.

Both are now encoded in `build.py`, and `app.py --diagnose` reports what
actually loaded inside a frozen build. Verified end to end: the packaged exe
launches, creates and seeds `data/timetable.db` beside itself (28 teachers,
16 subjects, 18 class-sections), and reports `ortools: OK (test solve OPTIMAL)`.

Also note: `flet pack --onefile` no longer exists (onefile is the default);
CLAUDE.md §2 was corrected.

### The specs have been back-filled to match the software (2026-08-09)

Everything above was recorded here, in PROGRESS.MD, and nowhere in
`docs/specs/`. A progress log is a narrative of what happened; the specs are
what the next change gets made against, and they still described the
pre-audit app — including three things that were actively wrong (the grid as
an `ft.DataTable`, the four-field `StatusSummary`, and FEAT-050 §5's
"the UI is exercised manually" carve-out, which is the sentence the whole
audit traces back to).

Added — `docs/specs/P8-OVERVIEW.md` plus eight feature specs, in the same
shape as every P0–P7 spec (goal, functional requirements, acceptance criteria
naming the real test functions, out-of-scope, cross-references):

| Spec | Covers |
|------|--------|
| P8-OVERVIEW | the audit, the reachability rule, and the Flet 0.86 platform facts |
| FEAT-080 | `RefreshBus` |
| FEAT-081 | Class Editor + `remove_assignment` |
| FEAT-082 | canonical pickers / no raw ids |
| FEAT-083 | importer, Import tab, real seed + test-fixture split |
| FEAT-084 | Open Slots screen |
| FEAT-085 | `tests/test_ui_wiring.py` — the reachability guards |
| FEAT-086 | status bar leads with `staffed_count` |
| FEAT-087 | Grid rebuilt (ListView rows, fixed widths, search) |

Amended in place, each with an "Amendments" section rather than a rewrite, so
the original reasoning stays readable next to what replaced it: **FEAT-050**
(§2.2 superseded, §2.3 extended, §5 narrowed), **FEAT-042**
(`remove_assignment` as `clear_tukra`'s general-case sibling), **FEAT-070**
(`build.py`, `--collect-all=ortools`, the conda DLLs, `--diagnose`, the
frozen-path split), **P0_data_foundation** (structural post-load checks, real
seed, `TEST_SEED_PATH`).

Also updated: **SPEC.md** §0b (importer in the layer diagram), §7 (Class
Editor, Open Slots, Import, Grid search, the corrected status-bar wording),
§8 (build steps 11–13 and the reachability rule), new §10a — *mapped is not
the same as reachable*, traceability now naming the **screen** for each
requirement; **FEATURES_BACKLOG.md** (a full P8 section and an updated
dependency line); **CLAUDE.md** §3 (the real directory layout, including why
tests never seed from `data/seed_data.sql`) and a new §8 recording the Flet
0.86 facts that each cost a defect.

**One real bug found while doing this.** Running the suite on an interpreter
without OR-Tools installed (the base conda Python rather than `.venv`) turned
`test_every_tab_can_reach_all_of_its_content` red: `build_solver_screen`'s
"OR-Tools is not installed" branch returned a `Column` with no `scroll`, so
the Generate tab would clip its content in exactly the configuration
FEAT-070 §1.1 explicitly permits shipping. Fixed. Both configurations are now
green — **505 passing** with OR-Tools, **483 passing + 22 skipped** without.

Noted, not acted on: `ruff format --check` reports 19 files it would
reformat. This is pre-existing drift across the repository, not from this
work (`ruff check` passes clean), and reformatting them belongs in its own
commit rather than buried in a documentation change.

## P9 — Chain-of-clashes resolver (2026-08-11)

The user described the operation they actually perform — move a period, chase
the clashes until one comes back to the slot the first one left — and it turned
out the app had the **unit** wrong, in a way nothing detected.

**A regular subject is taught the whole week by the same teacher.** Verified
against `data/timetable.db`: 112 of the 114 regular columns are constant across
all five days, the other 2 are Req 12a's real P.St/TJQ splits, and no period
mixes regular with extra. So class 10-A period 4 is five rows that move
together — and every move path in the app moved **one day**.

Nothing caught it. After the cascade refilled the hole, the period held two
parts whose days partitioned cleanly, and `check_split_regular` treats that as
a legitimate split. **The timetable was silently fragmented and the validator
reported zero violations.** The whole-week rule was never written down; it is
now a domain invariant in CLAUDE.md §7.

Both existing resolvers were also confined to one class-section — Mode A's
`_relocate` filters on `class_section_id`, Mode B freezes every other section
and returns INFEASIBLE — while the real cascade crosses sections by step three.

### What was built

`timetable/resolver.py` works on weekly columns. Iterative deepening finds the
shortest plans first; every candidate is staged, run through
`run_all_validations` and rolled back, and only kept if it adds no violation —
the search proposes, the validator disposes. Plans are ranked by fewest periods
disturbed, then fewest teachers. A split-regular column carries both teachers
with their own days and is checked per day, so it moves as a unit.

`PlanSession` walks a plan one step at a time: each approved step stages a whole
column, **nothing reaches disk until the last step**, Back reverses one step,
and Cancel leaves the database untouched. `change_log` journals each committed
plan so `undo_change` can put it back — including after closing and reopening
the app. Both tables are created idempotently on open, because the school's live
timetable predates them and rebuilding it is not an option.

Tukry are excluded by design, as the user specified: an extra period is one
day's slack, so `teachers_free_at` powers a picker that offers **only** teachers
free at that day and period. The pickers previously listed everyone, free or
not — precisely the fact that was missing.

### Two bugs the real data caught that the tests had not

Both were found by running against `data/timetable.db`, not by the suite, and
both now have regression tests:

1. **The requested move was never checked for its own clash.** The origin column
   was placed directly at the target, so step 1 of a plan could put that teacher
   in two classes at once. It now goes through the same machinery as every
   displaced column.
2. **Landing on an occupied period creates two debts, not one** — the displaced
   occupant *and* a teacher who may now be double-booked elsewhere. The search
   tracked one, so the other clash was invisible to it. It now carries a queue.

A third, smaller one: tukra rows keep their teacher busy but cannot be moved by
this cascade, and the search could not see them at all.

### Measured on the real timetable

Request **10-A period 4 (Maths, Umair) → period 6**: 5 options, shortest 7
moves, found in 0.29 s. Approving step by step showed the outstanding clash
count fall 20 → 10 → 20 → 30 → 15 → 15 → **0** with nothing written. After
commit: 0 violations, 114 regular columns intact, only the 2 real splits. After
undo: **all 630 rows byte-identical to the original.**

Over 25 random whole-week moves: 23 resolved, plans of 2–7 moves, average
0.08 s, worst 0.26 s. The two that did not resolve within eight moves are
reported as such, with the reason — not papered over.

`max_moves` is 8 rather than 6 because this timetable is full, so ordinary
requests genuinely need seven links.

**536 tests passing**, ruff clean. Still owed by a human: a pass through the
flow in the running app, since interactive behaviour cannot be verified here
(P8-OVERVIEW §6).

## Completed log

### P0 — Data foundation ✅ (commit `3f4a55e`)
(as before — schema hardening, class_masters FK fix, 78/78 tests)

### P1 — Core Logic (validation layer) ✅ PHASE SUMMARY
All seven `check_*` functions (conservation, split-regular, teacher-clashes,
vacancies, period-counts, class-master locks, block-integrity), the
`compress_days` rendering primitive, `run_all_validations`, and the golden
regression fixture — 181/181 tests passing, zero regressions across the
whole phase. Two genuine fixture bugs were caught and fixed during
FEAT-013's TDD cycle (an argument-order mistake, and a test helper missing
a `full_name` parameter needed because `check_period_counts` reads
`full_name` while `check_teacher_clashes` reads `short_name`) — both were
input-only corrections, never an assertion edit. FEAT-016's golden fixture
surfaced a real data gap: the seed's 27 teachers' `target_periods` sum to
615, not 630, making it mathematically impossible for every teacher to be
exactly at target while all 630 slots are filled; resolved by loosening
the golden fixture's `check_period_counts` requirement to a small, exact,
pinned set of violations (21/27 teachers exactly at target, 6 absorbing
the +15 gap) rather than editing the seed data — the underlying
`target_periods` shortfall remains a live, unresolved data-correctness
question, not silently patched away. Per-feature detail below.

### P1 · FEAT-010 — compress_days ✅
- `timetable/views.py`, 9 passing tests in `tests/test_views.py`.

### P1 · FEAT-011 — check_conservation ✅ (commit `96fb432`)
- `tests/test_validation.py`, 14/14 tests. Full suite 103/103, 0 regressions.
- One fixture-data correction during TEST_GENERATE (`capacity=7, extras=0`
  in `_fill_section_grid`/`_add_section`, section 3) — input data only,
  not an assertion change; test still proves totals are derived, not
  hardcoded. Diff reviewed and confirmed byte-for-byte identical elsewhere.

### P1 · FEAT-012 — check_split_regular ✅ (commit `430d26c`)
- `tests/test_split_regular.py`, 11/11 tests, first-pass green (no fixture
  bugs). Full suite 114/114, 0 regressions.
- Deliberately non-suppressed dual-reporting with check_conservation for
  gap/overlap cases, per FEAT-012.md §2.4 — confirmed, not a bug.

### P1 · FEAT-013 — check_teacher_clashes / check_vacancies / check_period_counts ✅ (commit `418f42a`)
- `tests/test_feat013.py`, 24/24 tests. Full suite 138/138, 0 regressions.
- Adds `VIOLATION_OPEN_SLOT` to `timetable/models.py` (the one new kind
  this spec introduces).
- Two fixture-data corrections during TEST_GENERATE, both input-only, zero
  assertion edits: (1) argument-order mistake (`period` passed into the
  `day` slot) in the tukra-counts-toward-total test; (2) `_add_teacher`
  test helper lacked a `full_name` parameter, needed because
  `check_period_counts`'s `detail` string uses `full_name` (FEAT-013.md
  §C.5), not `short_name` — `check_teacher_clashes`'s `detail` string uses
  `short_name` instead (§A.5). Both fixes confirmed via diff review to
  touch only fixture construction, never an assertion.

### P1 · FEAT-014 — check_class_master_locks ✅ (commit `80e527c`)
- `tests/test_class_master_locks.py`, 13/13 tests, first-pass green (no
  fixture bugs). Full suite 151/151, 0 regressions.
- No new `VIOLATION_*` kinds needed (both already existed from P0, unused
  until now).
- Deliberately dual-reports alongside check_conservation for both the
  missing-P1 case and the double-booked-locked-cell case, per FEAT-014.md
  §2.4/§2.6 — confirmed, not a bug.
- The ≥2-rows branch's `refs` always covers every row at the cell (not
  just the erroneous one(s)), and `detail` distinguishes "master's row
  present but not exclusive" vs. "absent entirely" — verified against
  §2.6/§2.7 line-by-line on request.

### P1 · FEAT-015 — check_block_integrity ✅ (commit `5a0737d`)
- `tests/test_block_integrity.py`, 14/14 tests, first-pass green (no
  fixture bugs). Full suite 165/165, 0 regressions.
- No new `VIOLATION_*` kind needed — one kind covers all five sub-cases
  (incomplete room, missing row, wrong row, over-subscribed room, teacher
  not free), mirroring FEAT-014's precedent.
- Swapped-rooms and same-teacher-both-roles cases both fall out of the
  ordinary per-side/per-teacher checks with zero dedicated detection code
  — confirmed via dedicated tests, not just asserted.

### P1 · FEAT-016 — run_all_validations + golden regression fixture ✅ (commit `156de4b`) — **P1 CLOSED OUT**
- `tests/test_run_all_validations.py`, 16/16 tests, first-pass green.
  Full suite 181/181, 0 regressions.
- `run_all_validations`: pure concatenation of all seven checks, canonical
  order, zero dedup, zero try/except (exceptions propagate unmodified).
- `group_violations_by_kind`: thin grouping helper, order-preserving.
- `tests/golden_fixture.py` (`build_golden_timetable`): a full,
  physically-realizable 630-row timetable built on the real seed data —
  verified computationally against all six pre-existing check_* functions
  (all `[]`), not hand-derived. Real, load-bearing finding surfaced by
  this construction: the seed's 27 teachers' `target_periods` sum to 615,
  not 630 (a genuine data gap, not a test artifact) — `check_period_counts`
  is deliberately pinned to a small exact set (21/27 teachers exactly at
  target, 6 absorbing the +15 gap as `VIOLATION_COUNT_OVER` only) rather
  than editing the seed data. The specific teachers chosen to absorb the
  gap are flagged in-code as an implementation choice, not spec-mandated.
- Injected-defect test (deleting 10-A day-3/period-4) confirms exactly 4
  new violations across 4 different functions: `VIOLATION_UNASSIGNED_CELL`,
  `VIOLATION_SPLIT_REGULAR_GAP`, `VIOLATION_VACANCY`, `VIOLATION_COUNT_UNDER`
  — the concrete, end-to-end proof of P1's deliberate non-dedup design.

### P2 — Views (FEAT-020) ✅ (commit `cb8e7b1`) — **P2 CLOSED OUT**
`generate_teacher_view`/`generate_class_view` in `timetable/views.py`,
`tests/test_feat020.py`, 29/29 tests. Full suite 210/210, 0 regressions.
P2 has exactly one feature (FEATURES_BACKLOG.md), so this entry covers the
whole phase, not just one of several features.
- **CLARIFY hardened the spec before any code was written.** The sharpest
  finding: §2.6's original `active=1`-only row-set rule would have
  silently dropped a real, non-sentinel teacher's row from the grid
  whenever `remove_teacher`'s orphaning hadn't fully run yet (FEAT-013.md
  §C.3's own "common case, not a guarantee" caveat) — breaking the
  cross-view completeness criterion for real, not hypothetically. Fixed by
  including inactive-but-still-assigned teachers, not just active ones.
  Also resolved: the elective-block combined-cell logic generalized to
  handle more than one block landing on the same cell (the schema has no
  `UNIQUE(grade)` constraint forcing exactly one), and two citation
  errors caught against FEAT-013.md (a claim attributed to §C.2 that
  actually lives in §B.2; a caveat attributed to §C.2/§C.4 that actually
  lives in §C.3).
- **TEST_GENERATE:** 29 tests, one per §6 acceptance-criterion checkbox
  and §3 edge case, proven RED first (100% failing on
  `ImportError`/`AttributeError`, 0 passed, 0 skipped) before any
  production code existed. A mutation-check (a deliberately naive fake
  `generate_class_view` missing §2.7's elective-merge logic, monkeypatched
  in temporarily, then removed) proved the elective combined-cell test
  actually catches wrong rendering, not just presence.
- **GREEN:** real implementation — `_elective_fragment`/`_class_view_cell`
  detect and merge elective blocks generically (via `SELECT DISTINCT
  block_id`), not hardcoded to one fixture; confirmed by three
  independently-fixtured elective tests passing on the same code path.
  One test-fixture bug surfaced during the run: a shared composite fixture
  inserted the orphaned sentinel row for one day instead of all five,
  failing its own no-day-suffix assertion — fixed as a documented fixture
  construction correction (matching the sibling, already-correct
  full-week orphan test), never an assertion edit, mirroring P1's own
  "fixture bug, not an assertion change" precedent (FEAT-011, FEAT-013).
- `ruff check`/`ruff format --check` clean on both touched files;
  `git diff --stat` confirmed only `timetable/views.py` plus the two new
  files (`tests/test_feat020.py`, `docs/specs/FEAT-020.md`) were touched.

### P3 · FEAT-030 — export shape functions ✅ (commits `62dbdb8` RED, `0260787` GREEN)
`build_concise_teacher_shape`/`build_concise_class_shape`/
`build_detailed_class_shape`/`build_detailed_teacher_shape` in
`timetable/exports.py`, `tests/test_feat030.py`, 21/21 tests. Full suite
231/231, 0 regressions. P3 has two features (FEATURES_BACKLOG.md); this
entry covers FEAT-030 only — FEAT-031 (the writers) is still open.
- **Spec drafted and self-hardened** (`docs/specs/FEAT-030.md`), not
  through a separate multi-turn CLARIFY interview this time — noted
  honestly, unlike FEAT-020's user-driven CLARIFY pass. Central finding:
  concise formats are thin wrappers over FEAT-020's already-compressed
  `TeacherViewRow`/`ClassViewRow`; detailed formats (days as an axis) must
  query `assignments` fresh, since a compressed multi-day cell string
  can't be reverse-parsed back into per-day cells without re-deriving
  `compress_days`'s own algorithm. The one genuinely new behavior this
  surfaced: `combined_AB` produces a real same-day, same-cell multi-row
  case on the *teacher*-detail axis specifically (not split-regular, which
  needs zero special-casing in a per-day grid by construction) — needed a
  new, day-suffix-free join helper `compress_days` couldn't be reused for.
  Self-review caught and fixed three real issues before calling it
  hardened: a "three teacher-facing shapes" miscount (there are two), an
  unqualified "every total 0" claim applied to shapes that carry no
  totals field, and a naming inconsistency (`_class_detail_cell` vs.
  `detailed_class` used everywhere else).
- **TEST_GENERATE:** 21 tests — 19 from §6's own named-test list plus 2
  filling gaps a confirmation pass found in §3 edge cases with no
  dedicated §6 test name. All proven RED first (100% failing on
  `ModuleNotFoundError: timetable.exports`, 0 passed, 0 skipped). A
  mutation-check (a naive fake `build_detailed_teacher_shape` — correct
  for single-row cells, silently dropping the second `combined_AB`
  fragment) proved the load-bearing new-join test actually catches wrong
  rendering, not just absence.
- **GREEN:** the `_elective_pair_text` extraction from FEAT-020's existing
  `_elective_fragment` (`timetable/views.py`) was made and regression-gate
  checked *before* writing any of `exports.py` — `tests/test_feat020.py`'s
  29 tests re-run alone, still 29/29, proving the extraction didn't change
  `_elective_fragment`'s observable behavior. `timetable/exports.py` then
  transcribed directly from the spec's own reference code — all 21 tests
  passed first try, no fixture bugs, no iteration needed.
- `ruff check`/`ruff format --check` clean; `git diff --stat` confirmed
  only `timetable/views.py` (modified) plus `docs/specs/FEAT-030.md` and
  `timetable/exports.py` (new) were touched — `tests/test_feat030.py`
  shows zero diff from its RED-phase commit.

### P3 · FEAT-031 — export writers (to_xlsx/to_csv/to_pdf/export_all) ✅ (commit `98e21eb`) — **P3 CLOSED OUT**
`to_xlsx`/`to_csv`/`to_pdf`/`export_all` appended to `timetable/exports.py`,
`tests/test_feat031.py`, 16/16 tests. Full suite 247/247, 0 regressions.
RED and GREEN were run as one combined plan/approval cycle (unlike every
prior feature's two-cycle pattern), since `docs/specs/FEAT-031.md` was
unusually complete — every function body already written as literal
reference code — making both stages close to mechanical transcription.
- **Spec drafted and self-hardened** (`docs/specs/FEAT-031.md`). Central,
  concretely-grounded finding: teacher id=1's real `name_and_designation`
  ("Mr. Muhammad Bilal, C/Ins (CST)") is exactly 31 characters and
  contains `/` — simultaneously hitting Excel's sheet-name length cap and
  its forbidden-character set. Resolved via `_build_safe_export_names`
  (strip `: \ / ? * [ ]`, truncate to 31 chars, dedupe via an `_{id}`
  suffix), sourcing the teacher axis from `teachers.short_name` (via the
  existing `_fetch_teachers_by_id` helper) rather than FEAT-030's shipped
  `DetailedTeacherSheet.heading` field, without modifying FEAT-030's
  already-tested dataclasses. Also resolved: `teacher_short_names` is
  threaded from `export_all` (which owns the `db` handle) into
  `to_xlsx`/`to_csv` as plain data, since the writers themselves never
  hold a live connection; required (raises `ValueError`) for
  `kind="detailed_teacher"` only — `to_pdf` never takes the parameter at
  all, since PDF headings carry no filesystem/Excel naming constraint.
  Self-review caught and fixed: a broken code fragment left in an
  illustrative example, `noqa`-suppressed lambdas (replaced with shared
  named helpers — ruff clean without suppression), and a full
  section-renumbering cascade after an inserted section (~8 cross-
  reference fixes, caught via a literal duplicate heading).
- **TEST_GENERATE + GREEN combined:** 16 tests — baseline 231 passed → 14
  genuinely RED + 2 expected early-passes (documented in their own
  docstrings: the `requirements.txt` test checks a file created as a
  housekeeping prerequisite; the no-Flet-import test found no import to
  catch) → confirmed `233 passed, 14 failed` (247 total) before any
  implementation. One genuine test-authoring bug caught during the RED
  proof itself: `test_export_all_contains_no_flet_import`'s naive
  substring search matched the module's own docstring text ("no Flet
  imports"), not an actual import — rewritten using `ast.parse`/
  `ast.walk` against real `Import`/`ImportFrom` nodes only.
  Implementation transcribed directly from the spec's reference code;
  all 16 passed first try, no fixture bugs, no iteration needed.
- **Mutation-check:** a naive fake `_build_safe_export_names` (passes
  headings through unchanged, no sanitization) temporarily monkeypatched
  in via an appended test — proven to fail against the real teacher id=1
  case (`/` still present in the "sanitized" output), then removed;
  16/16 re-confirmed with zero residue.
- `ruff check`/`ruff format --check` clean on both touched files (one
  reformat pass applied, 247/247 re-confirmed after); `git diff --stat`
  confirmed only `requirements.txt` (new), `timetable/exports.py`
  (modified), `tests/test_feat031.py` (new), plus the already-drafted
  `docs/specs/FEAT-031.md` were touched — bundled into one commit
  (spec + requirements + implementation + tests together), not split by
  phase, per FEAT-030's own precedent.

### P4 — Mutations (FEAT-040–045) ✅ (commits `a0f0ab3`–`5011d5e`) — **P4 CLOSED OUT**
All six mutation features implemented in `timetable/operations.py` (new
module), one commit per feature. Full suite grew from 247 → 352 tests
across the phase, 0 regressions at any step. Each feature's spec
(`docs/specs/FEAT-04x.md`) had already been drafted and hardened in an
earlier session pass; this phase was the RED→GREEN→mutation-check→ruff→
commit cycle against each, transcribing the spec's own reference code.

- **FEAT-040** (`PendingSession`, `open_pending_session`) — the shared
  transactional-preview primitive: stage a change as a real, uncommitted
  SQL transaction, validate with the unmodified `run_all_validations`,
  then commit or roll back. 14 tests.
- **FEAT-041** (`preview_reassign`/`reassign`) — scoped to the four legal
  fields; broader clashes stay visible-not-enforced; no hidden fan-out
  for `combined_AB`/`elective_block` pairs. 19 tests.
- **FEAT-042** (`fill_tukra`/`rename_tukra`/`clear_tukra`/`list_open_tukry`)
  — resolved FEAT-013's own flagged open question: an unfilled tukra cell
  has no row at all (the schema's CHECK constraint forbids a tukra row
  with neither `subject_id` nor `custom_subject` set). One genuine
  test-authoring bug caught during RED: the seed's PT subject's
  `canonical_name` is `"PT (Physical Training)"`, not `"PT"` — a test
  fixture assumption, not an implementation bug. 21 tests.
- **FEAT-043** (`set_split_regular`, `SplitPart`) — replace-not-patch
  semantics; partition well-formedness validated in Python before any
  DB write. 10 tests.
- **FEAT-044** (`MoveSession`, `start_move`, `resolve_displaced_slot`,
  `commit_move_session`, `cancel_move_session`, `is_cell_protected`,
  `LockedCellError`) — the largest P4 feature. Two genuine test-authoring
  bugs caught during RED, both fixed as test corrections, never assertion
  weakenings: (1) several tests called `session.cancel()`/`.validate()`
  directly on `MoveSession` instead of the module-level
  `cancel_move_session(session)`/`session.session.validate()`; (2) a
  three-step-chain test wrongly asserted zero violations *globally* after
  a same-class-section rotation — a cross-section teacher clash is a
  legitimate, unblocked possibility per the spec's own scoping, so the
  assertion was narrowed to the three cascade-touched cells specifically.
  17 tests.
- **FEAT-045** (`add_teacher`, `remove_teacher`, `reactivate_teacher`,
  `preview_reassign_all`/`reassign_all`, `list_open_slots`) — closes P4.
  `remove_teacher` deletes (not orphans) the `class_masters` row on
  purpose: orphaning it to the sentinel would make `check_class_master_locks`
  falsely report clean, since the period-1 `assignments` rows are
  *also* orphaned to the same sentinel by the same call. The mutation-check
  for this exact behavior initially passed against a naive orphan-instead-
  of-delete fake because the test asserted `COUNT(*) WHERE teacher_id=1`
  (trivially 0 either way) — fixed to assert `COUNT(*) WHERE
  class_section_id=1`, which correctly distinguishes deleted from
  orphaned. 24 tests.
- `ruff check`/`ruff format --check` clean on every commit; every feature's
  full-suite count and mutation-check reconfirmed green before committing.

### P5 — UI/Flet (FEAT-050–055) ✅ (commits `1737fbf`–`55c345f`) — **P5 CLOSED OUT**
`flet` was not installed anywhere in this project before this phase —
added to `requirements.txt` (CLAUDE.md's own mandated UI stack) and
installed (0.86.5). Per CLAUDE.md §6's UI carve-out, each feature split
into a small, genuinely pure helper (real RED→GREEN pytest tests, same
discipline as P4) plus the actual Flet screen (no pytest suite by
design — instead smoke-checked: does it import, build its control tree,
and respond correctly to a simulated button click, run directly against
real/golden-fixture data). Full suite grew from 398 (end of P4) → 404
tests across the phase (six pure helpers, one per feature), 0
regressions. Every screen's smoke-check actually exercised its real
interactive paths, not just construction — a genuine bar higher than
"imports without crashing."

- **FEAT-050** (`compute_status_summary`; `timetable/app.py`,
  `timetable/ui/grid.py`) — the app shell, grid, teacher/class toggle,
  status bar. First Flet-touching code in the repo. Smoke-testing caught
  two real Flet 0.86.5 API mismatches immediately: `ft.SegmentedButton`'s
  `selected` is a `list[str]`, not a `set`; ruff also flagged
  `requirements.txt`'s pin-check test (FEAT-031) as newly stale once
  `flet` was added — widened to a superset assertion rather than an
  exact-match one, so a legitimate later dependency doesn't retroactively
  break an earlier feature's test. 6 tests.
- **FEAT-051** (`place_assignment`, `auto_place_weekly`, `set_class_master`;
  `timetable/ui/builder.py`) — the builder screen. A genuine mutation-check
  gap caught and fixed: the original no-partial-insert test placed its
  full day at day=1 (checked first in the loop), which couldn't actually
  distinguish "pre-compute all targets, then insert" from "insert as you
  go" — fixed to use day=3. Smoke-testing caught `ElevatedButton`'s
  constructor uses `content=`, not `text=`. 10 tests.
- **FEAT-052** (`resolve_violation_highlights`, `CellHighlight`;
  `timetable/ui/cell_edit.py`, `validation_panel.py`) — cell click-to-edit
  with live `preview_reassign`-driven preview, plus the full validation
  panel. The per-kind ref-dispatch table was verified directly against
  every `check_*` function's actual `refs=` construction in
  `timetable/validation.py`, not guessed. Smoke-testing caught `Page` has
  no `open()`/`close()` in this Flet version — `show_dialog()`/
  `pop_dialog()` do. 8 tests.
- **FEAT-053** (`assign_open_slot`; `timetable/ui/assignment_picker.py`)
  — the thinnest P5 feature: a 3-way dispatch over `reassign`/
  `place_assignment`/`fill_tukra` keyed on `OpenSlot.source` (the field
  FEAT-045 gained specifically because this feature needed it). 6 tests.
- **FEAT-054** (`create_elective_block`, `edit_elective_block`,
  `preview_move_block`/`move_block`; `timetable/ui/elective_editor.py`)
  — `move_block` extends `PendingSession` usage beyond its
  `assignments`-only `stage()` by writing directly against the session's
  own `db` handle for the `elective_blocks` row (a legitimate, documented
  extension, not a workaround). A mutation-check on the `None`-room skip
  guard revealed it's actually redundant in this codebase — SQL's own
  `x = NULL` semantics already return no rows regardless of the guard's
  presence — so the mutation-check target was moved to the genuinely
  load-bearing `elective_blocks.day`/`.period` `UPDATE` instead. 16 tests.
- **FEAT-055** (`compute_move_cell_color`; `timetable/ui/chain_move.py`,
  `teacher_panel.py`, `export_button.py`) — closes P5. Required a
  `TYPE_CHECKING`-guarded import of `MoveSession` to avoid a real
  circular import (`timetable.operations` already imports `DAYS`/
  `PERIODS` from `timetable.views`) — caught by `ruff`'s `F821`, not by
  the tests. The "always a fresh DB lookup, never cached" claim is
  proven by a genuine 4-step round-trip cascade where one row is staged
  twice and ends up back at its original cell. Smoke-testing ran real
  interactive paths end to end: a full resolve→commit chain-move, a
  class-master removal surfacing its "needs new master" notice live in
  the panel, and an actual 12-file `Export All` run to a temp directory.
  6 tests.
- Two full-suite runs during this phase took anomalously long (1430s,
  3518s) against an otherwise-consistent ~10-13s baseline; investigated
  (no leaked files, disk not critically constrained) and found to be
  environment-external (not caused by test code) — confirmed by an
  immediate re-run returning to baseline speed both times.

### P7 — Packaging (FEAT-070) 🟡 (commits `c891418`, `dec3fc3`) — CODE DONE, PHYSICAL SMOKE-TEST STILL PENDING
`backup_database` (`timetable/db.py`) and `check_no_network_imports`
(new `timetable/packaging.py`, AST-based exact-match scan, mirroring
FEAT-031's own false-positive discipline) both implemented, tested (8
tests), mutation-checked, and green — full suite 412/412. Also carried
in an already-verified fix: `timetable/app.py`'s `ft.app(target=main)`
→ `ft.run(main)` (the former is deprecated in Flet 0.86.5).

**Two genuine, concrete build-process findings, not assumed from
CLAUDE.md's documentation alone:**
- CLAUDE.md §2's pinned command (`flet pack ... --onefile`) is stale for
  the installed Flet CLI (0.86.5) — `--onefile` no longer exists as a
  flag because single-file output is now the *default*; `-D`/`--onedir`
  is the current opt-out. The correct current command is
  `flet pack timetable/app.py --name TimetableManager`.
- `flet pack` depends on PyInstaller, which was not installed (not
  previously surfaced since nothing before this phase ever ran the
  build). Installed via `pip install pyinstaller` — a build-time tool,
  not added to `requirements.txt` (the running `.exe` doesn't need it).

**The actual build was run for real** (not assumed): `flet pack`
completed successfully and produced a working
`C:\projects\TimeTable\dist\TimetableManager.exe`. It is **136 MB** —
confirmed to be bloated by building from the full, shared Anaconda
environment rather than a clean venv matching `requirements.txt`
(FEAT-070.md §2.1's own explicit instruction) — the build log shows
matplotlib, PyQt5, Jupyter/zmq, sphinx, and paramiko all pulled in,
none of which this app uses. The build proves the packaging pipeline
itself works end to end; the file size is not representative of a real
release build. A follow-up build from a clean venv is recommended
before treating this `.exe` as the shippable artifact.

**Clean-venv rebuild done as a follow-up.** Created a fresh `.venv`,
installed exactly `requirements.txt` (no ad-hoc packages) plus
PyInstaller (build-time only, still deliberately absent from
`requirements.txt`), then re-ran `flet pack timetable/app.py --name
TimetableManager -y` from that clean environment. Result:
**73 MB** (down from 136 MB, a ~46% reduction) — confirms the earlier
diagnosis that matplotlib/PyQt5/Jupyter/sphinx/paramiko from the shared
Anaconda env, not the app's real dependency graph, caused the bloat.
This 73 MB `.exe` is the representative release artifact; the earlier
136 MB one should be treated as superseded (not deleted automatically —
both are gitignored `dist/` output, not tracked).
Build log showed two `WARNING: Library not found` lines for
`sqlite3.dll`/`libexpat.dll` — checked directly against the PyInstaller
`Analysis-00.toc`: both `_sqlite3.pyd` and `pyexpat.pyd` are present as
bundled `EXTENSION` binaries, so this is the well-known benign pattern
for conda-built Python (the DLLs are statically linked into the `.pyd`,
not separate files PyInstaller needs to find) — not a missing-dependency
risk, but flagged here since `sqlite3` is this app's entire persistence
layer and worth the user's attention during the physical smoke-test.
`check_no_network_imports("timetable")` reconfirmed `[]` immediately
before packaging, per FEAT-070.md §4's own instruction.
`build/`, `dist/`, `*.spec` added to `.gitignore` (discovered missing
while actually running the build — matches the existing `exports/`
"generated output, not source" treatment).

**Explicitly NOT done, stated plainly so this isn't mistaken for a
closed phase:** the physical smoke-test checklist (FEAT-070.md §4) —
double-clicking the `.exe` with no console/args, launching with the
network adapter physically disconnected, confirming every P5 screen
renders and responds inside the packaged build, and the subjective
"does it feel like one-click" check — needs the user's own machine and
hands. A GUI window launched from this session's own shell is not
visible on the user's desktop (confirmed directly this session via a
`python -m timetable.app` test) — the same limits apply to testing the
packaged `.exe`.

## P10 — Staffing changes (2026-08-24)

FEAT-090 could change *when* a period is taught but never *who* teaches it —
its own §8 said so — so a teacher could not be moved to another class at all.
The user asked for the other half: take a subject off a teacher, give it to
someone else, and have the app plan the cascade the same way the move flow
already does.

**What the old path did.** "Change teacher / subject" edited **one day** of a
five-day column, listed all 26 teachers with no availability information and
all 16 subjects regardless of the class, previewed a flat violations blob, and
applied through `reassign`, which commits without re-validating. Picking a busy
teacher produced a clash the user then owned — the exact situation Req 5 exists
to resolve.

### What was built

`unassign_column` takes a subject off its teacher for the whole week and keeps
the period: 630 stays intact and the slot reads "needs a teacher". It needed
**no new validator** — `check_teacher_clashes` already excludes the sentinel and
`check_vacancies` already counts an orphan as filled while flagging it open.
Orphaning rather than deleting matters more here than for a departing teacher:
no table records a class's subject set, so the orphaned row *is* how the class
keeps its subject.

`find_staffing_plans` seeds FEAT-090's search from a teacher-availability debt
instead of a target period, and searches two families — clear the teacher's way,
or bring the work to a period they are already free for. `_search` was refactored
into `_search_from` first, with the existing resolver tests passing **unedited**
as the proof nothing was re-derived. `StaffStep` joins `MoveStep`; `stage_step`
is now the one definition of how a step is applied, shared by the validation
gate, step approval and the journal.

`change_log` gained four nullable columns by `ALTER TABLE`, because a database
created before this feature already has the table and `CREATE TABLE IF NOT
EXISTS` would leave it short a column — undo would then fail on a journal it had
itself written. The teacher is journalled **per row**: a split-regular column
holds two teachers across the week, and one id could not put it back.

### Four bugs, three of them already live in the shipped app

1. **`_Board` treated "Unassigned" as a person.** Two orphaned columns at the
   same period in different classes collided on the key `(0, day, period)`:
   they reported each other as clashing, and `lift()` deleted the *other* one's
   entry, raising KeyError mid-search. Reachable today — removing a teacher
   orphans their whole workload — and invisible only because no fixture had
   orphans.
2. **The validation gate misread a moved row as new damage.** An open-slot
   violation carries the period of the row it describes, so relocating an
   unstaffed column turned five *existing* violations into five unseen keys and
   every plan was rejected. A class with one open period could not be
   rearranged at all.
3. **The target column masked its own blocker.** `_Board.busy` maps a
   (teacher, day, period) to exactly one column, so building the board with the
   restaffed column already in it overwrote the entry for the blocker being
   searched for — the whole "clear their way" family returned nothing at any
   budget, depending on nothing but which class-section loaded last. Found only
   by running against the real timetable, where it hid the *better* answer.
4. **Ranking hid an entire family.** Every "move the work" plan touches one
   class-section and every "clear their way" plan touches two, so the
   fewest-classes tie-break sorted all six of one ahead of all six of the other:
   the default five options were six spellings of one idea. Plans are now taken
   one per approach, with the period the user actually asked for first.

Also tidied: `open_extra_period_flow` built a "busy with …" label it could never
display, because it filtered to free teachers first. That logic now lives once
in `pickers.teacher_options_for_period`, shared by both callers — the tukra flow
filtering busy teachers out, the staffing flow deliberately keeping them, since
there a busy teacher is the whole point.

**The per-day dialog survived, but not as the default.** The Class Editor now
routes a regular cell to the whole-week flow, yet the Grid tab still opens
`build_reassign_dialog` — and it needs to, because a single cell is exactly
what a grid click means and an extra period has no column at all. What it must
not do is look like a full edit while changing one day of five. It now names
the day and period it is on, says the subject runs all week, and offers *"Do
this for the whole week…"* into the staffing flow. The offer appears only for a
regular slot with a refresh bus to notify: a tukra has no week to change, and
without a bus nothing would tell the screens the timetable had moved.

**Workload is reported, not enforced.** All 26 `target_periods` are met exactly
and sum to exactly 630, so any staffing change puts one teacher over and another
under. Refusing on that would reject the feature; hiding it would be dishonest.
The chooser states it: *"Sana 26 → 31 of 26 · Shagufa 26 → 21 of 26"*.

### Measured on the real timetable

Unassign 10A period 4: 630 rows intact, **0 structural violations**, 5 open
slots. Giving it to Sana (who teaches 8B at that period): **3 steps, 0.14 s**,
outstanding clashes 5 → 5 → 0 with a second connection seeing nothing on disk
until commit, then 0 violations, then undo restoring **every row exactly**.
Over 25 random staffing requests: **25 resolved**, plans of 1–6 steps (median
4), **average 0.06 s, worst 0.11 s** — 15 keeping the asked-for period, 10
moving the work.

**580 tests passing**, `ruff check` clean. Still owed by a human: the flow in
the running app. Synthetic input does not reach the Flutter window on this
machine, so no click made here is evidence (P8-OVERVIEW §5).

## P11 — Drag-and-drop staffing, and the plan seen on the grid (2026-08-26)

The planner was finished; what was missing was a way to *reach* it by gesture
and a way to *see* a plan instead of reading it. Both are UI-only —
`resolver.py`, `validation.py`, `operations.py` and `db.py` are untouched by
this whole phase.

### The gesture had to be given a meaning first

A teacher-grid cell is `(teacher, period)`, so dragging a filled cell onto
another teacher's empty cell says two things at once, and **neither planner
entry point accepts both**: `find_resolution_plans` takes a target period but
emits only `MoveStep`, whose sole write is `SET period = ?`; `find_staffing_plans`
takes a target teacher, but its `period` argument is the *origin* column and
family (b) picks the destination itself. Rather than approximate, this was put
to the user: **the teacher wins, the period is advisory**. `advisory_note` then
names the dropped-on period in every branch alongside the period the selected
plan actually uses, re-evaluated per selection because different plans answer
it differently. Honouring the dropped-on period as a constraint would need a
`target_period` parameter on `find_staffing_plans` — a backend change, so it
stays out of scope and is recorded as such.

### What was built

`cells_for_step` projects a step onto grid cells and nothing else. The two kinds
of step land differently, and the difference is worth seeing: a `MoveStep`
blinks two periods of **one row**, a `StaffStep` blinks one period across **two
rows** — changing *when* versus changing *who*, for free. Both sides are sets,
because a split-regular column is held by two teachers and blinking one of them
would show half the truth. The sentinel is filtered out: `generate_teacher_view`
excludes teacher 0, so an unstaffed column has no row at all.

`BlinkController` sequences it. Cancellation is a **generation counter** — a
frame returns at the top if it moved — so "switching plans cannot interleave two
sequences" is structural rather than careful. Restoration is from a
**per-cell snapshot**, never a constant: the dragged cell is provisional red
*underneath* its blink and one cell can be step 1's destination and step 2's
source, so a blanket reset to `bgcolor=None` would silently wipe the first and
mis-restore the second. A step whose cells are all off-screen still takes its
full turn, so the written list cannot drift out of step with the grid.

The chooser was **extended, not duplicated**: one optional `ChooserHooks`
carrying five seams, and the first test written was the one asserting that
with `hooks=None` both existing callers render exactly what they always did.

### No new dependency for the async tests

`pytest-asyncio` is not installed and is not in `requirements.txt`; `anyio` is
present only because flet depends on it. Building the suite on another
package's transitive dependency would be a hidden dependency, so `sleep` and
`spawn` are injectable instead and the tests drive the coroutine with stdlib
`asyncio.run`. No `async def` test functions, no new requirement, no skips —
and the cancellation test became exact rather than timing-dependent.

### Bugs and corrections

1. **The drop handler blew up in class mode.** It began as a closure in the row
   loop with `dst_teacher=row.teacher_id` as a default argument; defaults
   evaluate at `def` time and that `def` also runs when rendering the *class*
   grid, where a row has no `teacher_id`. The shape of the row, not the mode,
   decided whether the grid built at all. Caught by the existing reachability
   suite, which is exactly what it is for. Hoisted to a module-level helper.
2. **`ft.Badge`'s caption is `label`, not `text`** — the constructor rejects
   `text` outright rather than ignoring it. Now recorded with the other Flet
   0.86 facts.
3. **A test asserted the wrong relation.** The "fresh step Texts" check used
   `!=`; `ft.Text` is a dataclass with value equality, so two rebuilt lines
   carrying the same sentence compare *equal* while being different controls.
   Freshness is an identity question, and the assertion now asks it that way.
   The code was right.
4. **A test helper could not see dialog titles.** `_rendered` walked
   `controls`/`actions`/`content` but not `title`, so a "Which one?" assertion
   failed against a dialog that was in fact correct. The traversal was fixed,
   never the assertion.

### Measured / still owed

**609 tests passing**, `ruff check` clean, zero skips, no new requirement.

Nothing about the *gesture* is verified, and cannot be here: drag, drop, blink,
badge and scroll are precisely what synthetic input cannot reach on this
machine. `docs/manual-tests/FEAT-092.md` is therefore a deliverable of the
phase, written **before** the code, with 16 numbered items against the real
roster. It ships with its boxes unticked, which is an accurate statement of
where the feature stands.

## FEAT-093 — three fixes from using FEAT-092 for real (2026-08-27)

FEAT-092 was packaged and used. Three things came back and all three were fair.

**The plan window sat on top of the grid it was describing**, and its modal
barrier greyed out what showed through — the feature's whole point, *see the
plan rather than read it*, defeated by its own dialog. It is now pinned to the
top of the screen with a transparent backdrop and a capped, scrolling height.
Top rather than beside the grid because the top clears the lower two-thirds on
*any* screen width, including the 1366-wide laptops this may run on, where there
is no free space beside the grid at all.

**The blink ran once** and was over before the user had found the row. It now
cycles until they act. This needed no new teardown: the generation counter was
already the cancellation mechanism and `stop()` was already called from all four
exits, so "stops the instant they switch plans, confirm, cancel or dismiss" came
free. `_MAX_PASSES = 500` is a safety cap, not a feature — it turns a missed
teardown from a hot loop into a stopped animation.

**A same-teacher drop was refused** and pointed at the Class Editor. Writing the
spec showed the refusal was protecting nothing. FEAT-092 §1.1 argued that a drop
says two things at once and no planner takes both — but that only ever applied
to a drop onto a *different* teacher. A same-teacher drop is a pure period
change, which is precisely and only what `find_resolution_plans` answers, and
unlike the staffing path it **has** a target-period argument, so the dropped-on
cell is honoured exactly rather than treated as a hint. `advisory_note` needed no
change either: a move plan has no `StaffStep`, so it already returned `None` — a
branch written for a hypothetical caller that had now arrived.

Two consequences of removing that refusal, both worth naming. The "Which one?"
ambiguity check sat *below* it and so had never run for this path; it does now.
And the two dead ends read differently — telling someone "no way to give this
period to that teacher" after they dropped on the same teacher describes
something they did not ask for.

### The defect this phase actually taught

`anchor_top` was implemented, tested and **committed inert**: the chooser
honoured the flag and `grid_dnd` never set it. The tests exercised the chooser
directly, so they proved the seam worked and said nothing about whether anybody
pulls it. That is exactly the gap CLAUDE.md §6's reachability rule exists for,
arriving in a change small enough to feel exempt from it. Fixed in its own
commit with a test that drives a real drop, proven RED against the previous one.

A test-harness gap surfaced with it: selecting a plan starts the blink, whose
default `spawn` is `page.run_task`, which `FakePage` has not got. The controller
carries a `spawn` seam for exactly this reason, so the test collects the
coroutine. Wrong-reason RED is not RED.

One earlier test was **deleted rather than repaired**:
`test_dropping_on_the_same_teacher_is_refused_not_planned` pinned behaviour this
feature deliberately removes. A comment stands where it was, naming its
replacement, so the removal is visible in the file and not only in a commit
message. Manual checklist item 9 was superseded the same way — it would
otherwise have contradicted item 19.

**621 tests passing**, `ruff check` clean, zero skips, no new requirement. Items
17-21 of `docs/manual-tests/FEAT-092.md` are owed by a human exactly as 1-16
are.

## FEAT-094 — the plan docks beside the grid (2026-08-27)

The user reported that FEAT-093's top-anchored window *still* covered the grid.
They were right, and the approach could not have worked. Worth writing down
plainly, because two rounds were spent on it:

> **An `ft.AlertDialog` is an overlay.** It is drawn above the page, always.
> Anchoring it only chooses *which part* of the grid it covers.

The blink exists so a cascade can be watched instead of read; a window that
covers what it describes defeats the feature it belongs to. So on the Grid tab
the plan stopped being a dialog and became part of the tab's own layout.

**Beside the grid, with a fallback.** The user chose the side panel (the grid
keeps full height, so more rows stay visible — and a `StaffStep` blinks two rows
that can be far apart) but said the screen varies. Those combine into: dock right
at ~1600px or wider, drop to a bottom strip below that, and dock right when the
width is unknown. Letting the grid scroll sideways would have kept the panel
everywhere and was rejected on purpose — `grid.py`'s docstring records that *one
axis of scrolling owned by one control* is what finally made the teacher list
reliable, after a version where only the first eight teachers were reachable.

**Both dialogs were split into a body and a wrapper.** `PlanBody` carries
controls and actions; the Grid tab puts them in a panel, the Class Editor puts
the same objects in an `AlertDialog`. The first tests written were the two
saying nothing changed for the Class Editor.

### The layout trap, found by checking rather than hoping

A Row's `vertical_alignment` defaults to **CENTER**, which does not stretch its
children. Left alone, the grid Column would have sized to its content and
`rows_view`'s `expand=True` would have bounded nothing — and a scroller that
believes everything fits refuses to scroll. That is exactly the bug CLAUDE.md §8
records. The Row uses `STRETCH`, and a test walks from the `ListView` up to its
Row and asserts it, so the default cannot creep back.

### The reachability trap, twice

FEAT-093 shipped `anchor_top` **inert** — implemented, tested, and never set by
anything. This feature nearly repeated it: `open_drop_flow` accepted a `host`
and `grid.py` did not pass one, which would have raised `AttributeError` on the
first drop rather than merely doing nothing. Caught before the commit this time,
by a test that fires a real `DragTarget` on the real grid and asserts the host
that arrives *is* the grid's own. Proving a parameter is accepted is not proving
anybody supplies it.

`anchor_top` itself is now **deleted**, along with its three tests. Nothing sets
it once the panel exists, and dead code with a passing test is worse than no
code — the test goes on asserting something true about a feature nobody can
reach. Removing it is the honest consequence of a better answer arriving; the
schedule for it moved a layer earlier than the spec said, because extracting the
body dropped its behaviour and leaving three tests red across a commit to honour
a table would have been worse.

Manual checklist items 17 and 21 are superseded and struck — nothing can hide
behind a window that no longer exists — and 22-25 added, of which **23 is the
one that matters**: with the panel open, does the teacher list still scroll to
the last teacher?

**635 tests passing**, `ruff check` clean, zero skips, no new requirement.

## P12 — the post-release round (2026-08-28)

Four independent issues, specified separately and built one at a time:
FEAT-095 edit a teacher, FEAT-096 class-filtered subjects, FEAT-097 rollback
and action history, FEAT-098 the Export tab.

Recon came first and changed three of the four before a line was written.
`change_log` turned out to be **empty in both production databases**, so
superseding it cost no data. The requirement "the software currently has no
rollback" was not quite right — rollback existed for 1 of 20 committing verbs,
so the gap was coverage. And "the same subject of one class may go to two
teachers" was **already true and already happening**: 7A Computer, two periods,
two teachers, in the live data.

### What each one turned on

**FEAT-095** could not reach the 630 law *structurally* — `assignments`
references `teachers` only through `teacher_id`, and `id` is not editable — so
the acceptance criteria measured that with SQLite's trace callback (1 write to
`teachers`, 0 to `assignments`) rather than asserting it.

**FEAT-096**'s filter had to be a default, not a cage. The subject set is
derived from a class's own rows, and a fresh database has none — an
unconditional filter would have handed the Builder an empty dropdown and made
starting a timetable impossible.

**FEAT-097** records through SQLite **triggers** rather than a helper called
beside every write. 27 write statements across three modules, and a call-site
helper is correct only while every future author remembers; a history that is
silently 90% complete is worse than none because it looks complete.

**FEAT-098**'s font risk was confirmed from the build's own manifest —
`Analysis-00.toc` mentioned `reportlab` 194 times and `Vera*.ttf` zero times.
PyInstaller collects reportlab's modules and not its data, so the font would
have worked in development and failed on the school's machine.

### Bugs found by tests rather than by reading

- `commit_plan` recorded **zero** steps: `approve_next_step` stages before
  `commit_plan` opens its action, so sessions now open theirs when they open.
- `sqlite3.executescript` implicitly **commits**, discarding the migration's
  `BEGIN` and leaving tables behind after a forced failure.
- Both seed files carry `PRAGMA user_version = 1`, silently undoing a
  migration that ran before seeding.
- Every verb crashed on a database without the history tables; an unmigrated
  database must stay usable and simply record nothing.
- A drop handler's default argument evaluated in class mode, where a row has
  no `teacher_id`.

### Measured

Migration on a copy of production: `user_version` 1 → 2, 630 → 630 periods
byte-identical, 0.009s, 3 triggers, idempotent. A real edit through `reassign`:
one action, one step, rolled back to a byte-identical 630.

Exports regenerated from the live timetable: concise **842×595 landscape on one
page** (matching the sample after cell padding was cut from reportlab's 6pt
default), detailed **595×842 portrait**, monochrome, and Vera drawing every
visible glyph — 211 body cells, the 22pt title, the 11pt subtitle, the footer.
One unused `/Helvetica` resource selection remains from reportlab's initial
canvas state and draws nothing.

**744 tests passing**, `ruff check` clean, zero skips, no new dependency.
Four manual checklists are owed by a human: FEAT-095 (20 items), FEAT-096 (20,
item 16 blocking), FEAT-097 (23, section A blocking), FEAT-098 (25, item 1
blocking).

## FEAT-099 — steps you click, and one undo per press

Two reports from using P11/P12 for real, unrelated in the code.

**The blink cycled the whole plan and could not be held on one step.** Its steps
are links now: selecting a plan animates nothing, clicking a step blinks that
step's two cells continuously until another is clicked, and FEAT-093's
whole-plan loop moves behind a "Play all steps" button. The clicked step keeps
its own number on the badge. Links work in the approval walk-through too, which
FEAT-093 §6 had listed as out of scope. A step whose teacher row is hidden by
the search box clears the filter first — a filtered-out row is absent from the
registry, so the blink would otherwise have painted nothing.

**Roll back undid two changes at once — and this was a bug, not a missing
feature.** Strict LIFO, one action per press, the button shifting to the
next-newest: all of it was already specified (FEAT-097 §1.2, §8) and already
implemented. What failed is that two gestures were recorded as ONE `action_log`
row. `close_action` reset the recording pointer without committing, every
wrapped verb commits *inside* its block, so the last committed pointer value was
the action's own id — and the next `db.rollback()`, which every preview
performs, restored it. The following verb then joined the stale action. The fix
is that `close_action` commits the pointer.

Separately, `place_assignment` and `apply_timetable_import` were named in
FEAT-097 §5 but never wrapped, so adding one period by hand or importing once
left untracked writes that disabled **every** Roll back button permanently.

### Why 748 green tests said nothing

Recorded because it is the second time this project has had a green suite over
something the user could not use. Every FEAT-097 action test commits *after* the
`with` block, which flushes the reset; production commits *inside* it. The tests
were exercising an ordering that never occurs, and no test ran
`preview → verb → preview → verb` at all. The sweep for unwrapped verbs parsed
only `operations.py`, so the unwrapped importer was invisible to it. Both gaps
are closed: the new tests mirror production's commit ordering, and the sweep
parses `importer.py` too.

**755 tests passing**, `ruff check` clean, zero skips, no new dependency, no
schema change. A fifth manual checklist is owed: FEAT-099 (22 items, items 13
and 15-19 the ones that matter). Per CLAUDE.md §8 the blink cannot be verified
here at all — synthetic input does not reach the Flutter window.

## FEAT-100 — Computer Science, and merging extras into a weekly subject

The school added Computer Science for classes 1-5. The request read as two
small things — put it in the dropdowns, and join up some extra periods — and
recon turned both into something larger before a line was written.

### The dropdown half was a one-way door

FEAT-096 filters every subject dropdown to the class's own subjects, derived at
read time from that class's regular rows. Class `1`'s derived set is English,
General Knowledge, Islamiat, Maths, Urdu. A subject a class has never been
taught is not in the set, cannot be picked, and therefore never enters the set.
There was no way to add any new subject to any class, ever.

FEAT-096 §4.1 had anticipated exactly this and specified a "Show all subjects"
checkbox. `subject_options(..., include_all=True)` was built for it and has
been sitting in `ui/pickers.py` since — and no screen ever passed it.
`include_all=True` appeared nowhere in `timetable/`, only in
`tests/test_feat096.py`. The escape existed, was tested, and was unreachable:
the same shape as the defect CLAUDE.md §6 was written after, in the very
feature that was supposed to have learned the lesson. `subject_picker` now
returns the dropdown and its checkbox together, and all six filtered screens
use it.

### The merge half moves two things, not one

Every class-section already fills all seven periods. A primary class's extras
are whole period columns — class 1 spends period 3 on Nazra for three days and
Islamiat for two — so seating a weekly subject means claiming one of those
columns.

The trap is that `check_conservation` compares live row counts against
`SUM(capacity)*5` and `SUM(extras)*5`. Flipping five rows from tukra to regular
without moving `class_sections` reports a composition mismatch against counters
that no longer describe the class. So the merge moves both halves, in one
transaction, and — the part that is easy to miss — **so does the preview**, or
the preview warns about a mismatch the commit never makes.

### What 757 green tests would not have caught

`action_step` records `assignments` and only `assignments`: `assignment_id
INTEGER NOT NULL`, three triggers, all `ON assignments`. A merge journalled
under that scheme is undone by putting five rows back and leaving `capacity`
and `extras` merged — an undo that silently breaks the 630 invariant, which is
worse than an undo that refuses. Nothing in the suite watched for it, because
nothing before FEAT-100 ever wrote to `class_sections`.

`ensure_capacity_log` adds `action_capacity_step` and a trigger on
`AFTER UPDATE OF capacity, extras`, and `rollback_last_action` replays those
alongside the row steps. Unversioned and idempotent like `ensure_split_registry`
rather than gated on `user_version` like FEAT-097's migration: it is one table
and one trigger, both `IF NOT EXISTS`, and a second version constant for a
second migration function would have been the more confusing of the two.

### Bugs the tests found rather than the reading

- `subject_picker(db, lambda: _chosen_class())` in the Builder resolved the
  callable during construction, three lines before `_chosen_class` was defined.
  `NameError` on eight UI tests at once.
- FEAT-096's textual guard counts `subject_options(` calls carrying a
  `class_section_id`. Two screens passed the class positionally and read as
  unfiltered. Naming the parameter is clearer anyway, and the guard now counts
  `subject_picker` too.
- `_check_unmergeable` guarded `capacity <= 5` and `extras >= 2` as separate
  refusals with different messages. Since `capacity + extras` is fixed at the
  length of the school day those are one condition stated twice; the second was
  dead. Folded into one.

### The one that got through, and why

Shipped, built, and reported as done. Then: "computer science is not showing in
any list."

`subject_picker`'s checkbox rewrote `dropdown.options` and told Flet nothing.
Every other dynamic dropdown in this app is refreshed from the bus, and
`app.py` subscribes `page.update` last so the repaint follows for free; a
dialog's own checkbox sits outside that path and has to ask. It never did, so
ticking the box changed the model and left the screen exactly as it was —
which from the user's chair is indistinguishable from the subject not existing.

The test that should have caught it read `subject_dd.options` and found
Computer Science there, because the model was always right. It asserted the
half that worked. This is the FEAT-091 lesson wearing new clothes: the suite
proved the behaviour existed in memory and said nothing about whether a person
could see it. `test_ticking_show_all_repaints_the_screen` now asserts
`page.update_count` moved, and was checked by breaking the fix and watching it
fail.

A second thing was wrong by design rather than by accident: the merge dialog
opened class-filtered. That dialog exists to give a class a subject it has
never been taught, so the one list that must never be narrowed to "what this
class already teaches" was narrowed to exactly that. It now opens widened.

### Measured, on the real timetable

Against `data/timetable.db` (630 assignments, all 26 teachers at exactly their
target, so no spare capacity anywhere): the migration adds Computer Science as
id 17, creates the journal, moves no period, leaves `run_all_validations` at
zero, and is idempotent across opens. Twelve primary columns are mergeable.

Placement was computed, presented, and **not applied** — the user's call. Worth
recording why the answer was not obvious: those twelve columns are not empty.
They teach Urdu 18, PT 17, English 9, Tables 5, Maths 4, Nazra 3, Islamiat 2,
General Science 2 — 60 periods, of which seating CS in seven classes would
consume 35. The two candidate principles differed by three PT periods. That is
a curriculum decision, not an optimisation.

One structural finding stands regardless: 4A, 5A and 5B have a single extra
column each and it is period 7 in all three, while only two teachers are free
at period 7 on all five days. **At most seven of the eight primary classes can
be given CS** until a regular column is moved to free a third.

**798 tests passing**, `ruff check` clean, zero skips, no new dependency. Two
schema additions (one seed row, one journal table plus trigger), both additive
and idempotent, `user_version` unchanged. A sixth manual checklist is owed:
FEAT-100 (24 items; items 16-17 are the ones that matter, since undo after a
merge is the failure this feature was most at risk of). Per CLAUDE.md §8 none
of it can be verified here — synthetic input does not reach the Flutter window.

## FEAT-101 — the diary timetable, a fifth export

The principal's hand-typed `docs/Diary_Time_Table.xlsx` is now generated:
one block per class, whole names, canonical subjects, Roman periods, A/B side
by side. It is a fifth rendering of `assignments`, so there is no schema change.

### Measured, on the real timetable
- Exported XLSX spans A1:G121, the same as the sample, with every heading in
  the same position.
- All 26 teacher names strip their designation cleanly.
- PDF: 3 portrait pages, no grade split across a page.
- A per-class diff against the sample shows only expected differences: the
  wording chosen (`General Knowledge` for `GK`, `Computer` for the sample's
  `Computer Science`), the 9th/10th electives that the live database records
  as single rows rather than as `elective_blocks`, and two cells whose data
  disagrees (7 A VII, Class 1 III).

**827 tests passing**, `ruff check` clean. FEAT-031/098's "twelve files"
assertions now count fifteen (5 kinds × 3 formats). A manual checklist is owed:
`docs/manual-tests/FEAT-101.md` (9 items).

## FEAT-102 — period 1 and the Comp/Bio pair, locked

The user saw plans that moved period 1 (the class teacher's) and the 9th/10th
Comp/Bio period (half of each section in the lab, half for Biology), either of
which produces a clash when chosen.

### Why the existing locks did nothing
Every lock point keyed off data the live timetable lacks: period 1 was locked
only with a `class_masters` row (there are 0), and Comp/Bio only as
`elective_block` rows (there were 0; it was entered as four plain columns). The
rule is now unconditional for period 1, and the live Comp/Bio rows are paired
once on launch.

### Bugs found on the way
- Undo journalled `assignments` and the class counters, but never
  `elective_blocks`: undoing a block's creation left an orphan, and undoing
  `move_block` left the block at its new period. Both are fixed by
  `action_block_step`.
- An always-on auto-pairing would have silently redone a pairing the user had
  undone, so it records itself in `app_migrations` and runs once.
- Eighteen existing tests used period 1 as a convenient example column. Each
  now uses periods 2-4 with the same cascade shape. Three FEAT-020/030 tests
  pinned "teacher sees own section only" for electives, which the user has
  now reversed.

### Measured, on the real timetable
Pairing: 2 grades, 10 blocks, 0 violations. Sweep: 620 move requests, 461
plans offered, **0** touching period 1 or the pair. 22 columns locked.

**851 tests passing**, `ruff check` clean. Manual checklist owed:
`docs/manual-tests/FEAT-102.md` (14 items).

## Open threads / decisions deferred

- Computer Science is not yet seated in any class (FEAT-100 §7.1). The
  mechanism ships; which extra column each of the eight primary classes gives
  up is a curriculum decision the user makes in the Class Editor. Note 4A, 5A
  and 5B share period 7 as their only extra and only two teachers are free
  there all week, so the eighth class needs a regular column moved first.
- Class-master assignments — not yet known, filled in P5 builder.
- Elective block day/period — teacher pairs known (9=Bilal/Sadia,
  10=Bilal/Maryam), exact slot TBD.
- Auto-resolver algorithm (P6/FEAT-061) — approach TBD.
- SMTP email-send — deferred past v1.
- `elective_blocks` has no `UNIQUE(grade)` constraint even though the
  documented intent is exactly one weekly block per grade (FEAT-020.md §8
  Q4) — FEAT-020 handles a second same-grade block defensively at the
  render layer; whether P0/FEAT-002 should add the constraint remains
  unresolved, same treatment as the `target_periods` gap above.
