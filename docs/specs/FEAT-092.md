# FEAT-092 — Drag-and-Drop Staffing on the Teacher Grid, with On-Grid Plan Preview

**Phase:** P11
**Feature:** FEAT-092 (`timetable/ui/blink.py`, `ui/grid_dnd.py`, `ui/grid.py`,
`ui/chain_move.py`)
**Upstream deps:** FEAT-091 (`find_staffing_plans`, `StaffStep`), FEAT-090
(`ResolutionPlan`, `describe_plan`, `PlanSession`, the chooser and walkthrough
dialogs), FEAT-050 (the grid), FEAT-080 (RefreshBus).
**Backend:** unchanged. `resolver.py`, `validation.py`, `operations.py` and
`db.py` are not touched by this feature at all.

---

## 1. Goal

Two things, both in the Flet layer.

**A second entry point.** The planner can only be reached today by clicking a
cell and picking from a menu. The teacher grid is where staffing is actually
*read* — 26 rows, seven periods, who is free and who is not — and it is the
natural place to say "give that to her" by dragging it there.

**A way to see a plan instead of reading it.** `describe_plan` already produces
one plain sentence per step, and the chooser already numbers them. But a
four-step cascade across three class-sections is genuinely hard to hold in the
head as prose. The same four steps, blinking on the grid where the user already
knows the shape of the week, are not.

Nothing about *planning* changes. `find_staffing_plans` returns the same ranked,
already-validated plans; `commit_plan` writes them the same way.

### 1.1 What the grid cannot say

A teacher-grid cell is `(teacher, period)`. Dragging a filled cell onto another
teacher's empty cell therefore expresses **two** intents at once — a teacher
change and a period change — and neither planner entry point accepts both:

| function | target teacher | target period |
|---|---|---|
| `find_resolution_plans(db, cs, period, target_period)` | ✗ — emits `MoveStep` only, whose sole write is `UPDATE assignments SET period = ?` | ✓ |
| `find_staffing_plans(db, cs, period, teacher_id)` | ✓ | ✗ — `period` is the **origin** column; family (b) picks the destination itself |

Settled with the user rather than papered over: **the teacher wins and the
period is advisory** (§3.2). Honouring the dropped-on period as a constraint
would require a `target_period` parameter on `find_staffing_plans` — a backend
change, and out of scope (§9).

---

## 2. The gesture

Teacher mode only. Class mode is untouched.

**Source.** A period cell with non-empty text becomes an `ft.Draggable`
(`group="tt-slot"`, `data=(teacher_id, period)`). Click-to-edit is unchanged —
`ft.Draggable` wraps the existing container rather than replacing its
`on_click`.

