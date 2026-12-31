"""
FEAT-100 — Computer Science for the primary classes, and merging extras into a
weekly subject. See docs/specs/FEAT-100.md.

Imports of the functions under test are function-local: this file is written
RED, before those functions exist, and a module-level import would fail
collection for the whole file instead of failing one test at a time.

Nothing here names a subject id or the number 630. Subject ids differ between
the production seed and the suite's fixture roster, and the weekly total is
derived from class_sections (CLAUDE.md law 5).
"""

# ----
# 1. The subject row
# ----


def _subject_names(db):
    return {row[0] for row in db.execute("SELECT canonical_name FROM subjects")}


def test_ensure_seed_subjects_adds_computer_science_when_absent(db):
    from timetable.db import ensure_seed_subjects

    assert "Computer Science" not in _subject_names(db)

    ensure_seed_subjects(db)

    assert "Computer Science" in _subject_names(db)
    short = db.execute(
        "SELECT short_form FROM subjects WHERE canonical_name = 'Computer Science'"
    ).fetchone()[0]
    assert short == "CS"


def test_ensure_seed_subjects_called_twice_inserts_nothing_further(db):
    from timetable.db import ensure_seed_subjects

    ensure_seed_subjects(db)
    after_first = db.execute("SELECT COUNT(*) FROM subjects").fetchone()[0]

    ensure_seed_subjects(db)

    assert db.execute("SELECT COUNT(*) FROM subjects").fetchone()[0] == after_first


def test_ensure_seed_subjects_leaves_the_existing_computer_subject_alone(db):
    """The 9th/10th elective blocks are keyed to 'Computer' by canonical name
    (operations.py _lookup_subject_id). Adding 'Computer Science' must not
    disturb it."""
    from timetable.db import ensure_seed_subjects

    before = db.execute(
        "SELECT id, short_form FROM subjects WHERE canonical_name = 'Computer'"
    ).fetchone()

    ensure_seed_subjects(db)

    after = db.execute(
        "SELECT id, short_form FROM subjects WHERE canonical_name = 'Computer'"
    ).fetchone()
    assert after == before


def test_required_subjects_names_no_literal_id(db):
    """A roster import renumbers every subject, so no id may be hard-coded."""
    from timetable.db import REQUIRED_SUBJECTS

    for entry in REQUIRED_SUBJECTS:
        assert len(entry) == 2, "an (id, name, short) triple would pin an id"
        assert all(isinstance(field, str) for field in entry)


def test_production_seed_carries_computer_science():
    """A brand-new database must not need the migration to know the subject."""
    from timetable.db import create_fresh_db

    conn = create_fresh_db(":memory:")
    try:
        names = _subject_names(conn)
    finally:
        conn.close()

    assert "Computer Science" in names
    assert "Computer" in names


def test_the_fixture_roster_is_not_changed_by_the_migration_landing(db):
    """tests/fixtures/test_seed.sql is the suite's stable roster. FEAT-100 adds
    a subject to the school's seed, not to this one — create_fresh_db must not
    quietly run the migration for every test database."""
    assert "Computer Science" not in _subject_names(db)


# ----
# 2. The action log learns class_sections
# ----


def _counters(db, class_section_id):
    return db.execute(
        "SELECT capacity, extras FROM class_sections WHERE id = ?",
        (class_section_id,),
    ).fetchone()


def _a_section_with_extras(db):
    return db.execute(
        "SELECT id FROM class_sections WHERE extras >= 1 ORDER BY id LIMIT 1"
    ).fetchone()[0]


def test_ensure_capacity_log_is_idempotent(db):
    from timetable.db import ensure_capacity_log

    before = db.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()[0]

    ensure_capacity_log(db)
    ensure_capacity_log(db)

    assert db.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()[0] == before


def test_a_fresh_database_already_has_the_capacity_journal(db):
    names = {row[0] for row in db.execute("SELECT name FROM sqlite_master")}
    assert "action_capacity_step" in names
    assert "class_sections_after_update" in names


def test_changing_capacity_writes_a_capacity_step(db):
    from timetable.operations import recorded_action

    section = _a_section_with_extras(db)
    capacity, extras = _counters(db, section)

    with recorded_action(db, "moved a counter"):
        db.execute(
            "UPDATE class_sections SET capacity = ?, extras = ? WHERE id = ?",
            (capacity + 1, extras - 1, section),
        )

    step = db.execute(
        "SELECT class_section_id, before_capacity, before_extras, "
        "       after_capacity, after_extras FROM action_capacity_step"
    ).fetchall()
    assert step == [(section, capacity, extras, capacity + 1, extras - 1)]


