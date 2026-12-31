"""Mutation layer — transactional preview + commit verbs (CLAUDE.md law 4.3).

Pure functions: sqlite3.Connection in, values out. No Flet imports (CLAUDE.md
law 4.2). Every mutation follows one of two shapes (docs/specs/FEAT-040.md
§2.2): a preview_* function stages, validates, then rolls back
unconditionally; a commit verb stages the identical change then commits,
never calling validate() on its own. See docs/specs/FEAT-040.md for the
PendingSession primitive every other P4 feature builds on.
"""

from __future__ import annotations

import json
import sqlite3
from functools import wraps
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Literal, Optional

from timetable.validation import run_all_validations
from timetable.models import SENTINEL_TEACHER_ID, Violation
# The resolver owns the one definition of how a step is applied and undone
# (stage_step / revert_step). Importing it here rather than re-implementing
# the dispatch is what keeps the validation gate, the step-by-step approval
# and the undo journal from drifting apart. resolver imports only models and
# validation, so this adds no cycle.
from timetable.resolver import revert_step, stage_step
from timetable.views import DAYS, PERIODS


# ---------------------------------------------------------------------------
# FEAT-097 — the action history
# ---------------------------------------------------------------------------

_ASSIGNMENT_COLUMNS = (
    "id",
    "teacher_id",
    "class_section_id",
    "day",
    "period",
    "slot_type",
    "subject_id",
    "custom_subject",
    "custom_short",
    "group_type",
    "block_id",
)


@dataclass(frozen=True)
class ActionRecord:
    """One entry in the history — a whole action, not one of its steps."""

    action_id: int
    description: str
    committed_at: str
    step_count: int
    undone: bool
    is_top: bool


def _history_available(db: sqlite3.Connection) -> bool:
    """Whether this database has been migrated to schema version 2.

    A database without the history tables must still be fully usable — every
    verb keeps working, it simply records nothing. Crashing every mutation on
    an unmigrated database would be a far worse failure than having no history.
    """
    return (
        db.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' "
            "AND name = 'action_recording'"
        ).fetchone()
        is not None
    )


def _recording_state(db: sqlite3.Connection) -> tuple:
    if not _history_available(db):
        return (None, 0)
    return db.execute(
        "SELECT action_id, suppressed FROM action_recording WHERE id = 1"
    ).fetchone() or (None, 0)


def open_action(db: sqlite3.Connection, description: str) -> Optional[int]:
    """Begin an action that outlives one function call.

    A plan session stages its steps across several `approve_next_step` calls
    and only then commits, so the action has to be open from the first step to
    the last — otherwise those rows land as *untracked* and the plan's own
    history entry ends up empty. Returns None if an action is already open, so
    the caller knows not to close it.
    """
    if not _history_available(db):
        return None
    open_id, _suppressed = _recording_state(db)
    if open_id is not None:
        return None
    cursor = db.execute(
        "INSERT INTO action_log (description, committed_at) VALUES (?, ?)",
        (description, datetime.now().isoformat(timespec="seconds")),
    )
    action_id = cursor.lastrowid
    db.execute(
        "UPDATE action_recording SET action_id = ? WHERE id = 1", (action_id,)
    )
    return action_id


def close_action(db: sqlite3.Connection) -> None:
    """End the open action. Safe to call when none is open, and on a database
    that has no history tables.

    The reset is COMMITTED, and it has to be. Every wrapped verb commits inside
    its own `recorded_action` block, so the last committed value of
    `action_id` is the action's own id; leaving the NULL pending meant the next
    `db.rollback()` — and a preview rolls back on every dropdown change — put
    the closed action's id back. `open_action` then saw one already open and the
    next gesture JOINED it, so two edits became one history entry and a single
    correct LIFO pop reversed both. Recording state is per-connection
    bookkeeping, not part of the caller's edit, so it does not belong in the
    caller's transaction.
    """
    if _history_available(db):
        db.execute("UPDATE action_recording SET action_id = NULL WHERE id = 1")
        # Safe against the failure path too: `recorded_action` rolls back
        # BEFORE calling this, so the action row and its steps are already gone
        # and this commit lands on the pointer alone.
        db.commit()


@contextmanager
def recorded_action(db: sqlite3.Connection, description: str):
    """docs/specs/FEAT-097.md §4. Everything written to `assignments` inside
    this block becomes ONE entry in the history.

    Re-entrant on purpose. The requirement's own example — "a plan that
    shuffled a slot in 3 steps appears in history as ONE action" — is nesting:
    `commit_plan` approves several steps of five rows each, and `remove_teacher`
    orphans rows while touching two other tables. A nested use joins the action
    already open, so no verb has to know whether it is the outermost.

    The action row, its steps and the change itself are written in the caller's
    transaction, so they are atomic together — and a preview that rolls back
    discards its own history entry with it. The one thing committed here is the
    "which action is open" pointer, on the way out; `close_action` says why.
    """
    action_id = open_action(db, description)
    if action_id is None:
        yield _recording_state(db)[0]  # already inside an action; join it
        return
    try:
        yield action_id
    except Exception:
        db.rollback()
        raise
    finally:
        close_action(db)


def records(description: str, db_from=None):
    """Mark a verb as one history action.

    A decorator rather than a `with` block around each body: it is one line per
    verb instead of re-indenting eighteen functions, and it keeps the
    description next to the verb's name where a reader looks for it.

    `db_from` extracts the connection when it is not the first argument —
    `commit_plan` and `commit_move_session` take a session object instead.
    """

    def wrap(function):
        @wraps(function)
        def inner(*args, **kwargs):
            db = db_from(args) if db_from else args[0]
            with recorded_action(db, description):
                return function(*args, **kwargs)

        return inner

    return wrap


def list_actions(db: sqlite3.Connection, limit: int = 50) -> list[ActionRecord]:
    """Newest first. `is_top` marks the only one a strict-LIFO stack will pop."""
    rows = db.execute(
        "SELECT a.id, a.description, a.committed_at, a.undone_at, "
        "       (SELECT COUNT(*) FROM action_step s WHERE s.action_id = a.id) "
        "FROM action_log a ORDER BY a.id DESC LIMIT ?",
        (limit,),
    ).fetchall()
    top = _top_action_id(db)
    return [
        ActionRecord(
            action_id=action_id,
            description=description,
            committed_at=committed_at,
            step_count=step_count,
            undone=undone_at is not None,
            is_top=action_id == top,
        )
        for action_id, description, committed_at, undone_at, step_count in rows
    ]


def _top_action_id(db: sqlite3.Connection) -> Optional[int]:
    row = db.execute(
        "SELECT id FROM action_log WHERE undone_at IS NULL ORDER BY id DESC LIMIT 1"
    ).fetchone()
    return row[0] if row else None


def rollback_blocked_reason(db: sqlite3.Connection) -> Optional[str]:
    """Why the top action cannot be rolled back, or None.

    A LIFO pop asserts something strong — that it returns the database to a
    state which was previously valid. That assertion is false the moment
    anything writes outside an action, so those writes are counted here and the
    history says so out loud rather than restoring the wrong thing.
    """
    action_id = _top_action_id(db)
    if action_id is None:
        return "There is nothing left to roll back."
    highest = db.execute(
        "SELECT MAX(id) FROM action_step WHERE action_id = ?", (action_id,)
    ).fetchone()[0]
    untracked = db.execute(
        "SELECT COUNT(*) FROM action_step WHERE action_id IS NULL AND id > ?",
        (highest or 0,),
    ).fetchone()[0]
    # Capacity steps (FEAT-100) carry their own id sequence, so they need their
    # own floor. Most actions write none, which is why the floor is the newest
    # capacity step belonging to this action *or any earlier one* rather than
    # this action's own MAX — the latter is NULL for nearly every action and
    # would count writes that happened long before it.
    highest_capacity = db.execute(
        "SELECT MAX(id) FROM action_capacity_step "
        "WHERE action_id IS NOT NULL AND action_id <= ?",
        (action_id,),
    ).fetchone()[0]
    untracked += db.execute(
        "SELECT COUNT(*) FROM action_capacity_step "
        "WHERE action_id IS NULL AND id > ?",
        (highest_capacity or 0,),
    ).fetchone()[0]
    if untracked:
        return (
            f"{untracked} change(s) were made outside the history since this "
            f"action, so rolling it back could not restore a known-good state."
        )
    return None


