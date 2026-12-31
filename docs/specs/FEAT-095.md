# FEAT-095 — Edit an Existing Teacher Record

**Phase:** P12 · **Issue 1 of 4** in the post-release round.
**Feature:** FEAT-095 (`timetable/operations.py`, `timetable/ui/teacher_panel.py`)
**Upstream deps:** FEAT-045 (teacher lifecycle: `add_teacher`, `remove_teacher`,
`reactivate_teacher`), FEAT-080 (RefreshBus).
**Schema:** **no change.** No migration, no `user_version` bump.

---

## 1. Goal

Verbatim requirement:

> - Teacher records currently cannot be edited after creation.
> - Required: an option to edit an existing teacher's record.

Today `operations.py` has exactly one creation verb and no update verb. A sweep
for `UPDATE teachers` across the whole codebase returns two statements, both
inside the lifecycle verbs:

```
operations.py:563   UPDATE teachers SET active = 0, left_date = ? WHERE id = ?
operations.py:583   UPDATE teachers SET active = 1, left_date = NULL WHERE id = ?
```

So a typo in a name, a wrong designation, or a changed teaching load can only be
fixed today by removing the teacher and adding them again — which orphans every
assignment they hold, deletes their `class_masters` row, and hands them a new
`id`. That is a destructive workaround for a spelling mistake.

---

## 2. Why this cannot touch the 630 law

Stated up front because it determines the whole shape of the feature.

`assignments` references `teachers` through exactly one column, `teacher_id`,
and **`id` is not editable by this feature**. No other teacher column is
referenced by `assignments`, `class_masters`, `elective_blocks` or `change_log`.

An edit is therefore a single `UPDATE teachers` touching no assignment row at
all. Conservation, split-regular day coverage, class-master period-1 locks and
orphan-don't-delete are all **structurally unreachable** from this code path —
not "preserved by care", but unreachable. §6 makes that a test rather than a
claim.

### 2.1 The one thing that does move

`target_periods` feeds `check_period_counts` (`validation.py:282`), which
compares each teacher's assigned row count against their target and **writes
nothing**:

```python
    teachers = cur.execute(
        "SELECT id, full_name, target_periods FROM teachers WHERE id != ?",
        (SENTINEL_TEACHER_ID,),
    ).fetchall()
```

Editing a target cannot move a period. It can only change which advisory
`VIOLATION_COUNT_UNDER` / `VIOLATION_COUNT_OVER` rows appear. That is real and
the user must see it before committing — which is what §4's preview is for.

Context worth stating: the live roster's 26 targets currently sum to exactly 630
and every teacher sits exactly on target. Editing one target breaks that equality
and leaves a standing UNDER or OVER until the timetable or another target
changes. The preview shows exactly that, and the user decides.

---

## 3. Functional requirements — the logic layer

Two new functions in `operations.py`, beside the existing lifecycle verbs.
Law 4.3: the one that computes does not commit.

```python
def preview_update_teacher(
    db: sqlite3.Connection,
    teacher_id: int,
    *,
    full_name: str,
    short_name: str,
    designation: Optional[str],
    target_periods: int,
) -> list[Violation]:
    """Stage the edit, run every validation, roll back. Writes nothing."""


def update_teacher(
    db: sqlite3.Connection,
    teacher_id: int,
    *,
    full_name: str,
    short_name: str,
    designation: Optional[str],
    target_periods: int,
) -> None:
    """Commit verb. Updates exactly one row of `teachers`."""
```

Keyword-only after `teacher_id`, deliberately: `full_name` and `short_name` are
both non-empty strings and adjacent, and a positional call that swapped them
would be silently accepted by the database.

**Tables touched:** `teachers` only. One row. Four columns.

**Columns this feature may write:** `full_name`, `short_name`, `designation`,
`target_periods`.

**Columns it may never write:** `id` (every foreign key depends on it), `active`
and `left_date` (they belong to `remove_teacher` / `reactivate_teacher` — see
§8).

### 3.1 Validation, in order

Both functions apply the same guards before touching anything:

| # | Condition | Result |
|---|---|---|
| 1 | `teacher_id == SENTINEL_TEACHER_ID` | `ValueError("Cannot edit the Unassigned placeholder")` |
| 2 | no row with that id | `ValueError(f"No teacher with id={teacher_id}")` |
| 3 | `full_name` empty or whitespace-only | `ValueError("Full name is required")` |
| 4 | `short_name` empty or whitespace-only | `ValueError("Short name is required")` |
| 5 | `target_periods` not an `int`, or outside `0..40` | `ValueError("Target periods must be a whole number between 0 and 40")` |