def test_renaming_a_section_writes_no_capacity_step(db):
    """AFTER UPDATE OF capacity, extras — a rename is not a schedule change."""
    from timetable.operations import recorded_action

    section = _a_section_with_extras(db)
    with recorded_action(db, "renamed a section"):
        db.execute(
            "UPDATE class_sections SET name = name || ' (renamed)' WHERE id = ?",
            (section,),
        )

    assert db.execute("SELECT COUNT(*) FROM action_capacity_step").fetchone()[0] == 0


def test_rollback_restores_the_counters_not_just_the_rows(db):
    from timetable.operations import recorded_action, rollback_last_action

    section = _a_section_with_extras(db)
    before = _counters(db, section)

    with recorded_action(db, "moved a counter"):
        db.execute(
            "UPDATE class_sections SET capacity = ?, extras = ? WHERE id = ?",
            (before[0] + 1, before[1] - 1, section),
        )
    assert _counters(db, section) != before

    rollback_last_action(db)

    assert _counters(db, section) == before


def test_rollback_of_a_counter_change_records_no_new_step(db):
    """Undo must not grow the stack — the restoring UPDATE is suppressed."""
    from timetable.operations import recorded_action, rollback_last_action

    section = _a_section_with_extras(db)
    capacity, extras = _counters(db, section)
    with recorded_action(db, "moved a counter"):
        db.execute(
            "UPDATE class_sections SET capacity = ?, extras = ? WHERE id = ?",
            (capacity + 1, extras - 1, section),
        )

    rollback_last_action(db)

    steps = db.execute("SELECT COUNT(*) FROM action_capacity_step").fetchone()[0]
    assert steps == 1, "the undo recorded itself"


def test_an_untracked_counter_change_blocks_the_next_rollback(db):
    from timetable.operations import (
        recorded_action,
        rollback_blocked_reason,
    )

    section = _a_section_with_extras(db)
    capacity, extras = _counters(db, section)
    with recorded_action(db, "moved a counter"):
        db.execute(
            "UPDATE class_sections SET capacity = ?, extras = ? WHERE id = ?",
            (capacity + 1, extras - 1, section),
        )
    assert rollback_blocked_reason(db) is None

    # Outside any action: the history can no longer promise a known-good state.
    db.execute(
        "UPDATE class_sections SET capacity = ?, extras = ? WHERE id = ?",
        (capacity, extras, section),
    )
    db.commit()

    reason = rollback_blocked_reason(db)
    assert reason is not None and "outside the history" in reason


# ----
# 3. Merging a column of extras into a weekly subject
# ----

ASSIGNMENT_COLUMNS = (
    "id, teacher_id, class_section_id, day, period, slot_type, subject_id, "
    "custom_subject, custom_short, group_type, block_id"
)


def _rows(db):
    """Every column of every assignment — the thing a preview must not move."""
    return db.execute(
        f"SELECT {ASSIGNMENT_COLUMNS} FROM assignments ORDER BY id"
    ).fetchall()


def _all_counters(db):
    return db.execute(
        "SELECT id, capacity, extras FROM class_sections ORDER BY id"
    ).fetchall()


def _weekly_total(db):
    """Σ(capacity + extras) × 5 — derived, never the literal 630."""
    return db.execute(
        "SELECT SUM(capacity + extras) * 5 FROM class_sections"
    ).fetchone()[0]


def _free_all_week(db, period):
    """Everyone free at this period on all five days.

    On a full timetable this is a short list and often empty — 18 sections
    occupy each period every day, and the teachers left over differ day to
    day. That is the real constraint the merge dialog has to show the user.
    """
    from timetable.operations import teachers_free_at
    from timetable.views import DAYS

    free = set(teachers_free_at(db, 1, period))
    for day in DAYS:
        free &= set(teachers_free_at(db, day, period))
    return sorted(free)


def _a_free_teacher(db, period):
    return _free_all_week(db, period)[0]


def _any_subject(db):
    return db.execute("SELECT id FROM subjects ORDER BY id LIMIT 1").fetchone()[0]


