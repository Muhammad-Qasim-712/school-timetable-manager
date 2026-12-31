"""Database connection, schema initialization, and seed loading.

Data layer only (CLAUDE.md law 4.2): no validation logic, no queries/joins
beyond what's needed to verify seed integrity, no UI. See
docs/specs/P0_data_foundation.md for the full contract.
"""

from __future__ import annotations

import os
import shutil
import sqlite3
import sys
from datetime import datetime
from pathlib import Path
from typing import Optional


def _resource_base_dir() -> Path:
    # Frozen (PyInstaller onefile): the seed file ships as a bundled
    # read-only resource inside the payload, extracted to _MEIPASS at
    # runtime — not next to the .exe (that path is for persistent/writable
    # data, see timetable/app.py's DEFAULT_DB_PATH).
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    return Path(__file__).resolve().parent.parent


def resolve_seed_path(base_dir: Path) -> Path:
    """The school's own roster when this computer has one, else the demo.

    This repository is public, so the real roster is git-ignored under
    data/private/ and a fresh clone never contains it. build.py bundles
    whichever file this returns at the same relative path, so the packaged
    app makes the same choice.
    """
    private = base_dir / "data" / "private" / "seed_data.sql"
    return private if private.exists() else base_dir / "data" / "demo_seed.sql"


DEFAULT_SEED_PATH = str(resolve_seed_path(_resource_base_dir()))

SCHEMA_SQL = """
CREATE TABLE teachers (
    id             INTEGER PRIMARY KEY,
    full_name      TEXT NOT NULL CHECK (full_name <> ''),
    short_name     TEXT NOT NULL CHECK (short_name <> ''),
    designation    TEXT,
    target_periods INTEGER NOT NULL CHECK (target_periods BETWEEN 0 AND 40),
    active         INTEGER NOT NULL DEFAULT 1,
    left_date      TEXT
);

CREATE TABLE subjects (
    id             INTEGER PRIMARY KEY,
    canonical_name TEXT NOT NULL UNIQUE CHECK (canonical_name <> ''),
    short_form     TEXT NOT NULL CHECK (short_form <> '' AND LENGTH(short_form) <= 12)
);

CREATE TABLE class_sections (
    id       INTEGER PRIMARY KEY,
    name     TEXT NOT NULL UNIQUE CHECK (name <> ''),
    grade    TEXT NOT NULL CHECK (
                 grade <> '' AND CAST(grade AS INTEGER) >= 1 AND CAST(grade AS INTEGER) <= 10
             ),
    section  TEXT,
    capacity INTEGER NOT NULL CHECK (capacity IN (5, 6, 7)),
    extras   INTEGER NOT NULL DEFAULT 0 CHECK (extras IN (0, 1, 2))
);

CREATE TABLE assignments (
    id                INTEGER PRIMARY KEY,
    teacher_id        INTEGER NOT NULL REFERENCES teachers(id) ON DELETE RESTRICT,
    class_section_id  INTEGER NOT NULL REFERENCES class_sections(id) ON DELETE RESTRICT,
    day               INTEGER NOT NULL CHECK (day BETWEEN 1 AND 5),
    period            INTEGER NOT NULL CHECK (period BETWEEN 1 AND 7),
    slot_type         TEXT NOT NULL DEFAULT 'regular'
                      CHECK (slot_type IN ('regular', 'tukra')),
    subject_id        INTEGER REFERENCES subjects(id) ON DELETE RESTRICT,
    custom_subject    TEXT,
    custom_short      TEXT CHECK (custom_short IS NULL OR LENGTH(custom_short) <= 12),
    group_type        TEXT NOT NULL DEFAULT 'single'
                      CHECK (group_type IN ('single', 'combined_AB', 'elective_block')),
    block_id          INTEGER REFERENCES elective_blocks(id) ON DELETE RESTRICT,
    CHECK (
        (slot_type = 'regular' AND subject_id IS NOT NULL AND custom_subject IS NULL)
        OR (slot_type = 'tukra' AND (
                (subject_id IS NOT NULL AND custom_subject IS NULL)
             OR (subject_id IS NULL AND custom_subject IS NOT NULL)
        ))
    )
);

CREATE TABLE elective_blocks (
    id                  INTEGER PRIMARY KEY,
    grade               TEXT NOT NULL,
    day                 INTEGER NOT NULL CHECK (day BETWEEN 1 AND 5),
    period              INTEGER NOT NULL CHECK (period BETWEEN 1 AND 7),
    computer_teacher_id INTEGER NOT NULL REFERENCES teachers(id) ON DELETE RESTRICT,
    bio_teacher_id      INTEGER NOT NULL REFERENCES teachers(id) ON DELETE RESTRICT,
    computer_room_id    INTEGER REFERENCES class_sections(id) ON DELETE RESTRICT,
    bio_room_id         INTEGER REFERENCES class_sections(id) ON DELETE RESTRICT
);

CREATE TABLE class_masters (
    id                INTEGER PRIMARY KEY,
    teacher_id        INTEGER NOT NULL REFERENCES teachers(id) ON DELETE RESTRICT,
    class_section_id  INTEGER NOT NULL REFERENCES class_sections(id) ON DELETE RESTRICT,
    subject_id        INTEGER NOT NULL REFERENCES subjects(id) ON DELETE RESTRICT,
    UNIQUE (class_section_id)
);
"""


