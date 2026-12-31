# FEAT-015 — `check_block_integrity` (Elective-Block Integrity)

**Phase:** P1 (validation layer — CLAUDE.md §6 calls this "the heart"; test it hardest)
**Feature:** FEAT-015 (`check_block_integrity`)
**Upstream deps:** FEAT-011 (`check_conservation` must be green first — sibling dependency, not a call chain; see §7 below and P1-OVERVIEW.md §7)
**Downstream gates:** Feeds FEAT-016 (`run_all_validations` + golden test). Sibling to FEAT-012, FEAT-013, FEAT-014 — none of the four siblings calls another; they may be built in any order once FEAT-011 is green (P1-OVERVIEW.md §7).

This spec covers only what is specific to `check_block_integrity`. Shared P1 material — the `Violation` contract and `VIOLATION_*` kind table, the derive-don't-hard-code-630 SQL pattern, the cell-grain-vs-teacher-slot-grain distinction, the pure-function contract, the phase exit criterion, and the CLAUDE.md §7 invariant map — is defined once in `docs/specs/P1-OVERVIEW.md` and cited by section below, not restated.

---

## 1. Goal

Req 1 (MY_REQUIREMENTS.md §C.1) is explicit and, per the user's own words, meant to be "prominent in the project": *"Biology and Computer of both sections of 9th and 10th are placed in a single period: Computer students move into one section and Biology students move into the second classroom. So for both sections, the Computer and Biology period is adjusted in the same period slot — for both of 9th's two sections and for both of 10th's sections."* SPEC.md §1 fact 3 restates this as one of the school's core domain facts: *"Computer students (both sections) with the Computer teacher in one room, Biology students (both sections) with the Bio teacher in another... Moves as ONE unit."*

**Why this function exists, precisely.** P0_data_foundation.md §3.4 draws a hard line between what the schema *structures* and what actually gets *written*: *"P0 defines the tables and FKs only... P4 enforces the write-both-rows invariant: when a block is created/moved, P4 must write exactly two assignment rows (one per teacher, both `group_type='elective_block'`, `block_id` set to the same block.id). P0 does not enforce this; P4 does via transactional preview + validation."* Nothing in the schema itself — no CHECK constraint, no trigger — guarantees that a row exists in `assignments` for either side of a block, that it carries the right `teacher_id`, or that it is tagged with the right `block_id`. That guarantee is entirely P4's responsibility to *uphold when writing*. `check_block_integrity` is the P1 counterpart that *verifies*, after the fact and independent of whichever mutation path touched the data, that the invariant actually held — the read-only proof that P4's write-both-rows contract was honored, exactly the same relationship FEAT-014.md §1 describes for the class-master lock ("`check_class_master_locks` is what makes that pin *provable* rather than merely a UI convention"). If P4 has a bug, or a manual edit corrupts one side of a block, this is the only function whose entire job is to notice.

**Why FEAT-015 depends on FEAT-011, as a sibling not a chain (P1-OVERVIEW.md §7).** `check_block_integrity` never calls `check_conservation` in code. It depends on FEAT-011 being green for the same reason FEAT-012/013/014 do: it reasons about the same `(class_section_id, day, period)` cell space FEAT-011 is the first function to establish and prove correct (P1-OVERVIEW.md §4). FEAT-011.md §3 states the explicit hand-off this spec picks up: *"Whether the *right* two teachers/rooms are paired, and whether both teachers are otherwise free that slot, is `check_block_integrity`'s job (FEAT-015)... `check_conservation` only sees 'this cell has one row,' never inspecting `block_id` or which block a row belongs to."* FEAT-013.md §7 restates the same boundary from the teacher-clash side: *"whether the *right* two teachers and rooms are paired for a block, and whether both are otherwise free that slot beyond the block itself"* is this function's concern, not `check_teacher_clashes`'s.

**What this function is NOT re-deriving.** FEAT-011 already proves that every cell in the grid — including a block's two room-cells — has exactly one row or reports a hole/double-booking; FEAT-013 already proves that no teacher — including a block's two teachers — is double-booked anywhere in the grid. `check_block_integrity` deliberately re-examines a narrow slice of both of those same facts, but from the block's own point of view and framing (§2.4/§2.5 below work through exactly why this is useful redundancy, not duplication) — and, critically, it examines something neither of those functions can see at all: whether the specific rows sitting in a block's two cells are actually *this block's* rows (right teacher, right `group_type`, right `block_id`), as opposed to merely *some* well-formed, non-clashing row that happens to occupy the same cell for an unrelated reason.

Per CLAUDE.md §7 and P1-OVERVIEW.md §8, this function protects the domain invariant that a class master and an elective block are both named, fixed structures with exactly one correct configuration — CLAUDE.md's closing framing that "if a requested change would violate one of these, stop and say so" applies here as much as anywhere: a broken block pairing is data, reported as a `Violation`, never an exception (law 4.7).

---

## 2. Functional Requirements

```python
def check_block_integrity(db: sqlite3.Connection) -> list[Violation]:
    """For each elective_blocks row: both rooms (computer_room_id, bio_room_id —
    the grade's own two class-sections, repurposed for this one slot) have exactly
    the block's own correct assignment row; both block teachers are otherwise free
    at that (day, period); a NULL room means the block is still incomplete. See
    FEAT-015.md."""
```

Pure, read-only, no Flet imports, no writes/commits — per P1-OVERVIEW.md §5 and CLAUDE.md law 4.2/4.3.

### 2.1 Resolving "the room IS the class-section" for a block — computer_room_id/bio_room_id ARE the grade's own two sections

This is the central design question and it must be resolved before anything else, because getting it wrong invalidates the entire algorithm.

**The schema fact.** `elective_blocks.computer_room_id` and `elective_blocks.bio_room_id` are both `INTEGER REFERENCES class_sections(id) ON DELETE RESTRICT` (nullable) — P0_data_foundation.md §2.1 DDL. `class_sections` is explicitly documented as *"the master list of class-sections (also where elective-block students sit). Replaces the old 'rooms' table — the room IS the class-section here."* There is no separate `rooms` table anywhere in the schema; a "room," in this codebase, always means a specific `class_sections` row.