def rollback_last_action(db: sqlite3.Connection) -> int:
    """docs/specs/FEAT-097.md §4.2. Reverse every step of the newest action
    that has not been undone — or none of them.

    One transaction, so all-or-nothing is structural rather than careful.
    Recording is suppressed throughout: a reversal that recorded itself would
    grow the stack with every undo, and one that recorded as *untracked* would
    block the next rollback.
    """
    reason = rollback_blocked_reason(db)
    if reason is not None:
        raise ValueError(reason)
    action_id = _top_action_id(db)

    steps = db.execute(
        "SELECT op, assignment_id, before_row FROM action_step "
        "WHERE action_id = ? ORDER BY id DESC",
        (action_id,),
    ).fetchall()
    capacity_steps = db.execute(
        "SELECT class_section_id, before_capacity, before_extras "
        "FROM action_capacity_step WHERE action_id = ? ORDER BY id DESC",
        (action_id,),
    ).fetchall()
    block_steps = db.execute(
        "SELECT op, block_id, before_row FROM action_block_step "
        "WHERE action_id = ? ORDER BY id DESC",
        (action_id,),
    ).fetchall()

    db.execute("UPDATE action_recording SET suppressed = 1 WHERE id = 1")
    try:
        for op, assignment_id, before_row in steps:
            if op == "insert":
                db.execute(
                    "DELETE FROM assignments WHERE id = ?", (assignment_id,)
                )
                continue
            before = json.loads(before_row)
            if op == "delete":
                # The id is restored too: anything referring to this row would
                # otherwise dangle.
                columns = ", ".join(_ASSIGNMENT_COLUMNS)
                marks = ", ".join("?" * len(_ASSIGNMENT_COLUMNS))
                db.execute(
                    f"INSERT INTO assignments ({columns}) VALUES ({marks})",
                    tuple(before[c] for c in _ASSIGNMENT_COLUMNS),
                )
                continue
            sets = ", ".join(f"{c} = ?" for c in _ASSIGNMENT_COLUMNS if c != "id")
            db.execute(
                f"UPDATE assignments SET {sets} WHERE id = ?",
                tuple(before[c] for c in _ASSIGNMENT_COLUMNS if c != "id")
                + (assignment_id,),
            )
        # After the rows, so a merge's five slots and its class-section
        # counters are restored in one transaction: either both halves come
        # back or neither does, and conservation is never briefly wrong.
        for section_id, before_capacity, before_extras in capacity_steps:
            db.execute(
                "UPDATE class_sections SET capacity = ?, extras = ? WHERE id = ?",
                (before_capacity, before_extras, section_id),
            )
        # Also after the rows: a block created by this action is still
        # referenced by its rows until they are reverted, and the foreign key
        # is RESTRICT (FEAT-102).
        for op, block_id, before_row in block_steps:
            if op == "insert":
                db.execute("DELETE FROM elective_blocks WHERE id = ?", (block_id,))
                continue
            before = json.loads(before_row)
            db.execute(
                f"UPDATE elective_blocks SET {', '.join(f'{c} = ?' for c in before)} "
                "WHERE id = ?",
                (*before.values(), block_id),
            )
        db.execute(
            "UPDATE action_log SET undone_at = ? WHERE id = ?",
            (datetime.now().isoformat(timespec="seconds"), action_id),
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.execute("UPDATE action_recording SET suppressed = 0 WHERE id = 1")
        db.commit()
    return action_id


def prune_actions(db: sqlite3.Connection, keep: int = 50) -> int:
    """Keep the history bounded. A full import writes ~1260 step rows, so
    unbounded this grows forever. Pruned actions are below a LIFO stack's reach
    anyway, so nothing reachable is lost. Returns how many were removed."""
    doomed = [
        row[0]
        for row in db.execute(
            "SELECT id FROM action_log ORDER BY id DESC LIMIT -1 OFFSET ?",
            (keep,),
        )
    ]
    if not doomed:
        return 0
    marks = ", ".join("?" * len(doomed))
    db.execute(f"DELETE FROM action_step WHERE action_id IN ({marks})", doomed)
    db.execute(f"DELETE FROM action_log WHERE id IN ({marks})", doomed)
    db.commit()
    return len(doomed)


@dataclass
class PendingSession:
    """docs/specs/FEAT-040.md §2.1. Wraps one open, uncommitted SQL
    transaction on db. Tracks every assignment_id touched so far (order
    preserved, duplicates kept) for cancel/highlight purposes. Exactly one
    PendingSession may be open per connection at a time (CLAUDE.md §1:
    single-user, single-connection desktop app).
    """

    db: sqlite3.Connection
    touched_ids: list[int] = field(default_factory=list)
    _closed: bool = False

    def stage(self, assignment_id: int, **fields) -> None:
        """Apply fields to the assignments row identified by assignment_id,
        inside this session's still-open transaction. No field-name
        allowlist here -- which fields are legal to change is each calling
        feature's own concern. Raises ValueError if the session is already
        closed or if assignment_id does not exist; neither error closes the
        session.
        """
        if self._closed:
            raise ValueError("Cannot stage on a closed PendingSession")
        row = self.db.execute(
            "SELECT id FROM assignments WHERE id = ?", (assignment_id,)
        ).fetchone()
        if row is None:
            raise ValueError(f"No assignment with id={assignment_id}")
        if fields:
            set_clause = ", ".join(f"{name} = ?" for name in fields)
            self.db.execute(
                f"UPDATE assignments SET {set_clause} WHERE id = ?",
                (*fields.values(), assignment_id),
            )
        self.touched_ids.append(assignment_id)

    def validate(self) -> list[Violation]:
        """Runs the full, real validation suite against the session's
        current staged state. Callable any number of times -- does not
        close the session, does not commit or roll back.
        """
        if self._closed:
            raise ValueError("Cannot validate a closed PendingSession")
        return run_all_validations(self.db)

    def commit(self) -> None:
        """Writes every staged change atomically. Closes the session; a
        second commit()/cancel() raises ValueError.
        """
        if self._closed:
            raise ValueError("Cannot commit a closed PendingSession")
        self.db.commit()
        self._closed = True

    def cancel(self) -> None:
        """Rolls back every staged change. Closes the session; a second
        commit()/cancel() raises ValueError.
        """
        if self._closed:
            raise ValueError("Cannot cancel a closed PendingSession")
        self.db.rollback()
        self._closed = True


def open_pending_session(db: sqlite3.Connection) -> PendingSession:
    """docs/specs/FEAT-040.md §2.2. The only way to obtain a PendingSession.
    Does not itself issue any SQL.
    """
    return PendingSession(db=db)


# ---------------------------------------------------------------------------
# FEAT-041 — preview_reassign / reassign (subject-change clash preview)
# ---------------------------------------------------------------------------

_REASSIGN_LEGAL_FIELDS = {"subject_id", "custom_subject", "custom_short", "teacher_id"}


def _apply_reassign_changes(
    db: sqlite3.Connection, assignment_id: int, changes: dict
) -> None:
    unknown = set(changes) - _REASSIGN_LEGAL_FIELDS
    if unknown:
        raise ValueError(f"reassign() cannot change fields: {sorted(unknown)}")
    row = db.execute(
        "SELECT id FROM assignments WHERE id = ?", (assignment_id,)
    ).fetchone()
    if row is None:
        raise ValueError(f"No assignment with id={assignment_id}")
    if not changes:
        return
    set_clause = ", ".join(f"{field} = ?" for field in changes)
    db.execute(
        f"UPDATE assignments SET {set_clause} WHERE id = ?",
        (*changes.values(), assignment_id),
    )


def preview_reassign(
    db: sqlite3.Connection, assignment_id: int, **changes
) -> list[Violation]:
    """docs/specs/FEAT-041.md §3.1. Stages **changes onto the assignments
    row identified by assignment_id inside an uncommitted transaction, runs
    the full validation suite against that staged state, then rolls back
    unconditionally -- preview never commits, regardless of the result.
    """
    _apply_reassign_changes(db, assignment_id, changes)
    violations = run_all_validations(db)
    db.rollback()
    return violations


@records("Changed a period's teacher or subject")
def reassign(db: sqlite3.Connection, assignment_id: int, **changes) -> None:
    """docs/specs/FEAT-041.md §3.2. Commits the identical change
    preview_reassign would stage. Does NOT re-run validation and does NOT
    call preview_reassign internally -- the caller is responsible for having
    already shown the user preview_reassign's violations and obtained
    approval; reassign's only job is the atomic write.
    """
    _apply_reassign_changes(db, assignment_id, changes)
    db.commit()


# ---------------------------------------------------------------------------
# FEAT-042 — tukra operations (fill_tukra, rename_tukra, clear_tukra,
# list_open_tukry)
# ---------------------------------------------------------------------------

_TUKRA_SHORT_FORM_DICT: dict[str, str] = {
    "Writing Skill": "W.Skill",
    "Maths Tables": "Tables",
}


def _suggest_tukra_short(label: str) -> str:
    """docs/specs/FEAT-042.md §2.5. Known labels use the curated dict
    verbatim; anything else falls back to the label itself, truncated to
    fit custom_short's schema limit (12 chars).
    """
    if label in _TUKRA_SHORT_FORM_DICT:
        return _TUKRA_SHORT_FORM_DICT[label]
    return label[:12]


@records("Filled an extra period")
def fill_tukra(
    db: sqlite3.Connection,
    class_section_id: int,
    day: int,
    period: int,
    teacher_id: int,
    subject_id: Optional[int] = None,
    label: Optional[str] = None,
) -> None:
    """docs/specs/FEAT-042.md §2.2. INSERTs a new tukra row at a
    currently-open cell. Commit verb.
    """
    if (subject_id is None) == (label is None):
        raise ValueError("fill_tukra requires exactly one of subject_id or label")
    existing = db.execute(
        "SELECT id FROM assignments WHERE class_section_id = ? AND day = ? AND period = ?",
        (class_section_id, day, period),
    ).fetchone()
    if existing is not None:
        raise ValueError(
            f"Cell (class_section_id={class_section_id}, day={day}, period={period}) "
            f"is already filled (assignment id={existing[0]}) -- use rename_tukra "
            f"or reassign, not fill_tukra, to change an already-filled slot"
        )
    custom_subject = label
    custom_short = _suggest_tukra_short(label) if label is not None else None
    db.execute(
        "INSERT INTO assignments "
        "(teacher_id, class_section_id, day, period, slot_type, subject_id, "
        " custom_subject, custom_short, group_type) "
        "VALUES (?, ?, ?, ?, 'tukra', ?, ?, ?, 'single')",
        (
            teacher_id,
            class_section_id,
            day,
            period,
            subject_id,
            custom_subject,
            custom_short,
        ),
    )
    db.commit()


@records("Renamed an extra period")
def rename_tukra(
    db: sqlite3.Connection,
    assignment_id: int,
    label: Optional[str] = None,
    short: Optional[str] = None,
) -> None:
    """docs/specs/FEAT-042.md §2.3. Custom-label tukry only. Commit verb."""
    row = db.execute(
        "SELECT slot_type, subject_id, custom_subject FROM assignments WHERE id = ?",
        (assignment_id,),
    ).fetchone()
    if row is None:
        raise ValueError(f"No assignment with id={assignment_id}")
    slot_type, subject_id, custom_subject = row
    if slot_type != "tukra" or custom_subject is None:
        raise ValueError(
            "rename_tukra only applies to a custom-label tukra row "
            "(slot_type='tukra' with custom_subject set); a regular slot has "
            "no custom label, and a re-teach tukra's label is switched via "
            "reassign(assignment_id, subject_id=...) instead"
        )
    if label is None and short is None:
        return
    fields: dict = {}
    if label is not None:
        fields["custom_subject"] = label
        fields["custom_short"] = (
            short if short is not None else _suggest_tukra_short(label)
        )
    elif short is not None:
        fields["custom_short"] = short
    set_clause = ", ".join(f"{name} = ?" for name in fields)
    db.execute(
        f"UPDATE assignments SET {set_clause} WHERE id = ?",
        (*fields.values(), assignment_id),
    )
    db.commit()


@records("Cleared an extra period")
def clear_tukra(db: sqlite3.Connection, assignment_id: int) -> None:
    """docs/specs/FEAT-042.md §2.4. DELETEs the row -- 'open' means no row.
    Commit verb.
    """
    row = db.execute(
        "SELECT slot_type FROM assignments WHERE id = ?", (assignment_id,)
    ).fetchone()
    if row is None:
        raise ValueError(f"No assignment with id={assignment_id}")
    if row[0] != "tukra":
        raise ValueError("clear_tukra only applies to a tukra row (slot_type='tukra')")
    db.execute("DELETE FROM assignments WHERE id = ?", (assignment_id,))
    db.commit()


@dataclass
class OpenTukra:
    class_section_id: int
    class_section_name: str
    day: int
    period: int


def list_open_tukry(db: sqlite3.Connection) -> list[OpenTukra]:
    """docs/specs/FEAT-042.md §4. An empty (class_section_id, day, period)
    cell on a day where that section already has `capacity` slot_type='regular'
    rows. Pure read, no mutation.
    """
    sections = db.execute("SELECT id, name, capacity FROM class_sections").fetchall()
    regular_counts = dict(
        db.execute(
            "SELECT class_section_id || ':' || day, COUNT(*) FROM assignments "
            "WHERE slot_type = 'regular' GROUP BY class_section_id, day"
        ).fetchall()
    )
    filled_cells = {
        (cs_id, day, period)
        for cs_id, day, period in db.execute(
            "SELECT class_section_id, day, period FROM assignments"
        ).fetchall()
    }
    open_tukry: list[OpenTukra] = []
    for cs_id, cs_name, capacity in sections:
        for day in DAYS:
            if regular_counts.get(f"{cs_id}:{day}", 0) < capacity:
                continue
            for period in PERIODS:
                if (cs_id, day, period) not in filled_cells:
                    open_tukry.append(OpenTukra(cs_id, cs_name, day, period))
    return open_tukry


# ---------------------------------------------------------------------------
# FEAT-043 — set_split_regular (split-regular builder operation)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SplitPart:
    days: frozenset
    teacher_id: int
    subject_id: int


def _validate_split_partition(parts: list[SplitPart]) -> None:
    """docs/specs/FEAT-043.md §2.2. Pure, DB-free validation of the
    partition's shape -- structurally identical to what check_split_regular
    would report as a violation, checked here BEFORE any mutation.
    """
    if len(parts) < 2:
        raise ValueError(
            "set_split_regular requires at least 2 parts; use a single "
            "regular assignment for an unsplit slot"
        )
    covered: set = set()
    for part in parts:
        if not part.days:
            raise ValueError("Each part must cover at least one day")
        overlap = covered & part.days
        if overlap:
            raise ValueError(f"Day(s) {sorted(overlap)} claimed by more than one part")
        covered |= part.days
    if covered != set(DAYS):
        raise ValueError(
            f"Partition does not cover all 5 days; missing {sorted(set(DAYS) - covered)}"
        )


@records("Split a period across the week")
def set_split_regular(
    db: sqlite3.Connection, class_section_id: int, period: int, parts: list[SplitPart]
) -> None:
    """docs/specs/FEAT-043.md §2.1. Replaces every slot_type='regular' row
    at (class_section_id, day, period) for day in 1..5 with exactly the
    rows described by parts. Validates partition well-formedness in Python
    BEFORE touching the DB. Commit verb.
    """
    _validate_split_partition(parts)
    db.execute(
        "DELETE FROM assignments WHERE class_section_id = ? AND period = ? AND slot_type = 'regular'",
        (class_section_id, period),
    )
    for part in parts:
        for day in part.days:
            db.execute(
                "INSERT INTO assignments "
                "(teacher_id, class_section_id, day, period, slot_type, subject_id, group_type) "
                "VALUES (?, ?, ?, ?, 'regular', ?, 'single')",
                (part.teacher_id, class_section_id, day, period, part.subject_id),
            )
    if len(parts) > 1:
        # Record that this period is split ON PURPOSE (Req 12a). Without the
        # record it is indistinguishable from a subject accidentally
        # fragmented across two periods — see check_weekly_regular_columns.
        db.execute(
            "INSERT OR IGNORE INTO split_regular_slots (class_section_id, period) "
            "VALUES (?, ?)",
            (class_section_id, period),
        )
    db.commit()


# ---------------------------------------------------------------------------
# FEAT-044 — chain-of-clashes move, Mode A (guided manual cascade)
# ---------------------------------------------------------------------------


class LockedCellError(ValueError):
    """Raised when a move would displace a protected occupant."""


@dataclass
class MoveSession:
    """docs/specs/FEAT-044.md §2.1. Wraps a PendingSession with the
    cascade-specific bookkeeping start_move/resolve_displaced_slot need:
    which class_section_id this cascade is scoped to, and which single
    assignment_id, if any, is currently displaced and awaiting a new
    destination.
    """

    session: PendingSession
    class_section_id: int
    pending_displacement: Optional[int] = None


def is_cell_protected(
    db: sqlite3.Connection, class_section_id: int, day: int, period: int
) -> bool:
    """docs/specs/FEAT-044.md §2.4, amended by FEAT-102. True if
    (class_section_id, day, period) may not be the target of an automatic
    displacement: period 1 of ANY class-section (the class teacher's, whether
    or not a class_masters row records it), or its current occupant (if any)
    is an elective_block row.
    """
    if period == 1:
        return True
    occupant = db.execute(
        "SELECT group_type FROM assignments WHERE class_section_id = ? AND day = ? AND period = ?",
        (class_section_id, day, period),
    ).fetchone()
    return occupant is not None and occupant[0] == "elective_block"


def _relocate(
    move_session: MoveSession, assignment_id: int, target_day: int, target_period: int
) -> None:
    db = move_session.session.db
    occupant = db.execute(
        "SELECT id FROM assignments WHERE class_section_id = ? AND day = ? "
        "AND period = ? AND slot_type = 'regular' AND id != ?",
        (move_session.class_section_id, target_day, target_period, assignment_id),
    ).fetchone()
    if occupant is not None and is_cell_protected(
        db, move_session.class_section_id, target_day, target_period
    ):
        raise LockedCellError(
            f"Cannot displace protected assignment id={occupant[0]} at "
            f"(class_section_id={move_session.class_section_id}, day={target_day}, period={target_period})"
        )
    move_session.session.stage(assignment_id, day=target_day, period=target_period)
    move_session.pending_displacement = occupant[0] if occupant is not None else None


def start_move(
    db: sqlite3.Connection, assignment_id: int, target_day: int, target_period: int
) -> MoveSession:
    """docs/specs/FEAT-044.md §2.2. Opens a new cascade. Raises ValueError
    if assignment_id doesn't exist or isn't slot_type='regular'. Raises
    LockedCellError if the target is occupied by a protected row.
    """
    row = db.execute(
        "SELECT class_section_id, slot_type FROM assignments WHERE id = ?",
        (assignment_id,),
    ).fetchone()
    if row is None:
        raise ValueError(f"No assignment with id={assignment_id}")
    class_section_id, slot_type = row
    if slot_type != "regular":
        raise ValueError("start_move only applies to slot_type='regular' rows")
    # Opened here, not at commit: the cascade stages its rows through a
    # PendingSession first, and an action opened later would record none of them.
    open_action(db, "Moved a period, resolving clashes")
    move_session = MoveSession(
        session=open_pending_session(db), class_section_id=class_section_id
    )
    _relocate(move_session, assignment_id, target_day, target_period)
    return move_session


def resolve_displaced_slot(
    move_session: MoveSession, target_day: int, target_period: int
) -> list[Violation]:
    """docs/specs/FEAT-044.md §2.3. Relocates the currently-pending
    displaced row to a new target.
    """
    if move_session.pending_displacement is None:
        raise ValueError("No pending displacement to resolve")
    displaced_id = move_session.pending_displacement
    _relocate(move_session, displaced_id, target_day, target_period)
    return move_session.session.validate()


def commit_move_session(move_session: MoveSession) -> None:
    """docs/specs/FEAT-044.md §2.5. 'The session cannot be committed while
    any red remains.'
    """
    if move_session.pending_displacement is not None:
        raise ValueError(
            f"Cannot commit: assignment id={move_session.pending_displacement} "
            f"is still displaced (red) -- call resolve_displaced_slot first"
        )
    move_session.session.commit()
    close_action(move_session.session.db)


def cancel_move_session(move_session: MoveSession) -> None:
    """docs/specs/FEAT-044.md §2.5. Legal at any point in the cascade."""
    move_session.session.cancel()
    close_action(move_session.session.db)

# ---------------------------------------------------------------------------
# FEAT-045 — teacher lifecycle (add/remove/reactivate_teacher,
# preview_reassign_all/reassign_all, list_open_slots)
# ---------------------------------------------------------------------------


def add_teacher(
    db: sqlite3.Connection,
    full_name: str,
    short_name: str,
    designation: Optional[str],
    target_periods: int,
) -> int:
    """docs/specs/FEAT-045.md §2.1. Commit verb; no PendingSession involved.
    Returns the new teacher's id.
    """
    cur = db.execute(
        "INSERT INTO teachers (full_name, short_name, designation, target_periods, active, left_date) "
        "VALUES (?, ?, ?, ?, 1, NULL)",
        (full_name, short_name, designation, target_periods),
    )
    db.commit()
    return cur.lastrowid


def _validated_teacher_fields(
    db: sqlite3.Connection,
    teacher_id: int,
    full_name: str,
    short_name: str,
    target_periods: int,
) -> None:
    """The five guards FEAT-095 §3.1, shared by preview and commit.

    Three of them duplicate the table's own CHECK constraints on purpose: a raw
    sqlite3.IntegrityError reaching the UI reads as a crash, while a ValueError
    naming the field is something a screen can render (CLAUDE.md law 4.7).
    """
    if teacher_id == SENTINEL_TEACHER_ID:
        raise ValueError("Cannot edit the Unassigned placeholder")
    if db.execute(
        "SELECT 1 FROM teachers WHERE id = ?", (teacher_id,)
    ).fetchone() is None:
        raise ValueError(f"No teacher with id={teacher_id}")
    if not (full_name or "").strip():
        raise ValueError("Full name is required")
    if not (short_name or "").strip():
        raise ValueError("Short name is required")
    if isinstance(target_periods, bool) or not isinstance(target_periods, int):
        raise ValueError("Target periods must be a whole number between 0 and 40")
    if not 0 <= target_periods <= 40:
        raise ValueError("Target periods must be a whole number between 0 and 40")


def _write_teacher_fields(
    db: sqlite3.Connection,
    teacher_id: int,
    full_name: str,
    short_name: str,
    designation: Optional[str],
    target_periods: int,
) -> None:
    """The single statement this whole feature performs.

    `active` and `left_date` are deliberately absent: they belong to
    remove_teacher/reactivate_teacher, which also orphan assignments, delete the
    class_masters row and re-point elective_blocks. Setting them here would skip
    all of that (FEAT-095 §8).
    """
    db.execute(
        "UPDATE teachers SET full_name = ?, short_name = ?, designation = ?, "
        "target_periods = ? WHERE id = ?",
        (full_name, short_name, designation, target_periods, teacher_id),
    )


def preview_update_teacher(
    db: sqlite3.Connection,
    teacher_id: int,
    *,
    full_name: str,
    short_name: str,
    designation: Optional[str],
    target_periods: int,
) -> list[Violation]:
    """docs/specs/FEAT-095.md §3.2. Stage the edit, validate, roll back.

    Only `check_period_counts` can react to any of this — no assignment row is
    read or written — but the full list is returned so this preview has the same
    shape as every other one.
    """
    _validated_teacher_fields(db, teacher_id, full_name, short_name, target_periods)
    try:
        _write_teacher_fields(
            db, teacher_id, full_name, short_name, designation, target_periods
        )
        return run_all_validations(db)
    finally:
        db.rollback()


def update_teacher(
    db: sqlite3.Connection,
    teacher_id: int,
    *,
    full_name: str,
    short_name: str,
    designation: Optional[str],
    target_periods: int,
) -> None:
    """docs/specs/FEAT-095.md §3. Commit verb.

    Keyword-only after `teacher_id` deliberately: full_name and short_name are
    adjacent non-empty strings, and a positional call that swapped them would be
    accepted silently by the database.
    """
    _validated_teacher_fields(db, teacher_id, full_name, short_name, target_periods)
    _write_teacher_fields(
        db, teacher_id, full_name, short_name, designation, target_periods
    )
    db.commit()


@dataclass
class RemovalResult:
    needs_new_master_for: list


@records("Removed a teacher; their periods were orphaned (a class-master role is not restored by a rollback)")
def remove_teacher(
    db: sqlite3.Connection, teacher_id: int, keep_record: bool
) -> RemovalResult:
    """docs/specs/FEAT-045.md §2.2. Orphans every assignment row, deletes
    (not orphans) any class_masters row, orphans (not deletes) any
    elective_blocks teacher references, then finalizes the teacher record.
    """
    if teacher_id == SENTINEL_TEACHER_ID:
        raise ValueError("Cannot remove the sentinel teacher")
    row = db.execute("SELECT id FROM teachers WHERE id = ?", (teacher_id,)).fetchone()
    if row is None:
        raise ValueError(f"No teacher with id={teacher_id}")

    db.execute(
        "UPDATE assignments SET teacher_id = ? WHERE teacher_id = ?",
        (SENTINEL_TEACHER_ID, teacher_id),
    )

    mastered_sections = [
        cs_id
        for (cs_id,) in db.execute(
            "SELECT class_section_id FROM class_masters WHERE teacher_id = ?",
            (teacher_id,),
        ).fetchall()
    ]
    db.execute("DELETE FROM class_masters WHERE teacher_id = ?", (teacher_id,))

    db.execute(
        "UPDATE elective_blocks SET computer_teacher_id = ? WHERE computer_teacher_id = ?",
        (SENTINEL_TEACHER_ID, teacher_id),
    )
    db.execute(
        "UPDATE elective_blocks SET bio_teacher_id = ? WHERE bio_teacher_id = ?",
        (SENTINEL_TEACHER_ID, teacher_id),
    )

    if keep_record:
        db.execute(
            "UPDATE teachers SET active = 0, left_date = ? WHERE id = ?",
            (date.today().isoformat(), teacher_id),
        )
    else:
        db.execute("DELETE FROM teachers WHERE id = ?", (teacher_id,))

    db.commit()
    return RemovalResult(needs_new_master_for=mastered_sections)


def reactivate_teacher(db: sqlite3.Connection, teacher_id: int) -> None:
    """docs/specs/FEAT-045.md §2.3. Commit verb."""
    row = db.execute(
        "SELECT active FROM teachers WHERE id = ?", (teacher_id,)
    ).fetchone()
    if row is None:
        raise ValueError(f"No teacher with id={teacher_id}")
    if row[0] == 1:
        raise ValueError(f"Teacher id={teacher_id} is already active")
    db.execute(
        "UPDATE teachers SET active = 1, left_date = NULL WHERE id = ?", (teacher_id,)
    )
    db.commit()


def _stage_bulk_handover(
    session: PendingSession, from_teacher_id: int, to_teacher_id: int
) -> None:
    rows = session.db.execute(
        "SELECT id FROM assignments WHERE teacher_id = ?", (from_teacher_id,)
    ).fetchall()
    for (assignment_id,) in rows:
        session.stage(assignment_id, teacher_id=to_teacher_id)


def preview_reassign_all(
    db: sqlite3.Connection, from_teacher_id: int, to_teacher_id: int
) -> list[Violation]:
    """docs/specs/FEAT-045.md §2.4. Mirrors preview_reassign/reassign's
    two-function shape.
    """
    if from_teacher_id == to_teacher_id:
        raise ValueError("from_teacher_id and to_teacher_id must differ")
    session = open_pending_session(db)
    _stage_bulk_handover(session, from_teacher_id, to_teacher_id)
    violations = session.validate()
    session.cancel()
    return violations


@records("Handed over a teacher's periods")
def reassign_all(
    db: sqlite3.Connection, from_teacher_id: int, to_teacher_id: int
) -> None:
    """docs/specs/FEAT-045.md §2.4. Commit verb; no independent validate()
    call.
    """
    if from_teacher_id == to_teacher_id:
        raise ValueError("from_teacher_id and to_teacher_id must differ")
    session = open_pending_session(db)
    _stage_bulk_handover(session, from_teacher_id, to_teacher_id)
    session.commit()


OpenSlotSource = Literal["orphan", "regular_gap", "tukra_gap"]


@dataclass
class OpenSlot:
    class_section_id: int
    class_section_name: str
    day: int
    period: int
    subject_label: Optional[str]
    assignment_id: Optional[int]
    source: OpenSlotSource


def _orphaned_slots(db: sqlite3.Connection) -> list[OpenSlot]:
    rows = db.execute(
        "SELECT a.id, a.class_section_id, a.day, a.period, cs.name, "
        "       COALESCE(s.short_form, a.custom_short, 'tukra') "
        "FROM assignments a "
        "JOIN class_sections cs ON cs.id = a.class_section_id "
        "LEFT JOIN subjects s ON s.id = a.subject_id "
        "WHERE a.teacher_id = ?",
        (SENTINEL_TEACHER_ID,),
    ).fetchall()
    return [
        OpenSlot(
            class_section_id=cs_id,
            class_section_name=cs_name,
            day=day,
            period=period,
            subject_label=label,
            assignment_id=row_id,
            source="orphan",
        )
        for row_id, cs_id, day, period, cs_name, label in rows
    ]


def _uncovered_regular_slots(db: sqlite3.Connection) -> list[OpenSlot]:
    sections = db.execute("SELECT id, name, capacity FROM class_sections").fetchall()
    regular_counts = dict(
        db.execute(
            "SELECT class_section_id || ':' || day, COUNT(*) FROM assignments "
            "WHERE slot_type = 'regular' GROUP BY class_section_id, day"
        ).fetchall()
    )
    filled_cells = {
        (cs_id, day, period)
        for cs_id, day, period in db.execute(
            "SELECT class_section_id, day, period FROM assignments"
        ).fetchall()
    }
    slots: list[OpenSlot] = []
    for cs_id, cs_name, capacity in sections:
        for day in DAYS:
            if regular_counts.get(f"{cs_id}:{day}", 0) >= capacity:
                continue
            for period in PERIODS:
                if (cs_id, day, period) not in filled_cells:
                    slots.append(
                        OpenSlot(
                            class_section_id=cs_id,
                            class_section_name=cs_name,
                            day=day,
                            period=period,
                            subject_label=None,
                            assignment_id=None,
                            source="regular_gap",
                        )
                    )
    return slots


def _open_tukra_slots(db: sqlite3.Connection) -> list[OpenSlot]:
    return [
        OpenSlot(
            class_section_id=t.class_section_id,
            class_section_name=t.class_section_name,
            day=t.day,
            period=t.period,
            subject_label=None,
            assignment_id=None,
            source="tukra_gap",
        )
        for t in list_open_tukry(db)
    ]


_FILLER_WORDS = {"period", "day"}
_DAY_ABBREV_TO_NUM = {"mon": 1, "tue": 2, "wed": 3, "thu": 4, "fri": 5}


def _normalize(text: str) -> str:
    return text.lower().replace("-", "").replace(" ", "")


def _slot_matches_search(slot: OpenSlot, search: str) -> bool:
    tokens = [t for t in search.lower().split() if t not in _FILLER_WORDS]
    for token in tokens:
        if token.isdigit() and int(token) == slot.period:
            continue
        if (
            token[:3] in _DAY_ABBREV_TO_NUM
            and _DAY_ABBREV_TO_NUM[token[:3]] == slot.day
        ):
            continue
        if _normalize(token) in _normalize(slot.class_section_name):
            continue
        if slot.subject_label and token in slot.subject_label.lower():
            continue
        return False
    return True


def list_open_slots(
    db: sqlite3.Connection, search: Optional[str] = None
) -> list[OpenSlot]:
    """docs/specs/FEAT-045.md §2.5. Unions orphaned rows, uncovered-regular
    gaps, and open tukry, then applies search if given. Pure read, no
    PendingSession.
    """
    slots = _orphaned_slots(db) + _uncovered_regular_slots(db) + _open_tukra_slots(db)
    if search:
        slots = [s for s in slots if _slot_matches_search(s, search)]
    return sorted(slots, key=lambda s: (s.class_section_id, s.day, s.period))


# ---------------------------------------------------------------------------
# FEAT-051 — builder screen support (place_assignment, auto_place_weekly,
# set_class_master)
# ---------------------------------------------------------------------------


@records("Added a period")
def place_assignment(
    db: sqlite3.Connection,
    class_section_id: int,
    day: int,
    period: int,
    teacher_id: int,
    subject_id: int,
) -> int:
    """docs/specs/FEAT-051.md §2.2. INSERTs a new slot_type='regular' row at
    a currently-open cell. Commit verb.
    """
    existing = db.execute(
        "SELECT id FROM assignments WHERE class_section_id = ? AND day = ? AND period = ?",
        (class_section_id, day, period),
    ).fetchone()
    if existing is not None:
        raise ValueError(f"Cell is already filled (assignment id={existing[0]})")
    cur = db.execute(
        "INSERT INTO assignments "
        "(teacher_id, class_section_id, day, period, slot_type, subject_id, group_type) "
        "VALUES (?, ?, ?, ?, 'regular', ?, 'single')",
        (teacher_id, class_section_id, day, period, subject_id),
    )
    db.commit()
    return cur.lastrowid


@records("Deleted a period")
def remove_assignment(db: sqlite3.Connection, assignment_id: int) -> None:
    """Audit remediation Stage 4. DELETEs any single assignment row — the
    inverse of place_assignment, and the general-case sibling of clear_tukra
    (which only ever accepted slot_type='tukra', leaving regular slots with
    no removal path at all).

    "Open" means no row, per FEAT-042.md §2.4's own definition, so removal
    is a DELETE rather than a rewrite to the Unassigned sentinel. The
    sentinel is for a *departing teacher's* orphaned slots (CLAUDE.md §7),
    which is a different thing: there the slot is still owed to the 630 and
    must stay visible as open work; here the user is saying the slot was
    entered wrongly and should go back to being an empty cell.

    An elective_block row is refused: it is one leg of a block covering both
    sections (Req 1), so deleting a single leg would silently desynchronise
    them. Commit verb.
    """
    row = db.execute(
        "SELECT group_type FROM assignments WHERE id = ?", (assignment_id,)
    ).fetchone()
    if row is None:
        raise ValueError(f"No assignment with id={assignment_id}")
    if row[0] == "elective_block":
        raise ValueError(
            "This slot belongs to an elective block; clear or move the block "
            "as a unit rather than deleting one section's leg"
        )
    db.execute("DELETE FROM assignments WHERE id = ?", (assignment_id,))
    db.commit()


def auto_place_weekly(
    db: sqlite3.Connection, class_section_id: int, subject_id: int, teacher_id: int
) -> list[int]:
    """docs/specs/FEAT-051.md §2.3. For each of the 5 days, places one row
    into the first (lowest-numbered) currently-empty period for that day --
    but only on a day whose regular quota isn't already met. Every target
    is computed before any insert, so a failure on any day leaves zero rows
    inserted for any day.
    """
    (capacity,) = db.execute(
        "SELECT capacity FROM class_sections WHERE id = ?", (class_section_id,)
    ).fetchone()
    targets: list[tuple[int, int]] = []
    for day in DAYS:
        regular_count = db.execute(
            "SELECT COUNT(*) FROM assignments WHERE class_section_id = ? AND day = ? "
            "AND slot_type = 'regular'",
            (class_section_id, day),
        ).fetchone()[0]
        if regular_count >= capacity:
            raise ValueError(
                f"Day {day}: regular capacity ({capacity}) already filled for "
                f"class_section_id={class_section_id}"
            )
        filled_periods = {
            p
            for (p,) in db.execute(
                "SELECT period FROM assignments WHERE class_section_id = ? AND day = ?",
                (class_section_id, day),
            ).fetchall()
        }
        open_period = next(p for p in PERIODS if p not in filled_periods)
        targets.append((day, open_period))
    return [
        place_assignment(db, class_section_id, day, period, teacher_id, subject_id)
        for day, period in targets
    ]


@records("Set a class master")
def set_class_master(
    db: sqlite3.Connection, teacher_id: int, class_section_id: int, subject_id: int
) -> None:
    """docs/specs/FEAT-051.md §2.4. Creates the class_masters row AND
    places all 5 of period 1's rows in the same call. Validates every one
    of the 5 period-1 cells is empty and that this class_section has no
    master yet BEFORE any mutation.
    """
    if db.execute(
        "SELECT id FROM class_masters WHERE class_section_id = ?", (class_section_id,)
    ).fetchone():
        raise ValueError(
            f"class_section_id={class_section_id} already has a class master"
        )
    for day in DAYS:
        if db.execute(
            "SELECT id FROM assignments WHERE class_section_id = ? AND day = ? AND period = 1",
            (class_section_id, day),
        ).fetchone():
            raise ValueError(
                f"Day {day} period 1 is already filled for class_section_id={class_section_id}"
            )
    db.execute(
        "INSERT INTO class_masters (teacher_id, class_section_id, subject_id) VALUES (?, ?, ?)",
        (teacher_id, class_section_id, subject_id),
    )
    for day in DAYS:
        db.execute(
            "INSERT INTO assignments "
            "(teacher_id, class_section_id, day, period, slot_type, subject_id, group_type) "
            "VALUES (?, ?, ?, 1, 'regular', ?, 'single')",
            (teacher_id, class_section_id, day, subject_id),
        )
    db.commit()


# ---------------------------------------------------------------------------
# FEAT-053 — assignment picker support (assign_open_slot)
# ---------------------------------------------------------------------------


@records("Filled an open slot")
def assign_open_slot(
    db: sqlite3.Connection,
    slot: OpenSlot,
    teacher_id: int,
    subject_id: Optional[int] = None,
) -> None:
    """docs/specs/FEAT-053.md §2.2. Dispatches on slot.source: 'orphan' ->
    reassign (subject already known, subject_id optional to also change
    it); 'regular_gap' -> place_assignment (subject_id required);
    'tukra_gap' -> fill_tukra (subject_id required).
    """
    if slot.source == "orphan":
        changes: dict = {"teacher_id": teacher_id}
        if subject_id is not None:
            changes["subject_id"] = subject_id
        reassign(db, slot.assignment_id, **changes)
    elif slot.source == "regular_gap":
        if subject_id is None:
            raise ValueError("subject_id is required to fill a regular gap")
        place_assignment(
            db, slot.class_section_id, slot.day, slot.period, teacher_id, subject_id
        )
    else:  # "tukra_gap"
        if subject_id is None:
            raise ValueError("subject_id is required to fill a tukra gap")
        fill_tukra(
            db,
            slot.class_section_id,
            slot.day,
            slot.period,
            teacher_id,
            subject_id=subject_id,
        )


# ---------------------------------------------------------------------------
# FEAT-054 — elective block editor (create_elective_block,
# edit_elective_block, preview_move_block/move_block)
# ---------------------------------------------------------------------------


def _lookup_subject_id(db: sqlite3.Connection, canonical_name: str) -> int:
    row = db.execute(
        "SELECT id FROM subjects WHERE canonical_name = ?", (canonical_name,)
    ).fetchone()
    if row is None:
        raise ValueError(
            f"No subject with canonical_name={canonical_name!r} — seed data is missing it"
        )
    return row[0]


@records("Created an elective block")
def create_elective_block(
    db: sqlite3.Connection,
    grade: str,
    day: int,
    period: int,
    computer_teacher_id: int,
    bio_teacher_id: int,
    computer_room_id: int,
    bio_room_id: int,
) -> int:
    """docs/specs/FEAT-054.md §2.2. Creates the elective_blocks row AND
    both participating assignments rows in one call. Commit verb.
    """
    sections = db.execute(
        "SELECT id FROM class_sections WHERE grade = ?", (grade,)
    ).fetchall()
    if len(sections) != 2:
        raise ValueError(
            f"grade={grade!r} has {len(sections)} class-sections; an elective block requires exactly 2"
        )
    if computer_room_id == bio_room_id:
        raise ValueError(
            "computer_room_id and bio_room_id must be the two distinct sections of this grade"
        )
    if {computer_room_id, bio_room_id} != {s for (s,) in sections}:
        raise ValueError(
            "computer_room_id/bio_room_id must be exactly this grade's two class-sections"
        )
    for room_id in (computer_room_id, bio_room_id):
        if db.execute(
            "SELECT id FROM assignments WHERE class_section_id = ? AND day = ? AND period = ?",
            (room_id, day, period),
        ).fetchone():
            raise ValueError(
                f"class_section_id={room_id} already has an assignment at day={day} period={period}"
            )

    computer_subject_id = _lookup_subject_id(db, "Computer")
    bio_subject_id = _lookup_subject_id(db, "Biology")

    cur = db.execute(
        "INSERT INTO elective_blocks "
        "(grade, day, period, computer_teacher_id, bio_teacher_id, computer_room_id, bio_room_id) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            grade,
            day,
            period,
            computer_teacher_id,
            bio_teacher_id,
            computer_room_id,
            bio_room_id,
        ),
    )
    block_id = cur.lastrowid
    for teacher_id, room_id, subject_id in (
        (computer_teacher_id, computer_room_id, computer_subject_id),
        (bio_teacher_id, bio_room_id, bio_subject_id),
    ):
        db.execute(
            "INSERT INTO assignments "
            "(teacher_id, class_section_id, day, period, slot_type, subject_id, group_type, block_id) "
            "VALUES (?, ?, ?, ?, 'regular', ?, 'elective_block', ?)",
            (teacher_id, room_id, day, period, subject_id, block_id),
        )
    db.commit()
    return block_id


