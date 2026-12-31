# FEAT-096 — Class-Filtered Subject Dropdown

**Phase:** P12 · **Issue 2 of 4** in the post-release round.
**Feature:** FEAT-096 (`timetable/operations.py`, `timetable/ui/pickers.py`,
and six picker sites)
**Upstream deps:** FEAT-082 (canonical pickers), FEAT-091
(`staffing._subject_options`, the existing class-scoped precedent).
**Schema:** **no change.** D1 stands — subjects stay global, no mapping table,
no seed rewrite, no migration.

---

## 1. Goal

Verbatim requirement:

> - Currently there is a single flat list of all subjects, identical for every
>   class.
> - Required: when the class is known, the subject picker lists ONLY that
>   class's subjects. Assigning a subject to a teacher for class 8 shows only
>   class 8's subjects.
> - The user's framing: "Eng is mapped with 8th, but Eng 8A is different from
>   Eng 8B, because both require a separate teacher to teach."
> - The system MUST allow the same subject of the same class to be assigned to
>   two different teachers.

Today `pickers.subject_options(db)` returns all 16 subjects regardless of
context, so choosing a subject for class 1 offers Chemistry and Physics.

---

## 2. Two findings that shape this spec

### 2.1 The requirement about two teachers is already satisfied

No `UNIQUE` constraint touches `(class_section_id, subject_id)`. The only
related validator, `check_weekly_regular_columns`, constrains *within one
period*: a period holding two `(teacher, subject)` combos is a violation unless
registered in `split_regular_slots`. Two different **periods** of the same class
carrying the same subject with different teachers is untouched by every
validator — and it already happens in the live database:

```
same subject, same class, DIFFERENT periods, different teachers:
   ('7A', 'Computer', 2, 2)
```

**So this requirement needs no new code.** What it needs is a filter that does
not *introduce* a restriction. §7 makes that a regression test rather than an
assumption.

### 2.2 The filter cannot be unconditional — the builder would deadlock

The subject set is derived from a class's own assignment rows. On a **fresh
database that has none**, the derivation returns nothing:

```
assignments in a fresh seeded db: 0
subjects derivable for class 9  : 0
```

The Builder screen exists precisely to fill an empty timetable. A filter applied
unconditionally would offer it **zero subjects** and make initial construction
impossible — the feature would break the one screen whose whole job is the case
it breaks.

There is a second, quieter version of the same trap: a class that has been
running normally but loses a column entirely (the row deleted, not orphaned —
an orphan keeps its `subject_id`). That subject vanishes from the derived list
and can never be put back through a filtered picker.

**Therefore the filter is a default, not a cage.** §4 defines the two escapes.

---

## 3. The derivation

New in `operations.py`, beside the other `list_*` readers:

```python
def list_class_subjects(
    db: sqlite3.Connection, class_section_id: int
) -> list[tuple[int, str]]:
    """The subjects this class-section actually teaches, id and canonical name,
    ordered by name. Derived from the class's own regular assignment rows —
    never from grade capacity rules."""
```

```sql
SELECT DISTINCT s.id, s.canonical_name
FROM assignments a JOIN subjects s ON s.id = a.subject_id
WHERE a.class_section_id = ? AND a.slot_type = 'regular'
ORDER BY s.canonical_name
```

Placed in `operations.py`, not in `pickers.py`, so it is testable without
importing Flet (law 4.2).

### 3.1 Why not the grade capacity rule

`seed_data.sql` carries only a comment —

```
--   grades 6-10: 7 subjects, no extras
--   grades 4-5 : 6 subjects + 1 extra
--   grades 1-3 : 5 subjects + 2 extras
```

— and it does **not** predict the real subject sets. Measured against
production: 7A has **6** where the rule says 7 (one subject occupies two
periods), and 10A/10B have **8** where the rule says 7 (the elective block puts
Computer and Biology in one period). The rule describes periods per day, not
distinct subjects, and using it would be wrong for 3 of 18 class-sections.

`slot_type = 'regular'` is deliberate: a tukra may carry a free-text
`custom_subject` with a NULL `subject_id`, and extras are not part of a class's
taught subject set.

---

## 4. The picker

`pickers.subject_options` gains two optional keyword arguments. Existing callers
pass neither and are unchanged — asserted, not assumed.

```python
def subject_options(
    db: sqlite3.Connection,
    *,
    class_section_id: Optional[int] = None,
    include_all: bool = False,
) -> list[ft.dropdown.Option]:
```

