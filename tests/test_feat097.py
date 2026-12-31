"""RED-phase tests for FEAT-097 — rollback and action history.

Nothing here exists yet; imports are function-local so each test fails on its
own terms.

The design decision these pin is that recording happens in SQLite TRIGGERS, not
in a helper called beside every write. Recon found 27 write statements across
three modules, and a call-site helper is correct only while every author
remembers — a history that is silently 90% complete is worse than none, because
it looks complete. So the first section writes to `assignments` by raw SQL that
has never heard of this feature, and asserts it was recorded anyway.
"""

import pytest

from tests.test_resolver import put_column  # noqa: F401

ASSIGNMENT_COLUMNS = (
    "id, teacher_id, class_section_id, day, period, slot_type, subject_id, "
    "custom_subject, custom_short, group_type, block_id"
)


def _rows(db):
    return db.execute(
        f"SELECT {ASSIGNMENT_COLUMNS} FROM assignments ORDER BY id"
    ).fetchall()


def _steps(db):
    return db.execute(
        "SELECT id, action_id, op, assignment_id, before_row, after_row "
        "FROM action_step ORDER BY id"
    ).fetchall()


def _an_assignment(db):
    put_column(db, 9, 4, 7, 11)
    db.commit()
    return db.execute(
        "SELECT id FROM assignments ORDER BY id LIMIT 1"
    ).fetchone()[0]


# ---------------------------------------------------------------------------
# 1. The triggers record every write, including ones nothing opted into
# ---------------------------------------------------------------------------


def test_an_insert_is_captured_with_its_whole_row(db):
    import json

    put_column(db, 9, 4, 7, 11)
    db.commit()

    steps = _steps(db)
    assert len(steps) == 5, "one step per inserted row"
    assert {s[2] for s in steps} == {"insert"}
    first = json.loads(steps[0][5])
    assert first["class_section_id"] == 9 and first["period"] == 4
    assert steps[0][4] is None, "an insert has no before image"


def test_an_update_captures_both_images(db):
    import json

    assignment_id = _an_assignment(db)

    db.execute("UPDATE assignments SET period = 6 WHERE id = ?", (assignment_id,))
    db.commit()

    step = _steps(db)[-1]
    assert step[2] == "update"
    assert json.loads(step[4])["period"] == 4, "the before image is wrong"
    assert json.loads(step[5])["period"] == 6, "the after image is wrong"


def test_a_delete_captures_the_row_it_removed(db):
    import json

    assignment_id = _an_assignment(db)

    db.execute("DELETE FROM assignments WHERE id = ?", (assignment_id,))
    db.commit()

    step = _steps(db)[-1]
    assert step[2] == "delete"
    assert json.loads(step[4])["id"] == assignment_id
    assert step[5] is None, "a delete has no after image"


def test_a_write_nothing_opted_into_is_still_recorded(db):
    """The whole point of using triggers. This SQL has never heard of the
    history, and the history hears about it anyway."""
    put_column(db, 9, 4, 7, 11)
    db.commit()

    assert _steps(db), "a raw write went unrecorded"
    assert all(s[1] is None for s in _steps(db)), (
        "a write outside any action should be recorded as untracked"
    )


def test_every_assignment_column_is_captured(db):
    """Reversing a DELETE means re-inserting the entire row, id included."""
    import json

    _an_assignment(db)

    after = json.loads(_steps(db)[0][5])
    for column in ASSIGNMENT_COLUMNS.split(", "):
        assert column in after, f"{column} is missing from the row image"


# ---------------------------------------------------------------------------
# 2. The migration
# ---------------------------------------------------------------------------


def test_a_fresh_database_is_at_version_two(db):
    assert db.execute("PRAGMA user_version").fetchone()[0] == 2


def test_the_migration_is_idempotent(db):
    from timetable.db import ensure_action_log

    before = db.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()[0]
    ensure_action_log(db)
    ensure_action_log(db)

    assert db.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()[0] == before
    assert db.execute("PRAGMA user_version").fetchone()[0] == 2


