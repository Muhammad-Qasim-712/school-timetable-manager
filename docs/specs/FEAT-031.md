# FEAT-031 — Three Writers (XLSX / PDF / CSV) + Export All

**Phase:** P3 (Exports — writers; the last feature in P3)
**Feature:** FEAT-031 (`to_xlsx`, `to_csv`, `to_pdf`, `export_all`)
**Upstream deps:** FEAT-030 (`build_concise_teacher_shape`, `build_concise_class_shape`, `build_detailed_class_shape`, `build_detailed_teacher_shape`, `timetable/exports.py`, P3) — the four shapes these writers consume, unmodified.
**Downstream gates:** FEAT-055 (P5 — "Export All button": *"Upstream: FEAT-044, FEAT-045, FEAT-031... Export All triggers 12 files"*, FEATURES_BACKLOG.md). This spec delivers the callable `export_all` function; wiring it to a Flet click handler is FEAT-055's job, not this spec's.

This spec covers only what is specific to FEAT-031's three writers and `export_all`. Shared conventions — canonical ids, no magic values, single source of truth — are established once in CLAUDE.md §4/§5 and cited by section below, not restated. Where FEAT-030.md already resolved a design question (row order, dataclass shapes), it is cited, not re-derived.

---

## 1. Goal

FEATURES_BACKLOG.md's FEAT-031 entry is four lines: *"`to_xlsx`, `to_pdf`, `to_csv` consuming the shapes; formats 3&4 multi-sheet (XLSX) / per-page (PDF) / zip-of-CSVs; one 'Export All' producing 4×3 files... 12 files generated to `exports/`... reportlab bundles into build (verified)."* SPEC.md §6 fills in most of the concrete behavior (quoted in full where relevant below) — but leaves real gaps this spec resolves, the same way FEAT-030.md resolved its own backlog's thin scope line.

**The concrete finding this spec is built on, not a hypothetical.** Teacher id=1's real `name_and_designation` (`data/seed_data.sql`, the exact FEAT-030-shipped field) is `"Mr. Muhammad Bilal, C/Ins (CST)"` — **exactly 31 characters**, Excel's hard worksheet-name limit, **and contains `/`**, one of the characters Excel forbids in a sheet name (`: \ / ? * [ ]`). Using `DetailedTeacherSheet.heading` directly as an XLSX sheet name or a CSV zip-entry filename corrupts or crashes on the very first real teacher — not an edge case, the literal first row of any real export. SPEC.md's own filename example (`Bilal.csv`) already implicitly assumes a short identifier, not the full heading — and `teachers.short_name` (already fetchable via `_fetch_teachers_by_id`, which `timetable/exports.py` already imports from `timetable.views`) is exactly that identifier. This does not require touching FEAT-030's shipped, tested dataclasses — FEAT-030.md §7 already hands "file naming" to this spec explicitly: *"page breaks, sheet-per-class/teacher, zip-of-CSVs, and file naming are FEAT-031's own layout decisions."*

---

## 2. Functional Requirements

### 2.1 SPEC.md §6, quoted in full (the authoritative source these writers implement)

```
Build one data-shaping function per format that returns structured rows, then three thin writers (to_xlsx, to_csv, to_pdf) consume that shape. Never regenerate data per file type — shape once, write three ways.

- XLSX (openpyxl): formats 1 & 2 → single sheet; formats 3 & 4 → one sheet per class / per teacher.
- PDF: all four supported fully. Formats 1 & 2 = one table, landscape, fits a page. Formats 3 & 4 = one table per page with a page break between each class / teacher (heading = class or teacher name).
- CSV (stdlib csv): formats 1 & 2 → one flat .csv each. Formats 3 & 4 → export each as a .zip of individual CSVs (one file per class / per teacher, named e.g. Bilal.csv, 10A.csv).

PDF library: reportlab, Table/TableStyle + SimpleDocTemplate.

Output naming: exports/concise_teacherwise.{pdf,csv,xlsx}, concise_classwise.*, detailed_by_class.pdf / detailed_by_class_csv.zip / .xlsx, detailed_by_teacher.*. "Export All" writes all 4×3 in one click.
```

### 2.2 Writer dispatch — explicit `kind`, not `isinstance`