@records("Edited an elective block")
def edit_elective_block(
    db: sqlite3.Connection,
    block_id: int,
    computer_teacher_id: int,
    bio_teacher_id: int,
    computer_room_id: int,
    bio_room_id: int,
) -> None:
    """docs/specs/FEAT-054.md §2.3. Full replace, not a partial-field
    update -- mirrors set_split_regular's precedent. Commit verb.
    """
    block = db.execute(
        "SELECT grade, day, period FROM elective_blocks WHERE id = ?", (block_id,)
    ).fetchone()
    if block is None:
        raise ValueError(f"No elective block with id={block_id}")
    grade, day, period = block
    if computer_room_id == bio_room_id:
        raise ValueError("computer_room_id and bio_room_id must differ")
    computer_subject_id = _lookup_subject_id(db, "Computer")
    bio_subject_id = _lookup_subject_id(db, "Biology")

    db.execute("DELETE FROM assignments WHERE block_id = ?", (block_id,))
    db.execute(
        "UPDATE elective_blocks SET computer_teacher_id = ?, bio_teacher_id = ?, "
        "computer_room_id = ?, bio_room_id = ? WHERE id = ?",
        (computer_teacher_id, bio_teacher_id, computer_room_id, bio_room_id, block_id),
    )
    for teacher_id, room_id, subject_id in (
        (computer_teacher_id, computer_room_id, computer_subject_id),
        (bio_teacher_id, bio_room_id, bio_subject_id),
    ):
        db.execute(
            "INSERT INTO assignments "
            "(teacher_id, class_section_id, day, period, slot_type, subject_id, group_type, block_id) "
            "VALUES (?, ?, ?, ?, 'regular', ?, 'elective_block', ?)",
            (teacher_id, room_id, day, period, subject_id, block_id),
        )
    db.commit()


