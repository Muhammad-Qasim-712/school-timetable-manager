# FEAT-100 — Manual test checklist (Computer Science, and merging extras)

**Why this file exists.** The suite pins the arithmetic and the wiring: that a
merge moves five rows and both counters together, that conservation stays
clean, that the busy teachers are absent from the dropdown, that Cancel writes
nothing. It cannot confirm that a human can *find* any of it, and on this
machine it never will — synthetic mouse and keyboard input does not reach the
Flutter window, so a screenshot taken after a simulated click is not evidence
(CLAUDE.md §8). Everything below needs a human.

```bash
./.venv/Scripts/python.exe -m timetable.app
```

Sections B and C write to the timetable. Every step is undone by the feature
being tested, but take the usual copy first:

```bash
cp data/timetable.db data/timetable.backup.db
```

---

## A. The subject arrives on its own

The first launch after this change runs the migration against the live
database. Nothing to click; just confirm it happened.

| # | Test | Expected | Pass | What actually happened |
|---|---|---|---|---|
| 1 | Launch the app | Window opens as usual, no error banner | | |
| 2 | Class Editor → pick class `1` → click an empty cell (if any) or any amber cell → "Change teacher / subject" | A **Show all subjects** checkbox sits under the Subject dropdown | | |
| 3 | Tick it | The list **visibly** grows to every subject, Computer Science among them. If the list does not change on screen, the repaint is broken again | | |
| 4 | Untick it | The list narrows back to class 1's own five subjects | | |
| 5 | Quit and relaunch | Still exactly one "Computer Science" — the migration did not add a second | | |

## B. Merging a column of extras

Set-up: Class Editor → class `1`. Its amber (extra) columns are periods 3 and 6.

| # | Test | Expected | Pass | What actually happened |
|---|---|---|---|---|
| 6 | Click any amber cell in period 6 | The actions dialog offers **"Make this a weekly subject…"** | | |
| 7 | Click a green (regular) cell | That option is **absent** — merging is only offered on extras | | |
| 8 | Open the merge dialog from period 6 | It names what the column teaches today (PT on all five days) and says the class will have 6 weekly subjects and 1 extra afterwards | | |
| 9 | Look at the Teacher dropdown | Only teachers free at period 6 on **all five days**. Aamir, who teaches that column now, must **not** be listed | | |
| 10 | Look at the Subject dropdown | **Computer Science is already listed** — this dialog opens showing every subject, because its whole purpose is adding one the class does not teach | | |
| 10b | Choose Computer Science and a teacher, press **Check** | A summary appears: no clashes, no holes, and a list of teachers who would be off their target | | |
| 11 | Press **Cancel** | Dialog closes. The grid is unchanged — period 6 is still amber | | |
| 12 | Re-open, fill it in again, press **Merge the week** | Period 6 turns **green** on all five days and reads `CS/<teacher>` | | |
| 13 | Look at the class summary line | Now says "6 regular + 1 extra" | | |
| 14 | Validation tab | Conservation still reads the full total assigned, 0 open, 0 clashes | | |
| 15 | Validation tab, period counts | The teacher who took CS is 5 over target; the teachers who lost days are under. **This is expected** — settle it in the Teachers tab | | |

## C. Undo, and the way back

| # | Test | Expected | Pass | What actually happened |
|---|---|---|---|---|
| 16 | Press **Undo** in the app bar once | The whole merge reverses in one press — period 6 is amber again, five separate extras restored, summary back to "5 regular + 2 extra" | | |
| 17 | Validation tab | Still 0 violations. **If conservation now complains about composition, that is the bug this feature was most at risk of** | | |
| 18 | Merge period 6 again, then click a green cell in it → "Turn back into extra periods…" | Dialog explains the class goes back to 5 weekly subjects and 2 extras | | |
| 19 | Confirm it | Column is amber again, still reading CS on all five days (an extra may re-teach a subject — Req 8) | | |
| 20 | On a class with **two** extras already (e.g. `2B`), click a green cell | "Turn back into extra periods…" is **absent** — it already has its full allowance | | |

## D. The escape is everywhere it should be

| # | Test | Expected | Pass | What actually happened |
|---|---|---|---|---|
| 21 | Open Slots tab, any row with a Subject dropdown | "Show all subjects" is beside it | | |
| 22 | Builder tab, pick a class, then tick "Show all subjects", then change the class | The tick survives the class change and the list stays wide | | |
| 23 | Generate tab, pick a class | Each Subject row carries its own "Show all subjects" | | |
| 24 | Grid tab, click a cell → per-day edit dialog | "Show all subjects" is beside the Subject dropdown | | |

## E. What is deliberately not done

Not a test — a note for whoever reads this next. Computer Science has **not**
been placed in any class. The mechanism is built and reachable; which extra
column each class gives up is a curriculum decision, because those columns are
currently teaching Urdu (18 periods), PT (17), English (9), Tables (5), Maths
(4), Nazra (3), Islamiat (2) and General Science (2). Seating CS in seven
classes would consume 35 of those 60.

Note also that classes 4A, 5A and 5B have only one extra column each and it is
period 7 in all three, while only two teachers are free at period 7 on all five
days. **At most two of those three can be given CS** until a regular column is
moved to free up a third.
