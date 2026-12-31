# FEAT-016 — `run_all_validations` (Aggregator) + the Golden Regression Fixture

**Phase:** P1 (validation layer — CLAUDE.md §6 calls this "the heart"; test it hardest)
**Feature:** FEAT-016 (`run_all_validations` + golden regression fixture)
**Upstream deps:** FEAT-011 (`check_conservation`), FEAT-012 (`check_split_regular`), FEAT-013 (`check_teacher_clashes`/`check_vacancies`/`check_period_counts`), FEAT-014 (`check_class_master_locks`), FEAT-015 (`check_block_integrity`) — **all five must be green**, not merely started (P1-OVERVIEW.md §7: "FEAT-016 is the sink... it needs all four sibling checks (plus conservation) complete, because the golden test asserts the *aggregate* is clean, not any one check in isolation").
**Downstream gates:** All of P2–P7 (P1-OVERVIEW.md §1: "nothing downstream calls individual checks directly except tests that isolate one rule"). This is also the feature that closes out P1 as a phase — per P1-OVERVIEW.md §6, P1 is not "done" until this spec's exit criterion passes.

This spec covers only what is specific to `run_all_validations` and the golden fixture. Shared P1 material — the `Violation` contract and `VIOLATION_*` kind table, the derive-don't-hard-code-630 SQL pattern, the cell-grain-vs-teacher-slot-grain distinction, the pure-function contract, and the CLAUDE.md §7 invariant map — is defined once in `docs/specs/P1-OVERVIEW.md` and cited by section below, not restated.

---

## 1. Goal

This is the capstone spec of P1. Two things happen here, and only here:

