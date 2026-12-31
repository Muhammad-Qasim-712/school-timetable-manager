# FEAT-098 — Export Tab with Selective Output

**Phase:** P12 · **Issue 4 of 4** in the post-release round.
**Feature:** FEAT-098 (`timetable/exports.py`, `timetable/ui/export_screen.py`
(new), `timetable/app.py`, `build.py`)
**Upstream deps:** FEAT-031 (the four shapes and three writers), FEAT-055
(the Export All button this replaces).
**Schema:** **no change.** Exports read; they never write.

---

## 1. Goal

Verbatim requirement:

> - The four existing timetable output types are not visually professional
>   enough, in Excel or in PDF.
> - The system currently produces all four types every time, with no choice.
> - Required: a dedicated Export tab.
> - All four output types listed with checkboxes; produce ONLY what is ticked.
> - The user also selects the file format — Excel or PDF — and only the
>   requested format is produced.
> - Visual output must follow the sample design files in the working folder.

Today the entire export surface is one AppBar button that runs `export_all` and
writes **twelve files** — four types × three formats — with no options at all.

---

## 2. What the samples specify

`sample_files/`, four PDFs, read and measured rather than eyeballed.

| File | Pages | Page setup | Font sizes |
|---|---|---|---|
| `TeacherwiseConcised_Timetable.pdf` | 1 | **A4 landscape** 842×595pt | 22, 13, 12, 11, 10, 9 |
| `ClasswiseConcised_ByClass_Timetable (1).pdf` | 1 | **A4 landscape** | as above |
| `ClasswiseDetailed_Timetable.pdf` | 2 | **A4 portrait** 595×842pt | 16, 11, 8 |
| `TeacherwiseDetailed_Timetable.pdf` | 2 | **A4 portrait** | 16, 11, 8 |

**Orientation splits by type** — concise landscape, detailed portrait. The
current code uses `landscape(A4)` for everything.

**Monochrome.** A content-stream scan finds **no fill colour operators at all**
— no `rg`, no `g`, no `RG`. Black text, hairline and 1pt rules, white paper.
Today's `("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey)` header band does not
appear in any sample and is removed.

**A title block.** Concise: `TIMETABLE FOR THE ACADEMIC SESSION 2026-27` at
22pt, then a subtitle — `TEACHER-WISE WEEKLY PERIOD ALLOCATION — SUMMARY` /
`CLASSWISE-CONCISED — ONE ROW PER CLASS, CLASS 10 TO CLASS 1`. Detailed:
`CLASSWISE TIMETABLE (DETAILED)` / `TEACHERWISE TIMETABLE (DETAILED)` at 16pt,
then a per-sheet heading.

The subtitle separator is **U+2014 EM DASH**, confirmed by codepoint. Any `?` or
replacement glyph in a terminal rendering of it is the terminal, not the data.

**Columns.** `S.#`, `NAME OF TEACHER` / `CLASS`, roman period labels `I`–`VII`,
`TOTAL PERIODS`. Detailed sheets use `Day` + `I`–`VII` with `Mon`–`Fri` rows.
Teacherwise detailed carries `N periods/week` under each teacher's name.

### 2.1 What they do not specify

Margins, column widths, row heights, cell padding, header repetition across
pages, page numbers, print date, and what happens when a table overflows one
page. **And all four samples are PDF — nothing specifies Excel at all.** Each
becomes a stated default in §5 rather than an invisible invention.

---

## 3. The font, and a packaging risk that is real

The samples embed `/DejaVuSans`, `/DejaVuSans-Bold`, `/DejaVuSans-BoldOblique`.
DejaVu is **not available anywhere**: not in the venv, not in
`reportlab/fonts/`, not in `C:\Windows\Fonts`, and matplotlib (which bundles it)
is not installed.

**Bitstream Vera is the answer**, and reportlab already ships it:

```
reportlab fonts dir: …/site-packages/reportlab/fonts
Vera files: ['Vera.ttf', 'VeraBI.ttf', 'VeraBd.ttf', 'VeraIt.ttf']
registered OK; width of 'Timetable' at 12pt: 60.13
```

DejaVu Sans is a **direct descendant** of Bitstream Vera Sans — the Latin
letterforms are the same design — so this matches the samples as closely as
anything can without shipping a new binary. No new package, no new asset.

### 3.1 The risk, confirmed rather than assumed

**The current `.exe` does not contain Vera.** From the build's own manifest:

```
Analysis-00.toc mentions "reportlab"  : 194 times
Analysis-00.toc mentions "Vera*.ttf"  : 0 times
```

PyInstaller collects reportlab's Python modules and **not** its data files. So
registering Vera would work perfectly in development and raise on the school's
machine the first time anyone pressed Export — precisely the class of failure
`build.py` exists to prevent, and precisely what happened with OR-Tools before
`--collect-all=ortools` was added.

**`build.py` therefore gains `--collect-data=reportlab`**, and `--diagnose`
gains a font line so a build that cannot find Vera says so at diagnosis time
rather than at export time:

```
fonts: OK (Vera registered)
```

This is layer 0 of the build order, not an afterthought: the check comes before
any styling work, because if it cannot be made to work the font decision has to
change.

---

## 4. Selective export

`export_all` is the only place the "produce everything" decision lives, and the
three writers are already per-kind. So selection needs no writer changes:

```python
ExportFormat = Literal["xlsx", "pdf", "csv"]

def export_selected(
    db: sqlite3.Connection,
    output_dir: Path,
    kinds: Sequence[ExportKind],
    formats: Sequence[ExportFormat],
    *,
    session: str = "",
) -> dict[str, Path]:
    """Build only the requested shapes and write only the requested formats."""
```

Each shape is built **only if** one of its kinds is requested — building all
four and writing one would still pay for four full timetable reads.

`export_all` is kept, delegating to `export_selected` with everything, so
nothing that calls it today changes behaviour.

**CSV stays as a third format.** D3 said "exactly two choices", but that
mis-stated the current count: there are three writers, not two, and `to_csv`
also produces `_csv.zip` for detailed kinds. No Word path exists anywhere —
confirmed by sweep — so D3's real intent (no Word, no new dependency) costs
nothing to honour.

---

## 5. The stated defaults

Each of these is a gap in the samples, decided here so it is visible.

| Gap | Decision |
|---|---|
| Margins | 15mm all round. Fits A4 in both orientations with the sample's column count. |
| Column widths | Proportional to content, computed from the longest cell per column, floor 18mm for period columns. |
| Header repetition | The table header row repeats on every page (`repeatRows=1`, already in use). |
| Page numbers | `Page N of M` at the bottom, 8pt, right-aligned. Not in the samples, but a multi-page detailed export without them is hard to collate. |
| Overflow | Rows flow to a second page rather than shrinking. The samples' concise files fit one page with 26 teachers; a larger roster gets page 2. |
| Excel | Mirrors the PDF (§6). |
| Academic session | A text field on the Export tab, pre-filled with the current school year, blank permitted. |

The session string is **not** stored: it appears in no table, column or setting,
and putting it in the database would mean a schema change for one string in a
feature that otherwise needs none.

---

## 6. Excel mirrors the PDF

Today `to_xlsx` is `df.to_excel(...)` with **no styling whatsoever** — no fonts,
fills, borders, column widths, freeze panes or print setup. That is why it does
not look professional, and it means the work is additive rather than a rewrite.

Using openpyxl, already a dependency:

- The same title block, merged across the table's width.
- Bold header row, **frozen** so it stays visible while scrolling.
- Thin borders on the data range; no fills, matching the samples' monochrome.
- Column widths sized to content.
- Print setup: A4, orientation matching the PDF for that type, fit-to-width,
  repeat the header row on every printed page.