class SeedError(Exception):
    """Raised if seed data fails validation (post-load check or constraint violation)."""


def _is_memory_path(db_path: str) -> bool:
    return db_path == ":memory:"


CHANGE_LOG_SQL = """
CREATE TABLE IF NOT EXISTS change_log (
    id            INTEGER PRIMARY KEY,
    batch_id      INTEGER NOT NULL,
    seq           INTEGER NOT NULL,
    assignment_id INTEGER NOT NULL,
    from_period   INTEGER,
    to_period     INTEGER,
    description   TEXT NOT NULL,
    committed_at  TEXT NOT NULL,
    undone_at     TEXT
);
CREATE INDEX IF NOT EXISTS idx_change_log_batch ON change_log (batch_id);
"""


SPLIT_REGISTRY_SQL = """
CREATE TABLE IF NOT EXISTS split_regular_slots (
    class_section_id INTEGER NOT NULL,
    period           INTEGER NOT NULL,
    PRIMARY KEY (class_section_id, period)
);
"""


def ensure_split_registry(db: sqlite3.Connection) -> None:
    """docs/specs/FEAT-090.md §5. Records which periods are DELIBERATELY
    split across the week (Req 12a's P.St/TJQ slots).

    Without this there is no way to tell a sanctioned split from a subject
    accidentally fragmented across two periods: both look like a period with
    two parts whose days partition cleanly, which is why
    `check_split_regular` called the damage legitimate and reported nothing.

    On first creation the registry is backfilled from whatever multi-part
    columns already exist, because those are the school's real, working
    timetable — flagging them would be calling correct data an error.
    """
    already = db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='split_regular_slots'"
    ).fetchone()
    db.executescript(SPLIT_REGISTRY_SQL)
    if already:
        return
    db.execute(
        "INSERT OR IGNORE INTO split_regular_slots (class_section_id, period) "
        "SELECT class_section_id, period FROM assignments WHERE slot_type = 'regular' "
        "GROUP BY class_section_id, period "
        "HAVING COUNT(DISTINCT teacher_id || '-' || IFNULL(subject_id, 0)) > 1"
    )
    db.commit()


ACTION_LOG_SQL = """
CREATE TABLE IF NOT EXISTS action_log (
    id           INTEGER PRIMARY KEY,
    description  TEXT NOT NULL,
    committed_at TEXT NOT NULL,
    undone_at    TEXT
);

CREATE TABLE IF NOT EXISTS action_step (
    id            INTEGER PRIMARY KEY,
    action_id     INTEGER REFERENCES action_log(id),
    op            TEXT NOT NULL CHECK (op IN ('insert', 'update', 'delete')),
    assignment_id INTEGER NOT NULL,
    before_row    TEXT,
    after_row     TEXT
);

CREATE TABLE IF NOT EXISTS action_recording (
    id         INTEGER PRIMARY KEY CHECK (id = 1),
    action_id  INTEGER,
    suppressed INTEGER NOT NULL DEFAULT 0
);

INSERT OR IGNORE INTO action_recording (id, action_id, suppressed) VALUES (1, NULL, 0);
"""

