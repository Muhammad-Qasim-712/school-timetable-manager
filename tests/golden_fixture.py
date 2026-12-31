"""Golden regression fixture construction — docs/specs/FEAT-016.md Part B.

Test-only helper, not part of timetable/ (building a complete timetable by
hand-coded insertion is a test-fixture concern; the running app builds
timetables interactively via the P5 builder screen, out of this spec's
scope per FEAT-016.md §7).

build_golden_timetable(db) implements FEAT-016.md §2.9's construction
strategy against an already-seeded connection (the test seed:
27 teachers + sentinel, 16 subjects, 18 class-sections) and commits the
result: all 630 cells filled (570 regular + 60 tukra), the 10-A/10-B
split-regular slot (§2.8), both grade 9/10 elective blocks, and 3
synthesized class_masters rows (§2.7). Never modifies target_periods
anywhere, in the seed or in the fixture (§2.4.5).
"""

DAYS = range(1, 6)

# Structure is READ FROM THE DATABASE, not duplicated here. These two
# tables used to be hard-coded copies of tests/fixtures/test_seed.sql, which meant
# replacing the seed with the school's real roster would have silently made
# this fixture build a timetable for a school that no longer existed, while
# every assertion kept passing. Derived in id order, so the construction
# order — and therefore the pinned check_period_counts output — is identical
# to the hard-coded version on the current seed.
def _section_capacity(db):
    """id -> (capacity, extras), straight from class_sections."""
    return {
        cs_id: (capacity, extras)
        for cs_id, capacity, extras in db.execute(
            "SELECT id, capacity, extras FROM class_sections ORDER BY id"
        ).fetchall()
    }


def _teacher_targets(db):
    """id -> target_periods for every real teacher (the id-0 Unassigned
    sentinel is never a construction candidate)."""
    return {
        tid: target
        for tid, target in db.execute(
            "SELECT id, target_periods FROM teachers WHERE id != 0 ORDER BY id"
        ).fetchall()
    }



# Subject rotation for "ordinary" cells — not load-bearing for any P1 check
# (FEAT-016.md §2.9 step 4/5), chosen only for curricular plausibility.
_CORE_SUBJECTS = [1, 2, 3, 9, 10, 4, 5, 6]  # Eng,Urdu,Math,Isl,SSt,GSc,Phys,Chem
_TUKRA_SUBJECTS = [15, 14, 16, 12]  # PT, Tables, GK, Nazra

# Designated to absorb the unavoidable 15-period gap (§2.4.5) once every
# other teacher's own target is exhausted (see the comment at the point
# this list is actually consumed, below).
_OVERFLOW_TEACHERS = [20, 3]  # Rabia, Umair


