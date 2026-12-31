"""RED-phase tests for FEAT-095 — editing an existing teacher record.

`preview_update_teacher` and `update_teacher` do not exist yet; imports are
function-local so each test fails on its own terms.

The spec's central claim is that this feature cannot reach the 630 law
*structurally*: `assignments` references `teachers` only through `teacher_id`,
and `id` is not editable here. These tests measure that rather than assert it —
a full-table snapshot before and after, and every validator but
`check_period_counts` returning what it returned before.
"""

import pytest

SENTINEL = 0


def _assignments(db):
    """Every column of every assignment row, ordered — the thing an edit must
    leave byte-identical."""
    return db.execute(
        "SELECT id, teacher_id, class_section_id, day, period, slot_type, "
        "       subject_id, custom_subject, custom_short, group_type, block_id "
        "FROM assignments ORDER BY id"
    ).fetchall()


def _teacher(db, teacher_id):
    return db.execute(
        "SELECT full_name, short_name, designation, target_periods, active, left_date "
        "FROM teachers WHERE id = ?",
        (teacher_id,),
    ).fetchone()


def _an_active_teacher(db):
    return db.execute(
        "SELECT id FROM teachers WHERE id != 0 AND active = 1 ORDER BY id LIMIT 1"
    ).fetchone()[0]


# ---------------------------------------------------------------------------
# 1. The verb writes what it should, and nothing else
# ---------------------------------------------------------------------------


def test_update_teacher_changes_every_editable_field(db):
    from timetable.operations import update_teacher

    teacher_id = _an_active_teacher(db)

    update_teacher(
        db,
        teacher_id,
        full_name="Mrs. Edited Name",
        short_name="Edited",
        designation="SST",
        target_periods=22,
    )

    assert _teacher(db, teacher_id)[:4] == ("Mrs. Edited Name", "Edited", "SST", 22)


def test_update_teacher_does_not_touch_active_or_left_date(db):
    """Those belong to remove_teacher/reactivate_teacher, which also orphan
    assignments and delete the class_masters row. Setting them here would skip
    all of that."""
    from timetable.operations import update_teacher

    teacher_id = _an_active_teacher(db)
    before = _teacher(db, teacher_id)

    update_teacher(
        db,
        teacher_id,
        full_name="Renamed",
        short_name="R",
        designation=None,
        target_periods=20,
    )

    assert _teacher(db, teacher_id)[4:] == before[4:], (
        "editing a teacher changed their active/left_date state"
    )


def test_editing_a_teacher_moves_no_period(golden_timetable_db):
    """The whole 630 argument, measured rather than asserted."""
    from timetable.operations import update_teacher

    db = golden_timetable_db
    teacher_id = _an_active_teacher(db)
    before = _assignments(db)

    update_teacher(
        db,
        teacher_id,
        full_name="Completely Different",
        short_name="CD",
        designation="Changed",
        target_periods=1,
    )

    assert _assignments(db) == before, "an edit moved, added or removed a period"


def test_only_the_period_count_check_can_change(golden_timetable_db):
    """Six of the seven validators must be blind to this feature."""
    from timetable.operations import update_teacher
    from timetable.validation import (
        check_block_integrity,
        check_class_master_locks,
        check_conservation,
        check_split_regular,
        check_teacher_clashes,
        check_vacancies,
    )

    db = golden_timetable_db
    blind = (
        check_conservation,
        check_split_regular,
        check_teacher_clashes,
        check_vacancies,
        check_class_master_locks,
        check_block_integrity,
    )
    before = {check.__name__: check(db) for check in blind}

    update_teacher(
        db,
        _an_active_teacher(db),
        full_name="Renamed Teacher",
        short_name="RT",
        designation=None,
        target_periods=3,
    )

    for check in blind:
        assert check(db) == before[check.__name__], (
            f"{check.__name__} changed when only a teacher record was edited"
        )