# Recording lives in triggers rather than in a helper called beside every
# write. Recon for FEAT-097 found 27 write statements to `assignments` across
# three modules; a call-site helper is correct only while every present and
# future author remembers, and a history that is silently 90% complete is worse
# than none because it looks complete. Triggers make the coverage structural —
# they capture writes from code that has never heard of this feature, including
# code not yet written.
#
# `json_object` is core SQLite (JSON1, built in since 3.38), so this adds no
# dependency. The images carry all eleven columns because reversing a DELETE
# means re-inserting the entire row, id included.
ACTION_TRIGGER_SQL = """
CREATE TRIGGER IF NOT EXISTS assignments_after_insert
AFTER INSERT ON assignments
WHEN (SELECT suppressed FROM action_recording WHERE id = 1) = 0
BEGIN
    INSERT INTO action_step (action_id, op, assignment_id, before_row, after_row)
    VALUES (
        (SELECT action_id FROM action_recording WHERE id = 1),
        'insert', NEW.id, NULL, json_object(
            'id', NEW.id,
            'teacher_id', NEW.teacher_id,
            'class_section_id', NEW.class_section_id,
            'day', NEW.day,
            'period', NEW.period,
            'slot_type', NEW.slot_type,
            'subject_id', NEW.subject_id,
            'custom_subject', NEW.custom_subject,
            'custom_short', NEW.custom_short,
            'group_type', NEW.group_type,
            'block_id', NEW.block_id
        )
    );
END;

CREATE TRIGGER IF NOT EXISTS assignments_after_update
AFTER UPDATE ON assignments
WHEN (SELECT suppressed FROM action_recording WHERE id = 1) = 0
BEGIN
    INSERT INTO action_step (action_id, op, assignment_id, before_row, after_row)
    VALUES (
        (SELECT action_id FROM action_recording WHERE id = 1),
        'update', NEW.id, json_object(
            'id', OLD.id,
            'teacher_id', OLD.teacher_id,
            'class_section_id', OLD.class_section_id,
            'day', OLD.day,
            'period', OLD.period,
            'slot_type', OLD.slot_type,
            'subject_id', OLD.subject_id,
            'custom_subject', OLD.custom_subject,
            'custom_short', OLD.custom_short,
            'group_type', OLD.group_type,
            'block_id', OLD.block_id
        ), json_object(
            'id', NEW.id,
            'teacher_id', NEW.teacher_id,
            'class_section_id', NEW.class_section_id,
            'day', NEW.day,
            'period', NEW.period,
            'slot_type', NEW.slot_type,
            'subject_id', NEW.subject_id,
            'custom_subject', NEW.custom_subject,
            'custom_short', NEW.custom_short,
            'group_type', NEW.group_type,
            'block_id', NEW.block_id
        )
    );
END;

CREATE TRIGGER IF NOT EXISTS assignments_after_delete
AFTER DELETE ON assignments
WHEN (SELECT suppressed FROM action_recording WHERE id = 1) = 0
BEGIN
    INSERT INTO action_step (action_id, op, assignment_id, before_row, after_row)
    VALUES (
        (SELECT action_id FROM action_recording WHERE id = 1),
        'delete', OLD.id, json_object(
            'id', OLD.id,
            'teacher_id', OLD.teacher_id,
            'class_section_id', OLD.class_section_id,
            'day', OLD.day,
            'period', OLD.period,
            'slot_type', OLD.slot_type,
            'subject_id', OLD.subject_id,
            'custom_subject', OLD.custom_subject,
            'custom_short', OLD.custom_short,
            'group_type', OLD.group_type,
            'block_id', OLD.block_id
        ), NULL
    );
END;
"""