| `class_section_id` | class has subjects | `include_all` | Result |
|---|---|---|---|
| `None` | — | — | all subjects (today's behaviour, unchanged) |
| given | yes | `False` | **only that class's subjects** |
| given | **no** | `False` | **all subjects** — the anti-deadlock escape (§2.2) |
| given | — | `True` | all subjects — the deliberate escape |

### 4.1 The two escapes, and why both exist

**Automatic** — an empty derived set falls back to the full list. Without it the
Builder cannot start a timetable. This escape is silent because there is nothing
to tell the user: the class has no subjects yet, so "only this class's subjects"
has no meaning to honour.

**Deliberate** — every filtered picker is accompanied by a
`ft.Checkbox(label="Show all subjects")`. Ticking it re-renders the options
unfiltered. This is how a class gains a subject it has never had, and how the
lost-column trap door is escaped. It is **off by default**, so the requirement's
"lists ONLY that class's subjects" is what the user sees first.

A checkbox's change event is **`on_change`**, which is correct for
`ft.Checkbox`; the `on_select` rule is `ft.Dropdown`-only (CLAUDE.md §8).

---

## 5. Every site, and what happens to it

Nine places know the subject list. Each is listed with its verdict, because a
filter applied to one and missed on another is the whole risk in this issue.

| # | Site | Class in context? | Action |
|---|---|---|---|
| 1 | `class_editor.py:181` (add a period) | yes — `class_section_id` parameter | **filter** |
| 2 | `class_editor.py:338` (split-regular parts) | yes — parameter | **filter** |
| 3 | `cell_edit.py:64` (per-day reassign) | yes — already fetched by the row query | **filter** |
| 4 | `open_slots.py:101` | yes — `slot.class_section_id`, and the dropdown is already built per row | **filter** |
| 5 | `solver_screen.py:92` | yes — the enclosing function already reads `int(class_dd.value)` | **filter** |
| 6 | `builder.py:41` | **only after the user picks a class** | **filter, refreshed on class change** — §5.1 |
| 7 | `assignment_picker.py:54` | **no** — one dropdown serves many slots from different classes | **restructure** — §5.2 |
| 8 | `solver_screen.py:150` | not a picker | **no change** — §5.3 |
| 9 | `importer.py:310` | not a picker | **no change** |

`staffing._subject_options` (`staffing.py:39`) is already class-scoped and is
the precedent this feature generalises. It is **not** touched: it lists a class's
*unstaffed columns* keyed by period, which is a different and narrower question.

### 5.1 The builder needs a refresh, not just a filter

`builder.py` holds `teacher_dd`, `class_section_dd` and `subject_dd` in one
form, and already has a `refresh_options()` subscribed to the bus. The subject
list must additionally rebuild when **the class dropdown changes** — wired with
`on_select`, because `ft.Dropdown` has no `on_change` and assigning one silently
creates an inert attribute that nothing calls (CLAUDE.md §8, and the defect that
rule exists for).

Until a class is chosen, `class_section_dd.value` is `None`, so the picker shows
all subjects. That is correct: no class is known yet.

### 5.2 `assignment_picker` must move its dropdown into the row

Its subject dropdown is built **once, above the results list**, and then serves
every open slot rendered beneath it — slots that belong to different classes.
There is no single class to filter by, so the dropdown moves **into each row**,
which is exactly what `open_slots.py` already does:

```python
    def build_row(slot: OpenSlot) -> ft.Control:
        ...
        subject_dd = (
            None
            if slot.source == "orphan"
            else ft.Dropdown(label="Subject", options=subject_options(db), width=170)
        )
```

`OpenSlot` carries `class_section_id`, so once the dropdown is per-row the
filter is direct. Only rows whose `source != "orphan"` get one — an orphan
already carries its subject.

### 5.3 A correction to the recon report

Recon flagged `solver_screen.py:150` as "a second, direct query that does not go
through `subject_options` at all", and warned a filter would miss it. On reading
the surrounding code that is **wrong, and the warning does not apply**:

```python
        names = {
            sid: name
            for sid, name in db.execute("SELECT id, canonical_name FROM subjects")
        }
```

It is an id-to-name lookup used to render the generated draft, not a picker. It
must show the name of whatever the solver chose, so filtering it would be a
defect. Same for `importer.py:310`, which matches imported names to ids.

Recording the correction rather than quietly dropping the item, because the
recon report is what the sizing was approved against.

---

## 6. Empty and invalid states

| State | Behaviour |
|---|---|
| Class has no assignments yet (fresh build) | Full list, silently (§4.1). |
| Class has assignments but all are tukra | Derived set empty → full list. Correct: no regular subject has been chosen for it yet. |
| Class deleted between render and use | The query returns nothing → full list. No exception. |
| `class_section_id` names a class that does not exist | Same — empty result, full list, no crash. |
| A subject was removed from `subjects` while a class still references it | Impossible: `subject_id` is `REFERENCES subjects(id) ON DELETE RESTRICT`. |
| "Show all subjects" ticked, then class changed | Options rebuild unfiltered; the checkbox stays ticked until the user clears it. |

---

## 7. Invariants, and how each is preserved

This feature writes nothing. It changes which options a dropdown offers.

| Invariant | How preserved |
|---|---|
| **630 slots, each assigned exactly once** | No mutation path is touched. The verbs behind every one of these pickers are unchanged. Tested by asserting the full assignment snapshot is identical after building every filtered picker. |
| **Split-regular covers 5 days exactly once** | `class_editor.py:338` filters its parts' subject options only; `set_split_regular` is unchanged. |
| **Class master, orphan-don't-delete, view agreement** | Untouched — no writes. |
| **Same subject, two teachers, one class** | §2.1. A regression test asserts a class's derived list still contains a subject already taught by two teachers, so the filter cannot hide the second assignment's subject from the picker. |
| **No dead end** | §4.1's two escapes, each with its own test. |

---

## 8. Acceptance criteria — quantitative

1. `list_class_subjects(db, 17)` on production data returns exactly 8 rows:
   Chemistry, Computer, English, Maths, Pakistan Studies, Physics, TJQ, Urdu.
2. `list_class_subjects` returns `[]` for a class with no regular assignments,
   and **never raises**.
3. `subject_options(db)` with no keywords returns **all 16** subjects — byte
   identical to today, asserted for every existing caller.
4. `subject_options(db, class_section_id=17)` returns 8 options; for class 1 it
   returns 5.
5. `subject_options(db, class_section_id=X)` where X has no assignments returns
   all 16.
6. `subject_options(db, class_section_id=17, include_all=True)` returns all 16.
7. All **six** filtered sites pass a real `class_section_id`; a test enumerates
   them so a site added later without a filter is caught.
8. Building every picker leaves `SELECT * FROM assignments` identical.
9. A class where one subject is taught by two teachers still lists that subject
   exactly once.
10. Full suite green, **zero new failures, zero skips**, `ruff check .` clean,
    **no new dependency**, **no schema change**.

---

## 9. Out of scope

- **A class-subject mapping table.** D1 settled it: subjects stay global and the
  set is derived. §3.1 records why the grade rule cannot substitute.
- **Restricting which subjects a class is *allowed* to have.** This feature
  filters a picker; it does not validate. No new validator, and
  `check_*` is untouched.
- **`staffing._subject_options`** — already class-scoped, answering a narrower
  question.
- **The importer and the solver's draft renderer** — §5.3.
- **Tukra subject entry.** An extra carries free text (`custom_subject`), which
  is the one place free text is sanctioned (law 4.4).

---

## 10. Requirement trace

| Verbatim requirement | Satisfied by |
|---|---|
| "single flat list of all subjects, identical for every class" | §1 — the gap. |
| "when the class is known, the subject picker lists ONLY that class's subjects" | §3 (derivation), §4 (the picker), §5 sites 1–7. |
| "Assigning a subject to a teacher for class 8 shows only class 8's subjects" | §8.4 — quantitative, per class-section. |
| "Eng 8A is different from Eng 8B… separate teacher" | §2.1 — already true; §7 keeps it true. |
| "MUST allow the same subject of the same class to two different teachers" | §2.1, §8.9. No code needed; a regression test guards it. |
| D1: filtered dropdown, no data-model change | §Schema, §9. |
| CONTEXT: 630 absolute | §7, §8.8 — this feature writes nothing. |
| CONTEXT: no new runtime dependency | §8.10. |
| CONTEXT: no logic inside widgets | §3 — the derivation is in `operations.py`; pickers render it. |

---

## 11. Build order

| # | Layer | RED proves | Commit |
|---|---|---|---|
| 0 | This spec + `docs/manual-tests/FEAT-096.md`; baseline green | 663 is the baseline | `docs(P12): FEAT-096 spec` |
| 1 | `list_class_subjects` + `subject_options` keywords | production sets exactly; empty class returns `[]`; no-keyword call unchanged; both escapes work | `feat(P12): a class's own subjects` |
| 2 | The six sites, including the two restructures | every filtered site passes a class; the builder refreshes on class change; assignment_picker filters per row | `feat(P12): every picker knows its class` |

Layers 1 and 2 ship in immediate succession — `list_class_subjects` is a public
name in `operations.py` and the reachability sweep requires a UI reference.

## 12. Verification

```bash
PY=./.venv/Scripts/python.exe
RUFF=ruff

$PY -m pytest -q && $RUFF check .
$PY -m timetable.app     # then docs/manual-tests/FEAT-096.md by hand
```

Dropdown contents are not verifiable by the automated suite on this machine —
synthetic input does not reach the Flutter window (CLAUDE.md §8) — so the manual
checklist is a layer-0 deliverable, written before any code.
