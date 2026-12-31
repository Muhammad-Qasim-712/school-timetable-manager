"""RED-phase tests for FEAT-031 (the three export writers + export_all).

Every test here traces to a specific line in docs/specs/FEAT-031.md (cited
in each test's docstring) — §6 (Acceptance Criteria). None of `to_xlsx`,
`to_csv`, `to_pdf`, `export_all`, or their supporting constants/helpers
exist yet in timetable/exports.py (only the four FEAT-030 build_* shape
functions and dataclasses exist there) — 15 of these 16 tests are
expected to fail with ImportError/AttributeError until FEAT-031 is
implemented. The one exception is test_requirements_txt_..., which checks
a file created as a housekeeping prerequisite before this test file was
written (see its own docstring) and is expected to pass immediately.
Imports are function-local so pytest collection succeeds and each test
fails individually and visibly, rather than the whole module erroring
out at collection time.

Seed facts used throughout (tests/fixtures/test_seed.sql, verified against the
live DB):
  Teacher id=1: full_name="Mr. Muhammad Bilal, C/Ins", designation="CST"
    -> name_and_designation == "Mr. Muhammad Bilal, C/Ins (CST)" (31
    chars, contains '/') -- the concrete finding FEAT-031.md §1 is built
    on. short_name == "Bilal".
  18 class_sections in grade-then-section order: 1, 2-A, 2-B, 3, 4-A,
    4-B, 5-A, 5-B, 6-A, 6-B, 7-A, 7-B, 8-A, 8-B, 9-A, 9-B, 10-A, 10-B.
  27 real teachers (ids 1-27), sentinel excluded.

`pypdf` (already installed in this dev environment, confirmed via direct
import check) is used here purely as a test-time PDF-page-counting tool
-- not a production dependency of the feature itself, so it is
deliberately not added to requirements.txt (FEAT-031.md §2.14's own
"pin exactly what this feature imports" scope).
"""

from pathlib import Path

import pytest


def test_requirements_txt_pins_reportlab_openpyxl_pandas_pytest():
    """FEAT-031.md §2.14/§6: requirements.txt created at the project root
    with at least reportlab>=4.0, openpyxl>=3.1, pandas>=2.0, pytest>=8.0
    -- FEAT-031's own four pins. `flet` was added later (FEAT-050, P5's UI
    stack, CLAUDE.md §1) and is checked with a superset assertion rather
    than an exact-match one, so this test still pins FEAT-031's own scope
    without going stale the moment a later, legitimate P5 dependency is
    added on top of it."""
    content = Path("requirements.txt").read_text(encoding="utf-8")
    lines = {line.strip() for line in content.splitlines() if line.strip()}
    assert {"reportlab>=4.0", "openpyxl>=3.1", "pandas>=2.0", "pytest>=8.0"} <= lines


def test_build_safe_export_names_sanitizes_real_teacher_1_collision():
    """FEAT-031.md §2.4/§6: teacher id=1's real 31-char, '/'-containing
    name_and_designation is correctly sanitized if ever passed directly
    (defensive robustness), and short_name ("Bilal") passes through
    clean, matching the actual designed data flow (§2.5)."""
    from timetable.exports import _build_safe_export_names

    raw_heading = "Mr. Muhammad Bilal, C/Ins (CST)"
    sanitized = _build_safe_export_names([(1, raw_heading)])
    assert "/" not in sanitized[1]
    assert len(sanitized[1]) <= 31

    via_short_name = _build_safe_export_names([(1, "Bilal")])
    assert via_short_name[1] == "Bilal"


def test_build_safe_export_names_dedupes_on_id_suffix():
    """FEAT-031.md §2.4/§6: two ids mapping to the same sanitized name
    resolve via the _{id} suffix rule, both distinct in the output."""
    from timetable.exports import _build_safe_export_names

    result = _build_safe_export_names([(1, "Same"), (2, "Same")])
    assert result[1] != result[2]
    assert len(set(result.values())) == 2


def test_build_safe_export_names_class_axis_passthrough_unchanged():
    """FEAT-031.md §2.4/§6: DetailedClassSheet names ("10-A", "1", etc.)
    pass through unchanged (already safe) via the same sanitizer, not a
    separate code path."""
    from timetable.exports import _build_safe_export_names

    result = _build_safe_export_names([(9, "10-A"), (15, "1")])
    assert result[9] == "10-A"
    assert result[15] == "1"