**The question.** `to_xlsx`/`to_csv`/`to_pdf` are three functions total (SPEC.md's own wording: "three thin writers... consume that shape" — singular per writer, not twelve functions), so each must internally handle whichever of the four shapes it receives. Dispatch could infer the shape from `type(data[0])`, or take an explicit discriminator.

**Resolved: an explicit `kind` parameter, not `isinstance`.** `isinstance(data[0], ...)` makes format identity an *inferred* property of the first list element, silently depends on the list being non-empty (an invariant that lives nowhere near the dispatch code — a reader has to go verify FEAT-020/030's own row-count guarantees to know it's safe), and is exactly the kind of implicit coupling this codebase's spec style states rather than leaves silent (FEAT-030.md's own habit of resolving design questions explicitly, e.g. §2.11's heading-format resolution, rather than letting behavior fall out of incidental structure).

```python
ExportKind = Literal["concise_teacher", "concise_class", "detailed_class", "detailed_teacher"]
```

Every writer's first two parameters are `(data, kind: ExportKind)`; the function body branches on `kind` explicitly (`if kind == "concise_teacher": ...`), never on `type(data[0])`.

### 2.3 Output directory — required parameter, not defaulted

**Resolved: `output_dir: Path` is a required parameter on every writer and on `export_all`, with no default value.** CLAUDE.md §6 already flags exports as the one place real file I/O happens and tests should exercise it for real (*"Mock only true externals (filesystem for exports if needed)"*) — meaning tests need to redirect writes to `tmp_path`, never the real, gitignored `exports/` directory. A defaulted `output_dir="exports/"` would make writing into that real directory the path of least resistance for any test that forgets to override it — a silent failure mode (files land in a gitignored, easy-to-miss directory) rather than a loud one. A single named production constant carries "the default" instead:

```python
EXPORTS_DIR = Path("exports")  # production callers (eventually FEAT-055) pass this explicitly
```

This matches a stricter bar than FEAT-030's own functions (which already require `db` with no default) — filesystem writes are irreversible in a way `db` reads are not, so the same "no silent default" discipline applies at least as strongly here.

### 2.4 The sheet-name / filename safety mechanism

```python
_FORBIDDEN_EXPORT_CHARS = frozenset(":\\/?*[]")


def _build_safe_export_names(items: list[tuple[int, str]]) -> dict[int, str]:
    """FEAT-031.md §2.4: sanitize + dedupe short identifiers used for XLSX
    sheet names and CSV zip-entry filenames. Excel forbids `: \\ / ? * [ ]`
    in sheet names and caps them at 31 characters — teacher id=1's real
    name_and_designation is exactly 31 chars and contains '/', so this is
    not a hypothetical (§1). `teachers.short_name` has no UNIQUE
    constraint in the schema, so post-sanitization collisions are handled
    defensively even though today's real seed has none."""
    result: dict[int, str] = {}
    seen: dict[str, int] = {}
    for item_id, raw_name in items:
        cleaned = "".join(c for c in raw_name if c not in _FORBIDDEN_EXPORT_CHARS)
        cleaned = cleaned[:31] or f"item_{item_id}"
        if cleaned in seen and seen[cleaned] != item_id:
            cleaned = f"{cleaned}_{item_id}"[:31]
        seen[cleaned] = item_id
        result[item_id] = cleaned
    return result
```

**Class axis:** input is `[(sheet.class_section_id, sheet.heading) for sheet in detailed_class_sheets]` — `class_sections.name` values (`"10-A"`, `"6-B"`, `"1"`, ...) are already short and forbidden-char-free today, but sanitized anyway (defensive, matching FEAT-030.md's own "confirmed safe today is not guaranteed safe forever" posture for similar edge cases). SPEC.md's own filename example (`10A.csv`, no hyphen) is informal — **resolved: use `class_sections.name` verbatim, hyphen included** (`10-A.csv`), since it's already filesystem/Excel-safe and matches the canonical name used everywhere else in the app (FEAT-020.md §2.4), rather than inventing a second, hyphen-stripped naming convention nowhere else uses.

**Teacher axis:** `DetailedTeacherSheet` does not carry `short_name` (only `teacher_id` and the full `heading`), and FEAT-030's dataclass is shipped and tested — not modified here. Input is `list(_fetch_teachers_by_id(db).items())` (the existing FEAT-020 helper, already returns `dict[teacher_id, short_name]`, reused verbatim, batched once — not re-queried per teacher).

### 2.5 Where the teacher short-name lookup comes from — `export_all` fetches it once, writers receive it as data

**The problem.** `to_xlsx`/`to_csv` only receive the already-built `data` (a `list[DetailedTeacherSheet]`) — not a live `db` connection (SPEC.md's own "shape once, write three ways" implies writers consume finished shapes, not go back to the database). But §2.4's sanitization needs `teachers.short_name`, which isn't on `DetailedTeacherSheet` at all.

**Resolved: writers take an additional, keyword-only `teacher_short_names: Optional[dict[int, str]] = None` parameter**, required (raises `ValueError` if `None`) only when `kind == "detailed_teacher"` for `to_xlsx`/`to_csv` specifically. `export_all` — which does hold `db` — fetches `_fetch_teachers_by_id(db)` once and threads it through to every writer call, so within one `export_all` run the lookup happens exactly once, not per writer. A caller invoking `to_xlsx`/`to_csv` directly (outside `export_all`) for `kind="detailed_teacher"` must supply this dict itself — this is a plain lookup dict, not a database handle, so it doesn't reopen "shape once" (the *data* is still built exactly once by the `build_*` functions; this is a separate, small formatting fact, not schedule content). **`to_pdf` never needs this parameter at all** — a PDF page heading has no Excel/filesystem naming constraint and can render the full `heading` text directly (reportlab's `Paragraph` flowable has no length/character restriction relevant here); the sanitization problem is specific to XLSX sheet names and CSV zip-entry filenames, not PDF.

### 2.6 File-naming stems

```python
_FILENAME_STEMS: dict[ExportKind, str] = {
    "concise_teacher": "concise_teacherwise",
    "concise_class": "concise_classwise",
    "detailed_class": "detailed_by_class",
    "detailed_teacher": "detailed_by_teacher",
}
```
`to_xlsx` → `{stem}.xlsx`; `to_pdf` → `{stem}.pdf`; `to_csv` → `{stem}.csv` for concise kinds, `{stem}_csv.zip` for detailed kinds — reproducing SPEC.md §2.1's naming list exactly, including its literal `detailed_by_class_csv.zip` (not `detailed_by_class.csv.zip`).

### 2.7 Period/day display labels — named constants, not inlined

SPEC.md §6's own column headers use Roman numerals (`I..VII`) and day abbreviations, neither of which exists on `ConciseTeacherRow`/`ConciseClassRow`/`DetailedClassSheet`/`DetailedTeacherSheet` (all integer-keyed). Per CLAUDE.md's no-magic-values law, defined once:

```python
PERIOD_LABELS: dict[int, str] = {1: "I", 2: "II", 3: "III", 4: "IV", 5: "V", 6: "VI", 7: "VII"}
DAY_LABELS: dict[int, str] = {1: "Mon", 2: "Tue", 3: "Wed", 4: "Thu", 5: "Fri"}
```

### 2.8 Tabular shaping — `pandas` DataFrames as the shared intermediate

SPEC.md's own Pinned-stack-versions line pairs `pandas + openpyxl (XLSX)` explicitly — this spec uses `pandas` for exactly that role (not substituted with raw `openpyxl` calls), since the project's own stack decision already made this choice; `reportlab` (not `pandas`) handles PDF, since `pandas` has no PDF writer.

```python
def _concise_dataframe(data, kind: ExportKind) -> pd.DataFrame:
    if kind == "concise_teacher":
        columns = ["S.#", "Name+Designation"] + [PERIOD_LABELS[p] for p in PERIODS] + ["Total Ps"]
        rows = [
            [r.seq, r.name_and_designation] + [r.cells[p] for p in PERIODS] + [r.weekly_total]
            for r in data
        ]
    else:  # concise_class
        columns = ["S.#", "Class"] + [PERIOD_LABELS[p] for p in PERIODS]
        rows = [[r.seq, r.name] + [r.cells[p] for p in PERIODS] for r in data]
    return pd.DataFrame(rows, columns=columns)


def _detailed_class_dataframe(sheet: DetailedClassSheet) -> pd.DataFrame:
    """Period-major, per DetailedClassSheet.grid's own orientation
    (FEAT-030.md §2.1) — rows = periods, columns = days."""
    columns = ["Period"] + [DAY_LABELS[d] for d in DAYS]
    rows = [[PERIOD_LABELS[p]] + [sheet.grid[p][d] for d in DAYS] for p in PERIODS]
    return pd.DataFrame(rows, columns=columns)


def _detailed_teacher_dataframe(sheet: DetailedTeacherSheet) -> pd.DataFrame:
    """Day-major, per DetailedTeacherSheet.grid's own orientation
    (FEAT-030.md §2.1) — rows = days, columns = periods, trailing Total Ps
    per day; a final "Week Total" row carries weekly_total, satisfying
    SPEC.md §6's "trailing Total Ps column + per-day totals" as both the
    per-day column AND an overall row (SPEC.md's own phrasing is
    ambiguous between the two; this spec resolves to including both,
    since neither reading contradicts the other and MY_REQUIREMENTS.md's
    format 4 description doesn't rule either out)."""
    columns = ["Day"] + [PERIOD_LABELS[p] for p in PERIODS] + ["Total Ps"]
    rows = [
        [DAY_LABELS[d]] + [sheet.grid[d][p] for p in PERIODS] + [sheet.daily_totals[d]]
        for d in DAYS
    ]
    rows.append(["Week Total"] + [""] * len(PERIODS) + [sheet.weekly_total])
    return pd.DataFrame(rows, columns=columns)
```

### 2.9 Shared detailed-shape helpers — avoiding duplication between `to_xlsx` and `to_csv`

Both writers need the same three small facts about a detailed sheet
(which id it's keyed by, which dataframe-builder applies, which safe
name to use) — resolved once here rather than duplicated per writer
(CLAUDE.md law 4.1), and as named functions rather than inline
`lambda`s assigned to a variable (which `ruff`'s `E731` flags — avoided
here rather than suppressed with a `noqa`, keeping "`ruff check` is
law" literal, not worked around):

```python
def _detailed_sheet_id(sheet, kind: ExportKind) -> int:
    return sheet.class_section_id if kind == "detailed_class" else sheet.teacher_id


def _detailed_dataframe(sheet, kind: ExportKind) -> pd.DataFrame:
    if kind == "detailed_class":
        return _detailed_class_dataframe(sheet)
    return _detailed_teacher_dataframe(sheet)


def _detailed_safe_names(
    data, kind: ExportKind, teacher_short_names: Optional[dict[int, str]]
) -> dict[int, str]:
    if kind == "detailed_class":
        return _build_safe_export_names([(s.class_section_id, s.heading) for s in data])
    return _build_safe_export_names(list(teacher_short_names.items()))
```

### 2.10 `to_xlsx`

```python
def to_xlsx(
    data,
    kind: ExportKind,
    output_dir: Path,
    teacher_short_names: Optional[dict[int, str]] = None,
) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / f"{_FILENAME_STEMS[kind]}.xlsx"

    if kind in ("concise_teacher", "concise_class"):
        df = _concise_dataframe(data, kind)
        df.to_excel(path, index=False, engine="openpyxl")
        return path

    if kind == "detailed_teacher" and teacher_short_names is None:
        raise ValueError("teacher_short_names is required for kind='detailed_teacher'")

    safe_names = _detailed_safe_names(data, kind, teacher_short_names)
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        for sheet in data:
            sheet_name = safe_names[_detailed_sheet_id(sheet, kind)]
            _detailed_dataframe(sheet, kind).to_excel(writer, sheet_name=sheet_name, index=False)
    return path
```

Sheets are written in the exact order `data` already arrives in — `build_detailed_class_shape`/`build_detailed_teacher_shape`'s own grade-then-section / id-ascending order (FEAT-020.md §2.4/§2.6, FEAT-030.md §2.8/§2.9) — no re-sort anywhere in this function.

### 2.11 `to_csv`

```python
def to_csv(
    data,
    kind: ExportKind,
    output_dir: Path,
    teacher_short_names: Optional[dict[int, str]] = None,
) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)

    if kind in ("concise_teacher", "concise_class"):
        path = output_dir / f"{_FILENAME_STEMS[kind]}.csv"
        _concise_dataframe(data, kind).to_csv(path, index=False)
        return path

    if kind == "detailed_teacher" and teacher_short_names is None:
        raise ValueError("teacher_short_names is required for kind='detailed_teacher'")

    path = output_dir / f"{_FILENAME_STEMS[kind]}_csv.zip"
    safe_names = _detailed_safe_names(data, kind, teacher_short_names)
    with zipfile.ZipFile(path, "w") as zf:
        for sheet in data:
            csv_text = _detailed_dataframe(sheet, kind).to_csv(index=False)
            zf.writestr(f"{safe_names[_detailed_sheet_id(sheet, kind)]}.csv", csv_text)
    return path
```

Even on a fresh, assignments-empty DB, `data` still has 18/27 entries (FEAT-030.md §5.1) — the zip always contains 18 or 27 valid, empty-but-present CSV entries, never an empty or malformed zip (§3, §6).

### 2.12 `to_pdf`

```python
def to_pdf(data, kind: ExportKind, output_dir: Path) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / f"{_FILENAME_STEMS[kind]}.pdf"
    doc = SimpleDocTemplate(str(path), pagesize=landscape(A4))

    if kind in ("concise_teacher", "concise_class"):
        df = _concise_dataframe(data, kind)
        table = Table([list(df.columns)] + df.values.tolist(), repeatRows=1)
        table.setStyle(_PDF_TABLE_STYLE)
        doc.build([table])
        return path

    story = []
    for i, sheet in enumerate(data):
        df = _detailed_class_dataframe(sheet) if kind == "detailed_class" else _detailed_teacher_dataframe(sheet)
        story.append(Paragraph(sheet.heading, _PDF_HEADING_STYLE))
        table = Table([list(df.columns)] + df.values.tolist(), repeatRows=1)
        table.setStyle(_PDF_TABLE_STYLE)
        story.append(table)
        if i < len(data) - 1:
            story.append(PageBreak())
    doc.build(story)
    return path
```

`to_pdf` takes no `teacher_short_names` — PDF headings use `sheet.heading` directly (§2.5). Pages iterate `data` in its own already-correct order, one explicit `PageBreak()` between entries, none after the last (no trailing blank page). **27-row concise tables may not fit one landscape page** ("fits a page" is SPEC.md's stated *goal*, matching the small print of the real paper timetable — not a guarantee this spec enforces at the code level): `reportlab`'s own `Table`/`SimpleDocTemplate` automatically paginates a table too tall for one page across continuation pages — accepted here as graceful degradation, not a crash, and not silently assumed to always fit without stating so.

### 2.13 `export_all`

```python
def export_all(db: sqlite3.Connection, output_dir: Path) -> dict[str, Path]:
    """FEAT-031.md §2.13: calls each build_* function exactly once (SPEC.md
    §6's own "shape once, write three ways" — enforced at the
    orchestration layer, not just within one writer), then all three
    writers per shape. Returns a dict keyed by canonical export name, not
    a flat list, so callers (eventually FEAT-055's UI) never need to know
    positional order."""
    shapes: dict[ExportKind, list] = {
        "concise_teacher": build_concise_teacher_shape(db),
        "concise_class": build_concise_class_shape(db),
        "detailed_class": build_detailed_class_shape(db),
        "detailed_teacher": build_detailed_teacher_shape(db),
    }
    teacher_short_names = _fetch_teachers_by_id(db)

    results: dict[str, Path] = {}
    for kind, data in shapes.items():
        results[f"{kind}_xlsx"] = to_xlsx(data, kind, output_dir, teacher_short_names)
        results[f"{kind}_csv"] = to_csv(data, kind, output_dir, teacher_short_names)
        results[f"{kind}_pdf"] = to_pdf(data, kind, output_dir)
    return results
```

Exactly 12 entries (4 `ExportKind`s × 3 filetypes) — matching both FEATURES_BACKLOG.md's "12 files generated to `exports/`" and SPEC.md §6's own naming list, which enumerates exactly 12 top-level names (the CSV zip for detailed formats counts as **one** file toward the 12, not one per zip entry — SPEC.md names the zip itself as a single sibling of the `.pdf`/`.xlsx` outputs, and "12" would be data-dependent (18 or 27) under the alternative reading, contradicting it being a fixed functional goal). `export_all` is Flet-free and directly callable (CLAUDE.md law 4.2) — the UI button that invokes it is FEAT-055's job (§7).

### 2.14 `requirements.txt` — created here, narrowly scoped

**No `requirements.txt` or `pyproject.toml` exists anywhere in this repo today** (confirmed) — FEAT-030 imports only stdlib + intra-project modules, so nothing has needed one until now. FEAT-031 is the first feature importing third-party packages, and its own backlog goal ("reportlab bundles into build (verified)") presupposes a pinned manifest to verify against; CLAUDE.md §2/§3 mandates one project-wide. **Resolved: create it now, pinned to exactly what this feature imports** — `reportlab`, `openpyxl`, `pandas` (all confirmed already installed: 4.4.4 / 3.1.5 / 2.2.2 respectively, satisfying SPEC.md's own floors with room to spare), plus `pytest` (already relied on for every test this entire project, never pinned anywhere):

```
reportlab>=4.0
openpyxl>=3.1
pandas>=2.0
pytest>=8.0
```

`flet`/`ortools` are deliberately **not** added — neither is imported anywhere in the codebase yet (P5/P6 concerns); pinning unused dependencies would violate CLAUDE.md's "don't design for hypothetical future requirements."

---

## 3. Edge Cases & Domain Rules

- **The teacher id=1 sheet-name collision is not hypothetical — it's the first row of every real export.** §2.4's sanitization must be exercised against this exact real value, not only a synthetic one (§6).
- **`short_name` has no `UNIQUE` constraint** (`timetable/db.py`'s schema) — `_build_safe_export_names` must not assume distinctness; the `_{id}` suffix collision rule applies even though today's real seed has no actual duplicate.
- **Empty-of-assignments DB.** All four shapes still return full structure (18/27 rows, every cell `""` — FEAT-030.md §5.1) — none of the three writers may raise on this input; the zip writer specifically must still produce a valid zip with 18 or 27 present-but-empty CSV entries, never an empty or malformed zip.
- **PDF page/table order matches FEAT-020/030's established row order exactly** (grade-then-section for class, id-ascending for teacher) — no re-sort anywhere in `to_pdf`/`to_xlsx`.
- **A concise table (27 teacher rows) may not fit one landscape PDF page** — `reportlab`'s own automatic pagination handles this; not a crash, not silently assumed to always fit (§2.12).
- **`to_pdf` never needs `teacher_short_names`** — PDF headings have no Excel/filesystem naming constraint; only `to_xlsx`/`to_csv` need the sanitized short identifier, and only for `kind="detailed_teacher"`.
- **`output_dir` must be created if it doesn't yet exist** (`exports/` doesn't currently exist anywhere in the repo, confirmed) — every writer calls `output_dir.mkdir(parents=True, exist_ok=True)` before writing, rather than assuming the directory is already present.

---

## 4. User Scenarios

### 4.1 The sheet-name collision, worked through concretely

```python
teacher_short_names = {1: "Bilal", 2: "Maryam", ...}  # from _fetch_teachers_by_id(db)
detailed_teacher_data = build_detailed_teacher_shape(db)
# detailed_teacher_data[0].heading == "Mr. Muhammad Bilal, C/Ins (CST)"  (31 chars, contains '/')

path = to_xlsx(detailed_teacher_data, "detailed_teacher", tmp_path, teacher_short_names)
# The workbook's first sheet is named "Bilal" (from short_name), NOT the
# raw 31-char, '/'-containing heading — openpyxl would otherwise raise
# on the forbidden character.
```

### 4.2 `export_all` on a real, fully-populated timetable

```python
results = export_all(golden_timetable_db, tmp_path)
assert len(results) == 12
assert results["concise_teacher_xlsx"].exists()
assert results["detailed_teacher_csv"].suffix == ".zip"
```

Note the two naming schemes are deliberately distinct namespaces (§2.13):
`results`' dict keys use the `ExportKind` string (`"detailed_teacher"`),
while the file *on disk* uses `_FILENAME_STEMS`' value instead
(`detailed_by_teacher_csv.zip`, §2.6) — a dict key is an internal
identifier for callers like FEAT-055, not a promise about the filename.

### 4.3 Fresh, empty-of-assignments DB

```python
results = export_all(fresh_db, tmp_path)
# Still 12 files. concise_teacherwise.csv has 27 rows, all cells "".
# detailed_by_class_csv.zip has 18 entries, each a valid, empty-celled CSV.
```

---

## 5. Boundary Rules

### 5.1 Fresh DB — all three writers, including the zip writer

Mirrors FEAT-030.md §5.1 one layer up: every writer must succeed on the 18/27-row, all-`""` shapes a fresh DB produces, producing real, valid, openable files (not just "doesn't raise" — the zip must contain exactly 18 or 27 real CSV entries, the XLSX must contain exactly 18 or 27 real sheets).

### 5.2 `export_all` calls `build_*` exactly once per shape, not once per writer

Stated as its own boundary fact, not assumed: within one `export_all(db, output_dir)` call, each of the four `build_*` functions executes exactly once (§2.13's `shapes` dict is built once, then read three times by the writer loop) — the literal enforcement of SPEC.md §6's "shape once, write three ways" at the orchestration layer, verifiable by call-count instrumentation (§6).

---

## 6. Acceptance Criteria

**`requirements.txt`:**
- [ ] File created at the project root with exactly `reportlab>=4.0`, `openpyxl>=3.1`, `pandas>=2.0`, `pytest>=8.0`.
- [ ] Each package is importable in the dev environment at or above its stated floor (already verified: 4.4.4 / 3.1.5 / 2.2.2 respectively).

**Sheet-name/filename sanitization (§2.4):**
- [ ] Teacher id=1's real 31-character, `/`-containing `name_and_designation` produces the sheet name `"Bilal"` (from `short_name`), not a truncated/corrupted version of the heading.
- [ ] A synthetic collision (two ids mapping to the same sanitized name) resolves via the `_{id}` suffix rule, both names distinct in the output.
- [ ] `DetailedClassSheet` names (`"10-A"`, `"1"`, etc.) pass through unchanged (already safe) but through the same sanitizer, not a separate code path.

**Writer dispatch and signatures (§2.2, §2.5):**
- [ ] `to_xlsx`/`to_csv` raise `ValueError` when `kind="detailed_teacher"` and `teacher_short_names` is `None`.
- [ ] `to_pdf` has no `teacher_short_names` parameter at all — a call site attempting to pass one is a `TypeError`, proving the parameter was correctly scoped out.

**Per-format file production (§2.10–2.12):**
- [ ] `to_xlsx(concise_teacher_data, "concise_teacher", ...)` produces a single-sheet workbook with the exact header row `S.# | Name+Designation | I | II | III | IV | V | VI | VII | Total Ps`.
- [ ] `to_xlsx(detailed_class_data, "detailed_class", ...)` produces exactly 18 sheets, in `build_detailed_class_shape`'s own order, each named via §2.4.
- [ ] `to_csv(detailed_teacher_data, "detailed_teacher", ...)` produces a `.zip` with exactly 27 entries, each a valid CSV with the day-major header row `Day | I | ... | VII | Total Ps` plus a trailing `Week Total` row.
- [ ] `to_pdf(detailed_class_data, "detailed_class", ...)` produces exactly 18 pages (one `PageBreak` between each of the 18 tables, none after the last), each headed by the section's own `heading`.
- [ ] A concise PDF (27 teacher rows) does not raise even if it spans more than one physical page.

**`export_all` (§2.13, §5.2):**
- [ ] Returns a `dict[str, Path]` with exactly 12 entries, all files existing on disk.
- [ ] Each `build_*` function is called exactly once per `export_all` invocation (call-count assertion, not inferred from output alone).
- [ ] `export_all` contains no Flet import anywhere (grep-verifiable), confirming it's directly callable ahead of FEAT-055's UI wiring.

**Boundary:**
- [ ] Fresh, assignments-empty DB: `export_all` still produces all 12 files; the two detailed-format zips each contain 18/27 valid, empty-celled CSV entries; the two detailed-format XLSX workbooks each contain 18/27 valid, empty-celled sheets.

Test naming per CLAUDE.md §5/§6 convention: `test_requirements_txt_pins_reportlab_openpyxl_pandas_pytest`, `test_build_safe_export_names_sanitizes_real_teacher_1_collision`, `test_build_safe_export_names_dedupes_on_id_suffix`, `test_build_safe_export_names_class_axis_passthrough_unchanged`, `test_to_xlsx_detailed_teacher_requires_teacher_short_names`, `test_to_csv_detailed_teacher_requires_teacher_short_names`, `test_to_pdf_has_no_teacher_short_names_parameter`, `test_to_xlsx_concise_teacher_header_row`, `test_to_xlsx_detailed_class_eighteen_sheets_in_order`, `test_to_csv_detailed_teacher_zip_has_27_entries_with_week_total_row`, `test_to_pdf_detailed_class_eighteen_pages_with_page_breaks`, `test_to_pdf_concise_teacher_does_not_raise_on_page_overflow`, `test_export_all_returns_twelve_named_paths`, `test_export_all_calls_each_build_function_exactly_once`, `test_export_all_contains_no_flet_import`, `test_export_all_fresh_db_boundary_all_twelve_files_valid`.

---

## 7. Out-of-Scope

- **The actual "Export All" UI button and its click handler.** FEAT-055 (P5) wires `export_all` to Flet; this spec delivers only the pure, Flet-free function (§2.13, CLAUDE.md law 4.2).
- **`generate_teacher_view`/`generate_class_view`/the four `build_*` shape functions themselves.** FEAT-020/FEAT-030, already shipped and tested; this spec only consumes their output, never re-derives it.
- **Email/WhatsApp sending.** MY_REQUIREMENTS.md/SPEC.md §6 both explicitly defer this ("Optional later: `smtplib`... for one-click email") — this spec produces files for manual attachment only, per the same deferral.
- **`flet pack` bundling verification for `reportlab`/`openpyxl`/`pandas`.** FEATURES_BACKLOG's own functional goal ("reportlab bundles into build (verified)") refers to the eventual P7 packaging step (FEAT-070); this spec pins the dependency and confirms it's importable in the dev environment (§6), but the actual one-file `.exe` bundling check is P7's job, not this spec's.
- **Any P4 mutation, P1 validation, or P5 UI concern beyond the one function handed to FEAT-055.**

---

## 8. Open Questions

1. **The "trailing `Total Ps` column + per-day totals" phrasing in SPEC.md §6 for format 4 is genuinely ambiguous** between "one trailing column showing each day's total" and "one final summary row for the week's total" — this spec resolves to including **both** (§2.8's `_detailed_teacher_dataframe`, a per-day `Total Ps` column plus a final `Week Total` row), since neither reading contradicts the other and no source document rules either out. A future maintainer with access to the actual paper sheet FEAT-020.md/SPEC.md reference could confirm or simplify this.
2. **Whether `pandas` is strictly necessary** versus writing XLSX/CSV directly via `openpyxl`/stdlib `csv` alone (skipping `pandas` entirely) is not re-litigated here — the project's own Pinned-stack-versions line (SPEC.md) already commits to `pandas + openpyxl` for XLSX specifically, and this spec honors that existing decision rather than reopening it; if `pandas`'s overhead ever becomes a real concern (unlikely at this data scale — 630 rows total), that would be a separate, later decision.
3. **Reportlab table styling (font size, column widths, exact colors) is left as an implementation detail**, not pinned in this spec beyond "grid lines, a header row, small enough font to fit reasonably" — matching FEAT-016.md's own "reference implementation shape, not gospel" precedent for the more purely-mechanical/visual parts of a construction, as opposed to the structural/data-correctness decisions this spec resolves precisely.

---

## Cross-References to Authoritative Docs

- **CLAUDE.md law 4.1:** single source of truth — the reason `export_all` calls each `build_*` exactly once (§2.13, §5.2), and the reason `teacher_short_names` is fetched once and threaded through rather than re-queried per writer (§2.5); also the reason `to_xlsx`/`to_csv` share `_detailed_sheet_id`/`_detailed_dataframe`/`_detailed_safe_names` (§2.9) instead of duplicating them.
- **CLAUDE.md law 4.2:** pure core, thin UI — `export_all`'s Flet-free contract (§2.13, §7).
- **CLAUDE.md §5:** no magic numbers/values, define once — `PERIOD_LABELS`/`DAY_LABELS`/`EXPORTS_DIR`/`_FILENAME_STEMS` (§2.3, §2.6, §2.7).
- **CLAUDE.md §6:** "Mock only true externals (filesystem for exports if needed)" — the direct source of §2.3's required (non-defaulted) `output_dir` resolution.
- **FEAT-020.md §2.4, §2.6:** the class/teacher row order this spec's writers reuse verbatim, never re-sort (§2.10, §2.12, §3).
- **FEAT-030.md §2.1:** the four dataclasses' exact shapes and grid orientations (period-major vs day-major) this spec's `_concise_dataframe`/`_detailed_class_dataframe`/`_detailed_teacher_dataframe` build directly on.
- **FEAT-030.md §5.1:** the fresh-DB 18/27-row, all-`""` guarantee this spec's own boundary rules (§5.1) build on.
- **FEAT-030.md §7:** the explicit "file naming... are FEAT-031's own layout decisions" hand-off this entire spec exercises.
- **SPEC.md §6:** the four formats' file-type rules, output naming, and library choices, quoted in full (§2.1) and elaborated throughout.
- **SPEC.md's Pinned-stack-versions section:** the exact version floors §2.14's `requirements.txt` pins to, and the `pandas + openpyxl` pairing §2.8/Open Question 2 honors.
- **MY_REQUIREMENTS.md §C.2:** "I need all four formats to be downloadable in PDF and CSV as well (in addition to Excel)" — the direct requirement this entire spec satisfies.
- **FEATURES_BACKLOG.md FEAT-031 entry:** the authoritative scope line this spec elaborates; FEAT-055's entry, confirming FEAT-031 as its own upstream dependency for the eventual UI button.
- **`data/seed_data.sql`:** teacher id=1's real, 31-character, `/`-containing `full_name`/`designation` — the concrete finding grounding §1/§2.4.
- **`timetable/db.py`:** `teachers.short_name`'s exact schema (`NOT NULL`, no `UNIQUE`) — the direct source of §2.4's collision-handling requirement.

---

**End of FEAT-031 Spec**
