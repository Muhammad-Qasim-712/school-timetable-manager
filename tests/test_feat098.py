"""RED-phase tests for FEAT-098 — the Export tab with selective output.

Layer 0 first, and it is not ceremony. The build's own manifest mentions
`reportlab` 194 times and `Vera*.ttf` **zero** times: PyInstaller collects
reportlab's Python modules and not its data files. Registering Vera would work
perfectly in development and raise on the school's machine the first time
anyone pressed Export — the exact failure `build.py` exists to prevent, and
exactly what happened with OR-Tools before `--collect-all=ortools`.
"""

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------------------
# 0. The packaged app can find its font
# ---------------------------------------------------------------------------


def test_the_build_collects_reportlabs_data_files():
    source = (ROOT / "build.py").read_text(encoding="utf-8")

    assert "--collect-data=reportlab" in source, (
        "reportlab's fonts are data files, and PyInstaller collects only its "
        "modules; without this the packaged app cannot register Vera"
    )


def test_diagnose_reports_the_font():
    """A build that cannot find its font must say so at diagnosis time, not at
    export time on the user's machine."""
    from timetable.app import diagnose

    assert "fonts: OK (Vera registered)" in diagnose()


def test_the_font_is_registered_from_reportlabs_own_copy():
    """DejaVu Sans — what the samples embed — is a direct descendant of
    Bitstream Vera Sans, which reportlab already ships. No new package and no
    new binary in the repository."""
    from timetable.exports import EXPORT_FONT, EXPORT_FONT_BOLD, ensure_fonts

    ensure_fonts()
    from reportlab.pdfbase import pdfmetrics

    assert pdfmetrics.getFont(EXPORT_FONT) is not None
    assert pdfmetrics.getFont(EXPORT_FONT_BOLD) is not None


def test_registering_fonts_twice_is_harmless():
    from timetable.exports import ensure_fonts

    ensure_fonts()
    ensure_fonts()


# ---------------------------------------------------------------------------
# 1. Produce only what was asked for
# ---------------------------------------------------------------------------


@pytest.fixture
def exported(golden_timetable_db, tmp_path):
    return golden_timetable_db, tmp_path


def test_one_type_one_format_writes_one_file(exported):
    from timetable.exports import export_selected

    db, out = exported

    written = export_selected(db, out, ["concise_teacher"], ["pdf"])

    assert len(written) == 1
    assert sorted(p.name for p in out.iterdir()) == ["concise_teacherwise.pdf"]


def test_two_types_one_format_writes_two_files(exported):
    from timetable.exports import export_selected

    db, out = exported

    export_selected(db, out, ["concise_teacher", "concise_class"], ["xlsx"])

    assert sorted(p.name for p in out.iterdir()) == [
        "concise_classwise.xlsx",
        "concise_teacherwise.xlsx",
    ]


def test_one_type_two_formats_writes_two_files(exported):
    from timetable.exports import export_selected

    db, out = exported

    export_selected(db, out, ["concise_class"], ["pdf", "csv"])

    assert sorted(p.suffix for p in out.iterdir()) == [".csv", ".pdf"]


def test_nothing_selected_is_refused(exported):
    from timetable.exports import export_selected

    db, out = exported

    with pytest.raises(ValueError):
        export_selected(db, out, [], ["pdf"])
    with pytest.raises(ValueError):
        export_selected(db, out, ["concise_class"], [])

    assert list(out.iterdir()) == [], "a refused export still wrote files"


def test_only_the_requested_shapes_are_built(exported, monkeypatch):
    """Building all four and writing one would still pay for four full
    timetable reads."""
    from timetable import exports

    db, out = exported
    built: list = []
    for name in (
        "build_concise_teacher_shape",
        "build_concise_class_shape",
        "build_detailed_class_shape",
        "build_detailed_teacher_shape",
    ):
        original = getattr(exports, name)
        monkeypatch.setattr(
            exports,
            name,
            lambda db, _n=name, _o=original: (built.append(_n), _o(db))[1],
        )

    exports.export_selected(db, out, ["concise_class"], ["pdf"])

    assert built == ["build_concise_class_shape"]


def test_export_all_still_writes_every_kind_in_every_format(exported):
    """Kept, delegating, so nothing that calls it today changes behaviour."""
    from timetable.exports import export_all

    db, out = exported

    assert len(export_all(db, out)) == 15  # 5 kinds x 3 formats (FEAT-101)


def test_exporting_changes_nothing(exported):
    from timetable.exports import export_all

    db, out = exported
    before = db.execute("SELECT * FROM assignments ORDER BY id").fetchall()

    export_all(db, out)

    assert db.execute("SELECT * FROM assignments ORDER BY id").fetchall() == before
    assert db.execute("SELECT COUNT(*) FROM action_log").fetchone()[0] == 0, (
        "exporting created a history entry; exports read, they never write"
    )