def _stage_block_move(
    session: PendingSession, block_id: int, new_day: int, new_period: int
) -> None:
    """docs/specs/FEAT-054.md §2.4. Extends PendingSession usage beyond
    stage()'s own assignments-only scope by executing directly against
    session.db (the same live, uncommitted connection stage() itself
    uses internally).
    """
    block = session.db.execute(
        "SELECT computer_room_id, bio_room_id FROM elective_blocks WHERE id = ?",
        (block_id,),
    ).fetchone()
    if block is None:
        raise ValueError(f"No elective block with id={block_id}")
    for room_id in block:
        if room_id is None:
            continue
        row = session.db.execute(
            "SELECT id FROM assignments WHERE class_section_id = ? AND block_id = ?",
            (room_id, block_id),
        ).fetchone()
        if row is not None:
            session.stage(row[0], day=new_day, period=new_period)
    session.db.execute(
        "UPDATE elective_blocks SET day = ?, period = ? WHERE id = ?",
        (new_day, new_period, block_id),
    )


def preview_move_block(
    db: sqlite3.Connection, block_id: int, new_day: int, new_period: int
) -> list[Violation]:
    session = open_pending_session(db)
    _stage_block_move(session, block_id, new_day, new_period)
    violations = session.validate()
    session.cancel()
    return violations


