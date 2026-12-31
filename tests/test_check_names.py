"""The guard that keeps real staff names out of a public repository."""

import subprocess
import sys

import pytest

from timetable.db import resolve_seed_path
from tools import check_names

TERMS = {"zarnak", "zarnakq", "some school"}


@pytest.mark.parametrize(
    "text",
    [
        "Zarnak teaches Maths",
        "ZARNAK",
        "def test_zarnak_moves():",
        r'"5-A\nZarnak"',
        "ZarnakQ",
        "at Some School today",
    ],
)
def test_find_terms_private_name_is_found(text):
    assert check_names.find_terms(text, TERMS)


def test_find_terms_part_of_a_longer_word_is_ignored():
    assert check_names.find_terms("zarnaks bezarnak", TERMS) == []


def test_find_terms_only_the_exact_username_is_allowed(monkeypatch):
    monkeypatch.setattr(check_names, "PUBLIC_USERNAMES", ("A-Zarnak-7",))
    assert check_names.find_terms("Copyright A-Zarnak-7", TERMS) == []
    assert check_names.find_terms("A-Zarnak-7 met Zarnak", TERMS)


def test_find_terms_reports_the_line():
    assert check_names.find_terms("ok\nby Zarnak", TERMS) == [(2, "Zarnak")]


@pytest.mark.parametrize(
    "path", ["data/private/notes.md", "data/timetable.db", "exports/a.pdf", "x.csv"]
)
def test_path_problem_data_file_is_refused(path):
    assert check_names.path_problem(path)


@pytest.mark.parametrize("path", ["data/demo_timetable.csv", "timetable/db.py"])
def test_path_problem_public_file_is_allowed(path):
    assert check_names.path_problem(path) is None


def test_seed_names_reads_only_teachers(tmp_path):
    seed = tmp_path / "seed.sql"
    seed.write_text(
        "INSERT INTO teachers (id, full_name, short_name) VALUES\n"
        "(1, 'Mr. Zarnak O''Dell, SST', 'Zarnak', 'SST');\n"
        "INSERT INTO subjects (id, canonical_name) VALUES\n(1, 'English', 'Eng');\n",
        encoding="utf-8",
    )
    assert check_names._seed_names(seed) == ["Mr. Zarnak O''Dell, SST", "Zarnak"]


def test_staged_check_blocks_a_real_name(tmp_path, monkeypatch, capsys):
    def git(*args):
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    git("init")
    private = tmp_path / "data" / "private"
    private.mkdir(parents=True)
    terms = private / "blocked_terms.txt"
    terms.write_text("zarnak\n", encoding="utf-8")
    monkeypatch.setattr(check_names, "ROOT", tmp_path)
    monkeypatch.setattr(check_names, "TERMS_FILE", terms)
    monkeypatch.setattr(check_names, "SEED_FILE", private / "seed_data.sql")

    notes = tmp_path / "notes.md"
    notes.write_text("Period 1 is free\n", encoding="utf-8")
    git("add", "notes.md")
    assert check_names.main(["--staged"]) == 0

    notes.write_text("Period 1 is Zarnak's\n", encoding="utf-8")
    git("add", "notes.md")
    # Fixing only the copy on disk must not hide what is staged.
    notes.write_text("Period 1 is free\n", encoding="utf-8")
    assert check_names.main(["--staged"]) == 1
    assert "notes.md:1" in capsys.readouterr().out


def test_resolve_seed_path_prefers_private_roster(tmp_path):
    assert resolve_seed_path(tmp_path).name == "demo_seed.sql"
    private = tmp_path / "data" / "private" / "seed_data.sql"
    private.parent.mkdir(parents=True)
    private.touch()
    assert resolve_seed_path(tmp_path) == private


def test_script_runs_on_its_own():
    script = check_names.ROOT / "tools" / "check_names.py"
    result = subprocess.run([sys.executable, str(script)], capture_output=True)
    assert result.returncode == 2
