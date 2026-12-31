#!/bin/sh
# Prefer the project's own Python; otherwise the first one that really runs.
for py in .venv/Scripts/python.exe .venv/bin/python python3 python; do
  if "$py" -c "import sqlite3" >/dev/null 2>&1; then
    exec "$py" tools/check_names.py "$@"
  fi
done
echo "Name check could not run: no working Python found. Commit stopped." >&2
exit 1