# ---------------------------------------------------------------------------
# 2. The PDFs follow the samples
#
# Page size, embedded fonts and colour operators are all readable with pypdf,
# already a dependency — so these are measured rather than eyeballed. What a
# person still has to judge is whether it LOOKS like the samples.
# ---------------------------------------------------------------------------


def _pdf(db, out, kind, **kw):
    from timetable.exports import export_selected

    return list(export_selected(db, out, [kind], ["pdf"], **kw).values())[0]


def _page_size(path):
    from pypdf import PdfReader

    box = PdfReader(str(path)).pages[0].mediabox
    return round(float(box.width)), round(float(box.height))


def _page_text(path, page=0):
    from pypdf import PdfReader

    return PdfReader(str(path)).pages[page].extract_text()


def _fonts(path):
    from pypdf import PdfReader

    resources = PdfReader(str(path)).pages[0].get("/Resources", {}).get("/Font", {})
    return {str(resources[k].get_object().get("/BaseFont", "")) for k in resources}


def _colour_operators(path):
    import re

    from pypdf import PdfReader

    raw = PdfReader(str(path)).pages[0].get_contents().get_data().decode("latin-1")
    return (
        re.findall(r"[\d.]+ [\d.]+ [\d.]+ rg", raw)
        + re.findall(r"[\d.]+ g\b", raw)
        + re.findall(r"[\d.]+ [\d.]+ [\d.]+ RG", raw)
    )


def test_concise_pdfs_are_a4_landscape(exported):
    db, out = exported

    assert _page_size(_pdf(db, out, "concise_teacher")) == (842, 595)


def test_detailed_pdfs_are_a4_portrait(exported):
    """The samples split orientation by type; today everything was landscape."""
    db, out = exported

    assert _page_size(_pdf(db, out, "detailed_class")) == (595, 842)


def test_pdfs_embed_vera(exported):
    db, out = exported

    fonts = _fonts(_pdf(db, out, "concise_class"))

    assert any("Vera" in f for f in fonts), f"expected Vera, embedded: {fonts}"


def test_pdfs_are_monochrome(exported):
    """The old code painted a light-grey header band; no sample has one.

    The samples contain no colour operator at all, but that is how their
    generator happened to work — asserting it would pin an implementation
    detail rather than the visual property. What matters is that nothing is
    drawn in a colour other than black.
    """
    db, out = exported

    coloured = [
        op
        for op in _colour_operators(_pdf(db, out, "concise_teacher"))
        if set(op.split()[:-1]) != {"0"}
    ]

    assert coloured == [], f"something is drawn in colour: {coloured}"


def test_a_concise_pdf_carries_the_session_title(exported):
    db, out = exported

    text = _page_text(_pdf(db, out, "concise_teacher", session="2026-27"))

    assert "TIMETABLE" in text and "2026-27" in text


def test_the_session_the_user_typed_is_the_one_printed(exported):
    db, out = exported

    text = _page_text(_pdf(db, out, "concise_class", session="1999-2000"))

    assert "1999-2000" in text


def test_a_detailed_pdf_carries_its_own_title(exported):
    db, out = exported

    text = _page_text(_pdf(db, out, "detailed_class"))

    assert "DETAILED" in text.upper()


# ---------------------------------------------------------------------------
# 3. The samples' wording and order
# ---------------------------------------------------------------------------


def test_classes_are_named_the_long_way(exported):
    from timetable.exports import build_concise_class_shape

    db, _out = exported

    names = [row.name for row in build_concise_class_shape(db)]

    assert any(n.startswith("Class ") and "Section" in n for n in names), (
        f"expected the samples' naming, got {names[:3]}"
    )


def test_classes_run_from_ten_down_to_one(exported):
    from timetable.exports import build_concise_class_shape

    db, _out = exported

    grades = [
        int("".join(c for c in row.name if c.isdigit())[:2] or 0)
        for row in build_concise_class_shape(db)
    ]

    assert grades == sorted(grades, reverse=True), (
        "the sample's own subtitle says CLASS 10 TO CLASS 1"
    )


def test_a_teacher_sheet_states_the_weekly_load(exported):
    from timetable.exports import build_detailed_teacher_shape

    db, _out = exported

    sheets = build_detailed_teacher_shape(db)

    assert any("periods/week" in sheet.heading for sheet in sheets)


def test_every_sheet_name_survives_excels_limits(exported):
    """Excel caps sheet names at 31 characters and forbids : \\ / ? * [ ].
    'Class 10 - Section A' is 20 before any dedupe suffix, and teacher id 1's
    name is exactly 31 and contains '/'."""
    import openpyxl

    from timetable.exports import export_selected

    db, out = exported
    written = export_selected(
        db, out, ["detailed_class", "detailed_teacher"], ["xlsx"]
    )

    for path in written.values():
        names = openpyxl.load_workbook(path).sheetnames
        assert len(names) == len(set(names)), f"duplicate sheet names in {path.name}"
        for name in names:
            assert len(name) <= 31, f"{name!r} is {len(name)} characters"
            assert not set(name) & set(':\\/?*[]'), f"{name!r} has a forbidden char"


