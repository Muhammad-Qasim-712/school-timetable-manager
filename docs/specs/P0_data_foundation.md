# P0 — Data Foundation Build Spec

**Phase:** P0 (foundational layer; gates all downstream development)  
**Features:** FEAT-001 (Schema & DB init), FEAT-002 (Seed loader), FEAT-003 (Domain models)  
**Upstream deps:** None  
**Downstream gates:** All of P1–P7 (no logic, views, or UI possible without this foundation)

---

## 1. Goal

Phase P0 delivers the lowest layer of the timetable manager: a local SQLite database initialized with a complete schema, seeded with school data (27 teachers, 16 subjects, 18 class-sections), and pure Python dataclasses modeling the domain. This layer is read-only (P0 creates and seeds only; mutations come in P4). It gates all later phases because:

- **Single source of truth.** All subsequent views, validations, and exports derive from the `assignments` table plus `class_sections`, `class_masters`, and `elective_blocks`; nothing is duplicated.
- **Structural integrity.** CHECK constraints, foreign keys, and the sentinel "Unassigned" teacher (id=0) are in place before any code above relies on them.
- **Domain invariants established.** The schema structure (per-day grain, tukra constraints, split-regular support) is locked in; validation logic in P1 will enforce them, not invent them.
- **Test harness ready.** Seed loading and in-memory `:memory:` databases allow P1–P4 to test against realistic data without touching disk.

---

## 2. Functional Requirements

### 2.1 FEAT-001: Schema & DB init

**Function signatures:**

```python
def init_db(db_path: str) -> sqlite3.Connection:
    """
    Initialize a fresh SQLite database at db_path with schema + sentinel teacher.
    
    Args:
        db_path: Absolute path to the .db file (e.g., "data/timetable.db")
    
    Returns:
        An open sqlite3.Connection with foreign keys and CHECK constraints enabled.
    
    On first call:
        - Creates all 6 tables (teachers, subjects, class_sections, assignments, 
          elective_blocks, class_masters) with all CHECK + FK constraints.
        - Inserts the sentinel teacher: id=0, full_name="Unassigned", short_name="".
        - If db_path already exists, raises FileExistsError (never silently overwrite).
        - **Atomic:** Wraps schema + sentinel in a single transaction. On any failure,
          rolls back the transaction AND deletes the partially-created .db file, so 
          no half-built database remains. Then re-raises the error.
    
    Raises:
        FileExistsError if db_path exists.
        sqlite3.OperationalError (or other exception) if setup fails; .db file is 
                                 deleted before re-raise, ensuring no partial state.
    
    Guarantee: either a valid, fully-initialized DB exists at db_path, or no file 
               exists. Never a partial or corrupted database.
    
    **Schema note:** All assignments.class_section_id FKs are NOT NULL and ON DELETE 
                     RESTRICT (every assignment belongs to a class-section; deletion 
                     requires orphaning first, per Q1/Q15).
    """
```

**SQLite tables created (SPEC.md §2 DDL):**

```sql
CREATE TABLE teachers (
    id             INTEGER PRIMARY KEY,
    full_name      TEXT NOT NULL CHECK (full_name <> ''),
    short_name     TEXT NOT NULL CHECK (short_name <> ''),
    designation    TEXT,
    target_periods INTEGER NOT NULL CHECK (target_periods BETWEEN 0 AND 40),
    active         INTEGER NOT NULL DEFAULT 1,
    left_date      TEXT  -- ISO 8601 date string (YYYY-MM-DD), or NULL if still active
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
    block_id       INTEGER REFERENCES elective_blocks(id) ON DELETE RESTRICT,  -- block must be cleared (assignment rows cleared/re-pointed) before deletion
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
```

**Constraints enforced in schema:**

**Data quality (CHECK constraints):**
- **Non-empty names:** `teachers.full_name <> ''`, `teachers.short_name <> ''`, `subjects.canonical_name <> ''`, `subjects.short_form <> ''`, `class_sections.name <> ''`.
- **Short form length:** `LENGTH(subjects.short_form) <= 12` and `LENGTH(assignments.custom_short) <= 12` (sanity limits for display).
- **Valid grade:** `class_sections.grade IN ('1', '2', ..., '10')` (grades 1–10 only). **WARNING: grade is TEXT, not INT. Never use lexical comparison (`grade >= '6'`); use explicit sets or CAST to INT for numeric logic. String comparison breaks: "10" < "6" lexically!**
- **Valid capacity/extras:** `class_sections.capacity IN (5, 6, 7)` and `class_sections.extras IN (0, 1, 2)` per grade constraints.
- **Teacher period targets:** `teachers.target_periods BETWEEN 0 AND 40` (catches data-entry errors; real 7-period × 5-day load never exceeds this).

**Structural (other CHECK constraints):**
- **Day range:** `day BETWEEN 1 AND 5` (Monday=1, Friday=5). No exceptions.
- **Period range:** `period BETWEEN 1 AND 7` (I–VII).
- **Slot type:** `slot_type IN ('regular','tukra')`. Every assignment is one or the other, never NULL.
- **Group type:** `group_type IN ('single','combined_AB','elective_block')`.
- **Tukra constraint:** `(slot_type='regular' AND subject_id NOT NULL AND custom_subject NULL) OR (slot_type='tukra' AND (subject_id NOT NULL XOR custom_subject NOT NULL))`. A regular slot uses only `subject_id`; a tukra uses exactly one of `subject_id` (re-teach) or `custom_subject` (novel label), never both or neither.

**Uniqueness & identity:**
- **Class identity (canonical):** `class_section_id` is the **single source of truth** for which class an assignment belongs to. No redundant `class` or `section` text columns on `assignments` — always join to `class_sections` (id, name, grade, section) for display. This prevents denormalization bugs.
- **Class master uniqueness:** One master per `class_section_id`.
- **Subject canonical uniqueness:** No two subjects with the same `canonical_name`.