def _a_column(db):
    """A column that can actually be merged: all extras, and somebody free to
    take all five days of it."""
    from timetable.operations import list_mergeable_columns

    for column in list_mergeable_columns(db):
        if _free_all_week(db, column.period):
            return column
    raise AssertionError("no mergeable column has a teacher free all five days")


def test_list_mergeable_columns_finds_only_all_extra_columns(golden_timetable_db):
    from timetable.operations import list_mergeable_columns
    from timetable.views import DAYS

    db = golden_timetable_db
    columns = list_mergeable_columns(db)

    expected = db.execute(
        "SELECT SUM(extras) FROM class_sections"
    ).fetchone()[0]
    assert len(columns) == expected

    for column in columns:
        kinds = db.execute(
            "SELECT DISTINCT slot_type FROM assignments "
            "WHERE class_section_id = ? AND period = ?",
            (column.class_section_id, column.period),
        ).fetchall()
        assert kinds == [("tukra",)]
        assert len(column.labels) == len(list(DAYS))


def test_list_mergeable_columns_can_be_scoped_to_one_class(golden_timetable_db):
    from timetable.operations import list_mergeable_columns

    db = golden_timetable_db
    one = _a_column(db)

    scoped = list_mergeable_columns(db, class_section_id=one.class_section_id)

    assert scoped
    assert {c.class_section_id for c in scoped} == {one.class_section_id}


def test_merge_flips_exactly_five_rows_and_both_counters(golden_timetable_db):
    from timetable.operations import merge_extras_into_regular
    from timetable.views import DAYS

    db = golden_timetable_db
    column = _a_column(db)
    teacher = _a_free_teacher(db, column.period)
    subject = _any_subject(db)
    before_capacity, before_extras = db.execute(
        "SELECT capacity, extras FROM class_sections WHERE id = ?",
        (column.class_section_id,),
    ).fetchone()
    before_regular = db.execute(
        "SELECT COUNT(*) FROM assignments WHERE slot_type = 'regular'"
    ).fetchone()[0]

    merge_extras_into_regular(
        db, column.class_section_id, column.period, teacher, subject
    )

    rows = db.execute(
        "SELECT day, slot_type, teacher_id, subject_id, custom_subject, custom_short "
        "FROM assignments WHERE class_section_id = ? AND period = ? ORDER BY day",
        (column.class_section_id, column.period),
    ).fetchall()
    assert len(rows) == len(list(DAYS))
    for day, slot_type, teacher_id, subject_id, custom, short in rows:
        assert slot_type == "regular"
        assert teacher_id == teacher
        assert subject_id == subject
        # The table CHECK rejects a regular row carrying a free-text name.
        assert custom is None and short is None

    assert db.execute(
        "SELECT capacity, extras FROM class_sections WHERE id = ?",
        (column.class_section_id,),
    ).fetchone() == (before_capacity + 1, before_extras - 1)
    assert (
        db.execute(
            "SELECT COUNT(*) FROM assignments WHERE slot_type = 'regular'"
        ).fetchone()[0]
        == before_regular + 5
    )


def test_merge_keeps_conservation_clean_and_the_weekly_total_unmoved(
    golden_timetable_db,
):
    from timetable.operations import merge_extras_into_regular
    from timetable.validation import check_conservation

    db = golden_timetable_db
    assert check_conservation(db) == []
    before_total = _weekly_total(db)
    before_rows = db.execute("SELECT COUNT(*) FROM assignments").fetchone()[0]

    column = _a_column(db)
    merge_extras_into_regular(
        db,
        column.class_section_id,
        column.period,
        _a_free_teacher(db, column.period),
        _any_subject(db),
    )

    assert check_conservation(db) == []
    assert _weekly_total(db) == before_total
    assert db.execute("SELECT COUNT(*) FROM assignments").fetchone()[0] == before_rows


def test_merged_column_is_not_reported_as_fragmented(golden_timetable_db):
    """All five rows carry one teacher and one subject, so the merged period
    is a whole-week column and not a broken-up one.

    Compared before against after rather than asserting an empty list: the
    fixture has fragmented columns of its own, and the claim here is that the
    merge adds none — not that the roster was clean to begin with.
    """
    from timetable.operations import merge_extras_into_regular
    from timetable.validation import check_weekly_regular_columns

    db = golden_timetable_db
    column = _a_column(db)
    before = {(v.kind, v.detail) for v in check_weekly_regular_columns(db)}

    merge_extras_into_regular(
        db,
        column.class_section_id,
        column.period,
        _a_free_teacher(db, column.period),
        _any_subject(db),
    )

    assert {(v.kind, v.detail) for v in check_weekly_regular_columns(db)} == before


