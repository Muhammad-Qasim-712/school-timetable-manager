# FEAT-097 — Rollback and Action History

**Phase:** P12 · **Issue 3 of 4** in the post-release round. **The large one.**
**Feature:** FEAT-097 (`timetable/db.py`, `timetable/operations.py`,
`timetable/importer.py`, `timetable/ui/history.py`, `timetable/ui/chain_move.py`)
**Upstream deps:** FEAT-090 (`change_log`, `commit_plan`, `undo_change`),
FEAT-080 (RefreshBus).
**Schema:** **yes** — three new tables, three triggers, `PRAGMA user_version`
1 → 2, with a migration and a pre-migration backup.

---

## 1. Goal

Verbatim requirement:

> - The software currently has no rollback.
> - Required: a rollback control, plus a separately maintained action history
>   listing recent actions.
> - Each history entry is ONE action = a whole set of atomic steps.
> - Rollback is all-or-nothing: every step in that action reverts, or none does.
> - The user's example: a plan that shuffled a slot in 3 steps to avoid clashes
>   appears in history as ONE action, and rolling it back reverts all three
>   steps.
> - Order is strict LIFO per D2.

### 1.1 One correction to the requirement's premise

"The software currently has no rollback" is not quite right, and the difference
matters. `commit_plan` journals to `change_log`, and `ui/history.py` renders an
**Undo button on every batch**, in any order:

```python
        for batch in batches:
            undo_button = ft.TextButton(content="Undo")

            def on_undo(e, batch_id=batch.batch_id) -> None:
                try:
                    undo_change(db, batch_id)
```

So rollback exists, but it covers **one** of the twenty committing verbs. The
real gap is coverage, not absence — and the fix is therefore not "add undo" but
"make the journal cover everything", which is what the user chose.

### 1.2 What the decisions cost, stated plainly

**Strict LIFO removes a shipped capability.** Today any batch can be undone in
any order; after this, only the top of the stack can. The user accepted that
explicitly. It is what makes a pop provably safe: each one returns the database
to a state that was previously valid, so no rollback needs its own validation
gate.

**`change_log` is superseded, and this costs nothing.** Measured on both
databases before designing:

```
dist/data/timetable.db: user_version=1 assignments=630 change_log=0
data/timetable.db     : user_version=1 assignments=630 change_log=0
```

**Zero rows in production.** No committed plan is lost by moving to the new
tables, because there are none. The old table is left in place — data is never
deleted — but no code path reads or writes it after this feature.

---

## 2. The mechanism: triggers, not discipline

Recon found **27 write statements** to `assignments` across three modules, of
which exactly one path journalled. The obvious implementation — call a
`record()` helper beside every write — has a fatal property: it is correct only
while every present and future author remembers. A history that is silently
90% complete is worse than none, because it looks complete.

So the recording is done by **three SQLite triggers on `assignments`**
(AFTER INSERT, AFTER UPDATE, AFTER DELETE). Coverage then becomes *structural*:
every write is captured, including writes added by features that do not exist
yet, and including writes by code that has never heard of this feature.

Verified before specifying (sqlite 3.45.3, bundled — no new dependency):

```
json_object: {"a":1,"b":null}
trigger captured: [('update', '{"id":1,"v":"a"}', '{"id":1,"v":"b"}')]
existing triggers in the live db: 0
```

JSON1 is core in SQLite since 3.38, so `json_object()` needs nothing added, and
the reversal side parses it with stdlib `json`.

---

## 3. Schema

`PRAGMA user_version` 1 → 2.

```sql
CREATE TABLE IF NOT EXISTS action_log (
    id           INTEGER PRIMARY KEY,
    description  TEXT NOT NULL,
    committed_at TEXT NOT NULL,
    undone_at    TEXT
);

CREATE TABLE IF NOT EXISTS action_step (
    id            INTEGER PRIMARY KEY,     -- write order, exactly
    action_id     INTEGER REFERENCES action_log(id),   -- NULL = untracked
    op            TEXT NOT NULL CHECK (op IN ('insert', 'update', 'delete')),
    assignment_id INTEGER NOT NULL,
    before_row    TEXT,                    -- json_object of OLD.*; NULL on insert
    after_row     TEXT                     -- json_object of NEW.*; NULL on delete
);

CREATE TABLE IF NOT EXISTS action_recording (
    id         INTEGER PRIMARY KEY CHECK (id = 1),
    action_id  INTEGER,                    -- the action currently open
    suppressed INTEGER NOT NULL DEFAULT 0  -- 1 while a rollback reverses
);
```

`action_step.id` is the write order and is what reversal walks backwards.

### 3.1 Why row images, not column deltas

