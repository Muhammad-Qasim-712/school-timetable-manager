"""RED-phase tests for FEAT-096 — the class-filtered subject dropdown.

`list_class_subjects` and `subject_options`' new keywords do not exist yet;
imports are function-local so each test fails on its own terms.

The load-bearing test in this file is
`test_a_class_with_no_periods_still_offers_every_subject`. The subject set is
derived from a class's own assignment rows, and the Builder exists to fill a
timetable that has none — so an unconditional filter would make initial
construction impossible (FEAT-096 §2.2).
"""

from tests.test_resolver import put_column, put_tukra_column  # noqa: F401


def _names(options):
    return sorted(o.text for o in options)


def _all_subject_count(db):
    return db.execute("SELECT COUNT(*) FROM subjects").fetchone()[0]


# ---------------------------------------------------------------------------
# 1. The derivation
# ---------------------------------------------------------------------------


def test_a_class_lists_only_the_subjects_it_actually_teaches(db):
    from timetable.operations import list_class_subjects

    put_column(db, 9, 1, 7, 11)
    put_column(db, 9, 2, 8, 12)
    put_column(db, 10, 1, 9, 13)  # another class — must not leak in
    db.commit()

    found = list_class_subjects(db, 9)

    # Compared as a set: the contract orders by NAME, and
    # `test_the_list_is_ordered_by_name` is what pins that.
    assert {subject_id for subject_id, _ in found} == {11, 12}
    assert len(found) == 2, "another class's subject leaked into the list"


def test_a_subject_taught_twice_is_listed_once(db):
    """7A teaches Computer in two periods with two teachers, in production.
    Without DISTINCT the picker would offer it twice."""
    from timetable.operations import list_class_subjects

    put_column(db, 9, 1, 7, 11)
    put_column(db, 9, 3, 8, 11)  # same subject, different period AND teacher
    db.commit()

    found = list_class_subjects(db, 9)

    assert len(found) == 1, "a repeated subject was listed more than once"
    assert found[0][0] == 11


def test_extras_are_not_part_of_a_class_subject_set(db):
    """A tukra may carry free text with a NULL subject_id, and an extra is not
    one of the subjects a class is taught."""
    from timetable.operations import list_class_subjects

    put_column(db, 9, 1, 7, 11)
    put_tukra_column(db, 9, 7, {1: 8})
    db.commit()

    found = list_class_subjects(db, 9)

    assert [s for s, _ in found] == [11]


def test_an_empty_class_derives_nothing_and_does_not_raise(db):
    from timetable.operations import list_class_subjects

    assert list_class_subjects(db, 9) == []


def test_an_unknown_class_derives_nothing_and_does_not_raise(db):
    from timetable.operations import list_class_subjects

    assert list_class_subjects(db, 99999) == []


def test_the_list_is_ordered_by_name(db):
    from timetable.operations import list_class_subjects

    put_column(db, 9, 1, 7, 11)
    put_column(db, 9, 2, 8, 12)
    put_column(db, 9, 3, 9, 13)
    db.commit()

    found = list_class_subjects(db, 9)

    assert [name for _, name in found] == sorted(name for _, name in found)


# ---------------------------------------------------------------------------
# 2. The picker
# ---------------------------------------------------------------------------


def test_the_unfiltered_picker_is_exactly_what_it_always_was(db):
    """Every existing caller passes no keywords and must see no change."""
    from timetable.ui.pickers import subject_options

    options = subject_options(db)

    assert len(options) == _all_subject_count(db)


def test_naming_a_class_filters_the_picker(db):
    from timetable.ui.pickers import subject_options

    put_column(db, 9, 1, 7, 11)
    put_column(db, 9, 2, 8, 12)
    db.commit()

    options = subject_options(db, class_section_id=9)

    assert len(options) == 2, "the picker was not filtered to the class"
    assert len(options) < _all_subject_count(db)


def test_two_classes_offer_two_different_lists(db):
    from timetable.ui.pickers import subject_options

    put_column(db, 9, 1, 7, 11)
    put_column(db, 10, 1, 8, 12)
    db.commit()

    assert _names(subject_options(db, class_section_id=9)) != _names(
        subject_options(db, class_section_id=10)
    )


def test_a_class_with_no_periods_still_offers_every_subject(db):
    """THE load-bearing case. The Builder fills a timetable that has no rows
    yet; a filter that returned nothing here would make starting one
    impossible (FEAT-096 §2.2, manual item 16)."""
    from timetable.ui.pickers import subject_options

    assert db.execute("SELECT COUNT(*) FROM assignments").fetchone()[0] == 0

    options = subject_options(db, class_section_id=9)

    assert len(options) == _all_subject_count(db), (
        "a class with no periods offered a filtered list, so a timetable "
        "could never be started"
    )


def test_a_class_with_only_extras_still_offers_every_subject(db):
    """No regular subject has been chosen for it yet, so there is nothing to
    filter to."""
    from timetable.ui.pickers import subject_options

    put_tukra_column(db, 9, 7, {1: 8})
    db.commit()

    assert len(subject_options(db, class_section_id=9)) == _all_subject_count(db)


def test_show_all_overrides_the_filter(db):
    """The deliberate escape: how a class gains a subject it has never had."""
    from timetable.ui.pickers import subject_options

    put_column(db, 9, 1, 7, 11)
    db.commit()

    assert len(subject_options(db, class_section_id=9)) == 1
    assert (
        len(subject_options(db, class_section_id=9, include_all=True))
        == _all_subject_count(db)
    )