# ---------------------------------------------------------------------------
# 4. Excel mirrors the PDF
# ---------------------------------------------------------------------------


def test_excel_freezes_its_header_row(exported):
    import openpyxl

    from timetable.exports import export_selected

    db, out = exported
    path = list(export_selected(db, out, ["concise_class"], ["xlsx"]).values())[0]

    sheet = openpyxl.load_workbook(path).active

    assert sheet.freeze_panes, "the header row is not frozen"


def test_excel_sizes_its_columns(exported):
    import openpyxl

    from timetable.exports import export_selected

    db, out = exported
    path = list(export_selected(db, out, ["concise_class"], ["xlsx"]).values())[0]

    sheet = openpyxl.load_workbook(path).active

    assert sheet.column_dimensions, "no column was given a width"


def test_excel_is_set_up_to_print(exported):
    import openpyxl

    from timetable.exports import export_selected

    db, out = exported
    path = list(export_selected(db, out, ["concise_class"], ["xlsx"]).values())[0]

    sheet = openpyxl.load_workbook(path).active

    assert sheet.page_setup.orientation == "landscape", (
        "a concise sheet should print in the orientation its PDF uses"
    )


# ---------------------------------------------------------------------------
# 5. The Export tab
# ---------------------------------------------------------------------------


def _walk(control, found=None):
    found = [] if found is None else found
    found.append(control)
    for attr in ("controls", "actions", "content", "title"):
        child = getattr(control, attr, None)
        if isinstance(child, list):
            for item in child:
                _walk(item, found)
        elif child is not None and not isinstance(child, str):
            _walk(child, found)
    return found


def _screen(db, out):
    from tests.test_ui_wiring import FakePage
    from timetable.ui.export_screen import build_export_screen
    from timetable.ui.refresh import RefreshBus

    page = FakePage()
    return page, build_export_screen(page, db, RefreshBus(), output_dir=out)


def test_the_export_screen_offers_all_five_types_and_three_formats(exported):
    import flet as ft

    db, out = exported
    _page, screen = _screen(db, out)

    boxes = [c for c in _walk(screen) if isinstance(c, ft.Checkbox)]
    radios = [c for c in _walk(screen) if isinstance(c, ft.Radio)]

    assert len(boxes) == 5, "all five output types must be listed with checkboxes"
    assert {r.value for r in radios} == {"pdf", "xlsx", "csv"}


def test_exporting_writes_only_what_is_ticked(exported):
    import flet as ft

    db, out = exported
    page, screen = _screen(db, out)

    boxes = [c for c in _walk(screen) if isinstance(c, ft.Checkbox)]
    for box in boxes:
        box.value = False
    boxes[0].value = True
    group = next(c for c in _walk(screen) if isinstance(c, ft.RadioGroup))
    group.value = "pdf"
    button = next(
        c for c in _walk(screen) if getattr(c, "content", None) == "Export"
    )
    button.on_click(None)

    written = sorted(p.name for p in out.iterdir())
    assert len(written) == 1, f"expected one file, got {written}"
    assert written[0].endswith(".pdf")


def test_exporting_nothing_is_refused_on_screen(exported):
    import flet as ft

    db, out = exported
    page, screen = _screen(db, out)

    for box in [c for c in _walk(screen) if isinstance(c, ft.Checkbox)]:
        box.value = False
    next(
        c for c in _walk(screen) if getattr(c, "content", None) == "Export"
    ).on_click(None)

    said = " ".join(
        c.value or "" for c in _walk(screen) if isinstance(c, ft.Text)
    )
    assert "at least one" in said.lower()
    assert list(out.iterdir()) == [], "a refused export still wrote files"


def test_the_session_field_reaches_the_export(exported):
    import flet as ft

    db, out = exported
    page, screen = _screen(db, out)

    session_field = next(
        c
        for c in _walk(screen)
        if isinstance(c, ft.TextField) and "ession" in (c.label or "")
    )
    session_field.value = "1999-2000"
    for box in [c for c in _walk(screen) if isinstance(c, ft.Checkbox)]:
        box.value = False
    [c for c in _walk(screen) if isinstance(c, ft.Checkbox)][0].value = True
    next(c for c in _walk(screen) if isinstance(c, ft.RadioGroup)).value = "pdf"
    next(
        c for c in _walk(screen) if getattr(c, "content", None) == "Export"
    ).on_click(None)

    assert "1999-2000" in _page_text(next(out.iterdir()))


def test_the_old_export_all_button_is_gone():
    """Two export surfaces with different behaviour is the confusion the user
    already reported about the grid."""
    source = (ROOT / "timetable" / "app.py").read_text(encoding="utf-8")

    assert "build_export_all_button" not in source
