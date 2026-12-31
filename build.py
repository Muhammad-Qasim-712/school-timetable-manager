"""Package the app to a single .exe — FEAT-070, with the P6 solver bundled.

Run:  python build.py          (bundles data/private/seed_data.sql if present)
      python build.py --demo   (always the invented demo school)

Why this exists rather than a bare `flet pack` in the docs: two things about
this build are non-obvious, and getting either wrong produces an .exe that
looks fine and crashes on the user's machine.

0. **reportlab needs `--collect-data=reportlab`.** Its fonts are data files,
   not modules, and FEAT-098 registers Bitstream Vera from
   `reportlab/fonts/Vera.ttf` to match the design samples. Without the flag the
   .exe has the code and not the font, and the first export raises on the
   user's machine. `--diagnose` reports `fonts:` so a bad build says so.

1. **OR-Tools needs `--collect-all=ortools`.** Without it PyInstaller finds
   the Python modules but not the native libraries beside them
   (`ortools.dll`, `abseil_dll.dll`, `libprotobuf.dll`, …). The build
   succeeds, the .exe is the same size as one without the solver at all, and
   generation silently reports itself unavailable at runtime. This is the
   packaging risk FEAT-060.md §1.1 flagged; it is real and this flag is the
   fix. Cost: roughly +25 MB.

2. **A conda-based Python needs its runtime DLLs added explicitly.** CPython
   from Anaconda loads `_sqlite3` and `_ctypes` from `<base_prefix>/Library/
   bin`, which PyInstaller does not collect. Without them the .exe dies on
   startup with "DLL load failed while importing _sqlite3" — before the
   window ever opens. Harmless no-ops on a python.org install, where the
   directory simply does not exist.

Verify the result with `TimetableManagerV2.exe --diagnose`, which reports
what actually loaded inside the frozen build. A build nobody ran is a build
nobody has verified — that is the mistake this whole file exists to prevent.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from timetable.db import resolve_seed_path

APP_NAME = "TimetableManager"
ENTRY_POINT = "timetable/app.py"

# Loaded by CPython itself on conda installs; absent elsewhere, and skipped
# silently when they are.
CONDA_RUNTIME_DLLS = (
    "sqlite3.dll",
    "libexpat.dll",
    "ffi.dll",
    "libbz2.dll",
    "liblzma.dll",
)


def conda_dll_args() -> list[str]:
    library_bin = Path(sys.base_prefix) / "Library" / "bin"
    if not library_bin.is_dir():
        return []
    args: list[str] = []
    for name in CONDA_RUNTIME_DLLS:
        dll = library_bin / name
        if dll.exists():
            args += ["--add-binary", f"{dll}:."]
        else:
            print(f"  note: {name} not found in {library_bin} — skipping")
    return args


def main() -> int:
    root = Path(__file__).resolve().parent
    demo = root / "data" / "demo_seed.sql"
    seed = demo if "--demo" in sys.argv[1:] else resolve_seed_path(root)
    if not seed.exists():
        print(f"error: {seed} is missing; the packaged app cannot seed a fresh DB")
        return 1
    if seed == demo:
        print("Seed: the DEMO school. Safe to share.")
    else:
        print("Seed: your PRIVATE roster. Do NOT upload this .exe anywhere public;")
        print("      use `python build.py --demo` for a copy you can share.")

    command = [
        str(Path(sys.executable).parent / "flet"),
        "pack",
        ENTRY_POINT,
        "--name",
        APP_NAME,
        # Read from _MEIPASS at runtime by db.py, so it must ship as data.
        "--add-data",
        f"{seed}:{seed.parent.relative_to(root).as_posix()}",
        *conda_dll_args(),
        # The one flag that makes the solver actually work once frozen.
        "--pyinstaller-build-args=--collect-all=ortools",
        # reportlab's fonts are DATA files. PyInstaller collects its modules
        # and not its data, so a build without this registers no font and the
        # first export on the user's machine raises — the same shape of
        # failure as the ortools flag above. Confirmed from the build's own
        # manifest: Analysis-00.toc mentioned reportlab 194 times and
        # Vera*.ttf zero times.
        "--pyinstaller-build-args=--collect-data=reportlab",
        "-y",
    ]
    dist = root / "dist"
    exe = dist / f"{APP_NAME}.exe"
    # A running .exe cannot be replaced, and PyInstaller finds that out only
    # AFTER it has emptied dist/ of everything not locked. A build attempted
    # with the app open once deleted every exported timetable except the one
    # open in Excel. Ask first, touch nothing.
    if exe.exists():
        try:
            with open(exe, "r+b"):
                pass
        except PermissionError:
            print(f"error: {exe} is running. Close the app, then build again.")
            return 1

    # PyInstaller clears the dist directory, which is also where the packaged
    # app keeps its live database and writes its exports (both beside the .exe
    # so they persist). Rebuilding would silently delete a real timetable and
    # every exported file, so set them aside and put them back.
    preserved = [dist / name for name in ("data", "exports") if (dist / name).is_dir()]
    stash = Path(tempfile.mkdtemp(prefix="timetable-dist-")) if preserved else None
    for folder in preserved:
        shutil.copytree(folder, stash / folder.name)
        print(f"Preserving {folder} across the rebuild")

    print("Building:", " ".join(command), "\n")
    result = subprocess.run(command, cwd=root)

    def restore(src, dst):
        # A file another program holds open (an export open in Excel) could
        # not be deleted either, so it is still there: skip it, don't crash
        # the restore of everything after it.
        try:
            return shutil.copy2(src, dst)
        except PermissionError:
            if Path(dst).exists():
                print(f"  kept {dst} (open in another program, never removed)")
                return dst
            raise

    for folder in preserved:
        shutil.copytree(
            stash / folder.name, folder, dirs_exist_ok=True, copy_function=restore
        )
        print(f"Restored {folder}")
    if stash is not None:
        shutil.rmtree(stash, ignore_errors=True)

    if result.returncode != 0:
        print("\nBuild FAILED.")
        print(
            "If it failed while writing the .exe, the previous one is still "
            "running — close it and try again."
        )
        return result.returncode

    if exe.exists():
        print(f"\nBuilt {exe} ({exe.stat().st_size / 1024 / 1024:.0f} MB)")
        print(f"Verify it with:  {exe} --diagnose")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
