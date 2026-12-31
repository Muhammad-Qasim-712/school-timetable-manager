# FEAT-099 — Manual test checklist (clickable steps, one undo per press)

**Why this file exists.** The automated suite pins the wiring: that a click
reaches the controller, that only one step's cells are painted, that two edits
produce two history entries. It cannot confirm what the animation *looks like*,
and on this machine it never will — synthetic mouse and keyboard input does not
reach the Flutter window, so a screenshot taken after a simulated click is not
evidence (CLAUDE.md §8). Sections A and B need a human.

```bash
./.venv/Scripts/python.exe -m timetable.app
```

Section B writes to the history. Nothing here is destructive — every step is
undone by the feature being tested — but if you are testing against the real
timetable, take the usual copy first:

```bash
cp data/timetable.db data/timetable.backup.db
```

---

## A. The plan's steps are links

Set-up for every row: open the **Grid** tab in Teacher-wise mode, drag a filled
cell onto an empty cell in another teacher's row, and let the plan panel appear.

| # | Test | Expected | Pass | What actually happened |
|---|---|---|---|---|
| 1 | **Nothing moves on its own.** Watch the grid for ten seconds after the panel appears. Do not click anything. | No cell changes colour. No badge appears. The plan is written out and completely still. | ☐ | |
| 2 | **A step is visibly clickable.** Look at the step list. | Each step reads as a link — coloured, and it highlights under the mouse. The heading says the steps can be clicked. | ☐ | |
| 3 | **Clicking one blinks its pair.** Click step 1. | Exactly two cells (or two groups, for a split-regular column) blink, in two different colours — the cells it leaves and the cells it lands on. Nothing else in the grid blinks. | ☐ | |
| 4 | **It keeps blinking.** Keep watching for ten seconds without touching anything. | It is still blinking, at a steady pulse. It does not stop after one pass and it does not move on to step 2. | ☐ | |
| 5 | **The badge says which step.** Look at the number on the blinking cells while step 2 is selected. | It reads **2**, matching the written line — not 1. | ☐ | |
| 6 | **The next step takes over.** With step 1 blinking, click step 2. | Step 1's cells go back to normal immediately — no leftover tint, no leftover badge — and step 2's pair starts blinking. Only one pair is ever lit. | ☐ | |
| 7 | **The selected step is readable.** While a step blinks, look at the step list. | The clicked step stays visibly marked the whole time, including during the dark half of the blink. You can always tell which step you are looking at. | ☐ | |
| 8 | **Play all steps.** Press "Play all steps". | The old behaviour returns: the whole plan cycles step by step, repeatedly, exactly as it used to. | ☐ | |
| 9 | **Switching plans is clean.** Click a step, let it blink, then select a different plan (Plan B). | The blink stops. No cell is left tinted or badged. The new plan's steps are listed and still. | ☐ | |
| 10 | **Cancel is clean.** Click a step, let it blink, then press Cancel. | The panel closes, the blink stops, and the dragged cell's provisional colour is cleared. The grid looks untouched. | ☐ | |
| 11 | **The walk-through is clickable too.** Press "Use this plan", then click a step in the approval list. | The steps are still links, still carry their ✓ / ▶ / · markers **in their own colours**, and clicking one blinks its pair on the grid. | ☐ | |
| 12 | **Approving still works.** Approve every step. | It saves, the panel closes itself, and the grid refreshes. No stale plan, no cell left blinking. | ☐ | |
| 13 | **A hidden row is revealed** *(the one real risk in this change)*. Before dragging, type a teacher's name into the search box so the grid shows only a few rows. Do the drag, then click a step that touches a teacher not on screen. | The search box clears, the full grid comes back, the row scrolls into view, and then the pair blinks. **The plan panel stays open** — if it disappears, that is the defect this row exists to catch. | ☐ | |
| 14 | **The Class Editor is unchanged.** Open the Class Editor and start a move from there. | The plan dialog looks and behaves exactly as it did before this change. Its steps are plain text, not links — there is no grid behind it to blink. | ☐ | |

## B. One press, one action

| # | Test | Expected | Pass | What actually happened |
|---|---|---|---|---|
| 15 | **Two edits are two entries** *(the reported bug)*. Edit a cell through the Edit dialog — **change a dropdown at least once first**, so a preview runs. Then edit a *different* cell the same way. Open History. | **Two** separate entries, each reading "Changed a period's teacher or subject". Not one entry with two changes. | ☐ | |
| 16 | **One press undoes one.** Press the enabled Roll back. | Only the **second** edit is reversed. The first is still in place on the grid. | ☐ | |
| 17 | **The button shifts down.** Look at the History list again. | The entry you just undid is marked as rolled back, and the Roll back button is now enabled on the entry **before** it — the second-newest change. | ☐ | |
| 18 | **And again.** Press it. | The first edit is now reversed too. Both are undone, one press each. | ☐ | |
| 19 | **Adding a period does not kill Roll back** *(the second defect)*. Add a period by hand in the Class Editor, then open History. | "Added a period" is listed as its own entry, and Roll back is **enabled**. If instead every button is greyed out with "changes were made outside the history", the fix did not take. | ☐ | |
| 20 | **Rolling back an added period.** Press Roll back on it. | The period is removed and the cell is open again. | ☐ | |
| 21 | **An import is one entry.** Import a timetable (use a small test file, not the real one, unless you have the backup above). Open History. | One entry, "Imported a timetable (N periods)", with N matching what the import reported. Roll back is enabled. | ☐ | |
| 22 | **A plan is still one entry.** Do a drag-and-drop move and approve the whole plan. Open History. | **One** entry for the whole plan, however many steps it had — the nesting rule from FEAT-097 still holds. Rolling it back reverses every step of it together. | ☐ | |

---

## Recording the run

Date run: ____________  ·  Build / commit: ____________  ·  Run by: ____________

Any row that fails is a defect, not a note. Record what happened in the last
column and file it before the feature is called done — a checklist shipped with
empty boxes says the feature is unverified, which is exactly what it means.
