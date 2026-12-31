"""Refuse to commit private school data. Run by the hooks in .githooks/.

  python tools/check_names.py --staged          staged files (pre-commit)
  python tools/check_names.py --message FILE    a commit message (commit-msg)
  python tools/check_names.py --all             every file git would publish

The names come only from git-ignored files on this computer, so this script
contains none itself: the private seed, any local database, and the optional
data/private/blocked_terms.txt (one exact phrase per line). A clone without
those files has nothing to protect, and the check passes.

It reads text. It cannot see a name inside an image, so look at screenshots
yourself before committing them.
"""

from __future__ import annotations

import re
import sqlite3
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PRIVATE = ROOT / "data" / "private"
TERMS_FILE = PRIVATE / "blocked_terms.txt"
SEED_FILE = PRIVATE / "seed_data.sql"
DATABASES = ("data/timetable.db", "dist/data/timetable.db")
# Invented rosters: a word used in these is public already.
PUBLIC_ROSTERS = ("data/demo_seed.sql", "tests/fixtures/test_seed.sql")

DATA_SUFFIXES = {".db", ".sqlite", ".sqlite3", ".csv", ".xlsx", ".xls", ".pdf"}
ALLOWED_DATA = {"data/demo_timetable.csv"}
# Titles, job words and name parts too common to identify anybody.
COMMON = set(
    """miss vice principal intern attendant asst assistant librarian teacher
    unassigned abdul example""".split()
)
# The repository owner's GitHub username is public, though part of it may also
# be a blocked name. Only this exact spelling is let through.
PUBLIC_USERNAMES = ("Muhammad-Qasim-712",)
TEACHER_ROW = re.compile(r"^\(\d+,\s*'((?:[^']|'')*)',\s*'((?:[^']|'')*)'", re.M)


def _words(text: str) -> set[str]:
    return {w.lower() for w in re.findall(r"[^\W\d_]{4,}", text)}


def _seed_names(path: Path) -> list[str]:
    if not path.exists():
        return []
    sql = path.read_text(encoding="utf-8")
    start = sql.find("INSERT INTO teachers")
    block = sql[start : sql.find(";", start)] if start >= 0 else ""
    return [name for row in TEACHER_ROW.findall(block) for name in row]


def _database_names(path: Path) -> list[str]:
    if not path.exists():
        return []
    db = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)
    try:
        rows = db.execute("SELECT full_name, short_name FROM teachers").fetchall()
    finally:
        db.close()
    return [name for row in rows for name in row]


def blocked_terms() -> set[str]:
    names = _seed_names(SEED_FILE)
    for relative in DATABASES:
        names += _database_names(ROOT / relative)
    public: set[str] = set()
    for relative in PUBLIC_ROSTERS:
        public |= _words(" ".join(_seed_names(ROOT / relative)))
    terms = _words(" ".join(names)) - public - COMMON
    if TERMS_FILE.exists():
        lines = TERMS_FILE.read_text(encoding="utf-8").splitlines()
        terms |= {line.strip().lower() for line in lines if line.strip()}
    return terms


def _without_usernames(text: str) -> str:
    for username in PUBLIC_USERNAMES:
        text = text.replace(username, "")
    return text


def find_terms(text: str, terms: set[str]) -> list[tuple[int, str]]:
    """(line number, term) for each whole-word hit, ignoring case. An escape
    such as "\\n" just before a name in source code still counts as a break."""
    if not terms:
        return []
    choices = "|".join(re.escape(t) for t in sorted(terms, key=len, reverse=True))
    pattern = re.compile(
        rf"(?:(?<![^\W\d_])|(?<=\\n)|(?<=\\t))(?:{choices})(?![^\W\d_])", re.I
    )
    return [
        (number, match.group(0))
        for number, line in enumerate(_without_usernames(text).splitlines(), 1)
        for match in pattern.finditer(line)
    ]


def path_problem(path: str) -> str | None:
    if path.startswith("data/private/"):
        return "is inside data/private/, which must stay on this computer"
    if Path(path).suffix.lower() in DATA_SUFFIXES and path not in ALLOWED_DATA:
        return "is a data or export file, which may hold real names"
    return None


def _git(*args: str) -> bytes:
    return subprocess.run(
        ["git", *args], cwd=ROOT, check=True, capture_output=True
    ).stdout


def _paths(*args: str) -> list[str]:
    return [p for p in _git(*args, "-z").decode("utf-8").split("\0") if p]


def main(argv: list[str]) -> int:
    terms = blocked_terms()
    problems: list[str] = []

    def scan(label: str, content: bytes) -> None:
        for number, term in find_terms(content.decode("utf-8", "replace"), terms):
            problems.append(f"{label}:{number}: private name or term '{term}'")

    if len(argv) == 2 and argv[0] == "--message":
        scan("commit message", Path(argv[1]).read_bytes())
    elif argv in (["--staged"], ["--all"]):
        staged = argv == ["--staged"]
        if staged:
            paths = _paths("diff", "--cached", "--name-only", "--diff-filter=d")
        else:
            paths = _paths("ls-files", "-co", "--exclude-standard")
        for path in paths:
            if not staged and not (ROOT / path).is_file():
                continue
            if reason := path_problem(path):
                problems.append(f"{path}: {reason}")
            scan(f"{path} (file name)", path.encode("utf-8"))
            # The staged version is what gets committed, not the file on disk.
            content = _git("show", f":{path}") if staged else (ROOT / path).read_bytes()
            scan(path, content)
    else:
        print(__doc__)
        return 2

    if problems:
        print("STOPPED: private school data would become public.\n")
        print("\n".join(problems))
        return 1
    if not terms:
        print("name check: no private roster on this computer, nothing to compare")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
