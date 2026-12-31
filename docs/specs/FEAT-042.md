# FEAT-042 — Tukra (Extra-Period) Operations

**Phase:** P4 (Mutations)
**Feature:** FEAT-042 (`fill_tukra`, `rename_tukra`, `clear_tukra`, `list_open_tukry`)
**Upstream deps:** FEAT-040 (transactional preview core / `PendingSession`), FEAT-013 (`check_vacancies`, whose "empty tukra is slack, not a vacancy" resolution this spec builds directly on — see §2.1).
**Downstream gates:** FEAT-051 (P5 builder screen) and FEAT-055 (P5 UI) call these directly; balancing under-target teachers (MY_REQUIREMENTS §D.7) is the operational reason `list_open_tukry` exists.

Drafted and self-hardened without a separate multi-turn CLARIFY interview, matching FEAT-030/031/040/041's precedent.

---

## 1. Goal

FEATURES_BACKLOG.md's FEAT-042 entry: *"`fill_tukra` (subject_id OR custom label + auto-short), `rename_tukra`, `clear_tukra`, `list_open_tukry`; per-day fills supporting day-splits."* (Req 7, 8, 9, 10.) SPEC.md §5e gives each function's exact signature and behavior (quoted in §2 below) and states the domain reason tukry exist: capacities are fixed by grade (6th–10th = 7 periods all regular; 4th–5th = 6 + 1 extra; 1st–3rd = 5 + 2 extras — MY_REQUIREMENTS §D.6), and extra periods are not a whole-week assignment to one teacher but are reassigned day-by-day to balance teachers' weekly totals (§D.7), sometimes re-teaching a regular subject (§D.8) and sometimes taking a completely novel, freely-renameable label (§D.7, §D.10).

**The concrete gap this spec closes, left explicitly open by FEAT-013.md §4.7:** *"whether an unfilled tukra cell is even required to have a row at all is a builder-workflow nuance outside this spec."* FEAT-013 could afford to leave this open because `check_vacancies` only ever queries `slot_type='regular'` rows — it never needed to know how an *unfilled* tukra is represented. FEAT-042 cannot leave it open, since `fill_tukra`/`list_open_tukry` are exactly the functions that must know what "unfilled" means concretely. §2.1 resolves it.

---

## 2. Functional Requirements

### 2.1 Resolved: an unfilled tukra cell has **no row at all**

**Grounded in the schema's own CHECK constraint** (`timetable/db.py`): a `slot_type='tukra'` row must satisfy `(subject_id IS NOT NULL AND custom_subject IS NULL) OR (subject_id IS NULL AND custom_subject IS NOT NULL)` — exactly one of the two, never both, **and never neither**. There is no legal row shape for "a tukra slot that exists but has nothing assigned yet." Combined with `check_conservation` (FEAT-011) iterating every `(class_section_id, day, period)` for `period in PERIODS` (1–7) and reporting `VIOLATION_UNASSIGNED_CELL` for any cell with zero rows — **an unfilled tukra slot is simply absent from `assignments`**, and shows up as a conservation hole (part of the "628/630 assigned" headline, SPEC.md §7) without being a `check_vacancies`-flagged emergency. This is not a contradiction between the two checks; it's the intended division of labor already established across FEAT-011/013: conservation tracks "is every one of the 630 slots filled," vacancies tracks specifically "is regular capacity met" — an open tukra fails the first (mid-build, expected) without tripping the second (never urgent, per CLAUDE.md §7: "an empty tukra is slack, NOT a vacancy").

**Which periods are "tukra" is not fixed by period number.** Nothing in the schema pins e.g. "periods 6–7 are always tukra" — `class_sections.extras` is a *count*, and every grade's `capacity + extras` sums to exactly 7 (the school's fixed periods/day). Which specific period index ends up `slot_type='regular'` vs `'tukra'` for a given class-section/day is decided purely by which fill operation the builder uses at that cell (an ordinary compulsory-subject assignment vs. `fill_tukra`), not predetermined. Resolved rule for `list_open_tukry` (§2.4): **an empty `(class_section_id, day, period)` cell counts as an open *tukra* slot once that day already has `capacity` many `slot_type='regular'` rows** — i.e., the day's regular quota is already satisfied (reusing `check_vacancies`'s own `regular_count` computation, FEAT-013.md §B, directly — not a new, parallel definition of "capacity met"), so any further empty period that day can only legitimately be a tukra slot, never an unassigned regular one. An empty cell on a day where fewer than `capacity` regular rows exist yet is an ordinary, still-pending *regular* assignment gap — the builder's job (FEAT-051), not this spec's.