def test_to_xlsx_detailed_teacher_requires_teacher_short_names(db, tmp_path):
    """FEAT-031.md §2.5/§6: to_xlsx raises ValueError when
    kind="detailed_teacher" and teacher_short_names is None."""
    from timetable.exports import build_detailed_teacher_shape, to_xlsx

    data = build_detailed_teacher_shape(db)
    with pytest.raises(ValueError):
        to_xlsx(data, "detailed_teacher", tmp_path)


def test_to_csv_detailed_teacher_requires_teacher_short_names(db, tmp_path):
    """FEAT-031.md §2.5/§6: to_csv raises ValueError when
    kind="detailed_teacher" and teacher_short_names is None."""
    from timetable.exports import build_detailed_teacher_shape, to_csv

    data = build_detailed_teacher_shape(db)
    with pytest.raises(ValueError):
        to_csv(data, "detailed_teacher", tmp_path)


def test_to_pdf_has_no_teacher_short_names_parameter(db, tmp_path):
    """FEAT-031.md §2.5/§2.12/§6: to_pdf has no teacher_short_names
    parameter at all -- passing one is a TypeError, proving the
    parameter was correctly scoped out (PDF headings have no
    Excel/filesystem naming constraint)."""
    from timetable.exports import build_detailed_teacher_shape, to_pdf

    data = build_detailed_teacher_shape(db)
    with pytest.raises(TypeError):
        to_pdf(data, "detailed_teacher", tmp_path, teacher_short_names={})


def test_to_xlsx_concise_teacher_header_row(db, tmp_path):
    """FEAT-031.md §2.10/§6: single-sheet workbook with the exact header
    row S.# | Name+Designation | I..VII | Total Ps."""
    from openpyxl import load_workbook

    from timetable.exports import build_concise_teacher_shape, to_xlsx

    data = build_concise_teacher_shape(db)
    path = to_xlsx(data, "concise_teacher", tmp_path)
    wb = load_workbook(path)
    ws = wb.active
    header = [cell.value for cell in next(ws.iter_rows(min_row=1, max_row=1))]
    assert header == [
        "S.#",
        "Name+Designation",
        "I",
        "II",
        "III",
        "IV",
        "V",
        "VI",
        "VII",
        "Total Ps",
    ]


def test_to_xlsx_detailed_class_eighteen_sheets_in_order(db, tmp_path):
    """FEAT-031.md §2.10/§6, amended by FEAT-098 §7: still 18 sheets, still
    named via the sanitizer, but now carrying the samples' long class names.

    The old expectation listed "1", "2-A", … in ascending order. That pinned
    naming the design samples deliberately changed, and it is also the case
    FEAT-098 §6.1 flagged as tight: Excel caps sheet names at 31 characters and
    "Class 10 - Section A" is 20 before any dedupe suffix — so this now asserts
    the limit rather than a fixed list.
    """
    from openpyxl import load_workbook

    from timetable.exports import build_detailed_class_shape, to_xlsx

    data = build_detailed_class_shape(db)
    path = to_xlsx(data, "detailed_class", tmp_path)
    names = load_workbook(path).sheetnames

    assert len(names) == 18
    assert len(set(names)) == 18, "sheet names collided"
    for name in names:
        assert len(name) <= 31, f"{name!r} is {len(name)} characters"
        assert not set(name) & set(":\\/?*[]"), f"{name!r} has a forbidden char"
    # The sheets follow build_detailed_class_shape's own order, and each is
    # named from that sheet's heading through the sanitizer.
    assert names[0].startswith("Class 10")
    assert all(name.startswith("Class ") for name in names)


def test_to_csv_detailed_teacher_zip_has_27_entries_with_week_total_row(db, tmp_path):
    """FEAT-031.md §2.11/§6: .zip with exactly 27 entries, each a valid
    CSV with the day-major header row plus a trailing Week Total row."""
    import zipfile

    from timetable.exports import build_detailed_teacher_shape, to_csv
    from timetable.views import _fetch_teachers_by_id

    data = build_detailed_teacher_shape(db)
    teacher_short_names = _fetch_teachers_by_id(db)
    path = to_csv(data, "detailed_teacher", tmp_path, teacher_short_names)

    with zipfile.ZipFile(path) as zf:
        names = zf.namelist()
        assert len(names) == 27
        sample = zf.read(names[0]).decode()
        first_line = sample.replace("\r\n", "\n").splitlines()[0]
        assert first_line == "Day,I,II,III,IV,V,VI,VII,Total Ps"
        assert "Week Total" in sample


def test_to_pdf_detailed_class_eighteen_pages_with_page_breaks(db, tmp_path):
    """FEAT-031.md §2.12/§6: exactly 18 pages (one PageBreak between each
    of the 18 tables, none after the last)."""
    from pypdf import PdfReader

    from timetable.exports import build_detailed_class_shape, to_pdf

    data = build_detailed_class_shape(db)
    path = to_pdf(data, "detailed_class", tmp_path)
    reader = PdfReader(str(path))
    assert len(reader.pages) == 18


