# FEAT-096 — Manual test checklist (Class-filtered subject dropdown)

**Why this file exists.** Dropdown contents are not verifiable by the automated
suite on this machine: synthetic input does not reach the Flutter window
(CLAUDE.md §8). The suite pins the derivation and the option lists; only a
person can confirm each screen shows the right list at the right moment.
Written before any code, as a layer-0 deliverable.

**Run against a copy, not the school's live database:**

```bash
cp data/timetable.db data/timetable.backup.db
./.venv/Scripts/python.exe -m timetable.app
```

Reference sets from the live roster, for checking against:

- **10A** teaches 8 subjects: Chemistry, Computer, English, Maths, Pakistan
  Studies, Physics, TJQ, Urdu.
- **Class 1** teaches 5.
- **7A** teaches 6 — and **Computer is taught there by two different teachers in
  two different periods**, which items 9 and 10 rely on.
- There are **16** subjects in total, so a correct filter for 10A hides 8 of
  them.

---

| # | Test | Expected | Pass | What actually happened |
|---|---|---|---|---|
| 1 | **Class Editor filters.** Class Editor → 10A → add a period. Open the Subject dropdown. | Exactly **8** subjects, the ones listed above. **Biology, Islamiat, Urdu-B, Nazra, G.Sc** and the rest of the 16 are absent. | ☐ | |
| 2 | **A different class shows a different list.** Same screen, switch to **Class 1**. | Exactly **5** subjects. Chemistry and Physics are **not** offered to class 1. | ☐ | |
| 3 | **The count really is filtered.** Compare item 1's list against the full 16. | 8 shown, 8 hidden. If all 16 appear, the filter is not wired on this screen. | ☐ | |
| 4 | **Grid cell edit filters.** Grid → Teacher-wise → click a filled 10A cell → the per-day edit dialog. | Subject dropdown shows 10A's 8, not all 16. | ☐ | |
| 5 | **Open Slots filters per row.** Open Slots tab, find a row that is an empty gap (not an orphan). | Its Subject dropdown offers only that row's own class's subjects. Two rows from different classes offer **different** lists. | ☐ | |
| 6 | **Assign-open-slots filters per row.** Teachers tab → pick a teacher → Show open slots. | Each listed slot has its **own** subject dropdown, filtered to that slot's class. There is no longer one shared dropdown above the list serving every class. | ☐ | |
| 7 | **Split-regular parts filter.** Class Editor → 10A → "Split this period across the week". | Each part's Subject dropdown shows 10A's 8. | ☐ | |
| 8 | **Generate screen filters.** Generate tab → choose a class → look at the per-subject rows. | Each Subject dropdown is filtered to the chosen class. | ☐ | |
| 9 | **Two teachers, one subject, one class — still listed once.** Class Editor → **7A**. Open the Subject dropdown. | **Computer appears exactly once**, not twice, even though two teachers teach it in two periods. A duplicate here means the derivation is not using DISTINCT. | ☐ | |
| 10 | **And it can still be assigned again.** In 7A, add or edit a period and choose Computer with a third teacher. | Accepted. The filter must not have introduced any restriction on repeating a subject. *(Undo afterwards.)* | ☐ | |
| 11 | **Builder before a class is chosen.** Builder tab, fresh. Do **not** pick a class. Open Subject. | All 16 subjects. No class is known yet, so nothing can be filtered. | ☐ | |
| 12 | **Builder filters once a class is chosen.** Now choose **10A** in the Class-section dropdown, then open Subject. | The list **changes** to 10A's 8. If it still shows 16, the class dropdown's `on_select` is not wired — this is the exact defect CLAUDE.md §8 records. | ☐ | |
| 13 | **Builder re-filters on a second change.** Switch the class to **Class 1**. | Subject list changes again, to 5. It must track every change, not just the first. | ☐ | |
| 14 | **The deliberate escape.** On any filtered picker, tick **"Show all subjects"**. | The list becomes all 16, so a class can be given a subject it has never had. | ☐ | |
| 15 | **The escape is off by default.** Close and re-open that screen. | The checkbox is **unticked** and the list is filtered again. Filtered is what the user sees first. | ☐ | |
| 16 | **The anti-deadlock escape.** This is the one that matters most — it is why the filter is a default and not a cage. Make a class with no regular periods (or use a fresh database: `Import` a roster without a timetable), then open any subject picker for it. | **All 16** subjects are offered, not zero. If it shows an empty dropdown, initial timetable construction is impossible and this is a blocking defect. | ☐ | |
| 17 | **Nothing was written.** After working through items 1–16, open **Validation**. | Conservation still reads 630/630 and the violation list is unchanged from before you started. Building pickers must not touch the timetable. | ☐ | |
| 18 | **The solver's draft still names subjects correctly.** Generate a draft on any class and read the proposed rows. | Every proposed period names its subject properly. The draft renderer is a lookup, not a picker, and must **not** be filtered — a blank or wrong name here is a defect. | ☐ | |
| 19 | **Import still matches subjects.** Import a CSV roster/timetable as usual. | Subjects resolve by name exactly as before. The importer is not a picker and must be unaffected. | ☐ | |
| 20 | **Tukra entry is unaffected.** Class Editor → add an **extra** period with a custom name. | The free-text extra-period name field still works. Extras carry free text, not a subject id. | ☐ | |

---

## Recording the run

Date run: ____________ · Build / commit: ____________ · Run by: ____________

Any row that fails is a defect, not a note. **Item 16 is the blocking one** — if
a class with no periods offers no subjects, the Builder cannot start a
timetable and the feature must not ship.