1. **`run_all_validations(db) -> list[Violation]`** — the single entry point every downstream phase calls (SPEC.md's own closing line for §3: *"`run_all_validations(db)` aggregates. UI shows results live and highlights offending cells."*). It has no logic of its own beyond calling the seven functions FEAT-011–015 built and concatenating their output.
2. **The golden regression fixture** — CLAUDE.md §6's own words, verbatim: *"Golden invariant test: load `seed_data.sql`, build a known-good full timetable fixture, assert `check_conservation` returns zero violations and totals 570 regular + 60 tukra = 630. This is the regression anchor."* P1-OVERVIEW.md §6 elevates this from a single-function assertion to a phase-wide one: *"The golden invariant test (CLAUDE.md §6) passes: load `seed_data.sql`, build a known-good full timetable fixture, assert `run_all_validations` returns `[]` and the fixture totals 570 regular + 60 tukra = 630."* This spec builds and owns that fixture.

**Why aggregation is almost trivial, and why that triviality is the point.** Every hard decision in P1 — what a violation *means*, when two functions should legitimately both fire on the same cell, how `refs` is shaped, what a fresh/empty DB returns — was already made and justified in FEAT-011 through FEAT-015. `run_all_validations` adds no new domain logic; its entire job is to not get in the way of what those five specs already established. The interesting design work in this spec is not the aggregator's algorithm (three lines: call seven functions, concatenate) — it is (a) stating precisely why it must **not** do more than that (§2.1–§2.3), and (b) constructing a fixture concrete enough, and correct enough, to prove the other five specs are consistent with each other when run together, not just individually (§2.4 onward). This second part surfaces a real, load-bearing problem with the current seed data that no single one of FEAT-011–015 could have discovered alone, because none of them builds a complete timetable — only this spec does (§2.4.5).

**Why this is the phase exit criterion (P1-OVERVIEW.md §6), not just one more feature.** FEATURES_BACKLOG.md's dependency summary: *"The core correctness (P0–P1) gates everything."* P1-OVERVIEW.md §6 states plainly: *"No per-feature spec in P1 may declare itself 'done' independent of this exit criterion — FEAT-016 is what proves the other five are actually correct together, not just individually."* Every one of FEAT-011–015's specs argued, in detail, that a given failure mode produces violations from **two or more** functions simultaneously (FEAT-012 §2.4, FEAT-013 §A.7/§B.4, FEAT-014 §2.4/§2.6, FEAT-015 §2.4/§2.5) — but none of those specs could *demonstrate* the combined output of `run_all_validations` on one shared DB state, because none of them defines the aggregator or a fixture large enough to exercise all seven functions at once. That demonstration is this spec's job (§3, §4).

Per CLAUDE.md law 4.7 (errors are values) and P1-OVERVIEW.md §5 (pure/no-Flet/no-commit contract), `run_all_validations` is exactly as pure as its seven constituents — it is not a new kind of function, just their sum.

---

## 2. Functional Requirements

### PART A — `run_all_validations`

```python
def run_all_validations(db: sqlite3.Connection) -> list[Violation]:
    """Calls check_conservation, check_split_regular, check_teacher_clashes,
    check_vacancies, check_period_counts, check_class_master_locks, and
    check_block_integrity, in that fixed order, and concatenates their
    results into one flat list. No deduplication, no re-sorting across
    functions, no filtering, no second return value. See FEAT-016.md."""
```

Pure, read-only, no Flet imports, no writes/commits — per P1-OVERVIEW.md §5 and CLAUDE.md law 4.2/4.3. This function reads no table directly; it only calls the seven `check_*` functions and touches their return values.

#### 2.1 Canonical call order — fixed for readability and deterministic tests, not for correctness

**Resolved: order does not affect correctness.** Each of the seven functions is independently pure and reasons about disjoint or overlapping *facts*, never about another function's output — none of FEAT-011–015 calls another (P1-OVERVIEW.md §7: "none of the four siblings calls another"). Calling them in any order, or even in parallel, produces the same *set* of violations; only the list's iteration order changes.

**Resolved: a fixed canonical order is adopted anyway**, for two reasons that have nothing to do with correctness: (a) deterministic test assertions — `run_all_validations(db) == [...]` in a test needs a stable order to compare against, and re-deriving a canonical sort key across seven heterogeneous `Violation` shapes (some `day`/`period`-specific, some whole-table aggregates with `day=None`) would be more machinery than the problem deserves; (b) readability — the order mirrors the dependency tree P1-OVERVIEW.md §7 draws (the root, then its four siblings in the order FEATURES_BACKLOG.md lists them). The canonical order:

```python
def run_all_validations(db: sqlite3.Connection) -> list[Violation]:
    violations: list[Violation] = []
    violations += check_conservation(db)
    violations += check_split_regular(db)
    violations += check_teacher_clashes(db)
    violations += check_vacancies(db)
    violations += check_period_counts(db)
    violations += check_class_master_locks(db)
    violations += check_block_integrity(db)
    return violations
```

This is the complete algorithm. No batching, no shared cursor, no precomputed shared state passed between calls — each `check_*` function opens its own queries against `db` exactly as its own spec describes, entirely independently. Sharing a precomputed "expected totals" value across calls (P1-OVERVIEW.md §Open-Questions-2, left open there) is explicitly **not** done here either — that is each function's own internal concern; `run_all_validations` does not try to optimize across them, because doing so would create the exact kind of cross-function coupling P1-OVERVIEW.md §7 says does not exist ("none of the four siblings calls another").

#### 2.2 No deduplication, no suppression — a design decision stated explicitly

**This is the single most important design decision in this spec, because five prior specs built their entire redundancy argument on the assumption that this decision would be made this way.** FEAT-012 §2.4 ("report independently, do not suppress or dedupe"), FEAT-013 §A.7/§B.4 ("deliberately different lenses... both can legitimately fire"), FEAT-014 §2.4/§2.6 ("dual-reporting... expected and correct, not over-reporting"), and FEAT-015 §2.4/§2.5 ("deliberate redundancy, not a design flaw") each independently argue that a single underlying data problem can and should produce violations from two or more `check_*` functions at once, because each function's finding carries a genuinely different *framing* for a different downstream audience (a generic hole vs. a "this locked cell is broken" message; a generic clash vs. "this elective block's own structure is broken"). Every one of those arguments is conditional on `run_all_validations` never collapsing, merging, or filtering those parallel findings back down to one.

**Resolved: `run_all_validations` performs zero deduplication, by any criterion** — not by `(kind, day, period)`, not by shared `refs`, not by structural/value equality of two `Violation` instances, not by any notion of "these two violations are about the same cell so only report one." The function is a **pure concatenation**. If `check_conservation` and `check_split_regular` both report a violation for the identical `(class_section_id, day, period)` cell (FEAT-012 §4.3's gap scenario), both appear in the returned list, verbatim, in the order their producing function was called (§2.1). This is not an oversight to fix later; it is the explicit, load-bearing consequence of every one of the five upstream specs' own stated design. §3 and §4 below demonstrate this concretely with a single injected defect that legitimately produces output from **four** different functions at once (§3.2).

#### 2.3 Exception policy — propagate, never catch-and-continue

**The design question, stated precisely.** Should `run_all_validations` wrap each of its seven calls in a `try/except`, log or record the failure, and continue with the remaining six — so that one broken check doesn't prevent the other six from reporting? Or should any exception from any of the seven calls propagate immediately, aborting the whole aggregation?

**Resolved: let exceptions propagate immediately. Do not catch, log, or continue past an exception from any `check_*` function.**

The reasoning, applying CLAUDE.md law 4.7 precisely: *"Errors are values, not surprises... Reserve exceptions for genuine programming/IO errors."* Every one of FEAT-011 through FEAT-015's specs states, and tests, that its function **never raises for a timetable problem** — a hole, a clash, a broken lock, a broken block are all reported as `Violation` values, never exceptions (P1-OVERVIEW.md §2: *"Never raises for a timetable problem... Exceptions are reserved for genuine programming/IO errors."*). This means, by construction, that if an exception ever does escape one of the seven `check_*` calls, it is **not** a timetable-data problem at all — every timetable-data problem that function could ever encounter is already contractually required to come back as a `Violation` in its return list, not as a raised exception. An exception escaping `check_conservation` (say) can only mean something has gone genuinely wrong at the programming/IO level: a malformed query, a closed connection, a schema that doesn't match what the function expects, a bug introduced by a change that broke the function's own contract.

**Why "catch and continue" is the tempting-but-wrong pattern here, not a reasonable resilience choice.** A superficially appealing design would wrap each call: `try: violations += check_x(db) \n except Exception: pass` (or log a warning and move on) — reasoning "one broken check shouldn't block the other six from reporting." This is wrong for a specific, concrete reason: **it would silently shrink the violation list precisely when the aggregator's own correctness is most in doubt.** If `check_conservation` — the root function every other check's own totals reasoning depends on (P1-OVERVIEW.md §7) — has a genuine bug that makes it raise, swallowing that exception and running the remaining six checks anyway would let `run_all_validations` return a *shorter, falsely-reassuring* list: e.g., a caller sees `"12 violations"` and believes the timetable is 12-violations-away from correct, when the true picture (had `check_conservation` not silently failed) might be "630 unassigned cells, PLUS whatever else." The failure mode this spec must guard against is not "a slightly noisier crash" — it is a validation panel that looks trustworthy while quietly reporting on 6/7 of the truth. CLAUDE.md law 4.7's own framing — "errors are values, not surprises" — cuts the other way here too: swallowing a genuine programming error *inside* an aggregator that everything downstream trusts as authoritative (P1-OVERVIEW.md §1: "nothing in P2–P7 may reimplement... they all assume `run_all_validations` is the authority") turns a loud, immediate, fixable bug into a silent, structural one.

**Practical consequence:** `run_all_validations` contains no `try`/`except` at all. A bug in any one of the seven functions surfaces immediately, at the call site, with its original traceback — exactly as any other genuine programming error would (CLAUDE.md law 4.7's own contrast: "reserve exceptions for genuine programming/IO errors"). §6's acceptance criteria include a monkeypatching test that proves this concretely.

#### 2.4 No second return value, and whether a `group_violations_by_kind` helper is worth adding

**The literal signature question.** `run_all_validations(db) -> list[Violation]` has exactly one return channel. FEATURES_BACKLOG's own scope line — "Aggregates all `check_*` into one list" — names only the flat list as the deliverable. Should this function additionally attach a summary, or a count-by-kind breakdown, for the UI's convenience?

**Resolved: no. Pure concatenation only, exactly as the signature states.** This mirrors FEAT-011.md §2.6's identical resolution for `check_conservation`'s own headline-status question: *"`check_conservation(db) -> list[Violation]` has no second return channel — the headline must be computed by the caller from the violation list, not returned alongside it."* The same reasoning applies one level up: presentation and summarization are a caller's concern (P5's validation panel), not this function's. Baking a count-by-kind dict into `run_all_validations`'s own return shape would mean either (a) breaking the documented `-> list[Violation]` signature everywhere in P1-OVERVIEW.md §5 and FEATURES_BACKLOG cite it, or (b) returning a tuple/wrapper object that every caller (including every test written against FEAT-011–015's own examples, which all assert against a plain `list[Violation]`) would need to unwrap. Neither is worth the convenience.

**Is a small, separate, pure helper worth adding anyway — the same question FEAT-011 answered "yes" for `format_conservation_status`?** FEAT-011.md §2.6 recommended keeping `format_conservation_status(violations, expected_total) -> str` in P1 (`validation.py`) rather than deferring it entirely to P2/P5, "because it operates purely on `Violation` data plus one integer, with zero UI or rendering concerns... testable without a UI." The identical argument applies here, one layer up:

```python
# timetable/validation.py, alongside run_all_validations
def group_violations_by_kind(violations: list[Violation]) -> dict[str, list[Violation]]:
    """Group a flat violation list by its `kind` field, preserving each group's
    relative order from the input list. Pure, no db access, no UI. A thin
    presentation-adjacent helper for callers (P5's validation panel) that want
    a per-kind breakdown; run_all_validations itself returns only the flat
    list, per its literal -> list[Violation] signature (§2.4)."""
    grouped: dict[str, list[Violation]] = {}
    for v in violations:
        grouped.setdefault(v.kind, []).append(v)
    return grouped
```

**Recommended: yes, add this helper, for the same reason FEAT-011 kept `format_conservation_status` in P1 rather than P2/P5** — it is a zero-dependency, pure function over `Violation` data that every later phase's UI will want (SPEC.md §7: "Live validation panel listing clashes / vacancies / count mismatches / master-lock breaks"), and P1 is where CLAUDE.md law 4.2 wants small pure helpers like this to live so they are testable without a UI. Unlike `format_conservation_status` (which is specific to one function's two kinds), `group_violations_by_kind` is generic across all thirteen `VIOLATION_*` kinds (P1-OVERVIEW.md §2's table, now 13 entries: the original 11 plus `VIOLATION_COMPOSITION_MISMATCH` and `VIOLATION_OPEN_SLOT`, both already folded into that table per the note in this repo's P1-OVERVIEW.md) — it needs no per-kind special-casing to be useful. It is explicitly **not** a substitute for `run_all_validations`'s own single return value; it is a separate function a caller applies *to* that return value, exactly as `format_conservation_status` is applied to `check_conservation`'s.

---

### PART B — The Golden Regression Fixture

#### 2.5 Real seed data, not a synthetic/toy dataset — and why

**Resolved: the fixture is built on the real `data/seed_data.sql`** (27 teachers + sentinel, 16 subjects, 18 class-sections), not a smaller synthetic seed. CLAUDE.md §6 states this as a literal instruction, not a stylistic preference: *"load `seed_data.sql`, build a known-good full timetable fixture."* Three concrete reasons a synthetic seed would be the wrong choice, beyond simply following the literal instruction:

1. **The fixture's job is to prove the whole real app works**, not a toy version of it (P1-OVERVIEW.md §1: P1 exists because "every other feature... either reads validation output to decide what to show, or must leave the timetable in a state where P1's checks stay green" — that promise is only meaningful against the data the real school will actually use).
2. **Several structural features this spec must exercise only appear in the real data's actual shape** — the split-regular P.St/Zulfiqar + TJQ/Haroon pattern for class 10 (Req 12a) and the Computer/Biology elective blocks for grades 9 and 10 (Req 1) are named, specific, real-world arrangements (MY_REQUIREMENTS.md appendix: "Computer = Bilal, Biology = Sadia" for 9-A/9-B; "Computer = Bilal, Biology = Maryam" for 10-A/10-B) — inventing a synthetic equivalent would either have to reproduce these exactly (at which point it is not really "synthetic" any more) or invent different structures that no longer exercise the actual named scenarios FEAT-012 and FEAT-015's specs are built around.
3. **P0's own seed already establishes the exact 570/60/630 composition** (`P0_data_foundation.md` §2.2) — building a second, parallel synthetic composition here would risk it drifting out of sync with the real one, defeating the point of a "regression anchor" tied to the actual school data.

A smaller synthetic DB remains the right tool for FEAT-011–015's own *per-function* unit tests (each of those specs' own acceptance criteria use small, hand-built synthetic DBs for individual scenarios — e.g. FEAT-012 §6's `test_check_split_regular_gap_day_reports_violation`) — that is unaffected by this decision. This spec's fixture is categorically different: it is the one **full, complete** timetable the whole phase is measured against.

#### 2.6 What "known-good" precisely requires — the complete enumeration

For `run_all_validations(golden_db) == []`, per §2.2's no-deduplication design, **every one of the seven functions must independently find nothing to report.** Enumerating exactly what that requires, function by function:

1. **`check_conservation`** — all 630 cells (18 sections × 5 days × 7 periods) have exactly one row; regular rows total exactly 570; tukra rows total exactly 60 (FEAT-011 §4.2).
2. **`check_split_regular`** — the one split-regular slot present (10-A and 10-B, period 4: P.St/Zulfiqar days 1–3, TJQ/Haroon days 4–5) partitions Mon–Fri exactly, no gap, no overlap (FEAT-012 §4.2).
3. **`check_teacher_clashes`** — no teacher appears in two cells at the same (day, period) unless the pairing is a well-formed `combined_AB` (two rows, both tagged `combined_AB`, distinct sections) or a well-formed `elective_block` with two distinct teachers (FEAT-013 §A.3/§A.4).
4. **`check_vacancies`** — every section's regular-row count meets its `capacity` every day; **no row anywhere points at the sentinel** (a golden, fully-staffed fixture has zero orphans by definition — an orphan would immediately produce `VIOLATION_OPEN_SLOT`, FEAT-013 §B.3).
5. **`check_period_counts`** — **loosened, deliberately, not required to be `[]`.** Every one of the 27 real teachers' total row count matching their own `target_periods` exactly turns out to be mathematically infeasible against the seed data as currently committed (§2.4.5 below documents why). This spec's golden fixture therefore does **not** require this function to report nothing — it requires the *other six* functions to report nothing, and requires `check_period_counts`'s own output to be an exact, pinned, small set of violations that reconciles precisely with the known 15-period gap (§2.4.5). This is a first-class, deliberate loosening of "known-good," not a footnote or a silent gap.
6. **`check_class_master_locks`** — for every `class_masters` row present in the fixture (§2.7), period 1 on all 5 days is that teacher teaching that subject.
7. **`check_block_integrity`** — for every `elective_blocks` row present in the fixture (§2.7), both rooms have exactly the block's own correct row, and both block teachers are otherwise free at that slot.

Plus the exact totals CLAUDE.md §6 names by number: **570 regular assignment rows, 60 tukra assignment rows, 630 total.**

#### 2.7 `class_masters` and `elective_blocks` — synthesized test-only additions, and why both are actually required, not optional

**The real seed is silent on both.** P0_data_foundation.md §2.2/§3.7 states both tables are seeded empty and are "filled in by the P5 UI" — and MY_REQUIREMENTS.md's own appendix confirms this for class masters specifically: *"No specific class-master → teacher/subject assignments were determinable from the files; left as a template to be filled in."* Neither table has real, seed-committed data for this spec to build the fixture directly against.

**`class_masters` — resolved: synthesize a representative subset of 3 rows, not all 18, and not zero.** Zero would leave `check_class_master_locks` with nothing to validate at all (FEAT-014 §3: an empty `class_masters` table returns `[]` trivially — a fixture with no master rows would pass this check *vacuously*, never actually exercising its logic, which defeats the golden fixture's entire purpose of proving all seven functions clean *on real work*, not clean by having nothing to check). All 18 would be excessive manual construction with no additional test value beyond what 3 well-chosen rows already prove. This spec recommends exactly 3, chosen specifically to also exercise FEAT-014's own documented edge case:

- **6-A**, teacher **Bilal** (id 1), subject **Islamiat** (id 9) — an ordinary two-section grade, the common case.
- **4-A**, teacher **Farida** (id 6), subject **Urdu** (id 2) — a grade-with-extras section (capacity=6, extras=1), confirming the lock logic is unaffected by a section having tukra periods elsewhere in its day.
- **Class 1** (the single-section grade), teacher **Hassan** (id 7), subject **English** (id 1), `class_masters.class_section_id` set directly to class-1's own id — this is not an arbitrary third choice; it is chosen specifically to confirm FEAT-014 §2.1's direct-FK join needs no special handling for a `class_sections.section IS NULL` row (grades 1 and 3). Without a single-section-grade master in the fixture, that case (§4.6 of FEAT-014.md) would never be exercised by the one test asset every later phase reuses.

Each of these 3 sections' P1 cells, in the fixture, must actually be that teacher teaching that subject on all 5 days — the synthesized `class_masters` row and the synthesized `assignments` rows for that section's period-1 cells must agree, or the fixture would not be golden (it would trip `VIOLATION_MASTER_LOCK_WRONG_TEACHER` for itself).

**`elective_blocks` — resolved: both grade 9's and grade 10's blocks are required, not merely recommended.** This is a stronger claim than the class-masters case, and it needs its own justification: unlike class masters (where a class-section can validly have *no* master at all — FEAT-014 §3 treats an absent `class_masters` row as "not assigned yet," not a violation), grades 9 and 10's capacity of 7 regular periods **structurally assumes** one of those 7 slots is the shared Computer/Biology elective (Req 1; SPEC.md fact 3). If the golden fixture left 9-A/9-B's or 10-A/10-B's elective slot unfilled, that would leave a genuine hole in the 630-cell grid — `check_conservation` would report it, and the fixture would not be golden. The elective mechanism is not an optional enrichment for this fixture; it is the only correct way, given the real domain facts, to fill one of grade 9's and grade 10's seven daily regular slots. Both blocks use the real, documented pairings (MY_REQUIREMENTS.md appendix):

- **Grade 9:** Computer teacher = Bilal (id 1), Biology teacher = Sadia (id 12); rooms = 9-A's and 9-B's own `class_section_id`s (§2.1 of FEAT-015.md: "the room IS the class-section"); an arbitrary shared (day, period), e.g. day 3, period 6.
- **Grade 10:** Computer teacher = Bilal (id 1), Biology teacher = Maryam (id 2); rooms = 10-A's and 10-B's own ids; a different shared (day, period), e.g. day 2, period 5 (must not collide with the split-regular slot at period 4, or with either grade-10 class-master's own reserved period 1).

Each block requires exactly two `assignments` rows (P0_data_foundation.md §3.4's write-both-rows invariant), `group_type='elective_block'`, `block_id` set to the block's own id, at the two sections' own cells for that (day, period) — precisely as FEAT-015 §2.1/§2.3 describe.

#### 2.8 The split-regular slot — both sections of grade 10, modeled via `combined_AB` to avoid a self-inflicted teacher clash

MY_REQUIREMENTS.md §F.12a and SPEC.md fact 2b both describe the pattern as applying to *"class 10th's both sections"* — meaning 10-A **and** 10-B both carry the P.St(days 1–3)/TJQ(days 4–5) pattern, taught by the same two teachers (Zulfiqar, Haroon). Read naively, this would have Zulfiqar teaching P.St to 10-A **and** 10-B at the identical (day, period) — which, if modeled as two ordinary `group_type='single'` rows, is exactly the data-entry-mistake shape FEAT-013 §A.3/§4.2 describes and would incorrectly trip `VIOLATION_TEACHER_CLASH`. **Resolved:** model both sides as `group_type='combined_AB'` — Zulfiqar's two rows (10-A day 1, 10-B day 1; repeated for days 2–3) and Haroon's two rows (10-A day 4, 10-B day 4; repeated for day 5) are each a legitimate two-row, two-section, one-teacher pairing, exempted from `check_teacher_clashes` by FEAT-013 §A.3's own resolved rule (exactly 2 rows, both `combined_AB`, distinct `class_section_id`). This reading is consistent with SPEC.md fact 4's own combined-AB concept ("a teacher may teach both sections together") and is the only construction that satisfies both Req 12a (both sections carry the pattern) and the teacher-clash rule simultaneously. This spec flags this as an interpretation decision, since no source document spells out the exact `group_type` for this specific real-world case — see Open Questions §1.

Concretely, this produces 10 `assignments` rows for this one logical slot (2 sections × 5 days), all `slot_type='regular'`, all counted toward the 570 regular total, contributing exactly 2 of grade 10's 2×7=14 daily regular slots (one per section, per day) — consistent with `check_split_regular`'s per-section, per-period analysis (FEAT-012 §2.1: it groups by `(class_section_id, period)`, so 10-A's and 10-B's partitions are checked, and satisfied, independently even though they share teachers).

#### 2.9 Construction strategy — an actionable algorithm, not a row-by-row enumeration

This spec states the algorithm whoever builds the fixture (human or agent) follows; it does not enumerate all 630 rows (that is implementation, not specification — consistent with every prior P1 spec's "reference implementation shape, not gospel" convention).

1. **Enumerate the grid.** For each of the 18 class-sections, list its `capacity` (regular slots/day) and `extras` (tukra slots/day), both fixed by grade (SPEC.md fact 8). This is the same cross-product FEAT-011 §2.4 already establishes.
2. **Place the two structural exceptions first**, since they constrain which of grade 10's/9's periods are still free for ordinary subjects: the split-regular slot (§2.8) at 10-A/10-B period 4, and the two elective blocks (§2.7) at their chosen (day, period) for 9-A/9-B and 10-A/10-B.
3. **Place the three class-master locks** (§2.7): pin period 1, all 5 days, for 6-A, 4-A, and class 1 to their designated teacher/subject.
4. **Fill every remaining regular slot** with a single teacher/subject, constant across all 5 days (the ordinary case — FEAT-012 §3: "~510 of the 570 regular slots for the real school" fall in this category), choosing subject-to-class-section pairings that make curricular sense per grade (e.g. every section gets English, Urdu, Maths, and grade-appropriate science/social subjects — the 16 canonical subjects and grade structure are given in `data/seed_data.sql`). The exact pairing choice is not load-bearing for any check in this phase (none of the seven functions inspects *which* subject is taught where, beyond the class-master and elective/split-regular special cases already placed) — only that every cell ends up filled exactly once.
5. **Fill every tukra slot last**, using each grade's `extras` count (1 for grades 4–5, 2 for grades 1–3), re-teaching a regular subject or a custom label (SPEC.md fact 9) — the specific label chosen is likewise not load-bearing for any P1 check.
6. **Balance as many teachers' counts to their target as possible — with a known, unavoidable 15-period shortfall left over (§2.4.5 below).** Steps 2–5 assign teachers to specific cells; the tukra slots (step 5) are the natural place to top up any teacher who is still under target once all regular slots are placed. Because the 27 real teachers' `target_periods` sum to 615 against 630 slots to fill (§2.4.5), it is not possible to bring every teacher to exactly zero delta — some small, deliberately-chosen subset of teachers will end up over (or, if distributed differently, a mix of over/under that nets to +15). Exactly which teachers absorb this gap is a construction-tooling detail, not something this spec dictates row-by-row — a greedy or constraint-based helper script is a reasonable implementation tool — but whichever distribution is chosen becomes the pinned, exact expected output for `check_period_counts` (§2.4.5, §6), not a value the test treats as "don't care."
7. **Run `run_all_validations` against the assembled fixture** and iterate until it returns `[]` and the 570/60/630 counts hold exactly.

#### 2.4.5 — A load-bearing finding: the real seed's `target_periods` do not sum to 630

**This must be surfaced prominently, not smoothed over.**

For every one of the 27 real teachers to be exactly at target *and* all 630 slots filled (a golden fixture has zero orphans, §2.6 point 4, so every row belongs to exactly one real teacher), **the sum of all 27 teachers' `target_periods` values, as seeded, would have to equal 630.**

It does not. Summing `data/seed_data.sql`'s `target_periods` column for all 27 real teachers (ids 1–27):

```
27+27+27+27+27+27+27 (7 teachers at 27)         =  189
+ 26+25+25                                       =  265
+ 24+24                                          =  313
+ 22+21                                           =  356
+ 20+19+18+15+14                                 =  442
+ 27+26+25+24+23+20+18+10                        =  615
```

**Total: 615**, against a required 630 — a shortfall of exactly **15 periods**. This means, as the seed data is currently committed, it is **mathematically impossible** to build a fixture where all 630 slots are filled exactly once *and* every one of the 27 real teachers is exactly at their own `target_periods` — the two halves of "known-good" (conservation-clean and period-count-clean) cannot both hold simultaneously against this exact seed.

**This is a genuine gap in the project's data, surfaced by attempting to build this spec's fixture precisely — not something any of FEAT-011 through FEAT-015 could have discovered, because none of them constructs a complete 630-row timetable.** It is exactly the kind of school-staffing fact that matters for the real app, not only the test suite: if the real school's 27 teachers' declared weekly targets only sum to 615 while the school has 630 periods that must be taught every week, the real timetable can never be fully staffed without someone exceeding their stated target either — this is not a testing inconvenience, it is a live discrepancy in `data/seed_data.sql` worth fixing at the source, someday.

**Resolved treatment (loosen the golden fixture's `check_period_counts` requirement, rather than patch `target_periods`):** this spec does **not** adjust any teacher's `target_periods`, in the fixture or anywhere else — real data (even seeded, placeholder-real data) is not edited to make a test convenient. Instead, the golden fixture's definition of "known-good" (§2.6) is loosened specifically and only for `check_period_counts`: the other six functions must independently return `[]`, but `check_period_counts` is expected, and required, to report a small, exact, pinned set of violations that reconciles arithmetically with this 15-period gap (e.g. some combination of `VIOLATION_COUNT_OVER` entries whose deltas net to +15 against `VIOLATION_COUNT_UNDER` entries, if any — the precise distribution across teachers is a construction-tooling detail, §2.9, not something this spec mandates row-by-row). What this spec *does* mandate: the resulting `check_period_counts` output, once the fixture is built, becomes a pinned, exact assertion (CLAUDE.md §6's own "exact output" testing philosophy) — not an open-ended "some violations are expected" allowance. §6's acceptance criteria state this precisely. **The actual fix — correcting `data/seed_data.sql` so the real 27 teachers' targets genuinely sum to 630 — remains a live, unresolved, flagged concern (Open Questions §1)**; this spec's fixture works around it at the test-definition level (loosening one function's requirement) rather than the data level (patching the number), which this spec considers the more honest of the two available workarounds, since it never lets a test quietly assert something about `target_periods` that isn't true of the committed seed.

#### 2.10 Reusable pytest fixture, not a one-off construction

**Resolved: a reusable pytest fixture, analogous to P0's own `db`/`reseed_for_test()` pattern.** CLAUDE.md §6 frames the golden fixture as *"the regression anchor"* — language that implies durability across the whole project's lifetime, not a one-off assertion local to one test module. P1-OVERVIEW.md §6 reinforces this: the golden test is what every later phase (P2 views, P3 exports, P4 mutations, P5 UI, P6 solver) is *"built and re-tested against."* Concretely, P2's view-generator tests, P3's export-shape tests, and P4's mutation round-trip tests will all plausibly want a "known-good, fully-built" timetable to exercise their own logic against, without each re-deriving one from scratch (P0_data_foundation.md's own `conftest.py` precedent — a `db` fixture wrapping `reseed_for_test()` — establishes exactly this pattern one layer down).

**Recommended location and shape:**

```python
# tests/conftest.py — alongside the existing `db` fixture (P0_data_foundation.md §2.2)

@pytest.fixture
def golden_timetable_db(db):
    """A fully-built timetable on top of the real seed data: all 630 cells
    filled (570 regular + 60 tukra), the 10-A/10-B split-regular slot, both
    grade 9/10 elective blocks, and 3 synthesized class_masters rows (see
    FEAT-016.md §2.6-2.9). Depends on `db` (P0_data_foundation.md's fixture,
    itself wrapping reseed_for_test()) so the fixture always starts from a
    fresh, correctly-seeded connection before the golden assignments are
    layered on top. `target_periods` is never modified — the real seed's
    27 teachers sum to 615, not 630 (FEAT-016.md §2.4.5), so check_period_counts
    is expected to report a small, exact, pinned set of violations reconciling
    that gap; the other six check_* functions are expected to return []."""
    build_golden_timetable(db)  # tests/golden_fixture.py — construction helper
    return db
```

`build_golden_timetable(db)` (a test-only helper module, e.g. `tests/golden_fixture.py`, not part of `timetable/`) implements §2.9's construction strategy against an already-seeded `db` connection and commits the result. It is explicitly test-only code — not a P1, P4, or P5 production function — since building a complete timetable by hand-coded insertion is a test-fixture concern, not a feature the running app exposes (the app builds timetables interactively via the P5 builder screen, SPEC.md §5a, entirely out of this spec's scope — see §7).

---

## 3. Edge Cases & Domain Rules

### 3.1 A single wrong cell correctly fails the golden test — not a fixture bug, a fixture *check*

If the fixture accidentally has one cell wrong (say, a stray double-booking introduced by a copy-paste error while filling step 4 of §2.9), `run_all_validations(golden_db)` will **correctly** return a non-empty list — this is not a defect in the golden-fixture *concept*, it is the fixture-construction test doing exactly its job. The acceptance criteria (§6) include an explicit "broken-fixture" sanity check for this reason: a golden fixture that *always* returns `[]` regardless of what is actually in the database (e.g. because the assertion was accidentally written against the wrong variable, or a stale cached result) would be a silently useless regression anchor — CLAUDE.md §6 calls this fixture "the regression anchor," and an anchor that cannot detect its own corruption provides no anchoring at all. §6's acceptance criteria therefore include one test that deliberately breaks the fixture (removes one row) and asserts `run_all_validations` is **not** `[]` for that broken variant — proving the happy-path assertion is actually exercising real logic, not a tautology.

### 3.2 The deliberate-redundancy point, worked through completely with one injected defect

This is the concrete, end-to-end proof that the design decision in §2.2 (no deduplication) behaves exactly as the five upstream specs predicted — and it demonstrates the redundancy is **wider** than any single upstream spec's own pairwise example shows in isolation.

**The injected defect:** starting from the golden fixture, delete exactly one row — 10-A's day-3, period-4 row (Zulfiqar teaching P.St, part of the split-regular slot, §2.8). Nothing else changes; 10-B's day-3 row (also Zulfiqar/P.St, per the `combined_AB` construction) is left untouched.

**Working through all seven functions against this single deletion:**

1. **`check_conservation`** — the cell `(10-A, day 3, period 4)` now has 0 rows → **1× `VIOLATION_UNASSIGNED_CELL`** (FEAT-011 §2.3(b)).
2. **`check_split_regular`** — 10-A's `(class_section_id, period 4)` pair still has 2 distinct combos present overall (Zulfiqar/P.St on days 1–2, Haroon/TJQ on days 4–5), so the partition logic still runs for 10-A; day 3 now has 0 combos → **1× `VIOLATION_SPLIT_REGULAR_GAP`** (FEAT-012 §2.3). (10-B's own partition is unaffected — its day 3 row is untouched — so `check_split_regular` reports nothing for 10-B.)
3. **`check_teacher_clashes`** — Zulfiqar's `(teacher_id, day 3, period 4)` group now has only 1 row (10-B's), not 2 — no clash, **0 violations** from this function for this defect (the deletion *removes* a row, it cannot create a clash).
4. **`check_vacancies`** — 10-A's regular-row count for day 3 drops from 7 to 6, below its `capacity=7` → **1× `VIOLATION_VACANCY`** (FEAT-013 §B.4/§B.5). This is a genuinely independent finding, not a restatement of #1 — it is a per-section, per-day aggregate fact, not a per-cell one.
5. **`check_period_counts`** — Zulfiqar's total row count drops by exactly 1 relative to his baseline in the (already-loosened, §2.4.5) golden fixture. Depending on whether Zulfiqar was one of the teachers already carrying part of the 15-period gap, this either newly introduces a `VIOLATION_COUNT_UNDER`/reduces an existing `VIOLATION_COUNT_OVER`'s delta by one, or (if he was exactly at target in the fixture's baseline distribution) introduces a fresh **1× `VIOLATION_COUNT_UNDER`** (FEAT-013 §C.4). Either way this is a genuinely independent finding — a whole-teacher aggregate, unrelated to which specific cell caused the shortfall — and the exact resulting delta is asserted against the fixture's own pinned baseline (§6), not assumed.
6. **`check_class_master_locks`** — the deleted cell is period 4, not period 1, and 10-A is not one of the 3 synthesized class-master sections (§2.7) — **0 violations** from this function.
7. **`check_block_integrity`** — the deleted cell is unrelated to either elective block's rooms/teachers — **0 violations** from this function.

**Result: exactly 4 violations, from 4 different functions, produced by deleting exactly 1 row.** This is a stronger and more precise demonstration than a superficial "gap ⇒ hole + gap" framing might suggest — the cascade reaches `check_vacancies` and `check_period_counts` too, because both of those functions' findings are *whole-row-count aggregates* that any single missing row necessarily perturbs, on top of the two *cell-specific* findings (`check_conservation`, `check_split_regular`) that FEAT-012 §2.4 already predicted would coincide. `run_all_validations` returns all 4, verbatim, in the canonical order (§2.1): the conservation hole first, then the split-regular gap, then (after teacher-clashes reports nothing) the vacancy, then the count-under. No suppression, no merging — precisely the behavior §2.2 requires.

### 3.3 What the golden fixture's `elective_blocks`/`class_masters` synthesis does *not* need to cover

Per FEAT-014 §7 and FEAT-015 §7, this spec's fixture does not need — and should not attempt — to exercise every documented edge case from those two specs (broken pairings, NULL rooms, orphaned masters, etc.). Those failure-mode scenarios are FEAT-014's and FEAT-015's own acceptance-criteria's job, tested against small synthetic DBs local to those specs' own test modules. The golden fixture's `class_masters`/`elective_blocks` rows exist to prove the **clean** case is reachable and provably clean under `run_all_validations`, nothing more.

---

## 4. User Scenarios

### 4.1 The golden fixture, run through the aggregator

`check_conservation`, `check_split_regular`, `check_teacher_clashes`, `check_vacancies`, `check_class_master_locks`, and `check_block_integrity` **each independently return `[]`** against `golden_timetable_db` (§2.6). `check_period_counts` is the sole, deliberate exception (§2.4.5): it returns a small, exact, pinned set of violations reconciling the real seed's 615-vs-630 `target_periods` gap — not `[]`, and not an open-ended "some violations" allowance. `run_all_validations(golden_timetable_db)` therefore equals exactly that pinned set (never empty, by construction) — the test asserts the precise list, not merely "is non-empty." Separately assert the exact composition: `SELECT COUNT(*) FROM assignments WHERE slot_type='regular'` == 570; `SELECT COUNT(*) FROM assignments WHERE slot_type='tukra'` == 60; `SELECT COUNT(*) FROM assignments` == 630. This is the literal CLAUDE.md §6 regression anchor, adapted to this project's real, load-bearing `target_periods` gap rather than pretending it away.

### 4.2 The golden fixture with one injected hole (§3.2), run through the aggregator

Starting from `golden_timetable_db`'s pinned baseline (§4.1, including whatever `check_period_counts` set it already reports), deleting 10-A's day-3/period-4 row adds **exactly 4 new violations** on top of that baseline: one `VIOLATION_UNASSIGNED_CELL`, one `VIOLATION_SPLIT_REGULAR_GAP`, one `VIOLATION_VACANCY`, and one change to `check_period_counts`'s output for Zulfiqar specifically (§3.2 point 5) — in the canonical call order (§2.1, skipping `check_teacher_clashes`/`check_class_master_locks`/`check_block_integrity`, each of which independently reports nothing new for this specific defect, §3.2). This doubles as the integration test of the whole phase's redundancy design working end-to-end, not just pairwise within one spec.

### 4.3 Fresh, unseeded-of-assignments DB, run through the aggregator

See §5 (Boundary Rules) for the exact count, derived by summing all seven functions' own documented fresh-DB behavior.

### 4.4 A broken `check_*` function, simulated via monkeypatching

A test replaces (monkeypatches) `check_teacher_clashes` with a stub that raises `RuntimeError("simulated bug")`, then calls `run_all_validations(db)`. The call raises `RuntimeError` immediately — it does not return a partial list of the other six functions' results, and it does not swallow or wrap the exception into a `Violation`. This proves §2.3's exception-propagation policy concretely, not just by inspection of the algorithm's lack of `try`/`except`.

---

## 5. Boundary Rules

### 5.1 Fresh, freshly-seeded, empty-of-assignments DB — the exact cross-check total

Summing each of the seven functions' own documented fresh-DB behavior (all seven specs state this boundary case explicitly, except `check_split_regular`, whose fresh-DB behavior is derived here from its own stated detection rule since no FEAT-012 scenario names it directly — flagged as a minor gap in that spec, §8 Q2):

| Function | Fresh-DB violation count | Source |
|---|---|---|
| `check_conservation` | 630 (`VIOLATION_UNASSIGNED_CELL`, one per cell) | FEAT-011.md §4.1 |
| `check_split_regular` | 0 (no rows ⇒ no `(class_section_id, period)` pair has ≥1 regular row ⇒ nothing enters consideration, §2.2 of FEAT-012.md) | derived here, not stated verbatim in FEAT-012.md — see §8 Q2 |
| `check_teacher_clashes` | 0 (no rows, no groups) | FEAT-013.md §5 |
| `check_vacancies` | 90 (`VIOLATION_VACANCY`, 18 sections × 5 days) + 0 (`VIOLATION_OPEN_SLOT`, no rows to orphan) | FEAT-013.md §5 |
| `check_period_counts` | 27 (`VIOLATION_COUNT_UNDER`, one per non-sentinel teacher) | FEAT-013.md §5 |
| `check_class_master_locks` | 0 (`class_masters` empty on a fresh DB) | FEAT-014.md §5 |
| `check_block_integrity` | 0 (`elective_blocks` empty on a fresh DB) | FEAT-015.md §5 |
| **Total** | **630 + 0 + 0 + 90 + 27 + 0 + 0 = 747** | — |

`run_all_validations(db)` on a freshly-seeded (assignments-empty) real-school DB returns **exactly 747 violations**: 630 `unassigned_cell`, 90 `vacancy`, 27 `count_under_target`, and none of the other eight kinds. This is a strong, purely arithmetic cross-check tying all five upstream specs together numerically, and it is worth stating as its own acceptance criterion (§6) precisely because no single one of FEAT-011–015 computes it — each only states its own function's contribution.

### 5.2 Empty `class_sections` / mid-init states

Mirrors each function's own resolution (FEAT-011 §5, FEAT-013 §5, FEAT-014/015 §5 for their own respective empty tables): if called between `init_db()` and `load_seed()`, every function that depends on `class_sections` short-circuits to `[]` for lack of any cell space to check, and `run_all_validations` simply concatenates seven empty lists → `[]`. Not an error; a valid, if unusual, transient state — `run_all_validations` adds no new handling here, it is a pure pass-through of each function's own boundary behavior.

### 5.3 An intentionally-broken `check_*` stub (exception boundary)

Covered concretely in §4.4 / §6 — any exception from any of the seven calls propagates unmodified; `run_all_validations` has no boundary behavior of its own to define here beyond "does not catch."

---

## 6. Acceptance Criteria

Quantitative, exact-value assertions (CLAUDE.md §6 style):

**`run_all_validations` — algorithm and policy:**
- [ ] Calls all seven `check_*` functions, in the canonical order (§2.1): a test using monkeypatched stubs for all seven (each returning a distinguishable single-element list) asserts the returned list is their concatenation in exactly that order.
- [ ] No deduplication: a synthetic DB engineered so two functions legitimately fire on the same cell (e.g. FEAT-012's own gap scenario, FEAT-012.md §4.3) — assert `run_all_validations(db)` contains **both** the `VIOLATION_UNASSIGNED_CELL` and the `VIOLATION_SPLIT_REGULAR_GAP` for that cell, not just one.
- [ ] Exception propagation (§4.4): monkeypatch any one of the seven `check_*` functions to raise; assert `run_all_validations(db)` raises the same exception type, unmodified, and does not return a partial list.
- [ ] `run_all_validations` never itself raises for a clean or dirty (but well-formed) DB — only for a genuinely broken `check_*` (the monkeypatch test above is the only way this spec's own acceptance criteria induce a raise).
- [ ] `group_violations_by_kind`: given a list containing violations of 3 distinct kinds, returns a dict with exactly 3 keys, each mapping to the correctly-grouped sublist in original relative order.

**Golden fixture — the regression anchor itself:**
- [ ] §4.1: `check_conservation(golden_timetable_db) == []`, `check_split_regular(golden_timetable_db) == []`, `check_teacher_clashes(golden_timetable_db) == []`, `check_vacancies(golden_timetable_db) == []`, `check_class_master_locks(golden_timetable_db) == []`, `check_block_integrity(golden_timetable_db) == []` — all six asserted independently, per-function (not just inferred from the aggregate).
- [ ] §4.1 (`check_period_counts`, loosened): its output against `golden_timetable_db` is asserted to be an **exact, pinned list** (every `kind`, `refs`, and `detail` fixed once the fixture is built) — not `== []`, and not merely "length > 0." A companion assertion reconciles it arithmetically: `sum(over-target deltas) - sum(under-target deltas) == 15`, tying the pinned list back to §2.4.5's exact 615-vs-630 gap rather than letting it drift unexplained.
- [ ] §4.1 totals: regular-row count == 570; tukra-row count == 60; total row count == 630 (three separate assertions, matching CLAUDE.md §6's exact wording).
- [ ] Fixture non-triviality check (§3.1): deleting one arbitrary row from `golden_timetable_db` and re-running `run_all_validations` returns a list that **differs** from the pinned baseline (§4.1) — proving the baseline assertions above are exercising real logic against a fully-populated DB, not a vacuous/empty-table pass.
- [ ] §4.2 (injected split-regular gap): deleting exactly 10-A's day-3/period-4 row from the golden fixture and re-running `run_all_validations` returns the pinned baseline (§4.1) **plus exactly 4 new violations**, with kinds `{unassigned_cell, split_regular_gap, vacancy}` (one each) plus one changed `count_under_target`/`count_over_target` entry for Zulfiqar specifically, matching §3.2's worked derivation exactly (assert the multiset of kinds and the diff against the baseline, not just a raw count, to guard against a coincidental-but-wrong result).
- [ ] `golden_timetable_db` includes: the 10-A/10-B split-regular slot (via `combined_AB`, §2.8); both grade-9 and grade-10 elective blocks (§2.7); exactly 3 `class_masters` rows including the single-section-grade case (§2.7) — each independently asserted present and structurally correct (not merely inferred from the six-functions-clean result).
- [ ] `golden_timetable_db` is implemented as a reusable pytest fixture (`tests/conftest.py`), depending on the existing `db` fixture, per §2.10 — assert it is usable, unmodified, by more than one test in the same module (a smoke test using it twice in two different test functions, confirming per-test freshness/no leakage between tests, consistent with `db`'s own auto-cleanup fixture pattern).
- [ ] `data/seed_data.sql` is never modified or monkeypatched by any part of this fixture's construction — assert `SUM(target_periods)` read from the live `db` connection before and after `build_golden_timetable(db)` is unchanged (still 615 for the 27 real teachers), proving the loosening in §2.4.5 was honored at the data level, not quietly worked around by mutating targets.

**Fresh-DB cross-check (§5.1):**
- [ ] `len(run_all_validations(freshly_seeded_db)) == 747`.
- [ ] Of those 747: exactly 630 have `kind == VIOLATION_UNASSIGNED_CELL`, exactly 90 have `kind == VIOLATION_VACANCY`, exactly 27 have `kind == VIOLATION_COUNT_UNDER`, and 0 have any other kind (assert the full kind-count breakdown, e.g. via `group_violations_by_kind`, not just the total).

Test naming per CLAUDE.md §5/§6 convention: `test_run_all_validations_calls_all_seven_in_canonical_order`, `test_run_all_validations_does_not_deduplicate_coincident_violations`, `test_run_all_validations_propagates_exception_from_broken_check`, `test_run_all_validations_never_raises_on_well_formed_db`, `test_group_violations_by_kind_groups_in_order`, `test_run_all_validations_golden_fixture_is_clean`, `test_golden_fixture_totals_570_60_630`, `test_golden_fixture_broken_variant_is_not_clean`, `test_run_all_validations_injected_split_regular_gap_returns_four_violations_across_four_functions`, `test_golden_timetable_db_includes_split_regular_slot`, `test_golden_timetable_db_includes_both_elective_blocks`, `test_golden_timetable_db_includes_three_class_masters_including_single_section_grade`, `test_golden_timetable_db_fixture_reusable_across_tests`, `test_run_all_validations_fresh_db_returns_747_violations`, `test_run_all_validations_fresh_db_kind_breakdown_matches_cross_check`.

---

## 7. Out-of-Scope

- **The actual builder UI that would be used to construct such a timetable interactively.** SPEC.md §5a/§7 describe the P5 builder screen (select teacher → assign subject+class pairs, class-master toggle, etc.) — this spec's fixture is built directly via SQL/test helper code (`build_golden_timetable`, §2.10), not by driving any UI or P4 operation function. P4/P5 are both entirely out of scope here.
- **P4's `preview_*`/commit mutation functions.** The golden fixture is inserted directly, bypassing `preview_reassign`, `fill_tukra`, `set_class_master`, `move_block`, etc. entirely (all of which are P4, FEAT-040+, not yet built at this phase). This is deliberate: P1's fixture must exist and be provably correct *before* P4 exists to build against it (P1-OVERVIEW.md §7's dependency direction).
- **P2 view generation tests, P3 export tests, P4 mutation round-trip tests reusing this fixture.** §2.10 notes that later phases will likely want `golden_timetable_db` as a shared asset, but *how* each of those phases consumes it is entirely their own spec's job to describe — this spec only builds and proves the fixture, it does not anticipate or write P2/P3/P4's own tests against it.
- **Fixing `data/seed_data.sql`'s `target_periods` shortfall at the source.** §2.4.5 documents a test-definition-level loosening (not a data edit) for this spec's own fixture; it does not edit `seed_data.sql` (out of this spec's authority — that is a P0/FEAT-002 concern) and does not resolve the underlying real-world staffing-feasibility question, only flags it (Open Questions §1).
- **Any UI-facing summary/count-by-kind rendering.** `group_violations_by_kind` (§2.4) is a thin pure helper; actually rendering a validation panel, color-coding by kind, or wiring it to a live status bar is P5's job (SPEC.md §7), not this spec's.
- **The OR-Tools auto-generation solver (P6).** Nothing here anticipates or depends on FEAT-060/061; `run_all_validations` is simply the function the solver's own generated draft would eventually be checked against, exactly as any other mutation path would be.

---

## 8. Open Questions

1. **`data/seed_data.sql`'s `target_periods` sum to 615, not 630 (§2.4.5) — this is a real, unresolved data-correctness gap, not merely a spec ambiguity.** Resolved for this spec's purposes by loosening the golden fixture's acceptance criterion for `check_period_counts` alone (§2.4.5, §6) — `target_periods` is never modified, in the seed file or in the fixture, so no test ever asserts something about teacher targets that isn't true of the committed data. The actual fix — correcting `data/seed_data.sql` itself so the real 27 teachers' targets genuinely sum to 630 — remains a P0/FEAT-002 concern this spec explicitly hands off, not resolves; it is a live, real-world school-staffing question (are 27 teachers' declared workloads actually sufficient to cover 630 weekly periods?), not merely a test-fixture inconvenience.
2. **`check_split_regular`'s fresh-DB (empty `assignments`) behavior is not explicitly stated as its own boundary-rule bullet in FEAT-012.md**, unlike all six of the other functions across FEAT-011/013/014/015, each of which names its fresh-DB behavior directly. §5.1 above derives it (0 violations) from FEAT-012 §2.2's own detection rule ("pairs with zero regular rows for the period across all 5 days never enter consideration"), which is unambiguous — but the absence of an explicit stated case in FEAT-012.md is a minor documentation gap in that spec, surfaced here rather than silently patched, since this spec's own §5.1 cross-check depends on it being correct.
3. **The `group_type='combined_AB'` modeling choice for the class-10 split-regular slot spanning both sections (§2.8) is this spec's own interpretation, not something FEAT-011.md or FEAT-012.md states explicitly** — both of those specs' own worked examples scope the split-regular slot to "10-A" alone, never constructing the parallel 10-B case or resolving how the same two teachers can legitimately also appear in 10-B without tripping `check_teacher_clashes`. This spec resolves it via the `combined_AB` exemption (FEAT-013 §A.3), which is structurally sound and consistent with SPEC.md fact 4, but is flagged as a genuine interpretive gap between FEAT-011/FEAT-012 (which describe the pattern only per-section) and MY_REQUIREMENTS.md/SPEC.md fact 2b (which describe it as applying to "both sections" using the same two teachers) that no prior spec closes explicitly.
4. **Whether 3 synthesized `class_masters` rows is the right number, versus more (to also exercise a grade-4/5 boundary more thoroughly) or fewer (just 1, minimally)**, is a judgment call this spec makes for concrete, stated reasons (§2.7) — an ordinary case, an extras-bearing case, and the single-section-grade edge case — but a future maintainer could reasonably argue for a different subset without contradicting anything in this spec's own reasoning.

---

## Cross-References to Authoritative Docs

- **P1-OVERVIEW.md §1:** why P1 exists; this spec is the proof that the whole phase's promise ("P1 is what makes single-source-of-truth true in practice") actually holds when every check runs together.
- **P1-OVERVIEW.md §2:** the `Violation` contract and the full, final 13-entry `VIOLATION_*` kind table (11 original + `VIOLATION_COMPOSITION_MISMATCH` + `VIOLATION_OPEN_SLOT`) — this spec introduces no new kind, only concatenates instances of all thirteen.
- **P1-OVERVIEW.md §5:** the pure/no-Flet/no-commit contract and `run_all_validations`'s own phase-level signature, quoted verbatim in this spec's §2.
- **P1-OVERVIEW.md §6:** the phase exit criterion this spec exists to satisfy — quoted directly in §1 above.
- **P1-OVERVIEW.md §7:** the dependency tree naming FEAT-016 as the sink; the sibling-not-chain reasoning this spec's §2.1 relies on (no `check_*` function calls another, so call order is a readability/determinism choice, not a correctness one).
- **CLAUDE.md law 4.5:** never hard-code 630 — this spec's fresh-DB cross-check (§5.1) and golden-fixture totals (§2.6) are both derived from `class_sections`/the seven functions' own derivations, never hard-coded independently here.
- **CLAUDE.md law 4.7:** errors are values — the direct source of §2.3's exception-propagation resolution.
- **CLAUDE.md §6:** the golden invariant test, quoted verbatim in §1; the regression-anchor framing this spec's entire Part B elaborates.
- **CLAUDE.md §7:** all seven non-negotiable domain invariants — the golden fixture (§2.6–§2.9) is the one artifact that proves all seven simultaneously, not just individually.
- **MY_REQUIREMENTS.md §F.12a, §F.13, §F.14:** split-regular, 630 conservation, Library exclusion — all three are exercised concretely by the golden fixture's construction (§2.6–§2.9).
- **MY_REQUIREMENTS.md §C.1, appendix (elective blocks):** the real Computer/Biology pairings this spec's §2.7 uses directly.
- **MY_REQUIREMENTS.md appendix (class masters):** "no specific class-master assignments were determinable... left as a template" — the direct justification for §2.7's synthesized-not-seeded class-master rows.
- **SPEC.md §3:** "`run_all_validations(db)` aggregates. UI shows results live and highlights offending cells." — the one-line authoritative description this spec's Part A fully elaborates.
- **SPEC.md §8 step 2:** build-order placement — validation functions including the aggregator, "green before UI."
- **FEATURES_BACKLOG.md FEAT-016 entry:** the authoritative scope line ("Aggregates all `check_*` into one list... Golden fixture green; regression anchor established") this spec elaborates in full.
- **FEAT-011.md §2.6:** the `format_conservation_status`-stays-pure precedent this spec's §2.4 directly reuses for `group_violations_by_kind`.
- **FEAT-011.md §4.1, §5:** fresh-DB and empty-`class_sections` boundary behavior, summed into this spec's §5.1 cross-check.
- **FEAT-012.md §2.2, §2.4, §3, §4.2, §4.3:** the split-regular detection rule (used to derive §5.1's fresh-DB entry, flagged as a gap in Open Questions §2) and the canonical gap-scenario this spec's §3.2/§4.2 build directly on.
- **FEAT-013.md §A.3, §A.7, §B.3, §B.4, §C.4, §5:** the `combined_AB` exemption this spec's §2.8 construction relies on; the fresh-DB 90-vacancy/27-under-target figures summed into §5.1; the per-teacher count aggregate this spec's §3.2 point 5 depends on.
- **FEAT-014.md §2.1.1, §2.7, §3, §4.6, §5:** the `''`-convention for single-section-grade class masters this spec's §2.7 deliberately exercises; the empty-`class_masters` fresh-DB behavior summed into §5.1.
- **FEAT-015.md §2.1, §2.2, §2.7, §5:** the "room IS the class-section" resolution this spec's §2.7 elective-block construction relies on directly; the empty-`elective_blocks` fresh-DB behavior summed into §5.1.
- **`docs/specs/P0_data_foundation.md` §2.1 (DDL):** `teachers.target_periods BETWEEN 0 AND 40` — the constraint context for §2.4.5's real-data gap; also `class_masters.class_section_id` (the FK fix FEAT-014.md's §2.1 documents), which this spec's §2.7 synthesized rows use directly.
- **`docs/specs/P0_data_foundation.md` §2.2, §3.7:** `class_masters`/`elective_blocks` seeded empty, "left as a template" — the direct justification for treating both as synthesized, test-only additions in this spec's fixture.
- **`docs/specs/P0_data_foundation.md`'s `conftest.py`/`db` fixture precedent:** the direct model this spec's `golden_timetable_db` fixture (§2.10) follows.
- **`data/seed_data.sql`:** the real, committed seed this spec's fixture is built on top of; the source of the `target_periods` sum discrepancy documented in §2.4.5.

---

**End of FEAT-016 Spec**
