# FEAT-014 — `check_class_master_locks` (Class-Master Period-1 Lock)

**Phase:** P1 (validation layer — CLAUDE.md §6 calls this "the heart"; test it hardest)
**Feature:** FEAT-014 (`check_class_master_locks`)
**Upstream deps:** FEAT-011 (`check_conservation` must be green first — sibling dependency, not a call chain; see §7 below and P1-OVERVIEW.md §7)
**Downstream gates:** Feeds FEAT-016 (`run_all_validations` + golden test). Sibling to FEAT-012, FEAT-013, FEAT-015 — none of the four siblings calls another; they may be built in any order once FEAT-011 is green (P1-OVERVIEW.md §7).

This spec covers only what is specific to `check_class_master_locks`. Shared P1 material — the `Violation` contract and `VIOLATION_*` kind table, the derive-don't-hard-code-630 SQL pattern, the cell-grain-vs-teacher-slot-grain distinction, the pure-function contract, the phase exit criterion, and the CLAUDE.md §7 invariant map — is defined once in `docs/specs/P1-OVERVIEW.md` and cited by section below, not restated.

---

## 1. Goal

Req 3 (MY_REQUIREMENTS.md §C.3) states it plainly: "Some teachers are class masters of some class, so it is a constraint for them that the first period of that class must be allotted to that teacher, and the class master will teach his allocated subject for that class. **Class-master lock:** the reserved first period applies to all 5 days (Monday–Friday), period 1." SPEC.md §1 fact 5b calls this a **hard constraint** and names this exact function as its enforcement mechanism: "Hard constraint: period 1 on all 5 days (Mon–Fri) for that class is reserved for the master, teaching the master's designated subject. Stored in `class_masters`; enforced by `check_class_master_locks`; protected during chain-moves." CLAUDE.md §7 restates it among the seven non-negotiable domain invariants: "A class master holds period 1 on all 5 days of their class."

**Why this is "hard" rather than advisory.** Every other P1 check (conservation, vacancy, period-count) reports a *shortfall* — a hole, a missing count, a mismatch that the builder can fill in many different valid ways. The class-master lock is different: for the five (class-section, day, period-1) cells that have a `class_masters` row, there is exactly **one** correct occupant (that specific teacher, teaching that specific subject) — not "any teacher," not "whichever teacher balances the totals." SPEC.md §5a makes the same point operationally: "When a teacher is set as master of a class-section... the builder auto-reserves and pins period 1 on all 5 days... These pinned cells are visually marked as locked and are protected during moves (a chain-move may not displace a class-master P1 lock unless the user explicitly unlocks it)." `check_class_master_locks` is what makes that pin *provable* rather than merely a UI convention — the same relationship P1-OVERVIEW.md §1 describes for the phase as a whole: "P1 is what makes [single-source-of-truth] true in practice."

**Why FEAT-014 depends on FEAT-011, as a sibling not a chain (P1-OVERVIEW.md §7).** `check_class_master_locks` never calls `check_conservation` in code. It depends on FEAT-011 being green for the same reason FEAT-012/013/015 do: it reasons about the same `(class_section_id, day, period)` cell space that `check_conservation` is the first function to establish and prove correct (P1-OVERVIEW.md §4). Building the P1-specific lock logic against an unproven conservation model risks re-encoding the same accounting bug a sixth time. FEAT-011.md §7 (Out-of-Scope) states the explicit hand-off this spec picks up: *"`check_conservation` treats a class-master's cell exactly like any other cell — it confirms the cell has exactly one row, never who that row belongs to or whether it's the right subject."* FEAT-013.md §7 restates the same boundary from its own side: *"A class master's P1 row is just an ordinary row to all three functions here... none of the three verifies that it is specifically the master teaching P1."* This spec is where that verification finally happens.

**Builder-workflow tie-in.** SPEC.md §5a and §5d (`set_class_master(db, teacher_id, class_section_id, subject_id)`) describe the mutation side: setting a class master creates the `class_masters` row and the builder pins P1. `check_class_master_locks` is the read-only proof that the pin *persists* — every time the timetable changes (a chain-move, a subject reassignment, a teacher departure), this function is what the live validation panel (P5, FEAT-052) re-runs to confirm the lock still holds, exactly as P1-OVERVIEW.md §1 frames it: "every other feature... either reads validation output to decide what to show, or must leave the timetable in a state where P1's checks stay green."

This spec is the concrete enforcement of CLAUDE.md §7's third domain invariant: "A class master holds period 1 on all 5 days of their class" — and, per CLAUDE.md law 4.7, it reports every violation of that invariant as a `Violation` value, never an exception.

---

## 2. Functional Requirements

```python
def check_class_master_locks(db: sqlite3.Connection) -> list[Violation]:
    """For every class_masters row, period 1 on all 5 days of that class-section
    must be that teacher teaching that subject. Missing, wrong-teacher, or
    wrong-subject P1 = violation. See FEAT-014.md."""
```

