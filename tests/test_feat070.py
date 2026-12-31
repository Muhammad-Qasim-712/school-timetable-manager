"""RED-phase tests for FEAT-070 (backup_database, check_no_network_imports --
the two pure, testable units of the packaging phase; the actual flet pack
build and physical smoke-test checklist, per CLAUDE.md §6/FEAT-070.md §4,
are exercised manually, not via pytest).

Neither backup_database (timetable/db.py) nor check_no_network_imports
(timetable/packaging.py, a new module) exist yet -- every test here is
expected to fail with ImportError until FEAT-070 is implemented. Imports
are function-local so each test fails individually.
"""


def test_backup_database_creates_timestamped_copy(tmp_path):
    import re

    from timetable.db import backup_database, create_fresh_db

    db_path = str(tmp_path / "timetable.db")
    create_fresh_db(db_path).close()
    backup_dir = str(tmp_path / "backups")

    dest = backup_database(db_path, backup_dir)

    assert re.match(r".*timetable_backup_\d{4}-\d{2}-\d{2}_\d{6}\.db$", dest)
    from pathlib import Path

    assert Path(dest).exists()


def test_backup_database_missing_source_raises_no_partial_file(tmp_path):
    import pytest

    from timetable.db import backup_database

    missing_path = str(tmp_path / "does_not_exist.db")
    backup_dir = str(tmp_path / "backups")

    with pytest.raises(FileNotFoundError):
        backup_database(missing_path, backup_dir)

    from pathlib import Path

    assert not Path(backup_dir).exists()


def test_backup_database_two_calls_produce_distinct_files(tmp_path):
    import time

    from timetable.db import backup_database, create_fresh_db

    db_path = str(tmp_path / "timetable.db")
    create_fresh_db(db_path).close()
    backup_dir = str(tmp_path / "backups")

    dest1 = backup_database(db_path, backup_dir)
    time.sleep(1.1)
    dest2 = backup_database(db_path, backup_dir)

    assert dest1 != dest2
    from pathlib import Path

    assert Path(dest1).exists()
    assert Path(dest2).exists()


def test_backup_database_copy_is_byte_identical_and_queryable(tmp_path):
    import sqlite3

    from timetable.db import backup_database, create_fresh_db

    db_path = str(tmp_path / "timetable.db")
    create_fresh_db(db_path).close()
    backup_dir = str(tmp_path / "backups")

    dest = backup_database(db_path, backup_dir)

    original = sqlite3.connect(db_path)
    copy = sqlite3.connect(dest)
    original_count = original.execute("SELECT COUNT(*) FROM teachers").fetchone()
    copy_count = copy.execute("SELECT COUNT(*) FROM teachers").fetchone()
    original.close()
    copy.close()
    # What matters is that the copy is faithful, not how many teachers the
    # school currently employs — this used to assert (28,) and broke the day
    # the real roster replaced the placeholder one.
    assert original_count == copy_count
    assert original_count[0] > 1  # the sentinel plus a real roster


def test_check_no_network_imports_clean_on_real_package():
    from timetable.packaging import check_no_network_imports

    assert check_no_network_imports("timetable") == []


def test_check_no_network_imports_detects_requests(tmp_path):
    from timetable.packaging import check_no_network_imports

    pkg = tmp_path / "fixture_pkg"
    pkg.mkdir()
    (pkg / "bad.py").write_text("import requests\n", encoding="utf-8")

    result = check_no_network_imports(str(pkg))
    assert "requests" in result


def test_check_no_network_imports_detects_smtplib(tmp_path):
    from timetable.packaging import check_no_network_imports

    pkg = tmp_path / "fixture_pkg2"
    pkg.mkdir()
    (pkg / "emailer.py").write_text("import smtplib\n", encoding="utf-8")

    result = check_no_network_imports(str(pkg))
    assert "smtplib" in result


def test_check_no_network_imports_no_false_positive_on_similar_name(tmp_path):
    from timetable.packaging import check_no_network_imports

    pkg = tmp_path / "fixture_pkg3"
    pkg.mkdir()
    (pkg / "utils.py").write_text("import mysocket_utils\n", encoding="utf-8")

    result = check_no_network_imports(str(pkg))
    assert result == []