def test_migrating_an_old_database_keeps_every_row(tmp_path):
    """The live database is at version 1 with 630 periods in it. Upgrading it
    must not move one."""
    import sqlite3

    from timetable.db import ensure_action_log

    path = tmp_path / "v1.db"
    old = sqlite3.connect(path)
    old.executescript(
        "CREATE TABLE assignments (id INTEGER PRIMARY KEY, teacher_id INTEGER, "
        "class_section_id INTEGER, day INTEGER, period INTEGER, slot_type TEXT, "
        "subject_id INTEGER, custom_subject TEXT, custom_short TEXT, "
        "group_type TEXT, block_id INTEGER);"
    )
    for i in range(1, 21):
        old.execute(
            "INSERT INTO assignments (id, teacher_id, class_section_id, day, "
            "period, slot_type, group_type) VALUES (?, 1, 1, 1, ?, 'regular', 'single')",
            (i, i % 7 + 1),
        )
    old.execute("PRAGMA user_version = 1")
    old.commit()
    before = old.execute(f"SELECT {ASSIGNMENT_COLUMNS} FROM assignments").fetchall()

    ensure_action_log(old)

    assert old.execute("PRAGMA user_version").fetchone()[0] == 2
    assert (
        old.execute(f"SELECT {ASSIGNMENT_COLUMNS} FROM assignments").fetchall()
        == before
    ), "the migration moved a period"


def test_a_failing_migration_leaves_version_one(tmp_path, monkeypatch):
    """Rollback-on-failure: either the upgrade happens or the database is
    exactly as it was."""
    import sqlite3

    from timetable import db as db_module

    path = tmp_path / "v1.db"
    old = sqlite3.connect(path)
    old.execute("CREATE TABLE assignments (id INTEGER PRIMARY KEY)")
    old.execute("PRAGMA user_version = 1")
    old.commit()

    monkeypatch.setattr(
        db_module, "ACTION_TRIGGER_SQL", "CREATE TRIGGER this is not valid sql;"
    )
    with pytest.raises(sqlite3.Error):
        db_module.ensure_action_log(old)

    assert old.execute("PRAGMA user_version").fetchone()[0] == 1
    names = {
        r[0] for r in old.execute("SELECT name FROM sqlite_master").fetchall()
    }
    assert "action_log" not in names, "a failed migration left tables behind"


def test_the_recording_pointer_starts_clean(db):
    row = db.execute(
        "SELECT action_id, suppressed FROM action_recording WHERE id = 1"
    ).fetchone()
    assert row == (None, 0)


def test_suppression_stops_recording(db):
    """A rollback must not record itself, or the stack grows with every undo."""
    db.execute("UPDATE action_recording SET suppressed = 1 WHERE id = 1")
    put_column(db, 9, 4, 7, 11)
    db.commit()

    assert _steps(db) == [], "a write was recorded while recording was suppressed"


# ---------------------------------------------------------------------------
# 3. One action, rolled back whole
# ---------------------------------------------------------------------------


def test_a_block_of_writes_becomes_one_action(db):
    from timetable.operations import list_actions, recorded_action

    with recorded_action(db, "Added a period"):
        put_column(db, 9, 4, 7, 11)
    db.commit()

    actions = list_actions(db)
    assert len(actions) == 1, "five rows produced more than one history entry"
    assert actions[0].description == "Added a period"
    assert actions[0].step_count == 5


def test_nesting_joins_the_action_already_open(db):
    """The user's own example: a plan that shuffled a slot in 3 steps appears
    in history as ONE action."""
    from timetable.operations import list_actions, recorded_action

    with recorded_action(db, "Outer"):
        put_column(db, 9, 4, 7, 11)
        with recorded_action(db, "Inner"):
            put_column(db, 9, 5, 8, 12)
    db.commit()

    actions = list_actions(db)
    assert len(actions) == 1, "a nested action started a second history entry"
    assert actions[0].description == "Outer"
    assert actions[0].step_count == 10