Guards 3–5 mirror the table's own CHECK constraints
(`CHECK (full_name <> '')`, `CHECK (target_periods BETWEEN 0 AND 40)`). They are
duplicated in Python **on purpose**: a raw `sqlite3.IntegrityError` reaching the
UI reads as a crash, and CLAUDE.md law 4.7 reserves exceptions for genuine
programming errors while making domain problems values the UI can render.

Guard 1 duplicates `remove_teacher`'s existing sentinel refusal. The Teachers
list already filters the sentinel out —
`FROM teachers t WHERE t.id != 0 ORDER BY t.active DESC, t.full_name` — so the
UI cannot offer it. The guard is defence in depth, and it is tested directly
rather than through the screen.

### 3.2 What `preview_update_teacher` does

The established `preview_reassign` pattern (`operations.py:121`): stage inside
the open transaction, call `run_all_validations(db)`, then `db.rollback()` in a
`finally`, and return the violations. **Cancel therefore cannot leave a trace**,
which is the property §6 tests directly.

Note it returns the **full** violation list, not a delta. Editing a target
changes only `check_period_counts` output, but returning everything keeps this
function identical in shape to every other `preview_*` and lets the UI decide
what to show.

---

## 4. Functional requirements — the screen

`ui/teacher_panel.py`. Each row of the existing teacher list gains an **Edit**
button, beside the current Remove / Reactivate buttons:

```
Mrs.Sana Rauf (VP) · 12/12 periods            [Edit] [Remove]
Mr.Kamal intern    · 25/25 periods            [Edit] [Remove]
Mr.Left Teacher    · 0/20 periods (inactive)  [Edit] [Reactivate]
```

**Inactive teachers are editable.** A departed teacher's name may still need
correcting, and their record still appears in exports and in violation text.

`build_edit_teacher_dialog(page, db, bus, teacher_id) -> ft.AlertDialog`:

- Four fields pre-filled from the current row: Full name, Short name,
  Designation, Target periods.
- A live preview line, refreshed on every field change, showing what
  `preview_update_teacher` returns — specifically the count violations that this
  teacher's new target would produce.
- **Cancel** — closes, writes nothing.
- **Save** — calls `update_teacher`, then `bus.notify()` so the Teachers list,
  the Validation panel and both grid views all re-render from one write.

All four fields are `ft.TextField`, so their change event is **`on_change`**,
which is correct for TextField. `on_select` is the `ft.Dropdown` rule and does
not apply here (CLAUDE.md §8).

### 4.1 Empty and invalid states

| State | Behaviour |
|---|---|
| Name cleared to empty | Save disabled; the status line says which field is required. No exception reaches the UI. |
| Target periods left blank | Treated as invalid, not as 0. "Target periods must be a whole number between 0 and 40." |
| Target periods `"abc"` | Same message. The `int()` failure is caught, as `on_add` already does. |
| Target periods `41` | Refused with the range in the message, before SQLite's CHECK can raise. |
| Nothing changed, Save pressed | Allowed. A no-op UPDATE, one `bus.notify()`. Not an error. |
| Teacher removed in another screen first | `update_teacher` raises `ValueError`; the dialog shows it and closes. |
| Teacher has 0 assignments | Editing is normal. The preview will show an UNDER violation if the target is above 0 — which is already true today. |
| Duplicate `short_name` | **Allowed.** The column has no UNIQUE constraint, and `_build_safe_export_names` already dedupes collisions defensively. See §5. |

---

## 5. Edge case: renaming changes export sheet names

`exports._build_safe_export_names` derives XLSX sheet names and CSV zip entry
names from teacher identifiers, and its own docstring records that
"short_name has no UNIQUE constraint in the schema, so post-sanitization
collisions are handled defensively even though today's real seed has none".

Renaming a teacher therefore changes their sheet name in the next export, and
two teachers can be given the same short name. Both are acceptable — the
sanitiser already dedupes — but the spec records it so it is not discovered as a
surprise. **No export code changes in this feature.**

---

## 6. Invariants, and how each is preserved

| Invariant | How this feature preserves it |
|---|---|
| **630 slots, each assigned exactly once** | No `assignments` row is read or written. Tested by snapshotting every assignment row before and after an edit and asserting byte-equality. |
| **Split-regular covers 5 days exactly once** | Same — no assignment write is possible. |
| **Class master holds period 1 all week** | `class_masters` is not touched. A rename does not move the row; `teacher_id` is unchanged. |
| **Orphan, never delete** | No deletion path exists in this feature at all. |
| **Teacher-view and class-view never disagree** | Both render `teachers.full_name` live from the same table; there is no cached copy. One `bus.notify()` re-renders both from the single write. |
| **Sentinel is not a teacher** | Guard 1, plus the list's existing `WHERE t.id != 0`. |
| **Preview-then-commit** | `preview_update_teacher` stages and rolls back; `update_teacher` commits. Separate functions (law 4.3). |

