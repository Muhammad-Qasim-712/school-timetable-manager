# FEAT-043 — Split-Regular Builder Operation

**Phase:** P4 (Mutations)
**Feature:** FEAT-043 (`set_split_regular`)
**Upstream deps:** FEAT-040 (transactional preview core), FEAT-012 (`check_split_regular`, whose exact partition rule this operation is built to satisfy by construction).
**Downstream gates:** FEAT-051 (P5 builder screen, SPEC.md §5a) — the guided "set days 1–3 / 4–5" builder action.

Drafted and self-hardened without a separate multi-turn CLARIFY interview, matching FEAT-030/031/040/041/042's precedent.

---

## 1. Goal

FEATURES_BACKLOG.md's FEAT-043 entry: *"Set a regular slot as a day-partition across two teachers/subjects in one action; enforces `check_split_regular`."* (Req 12a.) Functional goals: *"One action sets days 1–3 / 4–5 parts. Rejects gap/overlap."* SPEC.md §5a's own worked example: *"set `days 1–3 = P.St/Zulfiqar` and `days 4–5 = TJQ/Haroon` for class 10 both sections"* — the concrete, real motivating case, from MY_REQUIREMENTS §12a's own confirmed observation.

**What this closes.** `check_split_regular` (FEAT-012) is a read-only validator — it can only tell you *after the fact* whether an existing set of rows happens to form a valid partition; it never constructs one. Building a valid split by hand today would mean the builder UI issuing several individually-unvalidated `INSERT`/`UPDATE` calls and hoping they add up to a clean partition, discovering a gap or overlap only on the next full validation pass. This spec is the single, atomic operation that constructs a **guaranteed-valid-by-construction** partition (or rejects the request outright) in one call, so the builder never has to walk the user through an intermediate, structurally-invalid state.

---

## 2. Functional Requirements

### 2.1 `set_split_regular(db, class_section_id, period, parts) -> None`

```python
@dataclass(frozen=True)
class SplitPart:
    days: frozenset[int]
    teacher_id: int
    subject_id: int


def set_split_regular(
    db: sqlite3.Connection, class_section_id: int, period: int, parts: list[SplitPart]
) -> None:
    """SPEC.md §5a / FEAT-043.md §2.1. Replaces every slot_type='regular'
    row at (class_section_id, day, period) for day in 1..5 with exactly
    the rows described by parts. Validates partition well-formedness
    in Python BEFORE touching the DB (§2.2) -- an invalid partition never
    reaches the database, matching FEAT-041.md's precedent of raising on
    malformed input to the operation itself rather than committing and
    merely flagging it. Commit verb (FEAT-040.md §2.2): no
    run_all_validations call of its own (§2.4)."""
    _validate_split_partition(parts)
    db.execute(
        "DELETE FROM assignments WHERE class_section_id = ? AND period = ? AND slot_type = 'regular'",
        (class_section_id, period),
    )
    for part in parts:
        for day in part.days:
            db.execute(
                "INSERT INTO assignments "
                "(teacher_id, class_section_id, day, period, slot_type, subject_id, group_type) "
                "VALUES (?, ?, ?, ?, 'regular', ?, 'single')",
                (part.teacher_id, class_section_id, day, period, part.subject_id),
            )
    db.commit()
```

**Resolved: replace, not append.** `set_split_regular` first deletes *every* existing `slot_type='regular'` row at that exact `(class_section_id, period)` cell (across all 5 days), then inserts the caller's complete partition. This makes the operation idempotent and total — it works identically whether the cell was previously empty, held one teacher for all 5 days (an ordinary, unsplit regular assignment being converted into a split), or already held a *different* split being corrected — "one action sets days 1–3 / 4–5 parts" (backlog) describes defining the whole week's partition in a single call, not incrementally patching an existing one. This also means `set_split_regular` is the correct way to *undo* a split back to a single uniform teacher: call it with one `SplitPart` covering all 5 days (§2.3 permits this explicitly).

### 2.2 `_validate_split_partition` — the "rejects gap/overlap" guarantee

