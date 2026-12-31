# FEAT-050 — App Shell, Grid View, Teacher/Class Toggle, Conservation Status Bar

**Phase:** P5 (Flet UI)
**Feature:** FEAT-050 (`timetable/app.py` entry point, `timetable/ui/grid.py`, `compute_status_summary`)
**Upstream deps:** FEAT-020 (`generate_teacher_view`/`generate_class_view`, rendered read-only here).
**Downstream gates:** every other P5 feature (FEAT-051–055) adds a screen or interaction *on top of* the shell this spec establishes; none of them re-create it.

**A note on scope, stated up front because it differs from every P1–P4 spec so far:** CLAUDE.md §6 explicitly carves the UI layer out of the project's TDD/coverage mandate — *"UI (`app.py`, `ui/`) is exercised manually; don't chase coverage there."* This spec therefore does **not** end with a pytest acceptance-criteria list the way FEAT-040–045 did. It ends with a manual QA checklist (§5) for the screen itself, plus a small, genuinely pure, genuinely testable helper (`compute_status_summary`, §2.3) that CLAUDE.md law 4.2 requires to live *outside* `app.py`/`ui/` regardless — that one function keeps its own pytest-style acceptance criteria, because it is not UI code.

Drafted and self-hardened without a separate multi-turn CLARIFY interview, matching every prior spec's precedent.

---

## 1. Goal

FEATURES_BACKLOG.md's FEAT-050 entry: *"Flet entry point; grid view rendering both generators with a toggle; conservation status bar."* (Req A, 13.) Functional goals: *"Teacher↔class toggle. Live 'X/630 assigned · open · clashes' status bar."* SPEC.md §7: *"Grid view with a Teacher-wise ↔ Class-wise toggle (same data, two renders)... Conservation status bar (always visible): live headline like '628 / 630 assigned · 2 open · 0 clashes', recomputed after every change; clicking 'open' jumps to the open-slots list."*