def _subject_rotation(capacity, extras):
    regs = (_CORE_SUBJECTS * ((capacity // len(_CORE_SUBJECTS)) + 1))[:capacity]
    tuks = (_TUKRA_SUBJECTS * ((extras // len(_TUKRA_SUBJECTS)) + 1))[:extras]
    return regs + tuks


def build_golden_timetable(db):
    """Build the golden regression fixture on top of an already-seeded
    connection and commit it. See module docstring and FEAT-016.md §2.6-2.9.
    """
    cur = db.cursor()
    section_capacity = _section_capacity(db)
    targets = _teacher_targets(db)
    budget = dict(targets)
    busy_teacher_slot: set[tuple[int, int, int]] = set()
    placed_cells: set[tuple[int, int, int]] = set()

    def insert(
        teacher_id,
        cs_id,
        day,
        period,
        slot_type,
        subject_id,
        group_type="single",
        block_id=None,
    ):
        cur.execute(
            "INSERT INTO assignments (teacher_id, class_section_id, day, "
            "period, slot_type, subject_id, custom_subject, custom_short, "
            "group_type, block_id) VALUES (?, ?, ?, ?, ?, ?, NULL, NULL, ?, ?)",
            (
                teacher_id,
                cs_id,
                day,
                period,
                slot_type,
                subject_id,
                group_type,
                block_id,
            ),
        )
        busy_teacher_slot.add((teacher_id, day, period))
        if teacher_id in budget:
            budget[teacher_id] -= 1

    # --- §2.8: split-regular slot, 10-A(id=9)/10-B(id=10) period 4 ---
    # Modeled as combined_AB (both sections, same teacher per part) to avoid
    # a self-inflicted teacher clash — FEAT-016.md §2.8's resolved reading.
    for day in (1, 2, 3):
        for cs_id in (9, 10):
            insert(
                4, cs_id, day, 4, "regular", 11, group_type="combined_AB"
            )  # Zulfiqar/P.St
            placed_cells.add((cs_id, day, 4))
    for day in (4, 5):
        for cs_id in (9, 10):
            insert(
                5, cs_id, day, 4, "regular", 13, group_type="combined_AB"
            )  # Haroon/TJQ
            placed_cells.add((cs_id, day, 4))

    # --- §2.7: elective blocks (grade 9 and grade 10) ---
    cur.execute(
        "INSERT INTO elective_blocks (id, grade, day, period, "
        "computer_teacher_id, bio_teacher_id, computer_room_id, bio_room_id) "
        "VALUES (1, '9', 3, 6, 1, 12, 7, 8)"
    )
    insert(
        1, 7, 3, 6, "regular", 8, group_type="elective_block", block_id=1
    )  # Bilal/Comp
    placed_cells.add((7, 3, 6))
    insert(
        12, 8, 3, 6, "regular", 7, group_type="elective_block", block_id=1
    )  # Sadia/Bio
    placed_cells.add((8, 3, 6))

    cur.execute(
        "INSERT INTO elective_blocks (id, grade, day, period, "
        "computer_teacher_id, bio_teacher_id, computer_room_id, bio_room_id) "
        "VALUES (2, '10', 2, 5, 1, 2, 9, 10)"
    )
    insert(
        1, 9, 2, 5, "regular", 8, group_type="elective_block", block_id=2
    )  # Bilal/Comp
    placed_cells.add((9, 2, 5))
    insert(
        2, 10, 2, 5, "regular", 7, group_type="elective_block", block_id=2
    )  # Maryam/Bio
    placed_cells.add((10, 2, 5))

    # --- §2.7: 3 synthesized class_masters rows ---
    cur.execute(
        "INSERT INTO class_masters (id, teacher_id, class_section_id, subject_id) "
        "VALUES (1, 1, 1, 9)"  # Bilal, 6-A, Islamiat
    )
    cur.execute(
        "INSERT INTO class_masters (id, teacher_id, class_section_id, subject_id) "
        "VALUES (2, 6, 11, 2)"  # Farida, 4-A, Urdu
    )
    cur.execute(
        "INSERT INTO class_masters (id, teacher_id, class_section_id, subject_id) "
        "VALUES (3, 7, 15, 1)"  # Hassan, Class 1 (section IS NULL), English
    )
    for day in DAYS:
        insert(1, 1, day, 1, "regular", 9)
        placed_cells.add((1, day, 1))
        insert(6, 11, day, 1, "regular", 2)
        placed_cells.add((11, day, 1))
        insert(7, 15, day, 1, "regular", 1)
        placed_cells.add((15, day, 1))

    # --- §2.9 steps 4-6: fill every remaining regular and tukra cell ---
    teacher_order = list(targets.keys())

    def pick_teacher(day, period):
        # Greedy, per single cell (not per 5-day combo): among free,
        # budget>0 candidates, prefer the one with the largest remaining
        # budget. This converges most teachers exactly to target rather
        # than fragmenting many teachers' budgets across unusable leftovers.
        best = None
        for tid in teacher_order:
            if budget.get(tid, 0) <= 0:
                continue
            if (tid, day, period) not in busy_teacher_slot:
                if best is None or budget[tid] > budget[best]:
                    best = tid
        return best

    def pick_overflow_teacher(day, period):
        # ---------------------------------------------------------------
        # IMPLEMENTATION CHOICE, NOT A SPEC-MANDATED VALUE.
        #
        # FEAT-016.md §2.4.5 documents that the real seed's 27 teachers'
        # target_periods sum to 615, not 630 — a 15-period shortfall that
        # makes it mathematically impossible for every teacher to be
        # exactly at target while all 630 slots are filled. §2.9 step 6
        # states explicitly: "Exactly which teachers absorb this gap is a
        # construction-tooling detail, not something this spec dictates
        # row-by-row... whichever distribution is chosen becomes the
        # pinned, exact expected output for check_period_counts."
        #
        # This function is where that choice is actually made: once every
        # teacher's own target-based budget (pick_teacher, above) is
        # exhausted for a given cell, the remaining ~15 cells fall through
        # to _OVERFLOW_TEACHERS (Rabia id=20, Umair id=3), chosen only
        # because they carry no other structural role in this fixture and
        # have headroom under the physical 35-slots/week ceiling. Any other
        # choice of overflow teacher(s) would be equally valid per the
        # spec — this specific distribution is pinned only because this
        # script picked it, not because FEAT-016.md requires these two
        # teachers specifically. Do not read this as a hard requirement
        # when reconciling test failures against the spec.
        # ---------------------------------------------------------------
        for tid in _OVERFLOW_TEACHERS:
            if (tid, day, period) not in busy_teacher_slot:
                return tid
        for tid in teacher_order:
            if (tid, day, period) not in busy_teacher_slot:
                return tid
        return None

    for cs_id, (capacity, extras) in section_capacity.items():
        subs = _subject_rotation(capacity, extras)
        for period in range(1, capacity + extras + 1):
            slot_type = "regular" if period <= capacity else "tukra"
            subject_id = subs[period - 1]
            for day in DAYS:
                if (cs_id, day, period) in placed_cells:
                    continue
                tid = pick_teacher(day, period)
                if tid is None:
                    tid = pick_overflow_teacher(day, period)
                insert(tid, cs_id, day, period, slot_type, subject_id)

    db.commit()