```python
def _validate_split_partition(parts: list[SplitPart]) -> None:
    """FEAT-043.md §2.2. Pure, DB-free validation of the partition's
    shape alone -- structurally identical to what check_split_regular
    (FEAT-012) would report as a violation, checked here BEFORE any
    mutation instead of after. Raises ValueError (CLAUDE.md law 4.7: a
    malformed argument to this specific operation is a caller error, not
    a Violation for the user to see and approve anyway -- see §2.4 for
    why this differs from preview_reassign's 'visibility not
    enforcement' posture)."""
    if len(parts) < 2:
        raise ValueError("set_split_regular requires at least 2 parts; use a single "
                          "regular assignment for an unsplit slot")
    covered: set[int] = set()
    for part in parts:
        if not part.days:
            raise ValueError("Each part must cover at least one day")
        overlap = covered & part.days
        if overlap:
            raise ValueError(f"Day(s) {sorted(overlap)} claimed by more than one part")
        covered |= part.days
    if covered != set(DAYS):
        raise ValueError(f"Partition does not cover all 5 days; missing {sorted(set(DAYS) - covered)}")
```

Directly enforces `check_split_regular`'s own rule (FEAT-012.md / `timetable/validation.py` line 109: *"verify the combinations' claimed days partition {1,2,3,4,5} exactly"*) as a **precondition**, not a post-hoc report — a call that would produce a `VIOLATION_SPLIT_REGULAR_GAP`/`_OVERLAP` if it somehow reached the DB instead never reaches it at all. This is the literal fulfillment of the backlog's "Rejects gap/overlap" functional goal (a rejection, not a flagged-and-committed-anyway violation).

### 2.3 Two-or-more parts, not exactly two