@records("Moved an elective block")
def move_block(
    db: sqlite3.Connection, block_id: int, new_day: int, new_period: int
) -> None:
    session = open_pending_session(db)
    _stage_block_move(session, block_id, new_day, new_period)
    session.commit()


# ---------------------------------------------------------------------------
# FEAT-102 — the 9th/10th Comp/Bio pair, recorded as what it is
# ---------------------------------------------------------------------------

# Only these grades split a period between the computer lab and Biology. In
# grades 6-8 Computer is a whole-class subject like any other.
ELECTIVE_GRADES = ("9", "10")


@dataclass(frozen=True)
class UnpairedCompBio:
    """A 9th/10th period where one section has Computer and the other Biology
    all week, recorded as two ordinary subjects. In reality half of each
    section goes to the lab and half stays for Biology, so it is ONE split
    period of both sections — an elective block, not two independent slots."""

    grade: str
    period: int
    computer_room_id: int
    bio_room_id: int
    computer_teacher_id: int
    bio_teacher_id: int


def _whole_week_single(db, class_section_id, period, subject_id) -> Optional[int]:
    """The teacher, if this class-period is `subject_id` taught by one
    teacher as an ordinary row on all five days; otherwise None."""
    rows = db.execute(
        "SELECT day, teacher_id, subject_id, group_type FROM assignments "
        "WHERE class_section_id = ? AND period = ? AND slot_type = 'regular'",
        (class_section_id, period),
    ).fetchall()
    if sorted(r[0] for r in rows) != list(DAYS):
        return None
    if any(r[2] != subject_id or r[3] != "single" for r in rows):
        return None
    teachers = {r[1] for r in rows}
    if len(teachers) != 1 or SENTINEL_TEACHER_ID in teachers:
        return None
    return teachers.pop()