**Foreign key safety (ON DELETE RESTRICT):**
All teacher, subject, and class-section FKs use `ON DELETE RESTRICT`. This prevents accidental deletion of referenced rows and **forces the orphaning pattern** (re-point assignments to `teacher_id=0` before deleting a teacher). Similarly, a subject, class-section, or elective block cannot be deleted if it is still referenced. This constraint is only checked when `PRAGMA foreign_keys = ON` is enabled (see below).

**Database-level settings (set by init_db):**

- Foreign key constraints enabled: `PRAGMA foreign_keys = ON` immediately after open.
- Journal mode: DEFAULT (DELETE mode). Do NOT enable WAL. Single-user, single-connection desktop app with no concurrent writers; DELETE mode keeps the database as a single self-contained `.db` file, simplifying backup and export.
- Schema version: `PRAGMA user_version = 1` (set during schema creation). Cheap, forward-compatible marker for future migrations. If schema ever changes, increment this version; P5 launcher will detect and prompt for re-seed.

**Crash recovery & single-connection assumption:**

- **Single connection:** P0 assumes only one active database connection at a time (single-user desktop app). This is enforced by P5 launcher (lightweight instance lock; see below).
- **Crash recovery via journal:** SQLite's DELETE-mode journal auto-recovers from app crashes. If the app crashes mid-transaction, the journal rolls back the incomplete transaction on next open — no manual recovery needed.
- **Multiple instances prevention:** NOT P0's concern. P5 launcher implements a lightweight instance lock (`.lock` file or OS-level check). On second app launch, if a lock exists, show "Already running" and exit. This prevents two writers to the same `.db` concurrently.
- **Data safety:** Combined with atomic transactions (Q10 pattern), the worst-case loss is a single in-flight uncommitted action (rolled back by journal). All committed work survives crashes safely.

**Schema version stamp:**

`init_db()` sets `PRAGMA user_version = 1` after creating the schema. This is a cheap, persistent marker for future migrations. If the schema changes in v2+, increment this version number, and the P5 launcher can detect version mismatches and prompt for re-seed. See Q17 for versioning strategy.

**Sentinel teacher logic:**

On `init_db()` completion, the database contains exactly one row in `teachers`:
```
id=0, full_name='Unassigned', short_name='—', designation=NULL, target_periods=0, active=1, left_date=NULL
```

This teacher never participates in the timetable itself. When a real teacher leaves their assignments are orphaned (re-pointed to `teacher_id=0`), making them visible as "open slots needing a teacher" in the UI and picker. The `target_periods=0` ensures it never appears in period-count validation. The short_name='—' (em dash) is a placeholder; the sentinel's short_name is never displayed in any timetable.

---

### 2.2 FEAT-002: Seed loader

**Function signatures:**

```python
# Module-level constant (in db.py)
DEFAULT_SEED_PATH = "data/seed_data.sql"  # relative to project root

def load_seed(db: sqlite3.Connection, seed_file: str = None) -> None:
    """
    Load seed data (27 teachers, 16 subjects, 18 class-sections) from a SQL file 
    into the database.
    
    Args:
        db: An open sqlite3.Connection (typically from init_db or :memory:).
        seed_file: Path to seed_data.sql. If None, uses DEFAULT_SEED_PATH 
                   ("data/seed_data.sql" relative to project root).
    
    Raises:
        FileNotFoundError if seed_file does not exist. (No retry or prompt here;
                         the data layer stays pure. The app launcher catches this
                         and shows a user-facing error.)
        SeedError if seed data violates schema constraints (e.g. duplicate subject,
                  non-empty name check fails) or post-load assertions fail (e.g. 
                  expected 18 sections but got 17). The error message is clear and
                  actionable for the user (via P5 launcher).
    
    On completion:
        - Database populated with all seed rows.
        - class_masters and elective_blocks remain empty (0 rows).
        - All integrity checks passed (see Acceptance Criteria §7).
        - Ready for P1 logic to build on.
    """
    if seed_file is None:
        seed_file = DEFAULT_SEED_PATH

def create_fresh_db(db_path: str) -> sqlite3.Connection:
    """
    Orchestrator: create a fresh database with schema + seed in one atomic operation.
    
    Args:
        db_path: Absolute path to the .db file.
    
    Returns:
        An open sqlite3.Connection with full schema and seed loaded.
    
    On first call:
        - Calls init_db(db_path) to create schema + insert sentinel.
        - Calls load_seed(db) to load parent tables.
        - Both wrapped in a single transaction (see Q10 atomicity).
        - On any failure: rolls back, deletes the .db file, re-raises SeedError or FileExistsError.
    
    Raises:
        FileExistsError if db_path already exists.
        SeedError if seed data validation fails (constraint violation or post-load assertion).
    
    Use in P5 app launcher on first run. Tests call init_db/load_seed separately.
    """

def reseed_for_test() -> sqlite3.Connection:
    """
    Create an in-memory SQLite database, initialize schema, and load seed_data.sql.
    
    Returns:
        An open :memory: sqlite3.Connection with full seed loaded.
    
    **Implementation note:** MUST reuse create_fresh_db(':memory:') internally, not 
    a divergent init/seed path. This ensures tests exercise the same code path as 
    P5 production (single source of truth; no test-only initialization logic).
    
    Use via pytest fixture (recommended; see conftest.py below).
    """

# In tests/conftest.py:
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
    conn = reseed_for_test()
    yield conn
    conn.close()
```

**Seed data contents (from seed_data.sql):**

- **27 teachers:** full_name, short_name, designation (VP, SST, TGT, EST, PTI, Librarian, Lab Asst, Intern, etc.), target_periods (ranging 10–27).
  - Examples: "Mr. Muhammad Bilal, C/Ins" → short_name "Bilal", target 27; "VP Ayub" → "VP Ayub", short_name "VP Ayub", target 10.
- **16 subjects:** canonical_name, short_form (all unified spellings).
  - Examples: "General Science" → "G.Sc"; "Pakistan Studies" → "P.St"; "Urdu" → "Urdu"; "Computer" → "Comp".
  - **Explicitly omitted:** "Library" (not a subject, not in 630 per MY_REQUIREMENTS §14).