Pure, read-only, no Flet imports, no writes/commits — per P1-OVERVIEW.md §5 and CLAUDE.md law 4.2/4.3. Groups by a **narrow slice of the cell grain**: `(class_section_id, day, period=1)` for each of the 5 weekdays — per P1-OVERVIEW.md §4, this is the same cell grain `check_conservation`/`check_split_regular`/`check_vacancies` use, restricted to exactly one period (1) and exactly the class-sections that have a `class_masters` row (not all 18).

### 2.1 The `class_masters` → `class_sections` link — a direct FK, no value-join needed

**This section previously documented a genuine schema contradiction and a workaround: `class_masters` originally identified a class-section via two TEXT fields (`class`, `section`) matched by value against `class_sections.grade`/`class_sections.section`, and `class_masters.section` was `NOT NULL` while `class_sections.section` is nullable for single-section grades (1, 3) — meaning no legal value could reproduce a `NULL` match. That schema has since been changed** (P0_data_foundation.md §2.1, §3.5, updated): `class_masters` now stores `class_section_id INTEGER NOT NULL REFERENCES class_sections(id) ON DELETE RESTRICT` directly, with `UNIQUE(class_section_id)` in place of the old `UNIQUE(class, section)`.

```sql
CREATE TABLE class_masters (
    id                INTEGER PRIMARY KEY,
    teacher_id        INTEGER NOT NULL REFERENCES teachers(id) ON DELETE RESTRICT,
    class_section_id  INTEGER NOT NULL REFERENCES class_sections(id) ON DELETE RESTRICT,
    subject_id        INTEGER NOT NULL REFERENCES subjects(id) ON DELETE RESTRICT,
    UNIQUE (class_section_id)
);
```

This removes the entire class of problems the earlier design of this spec had to work around:

- **No value-join.** `check_class_master_locks` reads `class_masters.class_section_id` directly and joins to `assignments.class_section_id` by key — the same canonical-ID pattern every other P1 check already uses (CLAUDE.md law 4.4).
- **No NULL/NOT-NULL mismatch.** Grade 1 and grade 3 (single-section, `class_sections.section IS NULL`) are referenced by `class_section_id` exactly like any other section — there is no `section` text field on `class_masters` at all to reconcile.
- **No unreachable-reference case.** Because `class_section_id` is `NOT NULL REFERENCES class_sections(id) ON DELETE RESTRICT`, a `class_masters` row can no longer name a class-section that doesn't exist — the FK makes it structurally impossible, the same guarantee `assignments.class_section_id` already had. The "orphaned `class_masters` row, skip silently" scenario the earlier version of this spec worked through (§5) is now unreachable through normal schema use, not merely handled defensively.

The remainder of this spec is written against this corrected schema.

### 2.2 Algorithm

```python
def check_class_master_locks(db: sqlite3.Connection) -> list[Violation]:
    cur = db.cursor()

    masters = cur.execute(
        "SELECT cm.teacher_id, cm.class_section_id, cm.subject_id, "
        "       t.short_name, s.short_form, cs.name "
        "FROM class_masters cm "
        "JOIN teachers t ON t.id = cm.teacher_id "
        "JOIN subjects s ON s.id = cm.subject_id "
        "JOIN class_sections cs ON cs.id = cm.class_section_id"
    ).fetchall()
    if not masters:
        return []  # fresh DB / no masters assigned yet — see §5

    violations: list[Violation] = []

    for master_teacher_id, cs_id, master_subject_id, \
            master_name, master_subject_name, cs_name in masters:

        for day in DAYS:  # P1-OVERVIEW.md/FEAT-011.md's DAYS = range(1, 6)
            rows = cur.execute(
                "SELECT id, teacher_id, subject_id FROM assignments "
                "WHERE class_section_id = ? AND day = ? AND period = 1",
                (cs_id, day),
            ).fetchall()

            if len(rows) == 0:
                violations.append(Violation(
                    kind=VIOLATION_MASTER_LOCK_MISSING,
                    day=day, period=1,
                    detail=f"{cs_name} day {day} period 1: class-master lock "
                           f"missing — {master_name} should be teaching "
                           f"{master_subject_name} (P1 is reserved for the "
                           f"class master)",
                    refs=[cs_id],
                ))
                continue

            if len(rows) == 1:
                row_id, actual_teacher_id, actual_subject_id = rows[0]
                if (actual_teacher_id == master_teacher_id
                        and actual_subject_id == master_subject_id):
                    continue  # clean — the lock holds

                if actual_teacher_id == SENTINEL_TEACHER_ID:
                    detail = (
                        f"{cs_name} day {day} period 1: class-master lock "
                        f"broken — master {master_name} is no longer assigned "
                        f"(P1 orphaned to Unassigned); needs a new master or "
                        f"reassignment"
                    )
                elif actual_teacher_id == master_teacher_id:
                    detail = (
                        f"{cs_name} day {day} period 1: class-master lock "
                        f"violated — {master_name} is teaching the wrong "
                        f"subject at P1 (expected {master_subject_name})"
                    )
                else:
                    detail = (
                        f"{cs_name} day {day} period 1: class-master lock "
                        f"violated — expected {master_name}/{master_subject_name}, "
                        f"found a different teacher"
                    )
                violations.append(Violation(
                    kind=VIOLATION_MASTER_LOCK_WRONG_TEACHER,
                    day=day, period=1,
                    detail=detail,
                    refs=[row_id],
                ))
                continue

            # len(rows) >= 2 — the locked cell is double-booked
            ids = sorted(r[0] for r in rows)
            master_row_present = any(
                r[1] == master_teacher_id and r[2] == master_subject_id
                for r in rows
            )
            presence_note = (
                "the master's correct row is present but not exclusive"
                if master_row_present else
                "the master's correct row is absent entirely"
            )
            violations.append(Violation(
                kind=VIOLATION_MASTER_LOCK_WRONG_TEACHER,
                day=day, period=1,
                detail=f"{cs_name} day {day} period 1: class-master lock "
                       f"violated — the reserved cell is double-booked "
                       f"({len(rows)} rows); {presence_note}",
                refs=ids,
            ))

    return violations
```

