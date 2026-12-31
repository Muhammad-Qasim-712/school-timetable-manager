# FEAT-092 — Manual test checklist

**Why this file exists.** Drag, drop, blink, badge and scroll cannot be verified
on the development machine: synthetic mouse and keyboard input does not reach the
Flutter window, and a simulated click does not even switch a tab (CLAUDE.md §8).
A screenshot taken after synthetic input is evidence of nothing. The automated
suite pins the projection, the controller's state machine, the drop's meaning and
the dialog's seams — **everything except the gesture itself**. This checklist is
the only thing that can close that gap, which is why it is a deliverable of the
feature and was written before the code.

**Run it against a copy, not the school's live database:**

```bash
cp data/timetable.db data/timetable.backup.db
./.venv/Scripts/python.exe -m timetable.app
```

Open the **Grid** tab and leave it on **Teacher-wise**.

The worked examples use the real roster: **Kamal** teaches Physics in 9B P2,
9A P3, 10B P4 and 10A P6, plus GK in 2B P7. **WaleedM** is busy at P1 (10A),
P3 (7A), P4 (6A), P5 (7B) and P7 (10B), and **free at P2 and P6**. If the roster
has changed since, pick any equivalent pair and record which you used.

---

| # | Test | Expected | Pass | What actually happened |
|---|---|---|---|---|
| 1 | **A pure-staffing plan.** Drag 9B P2 (`Phys/9B` on Kamal's row) onto WaleedM's **P2** cell, which is empty. | The dragged cell turns red. One plan: **"Plan A — 1 step(s)"**. Its single line reads *"Give 9B Phys (period 2, all 5 days) to WaleedM — Kamal no longer teaches it"*. The blink shows one pair: Kamal P2 and WaleedM P2, both lit at once, badged **1**. | ☐ | |
| 2 | **A multi-step cascade.** Drag 9A P3 (`Phys/9A` on Kamal's row) onto WaleedM's **P6** cell. WaleedM teaches 7A at P3, so a chain is needed. | At least two plans, **Plan A** preselected, each labelled with its step count. The written list and the blink both run 1, 2, 3, 4 in order; each step lights a *pair* of cells simultaneously with its number on both halves. | ☐ | |
| 3 | **Switching plans mid-animation.** While test 2's Plan A is still blinking, click **Plan B**. | Plan A's sequence stops immediately. No cell is left coloured from it. Plan B's list appears and its blink restarts cleanly from step 1. Nothing overlaps. | ☐ | |
| 4 | **Cancel mid-animation.** Start test 2 again and press **Cancel** while the blink is running. | The animation stops, every cell returns to normal, **the red provisional cell clears too**, and the grid is exactly as it was. | ☐ | |
| 4b | **Cancel after the blink has finished.** Let the sequence run to the end, then Cancel. | Same result — no cell left tinted, red cleared. | ☐ | |
| 4c | **Dismiss with Escape** instead of clicking Cancel. | Identical to Cancel: animation stopped, colours cleared, nothing written. | ☐ | |
| 5 | **Replay.** With a plan selected and its blink finished, press **Replay**. | The same plan's sequence runs again from step 1. Pressing it mid-run restarts cleanly rather than overlapping. | ☐ | |
| 6 | **Confirm — grid.** Re-run test 1 and press **Use this plan**, then approve each step. | The walkthrough appears, one step at a time, saying nothing is saved yet. On the last approval it saves and offers **Undo**. The grid refreshes: 9B P2 now shows on **WaleedM's** row and is gone from Kamal's. | ☐ | |
| 7 | **Confirm — database.** Without closing the app, check the change independently. | **Undo / History** lists the new batch with the right description and step count. Re-open the Class Editor for **9B period 2**: all five days show WaleedM, the subject is still Physics, and the period is unchanged. Totals: Kamal's weekly total fell by 5, WaleedM's rose by 5. | ☐ | |
| 7b | **Undo.** Press **Undo this change**. | Every row goes back to Kamal. The grid refreshes to its original state. | ☐ | |
| 8 | **Drop onto an occupied cell.** Drag 9A P3 onto a WaleedM cell that already has something in it (e.g. P1, `Chem/10A`). | The drag springs back. **No dialog opens, nothing turns red.** | ☐ | |
| 9 | *(superseded by item 19 — a same-teacher drop is now a period move, not a refusal.)* | | | |
| 10 | **Drop a tukra cell.** Find an extra-period cell in the teacher grid and drag it onto any empty cell. | A message dialog explaining that an extra period is one day's slack and has no week to re-staff. No plans are offered. | ☐ | |
| 11 | **An ambiguous multi-class source.** Find a teacher whose period cell names **two** classes (text like `X/9A(1,2),Y/7B(3,4,5)`) and drag it. | A **"Which one?"** chooser appears first, listing each class-section. Picking one continues into the plan dialog for *that* column. No plan is offered before the choice is made. | ☐ | |
| 12 | **Zero plans.** Drag a column onto a teacher whose week cannot absorb it (try several; a class-master period 1 or an elective-block column is a reliable refusal). | A dialog saying plainly that no clash-free way was found within eight moves, with a **single Close** button. Not an error, not a traceback. The red provisional colouring is cleared. | ☐ | |
| 13 | **A step whose row is filtered out.** Set up test 2, then before selecting a plan type a search term into the grid's find box that hides one of the teachers the plan touches. Select the plan. | That step **still appears** in the written list, marked *"(not visible in this view)"*. The sequence keeps its timing — the list highlight still advances in step. Nothing crashes and no stray cell is left lit. | ☐ | |
| 14 | **A step whose row is merely scrolled away.** Clear the search box, scroll so a teacher the plan touches is off-screen, then select the plan. | The grid **scrolls to** that row before its pair blinks, and the blink starts only once the row has settled — the cells are not lit while the list is still moving. | ☐ | |
| 15 | **The advisory sentence.** Perform test 2 (dropped on P6, plans that keep P3 and plans that move it). | The first line of the dialog names **both** the period you dropped on and the period the selected plan actually uses. Switching plans **updates that sentence** to match the new plan. | ☐ | |
| 16 | **Click still works.** Click — do not drag — any filled teacher-grid cell. | The existing cell-edit dialog opens exactly as before, with its day banner. Drag-and-drop has not replaced clicking. | ☐ | |
| 17 | *(superseded by item 22 — the plan is no longer a window over the grid at all.)* | | | |
| 18 | **The blink keeps going.** Leave the plan window open and watch. | The sequence cycles continuously, pass after pass, with a short pause between cycles. It stops the moment you switch plans, press Confirm, press Cancel, or hit Escape — not a beat later. | ☐ | |
| 19 | **Move a period without leaving the grid.** Drag 9A P3 (`Phys/9A` on Kamal's row) onto one of **Kamal's own empty cells** — say P1. | Plans appear exactly as they do for another teacher. This is a period move, so the period you dropped on is honoured **exactly** — every plan puts 9A Physics at P1. No dialog tells you to go to the Class Editor. | ☐ | |
| 20 | **A same-teacher drop with nowhere to land.** Drag a column onto one of the same teacher's empty cells where that period is an *extra* for the class, or is locked. | A plain sentence saying no clash-free way was found, worded about **moving the period** — not about giving it to another teacher. One Close button. | ☐ | |
| 21 | *(struck — FEAT-094 removed the window, so nothing can hide behind it.)* | | | |

| 22 | **Grid and plan, both visible.** Perform test 2 and watch. | The plan appears **beside** the grid (wide screen) or **underneath** it (narrow screen), never on top. Both are fully visible at once and the blinking pairs are watchable the whole time the plan is on screen. | ☐ | |
| 23 | **Scrolling still works** *(the one real risk in this change)*. With the panel open, scroll the teacher list to the very last teacher — by mouse wheel, and by Page Down. | The list scrolls all the way. If only the first several teachers are reachable, stop and report it: that is the FEAT-050 bug returning, and FEAT-094 §2.1 predicted exactly this spot. | ☐ | |
| 24 | **Approving stays in the panel.** Press "Use this plan". | The step-by-step approval appears **in the same panel**. No dialog reappears over the grid. | ☐ | |
| 25 | **The panel closes itself.** Approve the last step. | It saves, the panel disappears on its own, and the grid refreshes to the new state. No stale plan is left beside a timetable that has moved on. | ☐ | |

---

## Recording the run

Date run: ____________  ·  Build / commit: ____________  ·  Run by: ____________

Any row that fails is a defect, not a note. Record what happened in the last
column and file it before the feature is called done — a checklist shipped with
empty boxes says the feature is unverified, which is exactly what it means.
