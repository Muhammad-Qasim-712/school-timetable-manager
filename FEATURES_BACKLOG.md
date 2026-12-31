# FEATURES_BACKLOG.md — School Timetable Manager

> **Note for readers.** This is the project's working history, written while the
> app was built for a real school. Staff names were replaced with invented ones
> before publication. `data/seed_data.sql`, `sample_files/`,
> `docs/Diary_Time_Table.xlsx` and `data/timetable_2026-27.csv` held real data
> and are not published, and commit hashes refer to a private repository.

Atomic, dependency-ordered features derived from `SPEC.md` (§8 build order, §10 traceability) and `MY_REQUIREMENTS.md`.
Execute top-to-bottom: a feature may start only when its **Upstream Dependencies** are done and green.
`Req` column links each feature to the requirement(s) it satisfies. Follow TDD (green-first) per CLAUDE.md §6.

Legend for phases: **P0 Data → P1 Core Logic → P2 Views → P3 Exports → P4 Mutations → P5 UI → P6 Solver → P7 Package.**

---

## P0 — Data foundation

### FEAT-001 — Schema & DB init
Scope: Create the SQLite schema (all tables from SPEC §2) and a `db.py` that initializes a fresh database and opens connections. Includes the "Unassigned" sentinel teacher (id 0).
Upstream: none.
Req: 6, 12a, 13, 14 (structural).
Functional goals:
- [ ] All tables created: `teachers`, `subjects`, `class_sections`, `assignments`, `elective_blocks`, `class_masters`.
- [ ] All CHECK constraints present (day 1–5, period 1–7, regular-vs-tukra rule).
- [ ] `sqlite3` foreign keys enabled; parameterized access only.
- [ ] Sentinel teacher id 0 inserted on init.

### FEAT-002 — Seed loader
Scope: Load `seed_data.sql` (27 teachers, 16 subjects, 18 class-sections) into a fresh DB. Provide a re-seed/reset helper for tests.
Upstream: FEAT-001.
Req: 6, 10, 13, appendix data.
Functional goals:
- [ ] Seed loads without error.
- [ ] `class_sections` capacities sum to 570 regular + 60 extras = 630.
- [ ] Subjects carry short forms; Library absent.
- [ ] In-memory (`:memory:`) seed fixture available for tests.

### FEAT-003 — Domain models
Scope: Dataclasses for `Teacher`, `Subject`, `ClassSection`, `Assignment`, `ElectiveBlock`, and a `Violation` value object. Pure data, no logic.
Upstream: FEAT-001.
Req: architecture (CLAUDE.md law 4).
Functional goals:
- [ ] Type-hinted dataclasses matching schema columns.
- [ ] `Violation = {kind, day, period, detail, refs}`.
- [ ] No Flet / no I/O imports.

---

## P1 — Core logic (the heart — test hardest)

### FEAT-010 — `compress_days` helper
Scope: Given a cell's per-day assignments, produce display strings with `(1,2,3)` day-split notation; omit suffix when all 5 days present. Short-form aware (regular `short_form`, tukra `custom_short`).
Upstream: FEAT-003.
Req: 9, 10, 12a.
Functional goals:
- [ ] Full-week cell → no suffix.
- [ ] Partial days → `Subject Class(1,2)`.
- [ ] Multi-part cell → `Urdu/Irfan(1,2), PT/Irfan(3,4,5)`.
- [ ] Split-regular render `P.St/Zulfiqar(1,2,3), TJQ/Haroon(4,5)`.

### FEAT-011 — Conservation check (master invariant)
Scope: `check_conservation(db)` derives expected totals from `class_sections` and verifies every cell is assigned exactly once, totals match, and 570/60 composition holds.
Upstream: FEAT-002, FEAT-003.
Req: 13.
Functional goals:
- [ ] Expected total derived, never hard-coded 630.
- [ ] Reports count-0 (hole) and count-≥2 (double-book) cells.
- [ ] Regular-vs-tukra composition validated.
- [ ] Headline status string ("628/630 assigned…").

