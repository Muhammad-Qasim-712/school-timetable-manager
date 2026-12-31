"""Pytest configuration and fixtures for School Timetable Manager tests."""

import pytest
import sqlite3
from pathlib import Path


@pytest.fixture
def db():
    """
    Pytest fixture: provides a fresh, fully-seeded in-memory SQLite connection.
    Auto-closes after each test.

    Usage in tests:
        def test_something(db):
            # db is an open :memory: connection, fresh per test
            cursor = db.cursor()
            # ... test logic ...
            # Auto-closed by fixture teardown
    """
    # Import here to avoid circular imports and allow tests to run even if
    # timetable.db module doesn't exist yet
    try:
        from timetable.db import reseed_for_test

        conn = reseed_for_test()
    except ImportError:
        # If timetable.db doesn't exist yet, create an in-memory DB with schema + seed
        conn = sqlite3.connect(":memory:")
        conn.execute("PRAGMA foreign_keys = ON")
        _create_schema(conn)
        _load_seed_data(conn)

    yield conn
    conn.close()


@pytest.fixture
def golden_timetable_db(db):
    """A fully-built timetable on top of the real seed data: all 630 cells
    filled (570 regular + 60 tukra), the 10-A/10-B split-regular slot, both
    grade 9/10 elective blocks, and 3 synthesized class_masters rows (see
    docs/specs/FEAT-016.md §2.6-2.9). Depends on `db` (above), itself
    wrapping reseed_for_test(), so this fixture always starts from a fresh,
    correctly-seeded connection before the golden assignments are layered
    on top. target_periods is never modified — the real seed's 27 teachers
    sum to 615, not 630 (FEAT-016.md §2.4.5), so check_period_counts is
    expected to report a small, exact, pinned set of violations reconciling
    that gap; the other six check_* functions are expected to return []."""
    from tests.golden_fixture import build_golden_timetable

    build_golden_timetable(db)
    return db


@pytest.fixture
def db_with_schema_only():
    """
    Pytest fixture: provides an in-memory SQLite connection with schema
    (but no seed data loaded). Useful for testing schema constraints
    without the overhead of loading seed data.
    """
    conn = sqlite3.connect(":memory:")
    conn.execute("PRAGMA foreign_keys = ON")
    _create_schema(conn)
    yield conn
    conn.close()


def _create_schema(conn):
    """Helper to create the database schema (used when db module not available)."""
    conn.executescript("""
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
        grade    TEXT NOT NULL CHECK (grade <> '' AND CAST(grade AS INTEGER) >= 1 AND CAST(grade AS INTEGER) <= 10),
        section  TEXT,
        capacity INTEGER NOT NULL CHECK (capacity IN (5, 6, 7)),
        extras   INTEGER NOT NULL DEFAULT 0 CHECK (extras IN (0, 1, 2))
    );

    CREATE TABLE assignments (
        id             INTEGER PRIMARY KEY,
        teacher_id     INTEGER NOT NULL REFERENCES teachers(id) ON DELETE RESTRICT,
        class_section_id INTEGER NOT NULL REFERENCES class_sections(id) ON DELETE RESTRICT,
        day            INTEGER NOT NULL CHECK (day BETWEEN 1 AND 5),
        period         INTEGER NOT NULL CHECK (period BETWEEN 1 AND 7),
        slot_type      TEXT NOT NULL DEFAULT 'regular'
                       CHECK (slot_type IN ('regular','tukra')),
        subject_id     INTEGER REFERENCES subjects(id) ON DELETE RESTRICT,
        custom_subject TEXT,
        custom_short   TEXT CHECK (custom_short IS NULL OR LENGTH(custom_short) <= 12),
        group_type     TEXT NOT NULL DEFAULT 'single'
                       CHECK (group_type IN ('single','combined_AB','elective_block')),
        block_id       INTEGER REFERENCES elective_blocks(id) ON DELETE RESTRICT,
        CHECK (
          (slot_type='regular' AND subject_id IS NOT NULL AND custom_subject IS NULL)
          OR (slot_type='tukra' AND (
                (subject_id IS NOT NULL AND custom_subject IS NULL)
             OR (subject_id IS NULL     AND custom_subject IS NOT NULL)))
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
    """)
    conn.commit()


def _load_seed_data(conn):
    """Helper to load seed data from the demo seed file."""
    # Find demo_seed.sql relative to this file
    seed_path = Path(__file__).parent.parent / "data" / "demo_seed.sql"

    if seed_path.exists():
        with open(seed_path, "r") as f:
            sql = f.read()
            # Execute the SQL script
            conn.executescript(sql)
            conn.commit()
    # If seed file doesn't exist, the schema is still created (empty DB for schema tests)
