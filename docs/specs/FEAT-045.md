# FEAT-045 — Teacher Lifecycle

**Phase:** P4 (Mutations)
**Feature:** FEAT-045 (`add_teacher`, `remove_teacher`, `reactivate_teacher`, `preview_reassign_all`, `reassign_all`, `list_open_slots`)
**Upstream deps:** FEAT-040 (transactional preview core), FEAT-013 (`check_vacancies`'s orphan-detection query and `check_period_counts`'s "does not skip inactive teachers" rule, both reused/mirrored directly), FEAT-042 (`list_open_tukry`, reused verbatim as one input to `list_open_slots`).
**Downstream gates:** FEAT-053 (P5 assignment picker) and FEAT-055 (P5 teacher management panel) consume `list_open_slots`/`reassign_all`/`add_teacher`/`remove_teacher` directly.

Drafted and self-hardened without a separate multi-turn CLARIFY interview, matching FEAT-030/031/040/041/042/043/044's precedent.

---

## 1. Goal

FEATURES_BACKLOG.md's FEAT-045 entry: *"`add_teacher`, `remove_teacher` (asks keep-inactive vs delete; orphans slots), `reassign_all` (bulk handover), `list_open_slots(search=…)`, reactivation."* (Req 11, 13.) SPEC.md §5f gives each function's exact behavior (quoted per-section below). MY_REQUIREMENTS §E.11, the plain-language ask: *"A teacher can leave the school with or without a replacement, and another teacher can join... When a teacher is removed, all of their assignments should become open, to give to any other teacher... Departure record: ask me each time — some teachers may come back. Replacement handover: both options available — one-click bulk handover, and slot-by-slot reassignment."*

**The one genuinely hard sub-problem this spec resolves that isn't spelled out anywhere in SPEC.md/backlog: what actually happens to `class_masters`/`elective_blocks` rows that reference a teacher being fully deleted (not kept-inactive).** Both tables' teacher-referencing columns are `NOT NULL REFERENCES teachers(id) ON DELETE RESTRICT` (`timetable/db.py`) — a plain `DELETE FROM teachers` for a departing class master or elective-block participant would fail with `sqlite3.IntegrityError` unless those references are resolved first. §2.2 works through this concretely, since it's the one place this feature cannot simply mirror an existing `check_*`/prior-spec pattern verbatim.

---

## 2. Functional Requirements

### 2.1 `add_teacher(db, full_name, short_name, designation, target_periods) -> int`

SPEC.md §5f: *"adds a teacher with an empty schedule (replacement or pool addition). Open/orphaned slots and tukry can then be assigned to them."*

```python
def add_teacher(
    db: sqlite3.Connection, full_name: str, short_name: str, designation: Optional[str], target_periods: int
) -> int:
    """SPEC.md §5f / FEAT-045.md §2.1. Commit verb; no PendingSession
    involved (a brand-new teacher with zero assignments cannot itself
    create a clash, so there is nothing meaningful to preview -- FEAT-042
    §2.6's 'no bespoke preview wrapper' resolution applies identically
    here: SPEC.md names no preview_add_teacher, and none is needed).
    Returns the new teacher's id."""
    cur = db.execute(
        "INSERT INTO teachers (full_name, short_name, designation, target_periods, active, left_date) "
        "VALUES (?, ?, ?, ?, 1, NULL)",
        (full_name, short_name, designation, target_periods),
    )
    db.commit()
    return cur.lastrowid
```

No uniqueness check on `full_name`/`short_name` — the schema itself imposes none (unlike `subjects.canonical_name`/`class_sections.name`, both `UNIQUE`), so two teachers sharing a name is a legal, if unusual, real-world possibility this spec does not additionally restrict (CLAUDE.md: don't validate scenarios the schema doesn't require you to).

### 2.2 `remove_teacher(db, teacher_id, keep_record) -> RemovalResult`