`change_log` records `from_period`/`to_period` and the teacher/subject columns —
a **delta**, which cannot express an INSERT or a DELETE. The mutation surface
contains both (`place_assignment`, `remove_assignment`, `set_split_regular`'s
delete-then-insert, `create_elective_block`, the importer's full replace).

Reversing a DELETE requires re-inserting the **entire row including its `id`**,
or `action_step.assignment_id` and every later reference would dangle. So each
step stores full before/after images.

### 3.2 The three triggers

Each is guarded by the recording state, and each writes one step row:

```sql
CREATE TRIGGER IF NOT EXISTS assignments_after_insert
AFTER INSERT ON assignments
WHEN (SELECT suppressed FROM action_recording WHERE id = 1) = 0
BEGIN
    INSERT INTO action_step (action_id, op, assignment_id, before_row, after_row)
    VALUES (
        (SELECT action_id FROM action_recording WHERE id = 1),
        'insert', NEW.id, NULL,
        json_object('id', NEW.id, 'teacher_id', NEW.teacher_id, …)
    );
END;
```

UPDATE stores both images; DELETE stores `before_row` only. All eleven
`assignments` columns are captured: `id`, `teacher_id`, `class_section_id`,
`day`, `period`, `slot_type`, `subject_id`, `custom_subject`, `custom_short`,
`group_type`, `block_id`.

---

## 4. The API

> **Amended by FEAT-099 §3.2:** `close_action` COMMITS the recording pointer.
> Leaving the reset pending meant a later `db.rollback()` — which every
> preview performs — restored the closed action's id, so the next gesture
> joined it and one entry held two edits. "Nothing is committed here" applies
> to the action row and its steps, not to the pointer.

In `operations.py`:

```python
@contextmanager
def recorded_action(db: sqlite3.Connection, description: str) -> Iterator[int]:
    """Everything written to `assignments` inside this block is ONE action.

    Re-entrant: a nested use joins the action already open rather than starting
    a second one, so a verb that calls another verb still produces one history
    entry — which is exactly the user's three-step plan example.
    """

@dataclass(frozen=True)
class ActionRecord:
    action_id: int
    description: str
    committed_at: str
    step_count: int
    undone: bool
    is_top: bool

def list_actions(db, limit: int = 50) -> list[ActionRecord]:
    """Newest first."""

def rollback_blocked_reason(db) -> Optional[str]:
    """Why the top action cannot be rolled back, or None."""

def rollback_last_action(db) -> int:
    """Reverse every step of the newest un-undone action, or none of them."""
```

### 4.1 Re-entrancy is the requirement, not a convenience

The user's example — *"a plan that shuffled a slot in 3 steps appears in history
as ONE action"* — is precisely nesting. `commit_plan` approves several steps,
each writing five rows; `remove_teacher` orphans assignments, deletes a
`class_masters` row and re-points two `elective_blocks` columns. Both must be
one entry. Re-entrancy delivers that without any verb knowing whether it is the
outermost.

### 4.2 Reversal

Walk the action's steps by `id` **descending**, with `suppressed = 1` so the
undo does not record itself:

| `op` | Reversal |
|---|---|
| `insert` | `DELETE FROM assignments WHERE id = ?` |
| `delete` | `INSERT INTO assignments (…) VALUES (…)` from `before_row`, **id included** |
| `update` | `UPDATE assignments SET … WHERE id = ?` from `before_row` |

One transaction: all steps revert or none does, satisfying "all-or-nothing"
structurally rather than by care. Then `undone_at` is stamped and the whole
thing commits once.

Suppression, not "no open action", is used deliberately: a reversal that wrote
steps with `action_id IS NULL` would look like an untracked write and block the
next rollback (§4.3).

### 4.3 Untracked writes cannot be silently tolerated

A LIFO stack asserts something strong: popping returns the database to a state
that was previously valid. That assertion is **false** the moment a write
happens outside any action.

The triggers therefore still record such writes, with `action_id IS NULL`. Then:

```python
def rollback_blocked_reason(db) -> Optional[str]:
    # "3 change(s) were made outside the history since this action;
    #  rolling back could not restore a known-good state."
```

`rollback_last_action` refuses when an untracked step exists with an `id` higher
than the top action's highest step. The history says so out loud instead of
quietly restoring the wrong thing.

This is a safety net, not the plan. §5 wraps every verb; a test asserts the net
stays empty in normal use.

---

## 5. Coverage — every committing verb

> **Amended by FEAT-099 §3.3:** `place_assignment` and
> `apply_timetable_import` were specified here but never wrapped, so their
> writes were untracked and disabled every Roll back button permanently.
> Both are wrapped now, and the §5.1 sweep parses `importer.py` too.

Eighteen verbs commit and touch `assignments`, plus the importer's apply. Each
is wrapped in `recorded_action` with a human description:

| Verb | Description written to history |
|---|---|
| `reassign` | "Changed a period's teacher/subject" |
| `place_assignment` | "Added a period" |
| `remove_assignment` | "Deleted a period" |
| `fill_tukra` / `clear_tukra` / `rename_tukra` | "Filled/Cleared/Renamed an extra period" |
| `set_split_regular` | "Split a period across the week" |
| `set_class_master` | "Set a class master" |
| `assign_open_slot` | "Filled an open slot" |
| `create_elective_block` / `edit_elective_block` / `move_block` | "Created/Edited/Moved an elective block" |
| `remove_teacher` | "Removed a teacher and orphaned their periods" |
| `reassign_all` | "Handed over a teacher's periods" |
| `unassign_column` | "Unassigned a subject for the week" |
| `commit_move_session` | "Moved a period, resolving clashes" |
| `commit_plan` | its existing `description` — the plan's first line |
| `apply_timetable_import` | "Imported a timetable (N periods)" |

`add_teacher`, `update_teacher` and `reactivate_teacher` write only to
`teachers` and are **not** wrapped: this history is about the timetable, and
FEAT-095 §8 already recorded that they would be picked up here only if they
touched assignments. `remove_teacher` is wrapped because it orphans rows.

Verbs that stage and roll back (`preview_*`, `open_pending_session`,
`approve_next_step`, `step_back`, `cancel_plan`) need **no** change: their step
rows are written inside the same transaction and are discarded by the same
`rollback()`. §7 tests that a cancelled preview leaves no history entry.

### 5.1 The invariant that keeps coverage honest

A test sweeps `operations.py`, `resolver.py` and `importer.py` for statements
writing to `assignments` and asserts each sits inside a function that is either
wrapped or explicitly allow-listed with a reason — the same technique
`test_ui_wiring.py` already uses for reachability. **A new mutation path added
later fails this test until it is either wrapped or justified.**

---

## 6. Migration

`db.py` gains `ensure_action_log(db)`, following the additive, idempotent
pattern `ensure_change_log` already uses, plus the version bump:

1. If `PRAGMA user_version >= 2`, return. Idempotent.
2. **Back up first.** Copy the database file beside itself as
   `timetable.db.v1-backup` before any DDL. If the copy fails, the migration
   does not run. Requirement: "leaves the existing production database intact
   and recoverable."
3. In one transaction: create the three tables, seed
   `action_recording` with `(1, NULL, 0)`, create the three triggers,
   `PRAGMA user_version = 2`.
4. **On any exception: `rollback()` and re-raise.** `user_version` stays 1, no
   table or trigger survives, and the backup is untouched. The app then still
   runs on the old schema.

Rollback-on-failure is real here because every statement in step 3 is
transactional in SQLite — DDL included.

### 6.1 What the user sees after migrating

The history starts **empty**. Previously committed plans stay in the timetable
(nothing is undone by migrating) and are no longer individually undoable —
which costs nothing, because both production databases have zero `change_log`
rows.

### 6.2 Growth, and pruning

A full import writes ~1260 step rows at roughly 150 bytes of JSON each — about
190 KB for one action. Unbounded, this grows forever.

`list_actions` keeps the last **50** actions; `prune_actions(db, keep=50)`
deletes older `action_log` rows and their steps, and runs after each
`recorded_action` commits. Pruned actions are below the stack's reach under
LIFO anyway, so nothing reachable is lost.

---

## 7. Invariants, and how each is preserved

| Invariant | How preserved |
|---|---|
| **630 slots, each assigned exactly once** | A rollback restores exact row images including ids. Tested: snapshot all 630 rows → perform each wrapped verb → roll back → assert the snapshot is byte-identical. Run for every verb in §5, not a sample. |
| **All-or-nothing** | One transaction per reversal; an exception mid-way rolls the whole thing back and leaves `undone_at` unset, so the action stays on the stack. |
| **Split-regular covers 5 days exactly once** | `set_split_regular` deletes then inserts; both are captured, and reversal replays them backwards. Tested with a real split column. |
| **Class master holds period 1** | `set_class_master` wrapped; `remove_teacher`'s `class_masters` delete is **not** captured by these triggers (they watch `assignments` only) — §9 records this as a known limit rather than hiding it. |
| **Orphan, never delete** | Reversal restores rows; it never deletes one that was not inserted by the action being reversed. |
| **Views never disagree** | Both derive from `assignments`; one `bus.notify()` after rollback re-renders both. |
| **Preview-then-commit** | Unchanged. Previews roll back, taking their step rows with them. |
| **LIFO is honest** | §4.3 — untracked writes block a pop rather than corrupting one. |

---

## 8. Acceptance criteria — quantitative

1. Every one of the 18 wrapped verbs produces **exactly one** `action_log` row.
2. `commit_plan` on a 3-step plan produces **one** action containing **15**
   step rows (3 steps × 5 days) — the user's example, measured.
3. Rolling back any wrapped verb restores all 630 assignment rows byte-identical
   across all eleven columns.
4. `rollback_last_action` on an action whose reversal fails part-way leaves
   **zero** rows changed and `undone_at` NULL.
5. Only the top un-undone action can be rolled back; attempting an older one is
   refused with a reason naming what blocks it.
6. After rolling back the top, the next-newest becomes the top.
7. A cancelled preview or a cancelled plan session leaves **zero** `action_log`
   rows.
8. A write outside any `recorded_action` produces a step with
   `action_id IS NULL`, and `rollback_blocked_reason` names it.
9. A rollback records **no** new action (`suppressed` works).
10. Migration on a copy of the production database: `user_version` becomes 2,
    all 630 rows intact, `timetable.db.v1-backup` exists, and a forced failure
    leaves `user_version` at 1 with no new tables.
11. `action_log` never exceeds 50 rows after pruning.
12. Full suite green, **zero new failures, zero skips**, `ruff check .` clean,
    **no new dependency**.

---

## 9. Out of scope, and known limits

- **Redo.** Rolling back is one-way.
- **Rolling back a non-top action.** D2, settled.
- **Non-`assignments` tables.** The triggers watch `assignments` only, so
  `remove_teacher`'s `class_masters` deletion and its `elective_blocks`
  re-pointing are **not** reversed by a rollback of that action. Its assignment
  orphaning is. **This is a real gap and is recorded rather than hidden**;
  extending the triggers to those tables is a follow-up, and the History entry
  for a teacher removal will say so in its description.
- **Editing teacher records** (FEAT-095) — no assignment row, no history entry.
- **Recovering the old `change_log`** — superseded; both production databases
  have zero rows in it.

---

## 10. Requirement trace

| Verbatim requirement | Satisfied by |
|---|---|
| "currently has no rollback" | §1.1 — corrected: rollback exists for 1 of 20 verbs; the gap is coverage. |
| "a rollback control" | §11 layer 4 — the History screen's Roll back button. |
| "a separately maintained action history listing recent actions" | §3 (`action_log`), §4 (`list_actions`). |
| "Each history entry is ONE action = a whole set of atomic steps" | §4.1 re-entrancy; §8.2 measures the 3-step plan as one entry. |
| "Rollback is all-or-nothing" | §4.2 single transaction; §8.4. |
| "a plan that shuffled a slot in 3 steps… reverts all three" | §8.2, §8.3. |
| "Order is strict LIFO per D2" | §4, §8.5, §8.6. |
| CONTEXT: 630 absolute | §7, §8.3 — byte-identical restoration of all eleven columns. |
| CONTEXT: schema change bumps user_version + migration | §6, §8.10. |
| CONTEXT: no new runtime dependency | JSON1 and triggers are core SQLite; §8.12. |
| CONTEXT: preview-then-commit | §5 — previews unchanged, §8.7. |

---

## 11. Build order

| # | Layer | RED proves | Commit |
|---|---|---|---|
| 0 | This spec + `docs/manual-tests/FEAT-097.md`; baseline green | 681 is the baseline | `docs(P12): FEAT-097 spec` |
| 1 | Schema, triggers, `ensure_action_log`, migration | triggers capture insert/update/delete images; migration is idempotent; forced failure leaves v1 intact | `feat(P12): the timetable records what changes it` |
| 2 | `recorded_action`, `list_actions`, `rollback_last_action`, pruning | one entry per action, nesting joins; reversal restores byte-identical rows; LIFO refuses; suppression works | `feat(P12): one action, rolled back whole` |
| 3 | Wrap all 18 verbs + the importer; the coverage sweep | every verb yields one entry; no untracked writes in normal use | `feat(P12): every mutation joins the history` |
| 4 | History screen + Roll back control | the top action is rollable, older ones are not, with the reason shown | `feat(P12): the rollback control` |

Layer 3 is the largest and the one most likely to surface surprises; it is
deliberately after the machinery is proven so that failures there are about
coverage, not about the mechanism.

## 12. Verification

```bash
PY=./.venv/Scripts/python.exe
RUFF=ruff

$PY -m pytest -q && $RUFF check .
cp data/timetable.db /tmp/mig-test.db     # migration rehearsed on a COPY first
$PY -m timetable.app                       # then docs/manual-tests/FEAT-097.md
```

The migration is rehearsed against a copy of the real database and its numbers
reported, before it is ever run against the production file.
