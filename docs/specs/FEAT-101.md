# FEAT-101 — The diary timetable, a fifth export

## 1. Why

`docs/Diary_Time_Table.xlsx` is a hand-made printout the principal carries
round the school: for every class, *who* is teaching *what* in *which*
period. It was typed by hand from the app's own timetable, which means it
goes stale the moment anything moves. The four existing exports cannot stand
in for it. They are grids of short names (`Math/Bushra(1,2)`); the diary is a
list of whole names.

It is a fifth **rendering** of `assignments`, not new data (CLAUDE.md law
4.1). There is no schema change.

## 2. The sample, as measured

| Feature | Sample |
|---|---|
| Sheets | one, landscape |
| Layout | two blocks per band: cols A–C section A, D spacer, E–G section B |
| Widths | 24 / 20 / 10 / 4 / 24 / 20 / 10 |
| Order | grade 10 → 1, two blank rows between bands |
| Block title | `Timetable for Class 10 A` (`Timetable for Class 1` with no section), merged ×3, bold 12pt, fill `FCE4D6` |
| Column header | `Teachers' name` · `subjects` · `periods`, bold, fill `DDEBF7` |
| Entry | `Mr.Umair` · `Maths` · `IV` — periods in Roman numerals |
| Day-split / tukra | one line per part, days in the subject: `TJQ (4,5)`, `PST (1,2,3)` at the same period |
| Elective | both subjects listed in both sections (`Computer` + `Biology` at II) |
| Absent | borders, S.#, totals, designation |

## 3. Shape — `build_diary_shape(db) -> list[DiaryClassBlock]`

- Classes grade DESC, section ASC: the same order as `build_detailed_class_shape`.
- For each class and period, rows are grouped by `(teacher_id, label)` into a
  set of days. All five days → bare label; otherwise `label (d1,d2,…)`.
  Groups are ordered by earliest day, then teacher id. The sample's own
  in-period order is hand-made and not reproducible.
- **Elective blocks** expand to both of their rows (computer and bio) in
  every class of the block, since half the class goes to each room.
- **Teacher**: `_diary_teacher_name` removes the designation from the *end*
  of `full_name` (case-insensitive, with any `, ( )` around it). If it is not
  found at the end, the name is returned unchanged. The sentinel prints
  `Unassigned`.
- **Subject**: `subjects.canonical_name` (user's decision, 2026-10-07). A
  custom tukra uses `custom_subject`, falling back to `custom_short`.
- An empty period produces no line. Holes belong to the validation panel.

## 4. Writers

`"diary"` is registered in `ExportKind`, `_FILENAME_STEMS` (`diary_timetable`),
`_SHAPE_BUILDERS`, `_PAGE_SETUP` and `_SUBTITLES`. `to_xlsx`, `to_csv` and
`to_pdf` each branch to their own diary writer, because the diary is not one
header over a grid and `_style_worksheet` does not fit it.

- **XLSX**: the sample's layout, widths, merges and fills. An optional
  session line goes on row 1, with blocks starting at row 3. Landscape A4,
  fit to one page wide. A manual row break is inserted before any band that
  would straddle a page (40 rows/page).
- **CSV**: flat `Class, Teachers' name, subjects, periods`. Side-by-side bands
  mean nothing in CSV.
- **PDF**: portrait A4, Vera. One 7-column table per band
  (block | spacer | block), title and header rows in the sample's colours, a
  grid around each block, and each band in `KeepTogether`. This is the only
  coloured PDF, because its design reference is the only coloured one.

## 5. Reachability

The Export tab's `_TYPES` gains `("diary", …)`. The screen already hands
every ticked kind to `export_selected`, so there is nothing else to wire.

## 6. Known differences from the sample on the live database (2026-10-07)

- Wording: the sample says `GK`, `G. Sc`, `SST`, `PST` and `Computer Science`
  (grades 6–9). The export uses each subject's canonical name.
- 9th/10th electives: the sample lists Computer **and** Biology in both
  sections. The live database has no `elective_blocks` rows, so each half is a
  single row in one section, and the export shows it that way. Record the
  elective as a block and both sections list both.
- 7 A period VII and Class 1 period III differ in content. The sample
  ("Corrected") and the database disagree on the data itself, not on its
  rendering.
