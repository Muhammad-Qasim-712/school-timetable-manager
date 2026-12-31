# FEAT-100 — Computer Science for the Primary Classes, and Merging Extras into a Weekly Subject

**Phase:** P12 (continued)
**Feature:** FEAT-100 (`timetable/db.py`, `operations.py`, `ui/pickers.py`,
`ui/class_editor.py`, `ui/cell_edit.py`, `ui/builder.py`, `ui/open_slots.py`,
`ui/assignment_picker.py`, `ui/solver_screen.py`, `app.py`,
`data/seed_data.sql`)
**Upstream deps:** FEAT-042 (tukry), FEAT-043 (`set_split_regular`, the
period-scoped whole-week rewrite this copies), FEAT-091 (`teachers_free_at`,
`preview_unassign_column`), FEAT-096 (the class-filtered subject picker),
FEAT-097 (the action log and its triggers).
**Schema:** yes, but additively. One seed row, one new journal table, one new
trigger. `user_version` is **unchanged** — see §5.

---

## 1. Goal

> "Now we have added a new subject i-e computer science for class 1 to class 5,
> which was currently not taught. First I need computer science in all dropdown
> list for classes 1 to 5, and secondly in grid time table, we need to merge
> extra periods(tukras) for these classes so that we can make a solidated 5 day
> computer science slot. So I need computer science as a subject in any list
> related to classes fro 1 to 5 and I need a mechanism to merge extra
> periods(tukras) into a regular computer science or any other subject."

Two separate blockers sit behind that one sentence, and only the second is
obvious.

### 1.1 The subject cannot be chosen, and no new subject ever could

FEAT-096 made every subject dropdown offer only the class's own subjects,
derived at read time from that class's existing regular rows
(`operations.py:1805` `list_class_subjects`). Measured on the live database,
class `1`'s derived set is exactly `{English, General Knowledge, Islamiat,
Maths, Urdu}`.

That filter is a one-way door. A subject a class has never been taught is not in
the set, so it cannot be picked, so it never enters the set. FEAT-096 §4.1
anticipated this and specified a "Show all subjects" escape;
`subject_options(..., include_all=True)` was duly built in `ui/pickers.py:39` —
and then no screen ever passed it. `include_all=True` appears nowhere in
`timetable/`, only in `tests/test_feat096.py`. The escape exists in the core and
is unreachable from the app, which is precisely the defect class CLAUDE.md §6's
reachability rule was written after.

### 1.2 There is no room, and no way to make room

Every class-section already fills all seven periods — `capacity + extras == 7`,
asserted at seed load (`db.py:489`). A primary class's extras are **whole period
columns** of `tukra` rows; verified against `data/timetable.db`, class `1`'s
period 3 reads `Nazra/Naila` on days 1–3 and `Islamiat/Nazish` on days 4–5.

So a new weekly subject can only be seated by taking one of those columns and
making it regular. Nothing in the app does that. `slot_type` is not in
`reassign`'s legal-field allow-list (`operations.py:395`), and every tukra
action the Class Editor offers is single-row: change, rename, move, delete.

### 1.3 Settled with the user

- **A new `Computer Science` / `CS` subject row**, distinct from the existing
  `Computer` / `Comp` (id 3) that the 9th/10th elective blocks are keyed to by
  canonical name (`operations.py:1391`). Keeping them separate keeps the two
  legible in every export.
- Grades 4–5 falling to **zero extras** is intended and accepted.
- Placement: **seat CS wherever it fits, and report what does not** (§6).
- `target_periods` is the user's staffing figure. The merge **reports** the
  drift it causes and never rewrites it.

### 1.4 The arithmetic, stated once

A merge moves five slots from the extra pool to the regular pool and moves
`capacity` / `extras` by one to match:

```
grades 1-3:  5 + 2  ->  6 + 1
grades 4-5:  6 + 1  ->  7 + 0
```

`Σ(capacity + extras) × 5` is unchanged, so **630 is preserved exactly**, and
both counters stay inside `CHECK (capacity IN (5,6,7))` and
`CHECK (extras IN (0,1,2))` (`db.py:56-57`). The 630 is never written down —
it remains a consequence of `class_sections` (CLAUDE.md law 5).

---

## 2. The subject row

`data/seed_data.sql` gains `(17, 'Computer Science', 'CS')`. That reaches new
databases only: `load_seed` runs on creation, and `_open_db` (`app.py:61`) never
re-seeds an existing file.

For the live database, `timetable/db.py` gains the additive, idempotent
counterpart that `ensure_change_log` and `ensure_split_registry` already model:

```python
REQUIRED_SUBJECTS = (("Computer Science", "CS"),)

