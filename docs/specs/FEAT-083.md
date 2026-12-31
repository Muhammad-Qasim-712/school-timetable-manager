# FEAT-083 — Importer (real roster + existing timetable) and the Import screen

**Phase:** P8 (audit remediation, Stage 0 and Stage 4)
**Feature:** FEAT-083 (`timetable/importer.py`, `timetable/ui/import_screen.py`,
`data/seed_data.sql` replacement, `tests/fixtures/test_seed.sql` split)
**Upstream deps:** FEAT-016 (`run_all_validations` — the import is verified
through the same validator a hand-built timetable is), FEAT-080, FEAT-082.
**Downstream gates:** none, but every other P8 feature was developed against the
real data this one loads.

---

## 1. Goal

Two problems, one module.

**Stage 0 — the seed was placeholder data.** Invented teacher names and a class
structure reverse-engineered to make the arithmetic land at 630. The school's
real roster had to be loadable without hand-editing SQL.

**Stage 4 — the school already has a working timetable**, in Google Sheets and
on paper. Re-entering ~630 slots through any UI is not a plan. Importing what
exists turns this app into what it is actually good at: validating,
re-arranging and exporting a timetable that already exists.

Both are pure functions — file in, structured data out, then a preview, then an
explicit apply (CLAUDE.md laws 4.2 and 4.3: nothing here both computes and
commits). No Flet import in `importer.py`.

## 2. Functional Requirements

### 2.1 Roster import — `parse_roster` / `apply_roster`

Three CSVs, the smallest description of a school that the schema needs:

| File | Required columns |
|------|------------------|
| teachers | `full_name`, `short_name` (optional `designation`, `target_periods`) |
| subjects | `canonical_name`, `short_form` |
| classes | `name`, `grade`, `capacity`, `extras` (optional `section`) |

`parse_roster` reports **every** problem it finds rather than stopping at the
first, and refuses at `apply_roster` while any remain. The checks are the domain
laws, not arbitrary hygiene:

- `capacity + extras` must equal a full school day for every class-section —
  the invariant that makes the derived weekly total trustworthy (CLAUDE.md
  law 5). The expected total is *reported*, never asserted against 630.
- Duplicate short forms are flagged: short forms are what the wide importer and
  every export resolve against.
- **`Library` is rejected as a subject** — it is not a subject and is never
  counted in the 630 (CLAUDE.md §7).

`apply_roster` refuses when a timetable already exists: replacing the roster
under a live timetable would orphan every assignment's foreign keys.

### 2.2 Timetable import — two shapes

**LONG** — one row per slot: `class_section, day, period, teacher` (+ optional
`subject`, `slot_type`, `custom_short`). Unambiguous, and what the exporter
round-trips to.

**WIDE** — the teacher-wise grid the school's own sheets already use: one row
per teacher, one column per period, each cell holding `"Math 9-A"` or
`"Isl 6-B(1,2,3)"`. **The parenthesised day list is Req 9's own notation**
(`(1,2)` = Mon, Tue); a cell with no suffix means all five days.

`parse_cell` and `parse_day` are separately testable: a real sheet writes days
as `1`, `Mon`, `mon`, `Monday`, and a class as `9-A`, `9A` or `9 - A`.

### 2.3 Nothing is guessed silently

Names resolve case-insensitively against **both** full and short forms, because
a real sheet says "Bilal" where the roster says "Mr. Muhammad Bilal, C/Ins".
Anything that does not resolve becomes a **problem with its line number**, and
the import refuses to apply while any problem remains. Two rows claiming one
slot is a problem, not a last-write-wins overwrite.

Free text is accepted **only** on an extra period (a tukra's `custom_subject`,
CLAUDE.md law 4.4); an unknown subject on a regular period is an error. Whether
a slot is regular or tukra is inferred from the class-section's own `capacity`
when the column is absent — the same derivation the rest of the app uses.

### 2.4 `preview_timetable_import` → `apply_timetable_import`

The preview is plain sentences: how many slots, the regular/extra split, that
applying **replaces** the stored timetable, and how many slots would still be
open afterwards — stated against the **derived** expected total, never a
literal 630.

`apply_timetable_import` is **atomic**: one transaction, so a constraint failure
part-way leaves the existing timetable untouched rather than half-overwritten.
It refuses outright while `problems` is non-empty.

### 2.5 Import screen — `build_import_screen` and `write_roster_templates`

Two sections, roster and timetable, each: pick file(s) → **Check** (preview,
writes nothing) → **Import** (commits, then `bus.notify()`).
`write_roster_templates(directory)` writes blank, correctly-headed CSVs so the
user has something to fill in rather than a format to guess. It uses
`csv.writer`, not string joining — real names contain commas
("Mr. Muhammad Bilal, C/Ins").

