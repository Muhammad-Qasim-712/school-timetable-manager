# FEAT-041 — Subject Change with Clash Preview

**Phase:** P4 (Mutations — first mutation feature)
**Feature:** FEAT-041 (`preview_reassign`, `reassign`)
**Upstream deps:** FEAT-040 (Transactional preview core) and FEAT-016 (`run_all_validations`, already shipped in P1). **FEAT-040 itself has no spec and no code yet** — `docs/specs/FEAT-040.md` does not exist, `timetable/operations.py` does not exist. This spec is drafted ahead of FEAT-040 at the user's explicit direction; §2 below defines the exact minimal transactional contract FEAT-041 needs from FEAT-040 as an assumed interface, grounded in the actual shape of the existing `check_*`/`run_all_validations` functions (read below), not invented from scratch. **FEAT-041's own TEST_GENERATE/GREEN cannot start until FEAT-040 is drafted and implements this contract** — this document is CLARIFY-only.
**Downstream gates:** FEAT-052 (P5, "Cell edit + subject-change preview + validation panel", Upstream: FEAT-050, FEAT-041) consumes `preview_reassign`/`reassign` directly for its Apply/Cancel flow.

This spec covers only what is specific to FEAT-041's two functions. Shared conventions — the pure-function contract, canonical-id-not-free-text, single-source-of-truth law, transactional preview law — are established once in CLAUDE.md §4 and cited by section below, not restated. Drafted and self-hardened without a separate multi-turn CLARIFY interview, noted honestly, matching FEAT-030/FEAT-031's own precedent.

---

## 1. Goal

FEATURES_BACKLOG.md's FEAT-041 entry: *"`preview_reassign` + `reassign` — change a teacher's subject, see resulting violations before committing."* (Req 4.) SPEC.md §5b, the operative one-liner: *"`preview_reassign(db, assignment_id, **changes)` computes the resulting timetable without committing and returns the new violation list. The UI shows exactly what would break (clash/vacancy/count/master), highlighted, and offers Apply / Cancel. So frequent subject changes never commit a hidden clash — you always see conflicts first, then decide. `reassign(...)` commits only after approval."* MY_REQUIREMENTS.md §C.4, the plain-language ask: *"Sometimes we have to change the subjects of teachers very frequently. When we change the subjects of a teacher, some clashes appear in the timetable. Our proposed software must give the facility to change a teacher's subject while [detecting] clashes, and give a short mechanism to check if there is any clash or conflict."*

This spec closes the gap between those two sentences and actual code: what exactly is a "change" (which `Assignment` fields, §3.1), what "commits only after approval" mechanically means given that every existing validation function reads straight from `db` (§2), and how this interacts with the four structural cases already established elsewhere in the codebase — class-master locks, split-regular, elective blocks, `combined_AB` (§3.4, §3.5).

---

## 2. Assumed FEAT-040 Contract

**Grounded finding, checked directly against `timetable/validation.py`:** every one of the seven `check_*` functions (`check_conservation`, `check_split_regular`, `check_teacher_clashes`, `check_vacancies`, `check_period_counts`, `check_class_master_locks`, `check_block_integrity`) has the exact signature `(db: sqlite3.Connection) -> list[Violation]` — none accepts an in-memory overlay, a staged-changes parameter, or anything besides a live connection. `run_all_validations(db)` (FEAT-016, `timetable/validation.py` line 584) is the same: one `db` in, one flat `list[Violation]` out, concatenating all seven in a fixed order, "no deduplication... exceptions... propagate unmodified."

This is the load-bearing fact this spec is built on: **there is no separate in-memory validation engine to build, and building one would be a genuine CLAUDE.md law 4.1 violation** (a second, parallel implementation of all seven `check_*` functions' SQL against a hand-rolled data structure — exactly the "second copy of schedule state" law 4.1 forbids). The only way to get `run_all_validations` to evaluate a *hypothetical* change without a second engine is to make the change temporarily real, on the same connection, without committing it — i.e., a genuine SQL transaction.

**Also checked directly:** `timetable/db.py`'s `init_db` calls `sqlite3.connect(db_path)` with no `isolation_level` argument, so Python's `sqlite3` default (`isolation_level=""`) applies — an implicit `BEGIN` precedes the first `INSERT`/`UPDATE`/`DELETE` issued on a connection with no already-open transaction, and a `SELECT` on that same connection sees its own connection's uncommitted writes (ordinary SQLite same-connection transaction semantics; this is not SQLite-specific to this project, it's how `isolation_level=""` always behaves). No existing code in `db.py` overrides this.

