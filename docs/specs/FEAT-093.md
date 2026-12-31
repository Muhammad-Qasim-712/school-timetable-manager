# FEAT-093 — Three Fixes From Using FEAT-092 For Real

**Phase:** P11 (continued)
**Feature:** FEAT-093 (`timetable/ui/blink.py`, `ui/chain_move.py`,
`ui/grid_dnd.py`)
**Upstream deps:** FEAT-092 (the gesture, the blink, `ChooserHooks`), FEAT-091
(`find_staffing_plans`), FEAT-090 (`find_resolution_plans`, the chooser).
**Backend:** unchanged. `resolver.py`, `validation.py`, `operations.py` and
`db.py` are not touched.

---

## 1. Goal

FEAT-092 shipped, was packaged, and was used. Three things came back and all
three are fair.

**The plan window sat on top of the grid.** The blinking it describes happened
behind it and could not be watched — the feature's whole point, *see the plan
rather than read it*, defeated by its own dialog.

**The blink ran once.** By the time you have found the right row it is over,
and the only way back is the Replay button.

**A slot could not be moved to an empty period of the same teacher.** It was
refused with "use Move to another slot… in the Class Editor". That flow exists
and does produce plans — which is exactly the problem: the same job done in two
places with two different gestures. In the user's words: *"Similar
functionalities on different place confuses the user."*

The third is the substantive one. The first two are what make the second half of
FEAT-092 usable at all.

### 1.1 The refusal was protecting nothing

FEAT-092 §1.1 established that a drop onto a *different* teacher's cell means two
things at once and that neither planner accepts both, so the teacher wins and the
period is advisory. That reasoning does not extend to a **same-teacher** drop,
and this feature is largely the consequence of noticing it:

| drop | planner | is the dropped-on period honoured? |
|---|---|---|
| different teacher's empty cell | `find_staffing_plans(db, cs, src_period, dst_teacher)` | no — advisory |
| **same** teacher's empty cell | `find_resolution_plans(db, cs, src_period, dst_period)` | **yes — exactly** |

A same-teacher drop is a *pure period change*, which is precisely and only what
`find_resolution_plans` answers. The refusal was turning away a question the app
could already answer perfectly.

`advisory_note` needs no change either: a move plan contains no `StaffStep`, so
it already returns `None` and renders no disclaimer. That branch was written for
a hypothetical caller (FEAT-092 §3.2) and this is that caller arriving —
`test_the_note_is_silent_on_a_plan_with_no_staffing_step` was already pinning it.

### 1.2 Settled with the user

| Question | Decision |
|---|---|
| Where should the plan window sit | **Top of the screen**, anchored top-centre with a see-through backdrop — guaranteed to clear the lower two-thirds of the grid on any screen size, including a 1366-wide laptop. |
| How should the repeating blink end | **Loop until the user acts.** It cycles while the window is open and stops the instant they switch plans, confirm, cancel or dismiss. No ceiling, no Replay needed. |

---

## 2. The plan window moves up, and stops dimming the grid

`ChooserHooks` gains one field:

```python
anchor_top: bool = False
```

When set, `build_plan_chooser_dialog` builds its `ft.AlertDialog` with

- `alignment=ft.Alignment.TOP_CENTER`,
- `barrier_color=ft.Colors.TRANSPARENT` — a modal dialog dims what is behind it
  by default, which would grey out the very blinking the window is explaining,
- `content_height=_CHOOSER_TOP_HEIGHT` (320) on the content Column, which
  already carries `scroll=ft.ScrollMode.AUTO`, so a long plan scrolls **inside**
  the window instead of growing down over the grid. Without the cap a six-step
  plan across three class-sections would reach as far down as it does today and
  the move would buy nothing.

All three properties were verified present on `ft.AlertDialog` in the installed
Flet 0.86.5 before being specified.

Default `False` keeps both existing callers — the Class Editor's move flow and
the staffing flow — rendering exactly as they do now. Asserted, not assumed.

### 2.1 A known limitation, recorded rather than hidden

The grid's auto-scroll brings a step's row into the ListView's viewport, and the
top of that viewport is now underneath the window. A step whose row scrolls to
the very top can therefore sit behind the dialog. The height cap keeps this to
the top few rows; the manual checklist gains an item for it. Fixing it properly
needs a scroll *alignment*, which Flet's `ListView.scroll_to` does not expose —
its parameters are `offset`, `delta`, `scroll_key`, `duration` and `curve`.

---

## 3. The blink loops until the user acts