def find_unpaired_comp_bio(db: sqlite3.Connection) -> list[UnpairedCompBio]:
    """docs/specs/FEAT-102.md §3. Every 9th/10th period that is a Comp/Bio
    pair in reality but is stored as two separate subjects."""
    computer = _lookup_subject_id(db, "Computer")
    biology = _lookup_subject_id(db, "Biology")
    found = []
    for grade in ELECTIVE_GRADES:
        sections = [
            cs_id
            for (cs_id,) in db.execute(
                "SELECT id FROM class_sections WHERE grade = ? ORDER BY section",
                (grade,),
            )
        ]
        if len(sections) != 2:
            continue
        for period in PERIODS:
            for comp_room, bio_room in (sections, sections[::-1]):
                comp_teacher = _whole_week_single(db, comp_room, period, computer)
                bio_teacher = _whole_week_single(db, bio_room, period, biology)
                if comp_teacher is not None and bio_teacher is not None:
                    found.append(
                        UnpairedCompBio(
                            grade, period, comp_room, bio_room, comp_teacher, bio_teacher
                        )
                    )
    return found


def _stage_pair_comp_bio(db: sqlite3.Connection, pair: UnpairedCompBio) -> None:
    """One elective block per day — the existing model (FEAT-054) — with the
    two existing rows re-pointed at it. Nothing is added or removed: same
    teachers, subjects, rooms and row count, so conservation cannot move."""
    for day in DAYS:
        block_id = db.execute(
            "INSERT INTO elective_blocks (grade, day, period, computer_teacher_id, "
            "bio_teacher_id, computer_room_id, bio_room_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                pair.grade,
                day,
                pair.period,
                pair.computer_teacher_id,
                pair.bio_teacher_id,
                pair.computer_room_id,
                pair.bio_room_id,
            ),
        ).lastrowid
        db.execute(
            "UPDATE assignments SET group_type = 'elective_block', block_id = ? "
            "WHERE day = ? AND period = ? AND class_section_id IN (?, ?)",
            (block_id, day, pair.period, pair.computer_room_id, pair.bio_room_id),
        )


def preview_pair_comp_bio(
    db: sqlite3.Connection, pair: UnpairedCompBio
) -> list[Violation]:
    """Law 4.3: the violations pairing would leave, with nothing written."""
    try:
        _stage_pair_comp_bio(db, pair)
        return run_all_validations(db)
    finally:
        db.rollback()


def pair_comp_bio(db: sqlite3.Connection, pair: UnpairedCompBio) -> None:
    """docs/specs/FEAT-102.md §3. Commit verb; one undoable history entry,
    named for its class and period so two pairings can be told apart."""
    if pair not in find_unpaired_comp_bio(db):
        raise ValueError(
            f"Class {pair.grade} period {pair.period} is no longer an unpaired "
            "Computer/Biology period"
        )
    description = (
        f"Paired Computer/Biology, class {pair.grade} period {pair.period}"
    )
    with recorded_action(db, description):
        _stage_pair_comp_bio(db, pair)
        db.commit()


def _stage_class_teacher(
    db: sqlite3.Connection, class_section_id: int, teacher_id: int
) -> None:
    ids = [
        row_id
        for (row_id,) in db.execute(
            "SELECT id FROM assignments WHERE class_section_id = ? AND period = 1 "
            "AND slot_type = 'regular'",
            (class_section_id,),
        )
    ]
    if len(ids) != len(DAYS):
        raise ValueError(
            "period 1 must be filled on all five days before its class teacher "
            "can be changed; fill the empty days first"
        )
    marks = ",".join("?" * len(ids))
    db.execute(
        f"UPDATE assignments SET teacher_id = ? WHERE id IN ({marks})",
        (teacher_id, *ids),
    )
    # Keep a recorded class master in step, or check_class_master_locks
    # reports the class teacher's own period as broken.
    db.execute(
        "UPDATE class_masters SET teacher_id = ? WHERE class_section_id = ?",
        (teacher_id, class_section_id),
    )


def preview_set_class_teacher(
    db: sqlite3.Connection, class_section_id: int, teacher_id: int
) -> list[Violation]:
    """FEAT-102 §5. Generated plans never touch period 1, so the class
    teacher is changed by hand, here — previewed first (law 4.3)."""
    try:
        _stage_class_teacher(db, class_section_id, teacher_id)
        return run_all_validations(db)
    finally:
        db.rollback()


@records("Changed a class teacher")
def set_class_teacher(
    db: sqlite3.Connection, class_section_id: int, teacher_id: int
) -> None:
    """Give period 1 — all five days, the subject unchanged — to another
    teacher. Commit verb."""
    _stage_class_teacher(db, class_section_id, teacher_id)
    db.commit()


_PAIRING_MIGRATION = "feat102_pair_comp_bio"


def pair_all_comp_bio_once(db: sqlite3.Connection) -> int:
    """FEAT-102 §3: on the first open after this change, record every unpaired
    9th/10th Comp/Bio period as the split period it is. Each pairing is its own
    history entry, so the user can undo it.

    ONCE, and remembered: run on every open, it would silently redo a pairing
    the user had just undone, and Undo would appear not to work. Later cases are
    paired by hand from the Class Editor. Returns how many were paired.
    """
    db.execute("CREATE TABLE IF NOT EXISTS app_migrations (name TEXT PRIMARY KEY)")
    if db.execute(
        "SELECT 1 FROM app_migrations WHERE name = ?", (_PAIRING_MIGRATION,)
    ).fetchone():
        db.commit()
        return 0
    pairs = find_unpaired_comp_bio(db)
    for pair in pairs:
        pair_comp_bio(db, pair)
    db.execute("INSERT INTO app_migrations (name) VALUES (?)", (_PAIRING_MIGRATION,))
    db.commit()
    return len(pairs)


# ---------------------------------------------------------------------------
# FEAT-090 — chain-of-clashes plans: step-by-step approval, atomic commit,
# and an undo that survives a restart
# ---------------------------------------------------------------------------


@dataclass
class PlanSession:
    """One resolution plan being walked through, one step at a time.

    Nothing reaches the disk until commit_plan(). Each approved step stages
    a whole weekly column — all five rows — inside the same open
    transaction, so cancelling at any point leaves the timetable exactly as
    it was, and the user can step Back without losing the earlier steps.

    Deliberately not built on SAVEPOINTs: sqlite3's implicit transaction
    handling and explicit savepoint nesting fight each other, and a step is
    trivially reversible on its own terms — put the five rows back at the
    period they came from — which needs no savepoint at all.
    """

    db: sqlite3.Connection
    plan: object  # resolver.ResolutionPlan; untyped here to keep layering
    approved: list = field(default_factory=list)
    remaining: list = field(default_factory=list)
    closed: bool = False


def _move_column(db: sqlite3.Connection, assignment_ids, period: int) -> None:
    db.execute(
        "UPDATE assignments SET period = ? WHERE id IN "
        f"({','.join('?' * len(assignment_ids))})",
        (period, *assignment_ids),
    )


def open_plan_session(db: sqlite3.Connection, plan) -> PlanSession:
    """docs/specs/FEAT-090.md §3. Opens a plan for step-by-step approval.
    Writes nothing.

    It does open a history action, though: the steps are staged by
    `approve_next_step` before `commit_plan` runs, so an action opened only at
    commit time would record none of them and the entry would be empty.
    """
    open_action(db, "Applied a plan")
    return PlanSession(db=db, plan=plan, approved=[], remaining=list(plan.steps))


def approve_next_step(plan_session: PlanSession) -> list[Violation]:
    """Stage the next step — the whole weekly column, never one day — and
    return the timetable's current state, so the UI can show what is still
    outstanding part-way through the cascade."""
    if plan_session.closed:
        raise ValueError("Cannot approve a step on a closed plan session")
    if not plan_session.remaining:
        raise ValueError("Every step of this plan has already been approved")
    step = plan_session.remaining.pop(0)
    stage_step(plan_session.db, step)
    plan_session.approved.append(step)
    return run_all_validations(plan_session.db)


def step_back(plan_session: PlanSession) -> list[Violation]:
    """Un-approve the most recent step, keeping the earlier ones staged."""
    if plan_session.closed:
        raise ValueError("Cannot step back on a closed plan session")
    if not plan_session.approved:
        raise ValueError("No approved step to undo")
    step = plan_session.approved.pop()
    revert_step(plan_session.db, step)
    plan_session.remaining.insert(0, step)
    return run_all_validations(plan_session.db)


def commit_plan(plan_session: PlanSession, description: str = "") -> int:
    """Write the whole chain atomically and journal it for undo. Returns the
    batch id. Refuses while any step is unapproved — the same gate
    commit_move_session applies to a manual cascade."""
    if plan_session.closed:
        raise ValueError("Cannot commit a closed plan session")
    if plan_session.remaining:
        raise ValueError(
            f"Cannot commit: {len(plan_session.remaining)} step(s) still need approval"
        )
    db = plan_session.db
    batch_id = _next_batch_id(db)
    stamp = datetime.now().isoformat(timespec="seconds")
    for seq, step in enumerate(plan_session.approved, start=1):
        # A staffing step records the teacher each row came from, one row at
        # a time: a split-regular column holds two teachers across the week,
        # so a single from_teacher_id could not put it back.
        was = dict(getattr(step, "from_teachers", ()) or ())
        for assignment_id in step.slot.assignment_ids:
            db.execute(
                "INSERT INTO change_log (batch_id, seq, assignment_id, from_period, "
                "to_period, from_teacher_id, to_teacher_id, from_subject_id, "
                "to_subject_id, description, committed_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    batch_id,
                    seq,
                    assignment_id,
                    step.from_period,
                    step.to_period,
                    was.get(assignment_id),
                    getattr(step, "to_teacher_id", None),
                    getattr(step, "from_subject_id", None),
                    getattr(step, "to_subject_id", None),
                    description or step.reason,
                    stamp,
                ),
            )
    db.commit()
    plan_session.closed = True
    close_action(plan_session.db)
    return batch_id