### FEAT-012 — Split-regular partition check
Scope: `check_split_regular(db)` ensures any multi-teacher regular slot partitions Mon–Fri exactly once — no gap, no overlap.
Upstream: FEAT-011.
Req: 12a.
Functional goals:
- [ ] Valid P.St+TJQ partition passes.
- [ ] Gap day → violation.
- [ ] Overlap day → violation.

### FEAT-013 — Clash, vacancy, period-count checks
Scope: `check_teacher_clashes`, `check_vacancies` (capacity-aware; AB & elective cover both sections; tukra empties are slack not holes; orphans flagged as open), `check_period_counts` (per-teacher target ± delta).
Upstream: FEAT-011.
Req: 1, 4, 5, 6, 11.
Functional goals:
- [ ] Teacher double-booking detected at day-grain.
- [ ] Vacancy respects capacity and combined/elective coverage.
- [ ] Empty tukra not counted as vacancy.
- [ ] Under/over target reported with delta.

### FEAT-014 — Class-master lock check
Scope: `check_class_master_locks(db)` enforces master teaching period 1 on all 5 days of their class-section.
Upstream: FEAT-011.
Req: 3.
Functional goals:
- [ ] Correct master P1 all-days → clean.
- [ ] Missing / wrong-teacher P1 → violation.

### FEAT-015 — Elective-block integrity check
Scope: `check_block_integrity(db)` — both sections' slot consumed by electives, both teachers free, rooms don't collide.
Upstream: FEAT-011.
Req: 1.
Functional goals:
- [ ] Valid 9/10 block → clean.
- [ ] Overlapping teacher or section conflict → violation.

### FEAT-016 — Validation aggregator + golden test
Scope: `run_all_validations(db)`; plus the golden regression fixture (known-good full timetable) asserting zero violations and 630 total.
Upstream: FEAT-011..015.
Req: all rule reqs.
Functional goals:
- [ ] Aggregates all `check_*` into one list.
- [ ] Golden fixture green; regression anchor established.

---

## P2 — Views

### FEAT-020 — Teacher-wise & class-wise view generators
Scope: `generate_teacher_view(db)` and `generate_class_view(db)`, both from the same tables via `compress_days`; teacher view has per-day + weekly totals; class view uses `Subject / ShortName` and combined elective cells.
Upstream: FEAT-010.
Req: A (consistency), 1.
Functional goals:
- [ ] Both views regenerate from one source (never disagree).
- [ ] Elective cell renders combined class-wise, split teacher-wise.
- [ ] Totals correct.

---

## P3 — Exports

### FEAT-030 — Shape functions for the four formats
Scope: One data-shaping function per format (concise teacher, concise class, detailed-per-class, detailed-per-teacher) returning structured rows.
Upstream: FEAT-020.
Req: 2.
Functional goals:
- [ ] Four shapes match the school's existing layouts.
- [ ] Split-regular & elective cells render correctly in each.

### FEAT-031 — Three writers (XLSX / PDF / CSV) + Export All
Scope: `to_xlsx`, `to_pdf`, `to_csv` consuming the shapes; formats 3&4 multi-sheet (XLSX) / per-page (PDF) / zip-of-CSVs; one "Export All" producing 4×3 files.
Upstream: FEAT-030.
Req: 2 (PDF+CSV+Excel).
Functional goals:
- [ ] 12 files generated to `exports/`.
- [ ] PDF page-break per class/teacher for detailed formats.
- [ ] CSV zip for detailed formats; flat CSV for concise.
- [ ] reportlab bundles into build (verified).

---

## P4 — Mutations (transactional preview)

