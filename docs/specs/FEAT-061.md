# FEAT-061 — Chain-Move Mode B (Automatic Resolver)

**Phase:** P6 (Solver — optional, "build last")
**Feature:** FEAT-061 (`auto_resolve_move`)
**Upstream deps:** FEAT-044 (chain-move core — Mode B answers the exact same question Mode A's guided cascade does, just without asking the user each step), FEAT-060 (the CP-SAT modeling techniques this spec reuses).
**Downstream gates:** none — this is the last solver feature; FEAT-055's chain-move UI (already specced) gets an "auto-resolve" button wired to this once it exists, a small addition to an already-drafted screen, not a new spec.

FEATURES_BACKLOG.md attaches an explicit note to this feature that this spec deliberately does not override: *"(Note: research the auto-resolver approach — CP-SAT vs bounded graph search vs Kempe-chain swap — before implementing FEAT-061.)"* §1.1 below reconciles that open research question against SPEC.md's own more specific architectural commitment, rather than picking one and pretending the other doesn't exist.

Drafted and self-hardened without a separate multi-turn CLARIFY interview, matching every prior spec's precedent.

---

## 1. Goal

FEATURES_BACKLOG.md's FEAT-061 entry: *"`auto_resolve_move` — shortest valid chain via solver/bounded search; returns highlighted plan to approve."* (Req 5.) Functional goals: *"Proposes zero-violation resolution plan. Approve/reject; atomic commit."* SPEC.md §5c (Mode B): *"`auto_resolve_move(db, assignment_id, target_day, target_period)` searches for the shortest chain of moves that ends with zero violations, respecting all hard constraints... Returns the complete proposed plan as a highlighted preview; user approves or rejects in one click. Same atomic commit + full highlight as Mode A."* §9: *"The same solver core powers chain-move Mode B (auto-resolver) by fixing all cells except the displaced ones and solving the remainder."*

### 1.1 Reconciling the backlog's "research needed" note with SPEC.md's specific commitment

SPEC.md §9 is unambiguous that Mode B reuses the *same solver core* as FEAT-060's CP-SAT model — a specific architectural decision, not left open. FEATURES_BACKLOG.md's parenthetical note (CP-SAT vs. bounded graph search vs. Kempe-chain swap) reads as the *reason* SPEC.md's authors settled on that reuse rather than building a bespoke search algorithm: a general CP solver already handles arbitrary hard-constraint combinations correctly by construction, where a hand-rolled bounded search or Kempe-chain swap would need its own from-scratch correctness argument for every constraint type FEAT-060 already enumerates (clash, capacity, master locks, elective coupling, AB coverage). Per CLAUDE.md's own conflict-resolution rule (*"When this file and SPEC.md ever conflict, SPEC.md wins for what to build"*), **this spec follows SPEC.md's CP-SAT-reuse commitment as the resolved design**, while still treating the backlog's note honestly: §6 keeps "should a lighter, purpose-built search ever replace this if CP-SAT proves too slow for interactive use" as a genuinely open, unresolved question, not settled by this spec, exactly matching the backlog's own framing.

### 1.2 "Shortest chain" as a CP-SAT objective, not a separate search algorithm

**The one genuine design contribution this spec makes:** SPEC.md's "shortest chain of moves" is achievable *within* the same CP-SAT model FEAT-060 already defines, without a second, different algorithm — by adding a soft objective that **maximizes the number of existing rows that keep their current `(day, period)`**, which is mathematically identical to minimizing the number of rows that move. A feasible, zero-violation solution that changes the fewest cells *is* the shortest chain SPEC.md describes; CP-SAT's own optimization pass finds it directly, rather than a bespoke shortest-path/graph-search structure layered on top.

---

## 2. Functional Requirements

### 2.1 `auto_resolve_move(db, assignment_id, target_day, target_period, time_limit_seconds=30) -> AutoResolveResult`

```python
@dataclass
class AutoResolveResult:
    feasible: bool
    proposed_moves: list[tuple[int, int, int]]  # (assignment_id, new_day, new_period) -- only rows that actually move
    solver_status: str


def auto_resolve_move(
    db: sqlite3.Connection, assignment_id: int, target_day: int, target_period: int, time_limit_seconds: int = 30
) -> AutoResolveResult:
    """SPEC.md §5c / FEAT-061.md §2.1. Scoped identically to FEAT-044's
    guided cascade -- one class_section_id's own grid (FEAT-044.md §1) --
    not the whole timetable. Every existing assignments row in that
    class_section_id becomes a fixed (teacher, subject) 'item' that
    needs exactly one (day, period) home somewhere in that section's own
    5-day, capacity+extras-period grid; assignment_id's own item is
    hard-pinned to (target_day, target_period) (the user's actual
    request); every other item is free to move but the objective (§1.2)
    rewards leaving it exactly where it already is. Unlike
    generate_timetable (FEAT-060), this never changes WHO teaches WHAT --
    only WHEN -- so it is not literally a RosterEntry/generate_timetable
    call; it reuses FEAT-060's modeling *techniques* (boolean indicators,
    no-clash/no-double-book constraints, fixed-cell exclusion for
    class-master/elective rows outside this class_section_id, ≤-target
    per teacher) at a different item granularity (existing individual
    rows being reshuffled within one section's week, not a whole-week
    curriculum being scheduled from scratch)."""
```

**The whole week (all 5 days), not just the day(s) named in the request, is included in the free-variable set.** Freeing more than the strict minimum costs nothing at this problem size (one class-section's own week is at most 7 periods × 5 days = 35 cells, comfortably small for CP-SAT) and removes any risk of an artificially narrow scope preventing a real solution from being found — the "shortest chain" objective (§1.2) still naturally produces a minimal-looking plan regardless, since every cell that doesn't need to move contributes to the objective by staying put.

**Teacher-clash checking against rows *outside* this `class_section_id`** falls out of the model the same way FEAT-060's does: each item's teacher's busy `(day, period)` set includes every fixed row anywhere in the database for that teacher (their other classes that week), not only rows within the section being reshuffled — nothing in this spec's own constraints is scoped more narrowly than that.

### 2.2 Applying the result

`AutoResolveResult.proposed_moves` is a plan, not a commit (SPEC.md: *"Returns the complete proposed plan as a highlighted preview; user approves or rejects in one click"*). Approval applies it through the **same `MoveSession`/`PendingSession` machinery Mode A uses** (FEAT-044.md §2.1) — `open_pending_session`, `stage` each proposed `(assignment_id, new_day, new_period)`, then `commit_move_session`-equivalent commit; rejection is a plain `cancel_move_session`-equivalent rollback (or, since nothing was ever staged for a merely-*proposed*, not-yet-applied plan, simply discarding the `AutoResolveResult` — no DB interaction happened at all during the solve itself, mirroring `generate_timetable`'s identical "propose, never write" posture, FEAT-060.md §2.6). This reuses FEAT-044's own atomic-commit/full-highlight guarantee (SPEC.md: *"Same atomic commit + full highlight as Mode A"*) rather than building a second commit path.

### 2.3 Infeasibility

If no zero-violation arrangement exists at all (every candidate placement for `assignment_id` or some displaced item is genuinely exhausted — e.g. the target teacher is already fully booked every remaining open period that section has), `AutoResolveResult.feasible == False`, `proposed_moves == []`. The user falls back to Mode A's guided cascade (FEAT-044) to attempt a partial, hand-steered resolution, or accepts that the requested move isn't currently possible without a different, larger change (removing a different commitment first, raising a target, etc.) — this spec does not attempt a "best effort, still some violations" fallback plan, matching SPEC.md's own "zero violations" framing as the only kind of plan this function returns.

---

## 3. Edge Cases

- **`target_day`/`target_period` already empty** (no displacement needed at all) — the trivial, always-feasible case: `proposed_moves` contains exactly one entry (`assignment_id` itself), everything else stays put (the objective already prefers this, no special-casing required).
- **A protected cell (class-master P1, elective block) blocking every candidate path** — protected cells are never part of the free-variable set at all (§2.1, mirroring FEAT-044.md §2.4's identical exclusion), so the solver simply never considers moving one; if the *only* way to resolve the request would require displacing a lock, the result is correctly `feasible=False`, not a plan that silently violates protection.
- **A `combined_AB` item** — its class-section's own row is one "item" among others in the model; nothing in this spec's scope automatically keeps a `combined_AB` pair's *other* class-section in sync (that pairing lives in a *different* `class_section_id`'s own grid, outside this call's scope, FEAT-044.md §3's identical "no hidden fan-out" precedent) — a caller wanting both sides resolved together runs `auto_resolve_move` (or Mode A) for the other section separately.
- **A request whose "shortest chain" is the empty chain plus a genuinely large rearrangement is also technically feasible** — the objective (§1.2) always prefers the smaller one; CP-SAT's optimization pass, not a length-bounded search cutoff, is what guarantees minimality here, and the model has no reason to prefer a needlessly large plan over a smaller feasible one it also found.
- **`time_limit_seconds` reached without a definitively optimal answer** — `feasible`/`solver_status` reflect CP-SAT's own honest state (a `FEASIBLE`-but-not-`OPTIMAL` result may still be a valid, zero-violation plan, just not provably the *shortest* one) — the plan itself is still safe to offer to the user (it satisfies every hard constraint regardless of whether it's provably minimal), but `solver_status` is surfaced rather than silently normalized to "done," so a caller/UI can decide whether to show "found a resolution" vs. "found *the shortest* resolution."

---

## 4. Acceptance Criteria

- [ ] A simple 2-cycle swap (the exact MY_REQUIREMENTS §5 scenario FEAT-044.md §4 already covers manually) is solved automatically, and the returned plan is the 2-move swap, not a larger, needlessly disruptive rearrangement.
- [ ] A request needing a genuine 3+ step chain is solved, and every one of the resulting `proposed_moves`, once applied, leaves `run_all_validations` reporting zero violations for that class-section's week.
- [ ] A request blocked only by a protected cell returns `feasible=False`.
- [ ] A trivially-empty-target request returns a 1-entry plan (`assignment_id` only).
- [ ] An objectively infeasible request (the target teacher fully booked every remaining period) returns `feasible=False`, `proposed_moves=[]`.
- [ ] The solver never proposes moving a class-master-locked or elective-block row (verified: neither ever appears as a key in `proposed_moves`, across every fixture above).
- [ ] Applying a returned plan through `PendingSession`/`commit_move_session` (§2.2) is atomic and durable, mirroring FEAT-044.md's own identical commit-durability criterion.

Test naming per CLAUDE.md §5/§6 convention: `test_auto_resolve_move_two_cycle_swap_finds_minimal_plan`, `test_auto_resolve_move_three_step_chain_zero_violations_after_apply`, `test_auto_resolve_move_blocked_by_protected_cell_infeasible`, `test_auto_resolve_move_empty_target_trivial_plan`, `test_auto_resolve_move_fully_booked_teacher_infeasible`, `test_auto_resolve_move_never_proposes_moving_locked_or_block_rows`, `test_auto_resolve_move_applied_plan_atomic_and_durable`.

---

## 5. Out-of-Scope

- **Any UI** for triggering Mode B or reviewing/approving its plan — the "auto-resolve" addition to FEAT-055's already-specced chain-move screen, not a new spec of its own.
- **A bespoke bounded graph-search or Kempe-chain-swap implementation** — §1.1's resolved decision to follow SPEC.md's CP-SAT-reuse commitment; not built here, though not permanently foreclosed either (§6).
- **Changing WHO teaches WHAT** — §2.1; this function only ever relocates existing (teacher, subject, class) items in time, never reassigns them to a different teacher or subject.
- **Cross-class-section `combined_AB`/elective synchronization** — §3; each call is scoped to one `class_section_id`.
- **`generate_timetable`'s own curriculum/roster concerns (FEAT-060 §1.2)** — irrelevant here since no new curriculum content is ever introduced by a move.

---

## 6. Open Questions

1. **Whether CP-SAT's per-call latency is actually acceptable for an interactive "click a button, get an instant plan" UX**, or whether a lighter, purpose-built search (the backlog's own alternatives — bounded graph search, Kempe-chain swap) would feel more responsive for the common, usually-small cases (a 2–3 step chain). Explicitly not resolved by this spec (§1.1) — this is the backlog's own flagged research question, restated rather than answered; a reasonable next step, if this ever becomes a real, measured problem, is benchmarking CP-SAT's actual solve time on real class-section-sized models (≤35 cells) before investing in a second algorithm.
2. **Whether `time_limit_seconds`'s default (30s) is well-tuned** for a problem this small, or unnecessarily generous/stingy. Not resolved here — a class-section-scoped model is tiny enough that real solve times are likely a small fraction of this; the default is a conservative starting point, not a benchmarked value.

---

## Cross-References to Authoritative Docs

- **CLAUDE.md's SPEC.md-wins-for-what-to-build rule:** the basis for §1.1's reconciliation between the backlog's open research note and SPEC.md's specific CP-SAT-reuse commitment.
- **CLAUDE.md law 4.1, 4.3:** single source of truth / transactional preview — the reasons a proposed plan is never written except through the ordinary `PendingSession` commit path (§2.2), mirroring FEAT-060.md §2.6's identical posture.
- **`docs/specs/FEAT-044.md` §1, §2.1, §2.4, §3:** the exact class-section-scoping, protected-cell exclusion, and "no hidden fan-out" precedents this spec reuses rather than re-deriving.
- **`docs/specs/FEAT-060.md` §2.3, §2.4, §2.6:** the CP-SAT modeling techniques (boolean indicators, fixed-cell exclusion, propose-don't-write posture) this spec reuses at a different item granularity, explained explicitly in §2.1.
- **SPEC.md §5c (Mode B), §9:** the authoritative description this spec elaborates, including the literal "same solver core" claim §1.2 makes concrete.
- **FEATURES_BACKLOG.md FEAT-061 entry, including its research note:** the authoritative scope line and the open question this spec explicitly does not override, only reconciles against SPEC.md's more specific commitment.

---

**End of FEAT-061 Spec**