### 2.2 `fill_tukra(db, class_section_id, day, period, teacher_id, subject_id=None, label=None) -> None`

SPEC.md §5e, verbatim: *"assign a teacher to an open extra slot for one or more days"* (one call = one day, per the assignment grain law, CLAUDE.md 4.6 — "one or more days" is achieved by calling this once per day, exactly as FEAT-041.md §3.5 resolved for `reassign`, not by a multi-day parameter). *"Provide EITHER `subject_id` (re-teaching a regular subject... reuses its name + short form) OR `label` (novel custom text — auto-suggests an editable `custom_short`)."*

```python
def fill_tukra(
    db: sqlite3.Connection,
    class_section_id: int,
    day: int,
    period: int,
    teacher_id: int,
    subject_id: Optional[int] = None,
    label: Optional[str] = None,
) -> None:
    """SPEC.md §5e / FEAT-042.md §2.2. INSERTs a new tukra row at a
    currently-open cell (§2.1 -- no existing row to UPDATE). Commit verb
    (FEAT-040.md §2.2): mutates and commits; does not call
    run_all_validations itself (§2.6)."""
    if (subject_id is None) == (label is None):
        raise ValueError("fill_tukra requires exactly one of subject_id or label")
    existing = db.execute(
        "SELECT id FROM assignments WHERE class_section_id = ? AND day = ? AND period = ?",
        (class_section_id, day, period),
    ).fetchone()
    if existing is not None:
        raise ValueError(
            f"Cell (class_section_id={class_section_id}, day={day}, period={period}) "
            f"is already filled (assignment id={existing[0]}) -- use rename_tukra "
            f"or reassign, not fill_tukra, to change an already-filled slot"
        )
    custom_subject = label
    custom_short = _suggest_tukra_short(label) if label is not None else None
    db.execute(
        "INSERT INTO assignments "
        "(teacher_id, class_section_id, day, period, slot_type, subject_id, "
        " custom_subject, custom_short, group_type) "
        "VALUES (?, ?, ?, ?, 'tukra', ?, ?, ?, 'single')",
        (teacher_id, class_section_id, day, period, subject_id, custom_subject, custom_short),
    )
    db.commit()
```

**`group_type='single'` is hardcoded, not a parameter.** Tukry are never part of a `combined_AB` or `elective_block` pairing (both are structural, whole-week-consistent groupings established at builder time for *regular* slots; MY_REQUIREMENTS §D.7's entire premise — "not allotted as a whole-week assignment" — is specifically about single-teacher, single-day flexibility, incompatible with a multi-row group). No spec or requirement describes a grouped tukra; this spec does not invent one (YAGNI).

**Extending FEAT-040's contract, explicitly.** `PendingSession.stage()` (FEAT-040.md §2.1) only issues `UPDATE`s against an existing row (confirmed by its own `SELECT ... WHERE id = ?` existence check) — it has no `INSERT` path, because its motivating case (FEAT-044's chain-move) only ever relocates rows that already exist. `fill_tukra` operates on a cell with **no** existing row (§2.1) — an `INSERT`, not a `stage()` call. `fill_tukra` therefore uses the same underlying commit/rollback discipline directly (raw `db.execute` + `db.commit()`), the same "equivalent implementation of the same discipline" FEAT-041.md §3.1/§3.2 already established for `preview_reassign`/`reassign`, rather than forcing an INSERT-shaped operation through an UPDATE-shaped primitive.

### 2.3 `rename_tukra(db, assignment_id, label=None, short=None) -> None`