- **18 class-sections:** name, grade, section, capacity, extras.
  - Grades 6–10: 10 sections total (two per grade), each capacity=7, extras=0.
  - Grades 4–5: 4 sections (two per grade), each capacity=6, extras=1.
  - Grades 1–3: 4 sections (1, 2-A, 2-B, 3), capacity per grade (5, 5, 5 or similar), extras=2.
  - All section names: "6-A", "6-B", ..., "10-A", "10-B", "5-A", "5-B", "4-A", "4-B", "1", "2-A", "2-B", "3".
- **class_masters table:** **Remains empty** after seed. The 18 class-sections exist but have no assigned masters yet. P5 UI treats "no row found" as "not assigned yet" and creates rows on demand. (Stub rows with NULL teachers would violate NOT NULL FKs, so stubs are not used.)
- **elective_blocks table:** **Remains empty** after seed. The seed's data appendix documents which teachers teach Computer/Biology for grades 9 & 10, but no rows are inserted. P5 UI discovers these pairings from configuration and creates rows on demand.

**Foreign key handling during seed load:**

`seed_data.sql` inserts only parent tables (teachers, subjects, class_sections) in dependency order. Since assignments, elective_blocks, and class_masters are seeded as empty (0 rows), **every FK is satisfied immediately** and no constraint violations occur. `PRAGMA foreign_keys = ON` remains enabled throughout; do NOT disable it during seed execution.

**Custom exception for seed errors:**

```python
class SeedError(Exception):
    """Raised if seed data fails validation (post-load check or constraint violation)."""
    pass
```

When `load_seed()` encounters a constraint violation or post-load assertion fails, it catches the underlying `sqlite3.IntegrityError` (or `AssertionError`), wraps it in a `SeedError` with a clear message indicating what failed, and re-raises. Example messages:
- "Seed constraint violation: duplicate subject canonical_name"
- "Seed validation failed: expected 18 class-sections, got 17"
- "Seed validation failed: capacity total (570 regular) does not match class-sections sum"

The P5 launcher catches `SeedError` and displays the message to the user.

**Verification after load:**

```python
# Inside load_seed(), after executing seed_data.sql:
# Wrap in try-except to catch constraint violations and convert to SeedError.

try:
    cursor = db.cursor()

    # Post-load assertions (check data quality and structure)
    
    # Teacher count
    teacher_count = cursor.execute("SELECT COUNT(*) FROM teachers").fetchone()[0]
    if teacher_count != 28:
        raise AssertionError(f"Expected 28 teachers (27 + sentinel), got {teacher_count}")

    # Sentinel exists and named correctly
    sentinel = cursor.execute("SELECT * FROM teachers WHERE id=0").fetchone()
    if sentinel is None:
        raise AssertionError("Sentinel teacher id=0 missing")
    if sentinel[1] != 'Unassigned':
        raise AssertionError(f"Sentinel name must be 'Unassigned', got '{sentinel[1]}'")

    # Subject count
    subject_count = cursor.execute("SELECT COUNT(*) FROM subjects").fetchone()[0]
    if subject_count != 16:
        raise AssertionError(f"Expected 16 subjects, got {subject_count}")

    # Class-section count
    class_count = cursor.execute("SELECT COUNT(*) FROM class_sections").fetchone()[0]
    if class_count != 18:
        raise AssertionError(f"Expected 18 class-sections, got {class_count}")

    # 630 conservation: (Σcapacity * 5) + (Σextras * 5) = 630
    totals = cursor.execute(
        "SELECT SUM(capacity) * 5 as regular_total, "
        "       SUM(extras) * 5 as extra_total, "
        "       SUM(capacity + extras) * 5 as grand_total "
        "FROM class_sections"
    ).fetchone()
    
    regular_total, extra_total, grand_total = totals
    if grand_total != 630:
        raise AssertionError(
            f"Expected 630 total slots (570 regular + 60 extras), "
            f"got {grand_total} (regular={regular_total}, extras={extra_total})"
        )
    if regular_total != 570:
        raise AssertionError(f"Expected 570 regular slots, got {regular_total}")
    if extra_total != 60:
        raise AssertionError(f"Expected 60 extra slots, got {extra_total}")

    # No Library subject
    library = cursor.execute("SELECT * FROM subjects WHERE canonical_name='Library'").fetchone()
    if library is not None:
        raise AssertionError("Library must not exist as a subject in the seed")

    # Dependent tables empty (to be populated by P5 UI)
    masters_count = cursor.execute("SELECT COUNT(*) FROM class_masters").fetchone()[0]
    if masters_count != 0:
        raise AssertionError(f"class_masters must be empty after seed, got {masters_count} rows")

    blocks_count = cursor.execute("SELECT COUNT(*) FROM elective_blocks").fetchone()[0]
    if blocks_count != 0:
        raise AssertionError(f"elective_blocks must be empty after seed, got {blocks_count} rows")

    db.commit()

except (sqlite3.IntegrityError, AssertionError) as e:
    db.rollback()
    raise SeedError(f"Seed validation failed: {str(e)}") from e
```

**File location & maintenance:** `data/seed_data.sql` (committed to repo, git-tracked, hand-written, NOT generated).

This file is the **authoritative real-school data**: 27 teachers, 16 subjects, 18 class-sections with their actual capacities and grade structure. When reality changes (teacher joins/leaves, targets adjusted, subjects added), the seed file is edited by hand and committed. No build step; no generation script. Format: multi-row INSERT ... VALUES (...), (...); blocks per table, readable for git-diffs and code review. The file seeds **only parent tables** (teachers, subjects, class_sections); dependent tables (assignments, elective_blocks, class_masters) remain empty (to be populated by P5 UI).

---

### 2.3 FEAT-003: Domain models

**Python dataclasses (no I/O, no Flet imports):**