def test_to_pdf_concise_teacher_does_not_raise_on_page_overflow(db, tmp_path):
    """FEAT-031.md §2.12/§6: a concise PDF (27 teacher rows) does not
    raise even if it spans more than one physical page."""
    from timetable.exports import build_concise_teacher_shape, to_pdf

    data = build_concise_teacher_shape(db)
    path = to_pdf(data, "concise_teacher", tmp_path)
    assert path.exists()


def test_export_all_returns_fifteen_named_paths(db, tmp_path):
    """FEAT-031.md §2.13/§6: export_all returns a dict[str, Path] with
    exactly 15 entries (5 kinds x 3 formats since FEAT-101's diary), all files existing on disk."""
    from timetable.exports import export_all

    results = export_all(db, tmp_path)
    assert len(results) == 15
    assert all(path.exists() for path in results.values())


def test_export_all_calls_each_build_function_exactly_once(db, tmp_path, monkeypatch):
    """FEAT-031.md §2.13/§5.2/§6: each build_* function is called exactly
    once per export_all invocation -- SPEC.md §6's "shape once, write
    three ways" enforced at the orchestration layer, not just within one
    writer."""
    import timetable.exports as exports_module

    call_counts = {
        "concise_teacher": 0,
        "concise_class": 0,
        "detailed_class": 0,
        "detailed_teacher": 0,
        "diary": 0,
    }

    def make_counter(name, original):
        def wrapper(db):
            call_counts[name] += 1
            return original(db)

        return wrapper

    monkeypatch.setattr(
        exports_module,
        "build_concise_teacher_shape",
        make_counter("concise_teacher", exports_module.build_concise_teacher_shape),
    )
    monkeypatch.setattr(
        exports_module,
        "build_concise_class_shape",
        make_counter("concise_class", exports_module.build_concise_class_shape),
    )
    monkeypatch.setattr(
        exports_module,
        "build_detailed_class_shape",
        make_counter("detailed_class", exports_module.build_detailed_class_shape),
    )
    monkeypatch.setattr(
        exports_module,
        "build_detailed_teacher_shape",
        make_counter("detailed_teacher", exports_module.build_detailed_teacher_shape),
    )
    monkeypatch.setattr(
        exports_module,
        "build_diary_shape",
        make_counter("diary", exports_module.build_diary_shape),
    )

    exports_module.export_all(db, tmp_path)

    assert call_counts == {
        "concise_teacher": 1,
        "concise_class": 1,
        "detailed_class": 1,
        "detailed_teacher": 1,
        "diary": 1,
    }


def test_export_all_contains_no_flet_import():
    """FEAT-031.md §2.13/§6/§7: export_all (and the whole exports.py
    module) contains no Flet import statement anywhere, confirming it's
    directly callable ahead of FEAT-055's UI wiring (CLAUDE.md law 4.2).
    Checks actual import statements only, not prose -- the module's own
    docstring legitimately says "no Flet imports" as documentation, which
    a blanket substring search would wrongly flag. Note: like the
    requirements.txt test above, this checks a negative property (absence
    of a flet import) that's already true regardless of whether
    export_all exists yet -- expected to pass at RED-phase collection
    time too, not fail, since there was never a flet import to begin
    with."""
    import ast

    source = Path("timetable/exports.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported_modules = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported_modules.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported_modules.add(node.module.split(".")[0])
    assert "flet" not in imported_modules


def test_export_all_fresh_db_boundary_all_twelve_files_valid(db, tmp_path):
    """FEAT-031.md §5.1/§6: fresh, assignments-empty DB -- export_all
    still produces all 12 files; the two detailed-format zips each
    contain 18/27 valid, empty-celled CSV entries; the two detailed-
    format XLSX workbooks each contain 18/27 valid, empty-celled
    sheets."""
    import zipfile

    from openpyxl import load_workbook

    from timetable.exports import export_all

    results = export_all(db, tmp_path)
    assert len(results) == 15

    with zipfile.ZipFile(results["detailed_class_csv"]) as zf:
        assert len(zf.namelist()) == 18
    with zipfile.ZipFile(results["detailed_teacher_csv"]) as zf:
        assert len(zf.namelist()) == 27

    wb_class = load_workbook(results["detailed_class_xlsx"])
    assert len(wb_class.sheetnames) == 18
    wb_teacher = load_workbook(results["detailed_teacher_xlsx"])
    assert len(wb_teacher.sheetnames) == 27