SPEC.md §5e, verbatim: *"change a custom tukra's label/short anytime. (For a re-teach tukra, switch its `subject_id` instead.)"*

```python
def rename_tukra(
    db: sqlite3.Connection, assignment_id: int, label: Optional[str] = None, short: Optional[str] = None
) -> None:
    """SPEC.md §5e / FEAT-042.md §2.3. Custom-label tukry only (§2.1's
    schema fact: custom_subject/custom_short are the fields that exist to
    be renamed). Commit verb; no validation call of its own."""
    row = db.execute(
        "SELECT slot_type, subject_id, custom_subject FROM assignments WHERE id = ?",
        (assignment_id,),
    ).fetchone()
    if row is None:
        raise ValueError(f"No assignment with id={assignment_id}")
    slot_type, subject_id, custom_subject = row
    if slot_type != "tukra" or custom_subject is None:
        raise ValueError(
            "rename_tukra only applies to a custom-label tukra row "
            "(slot_type='tukra' with custom_subject set); a regular slot has "
            "no custom label, and a re-teach tukra's label is switched via "
            "reassign(assignment_id, subject_id=...) instead, per SPEC.md §5e"
        )
    if label is None and short is None:
        return
    fields = {}
    if label is not None:
        fields["custom_subject"] = label
        fields["custom_short"] = short if short is not None else _suggest_tukra_short(label)
    elif short is not None:
        fields["custom_short"] = short
    set_clause = ", ".join(f"{name} = ?" for name in fields)
    db.execute(f"UPDATE assignments SET {set_clause} WHERE id = ?", (*fields.values(), assignment_id))
    db.commit()
```

Renaming `label` without an explicit `short` re-runs the auto-suggest (§2.5) against the new label, matching `fill_tukra`'s own behavior — "auto-suggest short form, editable" (backlog) applies identically whenever the label changes, not only on first fill. Passing `short` alone (no `label`) changes only the short form, leaving the label text untouched — the direct mechanism for "I like the auto-suggestion's label but want a different abbreviation."

### 2.4 `clear_tukra(db, assignment_id) -> None`

SPEC.md §5e, verbatim: *"empties the slot (or just some days) back to open slack."*

```python
def clear_tukra(db: sqlite3.Connection, assignment_id: int) -> None:
    """SPEC.md §5e / FEAT-042.md §2.4. DELETEs the row -- per §2.1, 'open'
    means no row, so 'back to open slack' is a real deletion, not an
    UPDATE to some empty-marker state. Commit verb."""
    row = db.execute("SELECT slot_type FROM assignments WHERE id = ?", (assignment_id,)).fetchone()
    if row is None:
        raise ValueError(f"No assignment with id={assignment_id}")
    if row[0] != "tukra":
        raise ValueError("clear_tukra only applies to a tukra row (slot_type='tukra')")
    db.execute("DELETE FROM assignments WHERE id = ?", (assignment_id,))
    db.commit()
```

**Resolved: `clear_tukra` deletes the row outright — this does not conflict with CLAUDE.md's "never delete" domain invariant.** That invariant (§7: *"A departing teacher's slots are orphaned to 'Unassigned', never deleted"*) is scoped specifically to `remove_teacher` (FEAT-045) preserving a *regular* slot's class/day/period/subject identity when its teacher leaves, so the work item ("someone needs to teach Islamiat to 7-A period 2 Tuesday") survives the departure. A tukra slot has no such identity to preserve — MY_REQUIREMENTS §D.7's entire premise is that it is *not* a fixed weekly commitment, and "open slack" is its normal, expected resting state (§2.1). Deleting it back to that state is not the same operation as orphaning a teacher's regular workload, and applying the "never delete" rule here would require inventing a placeholder row shape the schema's own CHECK constraint (§2.1) does not allow.

### 2.5 Short-form auto-suggest — `_suggest_tukra_short`

MY_REQUIREMENTS §D.10: *"Short form for tukry: auto-suggested, and I can edit it."* SPEC.md §5e: *"small dict of common labels → short forms ('Writing Skill'→'W.Skill', 'Maths Tables'→'Tables'); fallback to a generated abbreviation; always editable."*

