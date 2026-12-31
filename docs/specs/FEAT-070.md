# FEAT-070 — Package to a Single .exe

**Phase:** P7 (Packaging — the final phase)
**Feature:** FEAT-070 (`flet pack` build process, `backup_database`, the "no network calls at runtime" verification)
**Upstream deps:** FEAT-055 (P5 UI complete). **P6 (solver, FEAT-060/061) is explicitly optional** — FEATURES_BACKLOG.md's own dependency summary states *"Ship P0–P5 for a fully working app; P6 (solver) is an enhancement, not a blocker for v1,"* and FEAT-070's own Upstream line reads *"FEAT-055 (P6 optional)"* — parenthetical, not required.
**Downstream gates:** none — this is the last feature in the project.

This spec is almost entirely a build/release process plus a manual smoke-test checklist (§4) — CLAUDE.md §6's UI carve-out extends naturally to packaging for the same reason (nothing here is "logic" in the P1–P4 sense). Two small pieces genuinely are pure, testable code (`backup_database`, §2.2, and the no-network-import scan, §2.3), and get real acceptance criteria (§3).

Drafted and self-hardened without a separate multi-turn CLARIFY interview, matching every prior spec's precedent.

---

## 1. Goal

FEATURES_BACKLOG.md's FEAT-070 entry: *"`flet pack` to a one-file double-click executable; smoke-test offline launch; `.db` backup/export action."* (Req B.) Functional goals: *"Single `.exe`, opens offline in one double-click. `.db` backup/export available. No network calls at runtime."* MY_REQUIREMENTS §B, the original ask: *"I want to run the app in one or very few clicks; it should have a good interface, and be easy to open frequently without dependencies... Who will use it: Only me, on only my PC."* CLAUDE.md §1: *"No web server, no cloud, no network calls at runtime, no browser storage. The app must run fully offline."*

### 1.1 The OR-Tools packaging risk, conditionally

CLAUDE.md §2's "verify `flet pack` with OR-Tools imported EARLY... find out on day one, not at the end" instruction is, by the time this feature actually runs, **only relevant if P6 (FEAT-060/061) was actually built for this release.** Since P6 is explicitly optional for v1 (§ header above), this spec's own packaging step is a second, natural checkpoint for that verification regardless of when it first happened: if `requirements.txt` includes `ortools` at packaging time, the spike from CLAUDE.md §2 (or an equivalent verification, if it was somehow skipped until now) **must** pass before this feature can be called done; if `ortools` is absent (P6 skipped for this release, the permitted path), this risk simply does not apply, and `flet pack`'s only real dependencies are the already-shipped `reportlab`/`openpyxl`/`pandas`/`pytest` (`requirements.txt`, confirmed current as of FEAT-031) plus Flet itself.

---

## 2. Functional Requirements

### 2.1 Build process — `flet pack`

```bash
flet pack timetable/app.py --name TimetableManager --onefile
```

(CLAUDE.md §2's own pinned command, restated here as this feature's actual deliverable step, not re-derived.) Run from a clean virtual environment matching `requirements.txt` exactly — no packages installed ad hoc that aren't pinned, so the built `.exe`'s dependency set is reproducible from the repository alone.

### 2.2 `.db` backup/export — `backup_database`

```python
def backup_database(db_path: str, backup_dir: str) -> str:
    """FEAT-070.md §2.2. Copies the live .db file to backup_dir with a
    timestamped name (timetable_backup_YYYY-MM-DD_HHMMSS.db), never
    overwriting an existing backup (a fresh timestamp per call makes a
    collision astronomically unlikely, but the copy itself uses a
    'never silently overwrite' shutil call consistent with
    timetable/db.py's own init_db precedent: 'Raises FileExistsError if
    db_path already exists'). Raises FileNotFoundError if db_path
    doesn't exist -- a genuine caller/environment error (CLAUDE.md law
    4.7), not a value to report softly. Pure file I/O, no Flet import,
    lives in timetable/db.py alongside every other file-lifecycle
    function this module already owns (init_db, create_fresh_db)."""
    if not Path(db_path).exists():
        raise FileNotFoundError(f"No database file at {db_path}")
    Path(backup_dir).mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    dest = Path(backup_dir) / f"timetable_backup_{timestamp}.db"
    if dest.exists():
        raise FileExistsError(f"Backup destination already exists: {dest}")
    shutil.copy2(db_path, dest)
    return str(dest)
```