def ensure_seed_subjects(db: sqlite3.Connection) -> None:
    for canonical, short in REQUIRED_SUBJECTS:
        db.execute(
            "INSERT INTO subjects (canonical_name, short_form) "
            "SELECT ?, ? WHERE NOT EXISTS "
            "(SELECT 1 FROM subjects WHERE canonical_name = ?)",
            (canonical, short, canonical),
        )
```

No literal id anywhere: `importer.replace_roster` deletes and re-inserts
subjects with fresh sequential ids (`importer.py:250`), so 17 is not a number
anything may depend on.

Called from `_open_db` only, not from `create_fresh_db`. A database created
fresh takes the subject from whichever seed file built it, and routing the
migration through `create_fresh_db` would push Computer Science into every test
database too — quietly changing the suite's fixture roster, which is the one
thing a fixture may not do.

`tests/fixtures/test_seed.sql` is **not** touched. It is the suite's stable
synthetic roster, and its subject ids differ from production's already; the new
tests call `ensure_seed_subjects(db)` themselves, which doubles as the
idempotency test.

---

## 3. The picker escape — finishing FEAT-096 §4.1

One helper in `ui/pickers.py`, reused rather than copied into six screens:

```python
def subject_picker(db, class_section_id, *, label="Subject", value=None)
        -> tuple[ft.Dropdown, ft.Checkbox]
```

The dropdown starts class-filtered. The checkbox `Show all subjects` reloads it
with `include_all=True` and keeps the current selection when that selection
survives the switch. `ft.Checkbox` really does take `on_change` — it is on
CLAUDE.md §8's short list of controls that do, unlike `ft.Dropdown`, which takes
`on_select`.

Two corrections the first cut got wrong, both found by using the thing:

**The checkbox must be given a `page`.** Rewriting `dropdown.options` changes
the model and repaints nothing. Every other dynamic dropdown in this app is
refreshed from the bus, and `app.py` subscribes `page.update` last so the
repaint follows; a dialog's own checkbox sits outside that path and has to ask.
Without it the tick is inert and the list silently stays as it was — which from
the user's chair is indistinguishable from the subject not existing. The
shipped v1 did exactly that. `test_ticking_show_all_repaints_the_screen` pins
it, and asserting on `.options` alone never could: the first test read the
model, which was always correct.

**The merge dialog opens already widened** (`show_all=True`). Its entire
purpose is giving a class a subject it has never been taught, so filtering it
to the subjects that class already teaches is wrong by construction — the one
dialog where the FEAT-096 default cannot be right.

Wired into the six filtered call sites: `class_editor.py:181` and `:341`,
`cell_edit.py:63`, `builder.py:41`, `open_slots.py:98`,
`assignment_picker.py:61`, `solver_screen.py:91`. `ui/staffing.py` keys off
period rather than subject id and is left alone, as FEAT-096 left it.

This is self-healing: the moment CS is actually placed in a class,
`list_class_subjects` derives it and it appears in the *filtered* list from then
on, checkbox or no checkbox.

---

## 4. The merge

`set_split_regular` (`operations.py:615`) is the structural template — the
existing period-scoped, whole-week, validate-in-Python-then-rewrite verb — and
`preview_unassign_column` (`operations.py:1931`) is the preview shape.

```python
@dataclass(frozen=True)
class MergeableColumn:
    class_section_id: int
    class_section_name: str
    period: int
    holders: tuple[tuple[int, str], ...]   # (teacher_id, short_name)
    labels: tuple[str, ...]                # what each day reads today

def list_mergeable_columns(db, class_section_id=None) -> list[MergeableColumn]
def preview_merge_extras(db, cs_id, period, teacher_id, subject_id) -> list[Violation]
def merge_extras_into_regular(db, cs_id, period, teacher_id, subject_id) -> None
def preview_unmerge_regular(db, cs_id, period) -> list[Violation]
def unmerge_regular_into_extras(db, cs_id, period) -> None
```

### 4.1 Guards

These raise `ValueError`. They are precondition errors, not timetable problems —
a clash is data, a request to merge a column that is not all-extras is a bug
(CLAUDE.md law 4.7).

- the column holds exactly five rows, every one `slot_type='tukra'`, days
  covering 1–5;
- `extras >= 1` for a merge; `capacity >= 6 and extras <= 1` for an unmerge, so
  both counters stay inside the schema CHECKs either way;
- no cell protected — `is_cell_protected` (`operations.py:696`) already covers
  period 1 under a class master and elective-block occupants;
- the chosen teacher is free at that `(day, period)` on all five days, except
  for cells they already hold in this very column.

### 4.2 The write

Both statements inside one `recorded_action`:

```sql
UPDATE assignments
   SET slot_type='regular', teacher_id=?, subject_id=?,
       custom_subject=NULL, custom_short=NULL,
       group_type='single', block_id=NULL
 WHERE class_section_id=? AND period=?;