# docs/specs/FEAT-100.md §5. The action log above records `assignments` and
# nothing else, which was complete for as long as every mutation was a change
# of rows. Merging extras into a weekly subject is not: it moves five rows AND
# the class-section's regular/extra split, and those two have to travel
# together or `check_conservation` reports a composition mismatch. An undo that
# restored the rows and left the counters merged would break the 630 invariant
# silently — worse than an undo that refused — so the journal learns the second
# table.
#
# `AFTER UPDATE OF capacity, extras` and not a bare AFTER UPDATE: renaming a
# section is not a schedule change and has nothing to put on the undo stack.
CAPACITY_LOG_SQL = """
CREATE TABLE IF NOT EXISTS action_capacity_step (
    id               INTEGER PRIMARY KEY,
    action_id        INTEGER REFERENCES action_log(id),
    class_section_id INTEGER NOT NULL,
    before_capacity  INTEGER NOT NULL,
    before_extras    INTEGER NOT NULL,
    after_capacity   INTEGER NOT NULL,
    after_extras     INTEGER NOT NULL
);

CREATE TRIGGER IF NOT EXISTS class_sections_after_update
AFTER UPDATE OF capacity, extras ON class_sections
WHEN (SELECT suppressed FROM action_recording WHERE id = 1) = 0
BEGIN
    INSERT INTO action_capacity_step (
        action_id, class_section_id,
        before_capacity, before_extras, after_capacity, after_extras
    )
    VALUES (
        (SELECT action_id FROM action_recording WHERE id = 1),
        OLD.id, OLD.capacity, OLD.extras, NEW.capacity, NEW.extras
    );
END;
"""

# FEAT-102. Undo journalled assignments and (since FEAT-100) the class
# counters, but not elective_blocks. Pairing Comp/Bio creates blocks AND
# re-points rows at them; undoing only the rows would leave orphan blocks that
# the Electives tab still lists. Inserts are journalled so undo can delete
# them, and updates (move_block, edit_elective_block) with their old values so
# undo can put them back — the second was already broken before FEAT-102.
BLOCK_LOG_SQL = """
CREATE TABLE IF NOT EXISTS action_block_step (
    id         INTEGER PRIMARY KEY,
    action_id  INTEGER REFERENCES action_log(id),
    op         TEXT NOT NULL CHECK (op IN ('insert', 'update')),
    block_id   INTEGER NOT NULL,
    before_row TEXT
);

CREATE TRIGGER IF NOT EXISTS elective_blocks_after_insert
AFTER INSERT ON elective_blocks
WHEN (SELECT suppressed FROM action_recording WHERE id = 1) = 0
BEGIN
    INSERT INTO action_block_step (action_id, op, block_id, before_row)
    VALUES ((SELECT action_id FROM action_recording WHERE id = 1), 'insert', NEW.id, NULL);
END;

CREATE TRIGGER IF NOT EXISTS elective_blocks_after_update
AFTER UPDATE ON elective_blocks
WHEN (SELECT suppressed FROM action_recording WHERE id = 1) = 0
BEGIN
    INSERT INTO action_block_step (action_id, op, block_id, before_row)
    VALUES (
        (SELECT action_id FROM action_recording WHERE id = 1), 'update', OLD.id,
        json_object(
            'grade', OLD.grade, 'day', OLD.day, 'period', OLD.period,
            'computer_teacher_id', OLD.computer_teacher_id,
            'bio_teacher_id', OLD.bio_teacher_id,
            'computer_room_id', OLD.computer_room_id,
            'bio_room_id', OLD.bio_room_id
        )
    );
END;
"""

SCHEMA_VERSION = 2

# Subjects the school teaches that a database created earlier may not know
# about. Seeded into new databases by the seed file and added to existing
# ones by ensure_seed_subjects — see docs/specs/FEAT-100.md §2.
REQUIRED_SUBJECTS = (("Computer Science", "CS"),)


def _sql_statements(script: str) -> list[str]:
    """Split a script into statements, keeping CREATE TRIGGER bodies whole.

    A trigger contains its own semicolons between BEGIN and END, so a naive
    split on ';' would tear one in half.
    """
    statements: list[str] = []
    current: list[str] = []
    depth = 0
    for line in script.splitlines():
        stripped = line.strip()
        current.append(line)
        upper = stripped.upper()
        if upper.startswith("BEGIN") and depth == 0 and any(
            "CREATE TRIGGER" in part.upper() for part in current
        ):
            depth = 1
        elif upper.startswith("END;") and depth:
            depth = 0
            statements.append("\n".join(current))
            current = []
        elif stripped.endswith(";") and depth == 0:
            statements.append("\n".join(current))
            current = []
    leftover = "\n".join(current).strip()
    if leftover:
        statements.append(leftover)
    return [s for s in (x.strip() for x in statements) if s]