### FEAT-040 — Transactional preview core
Scope: Pending-session model + `preview_*` pattern: compute effect in memory → return violations → commit only on approval; cancel reverts.
Upstream: FEAT-016.
Req: 4, 5 (safety), A.
Functional goals:
- [ ] No compute-function commits silently.
- [ ] Cancel leaves DB untouched.
- [ ] Round-trip test: apply→approve→re-validate consistent.

### FEAT-041 — Subject change with clash preview
Scope: `preview_reassign` + `reassign` — change a teacher's subject, see resulting violations before committing.
Upstream: FEAT-040.
Req: 4.
Functional goals:
- [ ] Preview lists new clashes; Apply/Cancel.
- [ ] Commit only on approval.

### FEAT-042 — Tukra operations
Scope: `fill_tukra` (subject_id OR custom label + auto-short), `rename_tukra`, `clear_tukra`, `list_open_tukry`; per-day fills supporting day-splits.
Upstream: FEAT-040.
Req: 7, 8, 9, 10.
Functional goals:
- [ ] Fill with regular subject (re-teach) or custom label.
- [ ] Auto-suggest short form, editable.
- [ ] Day-split tukra supported; rename anytime.

### FEAT-043 — Split-regular builder op
Scope: Set a regular slot as a day-partition across two teachers/subjects in one action; enforces `check_split_regular`.
Upstream: FEAT-040, FEAT-012.
Req: 12a.
Functional goals:
- [ ] One action sets days 1–3 / 4–5 parts.
- [ ] Rejects gap/overlap.

### FEAT-044 — Chain-of-clashes move (Mode A, guided manual)
Scope: `start_move` / pending cascade / `commit_move_session` / `cancel_move_session`; highlight yellow/red/grey; commit only when no red; atomic.
Upstream: FEAT-040.
Req: 5.
Functional goals:
- [ ] Cascade prompts for each displaced slot.
- [ ] Locked cells (master P1, elective) protected.
- [ ] Atomic commit; full revert on cancel; changes highlighted.

### FEAT-045 — Teacher lifecycle
Scope: `add_teacher`, `remove_teacher` (asks keep-inactive vs delete; orphans slots), `reassign_all` (bulk handover), `list_open_slots(search=…)`, reactivation.
Upstream: FEAT-040.
Req: 11, 13 (open-slot picker).
Functional goals:
- [ ] Remove orphans slots to Unassigned (never deletes).
- [ ] Ask each time: keep vs delete.
- [ ] Bulk handover AND slot-by-slot both work.
- [ ] `list_open_slots` searchable by class/subject/day/period.

---

## P5 — UI (Flet)

### FEAT-050 — App shell + grid with teacher/class toggle
Scope: Flet entry point; grid view rendering both generators with a toggle; conservation status bar.
Upstream: FEAT-020.
Req: A, 13.
Functional goals:
- [ ] Teacher↔class toggle.
- [ ] Live "X/630 assigned · open · clashes" status bar.

### FEAT-051 — Builder screen + class-master toggle
Scope: Select teacher → add subject+class pairs; class-master toggle auto-pins P1 all days.
Upstream: FEAT-050, FEAT-045.
Req: 3.
Functional goals:
- [ ] Guided per-teacher assignment.
- [ ] Class-master sets P1 lock.

### FEAT-052 — Cell edit + subject-change preview + validation panel
Scope: Click cell → edit via canonical dropdowns; subject change shows clash preview; live validation panel with highlighted cells.
Upstream: FEAT-050, FEAT-041.
Req: 4.
Functional goals:
- [ ] Dropdown-only (no free typing) for teacher/subject.
- [ ] Preview + Apply/Cancel.
- [ ] Violations highlighted.

### FEAT-053 — Assignment picker (unassigned-only + search)
Scope: When assigning to a teacher, show only open slots of the 630 with a search box.
Upstream: FEAT-045.
Req: 13.
Functional goals:
- [ ] Only unassigned slots shown.
- [ ] Search by class/section/subject/day/period.