def cancel_plan(plan_session: PlanSession) -> None:
    """Legal at any point. Rolls back every staged step; the DB is untouched."""
    if plan_session.closed:
        raise ValueError("Cannot cancel a closed plan session")
    plan_session.db.rollback()
    plan_session.closed = True
    close_action(plan_session.db)


def _next_batch_id(db: sqlite3.Connection) -> int:
    row = db.execute("SELECT MAX(batch_id) FROM change_log").fetchone()
    return (row[0] or 0) + 1


@dataclass(frozen=True)
class ChangeBatch:
    """One committed plan, as the history screen shows it."""

    batch_id: int
    committed_at: str
    description: str
    move_count: int
    undone: bool


def list_change_history(db: sqlite3.Connection, limit: int = 50) -> list[ChangeBatch]:
    """Newest first. Reads the journal only — never the timetable, which
    stays the single source of truth (CLAUDE.md law 4.1)."""
    rows = db.execute(
        "SELECT batch_id, MIN(committed_at), MIN(description), "
        "       COUNT(DISTINCT seq), MAX(undone_at IS NOT NULL) "
        "FROM change_log GROUP BY batch_id ORDER BY batch_id DESC LIMIT ?",
        (limit,),
    ).fetchall()
    return [
        ChangeBatch(
            batch_id=batch_id,
            committed_at=committed_at,
            description=description,
            move_count=move_count,
            undone=bool(undone),
        )
        for batch_id, committed_at, description, move_count, undone in rows
    ]


@records("Undid a saved plan")
def undo_change(db: sqlite3.Connection, batch_id: int) -> None:
    """Put a committed plan back, exactly.

    Reverses the journalled steps newest-first in one transaction. Refuses
    if the batch is already undone, or if a row it names has since been
    deleted — an honest 'this can no longer be reversed' beats a partial
    restoration.
    """
    rows = db.execute(
        "SELECT id, seq, assignment_id, from_period, undone_at, from_teacher_id, "
        "from_subject_id, to_subject_id FROM change_log "
        "WHERE batch_id = ? ORDER BY seq DESC, id DESC",
        (batch_id,),
    ).fetchall()
    if not rows:
        raise ValueError(f"No change with batch id {batch_id}")
    if any(row[4] is not None for row in rows):
        raise ValueError(f"Change {batch_id} has already been undone")

    missing = [
        row[2]
        for row in rows
        if db.execute("SELECT 1 FROM assignments WHERE id = ?", (row[2],)).fetchone()
        is None
    ]
    if missing:
        raise ValueError(
            f"Cannot undo change {batch_id}: {len(missing)} of its periods no "
            f"longer exist"
        )

    stamp = datetime.now().isoformat(timespec="seconds")
    for row in rows:
        (
            _id,
            _seq,
            assignment_id,
            from_period,
            _undone,
            from_teacher_id,
            from_subject_id,
            to_subject_id,
        ) = row
        if from_period is not None:
            db.execute(
                "UPDATE assignments SET period = ? WHERE id = ?",
                (from_period, assignment_id),
            )
        if from_teacher_id is not None:
            db.execute(
                "UPDATE assignments SET teacher_id = ? WHERE id = ?",
                (from_teacher_id, assignment_id),
            )
        # Only when the change actually rewrote the subject; a column whose
        # subject was left alone must not be overwritten from the journal.
        if from_subject_id is not None and to_subject_id != from_subject_id:
            db.execute(
                "UPDATE assignments SET subject_id = ? WHERE id = ?",
                (from_subject_id, assignment_id),
            )
    db.execute(
        "UPDATE change_log SET undone_at = ? WHERE batch_id = ?", (stamp, batch_id)
    )
    db.commit()


def teachers_free_at(db: sqlite3.Connection, day: int, period: int) -> list[int]:
    """Who is not already teaching at this day and period.

    The tukra half of Req 5, which is a different problem from the regular
    cascade: an extra period is per-day, so it simply goes to a teacher
    whose that period is vacant. The Class Editor's pickers offered every
    teacher, free or not — exactly the information the user needed and did
    not have.
    """
    busy = {
        teacher_id
        for (teacher_id,) in db.execute(
            "SELECT DISTINCT teacher_id FROM assignments WHERE day = ? AND period = ?",
            (day, period),
        )
    }
    return [
        teacher_id
        for (teacher_id,) in db.execute(
            "SELECT id FROM teachers WHERE id != ? AND active = 1 ORDER BY full_name",
            (SENTINEL_TEACHER_ID,),
        )
        if teacher_id not in busy
    ]


# ---------------------------------------------------------------------------
# FEAT-091 §2 — taking a subject off a teacher
#
# The period is NOT deleted. The class still owes that subject at that
# period; it simply has nobody to teach it. Orphaning rather than deleting is
# the same rule a departing teacher's slots follow (CLAUDE.md §7), and here
# it carries extra weight: no table records which subjects a class-section
# takes, so the orphaned row IS how the class keeps its subject while
# unstaffed. Deleting instead would silently shrink the curriculum.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class OrphanColumn:
    """One whole-week regular column with no teacher.

    Column-grained on purpose. `list_open_slots` is row-grained and right to
    be — the Open Slots screen is deliberately slot-first (FEAT-084) — but a
    dropdown offering "this class's unstaffed subjects" must not list the
    same subject five times.
    """

    class_section_id: int
    class_section_name: str
    period: int
    subject_id: Optional[int]
    subject_label: str
    assignment_ids: tuple[int, ...]
    days: tuple[int, ...]

    @property
    def key(self) -> tuple[int, int]:
        return (self.class_section_id, self.period)


def list_class_subjects(
    db: sqlite3.Connection, class_section_id: int
) -> list[tuple[int, str]]:
    """docs/specs/FEAT-096.md §3. The subjects this class-section actually
    teaches — id and canonical name, ordered by name.

    Derived from the class's own regular assignment rows, never from the grade
    capacity rule. That rule ("grades 6-10: 7 subjects") describes periods per
    day, not distinct subjects, and it is wrong for 3 of the 18 live
    class-sections: 7A teaches 6 because one subject occupies two periods, and
    10A/10B teach 8 because the elective block puts two subjects in one period.

    `slot_type = 'regular'` is deliberate: an extra may carry free-text
    `custom_subject` with a NULL `subject_id`, and it is not one of the
    subjects a class is taught.

    An empty result is a real answer — a class whose timetable has not been
    built yet has no subjects, which is why the picker falls back rather than
    offering nothing (§4.1).
    """
    return db.execute(
        "SELECT DISTINCT s.id, s.canonical_name "
        "FROM assignments a JOIN subjects s ON s.id = a.subject_id "
        "WHERE a.class_section_id = ? AND a.slot_type = 'regular' "
        "ORDER BY s.canonical_name",
        (class_section_id,),
    ).fetchall()


def list_orphaned_columns(
    db: sqlite3.Connection, class_section_id: Optional[int] = None
) -> list[OrphanColumn]:
    """docs/specs/FEAT-091.md §2.2. Every unstaffed regular column, newest
    class first, optionally scoped to one class-section."""
    sql = (
        "SELECT a.class_section_id, a.period, cs.name, a.subject_id, "
        "       COALESCE(s.short_form, s.canonical_name), a.id, a.day "
        "FROM assignments a "
        "JOIN class_sections cs ON cs.id = a.class_section_id "
        "LEFT JOIN subjects s ON s.id = a.subject_id "
        "WHERE a.teacher_id = ? AND a.slot_type = 'regular'"
    )
    params: list = [SENTINEL_TEACHER_ID]
    if class_section_id is not None:
        sql += " AND a.class_section_id = ?"
        params.append(class_section_id)
    sql += " ORDER BY a.class_section_id, a.period, a.day"

    grouped: dict[tuple[int, int], dict] = {}
    for cs_id, period, cs_name, subject_id, label, row_id, day in db.execute(
        sql, params
    ):
        entry = grouped.setdefault(
            (cs_id, period),
            {"name": cs_name, "subjects": {}, "ids": [], "days": []},
        )
        entry["subjects"].setdefault(subject_id, label or "(no subject)")
        entry["ids"].append(row_id)
        entry["days"].append(day)

    columns: list[OrphanColumn] = []
    for (cs_id, period), entry in sorted(grouped.items()):
        subjects = entry["subjects"]
        # A partly-orphaned split-regular (Req 12a) can hold two subjects.
        # Naming both is honest; offering it as one pickable subject is not,
        # so subject_id stays None and the caller can see it is ambiguous.
        only_id = next(iter(subjects)) if len(subjects) == 1 else None
        columns.append(
            OrphanColumn(
                class_section_id=cs_id,
                class_section_name=entry["name"],
                period=period,
                subject_id=only_id,
                subject_label=" / ".join(subjects.values()),
                assignment_ids=tuple(sorted(entry["ids"])),
                days=tuple(sorted(set(entry["days"]))),
            )
        )
    return columns


def _column_ids_for_unassign(
    db: sqlite3.Connection, class_section_id: int, period: int
) -> tuple[int, ...]:
    """The five row ids to orphan, or a ValueError saying why this cell is
    not something a staffing change may touch."""
    rows = db.execute(
        "SELECT id, slot_type, group_type FROM assignments "
        "WHERE class_section_id = ? AND period = ?",
        (class_section_id, period),
    ).fetchall()
    if not rows:
        raise ValueError(
            f"class-section {class_section_id} has nothing at period {period}"
        )
    if all(slot_type != "regular" for _, slot_type, _ in rows):
        raise ValueError(
            "this is an extra period, not a weekly column — an extra is one "
            "day's slack and is cleared per day with clear_tukra"
        )
    if any(group_type == "elective_block" for _, _, group_type in rows):
        raise ValueError(
            "this period is an elective block; it spans two sections and is "
            "edited as a block (Req 1)"
        )
    if period == 1 and db.execute(
        "SELECT 1 FROM class_masters WHERE class_section_id = ?",
        (class_section_id,),
    ).fetchone():
        raise ValueError(
            "period 1 is held by this section's class master on all five "
            "days; change the class master instead"
        )
    return tuple(
        sorted(row_id for row_id, slot_type, _ in rows if slot_type == "regular")
    )


def _orphan_rows(db: sqlite3.Connection, assignment_ids: tuple[int, ...]) -> None:
    db.execute(
        "UPDATE assignments SET teacher_id = ? WHERE id IN "
        f"({','.join('?' * len(assignment_ids))})",
        (SENTINEL_TEACHER_ID, *assignment_ids),
    )


def preview_unassign_column(
    db: sqlite3.Connection, class_section_id: int, period: int
) -> list[Violation]:
    """Stage the orphaning, validate, roll back (CLAUDE.md law 4.3)."""
    assignment_ids = _column_ids_for_unassign(db, class_section_id, period)
    try:
        _orphan_rows(db, assignment_ids)
        return run_all_validations(db)
    finally:
        db.rollback()