def test_an_unknown_class_falls_back_rather_than_emptying_the_picker(db):
    from timetable.ui.pickers import subject_options

    put_column(db, 9, 1, 7, 11)
    db.commit()

    assert len(subject_options(db, class_section_id=99999)) == _all_subject_count(db)


def test_building_pickers_writes_nothing(db):
    """This feature changes which options a dropdown offers. Nothing else."""
    from timetable.ui.pickers import subject_options

    put_column(db, 9, 1, 7, 11)
    db.commit()
    before = db.execute("SELECT * FROM assignments ORDER BY id").fetchall()

    subject_options(db)
    subject_options(db, class_section_id=9)
    subject_options(db, class_section_id=9, include_all=True)
    subject_options(db, class_section_id=99999)

    assert db.execute("SELECT * FROM assignments ORDER BY id").fetchall() == before


# ---------------------------------------------------------------------------
# 3. Every site that knows its class uses it
#
# A filter applied to one picker and missed on another is the whole risk in
# this issue, so the sweep below enumerates them rather than trusting six
# separate edits.
# ---------------------------------------------------------------------------

# FEAT-100 raised class_editor.py from 2 to 3: the merge dialog is a third
# place that offers a subject for a known class.
FILTERED_SITES = {
    "timetable/ui/class_editor.py": 3,
    "timetable/ui/cell_edit.py": 1,
    "timetable/ui/open_slots.py": 1,
    "timetable/ui/solver_screen.py": 1,
    "timetable/ui/builder.py": 1,
    "timetable/ui/assignment_picker.py": 1,
}


def test_every_picker_that_knows_its_class_passes_it():
    """Counts subject-picker calls against ones carrying a class. A new
    unfiltered picker in any of these files fails here.

    `subject_picker` counts alongside `subject_options`: FEAT-100 §3 pairs the
    dropdown with the "Show all subjects" checkbox, and a screen that adopts
    the pair is still a screen that must pass its class."""
    import re
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    for relative, expected in FILTERED_SITES.items():
        source = (root / relative).read_text(encoding="utf-8")
        calls = re.findall(r"subject_(?:options|picker)\((.*?)\)", source, re.S)
        calls = [c for c in calls if "def " not in c]
        filtered = [c for c in calls if "class_section_id" in c]
        assert len(filtered) == expected, (
            f"{relative}: expected {expected} class-filtered subject picker(s), "
            f"found {len(filtered)} of {len(calls)} call(s)"
        )


def test_the_draft_renderer_is_not_filtered():
    """solver_screen's id-to-name map renders whatever the solver chose.
    Filtering it would blank out a legitimate subject name — recon called this
    a picker and it is not (FEAT-096 §5.3)."""
    from pathlib import Path

    source = (
        Path(__file__).resolve().parent.parent / "timetable/ui/solver_screen.py"
    ).read_text(encoding="utf-8")

    assert "SELECT id, canonical_name FROM subjects" in source, (
        "the draft renderer's lookup was filtered or removed; it must show the "
        "name of whatever the solver chose"
    )


def test_the_builder_refreshes_its_subjects_when_the_class_changes(db):
    """ft.Dropdown has no on_change — assigning one silently creates an inert
    attribute nothing calls (CLAUDE.md §8). This is that defect's exact shape."""
    import flet as ft

    from tests.test_ui_wiring import FakePage
    from timetable.ui.builder import build_builder_screen
    from timetable.ui.refresh import RefreshBus

    put_column(db, 9, 1, 7, 11)
    db.commit()

    screen = build_builder_screen(FakePage(), db, RefreshBus())
    dropdowns = [c for c in _walk_controls(screen) if isinstance(c, ft.Dropdown)]
    class_dd = next(d for d in dropdowns if "lass" in (d.label or ""))
    subject_dd = next(d for d in dropdowns if "ubject" in (d.label or ""))

    assert class_dd.on_select is not None, (
        "the builder's class dropdown has no on_select, so the subject list "
        "can never re-filter"
    )
    before = len(subject_dd.options)
    class_dd.value = "9"
    class_dd.on_select(None)

    assert len(subject_dd.options) == 1, "the subject list did not re-filter"
    assert before != len(subject_dd.options)


def test_the_open_slot_picker_filters_per_row(db):
    """assignment_picker built ONE dropdown above rows from many classes.
    Filtering it means moving it into the row, as open_slots already does."""
    import flet as ft

    from tests.test_ui_wiring import FakePage
    from timetable.operations import remove_teacher
    from timetable.ui.assignment_picker import build_assignment_picker
    from timetable.ui.refresh import RefreshBus

    put_column(db, 9, 1, 7, 11)
    put_column(db, 10, 1, 8, 12)
    db.commit()
    remove_teacher(db, 7, keep_record=True)

    screen = build_assignment_picker(FakePage(), db, 8, RefreshBus())
    labels = [
        d.label
        for d in _walk_controls(screen)
        if isinstance(d, ft.Dropdown) and "ubject" in (d.label or "")
    ]

    assert "Subject to teach (needed for empty periods)" not in labels, (
        "the single shared subject dropdown is still there; it cannot be "
        "filtered because it serves rows from different classes"
    )


def _walk_controls(control, found=None):
    found = [] if found is None else found
    found.append(control)
    for attr in ("controls", "actions", "content", "title"):
        child = getattr(control, attr, None)
        if isinstance(child, list):
            for item in child:
                _walk_controls(item, found)
        elif child is not None and not isinstance(child, str):
            _walk_controls(child, found)
    return found