This is illustrative of the algorithm's shape (per FEAT-011.md/FEAT-013.md's own convention of presenting a reference shape, not gospel); a real implementation is free to batch the per-day queries into one `GROUP BY` pass as long as the resulting `Violation` set is identical.

### 2.3 No new `VIOLATION_*` kinds

Unlike FEAT-011 (`VIOLATION_COMPOSITION_MISMATCH`) and FEAT-013 (`VIOLATION_OPEN_SLOT`), **this spec introduces zero new violation kinds.** Both kinds this function needs — `VIOLATION_MASTER_LOCK_MISSING` and `VIOLATION_MASTER_LOCK_WRONG_TEACHER` — are already declared in P0's `models.py` constants (P0_data_foundation.md §2.3) and already listed in P1-OVERVIEW.md §2's kind table. This is the first P1 check whose full `kind` vocabulary was anticipated correctly from the start.

### 2.4 Design question — does a missing P1 double-report with FEAT-011's hole?

**Resolved: yes, deliberately, mirroring FEAT-012's precedent.** FEATURES_BACKLOG.md's FEAT-014 scope line lists "Missing / wrong-teacher P1 → violation" as its functional goal — "Missing" is named as its own case, not folded into "the cell has a hole, that's `check_conservation`'s problem." When a class-master's P1 cell has zero rows, **two** violations fire on the same underlying fact: `check_conservation` reports a generic `VIOLATION_UNASSIGNED_CELL` (it has no notion of `class_masters` at all — FEAT-011.md §7: "it confirms the cell has exactly one row, never who that row belongs to"), and `check_class_master_locks` reports `VIOLATION_MASTER_LOCK_MISSING` for the same cell. This is exactly the "deliberately different lenses... both can fire on the same underlying data problem" pattern P1-OVERVIEW.md §2 establishes, and the same shape FEAT-012's split-regular gap-detection uses relative to FEAT-011 (a gap in a partition is *always* also a hole). The reason both are worth keeping, rather than collapsing to one: the generic hole tells the grid "this cell is empty" (useful to every cell in the grid, locked or not); the master-lock-specific violation carries the "**this is a locked period** — you must set up the master, not just fill any subject" framing that SPEC.md §5a's builder needs for its class-master toggle UI ("these pinned cells are visually marked as locked"). A P5 grid renderer distinguishing an ordinary hole from a broken master lock (different icon, different quick-fix action — "assign the master" vs. "assign anyone") needs the second, more specific signal; deriving it from the generic hole would require the UI to re-join `class_masters` itself, which is exactly the kind of re-derivation P1-OVERVIEW.md §1 says "nothing in P2–P7 may reimplement."

### 2.5 Design question — wrong teacher vs. wrong subject: one kind or two?