SPEC.md §5f: *"orphans all their assignments (re-points to the 'Unassigned' sentinel, preserving class/day/period/subject), then either sets `active=0`+`left_date` (keep for possible return) or deletes the record — the UI asks each time which. If they were a class master, emit a specific 'needs new master for &lt;class&gt; P1' flag."*

```python
@dataclass
class RemovalResult:
    needs_new_master_for: list[int]  # class_section_ids that just lost their master


def remove_teacher(db: sqlite3.Connection, teacher_id: int, keep_record: bool) -> RemovalResult:
    """SPEC.md §5f / FEAT-045.md §2.2. Four steps, all inside one
    transaction (a single db.commit() at the end -- atomic by
    construction, no PendingSession needed since this mixes UPDATE with
    the DELETE class_masters needs, outside PendingSession.stage's
    UPDATE-only scope, FEAT-040.md §2.1/FEAT-042.md §2.2's identical
    precedent)."""
    if teacher_id == SENTINEL_TEACHER_ID:
        raise ValueError("Cannot remove the sentinel teacher")
    row = db.execute("SELECT id FROM teachers WHERE id = ?", (teacher_id,)).fetchone()
    if row is None:
        raise ValueError(f"No teacher with id={teacher_id}")

    # 1. Orphan every assignment row -- regular and tukra alike, preserving
    #    class_section_id/day/period/subject_id/custom_subject/custom_short
    #    (an UPDATE of teacher_id only touches that one column, CLAUDE.md
    #    law 4.6/domain invariant 6: "orphaned... never deleted").
    db.execute(
        "UPDATE assignments SET teacher_id = ? WHERE teacher_id = ?",
        (SENTINEL_TEACHER_ID, teacher_id),
    )

    # 2. Class-master designation: DELETE, not orphan (§2.2's own
    #    reasoning below) -- capture affected class_section_ids first.
    mastered_sections = [
        cs_id
        for (cs_id,) in db.execute(
            "SELECT class_section_id FROM class_masters WHERE teacher_id = ?", (teacher_id,)
        ).fetchall()
    ]
    db.execute("DELETE FROM class_masters WHERE teacher_id = ?", (teacher_id,))

    # 3. Elective-block participation: orphan to the sentinel, mirroring
    #    step 1 -- the block structure itself (day/period/rooms) survives.
    db.execute(
        "UPDATE elective_blocks SET computer_teacher_id = ? WHERE computer_teacher_id = ?",
        (SENTINEL_TEACHER_ID, teacher_id),
    )
    db.execute(
        "UPDATE elective_blocks SET bio_teacher_id = ? WHERE bio_teacher_id = ?",
        (SENTINEL_TEACHER_ID, teacher_id),
    )

    # 4. Finalize the teacher record itself.
    if keep_record:
        db.execute(
            "UPDATE teachers SET active = 0, left_date = ? WHERE id = ?",
            (date.today().isoformat(), teacher_id),
        )
    else:
        db.execute("DELETE FROM teachers WHERE id = ?", (teacher_id,))

    db.commit()
    return RemovalResult(needs_new_master_for=mastered_sections)
```

**Resolved: a departed teacher's `class_masters` row is deleted, never orphaned to the sentinel — the one deliberate exception to "orphan, don't delete" in this spec, reasoned through concretely.** Orphaning it (setting `class_masters.teacher_id = SENTINEL_TEACHER_ID` instead of deleting) was considered and rejected: the period-1 `assignments` rows for that class are *also* orphaned to the sentinel in step 1 (they were taught by the departing master, by the master-lock invariant), so `check_class_master_locks` — which checks "does period 1, all 5 days, show `class_masters.teacher_id` teaching `class_masters.subject_id`" — would see the sentinel matching the sentinel and report **zero violations**, silently hiding exactly the problem SPEC.md's "emit a specific flag" language exists to surface. Deleting the row instead removes that class from `check_class_master_locks`'s per-class-master loop entirely (no false "all clear"), while the *generic* signal that period 1 needs a teacher is still very much alive through the ordinary mechanism every other orphaned slot uses: `check_vacancies`'s `VIOLATION_OPEN_SLOT` (FEAT-013.md §4.6) fires on those same now-sentinel-owned period-1 rows exactly like any other orphan. **The one-time `needs_new_master_for` return value is therefore not redundant with ongoing validation — it is the only place the *specific* "this open slot needs a class master, not just any teacher" fact is communicated**, since neither `check_vacancies` (generic "open slot") nor `check_class_master_locks` (now silent for this class) says so on their own once the row is gone.

