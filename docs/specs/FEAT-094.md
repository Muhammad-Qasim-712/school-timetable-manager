# FEAT-094 — The Plan Docks Beside the Grid Instead of Covering It

**Phase:** P11 (continued)
**Feature:** FEAT-094 (`timetable/ui/grid.py`, `ui/chain_move.py`,
`ui/grid_dnd.py`)
**Upstream deps:** FEAT-093, FEAT-092, FEAT-090 (the chooser and walkthrough).
**Backend:** unchanged. `resolver.py`, `validation.py`, `operations.py` and
`db.py` are not touched.

---

## 1. Goal

FEAT-093 anchored the plan window to the top of the screen and made its backdrop
transparent. The user reports it still covers the grid, and they are right. The
approach could not have worked, which is worth writing down plainly because two
rounds were spent on it:

> **An `ft.AlertDialog` is an overlay.** It is drawn above the page, always.
> Anchoring it chooses *which part* of the grid it covers. It can never let the
> grid and the plan be seen at the same time.

The blink exists so a cascade can be *watched* instead of read. A window that
covers what it is describing defeats the feature it belongs to. So on the Grid
tab the plan stops being a dialog and becomes **part of the tab's own layout**,
where the two coexist by construction rather than by choosing a polite corner.

### 1.1 Settled with the user

| Question | Answer |
|---|---|
| Where should the plan live | **Beside the grid, on the right** — the grid then keeps its full height, so the most teacher rows stay visible. That matters because a `StaffStep` blinks two rows that can be far apart, and a shorter list makes it likelier that only one half of the pair is on screen. |
| Which screen does this run on | **Varies.** |

Together those give the design: **dock right, and fall back to a bottom strip
only when the window genuinely cannot fit both.** The grid is a fixed 1166px and
a usable plan panel is about 420px, so the fallback triggers below ~1600px — a
1920 screen gets the side panel with room to spare, a 1366-wide laptop gets the
bottom strip.

### 1.2 Why not let the grid scroll sideways

That would keep the side panel on every screen. It is rejected on purpose:
`grid.py`'s own docstring records that *one axis of scrolling, owned by one
control* is what finally made the teacher list reliable — before that, only the
first eight teachers were reachable and neither the wheel nor Page Down moved
it. Re-introducing a second scrolling axis to solve a layout problem would risk
that bug for a cosmetic gain.

---

## 2. The panel

`build_grid_with_toggle` returns this instead of a bare Column:

```python
ft.Column(expand=True, controls=[
    ft.Row(expand=True, controls=[
        grid_area,          # expand=True
        side_panel,         # width=_PANEL_WIDTH,  hidden
    ]),
    bottom_panel,           # height=_PANEL_HEIGHT, hidden
])
```

Both panels exist from the start and exactly one is ever visible, so showing a
plan is a `visible` flag rather than a re-parenting — no rebuild, and nothing for
a running blink to lose its grip on.

Which one is used is decided when the plan opens, from `page.width` (falling back
to `page.window.width`). An unknown width docks **beside**, the stated
preference.

`_PANEL_WIDTH = 420`, `_PANEL_HEIGHT = 280`, `_SIDE_PANEL_MIN_WIDTH = 1600`.

```python
class PlanHost:
    def show(self, controls: list[ft.Control]) -> None
    def hide(self) -> None
```

`rebuild()` calls `hide()`: a commit fires `bus.notify()`, the rows are replaced,
and a panel describing the timetable as it *was* must not outlive that.

### 2.1 The risk this carries

`rows_view` is an `ft.ListView(expand=True)` whose height has to stay bounded,
and CLAUDE.md §8 records that `expand=True` bounds it **only when the direct
parent is a `Column`/`Row`/`View`/`Page`**. Its direct parent is still the grid
Column; that Column now sits inside a Row, inside a Column, all expanding. That
should hold — every link in the chain is an allowed parent — but this is exactly
the class of bug that once stranded the last teachers, and it cannot be verified
here. It gets manual-test item 23 rather than a confident sentence.

---

## 3. Separating a plan's body from its dialog

Both dialogs already build their content and actions and assign them at the end,
so the split is mechanical:

```python
@dataclass
class PlanBody:
    controls: list[ft.Control]
    actions: list[ft.Control]

build_plan_chooser_body(...)     -> PlanBody
build_plan_walkthrough_body(...) -> PlanBody
```

`build_plan_chooser_dialog` and `build_plan_walkthrough_dialog` become thin
wrappers that put a `PlanBody` into an `ft.AlertDialog`.

**The Class Editor's move flow and the staffing flow keep their dialogs**, and
must render exactly as before — they have no grid behind them and nothing to
coexist with. That is the first test written, for both.

---

## 4. The whole flow stays in the panel

The chooser body renders into the panel. **"Use this plan" swaps the walkthrough
body into the same panel**, so approving steps never puts a dialog back over the
grid either. Commit → `bus.notify()` → `rebuild()` → the panel closes itself.
Cancel → panel hidden, blink stopped, provisional colour cleared, which is
exactly what the existing `on_close(False)` already does.

`open_drop_flow` gains a `host` parameter, supplied by `grid.py`'s `handle_drop`.

### 4.1 `anchor_top` is removed

`ChooserHooks.anchor_top` and its top-anchoring branch were added in FEAT-093 to
make the dialog less bad on the grid. With the panel, **nothing sets it**. Dead
code with a passing test is worse than no code, because the test keeps saying
something true about a feature nobody can reach. It is deleted along with its
two tests — the honest consequence of a better answer arriving, recorded here
rather than left behind.

---

## 5. Acceptance criteria

1. A drop opens a **panel**, not a dialog; `page.dialogs` gains nothing.
2. The panel docks beside the grid when the window is wide enough, underneath
   when it is not, and never over it.
3. An unknown window width docks beside.
4. The teacher list still scrolls to the last teacher with the panel open.
5. Selecting a plan still starts the blink, and it is watchable.
6. Approving steps happens in the same panel.
7. `bus.notify()` closes a stale panel.
8. Cancel clears the provisional colour and stops the blink.
9. Both dialogs render exactly as before for the Class Editor flows.
10. `anchor_top` is gone, with no dead references.
11. `resolver.py`, `validation.py`, `operations.py`, `db.py` unmodified.
12. Suite green with zero skips, `ruff check .` clean, no new requirement.

## 6. Out of scope

- Class-mode drag and drop.
- Docking the Class Editor's own plan dialogs — no grid behind them.
- Horizontal scrolling for the grid (§1.2).
- Any change to the planner, validator, operations layer or schema.

## 7. Amendments to earlier specs

- **FEAT-093 §2** — the top-anchored window is superseded and `anchor_top` is
  removed. Its §2.1 known limitation (a row hiding behind the window) no longer
  applies and is struck from the manual checklist.
- **FEAT-092 §3.1** — `ChooserHooks` loses `anchor_top`; the chooser gains a
  body/dialog split.
- **FEAT-050 §2.2** — the Grid tab's body is a Row with an optional panel, not a
  bare Column.

## Cross-References

- `docs/specs/FEAT-093.md` — the two attempts at making a dialog behave.
- `docs/specs/FEAT-092.md` — the gesture, the projection, the controller.
- `docs/manual-tests/FEAT-092.md` — items 22-25 cover this feature.