### 6.1 The sheet-name limit is a real constraint here

Excel caps sheet names at 31 characters and forbids `: \ / ? * [ ]`.
`_build_safe_export_names` already sanitises and dedupes — its docstring records
that teacher id 1's name is *exactly* 31 characters and contains `/`.

§7's longer class names make this tighter: `Class 10 - Section A` is 20
characters before any dedupe suffix. The sanitiser is **re-checked against the
new names** rather than trusted, with a test that asserts every generated sheet
name is ≤31 characters and unique across all 18 class-sections and all 26
teachers.

---

## 7. Content changes

Three differences in the samples are content, not styling — they change what
`exports.py` *builds*, not just how it is drawn. All three are adopted.

| Change | Today | Samples | Touches |
|---|---|---|---|
| Class naming | `10-A` | `Class 10 - Section A` | `build_concise_class_shape`, `build_detailed_class_shape` |
| Class order | ascending | **descending, 10 → 1** | `build_concise_class_shape` |
| Teacher subtitle | absent | `N periods/week` | `build_detailed_teacher_shape` |

`DetailedTeacherSheet` already carries `weekly_total`, so the subtitle needs no
new query.

> ⚠️ **Recorded because the answer was ambiguous.** The decision came back with
> all three changes ticked *and* "None — styling only", which is their
> mutually-exclusive opt-out. Read as inclusive ticking, since each specific
> change was affirmatively chosen and adopting them is what "follow the samples"
> asks for. **If styling-only was meant, these three drop out and §6.1's
> tightened sheet-name check relaxes with them.**

---

## 8. The screen

`timetable/ui/export_screen.py`, a tenth tab:

```
Academic session  [ 2026-27 ]

Which timetables?            Which format?
[x] Teacher-wise concise     ( ) PDF
[x] Class-wise concise       (o) Excel
[ ] Detailed by class        ( ) CSV
[ ] Detailed by teacher

                             [ Export ]
Wrote 2 files to exports\: concise_teacherwise.xlsx, concise_classwise.xlsx
```

- Four `ft.Checkbox`, wired with **`on_change`** — correct for Checkbox; the
  `on_select` rule is `ft.Dropdown`-only (CLAUDE.md §8).
- Format as an `ft.RadioGroup` — also `on_change`.
- **Nothing ticked** → Export is refused with "Tick at least one timetable to
  export", not a silent no-op.
- The result line names every file written, and only those.
- The screen must contain a bounded scroller or be scrollable itself, or
  `test_every_tab_can_reach_all_of_its_content` fails.

Adding a tab costs one label, one body, and **updating the hard-coded nine-label
list at `tests/test_ui_wiring.py:683`**, which asserts `len(bodies) == len(labels)`
under the comment "tab list changed; update this test".

The AppBar's `build_export_all_button` is **removed**: two export surfaces with
different behaviour is the confusion the user already reported about the grid.

---

## 9. Invariants

Exports read the timetable and write files. No mutation path is touched, no
`assignments` row is read for writing, and no history action is created.

| Invariant | How preserved |
|---|---|
| **630 slots, each assigned exactly once** | Tested by snapshotting all 630 rows, running every kind × every format, and asserting the snapshot is identical. |
| **Teacher-view and class-view never disagree** | Both shapes derive from the same `generate_*_view` functions, unchanged. |
| **No new runtime dependency** | Vera ships inside reportlab; openpyxl and pandas are already dependencies. |
| **Schema** | Untouched. |

---

## 10. Acceptance criteria — quantitative

1. Ticking one type and one format writes **exactly one** file; `export_all`
   still writes **twelve**.
2. Ticking nothing is refused with a message; zero files are written.
3. Concise PDFs are **842×595pt** (A4 landscape); detailed PDFs are
   **595×842pt** (A4 portrait) — asserted by reading the generated PDF.
4. A generated PDF's page 1 embeds **Vera**, and contains **no fill-colour
   operator**.