**Target.** A period cell with *empty* text becomes an `ft.DragTarget`
(`group="tt-slot"`). Filled cells are deliberately **not** targets, so a drop
onto an occupied cell is inert: the drag springs back and no dialog opens. That
is not an oversight — an occupied cell is a different question ("swap these
two?") that this feature does not answer.

**On `on_accept`**, in order:

1. `(src_teacher_id, src_period)` comes from `e.src.data`; the target's own
   `(dst_teacher_id, dst_period)` from its closure.
2. **Same teacher** → a message dialog naming the other gesture. No planner call.
3. **Resolve the source column.** A teacher's period cell is `compress_days`
   output and carries no `class_section_id`, and it may span more than one class
   across the week (`"Phys/9A(1,2),GK/2B(3,4,5)"`). The rows are resolved the way
   `cell_edit.open_cell_edit_from_teacher_cell` already resolves them:
   - every row non-regular → a message: an extra period is one day's slack and
     has no week to re-staff. `load_weekly_slots` selects
     `WHERE slot_type = 'regular'`, so no planner would accept it anyway.
   - exactly one class-section → use it.
   - more than one → the existing **"Which one?"** chooser
     (`cell_edit.py:124-143`), then continue. A gesture cannot be interrupted
     mid-flight, so the ambiguity is resolved immediately after the drop rather
     than during it.
4. Paint the source cell **provisional** (§4) and open the plan dialog (§3).

Nothing is written anywhere in §2.

---

## 3. The plan dialog

### 3.1 Extended, not rebuilt

`build_plan_chooser_dialog` already renders every part of the requirement except
the labelling and the advisory sentence: ranked options, a numbered
plain-language step list from `describe_plan`, the first option preselected, and
a "Use this plan" button that opens the walkthrough. Rebuilding that as a
parallel dialog would have meant two things to keep in step.

It gains **one** optional keyword argument carrying a frozen dataclass, so the
seam is named in one place and the default path is provably untouched:

```python
@dataclass(frozen=True)
class ChooserHooks:
    plan_label:       Callable[[int, ResolutionPlan], str] | None = None
    note:             Callable[[ResolutionPlan], str | None] | None = None
    on_plan_selected: Callable[[int, ResolutionPlan, list[ft.Text]], None] | None = None
    on_close:         Callable[[bool], None] | None = None
    extra_actions:    tuple[ft.Control, ...] = ()
```

Both existing callers (`open_weekly_move_flow`, `staffing.open_staffing_flow`)
pass nothing and are byte-identical — pinned by
`test_the_plan_chooser_is_unchanged_for_its_existing_callers`.

`plan_label` produces **Plan A, Plan B, Plan C…** with step counts, in the
resolver's own ranking order, `value="0"` already preselecting Plan A.

`on_plan_selected` fires once at build and again on every radio change,
receiving the freshly built step `ft.Text` controls. `show_detail()` rebuilds
those controls on every selection, so handing them over *per selection* is what
keeps the blink's highlight from pointing at dead widgets.

`on_close(handed_off)` fires from Cancel (`False`), from "Use this plan"
(`True`), and from `on_dismiss` (`False`), so Escape and a scrim tap tear down
exactly as Cancel does.

`extra_actions` carries a **Replay** button. Re-selecting the same radio fires no
`on_change` at all, so without it the only way to watch the animation twice is to
switch plans and switch back.

### 3.2 The advisory sentence

The dropped-on period is never silently discarded. `grid_dnd.advisory_note`
builds a `(plan) -> str | None` closure, evaluated inside `show_detail()` and
rendered as the first line of the dialog body, so it re-states itself for
whichever plan is selected:

> *"You dropped on period 2. This plan keeps the subject at period 3 and clears
> WaleedM's period 3 instead."*

> *"You dropped on period 2. This plan moves the subject to period 6, where
> WaleedM is already free."*

> *"You dropped on period 2, and this plan uses period 2."*

It reads the staffing period **guarded** the way `_one_of_each_approach` guards
it (`resolver.py:852`):

```python
where = next((s.period for s in plan.steps if isinstance(s, StaffStep)), None)
```

A bare `next()` would be a latent defect even though `find_staffing_plans`
always emits exactly one `StaffStep`: `ChooserHooks` is shared, and the first
caller to pass `hooks` from the **move** flow — whose plans are `MoveStep`-only
by construction — would raise `StopIteration` inside a Flet event handler, where
it surfaces as a dead button rather than a traceback. Both existing `next()`
call sites in `resolver.py` carry a guard for the same reason.

### 3.3 Confirm and zero plans

"Use this plan" **is** Confirm. It opens `build_plan_walkthrough_dialog`, which
approves step by step, calls `commit_plan` — the single atomic write, which
refuses while any step is unapproved — and then `bus.notify()`. None of the
commit path is re-implemented.

Zero plans never reaches this dialog. `open_drop_flow` shows `_message_dialog`
with a single **Close** button and an honest sentence, provisional colouring
already reverted. An empty list is a real answer, not an error (FEAT-090 §2.6).

---

## 4. The cell colour state model

Exactly one visual state per cell, on the cell's `ft.Container`:

| State | `bgcolor` | `badge` | Lifetime |
|---|---|---|---|
| **normal** | `None` | `None` | default |
| **provisional** | `ft.Colors.ERROR_CONTAINER` | `None` | the dragged cell, from drop until cancel / dismissal / commit |
| **blink-source** | `ft.Colors.TERTIARY_CONTAINER` | `Badge(str(n))` | ~400 ms |
| **blink-destination** | `ft.Colors.PRIMARY_CONTAINER` | `Badge(str(n))` | the same ~400 ms |

Two blink colours because the source and destination blink **simultaneously as a
pair** and must still be tellable apart. The step number is overlaid on both
halves via `Container.badge`.

**Precedence: blink > provisional > normal.** The dragged cell is usually also
step 1's source; while it blinks it shows the blink colour, and on restore it
returns to *provisional*, not to normal.

### 4.1 Projecting a step onto cells

```python
cells_for_step(step) -> tuple[set[CellKey], set[CellKey]]   # CellKey = (teacher_id, period)
```

Pure, no Flet, dispatching on type:

| Step | sources | destinations |
|---|---|---|
| `MoveStep` | `(t, from_period)` for each distinct `t` in `slot.teacher_days` | `(t, to_period)`, same teachers |
| `StaffStep` | `(t, period)` for each distinct `t` in `from_teachers` | `(to_teacher_id, period)` |

So a `MoveStep` blinks **two columns of one row** and a `StaffStep` blinks **one
column across two rows** — the visual difference between changing *when* and
changing *who*, for free.

`SENTINEL_TEACHER_ID` is filtered from both sides: `generate_teacher_view`
excludes teacher 0, so an unstaffed column has no grid row and looking one up
would miss the registry silently. A split-regular column yields two or more
teachers on a side, which is why each half is a *set* of cells rather than one.

---

## 5. The blink controller

> **Amended by FEAT-099 §2.2:** `start` gains `only`, which narrows the
> sequence to a single step while keeping that step's absolute number on the
> badge. Cancellation is unchanged — the generation counter below already
> handles it. §3.1's `ChooserHooks` gains `on_step_clicked`.

```python
BlinkController(page, registry, rows_view, row_keys, *,
                sleep=asyncio.sleep, spawn=None)   # spawn defaults to page.run_task
```

`registry: dict[CellKey, ft.Container]` is populated by `build_grid_rows`;
`row_keys: dict[int, ft.ScrollKey]` holds one key per teacher row for
`scroll_to`.

### 5.1 Cancellation is a generation counter

`start` increments a counter and calls `spawn(self._run, gen, …)`; `_run`
returns at the top of every frame if `gen != self.generation`. `stop()`
increments it and restores. Two sequences therefore cannot interleave and no
cell can be left stuck — the requirement is true by construction rather than by
careful bookkeeping.

### 5.2 Restoring to a snapshot, never to a constant

A blanket reset to `bgcolor=None` would be wrong twice over: the dragged cell is
provisional *underneath* its blink, and one cell can be step 1's destination and
step 2's source. So the controller keeps

```python
_snapshot: dict[CellKey, tuple[ColorValue | None, Badge | None]]
```

and captures a cell's `(bgcolor, badge)` before painting it, if not already
captured. At the end of each frame — and inside `stop()` — every painted cell is
restored from the snapshot and its entry dropped. Restoring per frame means a
cell reused by the next step re-snapshots a state that is already correct, and a
provisional cell returns to **provisional**.

### 5.3 One frame

Generation check → `scroll_to` if needed, then settle → snapshot and paint the
pair with badges → highlight `step_texts[n-1]` → `page.update()` →
`await sleep(_BLINK_MS)` → restore cells and text → `await sleep(_GAP_MS)`.

`_BLINK_MS = 400`, `_GAP_MS = 100`, `_SCROLL_MS = 200`.

**Scrolling settles first.** `ListView.scroll_to` is fire-and-forget — it
returns `None` and cannot be awaited — so issuing it immediately before a 400 ms
lit window would spend the first half of the blink with the row still sliding.
A step that needs a scroll therefore sleeps `_SCROLL_MS` before painting. Steps
already on screen pay nothing.

**Off-screen and filtered out.** A `CellKey` absent from the registry means its
row was filtered out by the grid's search box; that half of the pair paints
nothing, its written line is suffixed *"(not visible in this view)"* for the
frame, and the timing is unchanged so text and grid stay in lockstep. A row that
merely scrolled out of view is brought back by `scroll_to`.

### 5.4 The async seam, and why there is no new dependency

`pytest-asyncio` is **not** installed and is **not** in `requirements.txt`;
`anyio` is present only because flet depends on it, and no test in the suite
uses `async`/`await`. Building the test suite on another package's transitive
dependency would be a hidden dependency, so instead both timing and scheduling
are injectable:

- `sleep` (default `asyncio.sleep`) — tests pass a no-op coroutine, so the suite
  never waits 400 ms.
- `spawn` (default `page.run_task`) — tests pass a collector that captures the
  coroutine instead of scheduling it.

Tests stay ordinary `def test_…` functions and drive the captured coroutine with
stdlib `asyncio.run`. `pytest-asyncio` is needed only for `async def` *test
functions*, which this design does not use. It also makes the cancellation test
exact rather than timing-dependent: capture plan A's coroutine, `start` plan B,
then run A's and assert it painted nothing.

### 5.5 Teardown

| Event | generation bumped | cells restored | provisional | dialog |
|---|---|---|---|---|
| plan switch | yes | yes | kept | stays open |
| cancel | yes | yes | **cleared** | popped |
| dismissed (Escape / scrim) | yes | yes | **cleared** | closed |
| confirm → walkthrough | yes | yes | kept until commit | walkthrough opens |
| commit | — | — | destroyed with the rows | `bus.notify()` → `rebuild()` |
| `bus.notify()` from anywhere | yes, via `rebuild()` | rows replaced | destroyed | — |

`rebuild()` clears and refills the **same** registry dict instance and bumps the
controller's generation, so a rebuild triggered from another screen stops the
animation rather than leaving it painting controls that are no longer on the
page.

---

## 6. Measured / still owed

Nothing in this feature can be verified here. Drag, drop, blink, badge and
scroll are precisely the interactive behaviour that synthetic input cannot reach
on this machine — a simulated click does not even switch a tab (CLAUDE.md §8) —
so a screenshot after synthetic input would be evidence of nothing.

`docs/manual-tests/FEAT-092.md` is therefore a deliverable of this feature, not
a formality, and it is written *before* the code. The automated suite pins the
projection, the controller's state machine, the drop's meaning and the dialog's
seams; the checklist is the only thing that can pin the gesture itself.

---

## 7. Acceptance criteria

1. A filled teacher-grid cell can be dragged onto a different teacher's empty
   cell; an occupied cell is not a drop target.
2. On drop the dragged cell is provisional red and stays red until confirm or
   cancel. Nothing is written.
3. Plans are offered as Plan A, Plan B, Plan C… in the resolver's ranking order,
   each labelled with its step count, Plan A preselected.
4. Selecting a plan shows the written numbered list **and** starts the on-grid
   blink automatically.
5. Per step the source and destination cells blink together, ~400 ms with a
   ~100 ms gap, with the step number overlaid and the matching written line
   highlighted.
6. Switching plans cancels the running sequence cleanly — no overlap, no cell
   left highlighted.
7. Confirm applies the selected plan through `commit_plan` and refreshes the
   grid.
8. Cancel reverts all provisional colouring and commits nothing.
9. Zero plans is stated plainly with only a Close button.
10. A step whose cells are off-screen still appears in the written list; the grid
    scrolls to it, or says it is not visible when its row is filtered out.
11. `resolver.py`, `validation.py`, `operations.py` and `db.py` are unmodified.
12. Full suite green with zero skips, `ruff check .` clean, no new requirement.

---

## 8. Out of scope

- **Class-mode drag and drop.** The class grid's cell is `(class, period)`,
  where a drop means something different again; it is not this feature.
- **Dropping onto an occupied cell.** Inert by construction (§2).
- **Swapping two teachers' duties by dragging one onto the other.** Unassign is
  the explicit path (FEAT-091 §8), and a drag that silently exchanged two
  people's weeks would be guessing.
- **Honouring the dropped-on period as a hard constraint.** It would need a
  `target_period` parameter on `find_staffing_plans` — a backend change.
- **Any change to the planner, the validator, the operations layer or the
  schema.**

## 9. Amendments to earlier specs

- **FEAT-090 §5** — `build_plan_chooser_dialog` gains one optional `hooks`
  argument. With `hooks=None` its behaviour is unchanged, which is asserted
  rather than assumed.
- **FEAT-050 §2.2** — the grid is no longer purely read-only in teacher mode:
  filled cells are drag sources and empty cells are drop targets. The rendering
  is still derived wholly from `generate_teacher_view`; no UI-owned copy of
  schedule state is introduced (CLAUDE.md law 4.1).

## Cross-References

- `docs/specs/FEAT-091.md` — `find_staffing_plans`, `StaffStep`, the two plan
  families, and why workload is advisory.
- `docs/specs/FEAT-090.md` — `ResolutionPlan`, `describe_plan`, `PlanSession`,
  the chooser and walkthrough dialogs.
- `docs/specs/P8-OVERVIEW.md` §5 — the Flet 0.86 platform facts, including why
  interactive behaviour cannot be verified on this machine.
- `docs/manual-tests/FEAT-092.md` — the by-hand checklist that closes this
  feature.
