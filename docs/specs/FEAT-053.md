# FEAT-053 — Assignment Picker (Unassigned-Only + Search)

**Phase:** P5 (Flet UI)
**Feature:** FEAT-053 (`timetable/ui/assignment_picker.py`)
**Upstream deps:** FEAT-045 (`list_open_slots`, the entire data source for this screen).
**Downstream gates:** FEAT-055 (teacher management panel) embeds this picker as the "assign this open item" action.

CLAUDE.md §6's UI carve-out applies: this spec introduces no new pure logic of its own (unlike FEAT-050/051/052, each of which had a genuine gap to fill) — every piece of logic it needs (`list_open_slots`, `reassign`, `place_assignment`, `fill_tukra`) already exists, drafted and hardened in earlier specs. This is therefore the first P5 spec that is *entirely* a manual-QA screen, with no pytest acceptance-criteria section at all.

Drafted and self-hardened without a separate multi-turn CLARIFY interview, matching every prior spec's precedent.

---

## 1. Goal

FEATURES_BACKLOG.md's FEAT-053 entry: *"When assigning to a teacher, show only open slots of the 630 with a search box."* (Req 13.) Functional goals: *"Only unassigned slots shown. Search by class/section/subject/day/period."* SPEC.md §5f: *"This is the backing list for the assignment picker: when assigning work to a teacher, the dropdown shows only unassigned slots of the 630 — so double-booking is structurally impossible — with a search box to jump to the exact slot fast."* §7: *"Assignment picker: when giving work to a teacher, show only unassigned slots (of the 630) in the dropdown, with a search box filtering by class/section/subject/day/period so the exact slot is one type away. Prevents double-booking by construction."*

**This spec is deliberately thin.** `list_open_slots(db, search)` (FEAT-045.md §2.5/§2.6) already computes exactly the row set and search filtering this screen needs — the "structurally impossible to double-book" guarantee SPEC.md calls out is a direct, free consequence of the picker's dropdown *never containing* an already-filled cell to begin with, not something this screen's own code has to separately enforce.

---

## 2. Functional Requirements

### 2.1 The picker component — `timetable/ui/assignment_picker.py`

```python
def build_assignment_picker(page: ft.Page, db: sqlite3.Connection, teacher_id: int) -> ft.Control:
    """FEAT-053.md §2.1. A search box (ft.TextField, on_change re-queries
    list_open_slots(db, search=current_text)) above a scrollable list of
    the results, each rendered as
    '<class_section_name> day <day> period <period> [-- <subject_label>]'
    (the label suffix only shown when OpenSlot.subject_label is not
    None, i.e. for source='orphan' entries, FEAT-045.md §2.5) with a
    single 'Assign' action per row."""
```

No separate "browse all 630" mode — the picker's entire premise, per SPEC.md's own repeated phrasing (*"only unassigned slots,"* *"only open slots of the 630"*), is that a filled cell is never a selectable option here at all; editing a filled cell is FEAT-052's job, a different screen entirely.

### 2.2 Routing "Assign" by `OpenSlot.source`

**The one design decision this spec makes, and the reason FEAT-045.md's `OpenSlot.source` field exists at all** (added during this spec's own drafting — see FEAT-045.md §2.5's own note on the correction): picking a slot must call a different downstream function depending on which of the three `list_open_slots` categories it came from, since an orphan already has a subject decided and a gap does not.

```python
def assign_open_slot(db: sqlite3.Connection, slot: OpenSlot, teacher_id: int, subject_id: Optional[int] = None) -> None:
    """FEAT-053.md §2.2. Dispatches on slot.source (FEAT-045.md §2.5):
      - 'orphan': reassign(db, slot.assignment_id, teacher_id=teacher_id)
        -- the subject is already known (preserved from before the prior
        teacher departed, FEAT-045.md §2.2); subject_id here is optional
        and, if given, is passed through as an additional reassign()
        field so the picker can also let the user change the subject in
        the same action rather than requiring a second trip to FEAT-052.
      - 'regular_gap': place_assignment(db, slot.class_section_id,
        slot.day, slot.period, teacher_id, subject_id) -- subject_id is
        REQUIRED here (raises ValueError if None); a gap has no subject
        decided yet (FEAT-045.md §2.5's own 'None for genuine gaps').
      - 'tukra_gap': fill_tukra(db, slot.class_section_id, slot.day,
        slot.period, teacher_id, subject_id=subject_id) -- same
        requirement, or a label= path if the UI offers the custom-tukra
        text field instead of a subject dropdown for this branch
        specifically (CLAUDE.md law 4.4's own carve-out for tukra
        labels)."""
    if slot.source == "orphan":
        changes = {"teacher_id": teacher_id}
        if subject_id is not None:
            changes["subject_id"] = subject_id
        reassign(db, slot.assignment_id, **changes)
    elif slot.source == "regular_gap":
        if subject_id is None:
            raise ValueError("subject_id is required to fill a regular gap")
        place_assignment(db, slot.class_section_id, slot.day, slot.period, teacher_id, subject_id)
    else:  # "tukra_gap"
        if subject_id is None:
            raise ValueError("subject_id (or a custom label, via the tukra-specific UI path) is required to fill a tukra gap")
        fill_tukra(db, slot.class_section_id, slot.day, slot.period, teacher_id, subject_id=subject_id)
```