5. Concise PDFs carry the session title at 22pt and their subtitle; detailed
   PDFs carry their 16pt title.
6. `Class 10 - Section A` appears in class exports; classes are ordered 10 → 1.
7. Teacherwise detailed sheets carry `N periods/week`.
8. Every XLSX sheet name is **≤ 31 characters**, contains none of `: \ / ? * [ ]`,
   and is unique across all 18 classes and all 26 teachers.
9. Every XLSX has a frozen header row and non-default column widths.
10. All 630 assignment rows are identical before and after a full export, and
    `action_log` gains **zero** rows.
11. `dist/TimetableManager.exe --diagnose` reports `fonts: OK (Vera registered)`.
12. Full suite green, **zero new failures, zero skips**, `ruff check .` clean,
    **no new entry in `requirements.txt`**.

---

## 11. Out of scope

- **Word / .doc output.** D3, and it would need a new dependency — which the
  stack rules forbid. No partial Word path exists to remove.
- **Choosing the output folder.** Exports keep going to `exports/`.
- **Per-class or per-teacher selection** within a type.
- **Changing the four shapes' underlying data**, beyond §7's three items.
- **Print preview.**

---

## 12. Requirement trace

| Verbatim requirement | Satisfied by |
|---|---|
| "not visually professional enough, in Excel or in PDF" | §2 (PDF, from the samples), §6 (Excel, mirroring it). |
| "produces all four types every time, with no choice" | §4 `export_selected`. |
| "a dedicated Export tab" | §8. |
| "All four output types listed with checkboxes; produce ONLY what is ticked" | §8, §10.1, §10.2. |
| "selects the file format… only the requested format is produced" | §4, §8, §10.1. |
| "Visual output must follow the sample design files" | §2, §3, §5, §6, §7; §10.3–10.9 measure it. |
| D3: PDF and Excel only, no Word | §4 — no Word path exists; CSV kept as a third choice, with the count corrected. |
| D4: samples are the visual specification | §2, and §2.1 lists what they leave undecided. |
| CONTEXT: 630 absolute | §9, §10.10. |
| CONTEXT: no new runtime dependency | §3, §10.12. |

---

## 13. Build order

| # | Layer | RED proves | Commit |
|---|---|---|---|
| 0 | This spec + `docs/manual-tests/FEAT-098.md`; **`build.py` collects reportlab's fonts and `--diagnose` reports them** | a frozen build can register Vera | `build(P12): the packaged app can find its font` |
| 1 | `export_selected` | one type × one format writes one file; nothing ticked is refused; `export_all` unchanged | `feat(P12): export only what was asked for` |
| 2 | PDF styling | orientation per type; Vera; no fill colours; title blocks | `feat(P12): PDFs that follow the samples` |
| 3 | The three content changes | naming, 10→1 order, periods/week; sheet names still ≤31 and unique | `feat(P12): the samples' wording and order` |
| 4 | XLSX styling | frozen header, widths, borders, print setup | `feat(P12): Excel that mirrors the PDF` |
| 5 | The Export tab; remove the AppBar button; tab-count test | the tab exists and exports only what is ticked | `feat(P12): the Export tab` |

Layer 0 is first on purpose. If a frozen build cannot register Vera and
`--collect-data` does not fix it, the font decision changes — and that must be
known before any styling is written against it.

## 14. Verification

```bash
PY=./.venv/Scripts/python.exe
RUFF=ruff

$PY -m pytest -q && $RUFF check .
$PY build.py && ./dist/TimetableManager.exe --diagnose   # must report fonts: OK
$PY -m timetable.app      # then docs/manual-tests/FEAT-098.md by hand
```

Generated PDFs are inspected programmatically — page size, embedded fonts and
colour operators are all readable with `pypdf`, which is already a dependency —
so §10.3–10.5 are automated rather than eyeballed. What still needs a human is
whether the result *looks* like the samples.