```python
from dataclasses import dataclass
from typing import Optional, List

@dataclass
class Teacher:
    """A teacher or staff member in the school."""
    id: int
    full_name: str         # e.g. "Mr. Muhammad Bilal, C/Ins"
    short_name: str        # e.g. "Bilal" (used in compact views)
    designation: Optional[str]  # VP, SST, TGT, EST, PTI, Librarian, Lab, etc.
    target_periods: int    # Weekly target (10–27)
    active: int            # 1 = active, 0 = left (kept for history)
    left_date: Optional[str]  # ISO 8601 date (YYYY-MM-DD), e.g. "2026-07-15", or NULL if active

@dataclass
class Subject:
    """A canonical subject offered at the school."""
    id: int
    canonical_name: str    # e.g. "General Science"
    short_form: str        # e.g. "G.Sc" (used in timetables)

@dataclass
class ClassSection:
    """A class-section (the "room" or cohort for a day/period)."""
    id: int
    name: str              # e.g. "6-A", "10-B"
    grade: str             # "1", "2", ..., "10"
    section: Optional[str] # "A", "B", or NULL (for single-section grades)
    capacity: int          # Number of regular subjects (5, 6, or 7 per grade)
    extras: int            # Number of extra periods (0, 1, or 2 per grade)

@dataclass
class Assignment:
    """A single assignment: direct mirror of the DB row (teacher × class-section × day × period)."""
    id: int
    teacher_id: int        # FK to teachers.id (0 = Unassigned sentinel)
    class_section_id: int  # FK to class_sections.id (canonical class identity; join to class_sections for display)
    day: int               # 1=Mon, 2=Tue, 3=Wed, 4=Thu, 5=Fri
    period: int            # 1–7 (I–VII)
    slot_type: str         # 'regular' or 'tukra'
    subject_id: Optional[int]  # FK to subjects.id (for regular or tukra re-teach)
    custom_subject: Optional[str]  # Free text label (tukra only, novel subject)
    custom_short: Optional[str]    # Short form for custom_subject (tukra only)
    group_type: str        # 'single', 'combined_AB', or 'elective_block'
    block_id: Optional[int]  # FK to elective_blocks.id (set only if group_type='elective_block')

    # Invariant: 
    # - Regular: subject_id NOT NULL, custom_subject NULL
    # - Tukra: exactly one of subject_id or custom_subject is NOT NULL
    # - DISPLAY LOGIC: to render class name/grade/section, P2 views.py joins this row to class_sections.
    #   P0 Assignment stays pure (no join helpers); join logic belongs in the view layer.

@dataclass
class ElectiveBlock:
    """A shared elective slot for two sections of the same grade (Computer/Biology)."""
    id: int
    grade: str             # "9" or "10"
    day: int               # 1–5
    period: int            # 1–7
    computer_teacher_id: int  # FK to teachers.id
    bio_teacher_id: int       # FK to teachers.id
    computer_room_id: Optional[int]  # FK to class_sections.id
    bio_room_id: Optional[int]       # FK to class_sections.id

@dataclass
class ClassMaster:
    """A teacher who is the class master (period-1 lock) for a class-section."""
    id: int
    teacher_id: int          # FK to teachers.id
    class_section_id: int   # FK to class_sections.id (canonical — no text (class, section) join)
    subject_id: int          # FK to subjects.id (subject master teaches P1)

@dataclass
class Violation:
    """A domain rule violation (or structural issue) found during validation."""
    kind: str              # e.g. 'unassigned_cell', 'double_booked', 'teacher_clash', 
                           # 'vacancy', 'count_under_target', 'count_over_target', 
                           # 'split_regular_gap', 'split_regular_overlap', 
                           # 'master_lock_missing', 'master_lock_wrong_teacher',
                           # 'block_integrity'
    day: Optional[int]     # 1–5, or NULL if not day-specific
    period: Optional[int]  # 1–7, or NULL if not period-specific
    detail: str            # Human-readable explanation
    refs: List[int]        # Indices of affected rows (e.g. [assignment_id, ...]) 
                           # or class_section_id, teacher_id — context-dependent
```

**Module location:** `timetable/models.py`  
**No type-checking overhead:** Use `from __future__ import annotations` for forward refs if needed; all dataclasses are frozen=False (mutable during preview, immutable during display if desired).

**Query helpers — deferred to P2:**

P0 does NOT provide join helpers (e.g., `get_assignments_with_class_details()`). Queries are the responsibility of the **query layer** (`timetable/queries.py`), introduced in P2 when `views.py` has a real need for them. Until then, views.py writes its own SQL joins. This keeps P0 pure (schema + dataclasses only) and avoids YAGNI violations. When P2 arrives, if views.py repeats the same join multiple times, extract it to `queries.py` as a thin read helper.

**Sentinel teacher constant and helper:**

```python
SENTINEL_TEACHER_ID = 0  # Reserved; used for orphaned assignments

def is_sentinel(teacher_id: int) -> bool:
    """Check if a teacher_id is the sentinel (Unassigned)."""
    return teacher_id == SENTINEL_TEACHER_ID
```

Use `SENTINEL_TEACHER_ID` everywhere instead of hard-coding 0. Query helpers and P5 UI import this constant to filter queries (e.g., `WHERE id != SENTINEL_TEACHER_ID`).

**Violation kind constants (used by P1 validation):**
```python
VIOLATION_UNASSIGNED_CELL = 'unassigned_cell'
VIOLATION_DOUBLE_BOOKED_CELL = 'double_booked_cell'
VIOLATION_TEACHER_CLASH = 'teacher_clash'
VIOLATION_VACANCY = 'vacancy'
VIOLATION_COUNT_UNDER = 'count_under_target'
VIOLATION_COUNT_OVER = 'count_over_target'
VIOLATION_SPLIT_REGULAR_GAP = 'split_regular_gap'
VIOLATION_SPLIT_REGULAR_OVERLAP = 'split_regular_overlap'
VIOLATION_MASTER_LOCK_MISSING = 'master_lock_missing'
VIOLATION_MASTER_LOCK_WRONG_TEACHER = 'master_lock_wrong_teacher'
VIOLATION_BLOCK_INTEGRITY = 'block_integrity'
```

---

## 3. Edge Cases & Rules

### 3.1 Short forms and custom labels