def test_rolling_back_restores_every_column(db):
    from timetable.operations import recorded_action, rollback_last_action

    put_column(db, 9, 4, 7, 11)
    db.commit()
    before = _rows(db)

    with recorded_action(db, "A change"):
        db.execute("UPDATE assignments SET period = 6, teacher_id = 8")
    db.commit()
    assert _rows(db) != before

    rollback_last_action(db)

    assert _rows(db) == before, "rollback did not restore the rows exactly"


def test_rolling_back_an_insert_removes_it(db):
    from timetable.operations import recorded_action, rollback_last_action

    before = _rows(db)
    with recorded_action(db, "Added"):
        put_column(db, 9, 4, 7, 11)
    db.commit()

    rollback_last_action(db)

    assert _rows(db) == before


def test_rolling_back_a_delete_restores_the_row_with_its_id(db):
    """A restored row must keep its id, or every reference to it dangles."""
    from timetable.operations import recorded_action, rollback_last_action

    put_column(db, 9, 4, 7, 11)
    db.commit()
    before = _rows(db)

    with recorded_action(db, "Deleted"):
        db.execute("DELETE FROM assignments")
    db.commit()
    assert _rows(db) == []

    rollback_last_action(db)

    assert _rows(db) == before, "ids or columns were not restored exactly"


def test_a_rollback_is_not_itself_an_action(db):
    """Otherwise the stack grows with every undo."""
    from timetable.operations import list_actions, recorded_action, rollback_last_action

    with recorded_action(db, "A change"):
        put_column(db, 9, 4, 7, 11)
    db.commit()

    rollback_last_action(db)

    assert len(list_actions(db)) == 1, "the rollback recorded itself"
    assert list_actions(db)[0].undone is True


def test_only_the_top_action_can_be_rolled_back(db):
    """Strict LIFO — the capability deliberately given up (D2)."""
    from timetable.operations import list_actions, recorded_action

    for n in range(3):
        with recorded_action(db, f"Change {n}"):
            put_column(db, 9, n + 1, 7, 11)
        db.commit()

    actions = list_actions(db)
    assert [a.description for a in actions] == ["Change 2", "Change 1", "Change 0"]
    assert [a.is_top for a in actions] == [True, False, False]


def test_popping_exposes_the_next_action(db):
    from timetable.operations import list_actions, recorded_action, rollback_last_action

    for n in range(2):
        with recorded_action(db, f"Change {n}"):
            put_column(db, 9, n + 1, 7, 11)
        db.commit()

    rollback_last_action(db)

    top = [a for a in list_actions(db) if a.is_top]
    assert len(top) == 1 and top[0].description == "Change 0"


def test_rolling_back_with_nothing_to_roll_back_is_refused(db):
    from timetable.operations import rollback_last_action

    with pytest.raises(ValueError):
        rollback_last_action(db)


def test_an_untracked_write_blocks_the_next_rollback(db):
    """A LIFO pop asserts the database returns to a previously valid state.
    That is false the moment anything writes outside an action, so the history
    says so instead of restoring the wrong thing."""
    from timetable.operations import (
        recorded_action,
        rollback_blocked_reason,
        rollback_last_action,
    )

    with recorded_action(db, "A tracked change"):
        put_column(db, 9, 4, 7, 11)
    db.commit()
    assert rollback_blocked_reason(db) is None

    put_column(db, 9, 5, 8, 12)  # nobody opened an action
    db.commit()

    assert rollback_blocked_reason(db) is not None
    with pytest.raises(ValueError):
        rollback_last_action(db)


def test_a_failed_block_leaves_no_action_and_no_change(db):
    from timetable.operations import list_actions, recorded_action

    before = _rows(db)
    with pytest.raises(RuntimeError):
        with recorded_action(db, "Doomed"):
            put_column(db, 9, 4, 7, 11)
            raise RuntimeError("boom")

    assert list_actions(db) == [], "a failed action was left in the history"
    assert _rows(db) == before, "a failed action left its writes behind"


