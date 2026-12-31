# FEAT-098 — Manual test checklist (Export tab)

**Why this file exists.** Page size, embedded fonts, colour operators and sheet
names are all checked automatically — `pypdf` and `openpyxl` are already
dependencies, so the suite reads the generated files rather than trusting them.
What no test can judge is whether the output **looks like the samples**, and
whether the packaged `.exe` can find its font on the school's machine. That is
what this checklist is for. Written before any code, as a layer-0 deliverable.

**Have the samples open beside you** while working through Section C:

```
sample_files/TeacherwiseConcised_Timetable.pdf
sample_files/ClasswiseConcised_ByClass_Timetable (1).pdf
sample_files/ClasswiseDetailed_Timetable.pdf
sample_files/TeacherwiseDetailed_Timetable.pdf
```

```bash
cp data/timetable.db data/timetable.backup.db
./.venv/Scripts/python.exe -m timetable.app
```

---

## A. The packaged build — do this one first

This is the only item that can fail *only* on the school's machine. The current
`.exe` does **not** contain the font: the build's own manifest mentions
`reportlab` 194 times and `Vera*.ttf` zero times.

| # | Test | Expected | Pass | What actually happened |
|---|---|---|---|---|
| 1 | **Diagnose reports the font.** Rebuild and run `dist\TimetableManager.exe --diagnose`. | A line reading `fonts: OK (Vera registered)` alongside the sqlite/ortools lines. If it is missing or reports a failure, **stop** — exports would work in development and crash for the school. | ☐ | |
| 2 | **Export from the packaged app.** Launch the `.exe` itself, not the source, and export one PDF. | The file is written and opens. No error about a missing font. | ☐ | |

---

## B. Selection — produce only what was asked for

| # | Test | Expected | Pass | What actually happened |
|---|---|---|---|---|
| 3 | **The tab exists.** Look at the tab bar. | An **Export** tab. The old "Export All" button is **gone** from the top bar — two export surfaces with different behaviour is the confusion to avoid. | ☐ | |
| 4 | **One type, one format.** Empty `exports\`. Tick only *Teacher-wise concise*, choose **PDF**, Export. | **Exactly one** file: `concise_teacherwise.pdf`. No xlsx, no csv, no other type. | ☐ | |
| 5 | **The result line is honest.** Read the message after test 4. | It names exactly the file that was written — one name, not twelve. | ☐ | |
| 6 | **Two types, one format.** Empty the folder. Tick two types, choose **Excel**, Export. | Exactly two `.xlsx` files, and nothing else. | ☐ | |
| 7 | **All four, one format.** Tick all four, choose PDF. | Four PDFs. Still no xlsx and no csv. | ☐ | |
| 8 | **CSV still available.** Tick one type, choose **CSV**. | A `.csv` for a concise type, or a `_csv.zip` for a detailed one. CSV was kept deliberately — there are three writers, not two. | ☐ | |
| 9 | **Nothing ticked is refused.** Untick everything and press Export. | A message asking you to tick at least one. **No files written**, and no silent nothing-happened. | ☐ | |

---

## C. Does it look like the samples? — open both side by side

| # | Test | Expected | Pass | What actually happened |
|---|---|---|---|---|
| 10 | **Concise is landscape.** Open the generated `concise_teacherwise.pdf` beside `TeacherwiseConcised_Timetable.pdf`. | Both are **A4 landscape**, one page for the current roster. | ☐ | |
| 11 | **Detailed is portrait.** Open the generated `detailed_by_class.pdf` beside `ClasswiseDetailed_Timetable.pdf`. | Both are **A4 portrait**. Today every export was landscape, so this is a visible change. | ☐ | |
| 12 | **No grey band.** Look at the header row of any generated PDF. | Black text on white, thin rules. **No grey fill** behind the header — the samples have none, and the old code did. | ☐ | |
| 13 | **The title block.** Look at the top of a concise PDF. | A large title naming the academic session, then a subtitle in the sample's wording. Compare the sizes against the sample: title clearly larger than everything else. | ☐ | |
| 14 | **The session you typed appears.** Change the Academic session field to something obvious like `1999-2000`, export, and open the file. | That exact string appears in the title. | ☐ | |
| 15 | **The letterforms are close.** Compare a line of body text against the sample at the same zoom. | Very similar — the samples use DejaVu Sans and this uses Bitstream Vera, which DejaVu descends from. Not pixel-identical; report it if it looks like a *different* typeface (e.g. Helvetica or Times). | ☐ | |
| 16 | **Class naming.** Look at a class-wise export. | `Class 10 - Section A`, not `10-A`. | ☐ | |
| 17 | **Class order.** Look at the class-wise concise export. | Classes run **10 down to 1**, matching the sample's own subtitle. | ☐ | |
| 18 | **Teacher subtitle.** Look at a teacher-wise detailed sheet. | `N periods/week` under each teacher's name, and the number is right for that teacher. | ☐ | |
| 19 | **Multi-page behaviour.** Look at a detailed export that runs past one page. | The table's header row **repeats** on every page, and a `Page N of M` footer appears. Neither is in the samples; both are stated defaults. Say if you would rather they were not there. | ☐ | |

---

## D. Excel

| # | Test | Expected | Pass | What actually happened |
|---|---|---|---|---|
| 20 | **It no longer looks like raw data.** Open a generated `.xlsx`. | A title block across the top, a **bold** header row, thin borders, and columns wide enough to read without resizing. | ☐ | |
| 21 | **The header stays put.** Scroll down a long sheet. | The header row is **frozen** and stays visible. | ☐ | |
| 22 | **It prints sensibly.** File → Print Preview on a generated workbook. | A4, orientation matching the PDF for that type, fitted to the page width, header repeating. | ☐ | |
| 23 | **Sheet names survive the longer class names.** Open `detailed_by_class.xlsx` and read the tabs. | One tab per class, each readable and distinct. Excel caps names at 31 characters and `Class 10 - Section A` is 20 before any suffix — if two tabs collide or a name is truncated to something ambiguous, report it. | ☐ | |

---

## E. Nothing was changed by exporting

| # | Test | Expected | Pass | What actually happened |
|---|---|---|---|---|
| 24 | **The timetable is untouched.** After all of the above, open **Validation**. | Conservation reads **630/630** and the violation list is exactly what it was before you started. | ☐ | |
| 25 | **No history entry.** Open **Undo / History**. | Exporting created **no** action. Exports read; they never write. | ☐ | |

---

## Recording the run

Date run: ____________ · Build / commit: ____________ · Run by: ____________

**Item 1 is blocking.** The font is not in today's `.exe`, and an export that
works in development and fails on the school's machine is the exact failure
`build.py` exists to prevent.

**Items 10–19 are the ones only you can judge** — the suite checks page size,
embedded font and absence of colour, but not whether it looks right.
