# FEAT-097 — Manual test checklist (Rollback and action history)

**Why this file exists.** The automated suite pins the triggers, the reversal
and the LIFO rules against a test database. It cannot confirm the screen, and it
cannot confirm the migration against *your* real database. Written before any
code, as a layer-0 deliverable.

**This is the one feature in the round that changes the schema.** Before
anything else:

```bash
cp data/timetable.db data/timetable.backup.db
cp dist/data/timetable.db dist/data/timetable.backup.db
```

The app also writes its own `timetable.db.v1-backup` before migrating, but do
not rely on a feature you are in the middle of testing.

```bash
./.venv/Scripts/python.exe -m timetable.app
```

---

## A. The migration — do these first, before anything else

| # | Test | Expected | Pass | What actually happened |
|---|---|---|---|---|
| 1 | **The backup appears.** Start the app once on a database that has never been migrated. Look in the folder beside it. | A file `timetable.db.v1-backup` exists, and it is the size the database was before starting. | ☐ | |
| 2 | **Nothing was lost.** Open **Validation**. | Conservation reads **630/630**. Every violation is what it was before the migration. Not one period moved. | ☐ | |
| 3 | **It runs once.** Close the app and start it again. | It starts normally. The backup file is **not** overwritten with the post-migration database, and no error appears. | ☐ | |
| 4 | **History is empty, and that is correct.** Open **Undo / History**. | It says there are no actions yet. Previously committed plans are still in the timetable — migrating undoes nothing — they are simply not on the new stack. | ☐ | |

---

## B. One action, whole

| # | Test | Expected | Pass | What actually happened |
|---|---|---|---|---|
| 5 | **A simple edit is one entry.** Class Editor → change one period's teacher. Open History. | **Exactly one** new entry, described in plain language. Not five entries for five days. | ☐ | |
| 6 | **The user's own example.** Grid → drag a slot so a multi-step plan is needed → approve every step → save. Open History. | **ONE** entry for the whole plan, however many steps it had. If a 3-step plan produces 3 entries, the nesting is wrong and this is a defect. | ☐ | |
| 7 | **Roll it back.** Press **Roll back** on that entry. | Every step reverts together. The grid returns exactly to its previous state — check two or three of the cells the plan touched, not just one. | ☐ | |
| 8 | **Still 630.** Open Validation after test 7. | Conservation reads 630/630 and the violation list matches what it was before test 6. | ☐ | |
| 9 | **A removal is one entry.** Teachers → remove a teacher, keeping the record. Open History. | One entry, describing a teacher removal and their orphaned periods. | ☐ | |
| 10 | **Roll back the removal.** Press Roll back. | Their periods return to them. **Known limit:** if they were a class master, that row is *not* restored — the triggers watch `assignments` only, and FEAT-097 §9 records this. Confirm the entry's description warned you. | ☐ | |

---

## C. Strict LIFO — the behaviour that was deliberately restricted

| # | Test | Expected | Pass | What actually happened |
|---|---|---|---|---|
| 11 | **Only the top offers Roll back.** Make three separate changes. Open History. | The **newest** entry has an enabled Roll back button. The two older ones **do not**. This is the capability that was deliberately given up — if every entry is rollable, D2 was not implemented. | ☐ | |
| 12 | **Popping exposes the next.** Roll back the newest. | The middle entry now becomes the top and offers Roll back. The rolled-back one is marked as undone. | ☐ | |
| 13 | **All the way down.** Roll back twice more. | All three revert, in reverse order. The timetable is exactly as it was before test 11. Verify against Validation, not by eye. | ☐ | |
| 14 | **An undone action cannot be undone twice.** Look at an entry you already rolled back. | Its Roll back button is disabled or absent. | ☐ | |

---

## D. Nothing is recorded that should not be

| # | Test | Expected | Pass | What actually happened |
|---|---|---|---|---|
| 15 | **A cancelled preview leaves nothing.** Start any edit that shows a preview, then Cancel. Open History. | **No** new entry. The preview staged and rolled back, and its record went with it. | ☐ | |
| 16 | **A cancelled plan leaves nothing.** Start a drag-and-drop plan, approve one step, then Cancel. | No new entry, and the timetable is unchanged. | ☐ | |
| 17 | **A rollback is not itself an action.** Roll something back, then open History. | The list does **not** gain a new "rolled back X" entry. If it does, the suppression is not working and the stack will grow with every undo. | ☐ | |
| 18 | **Editing a teacher record makes no entry.** Teachers → Edit → change a name → Save. | No history entry. This history is about the timetable, and no period moved. | ☐ | |

---

## E. The big one, and the honest refusal

| # | Test | Expected | Pass | What actually happened |
|---|---|---|---|---|
| 19 | **Import is one action.** Import tab → import a full timetable with replace. Open History. | **One** entry naming how many periods were imported — not 1260. | ☐ | |
| 20 | **Roll back an import.** Press Roll back on it. | The entire previous timetable returns. Validation reads 630/630. This is the largest reversal the feature performs; if anything is going to be slow, it is this — note how long it takes. | ☐ | |
| 21 | **History does not grow forever.** Make enough changes to exceed 50 actions (or check after heavy use). | The list keeps the most recent 50. Older ones are pruned, and the app stays responsive. | ☐ | |

---

## F. Restart

| # | Test | Expected | Pass | What actually happened |
|---|---|---|---|---|
| 22 | **History survives a restart.** Make a change, close the app completely, reopen it, open History. | The entry is still there, still described correctly, and still rollable if it is the top. | ☐ | |
| 23 | **Roll back after a restart.** Press Roll back on it now. | It reverts correctly. A record written before the restart must still reverse exactly. | ☐ | |

---

## Recording the run

Date run: ____________ · Build / commit: ____________ · Run by: ____________

**Section A is blocking.** If the migration loses a single period, or if
conservation is not 630/630 after it, stop and restore from
`data/timetable.backup.db` before doing anything else.

**Test 6 is the requirement's own example** — a 3-step plan must appear as one
entry. **Test 11 is the deliberate restriction** — if every entry is rollable,
strict LIFO was not built.