**This one dispatch function is the spec's only piece of logic not already fully specified elsewhere — and it is thin by design**, a pure routing table over three already-hardened functions (FEAT-041's `reassign`, FEAT-051's `place_assignment`, FEAT-042's `fill_tukra`), introducing no new mutation semantics of its own.

---

## 3. Interaction Flow (manual-QA framing)

1. From a teacher-focused context (the teacher management panel, FEAT-055, or any future "give this teacher more work" entry point), the picker opens pre-scoped to that `teacher_id` (used only when the slot is actually assigned, §2.2 — the picker's *list*, per SPEC.md, is not itself filtered by teacher; it shows all open slots regardless of which teacher will eventually take one).
2. User types into the search box (e.g. `"9A Mon"`) → the list narrows live, reusing `list_open_slots`'s own search semantics (FEAT-045.md §2.6) exactly — no separate, second search implementation.
3. User clicks "Assign" on a row → for an orphan, the assignment completes immediately (subject already known); for a gap, a subject picker (dropdown, or the tukra custom-label field per CLAUDE.md law 4.4) appears first, then completes.
4. The picker closes; the caller's own screen (wherever it was opened from) refreshes its grid/status bar/panel — this spec does not own that refresh, only triggers it via the same functions every other P4 mutation already does.

---

## 4. Manual QA Checklist

- [ ] The picker's list never contains a cell that is already filled — spot-checked against the real DB, not just visually.
- [ ] Typing `"9A Mon"` narrows the list to Monday's open slots for class-section `"9-A"` only (the same hyphen-normalization proof FEAT-045.md §4 already covers at the function level; here, confirmed the UI actually surfaces it correctly end-to-end).
- [ ] Assigning an orphaned slot completes without prompting for a subject (already known, shown in the row's own label).
- [ ] Assigning a regular-gap or tukra-gap slot prompts for a subject (or custom label, tukra-gap only) before completing.
- [ ] After assignment, the picked slot no longer appears in the picker's list on a fresh open (it is no longer "open").
- [ ] A search matching zero results shows a clear empty state, not a blank/broken list.

---

## 5. Out-of-Scope

- **Editing an already-filled cell** — FEAT-052.
- **Any new search algorithm** — reuses `list_open_slots`'s own `_slot_matches_search` (FEAT-045.md §2.6) exactly; this spec does not filter results a second time or add additional criteria.
- **The teacher management panel that hosts this picker** — FEAT-055.
- **A "browse all 630, filled or not" mode** — explicitly against SPEC.md's own repeated "only unassigned" framing (§1).

---

## 6. Open Questions

1. **Whether `assign_open_slot`'s optional `subject_id` override for the `"orphan"` branch is actually needed**, given a caller wanting to *also* change the subject of an about-to-be-reassigned orphan could just call `reassign` directly with both fields, bypassing this dispatch function entirely. Kept for now as a convenience (one picker action instead of "assign, then separately edit the subject") — if real usage shows nobody uses it this way, it is a safe, non-breaking removal later (a smaller optional parameter, not a signature it would be costly to walk back).

---

## Cross-References to Authoritative Docs

- **CLAUDE.md law 4.4:** canonical IDs, never free text — restated for the one legitimate exception (a tukra-gap's custom label) this picker's subject step must accommodate.
- **CLAUDE.md §6:** UI exercised manually — the reason this spec, unlike FEAT-050/051/052, has no pytest acceptance-criteria section at all: it introduces no new pure logic.
- **`docs/specs/FEAT-045.md` §2.2, §2.5:** `reassign`'s legal-field scope (reused by the `"orphan"` branch), and `OpenSlot.source`'s exact three values and the correction note explaining why the field exists — added specifically because this spec needed it.
- **`docs/specs/FEAT-041.md`:** `reassign`, the `"orphan"` branch's downstream call.
- **`docs/specs/FEAT-051.md` §2.2:** `place_assignment`, the `"regular_gap"` branch's downstream call.
- **`docs/specs/FEAT-042.md` §2.2:** `fill_tukra`, the `"tukra_gap"` branch's downstream call.
- **SPEC.md §5f, §7:** the authoritative "only unassigned slots, with search, prevents double-booking by construction" description this spec elaborates.
- **FEATURES_BACKLOG.md FEAT-053 entry:** the authoritative scope line and dependency graph this spec sits inside.

---

**End of FEAT-053 Spec**
