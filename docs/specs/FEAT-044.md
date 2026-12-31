# FEAT-044 — Chain-of-Clashes Move (Mode A, Guided Manual Cascade)

**Phase:** P4 (Mutations)
**Feature:** FEAT-044 (`start_move`, `resolve_displaced_slot`, `commit_move_session`, `cancel_move_session`, `is_cell_protected`)
**Upstream deps:** FEAT-040 (transactional preview core — `PendingSession` is used almost exactly as sketched in FEAT-040.md §3.2, which named this feature as its motivating case; small signature refinements are reconciled in §2.6 below).
**Downstream gates:** FEAT-055 (P5 UI) wires the yellow/red/grey highlighting and commit gating this spec's data model exists to support; FEAT-061 (Mode B, auto-resolver) reuses the same `MoveSession`/`PendingSession` machinery for its own, automatic chain search.

Drafted and self-hardened without a separate multi-turn CLARIFY interview, matching FEAT-030/031/040/041/042/043's precedent.

---

## 1. Goal

FEATURES_BACKLOG.md's FEAT-044 entry: *"`start_move` / pending cascade / `commit_move_session` / `cancel_move_session`; highlight yellow/red/grey; commit only when no red; atomic."* (Req 5.) SPEC.md §5c (Mode A): *"`start_move(db, assignment_id, target_day, target_period)` opens an in-memory pending-move session. If the target is occupied, the app highlights the conflict and prompts: where should the displaced assignment go? Each answer may create the next conflict; the session tracks the whole chain. Cell states while pending: yellow = moved this session, red = still-unresolved clash, grey-lock = protected (class-master P1, elective block). The session cannot be committed while any red remains. `commit_move_session()` writes the entire chain atomically; `cancel_move_session()` reverts all of it."* MY_REQUIREMENTS §5, the original, concrete motivating scenario: *"shifting the 8th period of 4th-B Islamiat to the 3rd period... where we shift it, another teacher is already allotted a subject. We move that other teacher's period to the vacant one, and there another clash appears — so a chain of clashes erupts until full resolution."*

**The exact shape of the cascade, read carefully out of that scenario.** Moving 4-B's Islamiat from period 8 to period 3 only changes *day/period* — the class-section, teacher, and subject of that one row are unchanged (CLAUDE.md law 4.6: grain is teacher × day × period; nothing about *which class* or *who teaches it* is in scope for "moving a period"). If 4-B's period 3 already holds a different row, that row is *displaced* — the user picks its next destination (which might be period 8, now vacant, closing the loop as a simple swap, or a third period, extending the chain). **This spec's own displacement-detection is scoped to one `class_section_id`'s own 35-cell grid** (5 days × 7 periods) — whether the *teacher* being relocated also happens to clash with a wholly different class elsewhere is a broader, cross-section question this spec does not special-case; it remains visible through the same `validate()` mechanism every other P4 feature already relies on (§2.5).

---

## 2. Functional Requirements

### 2.1 `MoveSession` — the cascade-specific wrapper around `PendingSession`

```python
@dataclass
class MoveSession:
    """FEAT-044.md §2.1. Wraps a FEAT-040 PendingSession with the two
    pieces of bookkeeping a move cascade needs beyond the generic
    primitive: which class_section_id this cascade's displacement
    detection is scoped to (§1), and which single assignment_id, if any,
    is currently displaced and awaiting a new destination -- the literal
    data behind 'red' (§2.3)."""
    session: PendingSession
    class_section_id: int
    pending_displacement: Optional[int] = None


class LockedCellError(ValueError):
    """Raised when a move would displace a protected occupant (§2.4)."""
```

### 2.2 `start_move(db, assignment_id, target_day, target_period) -> MoveSession`