**Resolved: the minimal FEAT-040 contract FEAT-041 depends on is exactly this —**

1. A connection where an `UPDATE` against `assignments` starts an implicit transaction if none is already open (the existing default; FEAT-040 must not change `isolation_level` to autocommit, or this entire scheme breaks).
2. `db.rollback()` — used by `preview_reassign` **unconditionally**, every single call, regardless of what violations were found. Preview must never leave a mutation applied.
3. `db.commit()` — used by `reassign` **exclusively**; no `preview_*` function may ever call it (CLAUDE.md law 4.3: "No function both computes AND commits silently").
4. No other code path (a concurrently-open cursor, a stale prior transaction) may be left open when `preview_reassign`/`reassign` start — out of scope for this single-user, single-connection, single-threaded desktop app (CLAUDE.md §1) to defend against.

**Stated plainly, so a future FEAT-040 author does not have to re-derive this:** if FEAT-040, once drafted, introduces a richer abstraction (a `PendingSession` class, a context manager, a helper module in `timetable/operations.py`), FEAT-041's two functions are expected to call into *that* instead of raw `db.execute`/`db.commit`/`db.rollback()` — but the underlying discipline (stage via real SQL, validate via the real, unmodified `run_all_validations`, commit only on approval, rollback otherwise) is the contract that must not change, because it is the only option consistent with law 4.1 given how `check_*` is already built. §3 below is written against the raw, minimal version of this contract (no `PendingSession` assumed) so it is independently correct today and adaptable later.

---

## 3. Functional Requirements

### 3.1 `preview_reassign(db, assignment_id, **changes) -> list[Violation]`

```python
_REASSIGN_LEGAL_FIELDS = {"subject_id", "custom_subject", "custom_short", "teacher_id"}


def preview_reassign(db: sqlite3.Connection, assignment_id: int, **changes) -> list[Violation]:
    """SPEC.md §5b / FEAT-041.md §3.1. Stages **changes onto the
    assignments row identified by assignment_id inside an uncommitted
    transaction (see FEAT-041.md §2), runs the full validation suite
    against that staged state via run_all_validations, then rolls back
    unconditionally. Preview never commits, regardless of the result
    (CLAUDE.md law 4.3)."""
    _apply_reassign_changes(db, assignment_id, changes)
    violations = run_all_validations(db)
    db.rollback()
    return violations
```