def test_merge_makes_the_subject_reachable_for_that_class(golden_timetable_db):
    """The filtered picker derives a class's subjects from its regular rows,
    so seating the subject is what puts it in the dropdown from then on."""
    from timetable.operations import list_class_subjects, merge_extras_into_regular

    db = golden_timetable_db
    column = _a_column(db)
    subject = db.execute(
        "SELECT id FROM subjects WHERE id NOT IN "
        "(SELECT DISTINCT subject_id FROM assignments "
        " WHERE class_section_id = ? AND slot_type = 'regular' "
        "   AND subject_id IS NOT NULL) ORDER BY id LIMIT 1",
        (column.class_section_id,),
    ).fetchone()[0]
    assert subject not in {
        sid for sid, _ in list_class_subjects(db, column.class_section_id)
    }

    merge_extras_into_regular(
        db,
        column.class_section_id,
        column.period,
        _a_free_teacher(db, column.period),
        subject,
    )

    assert subject in {
        sid for sid, _ in list_class_subjects(db, column.class_section_id)
    }


def test_preview_merge_leaves_the_database_byte_identical(golden_timetable_db):
    from timetable.operations import preview_merge_extras

    db = golden_timetable_db
    column = _a_column(db)
    before_rows, before_counters = _rows(db), _all_counters(db)

    preview_merge_extras(
        db,
        column.class_section_id,
        column.period,
        _a_free_teacher(db, column.period),
        _any_subject(db),
    )

    assert _rows(db) == before_rows
    assert _all_counters(db) == before_counters


def test_preview_merge_reports_no_composition_mismatch(golden_timetable_db):
    """The preview stages BOTH halves. Staging only the rows would invent a
    mismatch against counters the commit moves too."""
    from timetable.models import VIOLATION_COMPOSITION_MISMATCH
    from timetable.operations import preview_merge_extras

    db = golden_timetable_db
    column = _a_column(db)

    violations = preview_merge_extras(
        db,
        column.class_section_id,
        column.period,
        _a_free_teacher(db, column.period),
        _any_subject(db),
    )

    assert [v for v in violations if v.kind == VIOLATION_COMPOSITION_MISMATCH] == []


def test_merge_refuses_a_column_that_is_already_regular(golden_timetable_db):
    import pytest

    from timetable.operations import merge_extras_into_regular

    db = golden_timetable_db
    column = _a_column(db)
    regular_period = db.execute(
        "SELECT period FROM assignments WHERE class_section_id = ? "
        "AND slot_type = 'regular' ORDER BY period LIMIT 1",
        (column.class_section_id,),
    ).fetchone()[0]

    with pytest.raises(ValueError, match="already a weekly subject"):
        merge_extras_into_regular(
            db,
            column.class_section_id,
            regular_period,
            _a_free_teacher(db, column.period),
            _any_subject(db),
        )


def test_merge_refuses_when_the_class_has_no_extras_left(golden_timetable_db):
    import pytest

    from timetable.operations import merge_extras_into_regular

    db = golden_timetable_db
    full = db.execute(
        "SELECT id FROM class_sections WHERE extras = 0 ORDER BY id LIMIT 1"
    ).fetchone()[0]

    anybody = db.execute(
        "SELECT id FROM teachers WHERE id != 0 ORDER BY id LIMIT 1"
    ).fetchone()[0]

    with pytest.raises(ValueError, match="no extra periods left"):
        merge_extras_into_regular(db, full, 1, anybody, _any_subject(db))


def test_merge_refuses_a_teacher_who_is_busy_on_one_of_the_days(
    golden_timetable_db,
):
    import pytest

    from timetable.operations import merge_extras_into_regular

    db = golden_timetable_db
    column = _a_column(db)
    # Someone teaching elsewhere at this period — a holder of a DIFFERENT
    # class's column at the same period will do.
    busy = db.execute(
        "SELECT teacher_id FROM assignments WHERE period = ? AND day = 1 "
        "AND class_section_id != ? LIMIT 1",
        (column.period, column.class_section_id),
    ).fetchone()[0]

    with pytest.raises(ValueError, match="already teaching somewhere else"):
        merge_extras_into_regular(
            db, column.class_section_id, column.period, busy, _any_subject(db)
        )