**This is the first spec in the project that touches Flet at all.** Every module built so far (`validation.py`, `views.py`, `exports.py`, the not-yet-implemented `operations.py`) is explicitly Flet-free per CLAUDE.md law 4.2. This spec is where that boundary becomes concrete: `timetable/app.py` and `timetable/ui/` are the *only* places a Flet import is expected anywhere in the codebase, and everything they render is computed by calling the already-shipped, already-tested pure functions (`generate_teacher_view`, `generate_class_view`, and this spec's own `compute_status_summary`) — never by re-deriving the underlying SQL inline in a Flet event handler.

---

## 2. Functional Requirements

### 2.1 App shell — `timetable/app.py`

```python
def main(page: ft.Page) -> None:
    """FEAT-050.md §2.1. Entry point (CLAUDE.md §2: `python -m timetable.app`).
    Opens the real, on-disk DB via timetable.db (creating it via
    create_fresh_db on first run if data/timetable.db does not yet
    exist), builds the persistent shell (status bar + grid, this spec;
    other screens' navigation slots in without modification here, §6),
    and wires the toggle."""
```

The shell holds exactly two pieces of always-visible chrome for this spec: the **status bar** (§2.3, top of the page, per SPEC.md §7's "always visible") and the **grid** (§2.2, the main content area) with its **toggle control** (§2.2). No navigation rail/tabs for other screens is required *yet* — FEAT-050 is the base the later screens (builder, cell-edit, elective editor, teacher management, Export All) attach to, not a fully-tabbed shell built ahead of need (CLAUDE.md: don't design for hypothetical future requirements). §6 states explicitly what a later feature is expected to add without restructuring this one.

### 2.2 Grid + toggle — `timetable/ui/grid.py`

```python
def build_grid(page: ft.Page, db: sqlite3.Connection, mode: Literal["teacher", "class"]) -> ft.Control:
    """FEAT-050.md §2.2. Read-only rendering of generate_teacher_view(db)
    or generate_class_view(db) (FEAT-020, unmodified) into an ft.DataTable
    -- columns S.#/Name+heading/I..VII(+Total Ps for teacher mode), one
    row per TeacherViewRow/ClassViewRow. No click handlers, no cell
    editing (FEAT-052's job, out of scope here, §6)."""
```

**Column shape mirrors FEAT-030's `ConciseTeacherRow`/`ConciseClassRow` exactly** (same `cells: dict[int, str]` compressed-string content, same `S.#`/name-or-heading-first-column convention) — this spec does not invent a third rendering of the same underlying data; `build_grid` calls `generate_teacher_view`/`generate_class_view` directly (FEAT-020), not `build_concise_teacher_shape`/`build_concise_class_shape` (FEAT-030, which exists for *export* formatting, a different consumer with different needs — e.g. `S.#`/pre-joined name string — that happen to look similar but are a separate, already-tested code path this spec does not need to depend on). Reusing FEAT-020's raw output directly here, rather than FEAT-030's export shape, keeps this screen's only dependency the P2 layer it's actually described against (SPEC.md §7: *"Grid view... same data, two renders"* — the *same* two renders §4 already names, not a third).

**The toggle is a two-state `ft.SegmentedButton`/`ft.Tabs`** (`"Teacher-wise"` / `"Class-wise"`) whose `on_change` re-invokes `build_grid` with the new `mode` and replaces the content area — switching modes never re-queries anything beyond what `generate_teacher_view`/`generate_class_view` already do internally; there is no cached, UI-owned copy of the grid data between toggles (CLAUDE.md law 4.1 — the grid is *rendered*, never separately stored, restated here for the UI layer specifically since it's the first place that could tempt one).

### 2.3 Conservation status bar — `compute_status_summary` (pure, lives in `timetable/views.py`)

**Deliberately placed outside `app.py`/`ui/`, despite being "for" the status bar** — CLAUDE.md law 4.2 (*"NO Flet imports in these modules... this keeps the logic fully testable without a UI"*) applies to any pure computation regardless of which feature motivates it; this is the one piece of FEAT-050 that is not manual-QA-only (§5), because it is not UI code.

```python
@dataclass
class StatusSummary:
    total_expected: int   # Σ(capacity+extras)*5, never hardcoded 630 (CLAUDE.md law 4.5)
    assigned_count: int   # total_expected - unassigned_count
    open_count: int       # holes + orphans -- see resolution below
    clash_count: int      # double-booked-cell + teacher-clash -- see resolution below


def compute_status_summary(db: sqlite3.Connection) -> StatusSummary:
    """FEAT-050.md §2.3. Built entirely from run_all_validations(db)
    (FEAT-016) plus the same class_sections aggregate check_conservation
    already computes -- no new SQL invented, no violation re-derived by a
    parallel path (CLAUDE.md law 4.1)."""
    total_expected = db.execute(
        "SELECT SUM(capacity + extras) * 5 FROM class_sections"
    ).fetchone()[0] or 0
    violations = run_all_validations(db)
    by_kind = group_violations_by_kind(violations)
    unassigned_count = len(by_kind.get(VIOLATION_UNASSIGNED_CELL, []))
    open_slot_count = len(by_kind.get(VIOLATION_OPEN_SLOT, []))
    clash_count = len(by_kind.get(VIOLATION_DOUBLE_BOOKED_CELL, [])) + len(
        by_kind.get(VIOLATION_TEACHER_CLASH, [])
    )
    return StatusSummary(
        total_expected=total_expected,
        assigned_count=total_expected - unassigned_count,
        open_count=unassigned_count + open_slot_count,
        clash_count=clash_count,
    )
```

**Resolved: `open_count` = holes + orphans, exactly matching `len(list_open_slots(db))` (FEAT-045) in total, though computed independently here from `run_all_validations`'s own grouped output rather than by calling `list_open_slots` itself.** `VIOLATION_UNASSIGNED_CELL` (holes — genuinely no row yet, both pending-regular and pending-tukra, since `check_conservation` iterates all 7 periods regardless of `slot_type`, FEAT-042.md §2.1) and `VIOLATION_OPEN_SLOT` (orphans — an existing row pointing at the sentinel, FEAT-013.md §4.6) are exactly `list_open_slots`'s own two/three source categories collapsed back to a single count. This spec computes the count from `run_all_validations`'s output directly rather than calling `list_open_slots` and taking `len()` of it, because the status bar needs `assigned_count`/`clash_count` from the *same* validation pass anyway (a single `run_all_validations` call, not two separate scans) — stated explicitly as a deliberate implementation choice, not an accidental divergence from FEAT-045's own definition, since the *numbers* are guaranteed to agree (both are reading the identical, unmodified violation-producing functions on the identical `db` state within one synchronous call, mirroring FEAT-030.md §5.2's identical "same underlying value, independently obtained, still guaranteed equal" reasoning).

**Resolved: `clash_count` is deliberately narrow — only `VIOLATION_DOUBLE_BOOKED_CELL` and `VIOLATION_TEACHER_CLASH`, not every `Violation` kind.** SPEC.md's own example headline (*"628/630 assigned · 2 open · 0 clashes"*) is a **three-number summary**, not the full validation surface — `check_period_counts` (under/over target), `check_class_master_locks` (missing/wrong master), `check_split_regular` (gap/overlap), and `check_block_integrity` (block problems) remain real, visible violations, but SPEC.md §7 already assigns their detailed display to a *separate* component: *"Live validation panel listing clashes / vacancies / count mismatches / master-lock breaks; offending cells highlighted"* (FEAT-052, not this spec). "Clashes" in the terse headline specifically means "two things claim the same slot" — `VIOLATION_DOUBLE_BOOKED_CELL` (within one class-section's cell) and `VIOLATION_TEACHER_CLASH` (one teacher, two places) are the two kinds that are literally that; the rest belong to the panel's fuller breakdown, not this bar's one-line summary.

---

## 3. Interaction Flow (manual-QA framing, not a pytest scenario)

1. App launches → shell renders → status bar shows the live headline computed from the real, on-disk DB's current state → grid renders in whichever mode is the shell's default (teacher-wise, matching SPEC.md §7's own ordering: *"Teacher-wise ↔ Class-wise"*).
2. User clicks the toggle → grid re-renders in the other mode, same underlying data, status bar unchanged (toggling views never changes DB state, so the summary numbers don't move).
3. Clicking "open" in the status bar jumps to the open-slots list (SPEC.md §7) — this spec wires the click target only as far as *"exists and is clickable"*; the destination screen itself is FEAT-053's assignment picker (out of scope here, §6).

---

## 4. Acceptance Criteria — `compute_status_summary` only (the one pure, testable unit)

- [ ] `total_expected` matches `Σ(capacity+extras)*5` for the real seed (630) and is derived, never hardcoded (CLAUDE.md law 4.5) — verified via a synthetic `class_sections` fixture with a different total.
- [ ] Golden fixture (fully complete, zero violations): `assigned_count == total_expected`, `open_count == 0`, `clash_count == 0`.
- [ ] A fixture with N holes: `open_count` includes exactly N, `assigned_count` is `total_expected - N`.
- [ ] A fixture with an orphaned (sentinel-owned) row: `open_count` includes it, `assigned_count` is unaffected (the cell still has a row — CLAUDE.md law 4.1's own "orphaned, not deleted" fact means the cell counts as filled).
- [ ] A fixture with a genuine double-booked cell and a separate teacher-clash: `clash_count == 2`, and neither contributes to `open_count`.
- [ ] A fixture with only a `VIOLATION_COUNT_UNDER`/master-lock/split-regular violation and nothing else: `clash_count == 0`, `open_count == 0` — proves the deliberate narrowness of §2.3's resolution concretely, not just by assertion.

Test naming per CLAUDE.md §5/§6 convention: `test_compute_status_summary_total_expected_derived_not_hardcoded`, `test_compute_status_summary_golden_fixture_all_zero_open_zero_clash`, `test_compute_status_summary_holes_counted_as_open`, `test_compute_status_summary_orphan_counted_as_open_not_unassigned`, `test_compute_status_summary_double_booked_and_teacher_clash_counted`, `test_compute_status_summary_other_violation_kinds_excluded_from_clash_and_open`.

---

## 5. Manual QA Checklist (the screen itself — not pytest, per CLAUDE.md §6)

- [ ] App launches without error against a fresh, freshly-seeded DB and against the real, in-progress school DB.
- [ ] Status bar numbers visually match a hand-count on a small fixture DB.
- [ ] Toggle switches render distinguishably different layouts (teacher rows/periods-as-columns vs. class rows/periods-as-columns) without a visible flash of stale data.
- [ ] Grid scrolls/paginates sensibly for all 27 teacher rows / 18 class-section rows without layout breakage.
- [ ] Resizing the window does not crash or corrupt the grid (Flet desktop window resize).
- [ ] No Flet import appears anywhere outside `timetable/app.py`/`timetable/ui/` (spot-check via the same `ast`-based import-statement check FEAT-031's own test used, `test_export_all_contains_no_flet_import`'s pattern, run manually against `validation.py`/`views.py`/`exports.py`/`operations.py` if one wants a repeatable check rather than a purely visual one).

---

## 6. Out-of-Scope

- **Cell editing / click-to-edit** — FEAT-052.
- **The builder screen** (guided per-teacher assignment) — FEAT-051.
- **The open-slots list screen itself** (destination of the status bar's "open" click) — FEAT-053.
- **Teacher management panel, Export All button** — FEAT-055.
- **Elective block editor** — FEAT-054.
- **Any navigation chrome for screens this spec doesn't build yet** (tabs/rail for builder/elective-editor/teacher-management) — added by whichever later feature first needs it, without modifying this spec's shell contract (`main`'s status-bar-plus-grid layout stays intact as the "always visible" base SPEC.md §7 describes).
- **Persisting the toggle's last-selected mode across app restarts** — not requested by SPEC.md/backlog; defaults to teacher-wise every launch.

---

## 7. Open Questions

1. **Whether the status bar should recompute on a timer/poll, or only "after every change"** (SPEC.md §7's literal phrase) via an explicit refresh call from whatever mutation just happened. Resolved toward the latter — this is a single-user, offline, single-process desktop app (CLAUDE.md §1) with no external writer that could change `db` state without the app's own knowledge, so a timer-based poll would only add needless recomputation; every P4 mutation feature's commit verb is the natural trigger point for a `compute_status_summary` refresh call once P5 actually wires them together (FEAT-051 onward), not this spec's own concern since it has no mutations to react to yet.
2. **Whether `build_grid` should be memoized/cached between toggle flips** for performance. Resolved against for now (YAGNI) — at this data scale (630 total assignment rows, FEAT-030.md §8 Open Question 2's identical reasoning about per-cell query cost) a fresh `generate_teacher_view`/`generate_class_view` call per toggle is not a demonstrated problem; revisit only if real usage shows a visible lag.

---

## Cross-References to Authoritative Docs

- **CLAUDE.md law 4.1:** single source of truth — the reason the grid is rendered fresh from `generate_teacher_view`/`generate_class_view` on every toggle, never cached as a second copy.
- **CLAUDE.md law 4.2:** pure core, thin UI — the reason `compute_status_summary` lives in `timetable/views.py`, not `app.py`/`ui/`, despite being motivated by this UI feature.
- **CLAUDE.md law 4.5:** never hard-code 630 — the reason `StatusSummary.total_expected` is a derived query, restated for the UI-facing headline specifically.
- **CLAUDE.md §6:** "UI (`app.py`, `ui/`) is exercised manually; don't chase coverage there" — the reason this spec's own acceptance criteria (§4) are scoped to `compute_status_summary` only, with a separate manual QA checklist (§5) for the screen.
- **`docs/specs/FEAT-020.md`:** `generate_teacher_view`/`generate_class_view`'s row-set/order/totals, reused directly and unmodified by `build_grid`.
- **`docs/specs/FEAT-016.md`:** `run_all_validations`/`group_violations_by_kind`, the exact machinery `compute_status_summary` is built from.
- **`docs/specs/FEAT-045.md` §2.5:** `list_open_slots`, whose total count `StatusSummary.open_count` is guaranteed to equal, computed independently from the same underlying validation functions.
- **SPEC.md §7:** the authoritative UI description this spec elaborates (grid, toggle, status bar, "clicking open jumps to the open-slots list").
- **FEATURES_BACKLOG.md FEAT-050 entry:** the authoritative scope line and dependency graph this spec sits inside.

---

## Amendments (P8, 2026-08-08)

This spec shipped, and three parts of it were wrong in ways that only showed up
once a user tried to use the screen. Each is superseded rather than edited in
place, so the original reasoning stays readable next to what replaced it.

| This spec says | Superseded by | Why |
|----------------|---------------|-----|
| §2.2 — the grid is an `ft.DataTable` inside the content area | **FEAT-087** | A DataTable renders its rows as one indivisible widget, so a scroller wrapping one cannot scroll incrementally; 18 class rows were built and about 8 were reachable. Now an `ft.ListView` whose children are the rows, plus fixed column widths and a search box. |
| §2.3 — `StatusSummary`'s four fields, headline `"X/630 assigned · N open · M clashes"` | **FEAT-086** | The four fields are unchanged and still correct, but leading with `assigned_count` let the bar read `630/630` while 19 periods had no teacher. Three more fields (`empty_count`, `unstaffed_count`, `staffed_count`) split the total, and the headline leads with `staffed_count`. |
| §5 — "manual QA checklist, not pytest" for the screen itself | **FEAT-085** | The manual pass never happened, and the carve-out is what allowed 412 green tests over an unreachable core. Rendering is still not chased; **wiring is now tested** — reachability, event binding, refresh subscription, scrollability, and that the shell builds. |

Additionally, §2.1's shell now builds **nine tabs** (Class Editor, Grid, Builder,
Elective Blocks, Teachers, Open Slots, Validation, Generate, Import), maximises
the window at startup (FEAT-087 §3.3), and wires every screen to a `RefreshBus`
(**FEAT-080**) — §7 Open Question 1 resolved as predicted, by an explicit
refresh call from each mutation rather than a poll.

See **`docs/specs/P8-OVERVIEW.md`** for the audit these amendments come from.

---

**End of FEAT-050 Spec**