```python
def start_move(
    db: sqlite3.Connection, assignment_id: int, target_day: int, target_period: int
) -> MoveSession:
    """SPEC.md §5c / FEAT-044.md §2.2. Opens a new cascade. Raises
    ValueError if assignment_id doesn't exist or isn't slot_type='regular'
    (§2.7 -- tukra rows are not modeled as cascade content). Raises
    LockedCellError if target_day/target_period is occupied by a
    protected row (§2.4) -- the cascade never begins with an illegal
    first move."""
    row = db.execute(
        "SELECT class_section_id, slot_type FROM assignments WHERE id = ?", (assignment_id,)
    ).fetchone()
    if row is None:
        raise ValueError(f"No assignment with id={assignment_id}")
    class_section_id, slot_type = row
    if slot_type != "regular":
        raise ValueError("start_move only applies to slot_type='regular' rows (§2.7)")
    move_session = MoveSession(session=open_pending_session(db), class_section_id=class_section_id)
    _relocate(move_session, assignment_id, target_day, target_period)
    return move_session
```

### 2.3 `resolve_displaced_slot(move_session, target_day, target_period) -> list[Violation]`

```python
def resolve_displaced_slot(
    move_session: MoveSession, target_day: int, target_period: int
) -> list[Violation]:
    """SPEC.md §5c / FEAT-044.md §2.3. Relocates the currently-pending
    displaced row to a new target. Raises ValueError if nothing is
    currently pending (a caller/UI-sequencing error, not a timetable
    problem, CLAUDE.md law 4.7). Returns the session's current full
    validation result (session.validate(), FEAT-040.md §2.1) so the UI
    can refresh its live panel after every step of the cascade, not only
    at the end."""
    if move_session.pending_displacement is None:
        raise ValueError("No pending displacement to resolve")
    displaced_id = move_session.pending_displacement
    _relocate(move_session, displaced_id, target_day, target_period)
    return move_session.session.validate()


def _relocate(move_session: MoveSession, assignment_id: int, target_day: int, target_period: int) -> None:
    """Stages assignment_id -> (target_day, target_period) within
    move_session's class_section_id. If a different row already occupies
    that exact cell, it becomes the new pending_displacement ('red')
    unless it is protected (§2.4), in which case the whole call is
    refused and nothing is staged."""
    db = move_session.session.db
    occupant = db.execute(
        "SELECT id FROM assignments WHERE class_section_id = ? AND day = ? "
        "AND period = ? AND slot_type = 'regular' AND id != ?",
        (move_session.class_section_id, target_day, target_period, assignment_id),
    ).fetchone()
    if occupant is not None and is_cell_protected(db, move_session.class_section_id, target_day, target_period):
        raise LockedCellError(
            f"Cannot displace protected assignment id={occupant[0]} at "
            f"(class_section_id={move_session.class_section_id}, day={target_day}, period={target_period})"
        )
    move_session.session.stage(assignment_id, day=target_day, period=target_period)
    move_session.pending_displacement = occupant[0] if occupant is not None else None
```