**The real example, worked through concretely.** MY_REQUIREMENTS.md's appendix states: *"for 9-A & 9-B, the shared elective slot is Computer = Bilal, Biology = Sadia."* Req 1's own text: *"Biology and Computer of both sections of 9th and 10th are placed in a single period: Computer students move into one section and Biology students move into the second classroom."* Read literally: grade 9 has exactly two class-sections, 9-A and 9-B (MY_REQUIREMENTS.md appendix: "18 class-sections identified as: 10-A, 10-B, 9-A, 9-B..."). At the shared slot, students from *both* sections regroup — some into whichever physical classroom is now "the Computer room" for that period, the rest into whichever is now "the Bio room." Those two physical classrooms are not new rooms invented for the block; they are 9-A's own classroom and 9-B's own classroom, doing double duty as the two elective venues for one period. This is confirmed structurally by the DDL: `computer_room_id`/`bio_room_id` are FKs to `class_sections`, and grade 9's only two `class_sections` rows *are* 9-A and 9-B — there is no third "Computer Lab" or "Biology Lab" row for these FKs to point to instead (SPEC.md never introduces a physical-room table; fact 3's own wording, "Computer students... in one room, Biology students... in another," names the rooms only by role, not by a separate identity).

**Resolved, definitively:** for a well-formed grade-9 (or grade-10) `elective_blocks` row, `{computer_room_id, bio_room_id}` as a *set* equals `{9-A's class_section_id, 9-B's class_section_id}` (or `{10-A's id, 10-B's id}`) — **in some order**, because a real school might designate either section's own classroom as "Computer" and the other as "Bio" for that particular slot; the assignment of which physical room plays which role is a per-block, per-slot decision, not a fixed rule. This is exactly what "both sections' slot consumed by electives" (FEATURES_BACKLOG's FEAT-015 scope line) means precisely: the **two `assignments` rows this function checks for are written at `(9-A's own class_section_id, block.day, block.period)` and `(9-B's own class_section_id, block.day, block.period)`** — i.e., at the two cells that already belong to 9-A and 9-B in the ordinary grid, not at some third location. `computer_room_id` and `bio_room_id` are simply the two labels this one `elective_blocks` row uses to say *which of the grade's two sections is doing which role this period* — the room IS the class-section, so "the Computer room" and "9-A" (or "9-B") are, for that slot, the very same cell.

This has one immediate, load-bearing consequence for §2.2's algorithm: **there is no separate "elective classroom" concept for this function to look up.** Checking "does 9-A's own cell, at the block's day/period, hold the block's Computer-teacher row" is exactly the same kind of cell lookup `check_conservation` already performs for every other cell in the grid (P1-OVERVIEW.md §4) — this function is not inventing a new grain, only asking a block-specific question about two already-familiar cells.

### 2.2 NULL rooms — an incomplete block, not a silent skip (FEAT-014 parallel)

Per the DDL, `computer_room_id`/`bio_room_id` are nullable. The design question: does a block with a NULL room represent "nothing to check yet" (silently skip, like an empty `elective_blocks` table) or a genuine violation worth flagging?

**Resolved by direct analogy to FEAT-014's own resolution for this exact shape of question.** FEAT-014.md §3 distinguishes two states precisely: a fresh DB where `class_masters` is *entirely empty* returns `[]` immediately (nothing was ever declared — P0_data_foundation.md §2.2: "class_masters... Remains empty after seed... P5 UI treats 'no row found' as 'not assigned yet'"), which is different from a `class_masters` row that *exists* but whose P1 lock is not yet fulfilled by the actual `assignments` data — that second state is exactly what `check_class_master_locks` reports as `VIOLATION_MASTER_LOCK_MISSING`. The same two-state distinction applies here, one level up: an `elective_blocks` table with **zero rows** means no block has been declared at all for any grade yet — nothing to check (§2.3, §5). But an **individual `elective_blocks` row that exists** with `computer_room_id IS NULL` (or `bio_room_id IS NULL`) represents someone having *started* configuring that block (they picked a grade, a day, a period, and both teachers — `computer_teacher_id`/`bio_teacher_id` are `NOT NULL` in the DDL, so those are always set the moment a block row exists at all) but not yet finished assigning which section plays which room role. This is a stated intent, mid-build — the direct structural counterpart to FEAT-014's "the lock is stated but not fulfilled yet," not to "this doesn't exist yet, skip silently."

**Resolved: a NULL `computer_room_id` or `bio_room_id` on an existing `elective_blocks` row is a `VIOLATION_BLOCK_INTEGRITY`** — reported per missing side (a block with both rooms NULL reports two separate violations, one per side, so the builder UI knows exactly which of the two room pickers still needs a value — mirroring FEAT-011.md §2.3(b)'s and FEAT-013.md §B.5's precedent of one violation per distinct missing piece of information, not one summary violation per block). The affected side's row-existence/correctness checks (§2.3 below) are skipped entirely for that side — there is no room to look a cell up in — while the *other* side, if set, is still checked in full.

### 2.3 The three room-side sub-checks (per block, per side — Computer side and Biology side, checked independently)

For each row in `elective_blocks` (`id`, `grade`, `day`, `period`, `computer_teacher_id`, `bio_teacher_id`, `computer_room_id`, `bio_room_id`), evaluate the Computer side and the Biology side independently, each against its own `(expected_teacher_id, room_id)` pair:

1. **Room not set (§2.2).** `room_id IS NULL` → one `VIOLATION_BLOCK_INTEGRITY`, "incomplete block — {side} room not yet set." Skip the remaining sub-checks for this side.
2. **Room set, cell empty.** `room_id` is set; `SELECT * FROM assignments WHERE class_section_id = room_id AND day = block.day AND period = block.period` returns **0 rows**. This is the case P0_data_foundation.md §3.4 anticipates directly ("P4 must write exactly two assignment rows... P0 does not enforce this") failing to hold — either P4 never wrote this side's row, or it was later deleted/reassigned out from under the block without updating `elective_blocks`. → one `VIOLATION_BLOCK_INTEGRITY`, "missing row for this block's {side}."
3. **Room set, cell has exactly 1 row, but it does not match the block.** The row's `(teacher_id, group_type, block_id)` is compared against the expected `(expected_teacher_id, 'elective_block', block.id)`. Any mismatch on any of the three fields — wrong teacher (including the "rooms swapped" case, resolved next), wrong `group_type` (someone wrote a `single` row into that cell instead of tagging it as part of the block), or wrong `block_id` (the row belongs to a *different* block, e.g. after a block was recreated with a new id) — → one `VIOLATION_BLOCK_INTEGRITY`, "row does not match this block," `detail` naming exactly which field(s) differ.
4. **Room set, cell has ≥2 rows.** The room's cell is over-subscribed relative to what the block expects (exactly one row, the block's own). → one `VIOLATION_BLOCK_INTEGRITY` per over-subscribed cell (not per extra row, mirroring FEAT-011.md §2.3(b)'s "one violation per over-subscribed cell"), `refs` listing every row in the cell.
5. **Room set, cell has exactly 1 row, and it matches exactly.** Clean — no violation for this side.

**Resolving "swapped rooms" (design question, resolved without a special mechanism).** If the Computer-teacher's actual row is at `bio_room_id`'s cell instead of `computer_room_id`'s (someone entered the rooms backwards), this is detected as two independent, ordinary instances of sub-check 3 — no dedicated swap-detection logic is needed. Checking the Computer side asks "does `computer_room_id`'s cell hold `computer_teacher_id`'s row?" — if instead it holds `bio_teacher_id`'s row (because the rooms were swapped), that is a plain teacher-mismatch, reported exactly like any other wrong-occupant case. Checking the Biology side, symmetrically, finds `computer_teacher_id`'s row sitting in `bio_room_id`'s cell — also a plain mismatch. A full swap therefore surfaces as **two** `VIOLATION_BLOCK_INTEGRITY` entries (one per side), each independently and correctly describing "wrong teacher in this room," with no code path that needs to recognize "these two wrongs are actually one swap" as a distinct case. This directly resolves the design brief's own framing: *"is it distinguishable from 'wrong room' generically, or the same failure mode from two different causes"* — it is the same failure mode (sub-check 3), arrived at from two independent per-side checks, and that is sufficient.

### 2.4 "Both teachers free" — a distinct, block-framed re-verification of `check_teacher_clashes`'s own territory

**The apparent redundancy, worked through.** FEAT-013.md §A.3 already resolves the elective-block teacher-clash question in full: because `computer_teacher_id` and `bio_teacher_id` are, by construction, two *different* people, their two rows never land in the same `(teacher_id, day, period)` group under `check_teacher_clashes`'s grouping — so a well-formed block never trips a clash there, and no exemption logic is even needed. FEAT-013.md §A.3 also already anticipates the broken case explicitly: *"If a data-entry error ever set `computer_teacher_id == bio_teacher_id` for one `elective_blocks` row — a genuine mistake, not a real elective — the resulting two `assignments` rows would share a `teacher_id`, and... they would NOT be exempted... a broken elective pairing that accidentally assigns the same person to both roles is correctly caught as a clash, not silently waved through."* So `check_teacher_clashes` already, unconditionally, catches the one case where "both teachers free" could fail *because of the block's own two rows conflicting with each other*.

**What "both teachers free" must therefore mean, if it is not that.** The only remaining, genuinely distinct reading is: *at the block's (day, period), does `computer_teacher_id` (or `bio_teacher_id`) have any row **besides** their own block row?* — i.e., is either teacher double-booked with some **third, unrelated** assignment at that exact slot, elsewhere in the grid. This is structurally identical to what `check_teacher_clashes` already computes (same `(teacher_id, day, period)` grain, same underlying query) — so, strictly, `check_block_integrity` re-derives a fact `check_teacher_clashes` would already report.

**Resolved: re-verify it anyway, and report it independently, from this function's own framing — deliberately, not by oversight.** This mirrors the established P1 pattern of useful, non-eliminable redundancy: FEAT-012's split-regular gap/overlap findings always coincide with a FEAT-011 hole/double-booking, yet are reported independently because the *framing* ("this partition has a gap" vs. "this cell is empty") serves a different downstream consumer; FEAT-014's missing-P1 and double-booked-P1 findings always coincide with a FEAT-011 hole/double-booking, for the identical reason ("this locked cell is empty" vs. "this cell is empty"). The same logic applies here: a generic `VIOLATION_TEACHER_CLASH` tells a caller "this person is in two places at once," which is true and useful, but it does not say "...and this breaks a specific elective block, which needs its own repair action (fix the block, not just any one of the clashing cells)." A P5 elective-block editor (FEAT-054) reacting to a broken block wants the block-specific signal directly, without re-deriving "was one of the clashing cells actually part of a block" by cross-referencing `check_teacher_clashes`'s generic output against `elective_blocks` itself — exactly the kind of re-derivation P1-OVERVIEW.md §1 says downstream code must never have to do.

**Algorithm.** For each of the block's two teachers (`computer_teacher_id`, `bio_teacher_id`; if they are equal — the broken-pairing case — check that shared id only **once**, not twice, to avoid reporting the identical finding twice for the same underlying fact): `SELECT id FROM assignments WHERE teacher_id = ? AND day = ? AND period = ?` at the block's `(day, period)`. If this returns **more than 1 row**, the teacher is not free — → one `VIOLATION_BLOCK_INTEGRITY`, `detail` naming the teacher and which role(s) they occupy in this block, `refs` listing every row found (mirroring `check_teacher_clashes`'s own `refs` convention, FEAT-013.md §A.6). Exactly 1 row (the teacher's own block row) → clean, no violation for that teacher.

### 2.5 "Rooms don't collide with another class" — the same mechanism as sub-check 4 (§2.3), reported from this function's own framing

**Working through what "collide" can mean, given the room-is-class-section reading (§2.1).** Since `computer_room_id`/`bio_room_id` *are* `class_section_id`s (9-A, 9-B themselves — §2.1), and the block's two `assignments` rows are written directly into those sections' own ordinary cells, "the rooms don't collide with another class" cannot mean "two different `class_sections` rows occupy the same physical space" (rooms are not a separate, shareable resource in this schema at all — each room *is* a specific section, and a section cannot literally collide with itself). The only meaningful reading left is: at the block's `(day, period)`, does `computer_room_id`'s own cell (9-A's cell) hold **any row besides the block's own** — i.e., has some unrelated `single` (or other) assignment also been written into 9-A's cell at that exact slot, double-booking it.

**This is exactly sub-check 4 in §2.3** — a room's cell having ≥2 rows at the block's `(day, period)`. It is, in turn, exactly the same fact `check_conservation`'s `VIOLATION_DOUBLE_BOOKED_CELL` would report for that cell (FEAT-011.md §2.3(b) — any cell with count ≥2 is a double-booking, regardless of *why* the extra row is there). **Resolved, by the same reasoning as §2.4:** this is deliberate redundancy, not a design flaw. `check_conservation` reports "this cell has too many rows," a fact true of every cell in the grid uniformly; `check_block_integrity`'s version of the same fact carries the framing "this room, which is supposed to be exclusively this elective block's for this slot, has been double-booked" — the specific, actionable context an elective-block editor (FEAT-054) needs, without re-deriving "was this cell part of a block" from `check_conservation`'s generic output. No new mechanism is introduced for this requirement; it is sub-check 4, restated under its own name for traceability to FEATURES_BACKLOG's scope line.

### 2.6 No new `VIOLATION_*` kind

Unlike FEAT-011 (`VIOLATION_COMPOSITION_MISMATCH`) and FEAT-013 (`VIOLATION_OPEN_SLOT`), **this spec introduces zero new violation kinds.** `VIOLATION_BLOCK_INTEGRITY` is already declared in P0's `models.py` constants and already listed in P1-OVERVIEW.md §2's kind table, covering every one of §2.2–§2.5's five sub-cases (incomplete room, missing row, wrong row, over-subscribed room, teacher not free). This mirrors FEAT-014's own resolution (§2.5 there: "reuse one kind for both cases, distinguished only by `detail` text") for the identical reason: every sub-case here is, from a caller's point of view, the same actionable fact — "this elective block is broken, go look at it" — and none of them changes what a downstream caller (P5's block editor, P4's `move_block` preview) can *do* differently enough to justify a new kind (FEAT-011.md §2.3.1's own standard for when a new kind is warranted).

### 2.7 `refs` convention

Because one kind now covers five structurally different sub-cases across potentially several blocks (2 in the real seed data — grade 9 and grade 10 — but the function does not assume exactly 2), `refs` cannot follow a single homogeneous shape the way `VIOLATION_UNASSIGNED_CELL` or `VIOLATION_TEACHER_CLASH` do. Resolved convention, stated explicitly per FEAT-014.md §2.7's own precedent for a kind whose `refs` shape varies by sub-case: **`refs[0]` is always the block's `elective_blocks.id`** (the one piece of context every sub-case needs — which block this finding is about — since `kind` alone does not disambiguate that), followed by whatever concrete entities are relevant to that specific sub-case:

- **Incomplete room (§2.2):** `refs = [block_id]`. No concrete row or section to add — the room field itself is unset.
- **Missing row (§2.3.2):** `refs = [block_id, room_class_section_id]` — no assignment row exists to reference (mirrors `VIOLATION_UNASSIGNED_CELL`'s "nothing to reference but the cell's owner," FEAT-011.md §2.5), but the room's `class_section_id` is concrete and known.
- **Wrong row (§2.3.3):** `refs = [block_id, assignment_id]` — the one concrete offending row.
- **Over-subscribed room (§2.3.4):** `refs = [block_id] + sorted(assignment_id, ...)` — every row in the over-subscribed cell, sorted ascending (mirrors `VIOLATION_DOUBLE_BOOKED_CELL`'s convention, FEAT-011.md §2.5).
- **Teacher not free (§2.4):** `refs = [block_id] + sorted(assignment_id, ...)` — every row found for that teacher at the block's `(day, period)`, including the block's own row (mirrors `VIOLATION_TEACHER_CLASH`'s convention, FEAT-013.md §A.6).

`day`/`period` are always the block's own `day`/`period` (never `None` — every sub-case is evaluated at a specific, known slot, by construction of iterating `elective_blocks` rows).

### 2.8 Reference implementation shape (illustrative, not gospel)

```python
def check_block_integrity(db: sqlite3.Connection) -> list[Violation]:
    cur = db.cursor()
    blocks = cur.execute(
        "SELECT id, grade, day, period, computer_teacher_id, bio_teacher_id, "
        "       computer_room_id, bio_room_id FROM elective_blocks"
    ).fetchall()
    if not blocks:
        return []  # nothing declared yet — see Boundary Rules §5

    violations: list[Violation] = []

    for (block_id, grade, day, period, comp_teacher_id, bio_teacher_id,
         comp_room_id, bio_room_id) in blocks:

        # --- Room-side checks (§2.2, §2.3) ---
        for label, expected_teacher_id, room_id in (
            ("Computer", comp_teacher_id, comp_room_id),
            ("Biology", bio_teacher_id, bio_room_id),
        ):
            if room_id is None:
                violations.append(Violation(
                    kind=VIOLATION_BLOCK_INTEGRITY,
                    day=day, period=period,
                    detail=f"Block {block_id} (grade {grade}): {label} room not "
                           f"yet set — block is incomplete",
                    refs=[block_id],
                ))
                continue

            rows = cur.execute(
                "SELECT id, teacher_id, group_type, block_id FROM assignments "
                "WHERE class_section_id = ? AND day = ? AND period = ?",
                (room_id, day, period),
            ).fetchall()

            if len(rows) == 0:
                violations.append(Violation(
                    kind=VIOLATION_BLOCK_INTEGRITY,
                    day=day, period=period,
                    detail=f"Block {block_id} (grade {grade}): {label} room "
                           f"has no assignment row for this block "
                           f"(expected teacher_id={expected_teacher_id})",
                    refs=[block_id, room_id],
                ))
            elif len(rows) == 1:
                row_id, actual_teacher_id, group_type, actual_block_id = rows[0]
                if not (actual_teacher_id == expected_teacher_id
                        and group_type == "elective_block"
                        and actual_block_id == block_id):
                    violations.append(Violation(
                        kind=VIOLATION_BLOCK_INTEGRITY,
                        day=day, period=period,
                        detail=f"Block {block_id} (grade {grade}): {label} room "
                               f"row does not match — expected "
                               f"teacher_id={expected_teacher_id}, "
                               f"group_type='elective_block', block_id={block_id}; "
                               f"found teacher_id={actual_teacher_id}, "
                               f"group_type='{group_type}', block_id={actual_block_id}",
                        refs=[block_id, row_id],
                    ))
            else:
                ids = sorted(r[0] for r in rows)
                violations.append(Violation(
                    kind=VIOLATION_BLOCK_INTEGRITY,
                    day=day, period=period,
                    detail=f"Block {block_id} (grade {grade}): {label} room "
                           f"is double-booked ({len(rows)} rows) — this room's "
                           f"slot must be exclusively the block's",
                    refs=[block_id] + ids,
                ))

        # --- Teacher-free checks (§2.4), deduped if one person plays both roles ---
        checked: set[int] = set()
        for label, teacher_id in (("Computer", comp_teacher_id), ("Biology", bio_teacher_id)):
            if teacher_id in checked:
                continue
            checked.add(teacher_id)

            teacher_rows = cur.execute(
                "SELECT id FROM assignments WHERE teacher_id = ? AND day = ? AND period = ?",
                (teacher_id, day, period),
            ).fetchall()
            if len(teacher_rows) > 1:
                ids = sorted(r[0] for r in teacher_rows)
                role_note = (
                    "playing both Computer and Biology roles for this block"
                    if comp_teacher_id == bio_teacher_id else f"{label} teacher"
                )
                violations.append(Violation(
                    kind=VIOLATION_BLOCK_INTEGRITY,
                    day=day, period=period,
                    detail=f"Block {block_id} (grade {grade}): teacher_id="
                           f"{teacher_id} ({role_note}) is not free at day {day} "
                           f"period {period} — appears in {len(teacher_rows)} cells",
                    refs=[block_id] + ids,
                ))

    return violations
```

This is illustrative of the algorithm's shape (per prior P1 specs' own convention); a real implementation is free to batch these per-block queries into fewer round trips as long as the resulting `Violation` set is identical.

---

## 3. Edge Cases & Domain Rules

- **`elective_blocks` empty (P0's stated post-seed state).** P0_data_foundation.md §2.2: *"elective_blocks table: Remains empty after seed... no rows are inserted. P5 UI discovers these pairings from configuration and creates rows on demand."* `check_block_integrity` returns `[]` immediately — mirrors FEAT-014.md §3's identical resolution for an empty `class_masters` table: nothing was ever declared, so there is nothing to check (not 630-relevant holes in disguise — a never-created block is a builder-workflow state, not a violation).
- **A block with one or both rooms NULL.** Resolved in §2.2: this is an *incomplete* block, not a "not yet existing" one — it produces one `VIOLATION_BLOCK_INTEGRITY` per unset room, and skips the room-side checks (§2.3) for that side only. The teacher-free check (§2.4) still runs regardless of room completeness, since it depends only on `computer_teacher_id`/`bio_teacher_id` (both `NOT NULL` the moment a block row exists at all) — an incomplete block can still have its teachers double-booked elsewhere, and that fact is independently worth surfacing even while the rooms are still being configured.
- **Both rooms accidentally set to the same `class_section_id`.** Not defensively special-cased — it falls out of §2.3's ordinary per-side checks automatically. If both sides' rows were somehow written correctly despite sharing a room, that shared cell now has 2 rows (one per side) where each side's check independently expects exactly 1 — both sides report sub-check 4 (over-subscribed room) for the identical cell. If only one side's row was actually written, the other side reports either "missing row" (its expected teacher's row genuinely isn't there) or "wrong row" (the cell holds the *other* side's teacher instead). Either way, a same-room mistake is always caught, without a dedicated same-room check.
- **A genuinely broken pairing: `computer_teacher_id == bio_teacher_id`.** Worked through fully in §4.5 below (User Scenarios) since it is explicitly cross-referenced against FEAT-013.md §A.3's own resolution — both `check_teacher_clashes` and `check_block_integrity` fire, from two different framings, on the same underlying mistake.
- **`group_type`/`block_id` sanity on the room-side rows (§2.3.3).** This function is the only P1 check that inspects `block_id` at all (FEAT-011.md §3: "`check_conservation`... never inspecting `block_id` or which block a row belongs to"). A row that is well-formed by every other check's standard — one row per cell (`check_conservation` clean), no teacher clash (`check_teacher_clashes` clean), correct capacity contribution (`check_vacancies` clean) — can still fail *this* function's check if its `group_type` isn't `'elective_block'` or its `block_id` doesn't match, because none of the other three functions ever look at those two columns for this purpose.

---

## 4. User Scenarios

### 4.1 Valid 9/10 block — clean

Grade 9's block: `computer_teacher_id`=Bilal, `bio_teacher_id`=Sadia, `computer_room_id`=9-A's id, `bio_room_id`=9-B's id, `day`=3, `period`=6. `assignments` has exactly one row at (9-A, day 3, period 6): `teacher_id`=Bilal, `group_type='elective_block'`, `block_id`=this block's id. Exactly one row at (9-B, day 3, period 6): `teacher_id`=Sadia, same `group_type`/`block_id`. Neither Bilal nor Sadia has any other row at (day 3, period 6) anywhere else in the grid. `check_block_integrity` returns `[]` for this block — every sub-check (§2.2–§2.5) passes.

### 4.2 NULL room — incomplete-block violation

Same block as 4.1, except `bio_room_id` is still NULL (the builder set the teachers and the day/period but hasn't picked which section is the Bio room yet). `check_block_integrity` reports exactly **one** `VIOLATION_BLOCK_INTEGRITY`, `detail` = "Biology room not yet set — block is incomplete," `refs=[block_id]`. The Computer side (room set, row correct) reports nothing; the teacher-free check for both Bilal and Sadia still runs and reports nothing (assuming neither is double-booked).

### 4.3 Missing assignments row for one side

Same block as 4.1, but the Bio side's row was never written (P4 bug, or it was deleted without updating the block). `assignments` has 0 rows at (9-B, day 3, period 6). `check_block_integrity` reports exactly **one** `VIOLATION_BLOCK_INTEGRITY`, `detail` naming the missing row and the expected `teacher_id` (Sadia's), `refs=[block_id, 9-B's class_section_id]`. Note: `check_conservation` also reports a `VIOLATION_UNASSIGNED_CELL` for the identical cell — the same deliberate dual-reporting pattern established by FEAT-012/FEAT-014.

### 4.4 Wrong teacher on one side's row

Same block as 4.1, but the row at (9-B, day 3, period 6) has `teacher_id` = some third teacher (say Maryam, not Sadia) — a data-entry mistake, `group_type`/`block_id` otherwise correct. `check_block_integrity` reports exactly **one** `VIOLATION_BLOCK_INTEGRITY`, `detail` = "expected teacher_id=Sadia..., found teacher_id=Maryam...," `refs=[block_id, that assignment_id]`.

### 4.5 A genuinely broken pairing — `computer_teacher_id == bio_teacher_id` (cross-referenced with FEAT-013 §A.3)

Grade 10's block is misconfigured so that `computer_teacher_id == bio_teacher_id == Bilal` (a data-entry mistake — not a real elective, since a real elective always has two distinct teachers). Suppose both rows were nonetheless written as P4 would for a normal block: one row at 10-A's cell (`teacher_id`=Bilal, `group_type='elective_block'`, `block_id`=this block), one row at 10-B's cell (`teacher_id`=Bilal, same tags). Both rooms are correctly set, both room-side checks (§2.3) pass individually — each room's cell has exactly 1 row and it matches its own side's `expected_teacher_id` (which happens to be Bilal on both sides). **Both functions report something, from two different framings:**

- **`check_teacher_clashes` (FEAT-013.md §A.3, its own worked example):** groups by `(Bilal, day, period)`, finds 2 rows (10-A's and 10-B's), checks the `combined_AB` exemption — fails, because both rows are `group_type='elective_block'`, not `'combined_AB'` — reports one `VIOLATION_TEACHER_CLASH`, `refs` = both `assignment_id`s.
- **`check_block_integrity` (this function, §2.4):** the teacher-free check dedupes `computer_teacher_id`/`bio_teacher_id` down to one lookup (since they're equal), finds Bilal has 2 rows at the block's `(day, period)` — reports one `VIOLATION_BLOCK_INTEGRITY`, `detail` = "teacher_id=Bilal (playing both Computer and Biology roles for this block) is not free at day {day} period {period} — appears in 2 cells," `refs = [block_id] + both assignment_ids`.

Both violations fire on the same DB state, from the same underlying mistake, each with its own framing — `check_teacher_clashes`'s generic "this person is double-booked" and `check_block_integrity`'s specific "this block's own two-teacher structure is broken (the same person occupies both roles)." Neither supersedes the other; this is the same non-redundant dual-reporting pattern established throughout P1 (FEAT-012 vs. FEAT-011, FEAT-014 vs. FEAT-011).

---

## 5. Boundary Rules

- **`elective_blocks` empty:** `check_block_integrity(db) == []`. Not an error — see §3.
- **A grade with only one class-section in reality.** Electives (Req 1) only ever apply to grades 9 and 10, and both of those grades have exactly two sections each in the real seed (MY_REQUIREMENTS.md appendix). This spec treats "a block's grade has exactly two sections, and `computer_room_id`/`bio_room_id` are those two sections' ids" as a **domain assumption**, not something this function defensively re-verifies (e.g. it does not check "does this block's `grade` field actually have exactly 2 rows in `class_sections`"). If a future single-section grade were ever paired into an `elective_blocks` row (not possible for 9/10 today, and not a scenario any source document anticipates), the function's behavior is unspecified beyond what falls out of §2.3's ordinary per-side checks — this is flagged, not silently handled, per the design brief's own framing.
- **`computer_room_id`/`bio_room_id` pointing at a `class_section_id` that no longer exists.** Structurally prevented — both FKs are `ON DELETE RESTRICT` (P0_data_foundation.md §2.1 DDL), so a class-section cannot be deleted while referenced by a block. `check_block_integrity` takes the same defensive-but-trusting stance FEAT-011.md §5 takes for `assignments.class_section_id`: it never independently re-verifies the FK, it simply queries `assignments` by the room's id and trusts the schema to keep that id valid.
- **`computer_teacher_id`/`bio_teacher_id` pointing at a `teacher_id` that no longer exists.** Structurally prevented the same way — both are `NOT NULL REFERENCES teachers(id) ON DELETE RESTRICT`. A teacher who leaves is orphaned (assignments re-pointed to the sentinel), never deleted (CLAUDE.md §7) — so `computer_teacher_id`/`bio_teacher_id` themselves are never invalidated by a departure; what *can* happen is the corresponding `assignments` row's `teacher_id` becoming `SENTINEL_TEACHER_ID` while `elective_blocks.computer_teacher_id` (say) still names the departed teacher. This is naturally caught by sub-check 3 (§2.3) — `actual_teacher_id (== 0) != expected_teacher_id (the departed teacher's id)` is a mismatch, reported the ordinary way, with `detail` showing the mismatch (this function does not special-case the sentinel with distinct phrasing the way FEAT-014.md §2.2/§3 does for a departed class master — that refinement is flagged, not adopted, in Open Questions §1).

---

## 6. Acceptance Criteria

Quantitative, exact-value assertions (CLAUDE.md §6 style):

- [ ] §4.1 (valid 9/10 block): `check_block_integrity(db) == []`.
- [ ] §4.2 (NULL room): exactly one `VIOLATION_BLOCK_INTEGRITY`, `refs == [block_id]`, `detail` naming the specific unset side; the other (complete) side and both teacher-free checks report nothing.
- [ ] §4.3 (missing row, one side): exactly one `VIOLATION_BLOCK_INTEGRITY` from this function, `refs == [block_id, room_class_section_id]`; **and** `check_conservation(db)` on the same DB independently reports one `VIOLATION_UNASSIGNED_CELL` for the identical cell (dual-reporting confirmed).
- [ ] §4.4 (wrong teacher, one side): exactly one `VIOLATION_BLOCK_INTEGRITY`, `refs == [block_id, assignment_id]`, `detail` naming both the expected and actual `teacher_id`.
- [ ] Over-subscribed room test: a room's cell with 2 rows (the block's own plus one unrelated `single` row) → one `VIOLATION_BLOCK_INTEGRITY` with `refs == [block_id] + sorted(both assignment_ids)`; **and** `check_conservation(db)` independently reports one `VIOLATION_DOUBLE_BOOKED_CELL` for the identical cell.
- [ ] Rooms-swapped test: Computer-teacher's row is actually at `bio_room_id`'s cell and Bio-teacher's row is at `computer_room_id`'s cell (both rooms otherwise correctly set, no missing/extra rows) → exactly **two** `VIOLATION_BLOCK_INTEGRITY` entries (one per side), each a "wrong row" sub-case (§2.3.3), proving no dedicated swap-detection code path is needed.
- [ ] §4.5 (same teacher, both roles): exactly one `VIOLATION_BLOCK_INTEGRITY` from `check_block_integrity` (not two, despite iterating two roles — the dedupe in §2.4/§2.8 fires), `refs == [block_id] + sorted(both assignment_ids)`, `detail` containing "playing both Computer and Biology roles"; **and** `check_teacher_clashes(db)` on the same DB independently reports exactly one `VIOLATION_TEACHER_CLASH` for the same two rows (cross-referenced dual-reporting, per FEAT-013.md §A.3, confirmed explicitly).
- [ ] Teacher-not-free (third-party clash) test: a valid, correctly-configured block whose Computer teacher *also* has an unrelated `single` row elsewhere in the grid at the exact same `(day, period)` (a genuine third-party clash, not the same-teacher-both-roles case) → `check_block_integrity` reports one `VIOLATION_BLOCK_INTEGRITY` for that teacher (§2.4), `refs` containing both the block's own row and the unrelated row; **and** `check_teacher_clashes(db)` independently reports one `VIOLATION_TEACHER_CLASH` for the same two rows.
- [ ] Fresh DB / empty `elective_blocks`: `check_block_integrity(db) == []`.
- [ ] Both-rooms-NULL test: a freshly-created block row with both `computer_room_id` and `bio_room_id` NULL → exactly **two** `VIOLATION_BLOCK_INTEGRITY` entries (one per side), both `refs == [block_id]`.
- [ ] Room-is-class-section confirmation test: construct a valid block whose `computer_room_id`/`bio_room_id` are literally the grade's own two `class_sections.id` values (9-A's id, 9-B's id) with correctly-written rows — assert `check_block_integrity(db) == []`, confirming the resolution in §2.1 is exercised, not merely asserted.
- [ ] `check_block_integrity` never raises for any of the above inputs — always returns `list[Violation]`, per P1-OVERVIEW.md §2's contract.

Test naming per CLAUDE.md §5/§6 convention: `test_check_block_integrity_valid_block_is_clean`, `test_check_block_integrity_null_room_reports_incomplete`, `test_check_block_integrity_both_rooms_null_reports_two_violations`, `test_check_block_integrity_missing_row_reports_violation`, `test_check_block_integrity_missing_row_also_reported_by_conservation`, `test_check_block_integrity_wrong_teacher_reports_violation`, `test_check_block_integrity_oversubscribed_room_reports_violation_and_conservation_agrees`, `test_check_block_integrity_swapped_rooms_reports_two_wrong_row_violations`, `test_check_block_integrity_same_teacher_both_roles_deduped_single_violation`, `test_check_block_integrity_same_teacher_both_roles_also_reported_by_teacher_clashes`, `test_check_block_integrity_third_party_teacher_clash_reports_violation`, `test_check_block_integrity_fresh_db_empty_elective_blocks_returns_empty_list`, `test_check_block_integrity_rooms_are_grades_own_class_sections`.

---

## 7. Out-of-Scope

- **Generic cell hole/double-booking at the non-block-specific level.** That is `check_conservation`'s job (FEAT-011). `check_block_integrity` re-examines a block's own two room-cells for its own framing (§2.3.2, §2.3.4), but never re-derives "is this cell a hole/double-booked" as a general fact for cells outside `elective_blocks`' own rooms.
- **Generic teacher clash detection.** That is `check_teacher_clashes`'s job (FEAT-013) — including the specific `computer_teacher_id == bio_teacher_id` failure mode, which FEAT-013.md §A.3 already resolves and catches unconditionally. `check_block_integrity` deliberately re-verifies the *same-teacher-at-this-slot* fact from its own block-scoped framing (§2.4), but does not attempt to be the general-purpose teacher-clash detector for the rest of the grid.
- **Class-master lock enforcement.** That is `check_class_master_locks`'s job (FEAT-014). This spec does not inspect `class_masters` at all — nothing here special-cases a block that happens to coincide with a class-master's P1 cell (structurally unusual and not addressed by any source document, since electives are grade 9/10-specific).
- **The `move_block` mutation and P4's write-both-rows invariant enforcement.** P0_data_foundation.md §3.4 assigns *writing* the two correct rows to P4 (`move_block`, FEAT-045-adjacent P4 work) via its own transactional preview + validation cycle. `check_block_integrity` only *verifies*, after the fact, whether that invariant held — it never creates, updates, or repairs a block's rows itself (CLAUDE.md law 4.2/4.3: pure, read-only).
- **The elective-block editor UI.** SPEC.md §7/§8 step 8 and FEATURES_BACKLOG's FEAT-054 (P5) describe "pick grade → shared period → Computer teacher/room + Bio teacher/room; move as one unit." This spec supplies the `Violation` signal that editor consumes to warn the user of a broken configuration; it does not build the editor itself.
- **Deciding which of a grade's two sections should be "the Computer room" vs. "the Bio room" for a given slot.** That is a per-block, builder-time decision (§2.1) made by whoever configures the block (P4/P5); this function only verifies that whatever was decided is faithfully reflected in `assignments`, never that a particular assignment of rooms-to-roles is itself the "right" one.

---

## Open Questions

1. **Departed-teacher phrasing on a block's mismatched row is not special-cased the way FEAT-014 special-cases a departed class master.** §5 notes that a block whose `computer_teacher_id` (say) names a now-departed teacher, while the corresponding `assignments` row has been orphaned to the sentinel, is caught by the ordinary "wrong row" sub-check (§2.3.3) with generic mismatch phrasing, rather than a distinctly-worded "the block's Computer teacher has left; needs a new one" detail the way FEAT-014.md §2.2/§3 phrases a departed class master's orphaned P1. Whether this deserves the same treatment (still the same `VIOLATION_BLOCK_INTEGRITY` kind, just different `detail` text keyed on `actual_teacher_id == SENTINEL_TEACHER_ID`) is a small, low-risk refinement this spec surfaces but does not adopt, since no source document (SPEC.md, MY_REQUIREMENTS.md) explicitly calls out block-teacher departure as a distinct case the way it does for class masters (SPEC.md §1 fact 11 names class-master departure specifically; it says nothing equivalent for elective-block teachers).
2. **Whether a block's `day`/`period` should be checked for uniqueness against other blocks of the same grade** (e.g. two grade-9 `elective_blocks` rows both claiming to be "the" grade-9 elective slot, at different times) is not addressed by this spec, because no source document states that a grade may have only one elective block at a time — SPEC.md/MY_REQUIREMENTS.md describe one shared slot per grade in the real school's actual schedule, but nothing in the schema (no `UNIQUE(grade)` on `elective_blocks`) structurally prevents more than one. This spec does not invent a new violation for that scenario; it is flagged here as a gap for a future spec (or a P0 schema addition) to consider if it ever proves to matter in practice.

---

## Cross-References to Authoritative Docs

- **P1-OVERVIEW.md §2:** the `Violation` contract and `VIOLATION_*` kind table — `VIOLATION_BLOCK_INTEGRITY` is already listed there; this spec is the first to specify exactly when/how it fires across its five sub-cases (§2.2–§2.5 — no new kind needed, per §2.6, mirroring FEAT-014's precedent).
- **P1-OVERVIEW.md §4:** canonical grain — this spec's §2's own framing note that `check_block_integrity` intentionally straddles both the cell grain (room-side checks) and the teacher-slot grain (teacher-free checks) within one function, restricted to a block's own two cells/teachers rather than the whole grid.
- **P1-OVERVIEW.md §5:** the pure/no-Flet/no-commit contract and this function's phase-level signature.
- **P1-OVERVIEW.md §7:** dependency reasoning — FEAT-015 depends on FEAT-011 as a sibling, not a chain; sibling to FEAT-012/013/014.
- **P1-OVERVIEW.md §8:** domain-invariant recap — elective-block correctness is this function's entire reason for existing (via SPEC.md fact 3, cited there).
- **FEAT-011.md §3, §5, §7:** the explicit hand-off of block-integrity enforcement to this spec ("`check_conservation` only sees 'this cell has one row,' never inspecting `block_id`..."); the FK-trusting defensive stance this spec's §5 reuses.
- **FEAT-013.md §A.3, §7:** the elective-block same-teacher failure mode already resolved and caught by `check_teacher_clashes`; the explicit hand-off of "whether the right two teachers/rooms are paired" to this spec; the direct source for §2.4/§4.5's dual-reporting resolution.
- **FEAT-014.md §1, §2.5, §3:** the "provable, not just a UI convention" framing this spec's §1 reuses; the "reuse one kind, distinguish by detail" precedent (§2.6); the NULL-room-as-incomplete-state resolution's direct analogy (§2.2) to a `class_masters` row existing but its P1 lock unfulfilled; the dual-reporting-with-FEAT-011 precedent (§2.3, §2.5).
- **CLAUDE.md law 4.5:** never hard-code structural numbers — not directly exercised (this function derives no totals), but it operates over the same `class_sections`-derived grid FEAT-011 establishes.
- **CLAUDE.md law 4.6:** assignment grain (teacher × day × period) — this function's room-side checks are an ordinary instance of the cell grain; its teacher-free checks are an ordinary instance of the teacher-slot grain, both narrowed to a block's own scope.
- **CLAUDE.md law 4.7:** errors are values — this function never raises for a timetable or data problem; a broken block is reported as `Violation`s, never an exception.
- **CLAUDE.md §7:** the elective-block domain invariant this function protects (via SPEC.md fact 3 and Req 1, both cited in §1).
- **MY_REQUIREMENTS.md §C.1:** the literal Computer/Biology elective-block requirement text this spec's §1/§2.1 are built on, including "I want this feature to be prominent in the project."
- **MY_REQUIREMENTS.md appendix (elective blocks):** "for 9-A & 9-B, the shared elective slot is Computer = Bilal, Biology = Sadia... For 10-A & 10-B... Computer = Bilal, Biology = Maryam" — the real example §2.1/§4.1 are built on.
- **SPEC.md §1 fact 3:** "Computer students (both sections) with the Computer teacher in one room, Biology students (both sections) with the Bio teacher in another... Moves as ONE unit" — the authoritative domain fact this spec's §2.1 resolution is anchored to.
- **SPEC.md §3:** `check_block_integrity`'s one-paragraph authoritative description; this spec's §2 is its full elaboration.
- **SPEC.md §5d, §9:** `move_block` and OR-Tools elective-block coupling — the P4/P6 consumers of this function's output (out of scope here, §7).
- **FEATURES_BACKLOG.md FEAT-015 entry:** the authoritative scope line ("both sections' slot consumed by electives, both teachers free, rooms don't collide") and functional goals this spec elaborates in full.
- **`docs/specs/P0_data_foundation.md` §2.1 (DDL):** `elective_blocks` table — `computer_room_id`/`bio_room_id` as nullable FKs to `class_sections`, the exact schema fact §2.1's resolution is built from.
- **`docs/specs/P0_data_foundation.md` §3.4:** "P0 defines the tables and FKs... P4 enforces the write-both-rows invariant... P0 does not enforce this; P4 does" — the direct source for this spec's §1 framing of why this function exists at all.
- **`docs/specs/P0_data_foundation.md` §2.2, §5.3:** `elective_blocks` remains empty after seed; "an elective block with incomplete teachers: if one teacher is NULL, the block is incomplete; handled by `check_block_integrity` in P1" — direct precedent this spec's §2.2 extends from teachers (`NOT NULL`, so never actually NULL in practice) to rooms (nullable, the actual incomplete-state trigger).

---

**End of FEAT-015 Spec**