UPDATE class_sections SET capacity=capacity+1, extras=extras-1 WHERE id=?;
```

Clearing `custom_subject` / `custom_short` is mandatory rather than tidy: the
table-level CHECK at `db.py:74` rejects a regular row carrying either.

### 4.3 Why the preview must stage both statements

`check_conservation` compares live row counts against `SUM(capacity)*5` and
`SUM(extras)*5` (`validation.py:48`). A preview that staged only the
`assignments` half would move `reg_count` up five while `regular_total` stood
still, and report a `composition_mismatch` that the real commit would not
produce. Both statements are staged, `run_all_validations` runs, `db.rollback()`
follows — the db is left byte-identical (law 4.3).

### 4.4 What the checks say afterwards, deliberately

`check_conservation` clean. `check_weekly_regular_columns` clean — all five rows
share one `(teacher_id, subject_id)`, so one combo, so not a fragmented column.
`check_vacancies` clean, because it keys off the same `capacity` the merge just
raised. `check_period_counts` **reports the drift** on the gaining teacher and
on every teacher who held a day of the old column. That is not a defect to
suppress; it is the merge's real staffing cost, and the dialog puts it in front
of the user.

---

## 5. Making undo actually reverse it

`action_step` records assignments and only assignments —
`assignment_id INTEGER NOT NULL` (`db.py:173`), and all three recording triggers
are `ON assignments`. Left alone, rolling back a merge would restore the five
rows to `tukra` and leave `capacity` / `extras` merged: an undo that silently
breaks conservation, which is worse than an undo that refuses.

So the journal learns one more table. `ensure_capacity_log(db)`:

```sql
CREATE TABLE IF NOT EXISTS action_capacity_step (
    id               INTEGER PRIMARY KEY,
    action_id        INTEGER REFERENCES action_log(id),
    class_section_id INTEGER NOT NULL,
    before_capacity  INTEGER NOT NULL,
    before_extras    INTEGER NOT NULL,
    after_capacity   INTEGER NOT NULL,
    after_extras     INTEGER NOT NULL
);

CREATE TRIGGER IF NOT EXISTS class_sections_after_update
AFTER UPDATE OF capacity, extras ON class_sections
WHEN (SELECT suppressed FROM action_recording WHERE id = 1) = 0
BEGIN
    INSERT INTO action_capacity_step (...)
    VALUES ((SELECT action_id FROM action_recording WHERE id = 1),
            OLD.id, OLD.capacity, OLD.extras, NEW.capacity, NEW.extras);