def test_changing_the_target_moves_the_reconciliation(db):
    """The one thing that does change — and it changes advisory output only,
    never a row."""
    from timetable.operations import add_teacher, update_teacher
    from timetable.models import VIOLATION_COUNT_UNDER
    from timetable.validation import check_period_counts

    teacher_id = add_teacher(db, "Target Test", "TT", None, 0)
    assert not [
        v for v in check_period_counts(db) if teacher_id in (v.refs or [])
    ], "a teacher with target 0 and no periods should reconcile"

    update_teacher(
        db,
        teacher_id,
        full_name="Target Test",
        short_name="TT",
        designation=None,
        target_periods=5,
    )

    mine = [v for v in check_period_counts(db) if teacher_id in (v.refs or [])]
    assert len(mine) == 1 and mine[0].kind == VIOLATION_COUNT_UNDER, (
        "raising the target of a teacher with no periods must report under"
    )


# ---------------------------------------------------------------------------
# 2. Preview stages and rolls back
# ---------------------------------------------------------------------------


def test_preview_leaves_the_database_untouched(golden_timetable_db):
    from timetable.operations import preview_update_teacher

    db = golden_timetable_db
    teacher_id = _an_active_teacher(db)
    before_rows = _assignments(db)
    before_teacher = _teacher(db, teacher_id)

    preview_update_teacher(
        db,
        teacher_id,
        full_name="Not Saved",
        short_name="NS",
        designation="Nope",
        target_periods=40,
    )

    assert _teacher(db, teacher_id) == before_teacher, "preview wrote the teacher row"
    assert _assignments(db) == before_rows, "preview touched the timetable"


def test_preview_reports_what_the_new_target_would_cost(db):
    from timetable.models import VIOLATION_COUNT_UNDER
    from timetable.operations import add_teacher, preview_update_teacher

    teacher_id = add_teacher(db, "Preview Me", "PM", None, 0)

    violations = preview_update_teacher(
        db,
        teacher_id,
        full_name="Preview Me",
        short_name="PM",
        designation=None,
        target_periods=6,
    )

    mine = [v for v in violations if teacher_id in (v.refs or [])]
    assert len(mine) == 1 and mine[0].kind == VIOLATION_COUNT_UNDER


# ---------------------------------------------------------------------------
# 3. The five guards
# ---------------------------------------------------------------------------


def test_the_sentinel_cannot_be_edited(db):
    """Defence in depth: the Teachers list already filters id 0, but the verb
    must refuse it on its own, the way remove_teacher does."""
    from timetable.operations import update_teacher

    with pytest.raises(ValueError):
        update_teacher(
            db,
            SENTINEL,
            full_name="Hijacked",
            short_name="H",
            designation=None,
            target_periods=5,
        )
    assert _teacher(db, SENTINEL)[0] != "Hijacked"


def test_an_unknown_teacher_is_refused(db):
    from timetable.operations import update_teacher

    with pytest.raises(ValueError):
        update_teacher(
            db,
            99999,
            full_name="Ghost",
            short_name="G",
            designation=None,
            target_periods=5,
        )


@pytest.mark.parametrize("blank", ["", "   "])
def test_a_blank_full_name_is_refused(db, blank):
    from timetable.operations import update_teacher

    teacher_id = _an_active_teacher(db)
    before = _teacher(db, teacher_id)

    with pytest.raises(ValueError):
        update_teacher(
            db,
            teacher_id,
            full_name=blank,
            short_name="OK",
            designation=None,
            target_periods=20,
        )
    assert _teacher(db, teacher_id) == before, "a refused edit still wrote"


@pytest.mark.parametrize("blank", ["", "   "])
def test_a_blank_short_name_is_refused(db, blank):
    from timetable.operations import update_teacher

    teacher_id = _an_active_teacher(db)

    with pytest.raises(ValueError):
        update_teacher(
            db,
            teacher_id,
            full_name="Fine",
            short_name=blank,
            designation=None,
            target_periods=20,
        )


@pytest.mark.parametrize("bad", [-1, 41, 100])
def test_a_target_outside_the_allowed_range_is_refused(db, bad):
    """Refused in Python before SQLite's CHECK can raise, so the UI never has
    to render a raw IntegrityError."""
    from timetable.operations import update_teacher

    teacher_id = _an_active_teacher(db)

    with pytest.raises(ValueError):
        update_teacher(
            db,
            teacher_id,
            full_name="Fine",
            short_name="F",
            designation=None,
            target_periods=bad,
        )