```python
_TUKRA_SHORT_FORM_DICT: dict[str, str] = {
    "Writing Skill": "W.Skill",
    "Maths Tables": "Tables",
}


def _suggest_tukra_short(label: str) -> str:
    """FEAT-042.md §2.5. Known labels use the curated dict verbatim
    (SPEC.md §5e's own two examples); anything else falls back to the
    label itself, truncated to fit custom_short's schema limit (12 chars,
    timetable/db.py CHECK). Always overridable via rename_tukra's `short`
    parameter or fill_tukra callers computing their own -- this function
    is never the only way to set custom_short, only the default when no
    explicit short is given."""
    if label in _TUKRA_SHORT_FORM_DICT:
        return _TUKRA_SHORT_FORM_DICT[label]
    return label[:12]
```

**Resolved: `fill_tukra` does not accept an explicit `short=` override parameter of its own (unlike `rename_tukra`).** SPEC.md §5e's `fill_tukra` signature names only `subject_id`/`label` — the auto-suggested short is always computed on first fill; a caller (the UI, FEAT-051/055) that wants a different short form calls `rename_tukra(db, assignment_id, short=...)` immediately after, which is already a fully general, always-available correction path per §2.3 — no second, redundant "override short at fill time" parameter is needed (YAGNI), and this keeps `fill_tukra`'s signature identical to SPEC.md's own.

### 2.6 No bespoke `preview_*` wrapper for tukra operations — resolved