**A plain file copy, not a DB-level export/dump.** MY_REQUIREMENTS/backlog describe "backup/export" in the everyday sense of "make a copy I can keep safe or move to another machine," not a schema-aware export format — `shutil.copy2` (preserving metadata) is sufficient and simplest; a SQLite `.db` file is already a single, portable, self-contained file (CLAUDE.md §1: "one local `.db` file"), so there is nothing else an "export" would need to bundle.

### 2.3 "No network calls at runtime" — a concrete, automatable check

**Resolved: verified the same way FEAT-031's `test_export_all_contains_no_flet_import` proved its own negative claim — an AST-based import-statement scan, not a manual, unrepeatable visual read-through.**

```python
_FORBIDDEN_NETWORK_MODULES = {"requests", "urllib", "http", "socket", "smtplib", "ftplib", "websocket", "httpx"}


def check_no_network_imports(package_dir: str) -> list[str]:
    """FEAT-070.md §2.3. Walks every .py file under package_dir, parses
    it with ast, and collects any top-level import naming a module in
    _FORBIDDEN_NETWORK_MODULES. Returns the list of (violating) module
    names found -- empty means clean. smtplib is included even though
    SPEC.md §6 names it as a possible *future* feature ('Optional later:
    smtplib + Gmail app password') -- explicitly not built yet, so its
    absence is exactly what this check should currently confirm; the day
    email-send is actually implemented, this check's forbidden set (and
    CLAUDE.md's own 'no network calls at runtime' law) both need a
    deliberate, visible update, not a silent exception."""
```