def test_merge_refuses_a_column_with_an_empty_day(golden_timetable_db):
    import pytest

    from timetable.operations import merge_extras_into_regular

    db = golden_timetable_db
    column = _a_column(db)
    db.execute(
        "DELETE FROM assignments WHERE class_section_id = ? AND period = ? AND day = 1",
        (column.class_section_id, column.period),
    )
    db.commit()

    with pytest.raises(ValueError, match="all five days"):
        merge_extras_into_regular(
            db,
            column.class_section_id,
            column.period,
            _a_free_teacher(db, column.period),
            _any_subject(db),
        )


def test_merge_refuses_period_one_when_the_class_has_a_master(golden_timetable_db):
    import pytest

    from timetable.operations import merge_extras_into_regular

    db = golden_timetable_db
    column = _a_column(db)
    # Give this class a master, then try to merge its period 1.
    teacher, subject = db.execute(
        "SELECT teacher_id, subject_id FROM assignments "
        "WHERE class_section_id = ? AND period = 1 AND day = 1",
        (column.class_section_id,),
    ).fetchone()
    db.execute("DELETE FROM class_masters WHERE class_section_id = ?",
               (column.class_section_id,))
    db.execute(
        "INSERT INTO class_masters (teacher_id, class_section_id, subject_id) "
        "VALUES (?, ?, ?)",
        (teacher, column.class_section_id, subject),
    )
    db.execute(
        "UPDATE assignments SET slot_type = 'tukra' "
        "WHERE class_section_id = ? AND period = 1",
        (column.class_section_id,),
    )
    db.commit()

    with pytest.raises(ValueError, match="protected"):
        merge_extras_into_regular(
            db, column.class_section_id, 1, teacher, subject
        )


# ----
# 4. The reverse, and undo
# ----


def test_unmerge_round_trips_a_merge(golden_timetable_db):
    from timetable.operations import (
        merge_extras_into_regular,
        unmerge_regular_into_extras,
    )

    db = golden_timetable_db
    column = _a_column(db)
    before_counters = _all_counters(db)
    before_kinds = db.execute(
        "SELECT day, slot_type FROM assignments WHERE class_section_id = ? "
        "AND period = ? ORDER BY day",
        (column.class_section_id, column.period),
    ).fetchall()

    merge_extras_into_regular(
        db,
        column.class_section_id,
        column.period,
        _a_free_teacher(db, column.period),
        _any_subject(db),
    )
    unmerge_regular_into_extras(db, column.class_section_id, column.period)

    assert _all_counters(db) == before_counters
    assert (
        db.execute(
            "SELECT day, slot_type FROM assignments WHERE class_section_id = ? "
            "AND period = ? ORDER BY day",
            (column.class_section_id, column.period),
        ).fetchall()
        == before_kinds
    )


def test_unmerge_refuses_a_class_that_still_has_its_full_allowance(
    golden_timetable_db,
):
    import pytest

    from timetable.operations import unmerge_regular_into_extras

    db = golden_timetable_db
    generous = db.execute(
        "SELECT id FROM class_sections WHERE extras = 2 ORDER BY id LIMIT 1"
    ).fetchone()
    if generous is None:
        pytest.skip("this roster has no section with two extras")
    regular_period = db.execute(
        "SELECT period FROM assignments WHERE class_section_id = ? "
        "AND slot_type = 'regular' ORDER BY period LIMIT 1",
        (generous[0],),
    ).fetchone()[0]

    with pytest.raises(ValueError, match="full allowance"):
        unmerge_regular_into_extras(db, generous[0], regular_period)


def test_unmerge_refuses_a_registered_split_regular_slot(golden_timetable_db):
    """Req 12a: a slot deliberately shared by two subjects across the week is
    one weekly slot, and pulling it apart into extras would lose the record of
    why it looks the way it does."""
    import pytest

    from timetable.operations import unmerge_regular_into_extras

    db = golden_timetable_db
    # A section with one extra, so the counter guard is not what refuses.
    section = db.execute(
        "SELECT id FROM class_sections WHERE extras = 1 ORDER BY id LIMIT 1"
    ).fetchone()[0]
    period = db.execute(
        "SELECT period FROM assignments WHERE class_section_id = ? "
        "AND slot_type = 'regular' ORDER BY period LIMIT 1",
        (section,),
    ).fetchone()[0]
    db.execute(
        "INSERT INTO split_regular_slots (class_section_id, period) VALUES (?, ?)",
        (section, period),
    )
    db.commit()

    with pytest.raises(ValueError, match="split-regular"):
        unmerge_regular_into_extras(db, section, period)