SPEC.md §5b names `preview_reassign` explicitly for subject changes (Req 4); §5c names `start_move`/pending-session functions explicitly for the move cascade (Req 5). **§5e names no `preview_fill_tukra`/`preview_rename_tukra`/`preview_clear_tukra` counterpart at all** — only the four bare functions this spec builds. This spec does not invent one. CLAUDE.md law 4.3's transactional-preview guarantee is still fully available for tukra operations without a bespoke wrapper: FEAT-040.md §3.1's generic pattern (`open_pending_session(db)` → `stage(...)` → `validate()` → `cancel()`) already lets any caller preview *any* hypothetical change, tukra included, before calling the real commit verb — a caller wanting a tukra preview builds it from that shared primitive directly, exactly as it would for any other hypothetical mutation, rather than each domain feature hand-rolling its own preview twin. This is a direct, intended consequence of FEAT-040 existing as a general primitive rather than bespoke per-feature plumbing (FEAT-040.md §1's whole reason for being) — not an exemption from law 4.3, a fulfillment of it through the shared mechanism.

---

## 3. Edge Cases

- **`fill_tukra` on an already-filled cell** (a row already exists there, `regular` or `tukra`) — raises `ValueError` (§2.2); the caller wants `reassign` (regular or re-teach tukra) or `rename_tukra` (custom-label tukra) instead.
- **`fill_tukra` with both `subject_id` and `label` given, or neither** — raises `ValueError` (§2.2's `(subject_id is None) == (label is None)` guard), mirroring the schema's own XOR CHECK constraint at the Python layer before the `INSERT` is even attempted.
- **`fill_tukra` re-teaching a regular subject** (`subject_id` given) — `custom_subject`/`custom_short` are left `NULL`; the display label comes from `subjects.short_form` at render time (FEAT-020's existing `_resolve_label`, unchanged) — `_suggest_tukra_short` is never invoked for this path (§2.2 only calls it when `label is not None`).
- **`rename_tukra` on a regular slot, or on a re-teach tukra** (`subject_id` set) — raises `ValueError` (§2.3); the error message names the correct function (`reassign`) to use instead, matching FEAT-041.md's own posture of documenting scope boundaries rather than silently reinterpreting the call.
- **`rename_tukra(db, assignment_id)` with both `label` and `short` omitted** — legal no-op (§2.3's early `return`), mirroring FEAT-041.md §3.3/FEAT-040.md §4's "empty change is a legal no-op" convention.
- **`clear_tukra` on a regular slot** — raises `ValueError` (§2.4); clearing a regular slot back to "open" is not a concept this schema supports (a regular slot must always have a `subject_id`, per the CHECK constraint) — that is what `remove_teacher`'s orphaning (FEAT-045) is for, a fundamentally different operation with a fundamentally different DB effect (UPDATE `teacher_id` to the sentinel, never DELETE).
- **`clear_tukra` deleting a row referenced elsewhere** — no other table references `assignments.id` as a foreign key (confirmed against the schema: `elective_blocks`/`class_masters` reference `teachers`/`class_sections`, never `assignments`), so a plain `DELETE` cannot orphan a dangling foreign key.
- **`list_open_tukry` on a class-section/day where regular capacity is not yet met** — per §2.1's resolved rule, those empty periods are *not* reported as open tukry (they're pending regular assignments, the builder's concern) — `list_open_tukry` only reports empty cells on days where `capacity` regular rows already exist.
- **A day with zero tukra capacity at all** (`class_sections.extras = 0`, grades 6–10) — `list_open_tukry` never reports anything for that class-section, on any day, since `capacity` already accounts for all 7 periods; no special-casing needed, the count-based rule in §2.1 already returns nothing once all 7 periods are `regular`.

---

## 4. `list_open_tukry(db) -> list[OpenTukra]`

```python
@dataclass
class OpenTukra:
    class_section_id: int
    class_section_name: str
    day: int
    period: int


def list_open_tukry(db: sqlite3.Connection) -> list[OpenTukra]:
    """SPEC.md §5e / FEAT-042.md §2.1's resolved rule: an empty
    (class_section_id, day, period) cell on a day where that section
    already has `capacity` slot_type='regular' rows. Pure read, no
    PendingSession involved -- same (db) -> list[...] contract as any
    check_* function (CLAUDE.md law 4.2)."""
    sections = db.execute("SELECT id, name, capacity FROM class_sections").fetchall()
    regular_counts = dict(
        db.execute(
            "SELECT class_section_id || ':' || day, COUNT(*) FROM assignments "
            "WHERE slot_type = 'regular' GROUP BY class_section_id, day"
        ).fetchall()
    )
    filled_cells = {
        (cs_id, day, period)
        for cs_id, day, period in db.execute(
            "SELECT class_section_id, day, period FROM assignments"
        ).fetchall()
    }
    open_tukry: list[OpenTukra] = []
    for cs_id, cs_name, capacity in sections:
        for day in DAYS:
            if regular_counts.get(f"{cs_id}:{day}", 0) < capacity:
                continue
            for period in PERIODS:
                if (cs_id, day, period) not in filled_cells:
                    open_tukry.append(OpenTukra(cs_id, cs_name, day, period))
    return open_tukry
```

Ordering: class-section (id ascending, matching every prior spec's convention — FEAT-020.md §2.4), then day, then period — deterministic, no special "balancing priority" sort (that judgment belongs to the UI/human doing the balancing, per SPEC.md §5e's own framing: *"for balancing under-target teachers"* is the human's use of the list, not a ranking this function computes).

---

## 5. Acceptance Criteria

**`fill_tukra`:**
- [ ] Re-teach fill (`subject_id` given): inserts a row with `subject_id` set, `custom_subject`/`custom_short` `NULL`, `slot_type='tukra'`, `group_type='single'`.
- [ ] Custom-label fill (`label` given): inserts a row with `custom_subject=label`, `custom_short` auto-suggested (dict hit for `"Writing Skill"`/`"Maths Tables"`, fallback truncation otherwise), `subject_id` `NULL`.
- [ ] Both or neither of `subject_id`/`label` raises `ValueError`, no row inserted.
- [ ] Filling an already-occupied cell raises `ValueError`, no row inserted, existing row unchanged.
- [ ] Filling different days of the same `(class_section_id, period)` with different labels/subjects produces the exact day-split rendering FEAT-010's `compress_days` already handles (`"Urdu/Irfan(1,2), PT/Irfan(3,4,5)"`, MY_REQUIREMENTS §D.9's own example) — proves the "day-split via repeated single-day calls" claim (§2.2) concretely, not just asserted.

**`rename_tukra`:**
- [ ] Renaming a custom-label tukra's `label` updates `custom_subject` and re-suggests `custom_short` when `short` is omitted.
- [ ] Passing an explicit `short` overrides the auto-suggestion.
- [ ] Passing `short` alone (no `label`) changes only `custom_short`.
- [ ] Called on a regular slot or a re-teach tukra: raises `ValueError`, no mutation.
- [ ] Both `label`/`short` omitted: legal no-op, no mutation, no error.

**`clear_tukra`:**
- [ ] Deletes the row; a subsequent `list_open_tukry` call reports that cell as open (once its day already met regular capacity).
- [ ] Called on a regular slot: raises `ValueError`, no deletion.
- [ ] Called on a nonexistent `assignment_id`: raises `ValueError`.

**`list_open_tukry`:**
- [ ] A class-section/day with `capacity` regular rows already filled and one empty tukra period reports exactly that one `OpenTukra`.
- [ ] A class-section/day with fewer than `capacity` regular rows filled reports **zero** open tukry for that day, even if periods are empty (§2.1's "pending regular, not tukra" resolution) — the single most important negative-case test in this spec.
- [ ] A grade-6–10 class-section (`extras=0`) never appears in the result, on any day.
- [ ] A fully-filled timetable (golden fixture) returns an empty list.

**Conservation interaction (§2.1's central claim):**
- [ ] An unfilled tukra cell (no row) is reported as `VIOLATION_UNASSIGNED_CELL` by `check_conservation` and produces **no** `VIOLATION_VACANCY` from `check_vacancies` — the concrete, executable proof that "empty tukra is slack, not a vacancy" (CLAUDE.md §7) and "still incomplete" (conservation) are simultaneously true, resolving FEAT-013.md §4.7's flagged nuance for good.

Test naming per CLAUDE.md §5/§6 convention: `test_fill_tukra_reteach_inserts_correct_row`, `test_fill_tukra_custom_label_auto_suggests_short_from_dict`, `test_fill_tukra_custom_label_fallback_truncates_to_twelve_chars`, `test_fill_tukra_both_subject_and_label_raises`, `test_fill_tukra_neither_subject_nor_label_raises`, `test_fill_tukra_occupied_cell_raises_no_mutation`, `test_fill_tukra_day_split_renders_via_compress_days`, `test_rename_tukra_label_change_resuggests_short`, `test_rename_tukra_explicit_short_overrides_suggestion`, `test_rename_tukra_short_only_leaves_label_unchanged`, `test_rename_tukra_on_regular_slot_raises`, `test_rename_tukra_on_reteach_tukra_raises`, `test_rename_tukra_empty_args_is_noop`, `test_clear_tukra_deletes_row`, `test_clear_tukra_on_regular_slot_raises`, `test_clear_tukra_nonexistent_id_raises`, `test_list_open_tukry_reports_open_cell_when_capacity_met`, `test_list_open_tukry_omits_cell_when_capacity_not_yet_met`, `test_list_open_tukry_excludes_zero_extras_sections`, `test_list_open_tukry_empty_on_full_golden_fixture`, `test_unfilled_tukra_is_conservation_hole_not_vacancy`.

---

## 6. Out-of-Scope

- **`preview_fill_tukra`/`preview_rename_tukra`/`preview_clear_tukra` as named functions** — §2.6; the generic FEAT-040 primitive already covers this need.
- **Re-teach subject changes on an existing tukra row** — that's `reassign(assignment_id, subject_id=...)` (FEAT-041), explicitly named as the correct path by both SPEC.md §5e and this spec's `rename_tukra` error message (§2.3).
- **Balancing algorithm / suggestion of *which* teacher should fill a given open tukra** — `list_open_tukry` only enumerates open cells; matching them to an under-target teacher (SPEC.md §5e: *"for balancing under-target teachers"*) is a human/UI decision, informed by `check_period_counts` (FEAT-013), not this spec's job.
- **The Flet UI** that calls these four functions (fill/rename/clear dialogs, the open-tukry list view) — FEAT-051/055, P5.
- **Grouped/multi-teacher tukra slots** — §2.2; no requirement or spec text describes one.

---

## 7. Open Questions

1. **Whether `_TUKRA_SHORT_FORM_DICT` should live in `timetable/exports.py`/`views.py` instead of `operations.py`**, since it's arguably a display concern. Resolved to keep it in `operations.py` (co-located with `fill_tukra`/`rename_tukra`, the only two call sites) for now — if a future export/view ever needs the same dict independently, extracting it to a shared location is a pure refactor, not a behavior change.
2. **Whether the fallback abbreviation algorithm (`label[:12]`) should be smarter** (initials, vowel-stripping) than a blunt truncation. Resolved against for now — MY_REQUIREMENTS §D.10 and SPEC.md §5e both say "always editable," meaning the fallback only needs to be a legal, non-crashing default, not a good one; a smarter algorithm is a pure quality-of-life improvement with no test-visible behavior change to this spec's contract, deferred unless a real fallback case is reported as unusably bad.

---

## Cross-References to Authoritative Docs

- **CLAUDE.md law 4.6:** assignment grain is (teacher × day × period) — the reason `fill_tukra` takes one `day` per call, and day-splits are built by repeated calls, mirroring FEAT-041.md §3.5's identical resolution.
- **CLAUDE.md law 4.7:** errors are values, not surprises — the reason every wrong-slot-type/wrong-argument case here raises `ValueError` (programmer/caller errors) rather than a `Violation`.
- **CLAUDE.md §7 domain invariants:** "Tukry are the extras (60 total); an empty tukra is slack, NOT a vacancy" (the direct subject of §2.1); "A departing teacher's slots are orphaned... never deleted" (the invariant §2.4 explicitly distinguishes `clear_tukra` from, by scope).
- **`docs/specs/FEAT-013.md` §4.7:** the exact open nuance this spec's §2.1 resolves; §B (`check_vacancies`'s `regular_count` logic), reused directly by `list_open_tukry`'s capacity-met rule.
- **`docs/specs/FEAT-040.md` §2.1, §3.1, §3.3:** `PendingSession`'s UPDATE-only scope (the reason `fill_tukra`/`clear_tukra` use raw `db` calls instead, §2.2/§2.4) and the generic preview pattern §2.6 relies on.
- **`docs/specs/FEAT-041.md` §3.1, §3.5:** the `ValueError`-for-programmer-error precedent and the "repeated single-day calls build a day-split" resolution style this spec mirrors.
- **`timetable/db.py`:** the `assignments` table's tukra CHECK constraint — the direct grounding fact for §2.1's "no row = unfilled" resolution.
- **`timetable/validation.py`:** `check_conservation` (FEAT-011) and `check_vacancies` (FEAT-013) — both reused unmodified; `check_vacancies`'s `regular_count` query pattern is mirrored, not duplicated with different logic, by `list_open_tukry`.
- **SPEC.md §5e:** the authoritative scope line and per-function description this spec elaborates.
- **MY_REQUIREMENTS.md §D (6–10):** the plain-language rationale for tukry existing at all, day-splits, re-teaching, and short-form auto-suggest.
- **FEATURES_BACKLOG.md FEAT-042 entry:** the authoritative scope line and dependency graph this spec sits inside.

---

## Amendment (P8, 2026-08-08) — `remove_assignment`, the general-case sibling

`clear_tukra` only ever accepted a `slot_type='tukra'` row, which was right for
this spec's scope and left a real gap: **a regular slot had no removal path at
all**, so a period entered wrongly was permanent. `operations.remove_assignment`
(specified in **FEAT-081 §2.5**, shipped with the Class Editor that reaches it)
deletes any single assignment row and refuses an `elective_block` leg, since
deleting one leg of a two-section block would silently desynchronise it (Req 1).

It is a `DELETE`, not a rewrite to the Unassigned sentinel, for the reason this
spec's §2.4 already establishes: **"open" means no row.** The sentinel means
something different — a *departing teacher's* orphaned slot (CLAUDE.md §7),
still owed to the 630 and still visible as outstanding work.

---

**End of FEAT-042 Spec**