---

## 7. Acceptance criteria — quantitative

1. `update_teacher` executes **exactly one** SQL statement against `teachers`
   and **zero** against `assignments`.
2. After any edit, `SELECT id, teacher_id, class_section_id, day, period,
   slot_type, subject_id, custom_subject, custom_short, group_type, block_id
   FROM assignments ORDER BY id` returns a result **identical** to before.
3. `check_conservation`, `check_split_regular`, `check_teacher_clashes`,
   `check_vacancies`, `check_class_master_locks` and `check_block_integrity`
   return **the same violations** before and after an edit. Only
   `check_period_counts` may differ, and only when `target_periods` changed.
4. Editing `target_periods` from *n* to *m* on a teacher with *a* assigned rows
   produces exactly one `VIOLATION_COUNT_UNDER` when `a < m`, exactly one
   `VIOLATION_COUNT_OVER` when `a > m`, and none when `a == m`.
5. `preview_update_teacher` leaves the database byte-identical — asserted on a
   full-table snapshot, not just on `teachers`.
6. Each of the five guards in §3.1 raises `ValueError` with a message naming the
   offending field, and writes nothing.
7. The sentinel cannot be edited by verb or by screen.
8. The Teachers list shows an Edit button on **every** row it renders, active and
   inactive alike.
9. Full suite green, **zero new failures, zero skips**, `ruff check .` clean,
   **no new entry in `requirements.txt`**.

---

## 8. Out of scope

- **Editing `active` / `left_date` through this form.** They are owned by
  `remove_teacher` and `reactivate_teacher`, which also orphan assignments,
  delete the `class_masters` row and re-point `elective_blocks`. Setting
  `active = 0` through a bare field edit would skip all of that and leave an
  inactive teacher still holding periods — a corrupt state today's code cannot
  otherwise reach.
- **Editing `id`.** Every foreign key in the schema depends on it.
- **Bulk edit** of several teachers at once.
- **Merging two teacher records.** The handover flow (`reassign_all`) already
  covers moving one teacher's load to another.
- **Any change to exports**, despite §5's knock-on.
- **Recording the edit in history.** Issue 3 builds the action journal; when it
  lands it will pick this verb up like every other mutation. Deliberately not
  pre-empted here.

---

## 9. Requirement trace

| Verbatim requirement | Satisfied by |
|---|---|
| "Teacher records currently cannot be edited after creation." | §1 — establishes the gap, with the two-statement sweep proving no update path exists. |
| "Required: an option to edit an existing teacher's record." | §3 (`preview_update_teacher` / `update_teacher`), §4 (the Edit button and dialog on every row). |
| CONTEXT: "The 630 conservation law is absolute" | §2 (structurally unreachable), §6, §7.1–7.3. |
| CONTEXT: "Every mutation keeps preview-then-commit" | §3.2, §4, §6. |
| CONTEXT: "No planning/validation logic inside widgets" | §3 — the screen calls `preview_update_teacher` and renders the result; it computes nothing. |
| CONTEXT: "no new runtime dependency" | §7.9. None needed. |
| CONTEXT: "Any schema change bumps user_version" | Not applicable — §Schema: no change, no migration. |

---

## 10. Build order

| # | Layer | RED proves | Commit |
|---|---|---|---|
| 0 | This spec + `docs/manual-tests/FEAT-095.md`; baseline suite green | 635 is the baseline | `docs(P12): FEAT-095 spec` |
| 1 | `preview_update_teacher` + `update_teacher` + the five guards | an edit changes the row; every guard refuses; preview leaves the db byte-identical; assignments unchanged | `feat(P12): teachers can be edited` |
| 2 | The Edit button and dialog | every rendered row offers Edit; the dialog pre-fills; Cancel writes nothing; Save notifies the bus | `feat(P12): the screen that reaches it` |

Layers 1 and 2 **must ship together or in immediate succession** —
`tests/test_ui_wiring.py`'s `test_every_public_operation_is_reachable_from_the_ui`
sweeps `operations.py`'s public names against `timetable/ui/`, so adding
`update_teacher` without its screen fails the suite. That rule is why FEAT-091
shipped its screen in the same change, and it applies here unchanged.

## 11. Verification

```bash
PY=./.venv/Scripts/python.exe
RUFF=ruff

$PY -m pytest -q && $RUFF check .
$PY -m timetable.app     # then docs/manual-tests/FEAT-095.md by hand
```

UI behaviour is not verifiable by the automated suite on this machine —
synthetic input does not reach the Flutter window (CLAUDE.md §8) — so the manual
checklist is a layer-0 deliverable, written before any code.