def ensure_action_log(db: sqlite3.Connection) -> None:
    """docs/specs/FEAT-097.md §6. Creates the action history and its triggers,
    and moves the database from schema version 1 to 2.

    Idempotent: returns immediately once `user_version` is already 2, so it is
    safe on every open. Additive: no existing table is altered and no row is
    touched, which for the school's live 630-period timetable is the only
    acceptable upgrade.

    Rollback-on-failure is real rather than aspirational — SQLite makes DDL
    transactional, so a failure part-way leaves no table, no trigger, and
    `user_version` still 1. The app then keeps running on the old schema
    instead of on half a new one.
    """
    if db.execute("PRAGMA user_version").fetchone()[0] >= SCHEMA_VERSION:
        return
    # NOT executescript: sqlite3's executescript implicitly COMMITS any open
    # transaction before it runs, which silently discarded the BEGIN below and
    # left the tables behind when the trigger script failed. Statements are
    # executed individually so the whole upgrade really is one transaction.
    statements = [
        statement
        for chunk in (ACTION_LOG_SQL, ACTION_TRIGGER_SQL)
        for statement in _sql_statements(chunk)
    ]
    try:
        db.execute("BEGIN")
        for statement in statements:
            db.execute(statement)
        db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        db.commit()
    except Exception:
        db.rollback()
        raise


def ensure_capacity_log(db: sqlite3.Connection) -> None:
    """docs/specs/FEAT-100.md §5. Creates the class_sections journal and its
    trigger, so a merge's capacity/extras move is undoable along with its rows.

    Unversioned and idempotent, like ensure_split_registry rather than like
    ensure_action_log: this is one table and one trigger, both guarded by
    IF NOT EXISTS, so running it on every open costs nothing and needs no
    user_version gate to stay correct. Must be called AFTER ensure_action_log —
    the trigger body reads action_recording.

    Not executescript: it implicitly COMMITs any open transaction, which is the
    trap already documented on ensure_action_log.
    """
    for statement in _sql_statements(CAPACITY_LOG_SQL):
        db.execute(statement)


def ensure_block_log(db: sqlite3.Connection) -> None:
    """docs/specs/FEAT-102.md §4. The elective_blocks journal and its two
    triggers. Same contract as ensure_capacity_log: idempotent, run on every
    open, AFTER ensure_action_log, never via executescript."""
    for statement in _sql_statements(BLOCK_LOG_SQL):
        db.execute(statement)


def ensure_change_log(db: sqlite3.Connection) -> None:
    """docs/specs/FEAT-090.md §3. Creates the undo journal if it is absent.

    Idempotent and additive, so a database created before this feature
    gains the table on the next open rather than needing to be rebuilt —
    which for the school's live timetable is the only acceptable upgrade.

    The journal records TRANSITIONS (which period a row came from and went
    to, and since FEAT-091 which teacher and subject), never timetable
    state: the assignments table stays the single source of truth and is
    never read back from here (CLAUDE.md law 4.1).

    FEAT-091 added the four teacher/subject columns. They are added by
    ALTER TABLE rather than by changing CHANGE_LOG_SQL alone, because a
    database created before that feature already has the table and
    CREATE TABLE IF NOT EXISTS would silently leave it short a column —
    undo would then fail on a journal it had itself written. Same additive,
    idempotent treatment ensure_split_registry already gets, and for the
    same reason: the school's live timetable cannot be rebuilt.
    """
    db.executescript(CHANGE_LOG_SQL)
    existing = {row[1] for row in db.execute("PRAGMA table_info(change_log)")}
    for column in (
        "from_teacher_id",
        "to_teacher_id",
        "from_subject_id",
        "to_subject_id",
    ):
        if column not in existing:
            db.execute(f"ALTER TABLE change_log ADD COLUMN {column} INTEGER")