**Resolved: reuse `VIOLATION_MASTER_LOCK_WRONG_TEACHER` for both cases**, distinguished only by `detail` text (§2.2's three-way `if`/`elif`/`else` on `actual_teacher_id`). Reasoning:

- P1-OVERVIEW.md §2's kind table is explicitly the interface other code (P5's highlighting, P4's chain-move lock-protection check) switches on. Both "someone else is teaching P1" and "the master is there but teaching the wrong subject" are, from that interface's point of view, the same actionable fact: **"the wrong assignment occupies the master's locked cell — fix it."** A P5 cell-click handler reacting to this kind does the same thing either way (open the cell, offer to reset it to the master's correct teacher+subject); it does not need a structurally different code path for "identity is wrong" versus "identity is right but content is wrong."
- Req 3's own wording — "the class master will teach his allocated subject for that class" — makes clear the subject is as much a part of the lock's correctness as the teacher identity is; this spec treats "teacher matches AND subject matches" as the single condition for "the lock holds," so any failure of that joint condition is one kind of failure (`WRONG_TEACHER`), with the specific reason carried in `detail`, not in a second `kind` string.
- Introducing a third kind (e.g. `VIOLATION_MASTER_LOCK_WRONG_SUBJECT`) would mean P1-OVERVIEW.md §2's table — already the authoritative switch-on interface — gains a kind that only ever fires in a narrower slice of the same scenario `WRONG_TEACHER` already covers, for zero gain in what downstream code can do differently with it. This mirors FEAT-011.md §2.3.1's own justification for keeping composition violations aggregate rather than per-section: additional granularity is only worth a new kind when it changes what a caller can *do*, not merely what it can *say*.

### 2.6 Design question — a double-booked locked cell: does this function also fire?

**Resolved: yes, unconditionally, whether or not the master's correct row is among the multiple rows present.** Working through both sub-cases:

- **None of the 2+ rows match the master's (teacher_id, subject_id):** clearly a lock violation — nobody is correctly discharging the lock, and `check_conservation`'s generic `VIOLATION_DOUBLE_BOOKED_CELL` alone would not tell the builder "this was supposed to be the master's exclusive slot."
- **One of the 2+ rows IS the master's correct row, but there is also a second (erroneous) row at the same cell:** the literal constraint text is "period 1 on all 5 days... is **reserved** for the master" (Req 3) and CLAUDE.md §7's "a class master **holds** period 1." "Reserved" and "holds" both connote *exclusive* occupancy, not merely *some* occupancy that happens to include the right person. A cell where the master is correctly present but a second, erroneous assignment is *also* squatting there is not a clean lock — it is a lock that has been compromised by a double-booking, even though half of that double-booking happens to be correct. This spec resolves that the lock invariant is violated in this sub-case too, and reports it, with `detail` explicitly noting "the master's correct row is present but not exclusive" (§2.2) so the builder UI can distinguish "wrong occupant" from "right occupant, plus an intruder" without needing a third kind.

This does mean `check_class_master_locks` and `check_conservation` both fire on a double-booked locked cell (the generic `VIOLATION_DOUBLE_BOOKED_CELL` plus this function's `VIOLATION_MASTER_LOCK_WRONG_TEACHER`) — the same deliberate, non-redundant dual-reporting pattern as §2.4's missing-cell case, not over-reporting: each names a different fact ("this cell has too many rows" vs. "this locked cell's exclusivity is broken").

### 2.7 `refs` convention

- `VIOLATION_MASTER_LOCK_MISSING`: `refs = [class_section_id]`. There is no row to reference — the cell is empty by definition — mirroring `VIOLATION_UNASSIGNED_CELL`'s convention (FEAT-011.md §2.5) and `VIOLATION_VACANCY`'s (FEAT-013.md §B.5). `class_masters.id` is deliberately **not** included: per FEAT-013.md §B.3's argument for keeping `refs` homogeneous per kind, adding a second, differently-sourced id to some `refs` lists and not others would break the "one clean meaning per kind" convention every prior P1 spec has kept. Callers that need the `class_masters` row can re-derive it trivially from `class_section_id` (at most one master per class-section, by the `UNIQUE(class_section_id)` constraint).
- `VIOLATION_MASTER_LOCK_WRONG_TEACHER` (single-row case — wrong teacher, wrong subject, or departed-master orphan): `refs = [assignment_id]` — the one concrete offending row, mirroring FEAT-011.md's `VIOLATION_DOUBLE_BOOKED_CELL` and FEAT-013.md's `VIOLATION_OPEN_SLOT` convention of pointing at the row that is actually wrong.
- `VIOLATION_MASTER_LOCK_WRONG_TEACHER` (double-booked case, §2.6): `refs = sorted(assignment_id, ...)` for **every** row at the cell (not just the erroneous one(s)) — mirroring `VIOLATION_DOUBLE_BOOKED_CELL`'s "every conflicting row's id... sorted ascending for determinism" (FEAT-011.md §2.5) exactly, since this is structurally the same finding (too many rows at one cell) with an extra lock-specific framing layered on top.
- `day` is always the specific day 1–5 (never `None` — the lock is evaluated once per weekday, even though it is "the same" logical lock all week, per FEATURES_BACKLOG's own framing "period 1 on all 5 days" as five separate cells to check). `period` is always `1`.

---

## 3. Edge Cases & Domain Rules

- **Fresh DB, `class_masters` empty (P0's stated post-seed state).** P0_data_foundation.md §2.2 is explicit: "`class_masters` table: Remains empty after seed... P5 UI treats 'no row found' as 'not assigned yet' and creates rows on demand." `check_class_master_locks` returns `[]` immediately (§2.2's early return) — **not an error, and not 630-relevant holes in disguise.** A class-section with no `class_masters` row simply has no lock to check at all; this is distinct from a class-section that *has* a master row but whose P1 cells are wrong. The function never invents a lock for a class-section just because it looks like it "should" have one (SPEC.md never requires every class-section to have a master) — only rows that actually exist in `class_masters` are checked, per P0_data_foundation.md §3.7: "`class_masters` may be empty or contain stubs; the builder fills them," and §5.3: "A class master with no P1 assignments: Flagged as a violation by `check_class_master_locks` in P1" (which presupposes a `class_masters` row exists to be checked — an absent row is not the same as a "no P1 assignments" master).
- **A departed class master (`teachers.active = 0`) whose `class_masters` row still points to them.** Resolved: **`check_class_master_locks` does not consult `active` at all**, for the same reason FEAT-013.md §C.3 gives for `check_period_counts`: this function's only question is whether the *actual* `assignments` rows at P1 match the `class_masters` row's stated `teacher_id`/`subject_id` — a fact entirely independent of whether that teacher is currently marked active. What actually happens when a class master leaves: `remove_teacher` (P4, FEAT-045) orphans all of their assignments, including their P1 rows, to `SENTINEL_TEACHER_ID` (CLAUDE.md §7: "a departing teacher's slots are orphaned to Unassigned, never deleted"). The `class_masters` row itself is untouched by `remove_teacher` (P4's orphaning acts on `assignments`, not on `class_masters` — SPEC.md §1 fact 11 only says the *lock* "is flagged as specifically needing a new master," not that the stale `class_masters` row is deleted). So the natural post-departure state is: `class_masters.teacher_id` still names the departed teacher, but the P1 cell's `assignments.teacher_id` is now `0` (sentinel). §2.2's algorithm handles this precisely via the `actual_teacher_id == SENTINEL_TEACHER_ID` branch, producing a **distinctly worded** `VIOLATION_MASTER_LOCK_WRONG_TEACHER` — "master {name} is no longer assigned... needs a new master or reassignment" — deliberately different phrasing from the generic "wrong teacher assigned by mistake" branch, even though both are the *same kind*. This directly satisfies CLAUDE.md §7 / SPEC.md §1 fact 11's "If the departed teacher was a class master, the P1 lock is flagged as specifically needing a new master" — the "specifically" is carried entirely in `detail` text, not in a new kind (consistent with §2.5's reasoning against kind-proliferation).
- **`group_type`/`block_id` at a class-master's P1 cell.** This function does not special-case `group_type` (`single`, `combined_AB`, `elective_block`) or `slot_type` (`regular`/`tukra`) at all — it only ever compares `teacher_id` and `subject_id` on whatever row(s) it finds, exactly mirroring `check_conservation`'s stance on the same columns (FEAT-011.md §3: "`check_conservation` needs zero special-case logic for `elective_block` or `combined_AB` group types... the cross-product enumeration... is the same grain every row already carries regardless of `group_type`"). If a builder mistake pairs the master's class-section into a `combined_AB` or `elective_block` slot at P1 (structurally unusual, since electives are grade 9/10-specific and class masters are typically assigned to any grade — nothing in the schema prevents the combination), the check does not care about the group mechanism; it only asks whether the row's `teacher_id`/`subject_id` equals the master's. A mismatch is reported the ordinary way.
- **A split-regular arrangement targeting P1.** Nothing in the schema forbids a split-regular partition (SPEC.md §1 fact 2b) from being written at period 1 of a class-section that also has a `class_masters` row — this would be a **builder-level conflict**, not something this check resolves structurally. What actually happens: each of the 5 days still has exactly one row (assuming the split-regular partition is itself valid — `check_split_regular`'s job, FEAT-012). For each day, `check_class_master_locks` asks only "does *this day's* single row match the master's teacher_id/subject_id?" If the split-regular arrangement happens to place the master correctly on some days and a different teacher/subject on others (e.g., because the split was set up for a different reason, ignorant of the lock), the days that don't match report `VIOLATION_MASTER_LOCK_WRONG_TEACHER` exactly as they would for any other wrong-teacher scenario — no special split-regular-aware logic is needed, because the day-grain already isolates each day into its own independent comparison (mirroring FEAT-011.md §3's identical resolution for why `check_conservation` needs no split-regular special-casing). Whether a split-regular arrangement should even be *permitted* at a class-master's locked P1 — i.e., whether `set_class_master`/the split-regular builder op should mutually exclude each other at that cell — is a P4/P5 builder-workflow decision (SPEC.md §5a's "protected during moves" language), out of this validation spec's scope (§7).
- **A `class_masters` row referencing a nonexistent class-section.** Structurally impossible now that `class_masters.class_section_id` is `NOT NULL REFERENCES class_sections(id) ON DELETE RESTRICT` (§2.1) — this function's join always succeeds for every row it reads, so there is no "orphaned master row" case left to handle defensively.

---

## 4. User Scenarios

### 4.1 Correct master, all 5 days — clean

`class_masters` has one row: teacher Bilal, class="6", section="A", subject Islamiat. `class_sections` has "6-A" (grade="6", section="A"). For each of days 1–5, `assignments` has exactly one row at (6-A, day, period 1) with `teacher_id=Bilal`, `subject_id=Islamiat`. `check_class_master_locks` returns `[]` for this master (all 5 days match).

### 4.2 Missing P1 on one day

Same setup as 4.1, except day 3's cell has zero rows (a hole). `check_class_master_locks` reports exactly **one** `VIOLATION_MASTER_LOCK_MISSING`, `day=3`, `period=1`, `refs=[6-A's class_section_id]`. `check_conservation` **also** reports one `VIOLATION_UNASSIGNED_CELL` for the same cell (§2.4) — both fire, non-redundantly.

### 4.3 Wrong teacher on P1 one day

Same setup as 4.1, except day 2's cell has one row: `teacher_id` = some other teacher (say Umair, not Bilal), `subject_id` = Islamiat (or anything). `check_class_master_locks` reports exactly **one** `VIOLATION_MASTER_LOCK_WRONG_TEACHER`, `day=2`, `refs=[that assignment_id]`, `detail` reading "expected Bilal/Islamiat, found a different teacher."

### 4.4 Correct teacher, wrong subject, one day

Same setup as 4.1, except day 4's cell has one row: `teacher_id=Bilal` (correct), `subject_id` = some other subject (say General Science, not Islamiat). `check_class_master_locks` reports exactly **one** `VIOLATION_MASTER_LOCK_WRONG_TEACHER` (§2.5 — same kind as 4.3), `day=4`, `refs=[that assignment_id]`, `detail` reading "Bilal is teaching the wrong subject at P1 (expected Islamiat)" — distinguishable from 4.3's detail text even though the `kind` is identical.

### 4.5 A departed master's orphaned P1

Bilal (class master of 6-A, teaching Islamiat at P1) leaves the school. `remove_teacher` orphans all his rows, including all 5 of his P1 rows for 6-A, to `SENTINEL_TEACHER_ID`. The `class_masters` row for 6-A is untouched (still names Bilal). `check_class_master_locks` reports **5** `VIOLATION_MASTER_LOCK_WRONG_TEACHER` entries, one per day, each `refs=[the orphaned assignment_id for that day]`, each `detail` reading "master Bilal is no longer assigned... needs a new master or reassignment" — the departure-specific phrasing from §2.2's sentinel branch, not the generic "wrong teacher assigned by mistake" phrasing.

### 4.6 Grade-1 (single-section) class-master scenario

`class_sections` has a row `name="1"`, `grade="1"`, `section=NULL`. A class-master row is created for grade 1: `class_masters.class_section_id` = that section's own id, teacher=Maryam, subject=Urdu — no text `(class, section)` matching is involved at all, so `class_sections.section` being `NULL` is irrelevant to this function (§2.1). For all 5 days, `assignments` has Maryam/Urdu at (that section's id, day, period 1) — `check_class_master_locks` returns `[]` for this master. This confirms grade 1/3's nullable `section` never needs special-case handling here, unlike the earlier text-join design.

---

## 5. Boundary Rules

- **`class_masters` empty (fresh DB):** `check_class_master_locks(db) == []`. Not an error — see §3.
- **A `class_masters` row referencing a nonexistent class-section, teacher, or subject:** structurally prevented — all three of `class_masters.class_section_id`, `.teacher_id`, `.subject_id` are `NOT NULL REFERENCES ... ON DELETE RESTRICT` (§2.1). `check_class_master_locks` trusts these constraints exactly as FEAT-011.md §5 trusts the equivalent `assignments` FKs, and does not re-verify them. This also means the earlier "orphaned `class_masters` row, skip silently" scenario this spec once had to specify (before the schema fix, §2.1) is now unreachable through normal schema use, not merely defensively handled.
- **`class_masters` rows outnumbering `class_sections` rows, or referencing the same class-section twice:** prevented by `UNIQUE(class_section_id)` — at most one `class_masters` row can name a given class-section, so at most one lock is ever checked per class-section.

---

## 6. Acceptance Criteria

Quantitative, exact-value assertions (CLAUDE.md §6 style):

- [ ] §4.1 (correct master, all 5 days): `check_class_master_locks(db) == []` for that master's cells.
- [ ] §4.2 (missing P1 one day): exactly one `VIOLATION_MASTER_LOCK_MISSING`, `day=3`, `period=1`, `refs=[class_section_id]`; **and** `check_conservation(db)` on the same DB independently reports one `VIOLATION_UNASSIGNED_CELL` for the identical cell (dual-reporting confirmed, §2.4).
- [ ] §4.3 (wrong teacher one day): exactly one `VIOLATION_MASTER_LOCK_WRONG_TEACHER`, `refs=[assignment_id]`, `detail` naming the mismatch.
- [ ] §4.4 (right teacher, wrong subject): exactly one `VIOLATION_MASTER_LOCK_WRONG_TEACHER` (same kind as 4.3, per §2.5), `detail` text distinguishably different from 4.3's (assert the two detail strings differ).
- [ ] §4.5 (departed master, orphaned P1): exactly 5 `VIOLATION_MASTER_LOCK_WRONG_TEACHER` entries (one per weekday), each `refs=[that day's orphaned assignment_id]`, each `detail` containing departure-specific language (assert it differs from the generic wrong-teacher `detail` in 4.3).
- [ ] §4.6 (grade-1 single-section master): `check_class_master_locks(db) == []` for a master assigned via `class_section_id` to a `section IS NULL` class-section — confirms the direct FK needs no NULL-handling logic at all (contrast with the pre-fix `''`-convention this spec no longer needs).
- [ ] Double-booked locked cell, master absent: 2 rows at a class-master's P1 cell, neither matching the master's `(teacher_id, subject_id)` → one `VIOLATION_MASTER_LOCK_WRONG_TEACHER`, `refs` = both row ids sorted, `detail` states "the master's correct row is absent entirely."
- [ ] Double-booked locked cell, master present but not exclusive: 2 rows at a class-master's P1 cell, one of them exactly matching the master's `(teacher_id, subject_id)`, the other an unrelated row → one `VIOLATION_MASTER_LOCK_WRONG_TEACHER`, `refs` = both row ids sorted, `detail` states "the master's correct row is present but not exclusive"; **and** `check_conservation(db)` on the same DB independently reports one `VIOLATION_DOUBLE_BOOKED_CELL` for the identical cell (both fire, §2.6).
- [ ] Fresh DB / empty `class_masters`: `check_class_master_locks(db) == []`.
- [ ] Active-flag independence: a `class_masters` row naming a teacher with `teachers.active = 0` is evaluated identically to one naming an active teacher — the `active` flag has no bearing on whether `check_class_master_locks` flags anything (assert by constructing a case where the inactive master's actual P1 rows still correctly match their `(teacher_id, subject_id)` → clean, despite `active=0`).
- [ ] `group_type`/`slot_type` independence: a class-master's correctly-filled P1 row with `group_type='combined_AB'` or `slot_type='tukra'` (unusual but not schema-forbidden) is still recognized as clean if `teacher_id`/`subject_id` match — proving no unintended special-casing on those columns.
- [ ] `check_class_master_locks` never raises for any of the above inputs — always returns `list[Violation]`, per P1-OVERVIEW.md §2's contract.

Test naming per CLAUDE.md §5/§6 convention: `test_check_class_master_locks_correct_all_days_is_clean`, `test_check_class_master_locks_missing_p1_reports_violation`, `test_check_class_master_locks_missing_p1_also_reported_by_conservation`, `test_check_class_master_locks_wrong_teacher_reports_violation`, `test_check_class_master_locks_right_teacher_wrong_subject_reports_violation_distinct_detail`, `test_check_class_master_locks_departed_master_orphaned_all_five_days`, `test_check_class_master_locks_grade_one_single_section_via_fk`, `test_check_class_master_locks_double_booked_master_absent`, `test_check_class_master_locks_double_booked_master_present_not_exclusive`, `test_check_class_master_locks_fresh_db_empty_class_masters_returns_empty_list`, `test_check_class_master_locks_inactive_master_still_checked`, `test_check_class_master_locks_group_type_and_slot_type_irrelevant_when_correct`.

---

## 7. Out-of-Scope

- **Generic cell hole/double-booking detection.** That is `check_conservation`'s job (FEAT-011). `check_class_master_locks` only asks, for the narrow set of (class-section, day, period-1) cells that have a `class_masters` row, whether the occupant(s) match the master's stated teacher/subject — it does not independently re-derive "is this cell a hole" or "is this cell double-booked" as general facts (those come from `check_conservation` for every cell in the grid, including these).
- **Split-regular partition validity.** That is `check_split_regular`'s job (FEAT-012). Period 1 is not, by the domain's own definition, a natural split-regular candidate for a class-master's cell — the whole point of the lock is one fixed teacher/subject on all 5 days, the opposite of a day-partition. If a split-regular arrangement is nonetheless present at a locked P1 (a builder-level misconfiguration — §3), `check_class_master_locks` only ever asks "does each day's row match the master," never "does this partition cover 5 days cleanly" — that remains `check_split_regular`'s exclusive concern. Whether `set_class_master` and the split-regular builder op should mutually exclude one another at the same cell is a P4/P5 builder-workflow question, not resolved here.
- **Teacher clash / vacancy / period-count checks.** Those are `check_teacher_clashes`/`check_vacancies`/`check_period_counts`'s job (FEAT-013). A class-master's P1 row is an ordinary row to all three of those functions (FEAT-013.md §7's own words: "A class master's P1 row is just an ordinary row to all three functions here... none of the three verifies that it is specifically the master teaching P1") — `check_teacher_clashes` would still catch a master double-booked *elsewhere* in the grid, `check_vacancies` would still count their P1 row toward capacity, `check_period_counts` would still count it toward their total. This spec is the one place that verifies the *identity* of the P1 occupant; it does not duplicate any of those three functions' own logic.
- **Elective-block integrity.** That is `check_block_integrity`'s job (FEAT-015). This spec does not inspect `elective_blocks` or `block_id` at all.
- **The builder UI's pinning mechanism and `set_class_master` mutation.** SPEC.md §5a/§5d describe `set_class_master(db, teacher_id, class_section_id, subject_id)` (P4) and the builder's auto-pin-and-lock behavior (P5, FEAT-051). This spec is read-only validation; it does not create, update, or protect `class_masters` rows, and it does not implement the chain-move "cannot displace a locked P1 without explicit unlock" behavior (SPEC.md §5c) — it only supplies the `Violation` signal that behavior is built against.

---

## Open Questions

None remaining specific to this function. The schema contradiction this spec originally flagged (`class_masters.section TEXT NOT NULL` vs. nullable `class_sections.section`, and the resulting orphaned-reference/silent-skip behavior it required) has been resolved at the schema level: `class_masters` now stores `class_section_id` as a direct `NOT NULL` FK to `class_sections(id)` (§2.1), which eliminates the value-join, the NULL-reconciliation problem, and the unreachable-reference case simultaneously — no read-side workaround or new violation kind was needed after all.

---

## Cross-References to Authoritative Docs

- **P1-OVERVIEW.md §2:** the `Violation` contract and `VIOLATION_*` kind table — `VIOLATION_MASTER_LOCK_MISSING`/`VIOLATION_MASTER_LOCK_WRONG_TEACHER` are already listed there; this spec is the first to specify exactly when/how they fire (§2.3 — no new kinds needed, unlike FEAT-011/013).
- **P1-OVERVIEW.md §3:** derive-don't-hardcode rule — not directly exercised by this function (it derives no totals), but the `class_sections`-derived grid this function operates a narrow slice of is the same one FEAT-011 establishes.
- **P1-OVERVIEW.md §4:** canonical grain — this spec's cell-grain slice `(class_section_id, day, period=1)` is explicitly named there as this function's grouping.
- **P1-OVERVIEW.md §5:** the pure/no-Flet/no-commit contract and this function's phase-level signature.
- **P1-OVERVIEW.md §7:** dependency reasoning — FEAT-014 depends on FEAT-011 as a sibling, not a chain; sibling to FEAT-012/013/015.
- **P1-OVERVIEW.md §8:** domain-invariant recap — "a class master holds period 1 on all 5 days of their class-section" is this function's entire reason for existing.
- **FEAT-011.md §3, §5, §7:** the explicit hand-off of class-master lock enforcement to this spec; the FK-bypassing-row defensive precedent this spec's §5 contrasts itself against (and finds *more*, not less, reachable).
- **FEAT-013.md §C.3, §7:** the active-flag-independence precedent this spec's §3 reuses directly; the explicit hand-off of class-master identity verification to this spec.
- **CLAUDE.md law 4.5:** never hard-code structural numbers — not directly exercised (this function has no expected-total to derive), but DAYS/PERIODS constants are reused from FEAT-011.md §2.1, not redefined.
- **CLAUDE.md law 4.6:** assignment grain (teacher × day × period) — this function's per-day evaluation of the "same" logical week-long lock is a direct instance of "day-splits... fall out naturally; never model a week as one row."
- **CLAUDE.md law 4.7:** errors are values — this function never raises for a timetable or data problem, including the orphaned-`class_masters`-row case (§5), which it deliberately treats as data, not a programming/IO error.
- **CLAUDE.md §7:** third domain invariant — "A class master holds period 1 on all 5 days of their class" — this function's entire reason for existing.
- **MY_REQUIREMENTS.md §C.3:** the literal class-master-lock requirement text ("the first period of that class must be allotted to that teacher... the class master will teach his allocated subject") this spec's §2.5 resolution is built on.
- **MY_REQUIREMENTS.md §E.11 / SPEC.md §1 fact 11:** "If the departed teacher was a class master, the P1 lock is flagged as specifically needing a new master" — the direct source for this spec's §3/§4.5 departed-master handling.
- **MY_REQUIREMENTS.md appendix (class-sections):** "1, 2-A, 2-B, 3" — the real single-section-grade structure this spec's §2.1/§4.6 confirm the direct FK handles without special-casing.
- **SPEC.md §1 fact 5b:** "Class master → period-1 lock... Hard constraint... Stored in class_masters; enforced by check_class_master_locks; protected during chain-moves" — the authoritative one-line description this spec's §1/§2 fully elaborate.
- **SPEC.md §2 (DDL):** `class_masters` table definition — the exact schema this spec's §2.1 join resolution is built against.
- **SPEC.md §3:** `check_class_master_locks`'s one-paragraph authoritative description.
- **SPEC.md §5a:** builder's class-master toggle and P1 auto-pin/lock behavior — the workflow this function's output enforces persistence of.
- **SPEC.md §5c:** chain-move's "may not displace a class-master P1 lock unless explicitly unlocked" — the P4 consumer of this function's `Violation` output (out of scope here, §7).
- **FEATURES_BACKLOG.md FEAT-014 entry:** the authoritative scope line and functional goals this spec elaborates in full.
- **`docs/specs/P0_data_foundation.md` §2.1 (DDL), §2.3 (constants), §3.5 (class-master P1 lock structure), §3.7, §5.3:** the schema, `VIOLATION_*` constants, and stated invariants this spec builds on directly — including the `class_section_id` FK fix (§2.1) that replaced the original `(class, section)` text-join design this spec was first written against.

---

**End of FEAT-014 Spec**