@records("Unassigned a subject for the week")
def unassign_column(
    db: sqlite3.Connection, class_section_id: int, period: int
) -> None:
    """Take the subject off whoever teaches it, for the whole week, keeping
    the period and the subject. The class now visibly needs a teacher."""
    assignment_ids = _column_ids_for_unassign(db, class_section_id, period)
    _orphan_rows(db, assignment_ids)
    db.commit()


# ---------------------------------------------------------------------------
# FEAT-100 — merging a class's extra periods into one weekly subject
#
# A primary class's extras are whole period columns: class 1 spends period 3
# on Nazra for three days and Islamiat for two, because nothing weekly is owed
# there. Seating a NEW weekly subject means claiming one of those columns —
# five tukra cells become one teacher teaching one subject all five days.
#
# The arithmetic is the whole point. Five slots move from the extra pool to
# the regular pool, so `capacity` and `extras` have to move with them:
# check_conservation compares live row counts against SUM(capacity)*5 and
# SUM(extras)*5, and a merge that touched only the rows would report a
# composition mismatch against counters that no longer describe the class.
# Both halves move together, in one transaction, always — including in the
# preview, or the preview would warn about a mismatch the commit never makes.
#
#   grades 1-3:  5 + 2  ->  6 + 1
#   grades 4-5:  6 + 1  ->  7 + 0
#
# Sum(capacity + extras) is unchanged, so the weekly total is unchanged. The
# 630 stays a consequence of class_sections rather than a number anyone wrote
# down (CLAUDE.md law 5).
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class MergeableColumn:
    """One period column that is all extras, and so could become weekly.

    Column-grained for the same reason OrphanColumn is: the thing the user
    picks is a period, not a cell, and a list that named the same period five
    times would be describing the implementation rather than the choice.
    """

    class_section_id: int
    class_section_name: str
    period: int
    holders: tuple[tuple[int, str], ...]
    labels: tuple[str, ...]


def _column_rows(
    db: sqlite3.Connection, class_section_id: int, period: int
) -> list[tuple]:
    return db.execute(
        "SELECT a.id, a.day, a.slot_type, a.teacher_id, "
        "       COALESCE(a.custom_short, a.custom_subject, s.short_form, '?') "
        "FROM assignments a LEFT JOIN subjects s ON s.id = a.subject_id "
        "WHERE a.class_section_id = ? AND a.period = ? ORDER BY a.day",
        (class_section_id, period),
    ).fetchall()


def list_mergeable_columns(
    db: sqlite3.Connection, class_section_id: Optional[int] = None
) -> list[MergeableColumn]:
    """Every period column that is five extras covering all five days.

    Pure read. A column with an empty cell is not offered: merging rewrites
    five existing rows, and there is nothing to rewrite where no row exists —
    fill the extra first, from the Class Editor.
    """
    clause, params = "", ()
    if class_section_id is not None:
        clause, params = " WHERE id = ?", (class_section_id,)
    sections = db.execute(
        f"SELECT id, name, extras FROM class_sections{clause} ORDER BY id", params
    ).fetchall()
    shorts = dict(db.execute("SELECT id, short_name FROM teachers").fetchall())

    columns: list[MergeableColumn] = []
    for section_id, name, extras in sections:
        if extras < 1:
            continue
        for period in PERIODS:
            rows = _column_rows(db, section_id, period)
            if len(rows) != len(list(DAYS)):
                continue
            if {row[1] for row in rows} != set(DAYS):
                continue
            if any(row[2] != "tukra" for row in rows):
                continue
            holders = tuple(sorted({(row[3], shorts.get(row[3], "?")) for row in rows}))
            columns.append(
                MergeableColumn(
                    class_section_id=section_id,
                    class_section_name=name,
                    period=period,
                    holders=holders,
                    labels=tuple(row[4] for row in rows),
                )
            )
    return columns


def _check_mergeable(
    db: sqlite3.Connection, class_section_id: int, period: int, teacher_id: int
) -> tuple[int, ...]:
    """Guard the merge and return the row ids it will rewrite.

    Raises rather than returning violations: a clash is data, but a request to
    merge a column that is not all-extras is a bug in the caller
    (CLAUDE.md law 4.7).
    """
    counters = db.execute(
        "SELECT capacity, extras FROM class_sections WHERE id = ?",
        (class_section_id,),
    ).fetchone()
    if counters is None:
        raise ValueError(f"No class-section with id={class_section_id}")
    if counters[1] < 1:
        raise ValueError(
            "This class has no extra periods left to merge — all seven of its "
            "periods are already weekly subjects"
        )

    rows = _column_rows(db, class_section_id, period)
    if len(rows) != len(list(DAYS)) or {row[1] for row in rows} != set(DAYS):
        raise ValueError(
            f"Period {period} does not have an assignment on all five days; "
            f"fill the empty extras before merging"
        )
    not_extra = sorted(row[1] for row in rows if row[2] != "tukra")
    if not_extra:
        raise ValueError(
            f"Period {period} is already a weekly subject on day(s) "
            f"{not_extra} — only a column of extras can be merged"
        )

    for day in DAYS:
        if is_cell_protected(db, class_section_id, day, period):
            raise ValueError(
                f"Period {period} is protected on day {day} (class master or "
                f"elective block) and may not be merged"
            )

    # A teacher who already holds some of these cells is not "busy" against
    # himself — those are the very rows being rewritten.
    for day in DAYS:
        if any(row[1] == day and row[3] == teacher_id for row in rows):
            continue
        if teacher_id in teachers_free_at(db, day, period):
            continue
        raise ValueError(
            f"That teacher is already teaching somewhere else on day {day} "
            f"at period {period}"
        )
    return tuple(row[0] for row in rows)


def _apply_merge(
    db: sqlite3.Connection,
    assignment_ids: tuple[int, ...],
    class_section_id: int,
    teacher_id: int,
    subject_id: int,
) -> None:
    """The two halves that must never travel apart."""
    marks = ",".join("?" * len(assignment_ids))
    # custom_subject/custom_short are cleared because they must be: the table
    # CHECK rejects a regular row that still carries a free-text name.
    db.execute(
        f"UPDATE assignments SET slot_type = 'regular', teacher_id = ?, "
        f"subject_id = ?, custom_subject = NULL, custom_short = NULL, "
        f"group_type = 'single', block_id = NULL WHERE id IN ({marks})",
        (teacher_id, subject_id, *assignment_ids),
    )
    db.execute(
        "UPDATE class_sections SET capacity = capacity + 1, extras = extras - 1 "
        "WHERE id = ?",
        (class_section_id,),
    )


def preview_merge_extras(
    db: sqlite3.Connection,
    class_section_id: int,
    period: int,
    teacher_id: int,
    subject_id: int,
) -> list[Violation]:
    """Stage the merge, validate, roll back (CLAUDE.md law 4.3)."""
    assignment_ids = _check_mergeable(db, class_section_id, period, teacher_id)
    try:
        _apply_merge(db, assignment_ids, class_section_id, teacher_id, subject_id)
        return run_all_validations(db)
    finally:
        db.rollback()


@records("Merged extra periods into a weekly subject")
def merge_extras_into_regular(
    db: sqlite3.Connection,
    class_section_id: int,
    period: int,
    teacher_id: int,
    subject_id: int,
) -> None:
    """Turn a whole column of extras into one teacher's weekly subject.

    The class keeps all seven periods and the school keeps its weekly total;
    what changes is that one of this class's extras is now a subject it is
    taught every day. Commit verb.
    """
    assignment_ids = _check_mergeable(db, class_section_id, period, teacher_id)
    _apply_merge(db, assignment_ids, class_section_id, teacher_id, subject_id)
    db.commit()


def _check_unmergeable(
    db: sqlite3.Connection, class_section_id: int, period: int
) -> tuple[int, ...]:
    """Guard the reverse, and return the rows it will rewrite."""
    counters = db.execute(
        "SELECT capacity, extras FROM class_sections WHERE id = ?",
        (class_section_id,),
    ).fetchone()
    if counters is None:
        raise ValueError(f"No class-section with id={class_section_id}")
    capacity, extras = counters
    # capacity + extras is fixed at the length of the school day, so "already
    # has two extras" and "is down to five weekly subjects" are one condition
    # stated from either side. Both are named anyway: a database that had lost
    # that invariant would otherwise meet an IntegrityError from the schema
    # CHECK instead of a sentence it can read.
    if extras >= 2 or capacity <= 5:
        raise ValueError(
            "This class already has its full allowance of extra periods — "
            "it cannot give up another weekly subject"
        )

    rows = _column_rows(db, class_section_id, period)
    if len(rows) != len(list(DAYS)) or {row[1] for row in rows} != set(DAYS):
        raise ValueError(f"Period {period} is not staffed on all five days")
    not_regular = sorted(row[1] for row in rows if row[2] != "regular")
    if not_regular:
        raise ValueError(f"Period {period} is already an extra on day(s) {not_regular}")
    if db.execute(
        "SELECT 1 FROM split_regular_slots WHERE class_section_id = ? AND period = ?",
        (class_section_id, period),
    ).fetchone():
        raise ValueError(
            "This period is a split-regular slot (Req 12a); unregister the "
            "split before turning it back into extras"
        )
    for day in DAYS:
        if is_cell_protected(db, class_section_id, day, period):
            raise ValueError(
                f"Period {period} is protected on day {day} (class master or "
                f"elective block) and may not be turned into extras"
            )
    return tuple(row[0] for row in rows)


def _apply_unmerge(
    db: sqlite3.Connection, assignment_ids: tuple[int, ...], class_section_id: int
) -> None:
    marks = ",".join("?" * len(assignment_ids))
    # subject_id is kept: a tukra may re-teach a regular subject (Req 8), so
    # the column stays legible as what it was until the user renames it.
    db.execute(
        f"UPDATE assignments SET slot_type = 'tukra' WHERE id IN ({marks})",
        assignment_ids,
    )
    db.execute(
        "UPDATE class_sections SET capacity = capacity - 1, extras = extras + 1 "
        "WHERE id = ?",
        (class_section_id,),
    )


def preview_unmerge_regular(
    db: sqlite3.Connection, class_section_id: int, period: int
) -> list[Violation]:
    """Stage the reverse, validate, roll back (CLAUDE.md law 4.3)."""
    assignment_ids = _check_unmergeable(db, class_section_id, period)
    try:
        _apply_unmerge(db, assignment_ids, class_section_id)
        return run_all_validations(db)
    finally:
        db.rollback()


@records("Turned a weekly subject back into extra periods")
def unmerge_regular_into_extras(
    db: sqlite3.Connection, class_section_id: int, period: int
) -> None:
    """The reverse of a merge: give the class back its slack. Commit verb."""
    assignment_ids = _check_unmergeable(db, class_section_id, period)
    _apply_unmerge(db, assignment_ids, class_section_id)
    db.commit()