def test_a_rolled_back_action_cannot_be_rolled_back_twice(db):
    from timetable.operations import recorded_action, rollback_last_action

    with recorded_action(db, "Once"):
        put_column(db, 9, 4, 7, 11)
    db.commit()
    rollback_last_action(db)

    with pytest.raises(ValueError):
        rollback_last_action(db)


def test_pruning_keeps_the_history_bounded(db):
    from timetable.operations import list_actions, prune_actions, recorded_action

    for n in range(8):
        with recorded_action(db, f"Change {n}"):
            db.execute(
                "INSERT INTO assignments (teacher_id, class_section_id, day, "
                "period, slot_type, subject_id, group_type) "
                "VALUES (7, 9, 1, ?, 'regular', 11, 'single')",
                (n % 7 + 1,),
            )
        db.commit()

    prune_actions(db, keep=3)

    assert len(list_actions(db)) == 3
    assert db.execute(
        "SELECT COUNT(*) FROM action_step WHERE action_id NOT IN "
        "(SELECT id FROM action_log)"
    ).fetchone()[0] == 0, "pruning orphaned step rows"


# ---------------------------------------------------------------------------
# 4. The rollback control
# ---------------------------------------------------------------------------


def _history(db):
    from tests.test_ui_wiring import FakePage
    from timetable.ui.history import build_history_dialog
    from timetable.ui.refresh import RefreshBus

    page = FakePage()
    bus = RefreshBus()
    return page, bus, build_history_dialog(page, db, bus)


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


def _rollback_buttons(dialog):
    return [c for c in _walk(dialog) if getattr(c, "content", None) == "Roll back"]


def _shown(dialog):
    return " | ".join(
        c.value for c in _walk(dialog) if isinstance(getattr(c, "value", None), str)
    )


def test_the_history_screen_lists_actions_not_steps(db):
    from timetable.operations import recorded_action

    with recorded_action(db, "Moved a period across the week"):
        put_column(db, 9, 4, 7, 11)
    db.commit()

    _page, _bus, dialog = _history(db)

    assert "Moved a period across the week" in _shown(dialog)


def test_only_the_top_action_offers_a_rollback_button(db):
    """Strict LIFO, on screen. If every entry is rollable, D2 was not built."""
    from timetable.operations import recorded_action

    for n in range(3):
        with recorded_action(db, f"Change {n}"):
            put_column(db, 9, n + 1, 7, 11)
        db.commit()

    _page, _bus, dialog = _history(db)
    enabled = [b for b in _rollback_buttons(dialog) if not b.disabled]

    assert len(enabled) == 1, "more than one action offered a rollback"


def test_pressing_roll_back_reverts_and_refreshes(db):
    from timetable.operations import recorded_action

    put_column(db, 9, 4, 7, 11)
    db.commit()
    before = _rows(db)
    with recorded_action(db, "A change"):
        db.execute("UPDATE assignments SET period = 6")
    db.commit()

    _page, bus, dialog = _history(db)
    notified: list = []
    bus.subscribe(lambda: notified.append(1))
    next(b for b in _rollback_buttons(dialog) if not b.disabled).on_click(None)

    assert _rows(db) == before, "the rollback did not revert the change"
    assert notified, "the rollback did not refresh the other screens"


def test_the_screen_says_why_a_rollback_is_blocked(db):
    from timetable.operations import recorded_action

    with recorded_action(db, "A tracked change"):
        put_column(db, 9, 4, 7, 11)
    db.commit()
    put_column(db, 9, 5, 8, 12)  # untracked
    db.commit()

    _page, _bus, dialog = _history(db)

    assert "outside the history" in _shown(dialog), (
        "the screen hid the reason a rollback is unsafe"
    )
    assert not [b for b in _rollback_buttons(dialog) if not b.disabled]