### FEAT-054 — Elective block editor
Scope: Pick grade → shared period → Computer + Bio teacher/room; move as one unit.
Upstream: FEAT-050, FEAT-015.
Req: 1.
Functional goals:
- [ ] Create/edit 9 & 10 blocks.
- [ ] `move_block` relocates both teachers + both sections.

### FEAT-055 — Chain-move UI + Teacher management panel + Export All button
Scope: Wire Mode-A cascade UI with highlighting; add/remove/handover panel + open-slots list; Export All button.
Upstream: FEAT-044, FEAT-045, FEAT-031.
Req: 5, 11, 2.
Functional goals:
- [ ] Chain-move highlighting + commit gating.
- [ ] Teacher add/remove/handover UI.
- [ ] Export All triggers 12 files.

---

## P6 — Solver (optional, last)

### FEAT-060 — OR-Tools timetable generation
Scope: CP model with hard constraints (no clash, no vacancy, ≤ target, master P1 pins, elective coupling, AB coverage); emits a conflict-free draft.
Upstream: FEAT-016.
Req: 1, 3, 5 (shared engine).
Functional goals:
- [ ] Draft satisfies all hard constraints.
- [ ] `flet pack` bundles OR-Tools (verified early).

### FEAT-061 — Chain-move Mode B (auto-resolver)
Scope: `auto_resolve_move` — shortest valid chain via solver/bounded search; returns highlighted plan to approve.
Upstream: FEAT-044, FEAT-060.
Req: 5.
Functional goals:
- [ ] Proposes zero-violation resolution plan.
- [ ] Approve/reject; atomic commit.

*(Note: research the auto-resolver approach — CP-SAT vs bounded graph search vs Kempe-chain swap — before implementing FEAT-061.)*

---

## P7 — Packaging

### FEAT-070 — Package to single .exe
Scope: `flet pack` to a one-file double-click executable; smoke-test offline launch; `.db` backup/export action.
Upstream: FEAT-055 (P6 optional).
Req: B.
Functional goals:
- [ ] Single `.exe`, opens offline in one double-click.
- [ ] `.db` backup/export available.
- [ ] No network calls at runtime.

---

## P8 — Audit remediation (added 2026-08-08, after P0–P7 were all marked done)

An audit found the app unusable while 412 tests were green: `fill_tukra`,
`set_split_regular`, `clear_tukra`, `list_open_tukry` and `edit_elective_block`
were built, specced and tested with **no screen calling any of them** — 60 of
the 630 slots had no user-facing surface, so a complete timetable was
structurally impossible. Nothing on screen refreshed after a write, and raw
database ids were the interface. Root cause: **no test imported the UI.**
Overview: `docs/specs/P8-OVERVIEW.md`.

### FEAT-080 — Refresh bus
Scope: `RefreshBus`; every screen subscribes, every mutation notifies, `page.update` last.
Upstream: none. Req: A (teacher↔class always in sync, at the UI layer).
- [x] One write repaints the status bar, grid, validation panel and class editor together.

### FEAT-081 — Class Editor + `remove_assignment`
Scope: one class-section's day × period grid; a tukra is the cell past `capacity`. Reaches `place_assignment`, `fill_tukra`, `rename_tukra`, `clear_tukra`, `list_open_tukry`, `set_split_regular`, `remove_assignment`, chain-move.
Upstream: FEAT-080, FEAT-082, FEAT-042, FEAT-043. Req: 6, 7, 8, 9, 10, 12a.
- [x] The 630 is reachable; the ceiling was 570.
- [x] Per-class regular/extra split derived from `class_sections`, not hard-coded.
- [x] A regular slot can be deleted (it previously could not).

### FEAT-082 — Canonical pickers
Scope: shared teacher/subject/class/day/period dropdowns; every raw-id `TextField` removed.
Upstream: none. Req: law 4.4.
- [x] No screen asks the user to type a database id.