def ensure_seed_subjects(db: sqlite3.Connection) -> None:
    """docs/specs/FEAT-100.md §2. Adds subjects the curriculum has gained since
    the database was created.

    The seed file only ever reaches a NEW database — load_seed runs on creation
    and never again — so a subject added to the seed file would be
    invisible to the school's live timetable, which cannot be rebuilt. Same
    additive, idempotent treatment ensure_change_log already gets, for the same
    reason.

    No id is named: importer.replace_roster deletes and re-inserts every
    subject with fresh sequential ids, so a literal id is not a thing any
    caller may depend on.
    """
    for canonical, short in REQUIRED_SUBJECTS:
        db.execute(
            "INSERT INTO subjects (canonical_name, short_form) "
            "SELECT ?, ? WHERE NOT EXISTS "
            "(SELECT 1 FROM subjects WHERE canonical_name = ?)",
            (canonical, short, canonical),
        )


def init_db(db_path: str) -> sqlite3.Connection:
    """Initialize a fresh SQLite database at db_path with schema + sentinel teacher.

    Creates all 6 tables with CHECK/FK constraints, sets PRAGMA foreign_keys = ON
    and PRAGMA user_version = 1, and inserts the sentinel teacher (id=0,
    "Unassigned"). Raises FileExistsError if db_path already exists (never
    silently overwrites). On any setup failure, the partially-created .db file
    is deleted before re-raising — either a valid DB exists, or none does.
    """
    is_memory = _is_memory_path(db_path)

    if not is_memory and Path(db_path).exists():
        raise FileExistsError(f"Database already exists at {db_path}")

    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA foreign_keys = ON")

    try:
        conn.executescript(SCHEMA_SQL)
        ensure_change_log(conn)
        ensure_split_registry(conn)
        conn.execute("PRAGMA user_version = 1")
        ensure_action_log(conn)
        ensure_capacity_log(conn)
        ensure_block_log(conn)
        conn.execute(
            "INSERT INTO teachers "
            "(id, full_name, short_name, designation, target_periods, active, left_date) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (0, "Unassigned", "—", None, 0, 1, None),
        )
        conn.commit()
    except Exception:
        conn.close()
        if not is_memory and Path(db_path).exists():
            os.remove(db_path)
        raise

    return conn


def load_seed(db: sqlite3.Connection, seed_file: Optional[str] = None) -> None:
    """Load seed data (teachers, subjects, class_sections) into db.

    Defaults to DEFAULT_SEED_PATH (see resolve_seed_path); seed_file overrides for tests. Raises FileNotFoundError if the seed
    file is missing (no retry/prompt — the data layer stays pure). Raises
    SeedError if the seed violates constraints or fails post-load assertions;
    the underlying DB error is chained via `from e`.
    """
    if seed_file is None:
        seed_file = DEFAULT_SEED_PATH

    seed_path = Path(seed_file)
    if not seed_path.exists():
        raise FileNotFoundError(f"Seed file not found: {seed_file}")

    seed_sql = seed_path.read_text(encoding="utf-8")

    try:
        db.executescript(seed_sql)

        cursor = db.cursor()

        # These checks are deliberately STRUCTURAL, not census-taking. They
        # used to assert "28 teachers, 16 subjects, 18 class-sections, 630
        # slots" — the exact shape of one particular roster — which made the
        # loader reject the school's real data the moment it differed by a
        # single teacher, and hard-coded the very 630 that CLAUDE.md law 5
        # forbids hard-coding. The total is a *consequence* of
        # class_sections, so what is verified here is that the roster is
        # internally coherent, not that it matches a remembered census.
        teacher_count = cursor.execute(
            "SELECT COUNT(*) FROM teachers WHERE id != 0"
        ).fetchone()[0]
        if teacher_count < 1:
            raise AssertionError("Seed contains no teachers")

        sentinel = cursor.execute("SELECT * FROM teachers WHERE id=0").fetchone()
        if sentinel is None:
            raise AssertionError("Sentinel teacher id=0 missing")
        if sentinel[1] != "Unassigned":
            raise AssertionError(
                f"Sentinel name must be 'Unassigned', got '{sentinel[1]}'"
            )

        subject_count = cursor.execute("SELECT COUNT(*) FROM subjects").fetchone()[0]
        if subject_count < 1:
            raise AssertionError("Seed contains no subjects")

        class_count = cursor.execute("SELECT COUNT(*) FROM class_sections").fetchone()[
            0
        ]
        if class_count < 1:
            raise AssertionError("Seed contains no class-sections")

        # Every class-section's regular subjects plus its extras must fill the
        # school day exactly — that is the real invariant, and the one that
        # makes the derived weekly total trustworthy whatever the roster is.
        # Imported locally: db.py is the foundation layer, and a module-level
        # import of views would invert the dependency direction for what is
        # only a structural constant.
        from timetable.views import PERIODS

        periods_per_day = len(list(PERIODS))
        bad = cursor.execute(
            "SELECT name, capacity, extras FROM class_sections "
            "WHERE capacity + extras != ?",
            (periods_per_day,),
        ).fetchall()
        if bad:
            detail = ", ".join(f"{n} ({c}+{e})" for n, c, e in bad)
            raise AssertionError(
                f"Every class-section must fill all {periods_per_day} periods of "
                f"the day (capacity + extras); these do not: {detail}"
            )

        library = cursor.execute(
            "SELECT * FROM subjects WHERE canonical_name='Library'"
        ).fetchone()
        if library is not None:
            raise AssertionError("Library must not exist as a subject in the seed")

        masters_count = cursor.execute("SELECT COUNT(*) FROM class_masters").fetchone()[
            0
        ]
        if masters_count != 0:
            raise AssertionError(
                f"class_masters must be empty after seed, got {masters_count} rows"
            )

        blocks_count = cursor.execute(
            "SELECT COUNT(*) FROM elective_blocks"
        ).fetchone()[0]
        if blocks_count != 0:
            raise AssertionError(
                f"elective_blocks must be empty after seed, got {blocks_count} rows"
            )

        db.commit()

    except (sqlite3.IntegrityError, AssertionError) as e:
        db.rollback()
        raise SeedError(f"Seed validation failed: {e}") from e