- **Regular subjects:** Every row in `subjects` carries `short_form` (set by seed). Examples: "G.Sc", "P.St", "Isl", "Comp", "PT".
- **Tukra re-teaching a regular subject:** If `assignment.subject_id` is set, display label comes from `subjects.short_form` of that subject (e.g. Urdu re-taught uses "Urdu" short form). The `custom_short` field must be NULL.
- **Tukra with custom label:** If `assignment.custom_subject` is set (e.g. "Writing Skill"), `custom_short` must also be set (editable, auto-suggested from a dict, e.g. "W.Skill"). The `subject_id` must be NULL.

### 3.2 Per-teacher target periods

- **Each teacher has their own `target_periods`** (0–40), read from seed. It is NOT a global 25.
- Sentinel teacher (id=0, use `SENTINEL_TEACHER_ID` constant) has `target_periods=0` and never appears in validation totals or UI teacher pickers.
- Targets may range: VP=10, staff=14–24, teaching staff=25–27, depending on role.
- **No magic numbers:** Always use `SENTINEL_TEACHER_ID` (imported from `models.py`) instead of hard-coding 0.

### 3.2b Opaque IDs

- **Teacher, subject, and class-section IDs are opaque keys.** They are not guaranteed to be sequential or contiguous.
- Never assume `MAX(id)` equals count; always use `COUNT(*)` for cardinality.
- Never range-query on IDs (e.g., `WHERE id BETWEEN 1 AND 10`); use explicit sets or joins.
- Sparse IDs (gaps from deleted records) are OK and expected.

### 3.3 The 630 composition structure

Derived from `class_sections` (never hard-coded). All assignments must reference a valid `class_section_id`.

- Grades 6–10: 10 sections × 7 subjects = 70 regular periods/day → 350/week.
- Grades 4–5: 4 sections × 6 subjects = 24 regular/day → 120/week.
- Grades 1–3: 4 sections × 5 subjects = 20 regular/day → 100/week.
- **Total regular: 114/day × 5 days = 570/week.**
- Grades 4–5: 4 extras → 20 extras/day.
- Grades 1–3: 8 extras → 40 extras/day.
- **Total extras: 12/day × 5 days = 60/week.**
- **Grand total: 630/week.**

Query to verify (run after seed):
```sql
SELECT 
  SUM(capacity) * 5 as regular_total,
  SUM(extras) * 5 as extra_total,
  SUM(capacity + extras) * 5 as grand_total
FROM class_sections;
```

Expected: 570, 60, 630.

Query to validate assignments reference valid class-sections:
```sql
SELECT COUNT(*) FROM assignments 
WHERE class_section_id NOT IN (SELECT id FROM class_sections);
```

Expected: 0 (enforced by FK constraint).

### 3.4 Elective block structure

- Grades 9 and 10 only, one per shared period.
- Entry in `elective_blocks`: grade, day, period, computer_teacher_id, bio_teacher_id, optional rooms.
- **P0 defines the tables and FKs** (`assignments.group_type`, `assignments.block_id` → `elective_blocks.id` with ON DELETE RESTRICT).
- **P4 enforces the write-both-rows invariant:** when a block is created/moved, P4 must write exactly two assignment rows (one per teacher, both `group_type='elective_block'`, `block_id` set to the same block.id). P0 does not enforce this; P4 does via transactional preview + validation.
- The block controls movement (both teachers + both sections move together); handled in P4 `move_block`.
- Displayed class-wise as a combined cell (e.g. "Comp / Bilal, Bio / Sadia"); teacher-wise as separate rows.

### 3.5 Class master P1 lock structure

- Entry in `class_masters`: teacher_id, class_section_id, subject_id.
- Hard constraint (enforced in P1): period 1 on **all 5 days** of that class-section (identified by `class_section_id`) must be that teacher teaching that subject.
- Prevents mutation in P4 (chain-move cannot displace a class-master P1 unless explicitly unlocked).
- If a class master leaves, the lock is flagged as broken; UI prompts for a replacement.
- Note: `class_masters.class_section_id` is a direct FK to `class_sections.id` — the canonical single-source-of-truth identity (CLAUDE.md law 4.4), not a text `(class, section)` pair. This avoids a reconciliation problem: `class_sections.section` is nullable (grades 1 and 3 are single-section, `section IS NULL`), so a text-based join would need an awkward sentinel value for those grades. The direct FK sidesteps that entirely.

### 3.6 Split-regular slots (day-partitions)

- A single regular slot (class-section × period) may be partitioned across multiple teachers/subjects by weekday.
- Example: 10-AB period 4 = P.St / Zulfiqar (days 1–3) + TJQ / Haroon (days 4–5).
- Stored as two `assignment` rows with the same class_section_id and period, different day ranges and subjects.
- Hard rule: the day-parts must cover all 5 days exactly once (no gap, no overlap). Enforced by `check_split_regular` in P1.
- Counts as **ONE filled regular slot** toward the 630 (not two), because across the 5 days it is filled exactly once each day by one or the other teacher.

### 3.7 Empty states and fresh database

- A fresh database has zero assignments (empty timetable).
- All 630 slots are open ("Unassigned").
- `class_masters` may be empty or contain stubs; the builder fills them.
- `elective_blocks` may be empty or contain stubs; the editor fills them.
- All validations must handle this gracefully (no crashes on an empty timetable; `check_conservation` reports 0/630 assigned and 630 open slots).

### 3.8 Orphaned assignments

- When a teacher leaves, their assignments are not deleted; instead, `teacher_id` is re-pointed to 0 (Unassigned).
- These become visible as open slots needing a teacher.
- The class, day, period, subject, and all other fields are preserved.
- A picker or search can then assign any orphaned slot to a new teacher (or replacement).

---

## 4. User Scenarios

### 4.1 App launch → ready timetable

1. User double-clicks `TimetableManager.exe`.
2. App checks if `data/timetable.db` exists.
   - If yes: opens existing connection.
   - If not: calls `create_fresh_db("data/timetable.db")` (orchestrator).
3. `create_fresh_db` atomically:
   - Calls `init_db()` to create schema + insert sentinel teacher.
   - Calls `load_seed()` to populate parent tables (27 teachers, 16 subjects, 18 class-sections).
   - Both in a single transaction; on any error, rolls back and deletes the `.db` file.