def test_preview_unmerge_leaves_the_database_byte_identical(golden_timetable_db):
    from timetable.operations import merge_extras_into_regular, preview_unmerge_regular

    db = golden_timetable_db
    column = _a_column(db)
    merge_extras_into_regular(
        db,
        column.class_section_id,
        column.period,
        _a_free_teacher(db, column.period),
        _any_subject(db),
    )
    before_rows, before_counters = _rows(db), _all_counters(db)

    preview_unmerge_regular(db, column.class_section_id, column.period)

    assert _rows(db) == before_rows
    assert _all_counters(db) == before_counters


def test_rollback_of_a_merge_restores_rows_and_counters_together(
    golden_timetable_db,
):
    """The whole reason the journal learned class_sections: an undo that put
    the rows back and left the counters merged would break conservation."""
    from timetable.operations import merge_extras_into_regular, rollback_last_action
    from timetable.validation import check_conservation

    db = golden_timetable_db
    column = _a_column(db)
    before_rows, before_counters = _rows(db), _all_counters(db)

    merge_extras_into_regular(
        db,
        column.class_section_id,
        column.period,
        _a_free_teacher(db, column.period),
        _any_subject(db),
    )
    rollback_last_action(db)

    assert _rows(db) == before_rows
    assert _all_counters(db) == before_counters
    assert check_conservation(db) == []


def test_a_merge_is_one_undo_press(golden_timetable_db):
    """Five row updates plus a counter update are one action, not six."""
    from timetable.operations import list_actions, merge_extras_into_regular

    db = golden_timetable_db
    column = _a_column(db)
    before = len(list_actions(db))

    merge_extras_into_regular(
        db,
        column.class_section_id,
        column.period,
        _a_free_teacher(db, column.period),
        _any_subject(db),
    )

    actions = list_actions(db)
    assert len(actions) == before + 1
    assert actions[0].is_top


# ----
# 5. The screen that reaches it
# ----


def _walk(control, found=None):
    found = [] if found is None else found
    found.append(control)
    for attr in ("controls", "actions", "content"):
        child = getattr(control, attr, None)
        if isinstance(child, list):
            for item in child:
                _walk(item, found)
        elif child is not None and not isinstance(child, str):
            _walk(child, found)
    return found


def _button_labels(dialog):
    return [
        c.content
        for c in _walk(dialog)
        if isinstance(getattr(c, "content", None), str)
    ]


def _dropdowns(dialog):
    import flet as ft

    return [c for c in _walk(dialog) if isinstance(c, ft.Dropdown)]


def _checkbox_labels(dialog):
    import flet as ft

    return [c.label for c in _walk(dialog) if isinstance(c, ft.Checkbox)]


def test_a_tukra_cell_offers_the_merge_and_a_regular_cell_does_not(
    golden_timetable_db,
):
    from tests.test_ui_wiring import FakePage
    from timetable.ui.class_editor import _load_cells, build_cell_actions_dialog
    from timetable.ui.refresh import RefreshBus

    db = golden_timetable_db
    column = _a_column(db)
    cells = _load_cells(db, column.class_section_id)

    extra = build_cell_actions_dialog(
        FakePage(), db, RefreshBus(), column.class_section_id,
        1, column.period, cells[(1, column.period)], lambda *a: None,
    )
    assert "Make this a weekly subject…" in _button_labels(extra)

    regular_period = db.execute(
        "SELECT period FROM assignments WHERE class_section_id = ? "
        "AND slot_type = 'regular' ORDER BY period LIMIT 1",
        (column.class_section_id,),
    ).fetchone()[0]
    regular = build_cell_actions_dialog(
        FakePage(), db, RefreshBus(), column.class_section_id,
        1, regular_period, cells[(1, regular_period)], lambda *a: None,
    )
    assert "Make this a weekly subject…" not in _button_labels(regular)


