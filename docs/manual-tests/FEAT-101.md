# FEAT-101 — Manual test checklist (the diary export)

**Why this file exists.** The suite pins the shape, the sheet layout and the
file names. It cannot show that the Export tab's new checkbox can be found and
ticked, because synthetic input does not reach the Flutter window on this
machine (CLAUDE.md §8). Exporting writes files only and never touches the
timetable.

```bash
./.venv/Scripts/python.exe -m timetable.app
```

| # | Test | Expected | Pass | What actually happened |
|---|---|---|---|---|
| 1 | Open the Export tab | Five checkboxes; the last reads "Diary (who teaches what, per class)" | | |
| 2 | Untick all but Diary, choose Excel, press Export | Status line names `diary_timetable.xlsx` only | | |
| 3 | Open it beside `docs/Diary_Time_Table.xlsx` | Same layout: 10 A left, 10 B right, peach titles, blue headers, grade 10 → 1 | | |
| 4 | Read the teacher names | Whole names with no designation (`Mr.Waleed Maqsood`, not `…, SST`) | | |
| 5 | Find 10 A period III | Two lines: `Pakistan Studies (1,2,3)` and `TJQ (4,5)` | | |
| 6 | Excel → Print Preview | Landscape, one page wide; no class block cut across a page | | |
| 7 | Repeat with PDF | `diary_timetable.pdf`, 3 pages, no grade split across pages | | |
| 8 | Repeat with CSV | `diary_timetable.csv` opens as one flat list | | |
| 9 | Clear the session field, export Excel | Blocks start on row 1 with no session line | | |