def test_a_non_integer_target_is_refused(db):
    from timetable.operations import update_teacher

    teacher_id = _an_active_teacher(db)

    with pytest.raises(ValueError):
        update_teacher(
            db,
            teacher_id,
            full_name="Fine",
            short_name="F",
            designation=None,
            target_periods="abc",
        )


def test_the_guards_apply_to_preview_too(db):
    """A preview that accepted what the commit refuses would show the user a
    result they can never have."""
    from timetable.operations import preview_update_teacher

    with pytest.raises(ValueError):
        preview_update_teacher(
            db,
            SENTINEL,
            full_name="Hijacked",
            short_name="H",
            designation=None,
            target_periods=5,
        )


# ---------------------------------------------------------------------------
# 4. Accepted edge cases
# ---------------------------------------------------------------------------


def test_zero_is_a_legal_target(db):
    from timetable.operations import update_teacher

    teacher_id = _an_active_teacher(db)

    update_teacher(
        db,
        teacher_id,
        full_name="Zeroed",
        short_name="Z",
        designation=None,
        target_periods=0,
    )

    assert _teacher(db, teacher_id)[3] == 0


def test_designation_may_be_cleared(db):
    from timetable.operations import update_teacher

    teacher_id = _an_active_teacher(db)

    update_teacher(
        db,
        teacher_id,
        full_name="Still Here",
        short_name="SH",
        designation=None,
        target_periods=20,
    )

    assert _teacher(db, teacher_id)[2] is None


def test_an_inactive_teacher_can_still_be_edited(db):
    """Their name still appears in exports and in violation text."""
    from timetable.operations import add_teacher, remove_teacher, update_teacher

    teacher_id = add_teacher(db, "Departing", "D", None, 10)
    remove_teacher(db, teacher_id, keep_record=True)
    assert _teacher(db, teacher_id)[4] == 0

    update_teacher(
        db,
        teacher_id,
        full_name="Departed, Corrected",
        short_name="DC",
        designation=None,
        target_periods=10,
    )

    row = _teacher(db, teacher_id)
    assert row[0] == "Departed, Corrected"
    assert row[4] == 0, "editing an inactive teacher reactivated them"


def test_a_duplicate_short_name_is_allowed(db):
    """No UNIQUE constraint on the column, and the export sanitiser already
    dedupes. Recorded as accepted rather than discovered later."""
    from timetable.operations import add_teacher, update_teacher

    first = add_teacher(db, "First Person", "SAME", None, 10)
    second = add_teacher(db, "Second Person", "OTHER", None, 10)

    update_teacher(
        db,
        second,
        full_name="Second Person",
        short_name="SAME",
        designation=None,
        target_periods=10,
    )

    assert _teacher(db, first)[1] == _teacher(db, second)[1] == "SAME"


def test_saving_an_unchanged_record_is_not_an_error(db):
    from timetable.operations import update_teacher

    teacher_id = _an_active_teacher(db)
    before = _teacher(db, teacher_id)

    update_teacher(
        db,
        teacher_id,
        full_name=before[0],
        short_name=before[1],
        designation=before[2],
        target_periods=before[3],
    )

    assert _teacher(db, teacher_id) == before


# ---------------------------------------------------------------------------
# 5. The screen that reaches it
#
# CLAUDE.md §6: a layer is done when a user can reach it. These are written
# before the screen exists, so the Edit button is built against them rather
# than the other way round.
# ---------------------------------------------------------------------------


def _panel(db):
    from tests.test_ui_wiring import FakePage
    from timetable.ui.refresh import RefreshBus
    from timetable.ui.teacher_panel import build_teacher_panel

    page = FakePage()
    bus = RefreshBus()
    return page, bus, build_teacher_panel(page, db, bus)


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


def _buttons_labelled(control, label):
    return [c for c in _walk(control) if getattr(c, "content", None) == label]