def test_a_merged_column_can_be_turned_back_from_its_cell(golden_timetable_db):
    from tests.test_ui_wiring import FakePage
    from timetable.operations import merge_extras_into_regular
    from timetable.ui.class_editor import _load_cells, build_cell_actions_dialog
    from timetable.ui.refresh import RefreshBus

    db = golden_timetable_db
    column = _a_column(db)
    merge_extras_into_regular(
        db, column.class_section_id, column.period,
        _a_free_teacher(db, column.period), _any_subject(db),
    )
    cell = _load_cells(db, column.class_section_id)[(1, column.period)]

    dialog = build_cell_actions_dialog(
        FakePage(), db, RefreshBus(), column.class_section_id,
        1, column.period, cell, lambda *a: None,
    )

    assert "Turn back into extra periods…" in _button_labels(dialog)


def test_the_merge_dialog_offers_only_teachers_free_all_week(golden_timetable_db):
    from tests.test_ui_wiring import FakePage
    from timetable.ui.class_editor import build_merge_dialog
    from timetable.ui.refresh import RefreshBus

    db = golden_timetable_db
    column = _a_column(db)

    dialog = build_merge_dialog(
        FakePage(), db, RefreshBus(), column.class_section_id, column.period
    )

    teacher_dd = next(
        dd for dd in _dropdowns(dialog) if dd.label.startswith("Teacher")
    )
    offered = {int(option.key) for option in teacher_dd.options}
    assert offered == set(_free_all_week(db, column.period))
    # Everyone currently holding a day of this column is busy there, so none
    # of them may be offered as the teacher for the whole week.
    assert offered.isdisjoint({tid for tid, _ in column.holders})


def test_the_merge_dialog_warns_when_it_spends_the_last_extra(
    golden_timetable_db,
):
    from tests.test_ui_wiring import FakePage
    from timetable.ui.class_editor import build_merge_dialog
    from timetable.ui.refresh import RefreshBus

    db = golden_timetable_db
    column = _a_column(db)
    db.execute(
        "UPDATE class_sections SET capacity = 6, extras = 1 WHERE id = ?",
        (column.class_section_id,),
    )
    db.commit()

    dialog = build_merge_dialog(
        FakePage(), db, RefreshBus(), column.class_section_id, column.period
    )

    said = " ".join(
        c.value for c in _walk(dialog) if isinstance(getattr(c, "value", None), str)
    )
    assert "last extra period" in said


def test_cancelling_the_merge_dialog_writes_nothing(golden_timetable_db):
    from tests.test_ui_wiring import FakePage
    from timetable.ui.class_editor import build_merge_dialog
    from timetable.ui.refresh import RefreshBus

    db = golden_timetable_db
    column = _a_column(db)
    before_rows, before_counters = _rows(db), _all_counters(db)

    page = FakePage()
    dialog = build_merge_dialog(
        page, db, RefreshBus(), column.class_section_id, column.period
    )
    # Check first: the preview must not write either.
    next(c for c in dialog.actions if c.content == "Check").on_click(None)
    next(c for c in dialog.actions if c.content == "Cancel").on_click(None)

    assert _rows(db) == before_rows
    assert _all_counters(db) == before_counters


def test_applying_the_merge_writes_and_notifies_the_bus(golden_timetable_db):
    from tests.test_ui_wiring import FakePage
    from timetable.ui.class_editor import build_merge_dialog
    from timetable.ui.refresh import RefreshBus

    db = golden_timetable_db
    column = _a_column(db)
    bus = RefreshBus()
    rebuilt = []
    bus.subscribe(lambda: rebuilt.append(1))

    dialog = build_merge_dialog(
        FakePage(), db, bus, column.class_section_id, column.period
    )
    teacher_dd = next(
        dd for dd in _dropdowns(dialog) if dd.label.startswith("Teacher")
    )
    subject_dd = next(dd for dd in _dropdowns(dialog) if dd.label == "Subject")
    teacher_dd.value = teacher_dd.options[0].key
    subject_dd.value = subject_dd.options[0].key

    next(c for c in dialog.actions if c.content == "Merge the week").on_click(None)

    assert rebuilt, "the screen was not told to rebuild"
    kinds = db.execute(
        "SELECT DISTINCT slot_type FROM assignments "
        "WHERE class_section_id = ? AND period = ?",
        (column.class_section_id, column.period),
    ).fetchall()
    assert kinds == [("regular",)]