def create_fresh_db(
    db_path: str, seed_file: Optional[str] = None
) -> sqlite3.Connection:
    """Orchestrator: create a fresh database with schema + seed, atomically.

    Calls init_db() then load_seed(). On any failure, closes the connection
    and deletes the .db file (for real paths; :memory: has nothing to
    delete), then re-raises. Either a fully-valid DB exists at db_path, or no
    file exists — never a half-built one.

    seed_file overrides the production seed; reseed_for_test() uses it to
    build the suite's stable fixture roster.
    """
    is_memory = _is_memory_path(db_path)

    conn = init_db(db_path)

    try:
        load_seed(conn, seed_file=seed_file)
        # After the seed, never before: both seed files carry
        # "PRAGMA user_version = 1", so a migration run earlier is undone by
        # loading them.
        ensure_action_log(conn)
        ensure_capacity_log(conn)
        ensure_block_log(conn)
        conn.commit()
    except Exception:
        conn.close()
        if not is_memory and Path(db_path).exists():
            os.remove(db_path)
        raise

    return conn


TEST_SEED_PATH = str(
    Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "test_seed.sql"
)


def reseed_for_test() -> sqlite3.Connection:
    """Create an in-memory SQLite database, fully seeded, for pytest use.

    Reuses create_fresh_db(':memory:') so tests exercise the same code path
    as production (single source of truth).

    Seeded from tests/fixtures/test_seed.sql, NOT from the default seed.
    That one may be the school's real roster: it changes when a
    teacher joins or leaves, and every test that names a teacher id or
    asserts a violation count would break each time it did. A test fixture
    has to be stable to be a fixture at all, so the suite pins its own
    synthetic roster and the real data is exercised separately (by the
    importer tests, which read whatever roster they are given).
    """
    return create_fresh_db(":memory:", seed_file=TEST_SEED_PATH)


def backup_database(db_path: str, backup_dir: str) -> str:
    """docs/specs/FEAT-070.md §2.2. Copies the live .db file to backup_dir
    with a timestamped name, never overwriting an existing backup. Raises
    FileNotFoundError if db_path doesn't exist.
    """
    if not Path(db_path).exists():
        raise FileNotFoundError(f"No database file at {db_path}")
    Path(backup_dir).mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    dest = Path(backup_dir) / f"timetable_backup_{timestamp}.db"
    if dest.exists():
        raise FileExistsError(f"Backup destination already exists: {dest}")
    shutil.copy2(db_path, dest)
    return str(dest)
