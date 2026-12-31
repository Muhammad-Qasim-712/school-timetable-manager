# FEAT-040 — Transactional Preview Core

**Phase:** P4 (Mutations — foundation for all of P4)
**Feature:** FEAT-040 (`PendingSession`, `open_pending_session`, the `preview_*`/commit-verb convention)
**Upstream deps:** FEAT-016 (`run_all_validations`, P1, shipped).
**Downstream gates:** FEAT-041 (subject-change preview, already drafted against an *assumed* version of this contract — see §2's reconciliation note), FEAT-042 (tukra ops), FEAT-043 (split-regular builder), FEAT-044 (chain-of-clashes move — the primary motivator for a genuinely stateful, multi-step session, §3.2), FEAT-045 (teacher lifecycle). All five list `Upstream: FEAT-040`.

Drafted and self-hardened without a separate multi-turn CLARIFY interview, matching FEAT-030/031/041's precedent. **Reconciliation note:** `docs/specs/FEAT-041.md` §2 was drafted before this spec existed and defined a minimal "assumed FEAT-040 contract" (raw `db.execute`/`db.commit()`/`db.rollback()` discipline) grounded in the same fact this spec starts from (§1 below). This spec satisfies that assumed contract exactly (§2.3 confirms the reconciliation point-by-point) and additionally provides the stateful `PendingSession` FEAT-044's multi-step cascade genuinely needs — FEAT-041.md's own text anticipated this ("if FEAT-040... introduces a richer abstraction... only their internal implementation would adapt") and requires no edit.

---

## 1. Goal

FEATURES_BACKLOG.md's FEAT-040 entry: *"Pending-session model + `preview_*` pattern: compute effect in memory → return violations → commit only on approval; cancel reverts."* (Req 4, 5 (safety), A.) SPEC.md §5 preamble: *"Every operation runs through a transactional preview: compute the full effect in memory, show it... and only write to the DB when the user approves. Cancel = nothing changed."* CLAUDE.md law 4.3: *"Every mutation goes through transactional preview... No function both computes AND commits silently. Cancel must leave the DB untouched."*

**The grounding fact, already established while drafting FEAT-041 (its §2):** every `check_*` function and `run_all_validations` reads straight from `db.Connection` via SQL, with no in-memory-overlay parameter. There is therefore no in-memory data structure to "compute the effect" in — the only way to get real validation results for a *hypothetical* change is to make the change temporarily real, inside an uncommitted SQL transaction, on the same connection, then commit or roll back. This spec is what turns that fact into the one shared, reusable primitive every P4/P5 mutation feature builds on, instead of five slightly-different from-scratch reimplementations.

**The one genuinely new problem this spec solves that FEAT-041 didn't have to.** `preview_reassign` is a single function call: stage, validate, return, always roll back — the whole "session" lives and dies inside one Python call. FEAT-044's chain-of-clashes move (SPEC.md §5c Mode A) is not: `start_move` opens a cascade, the UI prompts the user for where each displaced assignment should go, each answer stages another change, and only `commit_move_session`/`cancel_move_session` — called an arbitrary number of UI round-trips later — closes it. That requires a transaction to stay open *across multiple separate function calls*, which requires a session to be a real object the caller holds onto, not a local variable inside one function.

---

## 2. The `PendingSession` primitive

### 2.1 Definition

```python
# timetable/operations.py

@dataclass
class PendingSession:
    """FEAT-040.md §2. Wraps one open, uncommitted SQL transaction on db.
    Tracks every assignment_id touched so far (order preserved, duplicates
    kept) for cancel/highlight purposes (SPEC.md §5c's yellow/red/grey
    cell states are a UI-layer concern, FEAT-055 -- this list is the data
    a highlighter would consume, not a UI feature itself). Exactly one
    PendingSession may be open per connection at a time (CLAUDE.md §1:
    single-user, single-connection desktop app) -- enforced by
    open_pending_session, §2.2."""

    db: sqlite3.Connection
    touched_ids: list[int] = field(default_factory=list)
    _closed: bool = False

    def stage(self, assignment_id: int, **fields) -> None:
        """Apply fields to the assignments row identified by
        assignment_id, inside this session's still-open transaction. No
        field-name allowlist here -- which fields are legal to change is
        each calling feature's own concern (FEAT-041's
        _REASSIGN_LEGAL_FIELDS, FEAT-042/043/044's own equivalents), not
        this shared primitive's. Raises ValueError if the session is
        already closed or if assignment_id does not exist; neither error
        closes the session (§4 -- a caller mid-cascade must still be able
        to cancel everything staged so far)."""
        if self._closed:
            raise ValueError("Cannot stage on a closed PendingSession")
        row = self.db.execute(
            "SELECT id FROM assignments WHERE id = ?", (assignment_id,)
        ).fetchone()
        if row is None:
            raise ValueError(f"No assignment with id={assignment_id}")
        if fields:
            set_clause = ", ".join(f"{name} = ?" for name in fields)
            self.db.execute(
                f"UPDATE assignments SET {set_clause} WHERE id = ?",
                (*fields.values(), assignment_id),
            )
        self.touched_ids.append(assignment_id)

    def validate(self) -> list[Violation]:
        """Runs the full, real validation suite against the session's
        current staged state. Callable any number of times, in any
        interleaving with stage() -- does not close the session, does not
        commit or roll back."""
        if self._closed:
            raise ValueError("Cannot validate a closed PendingSession")
        return run_all_validations(self.db)

    def commit(self) -> None:
        """Writes every staged change atomically -- a single sqlite
        COMMIT is inherently all-or-nothing, so 'atomic commit' (SPEC.md
        §5c) requires no extra bookkeeping beyond calling it once, after
        every stage() call for this session. Closes the session; a
        second commit()/cancel() raises ValueError (§4)."""
        if self._closed:
            raise ValueError("Cannot commit a closed PendingSession")
        self.db.commit()
        self._closed = True

    def cancel(self) -> None:
        """Rolls back every staged change, regardless of how many stage()
        calls happened or whether any raised partway through -- 'cancel
        reverts' (backlog) / 'cancel must leave the DB untouched'
        (CLAUDE.md law 4.3). Closes the session; a second commit()/
        cancel() raises ValueError (§4)."""
        if self._closed:
            raise ValueError("Cannot cancel a closed PendingSession")
        self.db.rollback()
        self._closed = True


def open_pending_session(db: sqlite3.Connection) -> PendingSession:
    """FEAT-040.md §2.2. The only way to obtain a PendingSession. Does
    not itself issue any SQL -- the implicit transaction starts on the
    first stage() call's UPDATE, per sqlite3's default isolation_level
    behavior (§2.3). Enforcing 'one session per connection' is deferred
    to a documented usage rule (§4), not a runtime registry -- see §7
    Open Question 1 for why."""
    return PendingSession(db=db)
```

### 2.2 The `preview_*` / commit-verb naming convention — canonical statement

Every P4 mutation feature (FEAT-041 through FEAT-045, and FEAT-061 later) follows exactly one of two shapes, stated here once so downstream specs cite it instead of re-deriving it (mirroring how FEAT-030 cited FEAT-020's row-set/ordering resolutions rather than re-litigating them):

- **A `preview_*` function** (`preview_reassign`, and by the same pattern any future `preview_*`): opens a session, stages one or more changes, calls `.validate()`, then calls `.cancel()` unconditionally before returning the violations — **never** calls `.commit()`, regardless of the result. This is what "compute the full effect in memory" (CLAUDE.md law 4.3) means mechanically: the effect is computed by making it briefly, actually true inside a transaction that is then always undone.
- **A commit verb** (`reassign`, `fill_tukra`, `commit_move_session`, `reassign_all`, ...): opens a session, stages the identical change(s) a matching preview would have staged, then calls `.commit()` — **never** calls `.validate()` on its own (FEAT-041.md §3.2's "does not re-validate" resolution generalizes to every commit verb: computing violations is the corresponding `preview_*`'s job; the commit verb is a pure write, trusting that the caller already showed the user a preview and got approval).

A function is never both — CLAUDE.md law 4.3's "No function both computes AND commits silently" restated as a structural rule: a function calls exactly one of `.commit()`/`.cancel()`, never neither, never both, never conditionally choosing between them based on the validation result (that decision belongs to the UI/caller, not the mutation function — CLAUDE.md law 4.2).

### 2.3 Reconciliation with FEAT-041.md §2's assumed contract

FEAT-041.md §2 assumed: implicit-transaction-on-UPDATE (confirmed, §2.1's `stage()` relies on exactly this), `db.rollback()` used unconditionally by every preview (confirmed, §2.2), `db.commit()` reserved exclusively for commit verbs (confirmed), no other code path left open (confirmed — nothing in this spec opens a second implicit transaction). **`preview_reassign`/`reassign`, as already drafted in FEAT-041.md §3.1/§3.2, remain correct as written** — they use raw `db.execute`/`db.rollback()`/`db.commit()` directly rather than an explicit `PendingSession` instance, which is a legal, equivalent implementation of the same discipline (a `PendingSession` wrapping a single `stage()` + `validate()` + `cancel()` call sequence, inlined). No edit to FEAT-041.md is required. Future revision of FEAT-041's implementation to route through `PendingSession` explicitly (for consistency with FEAT-042 onward) is a non-behavioral refactor, not a spec change — noted here, not mandated.

---

## 3. Functional Requirements

### 3.1 Single-shot preview (the FEAT-041/042/043 shape)

```python
def preview_example(db: sqlite3.Connection, assignment_id: int, **changes) -> list[Violation]:
    session = open_pending_session(db)
    session.stage(assignment_id, **changes)
    violations = session.validate()
    session.cancel()
    return violations
```

This is the pattern every single-shot `preview_*` in FEAT-041/042/043 follows (or, equivalently and just as correctly, the raw inlined form FEAT-041.md §3.1 already uses).

### 3.2 Multi-step cascade (the FEAT-044 shape) — the primitive's real payoff

```python
def start_move(db, assignment_id, target_day, target_period) -> PendingSession:
    session = open_pending_session(db)
    session.stage(assignment_id, day=target_day, period=target_period)
    return session  # caller (UI) holds this across however many prompts the cascade needs

# ... zero or more later calls, each from a fresh UI round-trip:
def resolve_displaced_slot(session: PendingSession, displaced_id: int, new_day: int, new_period: int) -> list[Violation]:
    session.stage(displaced_id, day=new_day, period=new_period)
    return session.validate()

def commit_move_session(session: PendingSession) -> None:
    session.commit()

def cancel_move_session(session: PendingSession) -> None:
    session.cancel()
```

FEAT-044's own spec (not yet drafted) owns the cascade-detection logic (finding what's displaced, which cells are locked per SPEC.md §5c's "grey-lock" state, the "cannot commit while any red remains" gate) — this spec only establishes that `PendingSession` is the vehicle: one transaction, held open across as many `stage()` calls as the cascade needs, `touched_ids` giving the UI layer the ordered list of everything changed so far for yellow-highlighting, closed exactly once by `commit()` or `cancel()`.

### 3.3 What this spec deliberately does not provide

No `assignment_id`-legality checking, no field-name allowlists, no cascade/displacement-detection logic, no highlighting/color state (yellow/red/grey are FEAT-055 UI concerns rendered from `touched_ids` + `validate()`'s output, not stored here) — `PendingSession` is intentionally the thinnest primitive that satisfies §1's grounding fact and §2.2's naming convention, per CLAUDE.md's "don't design for hypothetical future requirements" and "small, single-purpose" function guidance. Every domain-specific rule belongs in the feature that calls `PendingSession`, not in it.

---

## 4. Edge Cases

- **A second `open_pending_session(db)` call while one session on the same connection is still open (not yet committed/cancelled).** Not defended against by a runtime registry (§7 Open Question 1) — SQLite itself would raise `sqlite3.OperationalError` on the first conflicting `UPDATE`/further transaction control if this were ever actually attempted (a single connection can only have one open transaction), so an incorrect caller gets a loud, real error from the DB layer rather than silent corruption; this spec does not add a redundant application-level guard for a single-user, single-threaded desktop app (CLAUDE.md §1) where this can only happen from a genuine caller bug.
- **`stage()` raising `ValueError` (bad `assignment_id`) partway through a multi-step session.** Does not close the session (§2.1) — every change staged *before* the failing call remains in the open transaction, and the session remains cancellable. This is deliberate: a chain-move that fails to resolve its Nth displaced slot must still be able to `cancel()` and revert everything from steps 1..N-1, not be left in a stuck, half-open, uncancellable state.
- **`commit()` or `cancel()` called twice, or `cancel()` after `commit()` (or vice versa).** Raises `ValueError` on the second call (§2.1's `_closed` guard) — a caller/programmer error (CLAUDE.md law 4.7), not a timetable problem.
- **`stage()`/`validate()` called after the session is closed.** Raises `ValueError` for the same reason.
- **`stage(assignment_id)` with no `**fields` at all.** Legal no-op UPDATE-skip (mirrors FEAT-041.md §3.3's `_apply_reassign_changes` "empty changes is a legal no-op" resolution) — still appends to `touched_ids`, since the caller explicitly named this row as part of the session even if nothing on it changed.
- **Process crash / unexpected termination while a session is open.** Out of scope to handle specially — SQLite's own crash recovery already guarantees an uncommitted transaction is never durably applied (nothing was fsynced as committed), so the DB is left exactly as if `cancel()` had been called, with no code in this spec needed to guarantee it.
- **`validate()` called zero times before `commit()`.** Legal — nothing requires a session to be previewed before being committed at the `PendingSession` level; that discipline (a commit verb never calling `.validate()` on its own, per §2.2) is enforced by convention in each calling feature, not by `PendingSession` refusing an un-previewed commit.

---

## 5. Acceptance Criteria

**Core mechanics:**
- [ ] `open_pending_session(db)` returns a `PendingSession` with an empty `touched_ids` and issues no SQL by itself (verified via a query-count check before/after the call).
- [ ] `stage()` updates exactly the named fields on exactly the named row; fields not passed are untouched.
- [ ] `stage()` appends `assignment_id` to `touched_ids`, including on repeat calls for the same id (duplicates kept, order preserved).
- [ ] `stage()` on a nonexistent `assignment_id` raises `ValueError` and performs no `UPDATE`.
- [ ] `validate()` returns the same `list[Violation]` `run_all_validations(db)` would return against the connection's current (possibly staged, uncommitted) state.

**Commit/cancel discipline (CLAUDE.md law 4.3 — the central guarantee):**
- [ ] `commit()` makes every staged change durable — a *fresh, separate connection* re-opened against the same on-disk DB file sees the change (proves real commit, not merely "the same connection sees it," which uncommitted state also satisfies).
- [ ] `cancel()` leaves the DB completely unchanged — a fresh `SELECT` (same connection, post-rollback) of every touched row returns pre-session values.
- [ ] A multi-`stage()` session's `cancel()` reverts **all** staged changes, not just the most recent one (the direct, minimal proof of "atomic... full revert," SPEC.md §5c).
- [ ] `commit()`/`cancel()` each raise `ValueError` if called on an already-closed session (either order: commit-then-commit, commit-then-cancel, cancel-then-cancel, cancel-then-commit — four cases).
- [ ] `stage()`/`validate()` each raise `ValueError` if called on an already-closed session.

**Edge cases (§4):**
- [ ] A `stage()` failure (bad id) partway through a multi-step session does not close the session — a subsequent `cancel()` still succeeds and reverts the earlier, successfully-staged changes.
- [ ] `stage(assignment_id)` with no fields is a legal no-op that still records the id in `touched_ids`.

**Round-trip (CLAUDE.md §6's explicit mandate, at the primitive level — each downstream feature adds its own domain-specific round-trip test on top):**
- [ ] Stage → validate → commit → re-run `run_all_validations` independently on a fresh connection → result matches what `validate()` reported before commit.
- [ ] Stage → validate → cancel → re-run `run_all_validations` → result matches the state from *before* the session ever opened (proves cancel is a true no-op end-to-end, not just "the rows look unchanged").

Test naming per CLAUDE.md §5/§6 convention: `test_open_pending_session_returns_empty_session_no_sql_issued`, `test_stage_updates_only_named_fields`, `test_stage_appends_to_touched_ids_with_duplicates`, `test_stage_unknown_assignment_id_raises_no_mutation`, `test_validate_matches_run_all_validations_on_staged_state`, `test_commit_is_durable_on_fresh_connection`, `test_cancel_leaves_db_completely_unchanged`, `test_cancel_reverts_all_staged_changes_in_multi_step_session`, `test_commit_or_cancel_twice_raises_valueerror`, `test_stage_or_validate_after_close_raises_valueerror`, `test_stage_failure_partway_does_not_close_session`, `test_stage_with_no_fields_is_legal_noop`, `test_round_trip_commit_matches_pre_commit_validation`, `test_round_trip_cancel_matches_pre_session_state`.

---

## 6. Out-of-Scope

- **Any domain-specific mutation logic** — what fields are legal to change, cascade/displacement detection, tukra day-split semantics, teacher-lifecycle orphaning — all FEAT-041/042/043/044/045's own concern (§3.3).
- **UI rendering of session state** (yellow/red/grey highlighting, Apply/Cancel buttons) — FEAT-052 (cell edit), FEAT-055 (chain-move UI), both P5.
- **A runtime "one session per connection" guard** — §4's first bullet; deferred to SQLite's own transaction-conflict error plus caller discipline.
- **Any P1 validation logic itself** — `run_all_validations`/`check_*`, already shipped (FEAT-016), used here unmodified.

---

## 7. Open Questions

1. **Whether `open_pending_session` should enforce "one session per connection" at the application level** (e.g. a module-level flag, or storing the open session on the connection object) rather than relying on SQLite's own transaction-conflict behavior. Resolved against for now (§4) — this is a single-user, single-threaded desktop app where a second concurrent session can only arise from a genuine caller bug, and SQLite already errors loudly in that case; revisit only if a real bug report shows the SQLite-level error is too confusing to debug in practice.
2. **Whether `PendingSession` should expose a context-manager protocol** (`with open_pending_session(db) as session:`, auto-cancelling on an unhandled exception) for ergonomic safety. Resolved against for now (YAGNI) — every call site drafted so far (FEAT-041's inlined form, §3.1/§3.2 here) already calls `cancel()`/`commit()` explicitly and unconditionally in its own control flow; add this only if a real call site is found leaking an open transaction on an exception path.
3. **Whether FEAT-041's `preview_reassign`/`reassign` should be refactored to route through `PendingSession` explicitly**, for consistency with FEAT-042 onward. Noted in §2.3 as a non-behavioral improvement, not required by this spec.

---

## Cross-References to Authoritative Docs

- **CLAUDE.md law 4.1:** single source of truth — the reason §1 rejects an in-memory validation engine in favor of a real, rolled-back transaction.
- **CLAUDE.md law 4.2:** pure core, thin UI — the reason `PendingSession` carries no UI/highlighting state, and the reason commit verbs don't decide preview-vs-commit for themselves (§2.2).
- **CLAUDE.md law 4.3:** transactional preview — the law this entire spec exists to satisfy mechanically; §5's commit/cancel acceptance criteria are its direct, concrete proof.
- **CLAUDE.md law 4.7:** errors are values, not surprises — the reason double-close/bad-id cases raise `ValueError` (programmer errors) rather than being folded into `Violation` results.
- **CLAUDE.md §6:** "every mutation gets a round-trip test... assert it commits atomically and that cancel reverts fully" — directly satisfied by §5's round-trip criteria at the primitive level.
- **`timetable/validation.py`:** every `check_*` function's `(db) -> list[Violation]` signature and `run_all_validations` (FEAT-016) — the grounding fact behind §1's entire resolution.
- **`timetable/db.py`:** `init_db`'s `sqlite3.connect(db_path)` call with default `isolation_level`, confirming the implicit-transaction behavior `stage()` relies on.
- **`docs/specs/FEAT-041.md` §2, §3.1–§3.3:** the already-drafted, assumed version of this contract; §2.3 above is the point-by-point reconciliation.
- **SPEC.md §5 (preamble), §5c:** the transactional-preview law in plain language, and the Mode-A chain-move cascade description that motivates §3.2's multi-step session shape.
- **FEATURES_BACKLOG.md FEAT-040/041/042/043/044/045 entries:** the authoritative scope lines and dependency graph this spec sits inside.
- **`docs/specs/FEAT-030.md`:** the spec-skeleton and self-hardening precedent this document mirrors.

---

**End of FEAT-040 Spec**