def test_an_empty_history_says_so(db):
    _page, _bus, dialog = _history(db)

    assert "no" in _shown(dialog).lower()
    assert _rollback_buttons(dialog) == []


# ---------------------------------------------------------------------------
# 5. Every mutation joins the history
# ---------------------------------------------------------------------------

# Verbs that write to `assignments` without opening an action, each with the
# reason. Anything NOT here must be wrapped, or its changes are untracked and
# will block the next rollback.
_ALLOWED_UNWRAPPED = {
    # Reverses an action; suppresses recording on purpose (§4.2).
    "rollback_last_action",
    # Stage into an open transaction that the caller rolls back or commits;
    # their step rows travel with it.
    "preview_reassign",
    "preview_reassign_all",
    "preview_update_teacher",
    "preview_unassign_column",
    "preview_move_block",
    "approve_next_step",
    "step_back",
    "resolve_displaced_slot",
    "start_move",
    "auto_place_weekly",
}


def _collect_unwrapped(ast, tree, source, missing):
    """Append every verb in `tree` that writes to assignments and commits
    without opening an action."""
    for node in tree.body:
        if not isinstance(node, ast.FunctionDef) or node.name.startswith("_"):
            continue
        if node.name in _ALLOWED_UNWRAPPED:
            continue
        body = ast.dump(node)
        writes = "assignments SET" in source[node.lineno : node.end_lineno] or any(
            isinstance(n, ast.Constant)
            and isinstance(n.value, str)
            and (
                "INSERT INTO assignments" in n.value
                or "UPDATE assignments" in n.value
                or "DELETE FROM assignments" in n.value
            )
            for n in ast.walk(node)
        )
        commits = "attr='commit'" in body
        wrapped = "recorded_action" in body or "records" in ast.dump(
            ast.Module(body=node.decorator_list, type_ignores=[])
        )
        if writes and commits and not wrapped:
            missing.append(node.name)


def test_every_committing_verb_opens_an_action():
    """A history that covers most writes is worse than none, because it looks
    complete. This is what stops a new mutation path from being added without
    one."""
    import ast
    import pathlib

    # importer.py as well as operations.py: FEAT-097 §5.1 asks for the sweep
    # across both, and apply_timetable_import went unwrapped for exactly as
    # long as this test only looked at one file.
    missing = []
    for module in ("timetable/operations.py", "timetable/importer.py"):
        source = pathlib.Path(module).read_text(encoding="utf-8")
        _collect_unwrapped(ast, ast.parse(source), source, missing)

    assert not missing, (
        "These verbs write to assignments and commit without opening an "
        f"action, so their changes would be untracked: {missing}"
    )


def test_a_wrapped_verb_produces_one_entry_and_reverts_whole(db):
    from timetable.operations import (
        list_actions,
        remove_assignment,
        rollback_last_action,
    )

    put_column(db, 9, 4, 7, 11)
    db.commit()
    before = _rows(db)
    assignment_id = before[0][0]

    remove_assignment(db, assignment_id)

    assert len(list_actions(db)) == 1, "one verb produced more than one entry"
    rollback_last_action(db)
    assert _rows(db) == before


def test_committing_a_plan_is_one_entry_covering_every_row(db):
    """The requirement's own example, measured: a multi-step plan appears as
    ONE action, and rolling it back reverts all of its steps."""
    from timetable.operations import (
        approve_next_step,
        commit_plan,
        list_actions,
        open_plan_session,
        rollback_last_action,
    )
    from timetable.resolver import find_resolution_plans

    for period, teacher in enumerate([1, 2, 3, 4, 5, 6, 7], start=1):
        put_column(db, 9, period, teacher, 11)
    db.commit()
    before = _rows(db)

    plans = find_resolution_plans(db, 9, 2, 4)
    assert plans, "no plan to test with"
    plan = plans[0]

    session = open_plan_session(db, plan)
    for _ in list(plan.steps):
        approve_next_step(session)
    commit_plan(session, description="Moved a period")

    actions = list_actions(db)
    assert len(actions) == 1, "a multi-step plan produced more than one entry"
    assert actions[0].step_count == len(plan.steps) * 5, (
        "the entry does not cover every row the plan touched"
    )

    rollback_last_action(db)
    assert _rows(db) == before, "rolling back the plan did not revert every step"


