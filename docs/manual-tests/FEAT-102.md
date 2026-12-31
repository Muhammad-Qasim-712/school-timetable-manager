# FEAT-102 — Manual test checklist (locked period 1, the Comp/Bio pair)

**Why this file exists.** The suite proves that no plan touches period 1 or
the pair (a sweep of 620 requests on the live data). It cannot click.
Synthetic input does not reach the Flutter window on this machine
(CLAUDE.md §8), so everything below needs a human.

Back up first: the first launch pairs Comp/Bio in the live timetable. That
is undoable from History, but take the copy anyway.

```bash
cp dist/data/timetable.db dist/data/timetable.pre-102.db
```

| # | Test | Expected | Pass | What actually happened |
|---|---|---|---|---|
| 1 | Launch; open History | Two entries: "Paired Computer/Biology, class 9 period 5" and "…class 10 period 2" | | |
| 2 | Grid, class-wise | 9A and 9B period V both read `Comp/Bilal, BIO/Sadia`; 10A/10B period II both read `Comp/Bilal, BIO/Maryam` | | |
| 3 | Grid, teacher-wise | Bilal: `Comp/9A,9B` at V and `Comp/10A,10B` at II; Sadia `BIO/9A,9B`; weekly totals unchanged | | |
| 4 | Drag any period-1 cell to another period | "This period is locked … class teacher" and no plan | | |
| 5 | Drag a period onto period 1 | Same message, no plan | | |
| 6 | Drag Bilal's 9th Comp period anywhere | "This is the Comp/Bio pair …", no plan | | |
| 7 | Drag other periods around in 9th/10th | Plans appear; none mentions period 1 or Comp/BIO | | |
| 8 | Class Editor, 9A, click a period-V cell | Explains the pair; no Move, no Change, no Delete | | |
| 9 | Class Editor, any class, click a period-1 cell | "Change class teacher…" offered; no "Move to another slot" | | |
| 10 | Change class teacher → pick a teacher → Change | All five days of period 1 change; subject the same | | |
| 11 | Undo (History) | Class teacher restored | | |
| 12 | Undo the two pairing entries, restart the app | Comp and Bio show separately again and are NOT re-paired | | |
| 13 | Class Editor, 9A period V, "Pair as Comp/Bio…" | Re-pairs; both sections show the pair again | | |
| 14 | Export, Diary | 9A and 9B both list Computer and Biology at V | | |