**Elective-block participation is orphaned, not deleted, by contrast** — `elective_blocks.computer_teacher_id`/`bio_teacher_id` are structural facts about the block itself (which room, which grade, which day/period), not a revocable designation the way `class_masters` is; repointing them to the sentinel preserves the block's shape (SPEC.md §5f/CLAUDE.md's "orphaned, never deleted" domain invariant, read as applying to *slots* generally) exactly as step 1 does for the block's own `assignments` rows, and does not carry `class_masters`'s specific "silently looks correct" risk (`check_block_integrity`'s concerns — room collision, teacher double-booking — are unaffected by which specific teacher id currently fills the slot).

**`left_date` is computed, not a parameter** — SPEC.md §5f's signature names only `(db, teacher_id, keep_record: bool)`; `date.today()` is used directly rather than adding a parameter SPEC.md doesn't list (YAGNI).

### 2.3 `reactivate_teacher(db, teacher_id) -> None`

SPEC.md §5f: *"a kept-inactive teacher can be set `active=1` again if they return, retaining their record."*

```python
def reactivate_teacher(db: sqlite3.Connection, teacher_id: int) -> None:
    """SPEC.md §5f / FEAT-045.md §2.3. Commit verb."""
    row = db.execute("SELECT active FROM teachers WHERE id = ?", (teacher_id,)).fetchone()
    if row is None:
        raise ValueError(f"No teacher with id={teacher_id}")
    if row[0] == 1:
        raise ValueError(f"Teacher id={teacher_id} is already active")
    db.execute("UPDATE teachers SET active = 1, left_date = NULL WHERE id = ?", (teacher_id,))
    db.commit()
```

`left_date` is cleared (`NULL`), not merely left at its prior value — a currently-active teacher having a stale "left" date would be a confusing, self-contradictory record.

### 2.4 `preview_reassign_all` / `reassign_all(db, from_teacher_id, to_teacher_id)`

SPEC.md §5f, verbatim — the one FEAT-045 operation whose own description explicitly names the preview step, unlike `add_teacher`/`remove_teacher`/`reactivate_teacher` above: *"bulk handover: moves every slot from one teacher to another in one action (straight replacement), then runs validation to surface any clash the receiver now has. Runs through transactional preview."*

```python
def preview_reassign_all(db: sqlite3.Connection, from_teacher_id: int, to_teacher_id: int) -> list[Violation]:
    """SPEC.md §5f / FEAT-045.md §2.4. Mirrors preview_reassign/reassign's
    exact two-function shape (FEAT-041.md §3.1/§3.2) -- the one operation
    in this spec that gets it, because SPEC.md's own text explicitly says
    'runs through transactional preview' for this one, unlike the others
    above."""
    if from_teacher_id == to_teacher_id:
        raise ValueError("from_teacher_id and to_teacher_id must differ")
    session = open_pending_session(db)
    _stage_bulk_handover(session, from_teacher_id, to_teacher_id)
    violations = session.validate()
    session.cancel()
    return violations


def reassign_all(db: sqlite3.Connection, from_teacher_id: int, to_teacher_id: int) -> None:
    """SPEC.md §5f / FEAT-045.md §2.4. Commit verb; no independent
    validate() call, mirroring reassign's own posture (FEAT-041.md §3.2)."""
    if from_teacher_id == to_teacher_id:
        raise ValueError("from_teacher_id and to_teacher_id must differ")
    session = open_pending_session(db)
    _stage_bulk_handover(session, from_teacher_id, to_teacher_id)
    session.commit()


def _stage_bulk_handover(session: PendingSession, from_teacher_id: int, to_teacher_id: int) -> None:
    rows = session.db.execute(
        "SELECT id FROM assignments WHERE teacher_id = ?", (from_teacher_id,)
    ).fetchall()
    for (assignment_id,) in rows:
        session.stage(assignment_id, teacher_id=to_teacher_id)
```

**A pure `UPDATE`-on-existing-rows operation, so — unlike `remove_teacher`/`fill_tukra`/`clear_tukra` — this one uses `PendingSession.stage()` directly**, exactly the shape it was built for (FEAT-040.md §2.1). `from_teacher_id` may legally be the sentinel (bulk-assigning every currently-open slot to one real teacher in one action — a real, useful case, not special-cased away, mirroring FEAT-041.md §4's identical "the sentinel's own orphaned row is reassignable, no special-casing needed" resolution). `from_teacher_id == to_teacher_id` is rejected outright as a caller error (CLAUDE.md law 4.7) rather than silently accepted as a no-op, since handing a teacher's entire load over to themselves has no coherent real-world meaning and is far more likely a UI bug than an intentional call.

### 2.5 `list_open_slots(db, search=None) -> list[OpenSlot]`

SPEC.md §5f: *"all slots pointing at 'Unassigned' (departed-teacher orphans + uncovered regular slots) plus open tukry, in one place. Optional `search` filters by class, section, subject, day name, or period (e.g. '9A Mon', 'Islamiat', 'period 3')."*

**Resolved: three distinct sources, unioned.** Read closely, SPEC.md's own parenthetical names two sub-cases of "pointing at Unassigned" (existing orphaned rows, and "uncovered regular slots") plus a third, separately-flagged category ("plus open tukry"):

1. **Orphaned existing rows** — `teacher_id = SENTINEL_TEACHER_ID`, any `slot_type` (a departed teacher could have held either a regular or a tukra row) — the identical query `check_vacancies`'s own `orphans` lookup already uses (FEAT-013.md, `timetable/validation.py`), reused verbatim, not re-derived. These already have a known subject/label (preserved from before departure).
2. **Uncovered regular slots** — a `(class_section_id, day, period)` cell with **no row at all**, on a day where that section's regular capacity (`class_sections.capacity`) is **not yet** met — the exact mirror image of FEAT-042.md §2.1's `list_open_tukry` rule ("an empty cell counts as tukra once capacity IS met"): an empty cell *before* capacity is met is, by the same logic, a still-pending *regular* assignment gap. These have no subject yet at all (nothing has been decided).
3. **Open tukry** — `list_open_tukry(db)` (FEAT-042, reused directly, not reimplemented) — empty cells where capacity *is* already met.

Categories 2 and 3 are mutually exclusive and, together, exhaust every empty cell in the timetable (FEAT-042.md §2.1's own partition, restated from the other side here) — every empty cell is either "regular, still pending" or "tukra, still pending," never both, never neither.

```python
OpenSlotSource = Literal["orphan", "regular_gap", "tukra_gap"]


@dataclass
class OpenSlot:
    class_section_id: int
    class_section_name: str
    day: int
    period: int
    subject_label: Optional[str]   # known for orphans (§case 1); None for genuine gaps (§cases 2, 3)
    assignment_id: Optional[int]   # set for orphans (reassign() applies); None for gaps (need a fresh INSERT/fill_tukra)
    source: OpenSlotSource         # which of the three categories this came from -- see resolution below


def list_open_slots(db: sqlite3.Connection, search: Optional[str] = None) -> list[OpenSlot]:
    """SPEC.md §5f / FEAT-045.md §2.5. Unions the three sources above,
    then applies search (§2.6) if given. Pure read, no PendingSession."""
    slots = _orphaned_slots(db) + _uncovered_regular_slots(db) + _open_tukra_slots(db)
    if search:
        slots = [s for s in slots if _slot_matches_search(s, search)]
    return sorted(slots, key=lambda s: (s.class_section_id, s.day, s.period))
```

`_orphaned_slots`/`_uncovered_regular_slots` are private helpers built the same way `check_vacancies`'s `orphans` query and FEAT-042.md §4's `list_open_tukry` are (straight SQL, no new query shape invented); `_open_tukra_slots` simply adapts `list_open_tukry`'s `OpenTukra` results into `OpenSlot`'s shape (`subject_label=None`, `assignment_id=None`), each tagged `source="tukra_gap"`.

**`source` is not decorative — it is the field FEAT-053's picker uses to decide which downstream function to call when the user picks a slot** (`reassign` for `"orphan"`, `place_assignment` for `"regular_gap"`, `fill_tukra` for `"tukra_gap"` — FEAT-053.md §2.2). An earlier draft of this spec omitted it, reasoning `list_open_slots` itself never needed to distinguish the three cases internally; that omission didn't surface until FEAT-053 tried to consume `OpenSlot` and had no way to route correctly without either re-deriving the same regular-capacity/tukra-capacity check a second time (a CLAUDE.md law 4.1 violation — a second, parallel classification of the same fact) or guessing from `assignment_id is None` alone (which cannot distinguish `"regular_gap"` from `"tukra_gap"`, both `None`). Added here, at the source, rather than worked around downstream.

### 2.6 Search matching — `_slot_matches_search`

The four example query shapes SPEC.md gives (*"9A Mon"*, *"Islamiat"*, *"period 3"*) are free text, not a structured query language — resolved as: split on whitespace, drop filler words (`"period"`, `"day"`), then require **every remaining token** to match the slot on at least one axis (class name, subject label, day name, or period number):

```python
_FILLER_WORDS = {"period", "day"}
_DAY_ABBREV_TO_NUM = {"mon": 1, "tue": 2, "wed": 3, "thu": 4, "fri": 5}


def _normalize(text: str) -> str:
    return text.lower().replace("-", "").replace(" ", "")


def _slot_matches_search(slot: OpenSlot, search: str) -> bool:
    tokens = [t for t in search.lower().split() if t not in _FILLER_WORDS]
    for token in tokens:
        if token.isdigit() and int(token) == slot.period:
            continue
        if token[:3] in _DAY_ABBREV_TO_NUM and _DAY_ABBREV_TO_NUM[token[:3]] == slot.day:
            continue
        if _normalize(token) in _normalize(slot.class_section_name):
            continue
        if slot.subject_label and token in slot.subject_label.lower():
            continue
        return False
    return True
```

**`_normalize` strips hyphens so `"9A"` (SPEC.md's own example) matches the real class-section name `"9-A"`** (`class_sections.name`, `data/seed_data.sql`'s actual naming convention, confirmed against every prior spec's own citation of e.g. `"10-A"`) — without this, the literal worked example SPEC.md gives would not match any real class-section name at all, a concrete bug this resolution avoids rather than leaving latent.

---

## 3. Edge Cases

- **`remove_teacher` on a teacher who is neither a class master nor an elective-block participant** — steps 2/3 are no-ops (`DELETE`/`UPDATE` affecting zero rows); `RemovalResult.needs_new_master_for == []`.
- **`remove_teacher` on a teacher who masters two class-sections** — both appear in `needs_new_master_for`; both `class_masters` rows deleted.
- **`remove_teacher(keep_record=False)` on a class master or elective-block participant** — without steps 2/3, this would raise `sqlite3.IntegrityError` on the final `DELETE FROM teachers` (FK `ON DELETE RESTRICT`); steps 2/3 exist specifically to make the full-delete path legal (§2.2).
- **`remove_teacher` on an inactive (`active=0`) teacher** (already departed, being fully purged later) — legal; orphaning is idempotent-safe (their rows may already point at the sentinel from an earlier removal, in which case step 1's `UPDATE` simply affects zero rows).
- **`remove_teacher` on the sentinel itself, or a nonexistent id** — raises `ValueError`, no mutation (§2.2).
- **`reactivate_teacher` on an already-active teacher** — raises `ValueError`, per §2.3's explicit guard (a caller-sequencing error, not silently accepted).
- **`reassign_all` where `from_teacher_id` has zero current assignments** — legal no-op loop; `preview_reassign_all` still returns the current, unrelated violation list (mirrors FEAT-041.md §4's "no-op reassign still returns pre-existing violations" resolution).
- **`reassign_all(from=SENTINEL, to=<real teacher>)`** — legal, bulk-assigns every currently-orphaned/open-regular row to one teacher in one call (§2.4).
- **`reassign_all` where `from_teacher_id == to_teacher_id`** — raises `ValueError` immediately, no session even opened (§2.4).
- **`list_open_slots()` on a fully-complete golden-fixture timetable** — returns `[]` (zero orphans, zero uncovered regular, zero open tukry — all three sources empty simultaneously).
- **`list_open_slots(search="9A Mon")`** — matches only class-section `"9-A"`'s Monday open slots, across all three source categories, via `_normalize`'s hyphen-stripping (§2.6).
- **`list_open_slots(search="Islamiat")`** — matches only orphaned slots whose preserved subject label is "Islamiat" (or contains it); genuine gaps (categories 2/3) have `subject_label=None` and never match a non-day/non-numeric/non-class token.
- **A search term matching nothing** — returns `[]`, no error.

---

## 4. Acceptance Criteria

**`add_teacher`:**
- [ ] Inserts a new, `active=1`, `left_date=NULL` teacher row with the given fields; returns its new id.
- [ ] The new teacher immediately appears in `check_period_counts`'s scan (count=0 vs. their target) if `target_periods > 0` — proves no special-casing hides them from ordinary validation.

**`remove_teacher`:**
- [ ] Orphans every one of the teacher's `assignments` rows (regular and tukra) to the sentinel; `class_section_id`/`day`/`period`/`subject_id`/`custom_subject`/`custom_short` all unchanged on each.
- [ ] Deletes any `class_masters` row for that teacher; `RemovalResult.needs_new_master_for` lists exactly the affected `class_section_id`s.
- [ ] Orphans (not deletes) any `elective_blocks` row's `computer_teacher_id`/`bio_teacher_id` referencing that teacher.
- [ ] `keep_record=True`: teacher row survives with `active=0`, `left_date` set to today.
- [ ] `keep_record=False`: teacher row is gone; the whole call succeeds even when the teacher was a class master and/or elective-block participant (proves steps 2/3 actually prevent the `IntegrityError` they exist to prevent — the single most important test in this spec).
- [ ] After removal, `check_class_master_locks` reports **zero** violations for the affected class(es) (the row is gone, not merely pointing at a phantom) while `check_vacancies` reports a `VIOLATION_OPEN_SLOT` for the now-sentinel-owned period-1 row — the concrete, executable proof of §2.2's central design claim.
- [ ] Removing the sentinel, or a nonexistent id, raises `ValueError`, no mutation.

**`reactivate_teacher`:**
- [ ] Sets `active=1`, `left_date=NULL` on a previously-inactive teacher.
- [ ] Raises on an already-active teacher or nonexistent id, no mutation.

**`preview_reassign_all` / `reassign_all`:**
- [ ] `preview_reassign_all` never commits (fresh `SELECT` shows all rows still under `from_teacher_id` after the call) — mirrors FEAT-041.md's identical "preview never mutates" proof.
- [ ] `reassign_all` moves every one of `from_teacher_id`'s rows to `to_teacher_id`, and only those rows.
- [ ] A clash introduced for the receiver (already busy at one of the handed-over slots) is visible in `preview_reassign_all`'s returned violations before any commit.
- [ ] `from_teacher_id == to_teacher_id` raises `ValueError` for both functions, no session opened.
- [ ] `from_teacher_id = SENTINEL_TEACHER_ID` is accepted and works (bulk-fills every open slot to one teacher).

**`list_open_slots`:**
- [ ] Returns exactly the union of orphaned rows, uncovered-regular gaps, and `list_open_tukry`'s own result, with no double-counting (proven via a fixture exercising all three sources simultaneously).
- [ ] An empty cell on a day where regular capacity is **not yet** met appears as a `subject_label=None`, `assignment_id=None`, `source="regular_gap"` entry; the identical cell shape on a day where capacity **is** met instead appears via the tukra-gap path (`source="tukra_gap"`) — never both, never neither (the direct cross-check against FEAT-042.md's own partition claim).
- [ ] Every orphaned-row entry has `source="orphan"` and a non-`None` `assignment_id`.
- [ ] `search="9A Mon"` matches via the hyphen-stripping normalization (§2.6) — the concrete proof SPEC.md's own literal example actually works against the real `"9-A"` naming convention.
- [ ] `search="Islamiat"` matches only orphan-sourced entries with that preserved label.
- [ ] `search="period 3"` matches by period number alone, filler word ignored.
- [ ] Fully-complete golden fixture: `list_open_slots()` returns `[]`.

Test naming per CLAUDE.md §5/§6 convention: `test_add_teacher_inserts_active_no_left_date`, `test_add_teacher_visible_to_check_period_counts`, `test_remove_teacher_orphans_all_rows_preserving_fields`, `test_remove_teacher_deletes_class_master_row_returns_affected_sections`, `test_remove_teacher_orphans_elective_block_columns`, `test_remove_teacher_keep_record_sets_inactive_with_left_date`, `test_remove_teacher_full_delete_succeeds_for_former_master`, `test_remove_teacher_full_delete_succeeds_for_elective_participant`, `test_remove_teacher_no_master_lock_violation_after_removal_but_open_slot_violation_present`, `test_remove_teacher_sentinel_or_nonexistent_raises`, `test_reactivate_teacher_sets_active_clears_left_date`, `test_reactivate_teacher_already_active_raises`, `test_preview_reassign_all_never_commits`, `test_reassign_all_moves_only_named_teachers_rows`, `test_preview_reassign_all_surfaces_receiver_clash`, `test_reassign_all_same_from_and_to_raises`, `test_reassign_all_from_sentinel_bulk_fills_open_slots`, `test_list_open_slots_unions_three_sources_no_double_count`, `test_list_open_slots_regular_gap_vs_tukra_gap_mutually_exclusive`, `test_list_open_slots_source_field_correct_per_category`, `test_list_open_slots_search_class_and_day_hyphen_normalization`, `test_list_open_slots_search_subject_label`, `test_list_open_slots_search_period_number_filler_word_ignored`, `test_list_open_slots_empty_on_full_golden_fixture`.

---

## 5. Out-of-Scope

- **The "ask each time: keep vs delete" prompt itself** — a FEAT-055 (P5) UI concern; `remove_teacher`'s `keep_record: bool` parameter is the already-decided answer by the time this function is called.
- **Choosing *which* class-section's picker/UI shows `needs_new_master_for`, or forcing immediate reassignment of a new master** — `RemovalResult` only reports the fact; acting on it is FEAT-051/055.
- **Slot-by-slot reassignment itself** — that is `reassign` (FEAT-041), explicitly named by SPEC.md §5f as the other of the "both paths available" pair alongside `reassign_all`.
- **`move_block`** (relocating an elective block's rooms/day/period) — SPEC.md §5d, a separate operation; this spec's elective-block handling in `remove_teacher` only orphans the *teacher* reference, never touches rooms/day/period.
- **A smarter, structured search-query syntax** for `list_open_slots` beyond the token-matching heuristic in §2.6.

---

## 6. Open Questions

1. **Whether `_slot_matches_search`'s token-matching heuristic is the right long-term search UX**, versus a more structured filter (explicit `class=`, `subject=`, `day=`, `period=` keyword arguments). Resolved to keep it a free-text heuristic for now, matching SPEC.md §5f's own example phrasing (*"e.g. '9A Mon'"*, plain natural language, not `key=value` syntax) — refining the matching algorithm later (smarter fuzzy matching, ranked results) is a pure quality improvement with no change to `list_open_slots`'s signature or its three-source union contract.
2. **Whether `RemovalResult` should also report elective-block participation lost** (a parallel `needs_new_elective_participant_for: list[int]`), symmetric with `needs_new_master_for`. Resolved against — SPEC.md §5f's "emit a specific flag" language names class-master specifically, and elective-block orphaning already leaves a generically-visible `VIOLATION_OPEN_SLOT`/`check_block_integrity` signal (unlike the class-master case, which uniquely goes silent once the row is deleted, §2.2) — there is no equivalent "silent" risk here that would justify inventing a second flag SPEC.md doesn't ask for.

---

## Cross-References to Authoritative Docs

- **CLAUDE.md domain invariant #6:** "A departing teacher's slots are orphaned to 'Unassigned', never deleted" — the rule step 1/step 3 of `remove_teacher` implement, and the rule §2.2 explicitly and deliberately does *not* apply to `class_masters` (a role designation, not a slot), reasoned through in full.
- **CLAUDE.md law 4.3:** transactional preview — the reason `reassign_all` gets a `preview_*` counterpart (SPEC.md's own text names it explicitly, §2.4) while `add_teacher`/`remove_teacher`/`reactivate_teacher` rely on the generic FEAT-040 mechanism instead (§2.1, mirroring FEAT-042.md §2.6's identical resolution).
- **CLAUDE.md law 4.7:** errors are values, not surprises — the reason `from_teacher_id == to_teacher_id`, double-reactivation, and sentinel/nonexistent-id cases all raise `ValueError`.
- **`docs/specs/FEAT-013.md` §4.6, §4.9:** the `orphans` query pattern reused verbatim by `list_open_slots`'s first source, and the "does not skip inactive teachers" rule confirming a departed teacher's `count=0` correctly still shows `VIOLATION_COUNT_UNDER` after `remove_teacher`.
- **`docs/specs/FEAT-040.md` §2.1, §2.2:** `PendingSession.stage()`'s UPDATE-only scope (why `reassign_all` uses it directly but `remove_teacher`/`add_teacher` use raw `db` calls, matching FEAT-042.md §2.2's identical precedent) and the commit-verb naming convention.
- **`docs/specs/FEAT-041.md` §3.2, §4:** the `reassign`/`preview_reassign` two-function shape mirrored exactly by §2.4, and the "sentinel's own row is reassignable, no special-casing" precedent applied to `reassign_all`'s `from_teacher_id`.
- **`docs/specs/FEAT-042.md` §2.1, §2.6:** the empty-cell "regular gap vs. tukra gap" partition this spec's `list_open_slots` sits on the other side of, and the "no bespoke preview wrapper needed" resolution applied to `add_teacher`/`remove_teacher`/`reactivate_teacher`.
- **`timetable/validation.py`:** `check_vacancies`'s orphan query (FEAT-013), `check_period_counts`'s inactive-teacher inclusion rule (FEAT-013), `check_class_master_locks` (FEAT-014) — all reused/cross-checked, none modified.
- **SPEC.md §5f:** the authoritative scope line and per-function description this spec elaborates.
- **MY_REQUIREMENTS.md §E.11:** the original plain-language request this spec closes.
- **FEATURES_BACKLOG.md FEAT-045 entry:** the authoritative scope line and dependency graph this spec sits inside.

---

**End of FEAT-045 Spec**