END;
```

It is **unversioned**, following `ensure_split_registry` rather than
`ensure_action_log`. Considered and rejected: bumping `SCHEMA_VERSION` to 3.
This is one table and one trigger, both guarded by `IF NOT EXISTS`, so running
it on every open costs nothing and needs no gate to stay correct — while a
second version-gated migration function would have needed a second version
constant, since there is only one `user_version` to gate on. It does keep the
one hard-won rule from FEAT-097: statements are executed one at a time and
**never with `executescript`**, which implicitly commits the open transaction
and left tables behind the last time it was tried (`db.py:334-337`).

Called from `_open_db`, and from `create_fresh_db` **after** `load_seed` — both
seed files carry `PRAGMA user_version = 1` and would otherwise undo a migration
run before them, the trap already documented at `db.py:549-552`.

`rollback_last_action` (`operations.py:241`) replays capacity steps newest-first
alongside the assignment steps, restoring `before_capacity` / `before_extras`
under `suppressed = 1` so the undo does not grow the stack.
`rollback_blocked_reason` (`:215`) accounts for them too.

---

## 6. The screen that reaches it

The Class Editor owns the day × period grid and the extras, so the merge lives
there. `build_split_regular_dialog` (`class_editor.py:321`) is the shape.

`build_cell_actions_dialog` (`class_editor.py:538`) gains one entry on a
**tukra** cell — **"Make this a weekly subject…"** — and one on a **regular**
cell whose column is eligible (`capacity >= 6 and extras <= 1`) — **"Turn back
into extra periods…"**.

`build_merge_dialog(page, db, bus, class_section_id, period)` shows all five
days and who holds each today; a subject picker from §3; a teacher `ft.Dropdown`
(**`on_select`**) whose options are `teachers_free_at` intersected across the
five days; **Check** → `preview_merge_extras`, rendered through
`group_violations_by_kind` with the period-count deltas named per teacher;
**Apply** → `merge_extras_into_regular` then `bus.notify()`. Cancel writes
nothing.

The cell colouring at `class_editor.py:151` needs no change — a merged column
simply stops being amber and starts being green, which is exactly what happened
to it.

### 6.1 Gates this must pass

Already enforced, all of them: every new public name in `operations.py` is
referenced from `timetable/ui/` (`test_ui_wiring.py:151`); both committing verbs
carry `@records(...)` (`test_feat097.py:571`); no `TextField` is labelled with a
database id (`:170`); no handler is wired to an event its control does not have
(`:586`). No new tab and no new screen, so the hard-coded tab list at
`test_ui_wiring.py:692` and the subscriber floor at `:846` stay as they are.

---

## 7. Seating CS in the live timetable

Measured against `data/timetable.db`. Every one of the 26 teachers is at exactly
their target and the roster sums to 630, so there is no spare capacity anywhere
— every merge moves periods between teachers rather than creating them.

| class | extras columns | free all five days there |
|---|---|---|
| `1`  | P3, **P6** | P6: Sana, Naila, WaleedM, **Bilal**, Omar, Sadia, Zulfqar, Nazish |
| `2A` | **P6**, P7 | P6: as above |
| `2B` | **P3**, P4 | P3: Javaid, Shaista, Robina, Maryam, Sadia, Yasir |
| `3A` | P4, **P5** | P5: Sana, Sumaira, Maryam, WaleedZ, Kamal, Umair, Aamir |
| `4B` | **P2** only | Javaid, WaleedM, Shaista, Robina, Mehwish, Yasir, Umair |
| `4A` | P7 only | **Sana, Rukhsar** |
| `5A` | P7 only | **Sana, Rukhsar** |
| `5B` | P7 only | **Sana, Rukhsar** |

`4A`, `5A` and `5B` are each locked to period 7, and only two teachers are free
at period 7 on all five days. One teacher cannot cover two classes in the same
period, so **seven of the eight classes can be seated and one of
`{4A, 5A, 5B}` cannot** until a regular column is moved elsewhere to free a
third period-7 teacher. `2A` therefore takes P6, leaving both period-7 teachers
for that trio.

The procedure is a checkpoint, not a silent step, because it writes to
production data: back up first via `backup_database`; recompute availability
from the live file at apply time, since each merge changes what is free for the
next; print the full proposal — class, period, teacher, and the resulting
`target_periods` drift per teacher — and **get a yes before writing**.

### 7.1 Outcome: nothing was placed, deliberately

The dry run was put to the user and the answer was to write nothing yet. The
reason it is worth recording rather than just obeying: the extras being
consumed are not empty. Across the eight primary sections they currently teach

    Urdu 18 · PT 17 · English 9 · Tables 5 · Maths 4 · Nazra 3 · Islamiat 2 · G.Sc 2

— 60 periods, of which seating CS in seven classes would take 35. Which column
each class gives up is therefore a curriculum decision and not an optimisation;
the two candidate principles differed by three PT periods, which is exactly the
kind of trade-off that belongs to the user.

So FEAT-100 ships the mechanism, and the placement is done class by class in
the Class Editor with the preview in view. `ensure_seed_subjects` still runs on
the next open, so Computer Science is present and offerable without anyone
having to do anything.

---

## 8. Invariants, and how each is preserved

- **630 assigned exactly once.** The merge rewrites five existing rows in place;
  it inserts and deletes nothing. `capacity+1 / extras-1` keeps
  `Σ(capacity+extras)×5` fixed, so the derived total never moves.
- **A regular subject is taught the whole week by the same teacher.** The merge
  writes one teacher and one subject across all five days by construction, and
  `check_weekly_regular_columns` confirms it.
- **A split-regular covers all five days.** Untouched; `split_regular_slots`
  is not read or written here. A merged column may later be split by the
  existing dialog.
- **A class master holds period 1 on all five days.** `is_cell_protected`
  refuses a merge over a mastered period 1.
- **Tukry are the extras; an empty tukra is slack, not a vacancy.** After a
  merge the class genuinely has one fewer extra, and `class_sections` says so,
  which is what keeps `check_vacancies` and `list_open_tukry` honest.
- **Library is not a subject.** Unaffected; the seed check at `db.py:501`
  still stands.
- **A departing teacher's slots are orphaned, never deleted.** Unaffected.
- **Teacher-view and class-view agree.** Both are still rendered from
  `assignments`; no second copy of state is created.

## 9. Acceptance criteria — quantitative

1. `Computer Science` / `CS` exists after `ensure_seed_subjects`, and a second
   call inserts nothing.
2. The subject's id is never assumed anywhere in code or tests.
3. `Show all subjects` appears beside all six filtered subject dropdowns, and
   ticking it on class `1` reveals Computer Science.
4. `merge_extras_into_regular` flips exactly five rows and moves `capacity` and
   `extras` by exactly one each, in one transaction.
5. After a merge on a golden timetable, `check_conservation` returns `[]` and
   the derived total still equals `Σ(capacity+extras)×5`.
6. `check_weekly_regular_columns` returns no `fragmented_weekly_column` for a
   merged period.
7. Each of the four guards refuses with `ValueError`, tested separately.
8. `preview_merge_extras` leaves every column of every assignment row and both
   `class_sections` counters byte-identical.
9. `unmerge_regular_into_extras` round-trips a merge back to five tukra rows and
   the original counters.
10. `rollback_last_action` after a merge restores the five rows **and** the
    counters; `check_conservation` is `[]` afterwards.
11. The migration is idempotent and leaves `user_version` untouched at 2.
12. The Class Editor offers the action on a tukra cell, the teacher dropdown
    excludes teachers busy on any of the five days, Cancel writes nothing, and
    Apply notifies the bus.
13. `validation.py`, `views.py`, `resolver.py`, `exports.py` unmodified.
14. Suite green with zero skips, `ruff check .` clean, no new dependency.

## 10. Out of scope

- A general subject manager (add / rename / delete subjects from the UI).
- Chain-moving regular columns to free a third period-7 teacher for the eighth
  class — reported, not attempted.
- Any change to `target_periods`.
- Back-filling `FEATURES_BACKLOG.md` for FEAT-095…099, which stopped at 094.

## 11. Requirement trace

| Req | How this feature serves it |
|---|---|
| 6 | Capacities stay fixed *per class* but are no longer frozen for the life of the database — a class's regular/extra split can now change when the curriculum does, which is what adding a subject means. |
| 7 | Tukry remain the adjustable slack; this only converts a column that the user explicitly chooses. |
| 8 | An extra column re-teaching a regular subject is exactly what becomes a regular column here. |
| 10 | `CS` is the short form, and the merge clears the old `custom_short`. |
| 13 | The 630 is preserved by construction and asserted by `check_conservation`. |

## 12. Build order

| # | Layer | RED proves | Commit |
|---|---|---|---|
| 0 | This spec + `docs/manual-tests/FEAT-100.md`; baseline suite green | the baseline count | `docs(P12): FEAT-100 spec` |
| 1 | `ensure_seed_subjects` + the seed row | CS absent before, present after, second call a no-op, no id assumed | `feat(P12): Computer Science exists as a subject` |
| 2 | `ensure_capacity_log` + trigger + `rollback_last_action` | a capacity change is journalled and reversed; the migration is idempotent | `feat(P12): the action log learns class_sections` |
| 3 | The five verbs + guards | five rows and both counters move together; conservation stays clean; every guard refuses; preview byte-identical; unmerge round-trips | `feat(P12): merge extra periods into a weekly subject` |
| 4 | The dialogs + the picker escape | the tukra cell offers it; busy teachers absent; Cancel writes nothing; the checkbox reveals CS | `feat(P12): the screen that reaches it` |
| 5 | Live placement (§7) | — | *not done — see §7.1; the user places them* |

> Layers 3 and 4 must ship together or in immediate succession —
> `test_every_public_operation_is_reachable_from_the_ui` fails on a verb that
> has no screen.

Tests live in `tests/test_feat100.py`: function-local imports, the shared `db` /
`golden_timetable_db` fixtures, no hard-coded subject ids and no hard-coded 630.

## 13. Verification

```bash
PY=./.venv/Scripts/python.exe
RUFF=ruff

$PY -m pytest -q && $RUFF check .
```

Per CLAUDE.md §8, the dialog's click-through cannot be verified on this machine —
synthetic input does not reach the Flutter window — so it is owed to
`docs/manual-tests/FEAT-100.md`, not claimed from a screenshot.

## Cross-References

- FEAT-042 — tukry: `fill_tukra`, `clear_tukra`, `list_open_tukry`.
- FEAT-043 — `set_split_regular`, the whole-week rewrite this copies.
- FEAT-090 — the weekly-column invariant and `check_weekly_regular_columns`.
- FEAT-091 — `teachers_free_at`, `preview_unassign_column`.
- FEAT-096 — the class-filtered picker, whose §4.1 escape this finally builds.
- FEAT-097 — the action log, its triggers, and the migration procedure.