> **Amended by FEAT-099 §2.1:** the loop is unchanged, but it is no longer
> what selecting a plan starts. It is what the "Play all steps" button runs.
> Selecting a plan now animates nothing; a step blinks when it is clicked.

```python
def start(self, plan, step_texts, *, passes: int | None = None) -> None
```

`None` (the default) means keep cycling; an integer runs that many passes, which
is what the tests use to stay deterministic.

`_run` wraps its existing per-step loop in a pass loop with `_CYCLE_GAP_MS = 700`
between passes, so one cycle is visibly distinct from the next. **Every existing
generation check stays exactly where it is.** That is already the cancellation
mechanism, so "stops the instant they switch plans, confirm, cancel or dismiss"
needs no new teardown at all — `stop()` is already called from all four paths
(FEAT-092 §5.5).

`_scrolled_to` is deliberately **not** reset between passes: re-scrolling to the
same row every cycle would make the list jump for no reason.

### 3.1 The safety cap

An unbounded `while` inside a coroutine that outlived a missed teardown would
spin forever. `_MAX_PASSES = 500` bounds it — roughly fifteen minutes for a
four-step plan, far past any real use — so a teardown bug degrades to a stopped
animation rather than a hot loop.

---

## 4. Both moves live on the teacher grid

`open_drop_flow` is restructured so the source column is resolved **first**, for
both kinds of drop, and only then is the planner chosen:

```
open_drop_flow
    ├─ resolve the source column      (tukra → refuse; ambiguous → "Which one?")
    └─ _offer_plans
         ├─ same teacher      → find_resolution_plans(db, cs, src_period, dst_period)
         └─ different teacher → find_staffing_plans(db, cs, src_period, dst_teacher)
```

The same-teacher refusal is deleted. Everything downstream is shared and
unchanged: the provisional red, Plan A/B/C, the blink, Replay, Confirm →
walkthrough → `commit_plan`, Cancel.

Two consequences worth stating:

- **The ambiguity check now covers same-teacher drops too**, because it sits
  above the split. Previously such a drop was refused before ever reaching it.
- **The two dead ends read differently.** A move that finds nothing is usually a
  locked period or a full week; a staffing change that finds nothing is usually
  the teacher having no room. Telling someone "no clash-free way to give this
  period to that teacher" after a same-teacher drop would describe something they
  did not ask for.

`src_period == dst_period` cannot occur: the source cell is filled, and filled
cells are not drop targets.

---

## 5. Acceptance criteria

1. The plan window is anchored to the top of the screen and does not dim the
   grid behind it.
2. A long plan scrolls inside the window rather than growing down over the grid.
3. Both existing chooser callers render exactly as before.
4. The blink cycles continuously while the window is open.
5. It stops immediately on plan switch, Confirm, Cancel and dismissal.
6. Dragging onto an empty cell in the **same** teacher's row offers plans, with
   the dropped-on period honoured exactly.
7. A same-teacher drop is never refused with a pointer to another screen.
8. An ambiguous source column asks "Which one?" on both paths.
9. The two paths report different dead ends.
10. `resolver.py`, `validation.py`, `operations.py`, `db.py` unmodified.
11. Suite green with zero skips, `ruff check .` clean, no new requirement.

## 6. Out of scope

> **Amended by FEAT-099 §2.3:** "running the blink during the walkthrough"
> below is now shipped — click-driven only, never automatic.

- Moving the **walkthrough** dialog as well. The blink runs during the chooser;
  the walkthrough is where steps are approved and nothing blinks behind it. A
  one-line follow-up if it turns out to be wanted.
- Running the blink *during* the walkthrough.
- Class-mode drag and drop.
- Any change to the planner, validator, operations layer or schema.

## 7. Amendments to earlier specs

- **FEAT-092 §2** — the same-teacher refusal described there is removed; that
  drop is now a period move. §1.1's "the teacher wins, the period is advisory"
  is narrowed to what it always actually described: a drop onto a *different*
  teacher.
- **FEAT-092 §3.1** — `ChooserHooks` gains a sixth field, `anchor_top`.
- **FEAT-092 §5** — `BlinkController.start` gains `passes`.

## Cross-References

- `docs/specs/FEAT-092.md` — the gesture, the projection, the controller.
- `docs/specs/FEAT-091.md` — `find_staffing_plans` and why its `period` is the
  origin.
- `docs/specs/FEAT-090.md` — `find_resolution_plans`, which answers the
  same-teacher drop exactly.
- `docs/manual-tests/FEAT-092.md` — items 17-21 cover this feature.