SPEC.md's own example uses two teachers, but `check_split_regular` itself inspects *any* period with "2+ distinct (teacher_id, subject_id) combinations" (FEAT-012.md, `timetable/validation.py` line 110) — nothing in the domain rule caps a partition at exactly two parts. `set_split_regular` mirrors that generality: `len(parts) < 2` is rejected (§2.2), but 3+ parts (three teachers splitting one week) are equally legal. **A single-part call is explicitly rejected, not silently accepted as "just a regular assignment."** This keeps `set_split_regular`'s purpose unambiguous — converting an existing split back to a single teacher (§2.1) is still expressible as a one-`SplitPart`-covering-all-5-days call, but that call raises here by design; the caller uses the ordinary single-day `INSERT` path (the builder's own compulsory-subject assignment flow, FEAT-051) for a genuinely unsplit slot instead. This is a deliberate scope line, not an oversight — restated in §6.

### 2.4 Broader schedule clashes — not this function's job (visibility, not enforcement)

`set_split_regular` does **not** check whether `Zulfiqar`/`Haroon` (or whichever teachers a caller names) are already double-booked elsewhere at this exact `(day, period)`, nor whether this period is a class-master-locked P1 cell (CLAUDE.md domain invariant #3). This mirrors FEAT-041.md §3.4's exact "visibility, not enforcement" posture: `check_teacher_clashes`/`check_class_master_locks` (already shipped, P1) are the sole authority on those broader, schedule-wide questions, and remain fully available to a caller who wants to see them *before* committing — via FEAT-040.md §3.1's generic preview pattern (`open_pending_session` → stage each part's rows → `validate()` → `cancel()`), exactly the same resolution FEAT-042.md §2.6 already reached for tukra operations, cited here rather than re-derived. **The distinction that does matter, and is enforced unconditionally:** partition well-formedness (§2.2) is this operation's own structural contract — a "day 1–3/4–5" split that leaves day 4 uncovered isn't a schedule *disagreement* between two otherwise-valid facts (the way a teacher clash is), it's a malformed request that doesn't describe a partition at all, exactly as an unknown field name is a malformed `reassign` request (FEAT-041.md §3.1) rather than a violation.

---

## 3. Edge Cases

- **Converting an unsplit slot into a split** — the DELETE in §2.1 removes the single pre-existing row for each of that cell's 5 days (if fewer than 5 existed, e.g. mid-build, only those are removed) before inserting the new partition; no special-casing for "was there already something here."
- **Re-partitioning an already-split slot with a different day boundary** (e.g. moving the split point from 1–3/4–5 to 1–2/3–5) — same replace semantics; the old rows are gone, the new ones reflect exactly the new `parts` argument.
- **Collapsing a split back to one teacher** — legal via the single-`SplitPart`-covering-all-5-days call being explicitly rejected (§2.3); use the ordinary regular-assignment path instead. Documented as a scope line, not a supported call shape of this function.
- **A part naming a `subject_id` that doesn't exist, or a `teacher_id` that doesn't exist** — the `INSERT`'s own foreign-key constraints (`teachers(id)`, `subjects(id)`, both `ON DELETE RESTRICT`, `timetable/db.py`) raise `sqlite3.IntegrityError` — no redundant existence pre-check duplicated here; this is a genuine DB-layer error, correctly surfaced, not swallowed.
- **Calling `set_split_regular` on period 1 of a class-section with a class master** — §2.4; not blocked, matches FEAT-041's identical class-master-lock posture.
- **Overlapping days across parts** (e.g. `{1,2,3}` and `{3,4,5}`, day 3 claimed twice) — rejected by `_validate_split_partition` before any DB access (§2.2).
- **A day range with a gap** (e.g. `{1,2}` and `{4,5}`, day 3 uncovered) — rejected the same way.
- **Empty `parts` list, or a part with an empty `days` set** — both rejected by `_validate_split_partition` (`len(parts) < 2` and the empty-days check respectively).

---

## 4. Acceptance Criteria

- [ ] A valid 2-part partition (`{1,2,3}`→Zulfiqar/P.St, `{4,5}`→Haroon/TJQ`, MY_REQUIREMENTS §12a's own real example) inserts exactly 5 rows (3 + 2), correctly attributed, and `check_split_regular` reports zero violations for that cell afterward.
- [ ] A valid 3-part partition is equally accepted (§2.3's "2 or more, not exactly 2" claim, proven concretely).
- [ ] An overlapping partition raises `ValueError` **before any row is inserted or deleted** — a pre-existing row at that cell (if any) is verified unchanged after the failed call.
- [ ] A gapped partition raises `ValueError`, same no-mutation guarantee.
- [ ] A single-part call raises `ValueError` (§2.3), same no-mutation guarantee.
- [ ] Converting an existing unsplit regular slot (one teacher, all 5 days) into a split replaces all 5 of that teacher's rows at the cell with the new partition's rows.
- [ ] Re-partitioning an already-split cell with a different day boundary correctly replaces the old rows, leaving no residual row from the prior boundary.
- [ ] A nonexistent `teacher_id`/`subject_id` in a part raises `sqlite3.IntegrityError`, not a silently-inserted invalid row.
- [ ] `set_split_regular` on a class-master-locked P1 cell succeeds (no exception) and `check_class_master_locks` reports the resulting violation afterward — proves §2.4's "visibility not enforcement" claim concretely, mirroring FEAT-041's identical proof for `preview_reassign`.
- [ ] Day-split rendering: after a valid `set_split_regular` call, `generate_class_view`/`generate_teacher_view` (FEAT-020, unmodified) render the cell as `"P.St/Zulfiqar(1,2,3), TJQ/Haroon(4,5)"` — the exact literal string from MY_REQUIREMENTS §12a/§F.12a — proving the operation and the existing view layer agree with zero glue code.

Test naming per CLAUDE.md §5/§6 convention: `test_set_split_regular_valid_two_part_partition_inserts_five_rows`, `test_set_split_regular_valid_three_part_partition_accepted`, `test_set_split_regular_overlapping_days_raises_no_mutation`, `test_set_split_regular_gap_raises_no_mutation`, `test_set_split_regular_single_part_raises_no_mutation`, `test_set_split_regular_converts_unsplit_slot_to_split`, `test_set_split_regular_repartitions_existing_split`, `test_set_split_regular_nonexistent_teacher_raises_integrity_error`, `test_set_split_regular_master_locked_cell_visibility_not_enforcement`, `test_set_split_regular_renders_via_generate_class_view_matching_my_requirements_example`.

---

## 5. Out-of-Scope

- **Any UI for picking days/teachers/subjects for a split** — FEAT-051 (P5 builder screen), which SPEC.md §5a explicitly names as this operation's caller.
- **Cross-section application** ("class 10 both sections," SPEC.md §5a's example) — `set_split_regular` operates on exactly one `class_section_id` per call, matching the assignment grain law (CLAUDE.md 4.6: class identity is per-row); applying the identical partition to 10-A and 10-B is two separate calls, not a fan-out this function performs itself — consistent with FEAT-041.md §3.5's identical "no hidden fan-out" resolution for `combined_AB`/`elective_block` pairs.
- **A `preview_set_split_regular` named function** — mirrors FEAT-042.md §2.6's resolution exactly: SPEC.md names no such counterpart, and FEAT-040's generic preview primitive already covers the need for anyone who wants to see broader clashes (§2.4) before committing.
- **Teacher-clash / class-master-lock enforcement** — §2.4; `check_teacher_clashes`/`check_class_master_locks` remain the sole authority, unmodified.
- **Any change to `check_split_regular` itself** — FEAT-012, already shipped; this spec builds an operation that satisfies its rule by construction, not a change to how the rule is checked.

---

## 6. Open Questions

1. **Whether `set_split_regular` should accept `class_section_id` as a list, to support the "both sections" example in one call.** Resolved against (§5) — the assignment grain law scopes every row to one `class_section_id`, and no other P4 operation drafted so far (`reassign`, tukra ops) performs cross-section fan-out either; consistency across FEAT-041/042/043 favors the caller issuing one call per section, the same way FEAT-041.md §3.5 resolved the analogous question for `combined_AB` pairs.
2. **Whether a part's `subject_id` should be allowed to repeat across parts** (e.g. two parts, same subject, different teachers). Not rejected — `_validate_split_partition` only checks day coverage, not subject/teacher distinctness across parts, since `check_split_regular` itself keys on `(teacher_id, subject_id)` combinations and never requires distinct subjects, only distinct combinations at the day level. No test asserts otherwise; noted here so a future reader doesn't mistake the silence for an oversight.

---

## Cross-References to Authoritative Docs

- **CLAUDE.md law 4.6:** assignment grain is (teacher × day × period) — the reason `set_split_regular` is single-`class_section_id`-scoped (§5, Open Question 1) and the reason a "partition" is naturally expressed as a set of per-day rows.
- **CLAUDE.md law 4.7:** errors are values, not surprises — the reason `_validate_split_partition` raises `ValueError` for a malformed partition (this operation's own input contract) while broader schedule clashes remain `Violation` values surfaced only on request (§2.4).
- **CLAUDE.md domain invariant #2:** "A split-regular slot covers all 5 days exactly once — no gap, no overlap" — the literal rule §2.2 enforces as a precondition.
- **`docs/specs/FEAT-012.md` / `timetable/validation.py` `check_split_regular`:** the exact partition rule this operation constructs by hand-matching validation logic, reused as a comment reference, never re-implemented differently.
- **`docs/specs/FEAT-040.md` §2.2, §3.1:** the commit-verb convention (`set_split_regular` never calls `.validate()` on itself) and the generic preview pattern §2.4 relies on.
- **`docs/specs/FEAT-041.md` §3.1, §3.4, §3.5:** the "malformed input raises, broader clash is visible-not-enforced" line this spec draws identically, and the "no hidden cross-row/cross-section fan-out" precedent §5 cites.
- **`docs/specs/FEAT-042.md` §2.6:** the "no bespoke preview wrapper, FEAT-040's generic primitive suffices" resolution, reused verbatim in §2.4/§5.
- **SPEC.md §5a:** the authoritative worked example ("days 1–3 = P.St/Zulfiqar... days 4–5 = TJQ/Haroon... for class 10 both sections") this spec elaborates and partially scopes down (§5, single-section-per-call).
- **MY_REQUIREMENTS.md §12a, §F.12a:** the original, confirmed-by-the-user requirement and its exact worked rendering.
- **FEATURES_BACKLOG.md FEAT-043 entry:** the authoritative scope line and dependency graph this spec sits inside.

---

**End of FEAT-043 Spec**