def test_the_merge_dialog_can_offer_a_subject_the_class_has_never_taught(
    golden_timetable_db,
):
    """The point of the whole feature: Computer Science is not in any primary
    class's derived subject set, so without the escape it could never be
    chosen for one."""
    from tests.test_ui_wiring import FakePage
    from timetable.db import ensure_seed_subjects
    from timetable.ui.class_editor import build_merge_dialog
    from timetable.ui.refresh import RefreshBus

    db = golden_timetable_db
    ensure_seed_subjects(db)
    db.commit()
    column = _a_column(db)

    dialog = build_merge_dialog(
        FakePage(), db, RefreshBus(), column.class_section_id, column.period
    )
    subject_dd = next(dd for dd in _dropdowns(dialog) if dd.label == "Subject")
    show_all = next(
        c for c in _walk(dialog) if getattr(c, "label", None) == "Show all subjects"
    )

    # Already offered, with nothing to tick: a dialog whose only purpose is
    # giving a class a subject it has never taught must not open filtered to
    # the subjects it already teaches.
    assert show_all.value is True
    assert "Computer Science" in {option.text for option in subject_dd.options}


def test_ticking_show_all_repaints_the_screen(golden_timetable_db):
    """The bug this test exists for: the first cut rewrote dropdown.options
    and told Flet nothing, so the tick changed the model and the user kept
    seeing the old list — indistinguishable from the feature not existing.
    Asserting on `.options` alone never caught it; only the repaint does."""
    from tests.test_ui_wiring import FakePage
    from timetable.ui.class_editor import build_fill_dialog
    from timetable.ui.refresh import RefreshBus

    db = golden_timetable_db
    column = _a_column(db)
    db.execute(
        "DELETE FROM assignments WHERE class_section_id = ? AND period = ? AND day = 1",
        (column.class_section_id, column.period),
    )
    db.commit()

    page = FakePage()
    dialog = build_fill_dialog(
        page, db, RefreshBus(), column.class_section_id, 1, column.period
    )
    show_all = next(
        c for c in _walk(dialog) if getattr(c, "label", None) == "Show all subjects"
    )
    before = page.update_count

    show_all.value = True
    show_all.on_change(None)

    assert page.update_count > before, (
        "the option list changed but nothing repainted — the checkbox is inert"
    )


def test_every_subject_picker_is_given_a_page_to_repaint(golden_timetable_db):
    """A picker built without `page` has a checkbox that cannot repaint. The
    six screens all have one, so all six must pass it."""
    from pathlib import Path
    import re

    root = Path(__file__).resolve().parent.parent
    for relative in (
        "timetable/ui/class_editor.py",
        "timetable/ui/cell_edit.py",
        "timetable/ui/open_slots.py",
        "timetable/ui/solver_screen.py",
        "timetable/ui/builder.py",
        "timetable/ui/assignment_picker.py",
    ):
        source = (root / relative).read_text(encoding="utf-8")
        calls = re.findall(r"subject_picker\((.*?)\n\s*\)", source, re.S)
        calls += re.findall(r"subject_picker\(([^\n]*?)\)", source)
        assert calls, f"{relative}: no subject_picker call found"
        for call in calls:
            assert "page=page" in call, (
                f"{relative}: a subject_picker was built without page= — its "
                f"checkbox would be inert"
            )


def test_every_class_filtered_picker_ships_its_escape():
    """FEAT-096 §4.1 specified this checkbox and it was never built, which
    left the filter a cage. A screen that filters must also offer the way
    out."""
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    for relative in (
        "timetable/ui/class_editor.py",
        "timetable/ui/cell_edit.py",
        "timetable/ui/open_slots.py",
        "timetable/ui/solver_screen.py",
        "timetable/ui/builder.py",
        "timetable/ui/assignment_picker.py",
    ):
        source = (root / relative).read_text(encoding="utf-8")
        assert "subject_picker(" in source, f"{relative} still filters with no escape"


def test_the_escape_checkbox_uses_an_event_flet_actually_has():
    """CLAUDE.md §8: ft.Checkbox has on_change, ft.Dropdown does not. Getting
    this wrong creates an inert attribute that nothing ever calls."""
    import flet as ft

    from timetable.ui.pickers import subject_picker
    from timetable.db import reseed_for_test

    conn = reseed_for_test()
    try:
        dropdown, checkbox = subject_picker(conn, class_section_id=None)
    finally:
        conn.close()

    assert "on_change" in type(checkbox).__dataclass_fields__
    assert checkbox.on_change is not None
    assert isinstance(dropdown, ft.Dropdown)
    assert dropdown.on_select is None