4. Post-seed verification passes; database is fully initialized.
   - **If seed file is missing or constraint fails:** `create_fresh_db` raises `SeedError` or `FileNotFoundError`. **P5 app launcher catches and displays a clear error message.** The `.db` file is cleaned up (no partial state).
5. Grid view loads, shows 630 open slots (all "Unassigned").
6. Builder button available; user begins assigning teachers to subjects/classes.

### 4.2 Builder fills the timetable

1. User clicks "Builder".
2. Dropdown: select teacher (e.g. "Bilal").
3. For each class-section (6-A, 6-B, etc.), select subject (e.g. Comp).
4. After each assignment, `check_conservation` runs live (green bar updates "X/630 assigned").
5. User repeats until all regular slots filled.
6. User fills tukry (extras) as needed.

### 4.3 Modifying a teacher's subject after the fact

1. User clicks a cell in the grid (e.g. Bilal / 6-A period 1).
2. UI opens edit dialog.
3. Subject dropdown changes Comp → G.Sc.
4. `preview_reassign` runs (compute only, no commit).
5. If new clashes appear, UI shows them (red highlighting).
6. User clicks "Apply" → commit happens.
7. Validations re-run; conservation updated.

---

## 5. Boundary Rules

### 5.1 Invalid inputs

- **Non-existent day:** Any assignment with `day < 1` or `day > 5` is rejected at schema level (CHECK constraint).
- **Non-existent period:** Any `period < 1` or `period > 7` is rejected.
- **Invalid slot_type:** Must be 'regular' or 'tukra', never NULL or other.
- **Invalid group_type:** Must be one of 'single', 'combined_AB', 'elective_block'.
- **Tukra constraint violation:** A tukra row with both `subject_id` and `custom_subject` set, or both NULL, is rejected by the CHECK constraint.
- **Regular constraint violation:** A regular row without `subject_id`, or with `custom_subject` set, is rejected.

### 5.2 Empty states

- **No teachers:** Impossible; sentinel (id=0) always exists.
- **No subjects:** Possible in an empty fresh database after `init_db` but before `load_seed`; validation gracefully returns empty violation list (nothing to validate).
- **No class-sections:** Possible in the same state; `check_conservation` returns a single violation: "0/0 slots assigned" (effectively trivial).
- **No assignments:** Common state (fresh database or middle of a rebuild); `check_conservation` shows all 630 slots as unassigned, a valid state (not an error).

### 5.3 Partial data handling

- **A class-section with no assignments:** Treated as all its slots unassigned, a vacancy (handled by `check_vacancies` in P1).
- **A teacher with no assignments:** Valid; unused teacher (common when hiring in advance).
- **A subject never used:** Valid; can be assigned anytime.
- **An elective block with incomplete teachers:** If one teacher is NULL, the block is incomplete; handled by `check_block_integrity` in P1.
- **A class master with no P1 assignments:** Flagged as a violation by `check_class_master_locks` in P1.

### 5.4 Uniqueness constraints

- **Subject canonical_name:** UNIQUE at schema level.
- **Class-section name:** UNIQUE at schema level.
- **Class master `class_section_id`:** UNIQUE at schema level (one master per class-section).
- **Teacher id:** PRIMARY KEY.

### 5.5 Sentinel teacher constraints

- **id=0 is reserved** for Unassigned. No real teacher may have id=0.
- **Orphaned assignments always point to id=0**, never deleted.
- **Sentinel never appears in builder/UI** as a selectable teacher for new assignments (only appears as "Unassigned" in open-slots list).

---

## 6. Invariants Preserved (Never Broken)

These are P0's responsibility to structure; later phases (P1–P4) will enforce them via validation and constraints.

### 6.1 Canonical IDs always, never free text for teachers/subjects

- Teachers and subjects are indexed by `id` (FK), never by string name.
- Exceptions: `custom_subject` (tukra-only free text) and `custom_short` (tukra-only short form) for novel subjects.
- Regular subjects always use `subject_id`, never typed in.

### 6.2 The 630 conservation law structure

- The database schema supports querying the expected total: `SUM(capacity + extras) * 5` from `class_sections`.
- Every assignment row contributes to the grid (18 sections × 7 periods × 5 days = 630 cells).
- A split-regular slot (e.g. P.St Mon–Wed + TJQ Thu–Fri) is stored as two assignment rows but counts as one **filled cell per day**, exactly as required.

### 6.3 Per-day grain (not weekly slots)

- Schema `assignments` table has columns (teacher_id, **day**, period, class, section, subject_id, ...).
- One row per teacher per **day** per period, not one row per week.
- This naturally supports day-splits and split-regular partitions.

### 6.4 Elective blocks are coupled units

- The schema ensures both teachers and both sections are linked via `block_id`.
- No teacher can be in two elective blocks at the same (day, period).
- Both class-sections must be in the same block (grade 9 → both 9-A & 9-B; grade 10 → both 10-A & 10-B).

### 6.5 Class master P1 lock structure

- `class_masters` table stores the lock intent: teacher_id, class_section_id, subject_id.
- No logic here; P1 validation will enforce it (period 1, all 5 days, that teacher, that subject).
- P4 mutations will protect it (cannot move without user override).

### 6.6 Tukra constraint: subject_id XOR custom_subject

- Schema CHECK ensures tukra rows have exactly one (not both, not neither).
- Regular rows must have subject_id, no custom_subject.

### 6.7 Library never appears in subjects

