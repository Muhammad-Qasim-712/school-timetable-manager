# FEAT-060 — OR-Tools Timetable Generation

**Phase:** P6 (Solver — optional, explicitly "build last": *"P6 (solver) is an enhancement, not a blocker for v1"*, FEATURES_BACKLOG.md's own dependency summary)
**Feature:** FEAT-060 (`generate_timetable`, the shared CP-SAT core also reused by FEAT-061's Mode B)
**Upstream deps:** FEAT-016 (`run_all_validations` — the solver's output is proposed, then verified through the exact same validator every hand-built timetable is, never trusted on faith).
**Downstream gates:** FEAT-061 (chain-move Mode B / auto-resolver) reuses this spec's CP-SAT core with a much smaller "fix everything except the displaced cells" variable set.

Drafted and self-hardened without a separate multi-turn CLARIFY interview, matching every prior spec's precedent. **This spec surfaces one genuine, load-bearing finding rather than papering over it with an invented assumption** (§2.1) — consistent with CLAUDE.md's own instruction: *"If a task seems to need [a dependency the current design doesn't have], stop and flag it — it probably means the requirement was misread."*

---

## 1. Goal

FEATURES_BACKLOG.md's FEAT-060 entry: *"CP model with hard constraints (no clash, no vacancy, ≤ target, master P1 pins, elective coupling, AB coverage); emits a conflict-free draft."* (Req 1, 3, 5.) SPEC.md §9: *"Variables per (class-section, day, period) → teacher+subject. Hard constraints: no teacher clash; no vacancy; each teacher ≤ target; class-master period-1 pins (all 5 days); elective-block coupling... AB-combined slots occupy both sections. Solver emits a conflict-free draft the user then hand-adjusts. The same solver core powers chain-move Mode B (auto-resolver) by fixing all cells except the displaced ones and solving the remainder."*

### 1.1 A packaging prerequisite that has not yet been done, and must come before any model code is written

CLAUDE.md §2, verbatim: *"Verify `flet pack` with OR-Tools imported EARLY (a throwaway spike) — bundling a solver into a onefile exe is the one packaging risk; find out on day one, not at the end."* **Checked directly against the repository's current state while drafting this spec: `requirements.txt` does not list `ortools`, and no spike script, note, or `PROGRESS.MD` entry documents this check having been run.** This is stated here plainly rather than assumed away — FEAT-060's own Acceptance Criteria (§4) list the spike as its first, blocking item, exactly matching CLAUDE.md's "day one, not at the end" instruction applied honestly at the point this feature actually starts, since nothing built so far (P0–P5, all pure-Python/Flet/pandas/reportlab) has needed OR-Tools yet.

### 1.2 The central finding: full "blank-slate" generation needs an input this schema does not store

SPEC.md's own variable description — *"per (class-section, day, period) → teacher+subject"* — implies the solver decides *both* who teaches *and* what subject for every cell of a freshly-started timetable. **Checked directly against `timetable/db.py`'s schema: there is no curriculum table anywhere recording "class-section X requires subjects {A, B, C, ...}, taught by specific teachers, N times a week."** `class_sections.capacity`/`.extras` record only a *count* of regular/extra periods per day (SPEC.md §6/MY_REQUIREMENTS §D.6) — not *which* subjects, and certainly not *which teacher* teaches which subject to which class, a real-world staffing decision (MY_REQUIREMENTS §A: *"creating the school timetable"* is described as the school's own administrative act, not something this spec's solver is asked to invent from nothing). Building a solver that also invents subject-to-class curricula and teacher-to-subject staffing out of thin air would be solving a *different, much larger and more sensitive* problem than the one MY_REQUIREMENTS/SPEC.md actually describe — one whose real answer depends on facts (teacher qualifications, school policy, which teacher already has a relationship with which class) this codebase has no data source for at all.

**Resolved: `generate_timetable` takes the "who teaches what to which class, how many times a week" roster as an explicit, caller-supplied input (§2.1) and solves only the genuinely combinatorial part SPEC.md's own hard-constraint list is actually about — scheduling that already-decided roster into a conflict-free grid.** This is not a scope reduction invented to make the problem easier; it is the boundary the schema itself already draws between "curriculum/staffing" (a human decision, not modeled anywhere as data) and "scheduling" (exactly what `class_sections`/`assignments`/`teachers.target_periods` *do* model, and exactly what every one of SPEC.md §9's named hard constraints — clash, vacancy, target, master-lock, elective coupling, AB coverage — is a fact about).

---

## 2. Functional Requirements

### 2.1 `RosterEntry` — the caller-supplied input §1.2 requires

```python
@dataclass(frozen=True)
class RosterEntry:
    class_section_id: int
    subject_id: int
    teacher_id: int
    periods_per_week: int = 5   # MY_REQUIREMENTS/SPEC.md describe no subject occurring fewer than
                                 # once a day, all 5 days; the field exists for generality, not because
                                 # a concrete fewer-than-5 case is known to occur today.
    combined_group: Optional[str] = None  # non-None links this entry to exactly one other
                                            # RosterEntry that MUST share its (day, period) every
                                            # occurrence -- the AB-combined case (§2.4).
```

One `RosterEntry` per (class-section, subject, teacher) triple the caller has already decided belongs in the timetable — for a class-section with `capacity=7`, exactly 7 `RosterEntry` rows naming that `class_section_id` are expected before `generate_timetable` will treat that section as fully specified (§2.6's precondition check).

### 2.2 `generate_timetable(db, roster, time_limit_seconds=60) -> GenerationResult`

```python
@dataclass
class GenerationResult:
    feasible: bool
    proposed_assignments: list[tuple[int, int, int, int, int]]  # (class_section_id, day, period, teacher_id, subject_id)
    solver_status: str  # OR-Tools' own status string, surfaced for diagnostics, never parsed by callers


def generate_timetable(
    db: sqlite3.Connection, roster: list[RosterEntry], time_limit_seconds: int = 60
) -> GenerationResult:
    """FEAT-060.md §2.2. Builds and solves the CP-SAT model (§2.3) over
    every RosterEntry's occurrences, treating every currently-existing
    assignments row (tukra, class-master P1, elective-block, and any
    already-placed regular row) as FIXED background facts, never as
    something the model may move or overwrite (§2.4). Does NOT write to
    the DB (§2.6) -- returns a proposal for the caller to review through
    the ordinary transactional-preview machinery (FEAT-040), exactly
    matching SPEC.md §9's own 'a draft the user then hand-adjusts.'"""
```

### 2.3 The CP-SAT model

**Decision variables.** For each `RosterEntry` `r` and each of its `periods_per_week` occurrences (in practice, one per weekday when `periods_per_week == 5`), a boolean indicator `x[r, day, period]` for every `period` in `r`'s class-section's set of *currently-open* periods that day (§2.4) — `1` if this occurrence lands there. Exactly one `day` assignment isn't itself a free variable in the common `periods_per_week == 5` case (every weekday gets exactly one occurrence by construction); the model's actual freedom is *which period, each day*.

**Hard constraints, each traced to the exact `check_*` function it must leave with zero violations (§4):**
- **Exactly one occurrence per `(r, day)`:** `sum(x[r, day, period] for period in candidates) == 1` — the direct analogue of `check_conservation`'s "every cell assigned exactly once," restricted to this roster entry's own claim on its class-section's day.
- **No two roster entries (or a roster entry and a fixed row) share a cell:** for every `(class_section_id, day, period)`, at most one `x[r, day, period] == 1` among all roster entries for that section, and that period must not already be one of that section's fixed-row periods that day (§2.4) — together, `check_conservation`'s double-booking rule and `check_vacancies`.
- **No teacher clash:** for every `(teacher_id, day, period)`, at most one roster entry naming that teacher may set `x[r, day, period] = 1`, and it must not coincide with any of that teacher's existing fixed rows elsewhere — `check_teacher_clashes`.
- **Each teacher's total ≤ target:** `sum(periods_per_week for every r naming this teacher) + (that teacher's already-fixed row count) <= teachers.target_periods` — the *upper* half of `check_period_counts` only (SPEC.md §9 explicitly says *"≤ target,"* not *"== target"* — matching FEAT-016.md's own documented finding that the real seed's `target_periods` sum to 615, not 630, making exact equality for every teacher simultaneously impossible by construction; the solver targets feasibility, not perfection `check_period_counts` itself doesn't demand either).
- **Class-master P1 pins:** never a *free variable* at all — a class-master's period-1 rows are already real `assignments` rows (FEAT-051's `set_class_master`) and are treated as fixed background facts (§2.4), automatically satisfying `check_class_master_locks` by never being touched.
- **Elective-block coupling:** identically — an elective block's two rows are existing, fixed `assignments` rows (FEAT-054's `create_elective_block`), excluded from the free variable set, automatically satisfying `check_block_integrity`.
- **AB-combined coverage:** for two `RosterEntry` rows sharing a `combined_group`, `x[r1, day, period] == x[r2, day, period]` for every `(day, period)` pair — enforced as an equality constraint linking the two entries' variables directly, guaranteeing they always land together.

**No optimization objective is required for feasibility alone** — CP-SAT's `Solve()` against a pure satisfaction model (no `Minimize`/`Maximize` call) is sufficient for *"emits a conflict-free draft"* (SPEC.md §9); a future refinement could add a soft objective (e.g., minimize the spread of a teacher's periods across the week) without changing this spec's hard-constraint contract, and is not required by anything SPEC.md/backlog names (§7 Open Question 1).

### 2.4 Fixed cells — never part of the free variable set

Every `assignments` row that already exists when `generate_timetable` is called — regardless of `slot_type`/`group_type` — is a **fixed background fact**: its `(class_section_id, day, period)` is removed from every relevant roster entry's candidate-period set, and its `teacher_id`'s busy `(day, period)` pairs are removed from every other roster entry naming that same teacher. This is what makes reusing the *identical* model for FEAT-061's Mode B correct (SPEC.md §9's own claim: *"the same solver core powers chain-move Mode B... by fixing all cells except the displaced ones"*) — `generate_timetable`'s "fixed" set is naturally almost-empty for a from-scratch generation (only pre-existing masters/electives/tukry) and naturally almost-everything for Mode B (every cell except the handful the cascade actually displaced).

### 2.5 `RosterEntry` well-formedness — validated before any solve attempt

```python
def _validate_roster(db: sqlite3.Connection, roster: list[RosterEntry]) -> None:
    """FEAT-060.md §2.5. Raises ValueError, before Solve() ever runs, if:
    a class_section_id's roster entries' periods_per_week don't sum to
    exactly that section's capacity (the section would end up with a
    hole or an over-count no CP-SAT feasibility could paper over); a
    combined_group links more than 2 entries, or links entries with
    different class_section_id counts than 2, or a combined_group's two
    entries don't share periods_per_week; a referenced class_section_id/
    subject_id/teacher_id doesn't exist."""
```

### 2.6 What `generate_timetable` does not do

It does not write to `assignments` (SPEC.md §9: *"a draft the user then hand-adjusts"* — a proposal, not a commit) — the caller reviews `GenerationResult.proposed_assignments` and applies it through `PendingSession`/`place_assignment` (FEAT-040/051) exactly like any hand-built assignment, so a generated draft is never a second, ungoverned path into the database that bypasses the same transactional-preview law (CLAUDE.md 4.3) every other write in this app goes through.

---

## 3. Edge Cases

- **An infeasible roster** (e.g., a teacher's roster commitments alone already exceed their `target_periods` before the solver even starts) — `GenerationResult.feasible == False`, `proposed_assignments == []`; the caller is expected to fix the roster (reduce a teacher's load, raise their target) and retry, not to receive a best-effort, constraint-violating partial draft.
- **A class-section with existing fixed rows already meeting its full `capacity`** (already fully hand-built) — every roster entry for that section has zero remaining occurrences to place; `_validate_roster` should treat "roster entries for an already-fully-fixed section" as an error (the caller has nothing left for the solver to do there) rather than silently solving zero variables.
- **A `combined_group` pair whose two entries have different `periods_per_week`** — rejected by `_validate_roster` (§2.5) — the two sections could never actually share every occurrence otherwise.
- **A roster referencing a `teacher_id` who is already fully booked by fixed rows alone** (0 remaining candidate periods any day) — the model correctly reports infeasible rather than crashing; no special-casing needed beyond the ordinary constraint machinery.
- **`time_limit_seconds` reached before `Solve()` concludes** — `GenerationResult.feasible` reflects whatever CP-SAT itself reports (`OPTIMAL`/`FEASIBLE` → `True`, `INFEASIBLE`/`UNKNOWN` → `False`); `solver_status` carries the raw OR-Tools status string for diagnostics, never silently upgraded to a false "yes" if the timer simply ran out without a definitive answer.

---

## 4. Acceptance Criteria

**Prerequisite (blocking — must pass before any of the below):**
- [ ] The `flet pack`-with-`ortools`-imported throwaway spike (§1.1) has actually been run and its result recorded (in `requirements.txt` and `PROGRESS.MD`), confirming OR-Tools bundles into a onefile `.exe` — or, if it does not, that finding is reported back rather than silently proceeding to build a feature that cannot ship.

**Model correctness (each traced to a specific, already-shipped, unmodified `check_*` function — the solver's output is judged by the exact same law every hand-built timetable is):**
- [ ] A feasible roster's `proposed_assignments`, once applied to a real DB, yields **zero** violations from `check_conservation` for every cell the roster covers.
- [ ] **Zero** violations from `check_teacher_clashes` across the combined fixed + generated state.
- [ ] **Zero** violations from `check_period_counts` of kind `VIOLATION_COUNT_OVER` (the `≤ target` constraint, §2.3) — `VIOLATION_COUNT_UNDER` is not asserted against, matching SPEC.md's own "≤," not "==".
- [ ] `check_class_master_locks`/`check_block_integrity` remain exactly as clean (or unclean) after generation as before it — the solver never touches a fixed cell (§2.4), proven by a fixture with a pre-existing lock/block and confirming its rows are byte-identical after `generate_timetable` runs.
- [ ] A `combined_group` pair's two class-sections land at the identical `(day, period)` for every occurrence.
- [ ] An infeasible roster returns `feasible=False`, `proposed_assignments=[]`, and a non-crashing, informative `solver_status`.
- [ ] `_validate_roster` rejects a mismatched `capacity` sum, a malformed `combined_group`, and a nonexistent referenced id — each before `Solve()` is invoked (verified via a call-counter on the solver construction step, mirroring FEAT-031's `test_export_all_calls_each_build_function_exactly_once` precedent).

Test naming per CLAUDE.md §5/§6 convention: `test_generate_timetable_feasible_roster_zero_conservation_violations`, `test_generate_timetable_zero_teacher_clashes`, `test_generate_timetable_respects_target_ceiling_not_floor`, `test_generate_timetable_never_touches_fixed_master_lock_or_block_rows`, `test_generate_timetable_combined_group_lands_together_every_occurrence`, `test_generate_timetable_infeasible_roster_reports_false_empty`, `test_validate_roster_rejects_capacity_mismatch_before_solve`, `test_validate_roster_rejects_malformed_combined_group_before_solve`, `test_validate_roster_rejects_nonexistent_ids_before_solve`.

---

## 5. Out-of-Scope

- **Deriving the roster itself** (which subjects, how many periods/week, which teacher) — §1.2's central finding; this is curriculum/staffing data the schema does not store and this spec does not invent a source for.
- **Writing the proposal to the database** — the caller's job, through the existing `PendingSession`/`place_assignment` machinery (§2.6).
- **Any UI** for triggering generation or reviewing the draft — a future P5-adjacent addition, not named by any current FEATURES_BACKLOG entry with its own number.
- **Mode B / `auto_resolve_move`** — FEAT-061, which reuses this spec's CP-SAT core (§2.3/§2.4) with a different, much smaller fixed/free split.
- **A soft optimization objective** (minimizing spread, balancing load beyond the hard `≤ target` ceiling) — §2.3's explicit "not required" note, §7 Open Question 1.

---

## 6. Open Questions

1. **Whether a soft objective (e.g., minimizing variance in how a teacher's periods are spread across the week) would improve real, practical output quality.** Not required by SPEC.md/backlog, and not attempted here — a pure feasibility model already satisfies *"emits a conflict-free draft"*; a soft objective is a quality refinement addable later without touching this spec's hard-constraint contract.
2. **Whether `RosterEntry` should eventually be derivable from a *future* curriculum table**, if the school later wants to persist "class X always takes subjects {A, B, C}" as reusable data rather than re-specifying it on every generation call. Explicitly out of this spec's authority (§1.2) — would be a P0-level schema addition, decided by whoever owns SPEC.md/the schema, not invented here.
3. **The auto-resolver's exact search strategy for FEAT-061** (CP-SAT re-solve vs. bounded graph search vs. Kempe-chain swap) is *already* flagged by FEATURES_BACKLOG.md itself as needing research before implementation (*"Note: research the auto-resolver approach... before implementing FEAT-061"*) — this spec does not resolve that either, consistent with treating it as the still-open question the backlog already says it is, not manufacturing false certainty here.

---

## Cross-References to Authoritative Docs

- **CLAUDE.md §2:** the "verify `flet pack` with OR-Tools imported EARLY" packaging-risk instruction — §1.1's blocking prerequisite.
- **CLAUDE.md law 4.1:** single source of truth — the reason `generate_timetable` proposes rather than writes, and the reason it treats every existing `assignments` row as authoritative background fact, never a second guess.
- **CLAUDE.md law 4.3:** transactional preview — the reason a generated draft still goes through the ordinary preview/apply path (§2.6), never a special bulk-write bypass.
- **`timetable/db.py`:** the schema actually checked to confirm no curriculum table exists — the direct evidence behind §1.2's central finding.
- **`docs/specs/FEAT-016.md`:** the real seed's `target_periods` summing to 615, not 630 — the reason `≤ target` (not `==`) is the correct, already-precedented ceiling constraint here too.
- **`docs/specs/FEAT-040.md`, `FEAT-051.md`:** the transactional-preview/`place_assignment` machinery a generated draft is applied through, unmodified.
- **`docs/specs/FEAT-054.md`, class-master locks (FEAT-014):** the two kinds of pre-existing fixed structure §2.4 excludes from the solver's free variables.
- **SPEC.md §8 (build order), §9:** the authoritative model description this spec elaborates and the explicit "same solver core powers Mode B" statement §2.4 is built to satisfy.
- **FEATURES_BACKLOG.md FEAT-060/FEAT-061 entries:** the authoritative scope lines, the dependency graph, and FEAT-061's own explicit "research needed" note this spec's §6 Open Question 3 respects rather than overrides.

---

**End of FEAT-060 Spec**
