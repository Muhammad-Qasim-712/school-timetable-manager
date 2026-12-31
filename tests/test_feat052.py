"""RED-phase tests for FEAT-052 (resolve_violation_highlights -- the one
pure, testable unit behind the validation panel/cell-edit screens; the
screens themselves, per CLAUDE.md §6, are exercised manually, not via
pytest).

resolve_violation_highlights/CellHighlight do not exist yet in
timetable/views.py -- every test here is expected to fail with ImportError
until FEAT-052 is implemented. Imports are function-local so each test
fails individually.
"""


def test_resolve_highlights_class_section_ref_kinds(db):
    from timetable.models import Violation
    from timetable.views import CellHighlight, resolve_violation_highlights

    for kind in ("unassigned_cell", "split_regular_gap", "master_lock_missing"):
        v = Violation(kind=kind, day=2, period=3, detail="x", refs=[5])
        highlights = resolve_violation_highlights(db, v)
        assert highlights == [CellHighlight(class_section_id=5, day=2, period=3)]


def test_resolve_highlights_vacancy_has_no_period(db):
    from timetable.models import Violation
    from timetable.views import CellHighlight, resolve_violation_highlights

    v = Violation(kind="vacancy", day=2, period=None, detail="x", refs=[5])
    highlights = resolve_violation_highlights(db, v)
    assert highlights == [CellHighlight(class_section_id=5, day=2, period=None)]


def test_resolve_highlights_assignment_ref_kinds_lookup_real_class_section(
    golden_timetable_db,
):
    from timetable.models import Violation
    from timetable.views import CellHighlight, resolve_violation_highlights

    db = golden_timetable_db
    row = db.execute(
        "SELECT id, class_section_id, day, period FROM assignments "
        "WHERE class_section_id = 2 AND day = 1 AND period = 1"
    ).fetchone()
    assignment_id, cs_id, day, period = row

    for kind in (
        "double_booked_cell",
        "open_slot",
        "split_regular_overlap",
        "master_lock_wrong_teacher",
    ):
        v = Violation(
            kind=kind, day=day, period=period, detail="x", refs=[assignment_id]
        )
        highlights = resolve_violation_highlights(db, v)
        assert highlights == [
            CellHighlight(class_section_id=cs_id, day=day, period=period)
        ]


def test_resolve_highlights_teacher_clash_two_refs_two_highlights(golden_timetable_db):
    from timetable.models import Violation
    from timetable.views import resolve_violation_highlights

    db = golden_timetable_db
    id1, cs1 = db.execute(
        "SELECT id, class_section_id FROM assignments WHERE class_section_id = 2 AND day = 1 AND period = 1"
    ).fetchone()
    id2, cs2 = db.execute(
        "SELECT id, class_section_id FROM assignments WHERE class_section_id = 3 AND day = 1 AND period = 1"
    ).fetchone()

    v = Violation(kind="teacher_clash", day=1, period=1, detail="x", refs=[id1, id2])
    highlights = resolve_violation_highlights(db, v)

    resolved_cs_ids = {h.class_section_id for h in highlights}
    assert len(highlights) == 2
    assert resolved_cs_ids == {cs1, cs2}


def test_resolve_highlights_block_integrity_both_rooms(golden_timetable_db):
    from timetable.models import Violation
    from timetable.views import CellHighlight, resolve_violation_highlights

    db = golden_timetable_db
    # elective block id=1: grade '9', day=3, period=6, rooms cs=7 (comp), cs=8 (bio).
    v = Violation(kind="block_integrity", day=3, period=6, detail="x", refs=[1, 999])
    highlights = resolve_violation_highlights(db, v)

    assert set(highlights) == {
        CellHighlight(class_section_id=7, day=3, period=6),
        CellHighlight(class_section_id=8, day=3, period=6),
    }


def test_resolve_highlights_block_integrity_incomplete_block_one_room(
    golden_timetable_db,
):
    from timetable.models import Violation
    from timetable.views import CellHighlight, resolve_violation_highlights

    db = golden_timetable_db
    cur = db.execute(
        "INSERT INTO elective_blocks (grade, day, period, computer_teacher_id, "
        "bio_teacher_id, computer_room_id, bio_room_id) VALUES ('7', 4, 2, 1, 12, 3, NULL)"
    )
    db.commit()
    new_block_id = cur.lastrowid

    v = Violation(
        kind="block_integrity", day=4, period=2, detail="x", refs=[new_block_id]
    )
    highlights = resolve_violation_highlights(db, v)

    assert highlights == [CellHighlight(class_section_id=3, day=4, period=2)]


def test_resolve_highlights_non_cell_kinds_return_empty(db):
    from timetable.models import Violation
    from timetable.views import resolve_violation_highlights

    for kind in ("composition_mismatch", "count_under_target", "count_over_target"):
        v = Violation(kind=kind, day=None, period=None, detail="x", refs=[])
        assert resolve_violation_highlights(db, v) == []


def test_resolve_highlights_unrecognized_kind_fails_open(db):
    from timetable.models import Violation
    from timetable.views import resolve_violation_highlights

    v = Violation(kind="totally_made_up_kind", day=1, period=1, detail="x", refs=[1])
    assert resolve_violation_highlights(db, v) == []