- Seed data explicitly omits Library.
- Any reference to Library is a personal annotation (e.g. librarian's schedule note), not a timetable slot.

### 6.8 Orphaned assignments are values, not deletions

- When a teacher leaves, their rows remain in `assignments` with `teacher_id=0`.
- They are visible as open slots; nothing is silently lost.
- A searcher can find them via `list_open_slots` and reassign them.

---

## 7. Acceptance Criteria (Quantitative & Verifiable)

### 7.1 Schema creation (FEAT-001)

- [ ] `init_db(db_path)` creates `data/timetable.db` with zero errors.
- [ ] All 6 tables exist: `teachers`, `subjects`, `class_sections`, `assignments`, `elective_blocks`, `class_masters`.
- [ ] All CHECK constraints are in place (day 1–5, period 1–7, slot_type, group_type, tukra XOR).
- [ ] All FK constraints are enabled (`PRAGMA foreign_keys = ON`).
- [ ] Sentinel teacher exists: `SELECT * FROM teachers WHERE id=0` returns one row with full_name='Unassigned'.
- [ ] Calling `init_db()` twice on the same path raises `FileExistsError`.
- [ ] If `init_db()` fails midway (e.g., schema creation error), the `.db` file is deleted and does not remain in a partial state. No corrupted files left behind.

### 7.2 Seed loading (FEAT-002)

- [ ] `load_seed(db)` with default path finds and executes `data/seed_data.sql` without error.
- [ ] `load_seed(db, "seed_data.sql")` with explicit path override works in tests.
- [ ] `load_seed(db, "nonexistent.sql")` raises `FileNotFoundError`.
- [ ] Post-seed row counts:
  - [ ] `teachers`: 28 (27 + sentinel).
  - [ ] `subjects`: 16 (no Library).
  - [ ] `class_sections`: 18.
  - [ ] `class_masters`: 0 (empty; to be populated by P5 UI).
  - [ ] `elective_blocks`: 0 (empty; to be populated by P5 UI).
- [ ] Capacity conservation: `SELECT SUM(capacity)*5 + SUM(extras)*5 FROM class_sections` = 630.
  - [ ] Regular: 570.
  - [ ] Extras: 60.
- [ ] Every teacher has `target_periods` ≥ 0 (10–27 range expected).
- [ ] If a teacher has `active=0`, their `left_date` must be in ISO 8601 format (YYYY-MM-DD). If `active=1`, `left_date` must be NULL (enforced by P1 validation in later phases, not by schema CHECK).
- [ ] Every subject has non-empty `short_form`.
- [ ] Every class-section has `capacity ∈ {5,6,7}` and `extras ∈ {0,1,2}`.
- [ ] No Library subject: `SELECT COUNT(*) FROM subjects WHERE canonical_name='Library'` = 0.
- [ ] `reseed_for_test()` returns an open `:memory:` connection with all seed loaded and verifications passed.

### 7.3 Domain models (FEAT-003)

- [ ] All dataclasses defined: `Teacher`, `Subject`, `ClassSection`, `Assignment`, `ElectiveBlock`, `ClassMaster`, `Violation`.
- [ ] All public fields are type-hinted.
- [ ] `Violation` has fields: `kind`, `day`, `period`, `detail`, `refs`.
- [ ] No Flet imports in `models.py`.
- [ ] Dataclasses are importable: `from timetable.models import Teacher, Subject, ...`.

### 7.4 Database integrity (regression check)

- [ ] Parameterized queries only (`:?` placeholders, never f-strings in SQL).
- [ ] FK constraints prevent inserting a teacher_id that doesn't exist.
- [ ] FK constraints prevent inserting a class_section_id that doesn't exist.
- [ ] CHECK constraints prevent inserting day=6, period=8, slot_type='invalid', tukra without subject_id or custom_subject.
- [ ] **Data quality CHECKs:** 
  - [ ] Cannot insert teacher with empty full_name or short_name.
  - [ ] Cannot insert subject with empty canonical_name or short_form.
  - [ ] Cannot insert subject with short_form longer than 12 characters.
  - [ ] Cannot insert class-section with empty name.
  - [ ] Cannot insert class-section with grade outside 1–10.
  - [ ] Cannot insert class-section with capacity outside {5,6,7}.
  - [ ] Cannot insert class-section with extras outside {0,1,2}.
  - [ ] Cannot insert teacher with target_periods outside [0, 40].
  - [ ] Cannot insert assignment with custom_short longer than 12 characters (or NULL is OK).
- [ ] Unique constraints prevent duplicate subject canonical_name or class-section name.
- [ ] `assignments` table has NO `class` or `section` text columns — class identity ONLY via `class_section_id` FK (canonical source; join to `class_sections` for display).
- [ ] `load_seed()` raises `SeedError` (not bare `IntegrityError`) if seed data violates constraints or post-load assertions fail; message is clear and actionable.

### 7.5 Fresh database state

- [ ] A fresh database (after `init_db` + `load_seed`) has 0 assignments.
- [ ] `SELECT COUNT(*) FROM assignments` = 0.
- [ ] All 630 grid cells are structurally ready; querying 18×7×5 combinations yields empty result sets (no assignments yet).
- [ ] **(P2 assumption, confirmed in P0):** An empty assignments table does NOT crash view rendering. `generate_teacher_view(db)` and `generate_class_view(db)` on a freshly-seeded DB (zero assignments) return a valid, all-empty grid (all cells unassigned). This is the baseline for the builder to fill.

---

## 8. Out of Scope (P0 Does NOT Do)

### 8.1 Validation logic

- **Not in P0:** Checking conservation, clashes, vacancies, class-master locks, split-regular partitions, vacancy counts, period targets.
- These checks are the heart of P1 (FEAT-010 onwards), which reads from the P0 schema and returns violations.

### 8.2 Mutations

- **Not in P0:** Inserting, updating, or deleting assignments; handling orphaning; transactional preview.
- Mutations are P4 (FEAT-040+).

### 8.3 UI and views

- **Not in P0:** Rendering teacher-wise or class-wise views, compress_days, cell highlighting, builder screen, grid, toggles.
- **Not in P0:** Joining Assignment rows to ClassSection for display names. P2 views.py does this join.
- Views and UI are P2–P5 (FEAT-020, FEAT-050+).

### 8.4 Exports

- **Not in P0:** PDF/CSV/XLSX generation, formatting, file I/O.
- Exports are P3 (FEAT-030, FEAT-031).

### 8.5 Solver and auto-generation

- **Not in P0:** OR-Tools integration, constraint modeling, auto-resolver.
- Solver is P6 (FEAT-060, FEAT-061).

### 8.6 Packaging

- **Not in P0:** `flet pack`, .exe bundling, installer.
- Packaging is P7 (FEAT-070).

### 8.7 Schema migration machinery

- **Not in P0:** Automatic schema migrations, ALTER TABLE, data transformation scripts.
- **P0 only:** Sets `PRAGMA user_version = 1` as a version marker.
- **P5 only:** Reads user_version on open; on mismatch, prompts user to back up and re-seed (defer full migration logic to v2).
- See Q17 for versioning strategy.

---

## Implementation Checklist (TDD green-first)

1. **Write failing tests** (in `tests/test_data_foundation.py` or `tests/test_db.py`):
   - `test_init_db_creates_schema()`
   - `test_init_db_inserts_sentinel()`
   - `test_init_db_twice_raises_error()`
   - `test_load_seed_populates_teachers()`
   - `test_load_seed_populates_subjects()`
   - `test_load_seed_populates_class_sections()`
   - `test_load_seed_conservation_total()`
   - `test_no_library_subject_in_seed()`
   - `test_reseed_for_test_returns_ready_db()`
   - `test_dataclasses_importable()`
   - `test_foreign_keys_enforced()`
   - `test_check_constraints_enforced()`

2. **Implement `db.py`:**
   - `init_db(db_path)` → creates schema, inserts sentinel.
   - `load_seed(db, seed_file)` → executes SQL, verifies counts + constraints.
   - `reseed_for_test()` → `:memory:` convenience.

3. **Create `seed_data.sql`:**
   - INSERT statements for 27 teachers, 16 subjects, 18 class-sections.
   - Optional: stubs for class_masters and elective_blocks.

4. **Implement `models.py`:**
   - Define all 7 dataclasses.

5. **Run tests to green:**
   - All FEAT-001, FEAT-002, FEAT-003 tests pass.
   - No dependencies on P1 or later.

6. **Document in `CLAUDE.md` or `docs/`:**
   - Schema reference.
   - Dataclass usage.
   - Seed composition.

---

## File Structure (P0 Deliverables)

```
timetable/
  __init__.py
  db.py                  # init_db, load_seed, create_fresh_db (orchestrator), reseed_for_test
  models.py              # Teacher, Subject, ClassSection, Assignment, 
                         # ElectiveBlock, ClassMaster, Violation dataclasses
                         # Constants: SENTINEL_TEACHER_ID; helper: is_sentinel()

data/
  seed_data.sql          # 27 teachers, 16 subjects, 18 class-sections

tests/
  conftest.py            # Pytest configuration; define db fixture (auto-cleanup)
  test_db.py             # (or test_data_foundation.py) 
                         # Tests for init, seed, schema, constraints
                         # Usage: def test_something(db): ...

docs/
  specs/
    P0_data_foundation.md  # This file
```

---

## Cross-References to Authoritative Docs

- **SPEC.md §0b (layers):** P0 is the Data layer; gates Logic → Views → UI.
- **SPEC.md §1 (domain facts):** All 12 core facts are modeled in P0 schema.
- **SPEC.md §2 (DDL):** Exact schema defined here.
- **MY_REQUIREMENTS.md §A–B:** Problem context (automation, offline, good UI).
- **MY_REQUIREMENTS.md §C–F:** Requirements 6, 10, 12a, 13, 14 are structural (addressed by schema).
- **MY_REQUIREMENTS.md §Appendix:** Seed composition (27 teachers, 16 subjects, 18 classes).
- **FEATURES_BACKLOG.md §P0:** FEAT-001, FEAT-002, FEAT-003 defined here.
- **CLAUDE.md §4 (laws):** Law 4.1 (single source), Law 4.5 (never hard-code 630), Law 4.6 (per-day grain), Law 4.7 (errors as values).

---

## Amendments (P8, 2026-08-08) — real data, and a loader that stopped taking a census

### A.1 `load_seed`'s post-load checks are now **structural**, not census-taking

§2.2 and §7.2 specify checks of the form *"expected 28 teachers, 16 subjects,
18 class-sections, 630 total slots (570 regular + 60 extras)"*. These were the
exact shape of **one particular roster** — the placeholder one — and they had
two faults:

1. They **hard-coded the very 630 that CLAUDE.md law 5 forbids hard-coding.**
   The total is a *consequence* of `class_sections`, not a constant to assert.
2. They **rejected the school's real roster outright** the moment it differed by
   a single teacher — which it did, at the first attempt to load it.

What is verified now is that the roster is **internally coherent**:

- at least one teacher (excluding the sentinel), one subject, one class-section;
- the **sentinel teacher id = 0 exists** (unchanged — §5.5's law);
- **`Library` is absent from `subjects`** (unchanged — §6.7's law);
- **every class-section's `capacity + extras` equals a full school day**
  (`len(PERIODS)`), reported by name for any that do not.

That last check is the real invariant, and it is what makes the derived weekly
total trustworthy for **any** roster.

### A.2 Production data is now real; the test fixture is separate

`data/seed_data.sql` is the school's real roster — 26 teachers, 16 subjects, 18
class-sections, extracted from `School Time Table 2026-27.xlsx` (see **FEAT-083
§2.6** for the two forced readings of that workbook).

`reseed_for_test()` now seeds from **`tests/fixtures/test_seed.sql`**
(`db.TEST_SEED_PATH`), and `create_fresh_db(db_path, seed_file=None)` gained the
parameter that makes this possible. The production seed changes whenever a
teacher joins or leaves, and every test naming a teacher id or asserting a
violation count would break each time it did — **a fixture has to be stable to
be a fixture at all.** The real data is exercised separately, by the importer's
own tests (`test_production_seed_loads_and_is_self_consistent`,
`test_shipped_timetable_imports_with_zero_violations`).

This is why 66 tests that broke when the real roster landed were fixed
architecturally, by splitting fixture from production data, rather than by
churning the tests to match a roster that will change again.

### A.3 Frozen-build resource path

`DEFAULT_SEED_PATH` now resolves through `_resource_base_dir()`: inside a
PyInstaller onefile build the seed ships as a bundled read-only resource in
`_MEIPASS`, **not** next to the .exe (that path is for persistent, writable
data — the database). See FEAT-070 Amendment A.4.

---

**End of P0 Data Foundation Build Spec**