**Legal `**changes` keys: `subject_id`, `custom_subject`, `custom_short`, `teacher_id`.** These are exactly the fields that describe "who teaches what" for one existing `(class_section_id, day, period)` cell (`timetable/models.py`'s `Assignment` dataclass). Explicitly **not** legal:
- `day`, `period`, `class_section_id` — relocating a cell is FEAT-044's job (chain-of-clashes move), not a "subject change."
- `slot_type`, `group_type`, `block_id` — structural fields that FEAT-042 (tukra operations), FEAT-043 (split-regular builder), and the elective-block editor own; changing them here would silently reshape the timetable's structure under a function named for a subject change.

An unknown key raises `ValueError` — a caller/programmer error, not a timetable problem, per CLAUDE.md law 4.7 ("reserve exceptions for genuine programming/IO errors"). `assignment_id` not found also raises `ValueError` for the same reason.

### 3.2 `reassign(db, assignment_id, **changes) -> None`

```python
def reassign(db: sqlite3.Connection, assignment_id: int, **changes) -> None:
    """SPEC.md §5b / FEAT-041.md §3.2. Commits the identical change
    preview_reassign would stage. Does NOT re-run validation and does NOT
    call preview_reassign internally -- the caller (UI layer, per CLAUDE.md
    law 4.2) is responsible for having already shown the user
    preview_reassign's violations and obtained explicit approval;
    reassign's only job is the atomic write."""
    _apply_reassign_changes(db, assignment_id, changes)
    db.commit()
```

**Resolved design decision: `reassign` does not re-validate or call `preview_reassign` internally.** CLAUDE.md law 4.3 draws the preview/commit boundary at the point of UI-approval, not inside the mutation function: "compute the full effect in memory → return the resulting violations → the UI shows them → write to the DB only on explicit approval." The sequencing (`preview` then, separately, `commit`) is already the caller's job. Having `reassign` silently re-run `run_all_validations` would either duplicate work the UI just did for no behavioral benefit, or — worse — risk disagreeing with what the user actually approved if it produced a different violation set than the preview did (nothing in a single-user offline desktop app should cause that divergence, but "the same computation done twice, silently" is exactly the pattern law 4.3's "no function both computes AND commits silently" warns against: computing violations is `preview_reassign`'s job; `reassign` is a pure write). This mirrors `check_*`'s own "errors are values, not surprises" posture applied to the boundary itself — `reassign` trusts its caller.

### 3.3 `_apply_reassign_changes` — shared staging helper

```python
def _apply_reassign_changes(db: sqlite3.Connection, assignment_id: int, changes: dict) -> None:
    unknown = set(changes) - _REASSIGN_LEGAL_FIELDS
    if unknown:
        raise ValueError(f"reassign() cannot change fields: {sorted(unknown)}")
    row = db.execute("SELECT id FROM assignments WHERE id = ?", (assignment_id,)).fetchone()
    if row is None:
        raise ValueError(f"No assignment with id={assignment_id}")
    if not changes:
        return
    set_clause = ", ".join(f"{field} = ?" for field in changes)
    db.execute(
        f"UPDATE assignments SET {set_clause} WHERE id = ?",
        (*changes.values(), assignment_id),
    )
```

The `set_clause` is built from `_REASSIGN_LEGAL_FIELDS`-checked keys only (never raw user/UI text) before being interpolated into the SQL string — CLAUDE.md §5's "parameterized queries always" rule applies to *values*, which remain fully parameterized (`?` placeholders); the column names themselves come only from a fixed, hardcoded allowlist already validated above, never from unchecked external input, so this is not a SQL-injection surface. An empty `changes` dict is a legal no-op (§4).

### 3.4 Class-master-lock interaction — resolved

`preview_reassign`/`reassign` do **not** special-case a class-master-locked cell (period 1 of the master's class-section, CLAUDE.md domain invariant #3). Reassigning it to a different teacher/subject is a legal *call* — `check_class_master_locks` (already shipped, P1) surfaces `VIOLATION_MASTER_LOCK_WRONG_TEACHER` or `VIOLATION_MASTER_LOCK_MISSING` in `preview_reassign`'s returned list exactly like any other rule, and `reassign` commits it if the caller (UI) proceeds anyway. This matches FEAT-020/030's repeated posture of "render/permit whatever the operation does; the `check_*` functions are the sole authority on what counts as a violation" — `preview_reassign` is the enforcement-*visibility* point, not the enforcement point itself. This is also the literal, direct fulfillment of SPEC.md §5b's "you always see conflicts first, then decide" — including a master-lock break the user might have a specific, temporary reason to accept.

### 3.5 Split-regular / elective-block / combined_AB interaction — resolved

**Ground truth (CLAUDE.md law 4.6):** "Assignment grain is (teacher × day × period). One row per weekday... never model a 'week' as one row." A split-regular slot spanning days 1–3 with teacher X and days 4–5 with teacher Y is **five separate `assignments` rows**, not one row with a day-range — three for the first part, two for the second. `elective_block` is two rows (one per participating teacher) sharing one `(day, period)` and linked by `block_id`. `combined_AB` is two rows (one per class-section) sharing one `(teacher_id, day, period)`.

Given that grain law, `preview_reassign(db, assignment_id, **changes)` addressing exactly **one** `assignments.id` is already correct and sufficient for every one of these cases:
- **Split-regular:** reassigning "Monday's row" only ever touches Monday's row — there is no "one logical cell spanning multiple days" at the row level to worry about; the grain law says that concept doesn't exist.
- **Elective block / `combined_AB`:** `group_type` and `block_id` are read-only through this function (§3.1 — not in `_REASSIGN_LEGAL_FIELDS`), so reassigning one participant's `subject_id`/`teacher_id` never silently fans out to the paired row. Changing both sides of a pair symmetrically is two separate `preview_reassign`/`reassign` calls (or a future block-aware operation — the elective-block editor, FEAT-054, P5), not a hidden side effect inside this function.

**This resolves the one open design question flagged before drafting:** whether `preview_reassign` should key on `assignment_id` or on a `(class_section_id, day, period)` triple. The triple is unnecessary and, for `elective_block` specifically, actually ambiguous: a grade's elective slot is one `(class_section_id, day, period)` shared by that section's own ordinary row (if any) plus its side of the block — a triple lookup does not by itself say "the block row" versus "some other row at that same cell," reintroducing exactly the "which row did you mean" question `assignment_id` was meant to avoid. `assignment_id` is unambiguous by construction (it is the primary key of the exact row being changed) and is what the grain law already guarantees is the right unit of change — the triple is simply the wrong granularity given how the schema already disambiguates via row identity.

---

## 4. Edge Cases

- **No-op reassign** (`**changes` matching current values exactly, or `changes == {}`) — `_apply_reassign_changes` performs the no-op `UPDATE` (or skips the `UPDATE` entirely when `changes` is empty, per §3.3's `if not changes: return`); `preview_reassign` still runs full validation and returns whatever violations already existed at that cell (and everywhere else) beforehand — a no-op call must not suppress or hide pre-existing violations.
- **Reassign into a fresh double-booking** — `check_teacher_clashes`/`check_conservation` surface it in the returned list; not blocked at the SQL layer, per §3.4's "visibility, not enforcement" posture.
- **Reassign a locked class-master P1 cell** — §3.4.
- **Reassign a tukra row (`slot_type='tukra'`) directly via `preview_reassign`/`reassign`** — explicitly out of scope. Tukra rows go through `fill_tukra`/`rename_tukra` (FEAT-042) instead, which additionally manage `custom_short` auto-suggestion and per-day-split semantics this spec does not attempt to duplicate. `preview_reassign` does not inspect `slot_type` and does not raise if called on a tukra row anyway (CLAUDE.md law 4.7 — enforcing another feature's boundary is not this function's job); FEAT-042's own spec, when drafted, is the authority for tukra editing. Documented as a scope boundary, not a runtime guard.
- **Reassign a split-regular partition row** — §3.5; no special handling needed, already correct by construction.
- **`assignment_id` pointing at the sentinel teacher's own orphaned row (`teacher_id=0`)** — reassigning it to a real teacher is exactly the "fill an open slot" flow (SPEC.md §5f, `list_open_slots`); no special-casing needed since `teacher_id` is already a legal field (§3.1).
- **Nested/repeated `preview_reassign` calls on the same connection** — each call rolls back unconditionally before returning (§3.1), so no state leaks between calls regardless of how many previews run in sequence; true concurrent access is out of scope (single-user, single-threaded desktop app, CLAUDE.md §1).

---

## 5. Acceptance Criteria

**Contract / no-silent-commit (CLAUDE.md law 4.3 — the central guarantee):**
- [ ] `preview_reassign` never leaves a mutation applied — after any call (whatever the `**changes`, whatever violations result), a fresh `SELECT` of the target row returns its pre-call values, unchanged.
- [ ] `preview_reassign` does not call `db.commit()` under any code path (including the unknown-field and not-found error paths — both raise before ever reaching `run_all_validations`/`rollback`, so no transaction is left half-open either).
- [ ] `reassign` commits exactly the fields passed in `**changes`; a fresh `SELECT` after the call reflects the new values, and only the new values (fields not named in `**changes` are untouched).
- [ ] `reassign` does not call `run_all_validations` (proven via a monkeypatch/call-counter, mirroring FEAT-031's `test_export_all_calls_each_build_function_exactly_once` precedent) — confirms §3.2's "no independent re-validation" claim is real, not just documented.

**Field scope (§3.1):**
- [ ] `preview_reassign`/`reassign` each accept all four legal fields (`subject_id`, `custom_subject`, `custom_short`, `teacher_id`), individually and combined in one call.
- [ ] Passing `day`, `period`, `class_section_id`, `slot_type`, `group_type`, or `block_id` in `**changes` raises `ValueError` for both functions.
- [ ] A nonexistent `assignment_id` raises `ValueError` for both functions, before any DB mutation (verified via the no-mutation check above).

**Validation pass-through (§3.4, §3.5):**
- [ ] `preview_reassign` returns violations from a real `check_teacher_clashes` clash introduced by the staged change (not a hand-constructed `Violation`, an actual `run_all_validations` result).
- [ ] `preview_reassign` on a class-master-locked P1 cell, reassigned away from the master, returns a `VIOLATION_MASTER_LOCK_WRONG_TEACHER` violation — proves §3.4's "visibility not enforcement" claim concretely, not just asserted.
- [ ] `preview_reassign` on one row of a split-regular slot (only that day's row) leaves the other days' rows, and thus `check_split_regular`'s result for those days, unaffected.
- [ ] `preview_reassign` on one side of an `elective_block` pair does not alter the paired row (`block_id` unchanged, paired row's fields unchanged) — proves the "no hidden fan-out" claim from §3.5 concretely.
- [ ] `preview_reassign` on one side of a `combined_AB` pair does not alter the paired class-section's row — same proof, mirrored for the other structural case §3.5 names.

**Edge cases (§4):**
- [ ] No-op `**changes` (identical to current values) still returns any pre-existing violations at that cell, unsuppressed.
- [ ] Empty `**changes` (`preview_reassign(db, assignment_id)`) is legal, performs no `UPDATE`, and still returns the current full violation list.
- [ ] Reassigning the sentinel's own orphaned row (`teacher_id=0` → a real teacher) succeeds through the ordinary code path, no special-casing needed.

**Round-trip (CLAUDE.md §6's explicit mandate — "every mutation gets a round-trip test"):**
- [ ] Apply via `preview_reassign` → inspect violations → `reassign` the same change → re-run `run_all_validations` independently → the resulting violation set matches what `preview_reassign` reported (same change, same resulting state, computed twice via two different call paths).
- [ ] "Cancel" (call `preview_reassign`, then simply never call `reassign`) leaves `run_all_validations`'s result completely unchanged from before the preview — proves cancel is real, not merely undocumented.

Test naming per CLAUDE.md §5/§6 convention: `test_preview_reassign_never_commits_mutation`, `test_preview_reassign_no_commit_on_unknown_field_error`, `test_preview_reassign_no_commit_on_missing_assignment_error`, `test_reassign_commits_only_named_fields`, `test_reassign_does_not_call_run_all_validations`, `test_preview_reassign_accepts_all_four_legal_fields`, `test_preview_reassign_rejects_day_period_class_section_id`, `test_preview_reassign_rejects_slot_type_group_type_block_id`, `test_preview_reassign_unknown_assignment_id_raises_before_mutation`, `test_preview_reassign_surfaces_real_teacher_clash`, `test_preview_reassign_surfaces_master_lock_violation_visibility_not_enforcement`, `test_preview_reassign_split_regular_row_isolated_from_sibling_days`, `test_preview_reassign_elective_block_pair_not_fanned_out`, `test_preview_reassign_combined_ab_pair_not_fanned_out`, `test_preview_reassign_noop_change_returns_preexisting_violations`, `test_preview_reassign_empty_changes_is_legal_noop`, `test_preview_reassign_orphaned_sentinel_row_reassignable`, `test_reassign_round_trip_matches_preview_result`, `test_preview_reassign_cancel_leaves_validation_result_unchanged`.

---

## 6. Out-of-Scope

- **FEAT-040 itself** — the general pending-session/preview core, and any richer abstraction it introduces beyond the raw transaction contract in §2.
- **FEAT-042** (tukra operations — `fill_tukra`/`rename_tukra`/`clear_tukra`/`list_open_tukry`), **FEAT-043** (split-regular builder op — setting up a *new* partition, as opposed to reassigning within an existing one), **FEAT-044** (chain-of-clashes move — relocating a cell's day/period), **FEAT-045** (teacher lifecycle) — all separate specs, all `Upstream: FEAT-040`.
- **Moving a cell's `day`/`period`/`class_section_id`** — FEAT-044's job (§3.1).
- **The Flet UI layer** that calls `preview_reassign`/`reassign` and renders the Apply/Cancel buttons/highlighting — FEAT-052 (P5, Upstream: FEAT-050, FEAT-041).
- **Symmetric/paired editing of `elective_block`/`combined_AB` rows** in one call — §3.5; a future block-aware operation (FEAT-054, the elective-block editor) if ever needed, not this function.

---

## 7. Open Questions

1. Whether `reassign` should accept an optional pre-computed violation list (from a prior `preview_reassign` call) purely for a defensive assertion/logging purpose. Resolved against for now (YAGNI, mirroring §3.2's reasoning) — revisit only if FEAT-052's actual UI wiring surfaces a concrete need for it.
2. Whether FEAT-040, once actually drafted, introduces a `PendingSession` object wrapping the raw transaction discipline in §2. If so, `preview_reassign`/`reassign`'s *external* signatures are not expected to change — only their internal implementation would adapt to call into it instead of raw `db.execute`/`db.commit()`/`db.rollback()`. Flagged here so FEAT-040's author checks this spec's §2 before finalizing FEAT-040's own shape.
3. Whether an unknown-field `ValueError` from `preview_reassign` should itself be listed as a `Violation`-shaped return instead of a raised exception, for UI-layer uniformity. Resolved against — CLAUDE.md law 4.7 draws this line explicitly: "a clash is data, not an exception... reserve exceptions for genuine programming/IO errors," and passing an illegal field name is a caller/programmer error, not a timetable-state problem.

---

## Cross-References to Authoritative Docs

- **CLAUDE.md law 4.1:** single source of truth — the direct reason §2 rejects a parallel in-memory validation engine in favor of a real, rolled-back transaction.
- **CLAUDE.md law 4.2:** pure core, thin UI — the reason `reassign` trusts its caller rather than re-validating (§3.2), and the reason the UI, not `reassign`, owns preview-then-commit sequencing.
- **CLAUDE.md law 4.3:** transactional preview — the central guarantee §5's first four acceptance criteria exist to prove concretely, not just assert.
- **CLAUDE.md law 4.6:** assignment grain is (teacher × day × period) — the direct grounding for §3.5's `assignment_id`-not-triple resolution.
- **CLAUDE.md law 4.7:** errors are values, not surprises — the reason unknown-field/missing-row cases raise `ValueError` (genuine programmer errors) while clashes/vacancies/lock-breaks remain `Violation` values (timetable problems), per Open Question 3's resolution.
- **CLAUDE.md §6:** "every mutation gets a round-trip test... assert it commits atomically and that cancel reverts fully" — directly satisfied by §5's round-trip acceptance criteria.
- **`timetable/validation.py`:** every `check_*` function's exact `(db) -> list[Violation]` signature, and `run_all_validations`/`group_violations_by_kind` (FEAT-016) — the grounding fact behind §2's entire resolution.
- **`timetable/db.py`:** `init_db`'s `sqlite3.connect(db_path)` call with default `isolation_level`, confirming the implicit-transaction behavior §2 relies on.
- **`timetable/models.py`:** `Assignment` dataclass fields — the authoritative list `_REASSIGN_LEGAL_FIELDS` (§3.1) is drawn from and scoped against.
- **SPEC.md §5 (preamble) and §5b:** the transactional-preview law in plain language, and the exact `preview_reassign`/`reassign` one-liner this spec elaborates.
- **MY_REQUIREMENTS.md §C.4:** the original plain-language request this spec closes.
- **FEATURES_BACKLOG.md FEAT-040/FEAT-041/FEAT-042/FEAT-043/FEAT-044/FEAT-045/FEAT-052 entries:** the authoritative scope lines and dependency graph this spec sits inside.
- **`docs/specs/FEAT-030.md`:** the spec-skeleton and self-hardening precedent this document mirrors, including the "not through a separate CLARIFY interview this time, noted honestly" convention.

---

**End of FEAT-041 Spec**
