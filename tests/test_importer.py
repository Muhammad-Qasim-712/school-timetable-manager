"""Importer tests — audit remediation Stage 0 + Stage 4.

The importer is the answer to the audit's finding #3: the only data-entry
path was 114 Add operations through the Builder, so the app shipped with an
empty database and no realistic way to fill it. These tests cover the two
shapes a real school file arrives in, the name-matching that makes a real
sheet loadable at all, and the refusals that stop a bad import from
destroying a good timetable.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from timetable.importer import (
    ImportError_,
    apply_roster,
    apply_timetable_import,
    parse_cell,
    parse_day,
    parse_roster,
    parse_timetable_long,
    parse_timetable_wide,
    preview_timetable_import,
)
from timetable.validation import check_conservation


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def write(tmp_path, name: str, text: str) -> str:
    path = tmp_path / name
    path.write_text(text.strip() + "\n", encoding="utf-8")
    return str(path)


def roster_files(tmp_path, *, capacity=7, extras=0, classes=("6-A", "6-B")):
    teachers = "full_name,short_name,designation,target_periods\n" + "\n".join(
        f"Mr. Teacher {i},T{i},TGT,25" for i in range(1, 6)
    )
    subjects = "canonical_name,short_form\nEnglish,Eng\nMaths,Math\nIslamiat,Isl"
    class_rows = "\n".join(
        f"{name},{name.split('-')[0]},{name.split('-')[1] if '-' in name else ''},"
        f"{capacity},{extras}"
        for name in classes
    )
    return (
        write(tmp_path, "teachers.csv", teachers),
        write(tmp_path, "subjects.csv", subjects),
        write(tmp_path, "classes.csv", "name,grade,section,capacity,extras\n" + class_rows),
    )


@pytest.fixture
def empty_db(db):
    """Seeded schema with the timetable cleared — the state a real import
    starts from."""
    db.execute("DELETE FROM assignments")
    db.commit()
    return db


# ---------------------------------------------------------------------------
# small parsers
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text,expected",
    [("1", 1), ("Mon", 1), ("monday", 1), ("FRI", 5), ("5", 5), ("Wednesday", 3)],
)
def test_parse_day_accepts_the_forms_a_real_sheet_uses(text, expected):
    assert parse_day(text) == expected


@pytest.mark.parametrize("text", ["", "Sat", "0", "8", "someday"])
def test_parse_day_rejects_non_weekdays(text):
    assert parse_day(text) is None


def test_parse_cell_without_day_suffix_means_all_five_days():
    subject, klass, days = parse_cell("Math 9-A")
    assert (subject, klass) == ("Math", "9-A")
    assert days == {1, 2, 3, 4, 5}


def test_parse_cell_with_day_suffix_uses_req9_notation():
    """Req 9: '(1,2,3)' means Monday, Tuesday, Wednesday only."""
    subject, klass, days = parse_cell("Isl 6-B(1,2,3)")
    assert (subject, klass) == ("Isl", "6-B")
    assert days == {1, 2, 3}


def test_parse_cell_tolerates_spacing_variants():
    assert parse_cell("P.St 10 - A (4,5)")[1] == "10-A"


def test_parse_cell_rejects_unparseable_text():
    assert parse_cell("???") is None


# ---------------------------------------------------------------------------
# roster import (Stage 0)
# ---------------------------------------------------------------------------


def test_parse_roster_reads_all_three_files(tmp_path):
    roster = parse_roster(*roster_files(tmp_path))
    assert roster.problems == []
    assert len(roster.teachers) == 5
    assert len(roster.subjects) == 3
    assert len(roster.class_sections) == 2


def test_roster_expected_total_is_derived_not_assumed(tmp_path):
    """CLAUDE.md law 5: never hard-code 630. Two 7-period classes imply 70."""
    roster = parse_roster(*roster_files(tmp_path))
    assert roster.expected_total == 2 * 7 * 5


def test_roster_expected_total_counts_extras(tmp_path):
    roster = parse_roster(
        *roster_files(tmp_path, capacity=5, extras=2, classes=("1-A", "1-B"))
    )
    assert roster.expected_total == 2 * (5 + 2) * 5


def test_roster_rejects_capacity_plus_extras_that_is_not_a_full_day(tmp_path):
    files = roster_files(tmp_path, capacity=5, extras=0, classes=("1-A",))
    roster = parse_roster(*files)
    assert any("periods" in p for p in roster.problems)


def test_roster_flags_duplicate_short_names(tmp_path):
    # roster_files() writes its own teachers.csv into tmp_path, so build the
    # defaults first and overwrite the file under test afterwards.
    _, subjects, classes = roster_files(tmp_path)
    teachers = write(
        tmp_path,
        "teachers.csv",
        "full_name,short_name,designation,target_periods\n"
        "Mr. Waleed Maqsood,Waleed,TGT,25\n"
        "Mr. Waleed Zahid,Waleed,SST,25",
    )
    roster = parse_roster(teachers, subjects, classes)
    assert any("already used" in p for p in roster.problems)


def test_roster_rejects_library_as_a_subject(tmp_path):
    """Req 14: Library is not a subject and never counts toward the total."""
    teachers, _, classes = roster_files(tmp_path)
    subjects = write(
        tmp_path, "subjects.csv", "canonical_name,short_form\nEnglish,Eng\nLibrary,Lib"
    )
    roster = parse_roster(teachers, subjects, classes)
    assert any("Library" in p for p in roster.problems)


def test_roster_reports_missing_column_clearly(tmp_path):
    _, subjects, classes = roster_files(tmp_path)
    teachers = write(tmp_path, "teachers.csv", "full_name\nMr. Someone")
    with pytest.raises(ImportError_, match="short_name"):
        parse_roster(teachers, subjects, classes)


def test_apply_roster_replaces_placeholder_data(empty_db, tmp_path):
    roster = parse_roster(*roster_files(tmp_path))
    apply_roster(empty_db, roster)

    names = [
        n for (n,) in empty_db.execute(
            "SELECT full_name FROM teachers WHERE id != 0 ORDER BY id"
        )
    ]
    assert names == [f"Mr. Teacher {i}" for i in range(1, 6)]
    assert empty_db.execute("SELECT COUNT(*) FROM class_sections").fetchone()[0] == 2
    # The Unassigned sentinel survives — CLAUDE.md §7 depends on it.
    assert empty_db.execute("SELECT COUNT(*) FROM teachers WHERE id = 0").fetchone()[0] == 1


def test_apply_roster_refuses_when_a_timetable_exists(db, tmp_path):
    """Replacing the roster under a live timetable would orphan every row."""
    roster = parse_roster(*roster_files(tmp_path))
    db.execute(
        "INSERT INTO assignments (teacher_id, class_section_id, day, period, "
        "slot_type, subject_id, group_type) VALUES (1, 1, 1, 1, 'regular', 1, 'single')"
    )
    db.commit()
    with pytest.raises(ImportError_, match="orphan"):
        apply_roster(db, roster)


def test_apply_roster_refuses_while_problems_remain(empty_db, tmp_path):
    teachers, _, classes = roster_files(tmp_path)
    subjects = write(tmp_path, "subjects.csv", "canonical_name,short_form\nLibrary,Lib")
    roster = parse_roster(teachers, subjects, classes)
    with pytest.raises(ImportError_, match="unresolved"):
        apply_roster(empty_db, roster)


# ---------------------------------------------------------------------------
# timetable import — long format
# ---------------------------------------------------------------------------


def test_long_import_resolves_names_and_days(empty_db, tmp_path):
    path = write(
        tmp_path,
        "tt.csv",
        "class_section,day,period,teacher,subject\n"
        "6-A,Mon,1,Bilal,English\n"
        "6-A,Tue,1,Bilal,English",
    )
    result = parse_timetable_long(empty_db, path)
    assert result.problems == []
    assert len(result.slots) == 2
    assert {s.day for s in result.slots} == {1, 2}


def test_long_import_matches_short_names(empty_db, tmp_path):
    """A real sheet says 'Bilal', the roster says 'Mr. Muhammad Bilal, C/Ins'."""
    path = write(
        tmp_path,
        "tt.csv",
        "class_section,day,period,teacher,subject\n6-A,1,1,Bilal,Eng",
    )
    result = parse_timetable_long(empty_db, path)
    assert result.problems == []
    assert result.slots[0].teacher_id == 1


def test_long_import_reports_unknown_teacher_with_line_number(empty_db, tmp_path):
    path = write(
        tmp_path,
        "tt.csv",
        "class_section,day,period,teacher,subject\n6-A,1,1,Nobody At All,Eng",
    )
    result = parse_timetable_long(empty_db, path)
    assert not result.ok
    assert "line 2" in result.problems[0]
    assert "Nobody At All" in result.problems[0]


def test_long_import_rejects_two_rows_for_one_slot(empty_db, tmp_path):
    """The 630 law: each slot is assigned exactly once."""
    path = write(
        tmp_path,
        "tt.csv",
        "class_section,day,period,teacher,subject\n"
        "6-A,1,1,Bilal,Eng\n"
        "6-A,1,1,Maryam,Urdu",
    )
    result = parse_timetable_long(empty_db, path)
    assert any("already filled" in p for p in result.problems)


def test_long_import_infers_tukra_past_capacity(empty_db, tmp_path):
    """Class 1 (id 15) has capacity 5 + 2 extras: periods 6 and 7 are extras."""
    rows = "\n".join(f"1,1,{p},Bilal,Eng" for p in range(1, 8))
    path = write(tmp_path, "tt.csv", "class_section,day,period,teacher,subject\n" + rows)
    result = parse_timetable_long(empty_db, path)
    assert result.problems == []
    kinds = [s.slot_type for s in sorted(result.slots, key=lambda s: s.period)]
    assert kinds == ["regular"] * 5 + ["tukra"] * 2


def test_long_import_allows_free_text_only_on_extras(empty_db, tmp_path):
    """Req 7: an extra may carry a custom name; a regular period may not."""
    rows = "\n".join(f"1,1,{p},Bilal,Eng" for p in range(1, 6))
    rows += "\n1,1,6,Bilal,Writing Skill"
    path = write(tmp_path, "tt.csv", "class_section,day,period,teacher,subject\n" + rows)
    result = parse_timetable_long(empty_db, path)
    assert result.problems == []
    extra = [s for s in result.slots if s.slot_type == "tukra"][0]
    assert extra.custom_subject == "Writing Skill"
    assert extra.subject_id is None


def test_long_import_rejects_unknown_subject_on_a_regular_period(empty_db, tmp_path):
    path = write(
        tmp_path,
        "tt.csv",
        "class_section,day,period,teacher,subject\n6-A,1,1,Bilal,Astrophysics",
    )
    result = parse_timetable_long(empty_db, path)
    assert any("not a known subject" in p for p in result.problems)


# ---------------------------------------------------------------------------
# timetable import — wide (teacher-grid) format
# ---------------------------------------------------------------------------


def test_wide_import_reads_a_teacher_grid(empty_db, tmp_path):
    path = write(
        tmp_path,
        "grid.csv",
        "teacher,P1,P2\nBilal,Eng 6-A,Math 6-B\nMaryam,Urdu 7-A,",
    )
    result = parse_timetable_wide(empty_db, path)
    assert result.problems == []
    # Two full-week cells for Bilal (5 days each) + one for Maryam.
    assert len(result.slots) == 15


def test_wide_import_honours_the_day_suffix(empty_db, tmp_path):
    # The day-suffix contains commas, so a real CSV export quotes the cell —
    # which is exactly what Excel and Google Sheets emit.
    path = write(tmp_path, "grid.csv", 'teacher,P1\nBilal,"Eng 6-A(1,2,3)"')
    result = parse_timetable_wide(empty_db, path)
    assert result.problems == []
    assert sorted(s.day for s in result.slots) == [1, 2, 3]


def test_wide_import_reports_unreadable_cells_with_position(empty_db, tmp_path):
    path = write(tmp_path, "grid.csv", "teacher,P1\nBilal,???")
    result = parse_timetable_wide(empty_db, path)
    assert any("P1" in p and "line 2" in p for p in result.problems)


def test_wide_import_requires_a_teacher_column(empty_db, tmp_path):
    path = write(tmp_path, "grid.csv", "name,P1\nBilal,Eng 6-A")
    with pytest.raises(ImportError_, match="teacher"):
        parse_timetable_wide(empty_db, path)


# ---------------------------------------------------------------------------
# preview and apply
# ---------------------------------------------------------------------------


def test_preview_states_the_derived_total_not_a_hard_coded_630(empty_db, tmp_path):
    path = write(
        tmp_path, "tt.csv", "class_section,day,period,teacher,subject\n6-A,1,1,Bilal,Eng"
    )
    result = parse_timetable_long(empty_db, path)
    lines = preview_timetable_import(empty_db, result)
    expected = empty_db.execute(
        "SELECT SUM(capacity + extras) * 5 FROM class_sections"
    ).fetchone()[0]
    assert any(str(expected) in line for line in lines)
    assert any("still be open" in line for line in lines)


def test_apply_writes_rows_and_reports_the_count(empty_db, tmp_path):
    path = write(
        tmp_path,
        "tt.csv",
        "class_section,day,period,teacher,subject\n6-A,1,1,Bilal,Eng\n6-A,2,1,Bilal,Eng",
    )
    result = parse_timetable_long(empty_db, path)
    written = apply_timetable_import(empty_db, result)
    assert written == 2
    assert empty_db.execute("SELECT COUNT(*) FROM assignments").fetchone()[0] == 2


def test_apply_refuses_while_problems_remain(empty_db, tmp_path):
    path = write(
        tmp_path,
        "tt.csv",
        "class_section,day,period,teacher,subject\n6-A,1,1,Ghost Teacher,Eng",
    )
    result = parse_timetable_long(empty_db, path)
    with pytest.raises(ImportError_, match="unresolved"):
        apply_timetable_import(empty_db, result)


def test_apply_replaces_rather_than_duplicating(empty_db, tmp_path):
    path = write(
        tmp_path, "tt.csv", "class_section,day,period,teacher,subject\n6-A,1,1,Bilal,Eng"
    )
    result = parse_timetable_long(empty_db, path)
    apply_timetable_import(empty_db, result)
    apply_timetable_import(empty_db, parse_timetable_long(empty_db, path))
    assert empty_db.execute("SELECT COUNT(*) FROM assignments").fetchone()[0] == 1


def test_round_trip_a_complete_timetable_validates_clean(empty_db, tmp_path):
    """The real goal: import a full timetable and have the 630 law hold.

    Teacher n takes class-section n, so no teacher is ever double-booked;
    every slot of every class is present exactly once.
    """
    sections = empty_db.execute(
        "SELECT id, name, capacity, extras FROM class_sections ORDER BY id"
    ).fetchall()
    teachers = [
        s for (s,) in empty_db.execute(
            "SELECT short_name FROM teachers WHERE id != 0 ORDER BY id"
        )
    ]
    lines = ["class_section,day,period,teacher,subject"]
    for index, (_cid, name, capacity, extras) in enumerate(sections):
        teacher = teachers[index % len(teachers)]
        for day in range(1, 6):
            for period in range(1, capacity + extras + 1):
                subject = "English" if period <= capacity else "Writing Skill"
                lines.append(f"{name},{day},{period},{teacher},{subject}")
    path = write(tmp_path, "full.csv", "\n".join(lines))

    result = parse_timetable_long(empty_db, path)
    assert result.problems == []
    apply_timetable_import(empty_db, result)

    expected = empty_db.execute(
        "SELECT SUM(capacity + extras) * 5 FROM class_sections"
    ).fetchone()[0]
    assert empty_db.execute("SELECT COUNT(*) FROM assignments").fetchone()[0] == expected
    assert check_conservation(empty_db) == []


DATA_DIR = Path(__file__).resolve().parent.parent / "data"
DEMO_DATA = (DATA_DIR / "demo_seed.sql", DATA_DIR / "demo_timetable.csv")
PRIVATE_DATA = (
    DATA_DIR / "private" / "seed_data.sql",
    DATA_DIR / "private" / "timetable_2026-27.csv",
)
# The demo is always tested; the real school only on a computer that has it.
SHIPPED = [pytest.param(*DEMO_DATA, id="demo")]
if all(path.exists() for path in PRIVATE_DATA):
    SHIPPED.append(pytest.param(*PRIVATE_DATA, id="private"))


@pytest.mark.parametrize("seed_path, timetable_path", SHIPPED)
def test_production_seed_loads_and_is_self_consistent(
    tmp_path, seed_path, timetable_path
):
    """Each roster the app can start from must actually load.

    The suite otherwise runs on tests/fixtures/test_seed.sql, so without this
    a broken production seed would ship green — which is the same class of
    mistake as testing a core no user can reach.
    """
    from timetable.db import create_fresh_db
    from timetable.views import DAYS, PERIODS

    db = create_fresh_db(str(tmp_path / "prod.db"), seed_file=str(seed_path))
    try:
        # Every class-section fills the school day exactly.
        for name, capacity, extras in db.execute(
            "SELECT name, capacity, extras FROM class_sections"
        ):
            assert capacity + extras == len(list(PERIODS)), name

        # The Unassigned sentinel survives, and Library is not a subject.
        assert db.execute("SELECT COUNT(*) FROM teachers WHERE id = 0").fetchone()[0] == 1
        assert db.execute(
            "SELECT COUNT(*) FROM subjects WHERE canonical_name = 'Library'"
        ).fetchone()[0] == 0

        # Short names appear on the printed timetable and must be unique.
        shorts = [s for (s,) in db.execute("SELECT short_name FROM teachers")]
        assert len(shorts) == len(set(shorts))

        # The teachers' own targets should account for the whole timetable.
        expected = db.execute(
            "SELECT SUM(capacity + extras) * ? FROM class_sections", (len(list(DAYS)),)
        ).fetchone()[0]
        targets = db.execute(
            "SELECT SUM(target_periods) FROM teachers WHERE id != 0"
        ).fetchone()[0]
        assert targets == expected, (
            f"teacher targets sum to {targets} but the timetable needs {expected}"
        )
    finally:
        db.close()


@pytest.mark.parametrize("seed_path, timetable_path", SHIPPED)
def test_shipped_timetable_imports_with_zero_violations(
    tmp_path, seed_path, timetable_path
):
    """Importing the timetable that goes with each roster must reach a
    complete, clean timetable, end to end."""
    from timetable.db import create_fresh_db
    from timetable.validation import run_all_validations

    db = create_fresh_db(str(tmp_path / "prod.db"), seed_file=str(seed_path))
    try:
        imported = parse_timetable_long(db, timetable_path)
        assert imported.problems == []
        written = apply_timetable_import(db, imported)

        expected = db.execute(
            "SELECT SUM(capacity + extras) * 5 FROM class_sections"
        ).fetchone()[0]
        assert written == expected
        assert run_all_validations(db) == []
    finally:
        db.close()


def test_generated_templates_parse_cleanly(tmp_path):
    """The blank templates the app hands the user must survive a round-trip
    through its own importer. A real teacher name contains a comma
    ('Mr. Muhammad Bilal, C/Ins'), so a hand-formatted line would produce a
    malformed file the importer then rejects for what looks like the user's
    mistake."""
    from timetable.ui.import_screen import write_roster_templates

    written = write_roster_templates(tmp_path / "templates")
    assert len(written) == 3

    roster = parse_roster(*written)
    assert roster.problems == []
    assert "Mr. Muhammad Bilal, C/Ins" in [
        r.values["full_name"] for r in roster.teachers
    ]


def test_apply_is_atomic_on_failure(empty_db, tmp_path, monkeypatch):
    """A constraint failure part-way must leave the previous timetable intact,
    not half-overwritten."""
    good = write(
        tmp_path, "good.csv", "class_section,day,period,teacher,subject\n6-A,1,1,Bilal,Eng"
    )
    apply_timetable_import(empty_db, parse_timetable_long(empty_db, good))
    before = empty_db.execute("SELECT COUNT(*) FROM assignments").fetchone()[0]

    result = parse_timetable_long(empty_db, good)
    result.slots[0].day = 99  # violates the schema's day CHECK constraint

    with pytest.raises(sqlite3.Error):
        apply_timetable_import(empty_db, result)
    assert empty_db.execute("SELECT COUNT(*) FROM assignments").fetchone()[0] == before