**The FilePicker rules (P8-OVERVIEW §5.2), which cost a visible defect:** the
picker is a **Service**, not a Control — constructing it registers it, and it
must never be appended to `page.overlay` (which drew a full-height orange
*"Unknown Control: FilePicker"* band). It has no `on_result`; `pick_files()` is
**async and returns the files**, so the Browse handler must be a coroutine
function that awaits it. A reference is retained on the screen Column's `.data`,
because the service registry drops services by refcount.

### 2.6 Production data and the test-fixture split

`data/seed_data.sql` is now the school's **real** roster, extracted from
`School Time Table 2026-27.xlsx` (sheet `Teacherwise`): 26 teachers, 16 subjects,
18 class-sections. `data/timetable_2026-27.csv` is the real 630-slot timetable.

**Tests seed from `tests/fixtures/test_seed.sql` instead** (`db.TEST_SEED_PATH`,
used by `reseed_for_test`; `create_fresh_db` gained a `seed_file` parameter).
The reason is structural, not convenience: the production seed changes whenever
a teacher joins or leaves, and every test naming a teacher id or asserting a
violation count would break each time it did. **A fixture has to be stable to be
a fixture at all.** The real data is exercised separately, by importer tests that
read whatever roster they are given.

Two readings of the source workbook were forced by the data and are recorded so
a re-extraction reproduces them:

- **`Nazra 1` / `Nazra 2` / `Nazra 3` all belong to class 1.** Class 1's grid is
  missing exactly (Tue, P3) and (Wed, P3) — precisely where Nazra 2 and 3 sit.
  Reading the trailing digit as a class number would leave class 1 two slots
  short and invent two phantom sections.
- **An `AB` cell consumes one section's slot, not both.** `Comp 10AB` occupies
  10-A's period 2 and `BIO 10AB` occupies 10-B's, which is what makes 10-A,
  10-B and 9-B each reach exactly 35.

With both readings applied the sheet yields exactly 630 slots (570 regular + 60
extras) and the teachers' own weekly totals sum to 630 — the real roster is
self-consistent in a way the placeholder never was (its targets summed to 615,
which is why the golden fixture needed an "overflow teacher").

## 3. Acceptance Criteria

36 tests in `tests/test_importer.py`. The load-bearing ones:

- [ ] The roster's expected total is **derived**, not assumed —
      `test_roster_expected_total_is_derived_not_assumed`,
      `test_roster_expected_total_counts_extras`,
      `test_preview_states_the_derived_total_not_a_hard_coded_630`.
- [ ] `capacity + extras` not filling the day is rejected; duplicate short names
      flagged; `Library` rejected; a missing column reported by name.
- [ ] `parse_cell` handles the day-suffix (Req 9), spacing variants, and rejects
      what it cannot read — with position.
- [ ] Unknown teacher/subject reported **with its line number**; two rows for
      one slot rejected; free text allowed only past `capacity`.
- [ ] `apply` replaces rather than duplicating, refuses while problems remain,
      and is **atomic on failure** — `test_apply_is_atomic_on_failure`.
- [ ] **The shipped production seed loads and is self-consistent**, and
      **`data/timetable_2026-27.csv` imports with zero violations** —
      `test_production_seed_loads_and_is_self_consistent`,
      `test_shipped_timetable_imports_with_zero_violations`. These two are the
      real-data regression anchors.
- [ ] A complete round trip validates clean; generated templates parse cleanly.
- [ ] No `Service` is added to `page.overlay`, and every Browse handler is a
      coroutine function — `test_no_service_is_added_to_page_overlay`,
      `test_browse_handlers_are_awaited` (FEAT-085).

## 4. Out-of-Scope

- **Reading `.xlsx` directly.** CSV only. `openpyxl` is present for *exports*;
  making it an import dependency means owning merged cells, formatting and
  multi-sheet layout for a one-time operation the user can do with
  "Save as CSV".
- **Incremental/merge import.** `apply_timetable_import` replaces. A merge would
  need a conflict policy nobody has asked for, and the preview says plainly what
  it will do.
- **Importing elective blocks or class-master locks** — both are structural
  couplings with their own editors (FEAT-054, FEAT-051); they are set after the
  bulk slots land.

## Cross-References

- **CLAUDE.md law 4.2 / 4.3 / 4.4 / law 5 / §7** — purity, preview-then-commit,
  free text only on tukry, derived totals, Library excluded.
- **`docs/specs/P0_data_foundation.md` §2.2** — `load_seed`, whose census checks
  this feature's real data forced to become structural (see P0 Amendments).
- **`docs/specs/FEAT-016.md`** — the validator the imported timetable is proved
  against, unchanged and unforked.
- **`docs/specs/P8-OVERVIEW.md` §1 finding #5, §5.2.**
- **MY_REQUIREMENTS Req 9** — the `(1,2,3)` day notation the wide format reads.

---

**End of FEAT-083 Spec**
