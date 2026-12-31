# School Timetable Manager

A desktop app for building and changing a school's weekly timetable. It runs
fully offline on one Windows PC and keeps everything in a single SQLite file.

Many schools keep one sheet per teacher and another per class, and the two drift
apart. Here both views come from the same data, so they cannot disagree.

<img width="1800" height="1136" alt="Weekly timetable for one class, with 630 of 630 periods filled and no clashes" src="https://github.com/user-attachments/assets/44178778-f8d2-4b95-b07f-e6092000e8f3" />

## Demo video

https://github.com/user-attachments/assets/22c11a0d-9c7e-401e-b791-bcad21653293

## Features

- **Clash and gap checks.** Every slot must be filled exactly once. Double
  bookings, empty periods and wrong teacher totals are listed as you work.
- **Preview before every change.** You see the effect of an edit before it is
  saved, and cancelling changes nothing.
- **Chain moves.** Moving a lesson suggests the other swaps needed to make it fit.
- **Staff changes.** When a teacher leaves, their periods become open slots
  instead of disappearing.
- **Computer/Biology pairs, extra periods, and subjects split across the week.**
- **Automatic generation** with Google OR-Tools (optional).
- **Import** from CSV, and **export** to PDF, Excel and CSV in five layouts.

## Screenshots

**Moving a lesson: the app suggests a plan, step by step**

<img width="1800" height="1292" alt="A three-step plan with the affected periods highlighted" src="https://github.com/user-attachments/assets/3dbfafcd-d3eb-4983-8ef1-c396172ad364" />

**All teachers in one grid**

<img width="1800" height="1292" alt="Weekly grid of all teachers" src="https://github.com/user-attachments/assets/abe948cf-476f-47a3-833f-6c7e62457b55" />

All names in the video and pictures are invented.

## Run it

You need Python 3.11 or newer. In PowerShell:

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m timetable.app
```

The app starts with an **invented demo school**: 26 fictional teachers and 18
classes. For a complete timetable, open the import tab and import
`data/demo_timetable.csv`.

## Use your own school's data

This repository is public, so real data stays out of it:

1. Put your roster in `data/private/seed_data.sql`, in the same format as
   `data/demo_seed.sql`. A new database uses it instead of the demo. You can also
   load CSV files from the import tab.
2. Turn on the commit check, once per clone:

   ```powershell
   git config core.hooksPath .githooks
   ```

Git ignores `data/private/`, databases and exports. The check then stops any
commit whose files or message contain a name from your private roster or local
database. To block other words, such as the school's name, list them in
`data/private/blocked_terms.txt`, one per line. The check reads text only, so look
at screenshots yourself.

## Build a Windows app

```powershell
.venv\Scripts\python.exe build.py --demo
```

This creates `dist\TimetableManager.exe`. Run it with `--diagnose` to verify the
build. **Without `--demo`, the build includes your private roster if you have one.
Never publish that file.**

## Tests

```powershell
.venv\Scripts\python.exe -m pytest -q
```

## How it was built

I wrote the requirements and specifications, and built the app with Claude Code.

## Documents

- [SPEC.md](SPEC.md): the full specification
- [MY_REQUIREMENTS.md](MY_REQUIREMENTS.md): the original requirements
- [docs/](docs/README.md): feature specs and manual test checklists

## Licence

[MIT](LICENSE)