**The chain terminates naturally, with no special "is this the last step" logic anywhere.** Each `_relocate` call either lands on an empty cell (`occupant is None` → `pending_displacement` becomes `None` → cascade resolved) or displaces exactly one more row (`pending_displacement` updated → cascade continues). A "swap" (the vacated original cell absorbing the displaced row, MY_REQUIREMENTS §5's own resolution: *"we move that other teacher's period to the vacant one"*) falls out of this for free — the vacated cell genuinely has no occupant once its original row has moved away, so a `resolve_displaced_slot` call targeting it simply finds `occupant is None` and ends the chain there, with zero special-casing for "is this a swap."

### 2.4 Protected cells — `is_cell_protected`

```python
def is_cell_protected(db: sqlite3.Connection, class_section_id: int, day: int, period: int) -> bool:
    """SPEC.md §5c / FEAT-044.md §2.4. True if (class_section_id, day,
    period) may not be the target of an automatic displacement: it is
    period 1 of a class-section that has a class master (CLAUDE.md domain
    invariant #3, applies to all 5 days once a master exists -- day is
    accepted for a uniform signature but not used in the master-lock
    branch), or its *current* occupant (if any) is an elective_block row.
    Public (not a private underscore helper) so FEAT-055's grey-cell
    rendering calls this exact rule directly rather than re-deriving it."""
    if period == 1:
        has_master = db.execute(
            "SELECT 1 FROM class_masters WHERE class_section_id = ?", (class_section_id,)
        ).fetchone()
        if has_master is not None:
            return True
    occupant = db.execute(
        "SELECT group_type FROM assignments WHERE class_section_id = ? AND day = ? AND period = ?",
        (class_section_id, day, period),
    ).fetchone()
    return occupant is not None and occupant[0] == "elective_block"
```

**Resolved, deliberate asymmetry: a locked row may be moved directly (as `start_move`'s own subject), but may never be the *occupant* automatically bumped by another row's move landing on its cell.** SPEC.md's exact wording — *"protected during moves... may not displace a class-master P1 lock unless the user explicitly unlocks it"* — is specifically about *displacing* (being bumped as someone else's side effect), not about a user directly, intentionally choosing to relocate the locked row itself. `start_move`/`resolve_displaced_slot` therefore never check whether `assignment_id`/`displaced_id` (the row actually being placed) is itself protected — only whether the **target cell's existing occupant** is (§2.4's `is_cell_protected` call sits in `_relocate`'s occupant-found branch only). This mirrors FEAT-041.md §3.4's "visibility, not enforcement" posture for direct user action (a direct move of a class master's own row is allowed; `check_class_master_locks` will flag the resulting gap afterward, visible via `validate()`) while still giving real, textually-grounded teeth to the specific word "protected" for the one thing SPEC.md actually forbids outright: silent, cascading bump-displacement of a lock nobody explicitly touched.

### 2.5 `commit_move_session` / `cancel_move_session`

```python
def commit_move_session(move_session: MoveSession) -> None:
    """SPEC.md §5c / FEAT-044.md §2.5. 'The session cannot be committed
    while any red remains' -- the literal gate. Atomic by construction:
    every stage() call so far lands in one sqlite transaction; commit()
    is a single COMMIT (FEAT-040.md §2.1's own note, reused verbatim)."""
    if move_session.pending_displacement is not None:
        raise ValueError(
            f"Cannot commit: assignment id={move_session.pending_displacement} "
            f"is still displaced (red) -- call resolve_displaced_slot first"
        )
    move_session.session.commit()


def cancel_move_session(move_session: MoveSession) -> None:
    """SPEC.md §5c / FEAT-044.md §2.5. 'cancel_move_session() reverts all
    of it' -- legal at any point in the cascade, red or not."""
    move_session.session.cancel()
```

Commit verb / no independent `validate()` call of its own (FEAT-040.md §2.2's naming convention, cited directly) — `commit_move_session` trusts that the UI has already shown the user `resolve_displaced_slot`'s/`session.validate()`'s output at each step and obtained approval, exactly as `reassign` (FEAT-041.md §3.2) trusts its caller.

### 2.6 Reconciliation with FEAT-040.md §3.2's illustrative sketch

FEAT-040.md §3.2 sketched `resolve_displaced_slot(session, displaced_id, new_day, new_period)`, taking `displaced_id` explicitly. This spec's actual signature (§2.3) drops that parameter — `MoveSession.pending_displacement` already tracks the one-and-only currently-displaced row (§2.1), so naming it again at each call site would be redundant and could theoretically (if a caller passed a wrong id) desync from what the session actually tracks. FEAT-040.md's sketch was explicitly illustrative ("FEAT-044's own spec... owns the cascade-detection logic... this spec only establishes that `PendingSession` is the vehicle") — this refinement does not conflict with anything FEAT-040 actually committed to (the `PendingSession` primitive itself, `stage`/`validate`/`commit`/`cancel`, is used completely unmodified).

### 2.7 Tukra rows are not cascade content

`start_move` rejects a non-`regular` `assignment_id` outright (§2.2); `_relocate`'s occupant lookup filters to `slot_type = 'regular'` only (§2.3) — a tukra row sitting at a would-be target cell is never treated as an occupant to displace. This mirrors FEAT-042.md's own scope line (*"reassign a tukra row directly via preview_reassign/reassign — explicitly out of scope... tukra rows go through fill_tukra/rename_tukra instead"*): tukra slots are deliberately flexible, per-day slack (MY_REQUIREMENTS §D.7), not fixed content a structural cascade should be reasoning about moving or bumping.

---

## 3. Edge Cases

- **Simple swap** (2-cycle: A moves to C's cell, C moves to A's now-vacant cell) — §2.3's "chain terminates naturally" paragraph; no special-casing, `resolve_displaced_slot`'s occupant check on A's vacated cell finds nothing.
- **Longer chain** (A→C displaces C, C→D displaces D, D→(some 4th empty cell) resolves) — same mechanism, repeated; `pending_displacement` is updated once per step, never accumulates a list (there is only ever one outstanding displacement at a time, by construction).
- **Target cell occupied by a class-master-locked row** — `_relocate` raises `LockedCellError` before staging anything for that call; the session's state (including any prior successfully-resolved steps) is untouched by the failed attempt (mirrors FEAT-040.md §4's "a `stage()` failure partway through does not close the session" — here, a failed `_relocate` doesn't even reach `stage()`, so the session isn't touched at all).
- **Target cell occupied by an elective-block row** — same `LockedCellError`, via the same `is_cell_protected` check's second branch.
- **Directly `start_move`-ing a class master's own period-1 row to some other period** — allowed (§2.4's resolved asymmetry); `check_class_master_locks` will report the resulting gap once `validate()`/`commit_move_session` happens, visible, not blocked.
- **`resolve_displaced_slot` called with no pending displacement** — raises `ValueError` (§2.3), a caller-sequencing error.
- **`commit_move_session` called while `pending_displacement` is not `None`** — raises `ValueError` (§2.5), the literal "no red remains" gate.
- **`cancel_move_session` called mid-chain (red still outstanding)** — succeeds unconditionally; every staged move across every step of the chain is rolled back together (`PendingSession.cancel`, FEAT-040.md §2.1), not just the most recent one.
- **A `combined_AB` row as the direct subject of `start_move`** — allowed; its sibling row (the other class-section's half of the pair) is **not** automatically moved alongside it (no hidden fan-out), mirroring FEAT-041.md §3.5's identical resolution for `reassign` on a `combined_AB`/`elective_block` participant. A caller wanting to move both sides issues two cascades (or a future block-aware `move_block`, SPEC.md §5d, out of scope here).
- **A move targeting the exact cell the source row already occupies** (a no-op) — `_relocate`'s occupant lookup excludes the row's own id, finds nothing else there, stages a same-value `UPDATE`, no error.
- **Cross-class-section teacher clash created by a move** (the relocated teacher now double-booked at a *different* class-section's identical day/period) — not detected by this spec's own displacement logic (scoped to one `class_section_id`, §1) — visible via `session.validate()`'s `check_teacher_clashes` result at any point in the cascade, not a blocking condition for this spec's own "red" gate (§2.5's gate is specifically about unresolved intra-cascade displacement).

---

## 4. Acceptance Criteria

**Cascade mechanics:**
- [ ] `start_move` into an empty cell: `pending_displacement` is `None` immediately; `commit_move_session` succeeds with no `resolve_displaced_slot` call needed.
- [ ] `start_move` into an occupied cell: `pending_displacement` equals the occupant's id; `commit_move_session` raises.
- [ ] `resolve_displaced_slot` into an empty cell resolves the chain (`pending_displacement` becomes `None`).
- [ ] `resolve_displaced_slot` into another occupied cell extends the chain (`pending_displacement` updates to the new occupant).
- [ ] A 2-cycle swap (MY_REQUIREMENTS §5's exact scenario, reproduced concretely: 4-B Islamiat period 8→3, displacing 4-B's existing period-3 subject, resolved by sending it to the now-vacant period 8) ends with `pending_displacement is None` and, on commit, both rows land at each other's original cells.
- [ ] A 3+ step chain resolves correctly, and `commit_move_session` succeeds once the final step lands on an empty cell.

**Protection:**
- [ ] Targeting a class-master's period-1 cell raises `LockedCellError`; no row is staged as a result of the failed call (verified: the target cell's occupant is unchanged, and `pending_displacement` is unchanged from before the failed call).
- [ ] Targeting an elective-block cell raises `LockedCellError`, same no-mutation guarantee.
- [ ] Directly `start_move`-ing a class master's own row succeeds (no exception); `check_class_master_locks` reports the resulting gap once committed — proves §2.4's asymmetric resolution concretely.
- [ ] `is_cell_protected` returns `True`/`False` correctly for: a master's P1 cell (any of the 5 days), a non-P1 cell in a mastered class-section, an elective-block-occupied cell, and an ordinary empty cell.

**Commit / cancel discipline:**
- [ ] `commit_move_session` raises while `pending_displacement is not None`; the DB is completely unchanged from before the entire cascade (not just the last step) after the raise.
- [ ] `commit_move_session` succeeds and is durable (fresh-connection check, mirroring FEAT-040.md's own commit-durability criterion) once `pending_displacement is None`.
- [ ] `cancel_move_session` at any point (zero steps, mid-chain, fully resolved but not yet committed) leaves the DB completely unchanged from before `start_move` was ever called.
- [ ] `commit_move_session`/`cancel_move_session` each raise if called on an already-closed session (delegated straight to `PendingSession`, FEAT-040.md §4 — verified here too, not just assumed inherited).

**Scope boundaries:**
- [ ] `start_move` on a `slot_type='tukra'` row raises `ValueError`, no session created.
- [ ] A `combined_AB` row's sibling is unaffected by a cascade that moves only one side of the pair.
- [ ] A cross-class-section teacher clash introduced by a move is visible via `resolve_displaced_slot`'s returned violations but does not block `commit_move_session` on its own (only `pending_displacement` does).

Test naming per CLAUDE.md §5/§6 convention: `test_start_move_into_empty_cell_no_pending_displacement`, `test_start_move_into_occupied_cell_sets_pending_displacement`, `test_resolve_displaced_slot_into_empty_cell_resolves_chain`, `test_resolve_displaced_slot_into_occupied_cell_extends_chain`, `test_two_cycle_swap_resolves_and_commits_correctly`, `test_three_step_chain_resolves_and_commits`, `test_start_move_targeting_master_lock_raises_locked_cell_error_no_mutation`, `test_relocate_targeting_elective_block_raises_locked_cell_error`, `test_direct_start_move_of_master_row_allowed_visibility_not_enforcement`, `test_is_cell_protected_all_four_cases`, `test_commit_move_session_raises_while_red_remains_no_mutation`, `test_commit_move_session_durable_on_fresh_connection`, `test_cancel_move_session_reverts_entire_chain_at_any_point`, `test_commit_or_cancel_on_closed_move_session_raises`, `test_start_move_on_tukra_row_raises`, `test_combined_ab_sibling_unaffected_by_single_side_move`, `test_cross_section_teacher_clash_visible_not_blocking`.

---

## 5. Out-of-Scope

- **Mode B (`auto_resolve_move`, the automatic resolver)** — FEAT-061, P6, explicitly *"build later, optional"* per SPEC.md §5c; reuses this spec's `MoveSession`/`PendingSession` machinery but owns its own search algorithm.
- **`move_block`** (relocating both teachers + both sections of an elective block as one unit) — SPEC.md §5d, a separate, not-yet-specced operation; this spec's protection rule (§2.4) only *refuses* to silently bump an elective-block row, it does not implement the "move it correctly" counterpart.
- **The Flet UI** rendering yellow/red/grey and wiring the cascade's prompts — FEAT-055, P5. This spec provides exactly the data (`touched_ids` via the underlying `PendingSession`, `pending_displacement`, `is_cell_protected`) that UI needs, nothing about rendering it.
- **Cross-class-section teacher-clash detection as a blocking condition** — §1, §4; remains a `validate()`-visible fact, never a `commit_move_session` blocker (only intra-cascade displacement is).
- **Fan-out for `combined_AB`/`elective_block` pairs** — §3, mirroring FEAT-041.md §3.5/FEAT-043.md §5's identical "no hidden fan-out" resolutions.
- **`swap_periods(db, a_id, b_id)`** (SPEC.md §5d) — the simpler, direct pairwise-swap convenience function for when the user already knows exactly what to swap with; a distinct, simpler operation this spec's more general cascade machinery does not replace or implement.

---

## 6. Open Questions

1. **Whether `is_cell_protected`'s master-lock branch should also verify the *occupant's* `teacher_id` actually matches the class master**, rather than treating *any* row (even a wrong-teacher one) at a mastered class-section's period 1 as protected. Resolved as "any row protected regardless of current occupant correctness" (§2.4) — the position itself (period 1, once a master exists) is what CLAUDE.md domain invariant #3 reserves, and a wrong-teacher occupant there is already a `check_class_master_locks` violation in its own right (`VIOLATION_MASTER_LOCK_WRONG_TEACHER`) that a chain-move bumping it away would only compound with a *second*, unrelated displaced-row problem — refusing to touch it at all is the more conservative, defensible default. Revisit only if a real workflow needs to *correct* a wrong-teacher P1 occupant via chain-move specifically (as opposed to `reassign`, which already handles that case per FEAT-041.md §3.4).
2. **Whether a `MoveSession` should support more than one simultaneously-outstanding `pending_displacement`** (branching cascades, e.g. resolving into a cell that somehow needs two rows moved at once). Not supported, and not needed — `slot_type='regular'` cells hold at most one row in a conservation-valid DB (`check_conservation`'s own double-booking check, FEAT-011), so a target cell has at most one occupant to displace at a time; a malformed, already-double-booked DB is out of scope for this spec to reason about specially (§7 of FEAT-030.md's identical "render/operate on whatever's there" posture for pre-existing malformed states would apply if this were ever hit, but no test constructs it deliberately here).

---

## Cross-References to Authoritative Docs

- **CLAUDE.md law 4.3:** transactional preview, atomic commit, full cancel — the law §2.5's commit/cancel behavior fulfills, inherited directly from `PendingSession` (FEAT-040).
- **CLAUDE.md law 4.6:** assignment grain is (teacher × day × period) — the reason a "move" only ever changes `day`/`period`, never `class_section_id`/`teacher_id`/`subject_id` (§1).
- **CLAUDE.md law 4.7:** errors are values, not surprises — the reason sequencing mistakes (`resolve_displaced_slot` with nothing pending) raise `ValueError`, while `LockedCellError` (a `ValueError` subclass) is used specifically for the one case SPEC.md calls a hard refusal, not a soft violation.
- **CLAUDE.md domain invariant #3:** "A class master holds period 1 on all 5 days" — the literal rule `is_cell_protected`'s first branch encodes.
- **`docs/specs/FEAT-040.md` §2.1, §2.2, §3.2, §4:** `PendingSession`'s `stage`/`validate`/`commit`/`cancel` contract, used unmodified; §3.2's illustrative sketch, reconciled in §2.6; the "failure partway doesn't close the session" edge case this spec's own `LockedCellError` path relies on.
- **`docs/specs/FEAT-041.md` §3.4, §3.5:** the "visibility not enforcement for direct action" posture §2.4 partially adopts (with the stated, deliberate asymmetry for bump-displacement), and the "no hidden fan-out for combined_AB/elective_block" precedent §3/§5 cite directly.
- **`docs/specs/FEAT-042.md` §2.7 (cross-referenced as its own §2.7-equivalent scope line):** the "tukra rows are out of scope for this structural operation" resolution, mirrored in §2.7 here.
- **SPEC.md §5c:** the authoritative Mode A description this entire spec elaborates, quoted in full in §1.
- **MY_REQUIREMENTS.md §5:** the original, concrete "4th-B Islamiat period 8→3" scenario this spec's cascade mechanics are built to resolve exactly as described.
- **FEATURES_BACKLOG.md FEAT-044 entry:** the authoritative scope line and dependency graph this spec sits inside.

---

**End of FEAT-044 Spec**