def test_the_old_journal_is_no_longer_written(db):
    """change_log is superseded. Both production databases had zero rows in
    it, so nothing is lost — but it must not keep accumulating either."""
    from timetable.operations import remove_assignment

    put_column(db, 9, 4, 7, 11)
    db.commit()
    remove_assignment(db, _rows(db)[0][0])

    assert db.execute("SELECT COUNT(*) FROM change_log").fetchone()[0] == 0


# ---------------------------------------------------------------------------
# 6. Action boundaries survive a preview's rollback (the two-gestures-one-entry
#    bug). Every test above commits AFTER the `with` block, which flushes
#    close_action's reset. Production does the opposite — each verb commits
#    INSIDE the block — so these drive the real sequence instead.
# ---------------------------------------------------------------------------


def _two_edits_through_the_cell_dialog(db):
    """What the Edit-cell dialog actually does, twice: a preview (which rolls
    back) and then the commit verb. `preview_reassign`'s rollback is the step
    that used to resurrect the previous action's id."""
    from timetable.operations import preview_reassign, reassign

    ids = []
    for period in (4, 5):
        put_column(db, 9, period, 7, 11)
        db.commit()
        ids.append(
            db.execute(
                "SELECT id FROM assignments WHERE class_section_id = 9 AND "
                "period = ? ORDER BY id LIMIT 1",
                (period,),
            ).fetchone()[0]
        )

    for assignment_id in ids:
        preview_reassign(db, assignment_id, custom_short="X")
        reassign(db, assignment_id, custom_short="X")
    return ids


def test_two_gestures_after_a_preview_are_two_actions(db):
    """The user's report: two edits, then one Roll back, reverted both.

    close_action's reset was written but never committed, so a preview's
    db.rollback() restored the pointer to the action just closed and the next
    verb joined it.
    """
    from timetable.operations import list_actions

    _two_edits_through_the_cell_dialog(db)

    edits = [a for a in list_actions(db) if "period's teacher" in a.description]
    assert len(edits) == 2, (
        "two separate edits collapsed into one history entry, so one Roll back "
        "would undo both"
    )


def test_rolling_back_one_edit_leaves_the_other(db):
    from timetable.operations import rollback_last_action

    first, second = _two_edits_through_the_cell_dialog(db)

    rollback_last_action(db)

    def short(assignment_id):
        return db.execute(
            "SELECT custom_short FROM assignments WHERE id = ?", (assignment_id,)
        ).fetchone()[0]

    assert short(second) is None, "the newest edit was not undone"
    assert short(first) == "X", "the older edit was undone too"


def test_a_bare_rollback_between_verbs_does_not_merge_them(db):
    """The narrowest statement of the same defect, with no preview involved:
    any rollback at all used to re-open the action that had just closed."""
    from timetable.operations import list_actions, recorded_action

    with recorded_action(db, "First"):
        put_column(db, 9, 4, 7, 11)
        db.commit()  # as every wrapped verb does, INSIDE the block

    db.rollback()

    with recorded_action(db, "Second"):
        put_column(db, 9, 5, 8, 12)
        db.commit()

    assert [a.description for a in list_actions(db)] == ["Second", "First"]


def test_placing_a_period_is_one_action_and_does_not_block_rollback(db):
    from timetable.operations import (
        list_actions,
        place_assignment,
        rollback_blocked_reason,
    )

    place_assignment(db, 9, 1, 4, 7, 11)

    actions = list_actions(db)
    assert actions[0].description == "Added a period"
    assert rollback_blocked_reason(db) is None, (
        "an unwrapped place_assignment leaves an untracked write that disables "
        "every Roll back button from then on"
    )
