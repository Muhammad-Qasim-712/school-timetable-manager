# FEAT-095 — Manual test checklist (Edit a teacher record)

**Why this file exists.** UI behaviour is not verifiable by the automated suite
on this machine: synthetic mouse and keyboard input does not reach the Flutter
window (CLAUDE.md §8). The suite pins the verbs, the guards and the invariants;
only a person can confirm the screen behaves. Written before any code, as a
layer-0 deliverable.

**Run against a copy, not the school's live database:**

```bash
cp data/timetable.db data/timetable.backup.db
./.venv/Scripts/python.exe -m timetable.app
```

Open the **Teachers** tab.

The worked examples use the real roster: **Mr.Kamal intern** (id 20, 25 periods)
and **Mr.Waleed Maqsood, SST** (id 4). If the roster has changed, substitute any
active teacher and record which you used.

---

| # | Test | Expected | Pass | What actually happened |
|---|---|---|---|---|
| 1 | **Edit is offered.** Look at the teacher list. | Every row has an **Edit** button, beside Remove (active rows) or Reactivate (inactive rows). No row is missing one. | ☐ | |
| 2 | **The sentinel is absent.** Scan the whole list. | There is **no** "Unassigned" row and nothing with 0 as its id. It is filtered out and cannot be edited. | ☐ | |
| 3 | **The form pre-fills.** Click Edit on Mr.Kamal intern. | All four fields carry his current values — full name, short name, designation, target periods (25). Nothing is blank that should not be. | ☐ | |
| 4 | **Cancel writes nothing.** Change the full name to "XXX", then press **Cancel**. | The dialog closes. The list still shows the original name. Re-open Edit: the field shows the original name, not "XXX". | ☐ | |
| 5 | **A rename works end to end.** Edit the full name to "Mr.Kamal Intern" (capital I) and Save. | The list updates immediately. The **Grid** tab's teacher-wise view shows the new name. The **Validation** tab still shows the same violations as before. | ☐ | |
| 6 | **Both views agree.** With the rename from test 5 still applied, check Grid → Teacher-wise and Grid → Class-wise. | The new name appears in the teacher view; the class view is unchanged (it shows subjects and class names, not teacher full names). Neither view shows a stale name. | ☐ | |
| 7 | **The timetable did not move.** After test 5, open **Validation**. | Conservation still reads 630/630. No new clash, no new open slot, no new split-regular or master-lock violation. A rename must not move a single period. | ☐ | |
| 8 | **Target periods preview.** Edit Mr.Kamal intern, change Target periods from 25 to **30**, and read the preview line *before* saving. | The preview names him with an **under** violation — 25 assigned against a target of 30, under by 5. Nothing is saved yet. | ☐ | |
| 9 | **Cancel after previewing.** Press Cancel on test 8. | The Validation tab is unchanged — no under/over violation for him. The preview must leave no trace. | ☐ | |
| 10 | **Saving the target change.** Repeat test 8 and Save. | Validation now shows exactly that one new violation. Conservation is still 630/630 — a target change moves no periods. | ☐ | |
| 11 | **Put it back.** Edit him again, set the target to 25, Save. | The violation disappears. Validation returns to its earlier state. | ☐ | |
| 12 | **Empty name refused.** Edit anyone, clear the Full name field, try to Save. | A clear message naming the field. Nothing is saved. No traceback, no crash, no raw SQLite error text. | ☐ | |
| 13 | **Non-numeric target refused.** Put `abc` in Target periods, try to Save. | "Target periods must be a whole number between 0 and 40." Nothing saved. | ☐ | |
| 14 | **Out-of-range target refused.** Put `41` in Target periods, try to Save. | Same message, naming the range. Nothing saved, and no raw CHECK-constraint error. | ☐ | |
| 15 | **Zero is allowed.** Put `0` in Target periods and Save. | Accepted — 0 is inside 0..40. Validation shows an **over** violation for however many periods they hold. Put it back afterwards. | ☐ | |
| 16 | **No-op save.** Edit someone, change nothing, press Save. | Accepted quietly. The list refreshes. Not an error. | ☐ | |
| 17 | **An inactive teacher is editable.** Find or create an inactive row (Remove → "Keep as inactive"), then Edit it. | The Edit button is present and the dialog works. Their name can be corrected even though they have left. | ☐ | |
| 18 | **Duplicate short name is allowed.** Give two teachers the same short name and Save both. | Both save. No error. *(Known and accepted — the column has no UNIQUE constraint and the export sanitiser dedupes. Test 19 checks the consequence.)* | ☐ | |
| 19 | **Exports survive a duplicate short name.** With test 18's duplicates in place, run **Export All**. | It completes. The two teachers get distinct sheet names in the XLSX. Undo test 18 afterwards. | ☐ | |
| 20 | **Restart persistence.** Rename someone, Save, close the app completely, reopen it. | The new name is still there. | ☐ | |

---

## Recording the run

Date run: ____________ · Build / commit: ____________ · Run by: ____________

Any row that fails is a defect, not a note. Record what happened in the last
column and report it before the feature is called done — a checklist shipped with
empty boxes says the feature is unverified, which is exactly what it means.