### FEAT-083 — Importer + Import tab + real data
Scope: roster CSVs and timetable (long **and** teacher-wise grid with Req 9's `(1,2,3)` suffix); preview → explicit apply, atomic. Real seed loaded; test fixture split from production data.
Upstream: FEAT-016, FEAT-080, FEAT-082. Req: 2, 9, 13.
- [x] The school's real 630-slot timetable imports with zero violations.

### FEAT-084 — Open Slots screen
Scope: slot-first list of every period needing a teacher, each with its own picker; bulk "give all unstaffed periods to X"; search.
Upstream: FEAT-045, FEAT-080, FEAT-082. Req: 11, 13.
- [x] A departed teacher's orphaned load has one place to be dealt with.

### FEAT-085 — Reachability & wiring guards
Scope: `tests/test_ui_wiring.py`; CLAUDE.md §6 amended.
Upstream: all of P8. Req: the process itself.
- [x] Every public operation (including `solver.py`) is reachable from a screen or on a justified allow-list.
- [x] Empty DB → every slot filled using only UI-exposed verbs.
- [x] No handler bound to a non-existent event; no Service in `page.overlay`; every tab can scroll to all its content.

### FEAT-086 — Status bar: staffed, not merely assigned
Scope: `StatusSummary` splits the total into `staffed`/`empty`/`unstaffed`; headline leads with `staffed_count`; green requires `staffed == total`.
Upstream: FEAT-050, FEAT-084. Req: 13.
- [x] `611/630 filled · 19 need a teacher` — a subtraction recomputed every refresh, never a stored number.

### FEAT-087 — Grid rebuilt
Scope: `ft.ListView` whose children are the rows; fixed column widths, one scroll axis; search + "showing N of M"; window maximised at startup.
Upstream: FEAT-020, FEAT-050. Req: 13, B.
- [x] A row is built **and reachable** for all 26 teachers and all 18 class-sections (10-B included).
- [ ] Interactive scrolling confirmed by a human (synthetic input does not reach the Flutter window on this machine).

---

## P9 — Chain-of-clashes resolver (added 2026-08-11)

Req 5's real operation. Modes A and B both moved a **single day** of a regular
subject and both were confined to one class-section; the user's cascade moves
the whole week and crosses sections by its third step. Spec:
`docs/specs/FEAT-090.md`.

### FEAT-090 — Whole-week resolver, plans, step approval, undo
Scope: `resolver.py` (weekly columns, bounded search, ranking, descriptions);
`PlanSession` + `change_log` journal; `check_weekly_regular_columns` +
`split_regular_slots`; plan-first move UI; Undo / History.
Upstream: FEAT-011/013/016, FEAT-040, FEAT-080, FEAT-082. Req: 5, 12a.
- [x] Several complete written plans, shortest first, each validator-proved clean.
- [x] Whole weeks move together; a split-regular moves as one unit.
- [x] The chain crosses class-sections — where both shipped modes gave up.
- [x] Step-by-step approval; nothing written until the last step.
- [x] Undo restores every row, and survives closing the app.
- [x] Extra periods offer only teachers free at that day and period.
- [x] A broken-up weekly subject is now reported instead of passing silently.
- [ ] Manual pass through the flow in the running app (interactive, needs a human).

---

## P10 — Staffing changes (added 2026-08-24)

Req 4, and the half of Req 5 that FEAT-090 excluded. The resolver could change
*when* a period is taught but never *who* teaches it, so a teacher could not be
moved to another class at all. Spec: `docs/specs/FEAT-091.md`.

### FEAT-091 — Unassign, orphaned subjects, staffing plans
Scope: whole-week `unassign_column` + `list_orphaned_columns`; the sentinel
excluded from `_Board`'s teacher index; `_search_from` extraction;
`find_staffing_plans` (two plan families); `StaffStep` + `change_log`
migration so undo restores teacher and subject; `ui/staffing.py` + the Class
Editor menu.
Upstream: FEAT-090, FEAT-045, FEAT-080, FEAT-082. Req: 4, 5, 11.
- [x] Unassign orphans the whole week, keeps the subject, keeps 630 intact.
- [x] Two orphaned columns at the same period stop falsely blocking each other.
- [x] Picking a busy teacher offers plans, not a clash you then own.
- [x] Both plan families found — clear the teacher's way, or move the work.
- [x] Workload change is shown, never silently suppressed or refused.
- [x] Undo restores teacher, subject and period, across a restart.
- [x] The subject list offers this class's subjects only.
- [x] The single-day edit names its day and offers the week instead.
- [ ] Manual pass through the flow in the running app (interactive, needs a human).

---

## P11 — Drag-and-drop staffing (added 2026-08-26)

A second entry point into the finished planner, and a way to see a plan on the
grid rather than read it. Spec: `docs/specs/FEAT-092.md`.

### FEAT-092 — Drag a slot onto another teacher, with an on-grid plan preview
Scope: `cells_for_step` + `BlinkController` (`ui/blink.py`); `ui/grid_dnd.py`
(what a drop means, the advisory sentence); the grid's cell registry and
ScrollKeys; `ChooserHooks` on the plan chooser. UI layer only — no resolver,
validation, operations or schema change.
Upstream: FEAT-091, FEAT-090, FEAT-050, FEAT-080. Req: 4, 5.
- [x] A filled teacher cell drags; an empty cell of another teacher receives.
- [x] The drop's meaning is settled and stated, never approximated.
- [x] Plans read Plan A/B/C with step counts, Plan A preselected.
- [x] Selecting a plan runs the blink and the written list in lockstep.
- [x] Switching plans cannot interleave two animations or strand a cell.
- [x] Restoring puts back what was there, provisional red included.
- [x] Same teacher, a tukra, and an occupied cell are each refused honestly.
- [x] Zero plans is stated plainly with one way out.
- [x] No new test dependency: the async seams are injectable.
- [ ] The 21-item manual pass in `docs/manual-tests/FEAT-092.md` (needs a human).

### FEAT-093 — Three fixes from using FEAT-092 for real
Scope: the plan window anchored top with a transparent backdrop and a capped
height; the blink cycling until the user acts; a same-teacher drop routed to
`find_resolution_plans` instead of being refused. Spec:
`docs/specs/FEAT-093.md`. UI layer only.
- [x] The window no longer covers or dims the grid it is blinking on.
- [x] The blink repeats until the user switches plan, confirms or cancels.
- [x] A slot can be moved to an empty period of the SAME teacher, on this grid.
- [x] The dropped-on period is honoured exactly on the move path.
- [x] The two paths explain their dead ends differently.
- [x] The anchored window is actually asked for, not merely available.

### FEAT-094 — The plan docks beside the grid instead of covering it
Scope: `PlanBody` split for both plan dialogs; `PlanHost` in the Grid tab
(side panel, bottom fallback); the drop and the walkthrough rendering into it;
`anchor_top` removed. Spec: `docs/specs/FEAT-094.md`. UI layer only.
- [x] A drop opens a panel, not a dialog — grid and plan visible at once.
- [x] Beside the grid when the window allows, underneath when it does not.
- [x] Approving steps stays in the same panel.
- [x] A refresh closes a plan that describes the timetable as it was.
- [x] Both dialogs unchanged for the Class Editor's flows.
- [x] The grid row stretches, so the teacher list keeps a bounded height.
- [ ] Items 22-25 of the manual pass, item 23 especially (needs a human).

### FEAT-100 — Computer Science, and merging extras into a weekly subject
Scope: `Computer Science`/`CS` added to `data/seed_data.sql` plus
`ensure_seed_subjects` for the live database; `ensure_capacity_log` and a
`class_sections` trigger so a merge is undoable whole; `list_mergeable_columns`,
`preview_merge_extras`, `merge_extras_into_regular`, `preview_unmerge_regular`,
`unmerge_regular_into_extras` in `operations.py`; `subject_picker` in
`ui/pickers.py` finally building FEAT-096's unbuilt "Show all subjects" escape
across all six filtered screens; merge/unmerge dialogs in the Class Editor.
Spec: `docs/specs/FEAT-100.md`. Upstream: FEAT-042, 043, 090, 091, 096, 097.
Req: 6, 7, 8, 10, 13.
- [x] A new subject reaches the live database without rebuilding it.
- [x] A class can be offered a subject it has never been taught.
- [x] Five extras become one five-day subject; capacity and extras move with them.
- [x] The weekly total is unchanged and conservation stays clean.
- [x] Only teachers free on all five days are offered.
- [x] One press of Undo reverses the rows AND the counters.
- [x] The reverse operation gives a class its extra period back.
- [ ] The manual pass, sections A-D (needs a human).
- [ ] Computer Science is not yet placed in any class — deliberate, see spec §7.1.

### FEAT-101 — The diary timetable, a fifth export
Scope: `build_diary_shape` plus diary writers for XLSX/CSV/PDF in
`exports.py`, the fifth checkbox on the Export tab. Reproduces
`docs/Diary_Time_Table.xlsx`: per class, whole teacher name · canonical subject
· Roman period, sections of a grade side by side, grade 10 → 1.
Spec: `docs/specs/FEAT-101.md`. Upstream: FEAT-030, 031, 098. No schema change.
- [x] One line per (teacher, subject, period); day-splits and tukry carry their days.
- [x] Designation stripped from the name, never mangled when it can't be.
- [x] Elective blocks list both subjects in both sections.
- [x] A/B side by side, single-section grades on the left, sample's widths and fills.
- [x] No band split across a printed page (XLSX row breaks, PDF KeepTogether).
- [x] Reachable from the Export tab in all three formats.
- [ ] The manual pass (needs a human).

### FEAT-102 — Period 1 and the 9th/10th Comp/Bio pair are locked; the pair reads as one slot
Scope: one lock rule (`resolver._is_locked`, `is_cell_protected`,
`auto_resolve_move`) that no longer depends on `class_masters`; a final
`_touches_lock` filter; `lock_reason` for the move screens;
`find_unpaired_comp_bio` / `pair_comp_bio` / `pair_all_comp_bio_once`; an
`elective_blocks` undo journal; pair text in the class and teacher views and
the Class Editor; "Change class teacher…" as the manual path for period 1.
Spec: `docs/specs/FEAT-102.md`. Upstream: FEAT-044, 054, 061, 090, 091, 097.
- [x] No generated plan moves or restaffs period 1 in any class.
- [x] No generated plan moves the 9th/10th Comp/Bio pair; 6th-8th Computer stays movable.
- [x] The live Comp/Bio rows become a pair once, on launch, and stay undone if undone.
- [x] Both sections show `Comp/X, BIO/Y`; teachers show both sections.
- [x] Undo removes the blocks it created, and restores a moved block.
- [x] The class teacher is still changeable, by hand, from the Class Editor.
- [ ] The manual pass (needs a human).

---

## Dependency summary (critical path)
`FEAT-001 → 002/003 → 010 → 011 → (012,013,014,015) → 016 → 020 → 030 → 031 → 040 → (041..045) → 050 → (051..055) → [060 → 061] → 070`
`P8: 080 → 082 → (081, 083, 084) → 086/087 → 085 (guards them all)`

The core correctness (P0–P1) gates everything. Ship P0–P5 for a fully working app; P6 (solver) is an enhancement, not a blocker for v1.

**P8's rule, which now applies to everything above and after it:** a layer is
not done when its own tests pass — it is done **when a user can reach it**. Any
new mutation ships with the screen that reaches it, in the same change.