def test_every_teacher_row_offers_an_edit(db):
    """Including inactive rows — a departed teacher's name still appears in
    exports and in violation text."""
    from timetable.operations import add_teacher, remove_teacher

    active_count = db.execute(
        "SELECT COUNT(*) FROM teachers WHERE id != 0"
    ).fetchone()[0]
    gone = add_teacher(db, "Departed Soul", "DS", None, 10)
    remove_teacher(db, gone, keep_record=True)

    _page, _bus, panel = _panel(db)

    assert len(_buttons_labelled(panel, "Edit")) == active_count + 1, (
        "not every teacher row offers an Edit button"
    )


def test_the_edit_dialog_prefills_the_current_record(db):
    import flet as ft

    from tests.test_ui_wiring import FakePage
    from timetable.ui.refresh import RefreshBus
    from timetable.ui.teacher_panel import build_edit_teacher_dialog

    teacher_id = _an_active_teacher(db)
    current = _teacher(db, teacher_id)

    dialog = build_edit_teacher_dialog(FakePage(), db, RefreshBus(), teacher_id)

    values = [
        c.value for c in _walk(dialog) if isinstance(c, ft.TextField)
    ]
    assert current[0] in values, "the full name was not pre-filled"
    assert current[1] in values, "the short name was not pre-filled"
    assert str(current[3]) in values, "the target periods were not pre-filled"


def test_cancelling_the_edit_dialog_writes_nothing(db):
    import flet as ft

    from tests.test_ui_wiring import FakePage
    from timetable.ui.refresh import RefreshBus
    from timetable.ui.teacher_panel import build_edit_teacher_dialog

    teacher_id = _an_active_teacher(db)
    before = _teacher(db, teacher_id)
    page = FakePage()
    dialog = build_edit_teacher_dialog(page, db, RefreshBus(), teacher_id)

    for field in [c for c in _walk(dialog) if isinstance(c, ft.TextField)]:
        field.value = "CHANGED"
    cancel = next(a for a in dialog.actions if getattr(a, "content", None) == "Cancel")
    cancel.on_click(None)

    assert _teacher(db, teacher_id) == before, "Cancel wrote the edit anyway"


def test_saving_the_edit_dialog_commits_and_refreshes(db):
    import flet as ft

    from tests.test_ui_wiring import FakePage
    from timetable.ui.refresh import RefreshBus
    from timetable.ui.teacher_panel import build_edit_teacher_dialog

    teacher_id = _an_active_teacher(db)
    page = FakePage()
    bus = RefreshBus()
    notified: list = []
    bus.subscribe(lambda: notified.append(1))

    dialog = build_edit_teacher_dialog(page, db, bus, teacher_id)
    fields = {
        c.label: c for c in _walk(dialog) if isinstance(c, ft.TextField)
    }
    fields["Full name"].value = "Saved By Test"
    save = next(
        a for a in dialog.actions if getattr(a, "content", None) == "Save"
    )
    save.on_click(None)

    assert _teacher(db, teacher_id)[0] == "Saved By Test"
    assert notified, "saving did not refresh the other screens"


def test_the_dialog_reports_a_bad_target_instead_of_crashing(db):
    import flet as ft

    from tests.test_ui_wiring import FakePage
    from timetable.ui.refresh import RefreshBus
    from timetable.ui.teacher_panel import build_edit_teacher_dialog

    teacher_id = _an_active_teacher(db)
    before = _teacher(db, teacher_id)
    dialog = build_edit_teacher_dialog(FakePage(), db, RefreshBus(), teacher_id)
    fields = {c.label: c for c in _walk(dialog) if isinstance(c, ft.TextField)}
    fields["Target periods"].value = "abc"

    save = next(a for a in dialog.actions if getattr(a, "content", None) == "Save")
    save.on_click(None)  # must not raise

    assert _teacher(db, teacher_id) == before, "an invalid target was saved"
    said = " ".join(
        c.value or "" for c in _walk(dialog) if isinstance(c, ft.Text)
    )
    assert "whole number" in said, "the dialog did not say what was wrong"