This is a **release-gate check**, run as part of this feature's own verification (§3), not a permanent addition to the ordinary `pytest -q` suite every other feature's tests join (CLAUDE.md §6's testing mandates are about the `validation`/`views`/`operations`/`exports` logic layers; this is a packaging-time property check, run at P7, the same way `flet pack` itself is a P7 action, not a per-commit one) — though nothing prevents also running it in CI if that's ever set up; this spec does not mandate where in the pipeline it runs, only that it exists and is automated rather than manual.

---

## 3. Acceptance Criteria — `backup_database`, `check_no_network_imports` (the two pure, testable units)

**`backup_database`:**
- [ ] Copies the file to `backup_dir` with a correctly-formatted timestamped name.
- [ ] Raises `FileNotFoundError` on a missing source, no directory created, no partial file left.
- [ ] Two calls in quick succession (different timestamps, assuming at least 1-second resolution) produce two distinct backup files, neither overwriting the other.
- [ ] Copied file's contents are byte-identical to the source (a real `sqlite3.connect` + query against the copy returns the same data as the original).

**`check_no_network_imports`:**
- [ ] Returns `[]` against the current, real `timetable/` package (the concrete, as-of-this-spec proof the codebase is currently clean).
- [ ] Detects a deliberately-injected `import requests` in a synthetic fixture package.
- [ ] Detects `import smtplib` specifically (confirming the explicitly-deferred email feature, if ever added without updating this check, would be caught, not silently missed).
- [ ] Does not false-positive on an unrelated module whose name merely contains a substring of a forbidden one (e.g. a hypothetical local module literally named `mysocket_utils` should not match `socket` — verified via exact top-level module-name comparison, not substring matching, mirroring FEAT-031's own AST-based, not string-substring-based, resolution for the identical class of false-positive risk).

Test naming per CLAUDE.md §5/§6 convention: `test_backup_database_creates_timestamped_copy`, `test_backup_database_missing_source_raises_no_partial_file`, `test_backup_database_two_calls_produce_distinct_files`, `test_backup_database_copy_is_byte_identical_and_queryable`, `test_check_no_network_imports_clean_on_real_package`, `test_check_no_network_imports_detects_requests`, `test_check_no_network_imports_detects_smtplib`, `test_check_no_network_imports_no_false_positive_on_similar_name`.

---

## 4. Manual Smoke-Test Checklist (the actual packaging deliverable)

- [ ] `flet pack timetable/app.py --name TimetableManager --onefile` completes without error from a clean virtual environment matching `requirements.txt`.
- [ ] The produced `.exe` launches with a plain double-click — no console window required, no command-line arguments needed (SPEC.md/MY_REQUIREMENTS' "one or very few clicks").
- [ ] Launch succeeds with the machine's network adapter physically disabled or disconnected (the literal "offline" smoke test — not just "didn't happen to make a call during this run," but "cannot make one even if the code tried").
- [ ] The app opens, loads the real `data/timetable.db` (or creates a fresh one if none exists yet), and every screen from FEAT-050 through FEAT-055 (and FEAT-060/061's UI hooks, if P6 was built for this release) renders and responds normally.
- [ ] `check_no_network_imports(package_dir="timetable")` (§2.3) returns `[]` against the final, packaged source tree — run immediately before packaging, not only once, earlier in development.
- [ ] If `ortools` is present in `requirements.txt` for this release: the OR-Tools-bundling spike (§1.1) has been run against *this* build and confirmed successful — not assumed from an earlier, possibly-stale check.
- [ ] `backup_database` is reachable from the running `.exe` (wired into whichever menu/button FEAT-055's teacher panel or a dedicated settings area exposes it — the exact UI location is this feature's own small addition, not a new spec) and produces a valid, openable backup file on a real run.
- [ ] The `.exe`'s file size and startup time are sane for a "double-click and go" desktop tool (no hard numeric threshold specified by SPEC.md/MY_REQUIREMENTS — a subjective but real check: does it feel like the "one or very few clicks, easy to open frequently" experience MY_REQUIREMENTS §B actually asked for).

---

## 5. Out-of-Scope

- **Auto-update mechanisms** — not requested anywhere; the app is a manually-rebuilt, manually-redistributed single file (MY_REQUIREMENTS §B: "only me, on only my PC").
- **Code signing / installer wizards** — SPEC.md/backlog describe a plain `.exe`, not an MSI/signed installer; not requested.
- **Cross-platform packaging** (macOS/Linux builds) — MY_REQUIREMENTS §B is explicitly single-PC, and the environment throughout this project has been Windows (CLAUDE.md's own build commands are Windows-`venv`-shaped).
- **The actual SMTP email-send feature** — SPEC.md §6 explicitly defers it past v1; `check_no_network_imports` (§2.3) exists partly *to keep it deferred visibly*, not to implement it.
- **Restoring from a `backup_database` output** — this spec only produces backups; restoring is a plain file-copy the user (or a future feature) performs manually, no different from restoring any other file backup.

---

## 6. Open Questions

1. **Whether `backup_database` should also offer a "restore" counterpart** (copy a chosen backup file back over the live `.db`, presumably requiring the app to be closed or the connection released first). Resolved against for now — MY_REQUIREMENTS/backlog name only "backup/export," not restore; a user can already restore by closing the app and manually copying a backup file over `data/timetable.db` with no code needed, and building an in-app restore flow safely (handling an open connection, confirming destructive intent) is meaningfully more complex than the backup half this spec actually asks for.
2. **Where exactly in the UI `backup_database` is exposed** (a menu item, a button on the teacher panel, a dedicated settings screen). Not resolved here — a small, low-risk addition to an already-specced screen (FEAT-055) or a trivial new one, not warranting its own spec number, deferred to whoever implements this feature to place sensibly.

---

## Cross-References to Authoritative Docs

- **CLAUDE.md §1:** "No web server, no cloud, no network calls at runtime, no browser storage. The app must run fully offline." — the law §2.3/§4 verify concretely.
- **CLAUDE.md §2:** the exact `flet pack` command (§2.1) and the OR-Tools packaging-risk instruction (§1.1), both restated and applied here rather than re-derived.
- **CLAUDE.md law 4.7:** errors are values, not surprises — the reason `backup_database` raises on a missing source rather than returning a soft failure value.
- **`timetable/db.py`:** `init_db`'s "raises `FileExistsError`, never silently overwrites" precedent, mirrored by `backup_database`'s own collision guard.
- **`docs/specs/FEAT-031.md`:** the AST-based (not substring-based) import-scanning technique this spec's `check_no_network_imports` reuses directly, including the same false-positive risk it was originally built to avoid.
- **`docs/specs/FEAT-060.md` §1.1:** the same OR-Tools packaging-risk finding, first surfaced there, resolved conditionally here (§1.1) depending on whether P6 shipped.
- **SPEC.md §1, §2:** the offline/no-network law and the pinned `flet pack` command this spec's deliverable is built from.
- **MY_REQUIREMENTS.md §B:** the original "one or few clicks, no dependencies, only me, only my PC" request this entire feature exists to satisfy.
- **FEATURES_BACKLOG.md FEAT-070 entry and its dependency summary:** the authoritative scope line and the explicit "P6 is optional for v1" statement §1.1 depends on.

---

## Amendments (P8, 2026-08-08) — the build is scripted, and §1.1's flagged risk was real

This feature was previously "code done, manual smoke-test pending". It has now
actually been run, and running it invalidated §2.1.

### A.1 `flet pack --onefile` no longer exists

Onefile is the **default**; `-D/--onedir` is the alternative. §2.1's command
line is superseded.

### A.2 The build is `python build.py`, not a bare `flet pack`

Two things about this build are non-obvious and **both produce an .exe that
looks fine and fails on the user's machine**:

1. **OR-Tools needs `--collect-all=ortools`.** `flet pack` collects the Python
   modules but not the native libraries beside them, producing an .exe the same
   size as one with no solver at all (84 MB, unchanged), which then reports the
   solver **unavailable at runtime**. With the flag: ~108 MB and a working
   solver. **§1.1's flagged risk was real** — it was flagged when FEAT-060 was
   specified, deferred, and confirmed here.
2. **A conda-based Python needs its runtime DLLs added explicitly** —
   `sqlite3.dll`, `ffi.dll`, `libexpat.dll`, `libbz2.dll`, `liblzma.dll` — or
   the .exe dies on startup with *"DLL load failed while importing _sqlite3"*
   **before the window opens**. Which is exactly what an intermediate build
   during this work did.

Both are encoded in `build.py` (`conda_dll_args()`, the
`--pyinstaller-build-args=--collect-all=ortools` pass-through). `build.py` also
**preserves `dist/data/` across rebuilds**: PyInstaller clears the dist
directory, which is where the packaged app keeps its live database.

### A.3 `--diagnose` — a build nobody launched is a build nobody has verified

```bash
dist\TimetableManager.exe --diagnose
```

`app.diagnose()` reports what actually loaded inside the frozen build: the
`sqlite3` version, an OR-Tools **test solve** (not merely an import), and
pandas/openpyxl/reportlab/flet. A windowed build has no console, so the report
is also written to `diagnose.txt` beside the .exe. Guarded by
`test_diagnose_reports_every_runtime_dependency`.

Add to §4's checklist: **always run `--diagnose` on a fresh build.**

### A.4 Frozen-path split

`app._app_base_dir()` resolves next to the real `.exe` (persistent, writable —
the database), while `db._resource_base_dir()` resolves to `_MEIPASS` (the
ephemeral extraction dir — the read-only bundled `seed_data.sql`). Using one
path for both means either a database that vanishes after every run or a seed
that cannot be found.

### A.5 Verified end to end

The packaged exe launches, creates and seeds `data/timetable.db` beside itself,
and reports `ortools: OK (test solve OPTIMAL)`. **First time this had actually
been run.** The physical checklist items in §4 — double-click launch, network
adapter physically disconnected, "does it feel like one click" — still require
the user's own hands and are not claimed.

CLAUDE.md §2 has been corrected to match.

---

**End of FEAT-070 Spec**
