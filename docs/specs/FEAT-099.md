# FEAT-099 — Steps You Click, and One Undo Per Press

**Phase:** P12 (continued)
**Feature:** FEAT-099 (`timetable/ui/blink.py`, `ui/chain_move.py`,
`ui/grid_dnd.py`, `ui/grid.py`, `ui/history.py`, `operations.py`, `importer.py`)
**Upstream deps:** FEAT-092 (the blink, `ChooserHooks`), FEAT-093 (the looping
blink), FEAT-094 (`PlanBody`, the docked panel), FEAT-097 (the action log).
**Schema:** unchanged. `db.py` is not touched.

---

## 1. Goal

Two reports from using P11 and P12 for real. They are unrelated in the code and
are shipped together only because they arrived together.

**The blink cycles the whole plan and cannot be stopped on one step.** Selecting
a plan starts the animation, which walks every step in turn, forever. The user
asked for the steps to be *links*: nothing blinks until a step is clicked, and
then that step's two cells blink "consistently until we click on next step". The
whole-plan walk-through is still wanted, but behind a button.

**Roll back undoes two changes at once.** After two edits, one press reverses
both.

The second is a **bug, not a missing feature** — see §3.1. That distinction is
the substantive finding of this round and is why the fix is four lines rather
than a rewrite of the history screen.

### 1.1 Settled with the user

| Question | Decision |
|---|---|
| What happens to the automatic walk-through | **Kept, behind a button.** The Replay button FEAT-092 already shipped becomes it. |
| How a clicked step should look | **Blink continuously**, until another step is clicked. Not a fixed number of flashes, not a static highlight. |
| A step whose cells are not on screen | **Switch the grid to show them.** |
| Links in the approval walk-through too | **Yes** — it is the screen where the user actually commits. |

---

## 2. The plan's steps become links

### 2.1 Why the loop was wrong, stated precisely

FEAT-093 §3 made the blink cycle "until the user acts", which fixed a real
problem: one pass was over before the user had found the row. But the unit it
loops over is the **plan**, so the only way to see step 3 twice is to watch
steps 1, 2 and 4 again in between. The animation was never the thing the user
wanted control of — the *step* was.

Both features are kept. The loop is what "Play all steps" now runs.

### 2.2 `BlinkController.start` gains `only`

```python
def start(self, plan, step_texts, *, passes=None, only: int | None = None) -> None
```

`only` narrows the sequence to `plan.steps[only]`. Three properties matter:

- **Numbering stays absolute.** `_one_pass` iterates `[(only, plan.steps[only])]`
  rather than re-enumerating from zero, so a clicked step 3 is badged `3`. A
  badge that restarted at 1 would contradict the written line beside it.
- **Cancellation is inherited, not added.** `start()` already bumps the
  generation counter, so clicking a second step stops the first step's pulse by
  the mechanism FEAT-092 §5.1 built. No new teardown, no new state.
- **The inter-pass gap changes.** `_CYCLE_GAP_MS` (700 ms) exists to separate
  one whole-plan pass from the next; between two blinks of the *same* cell it
  reads as a stall. With `only` set the gap is `_GAP_MS` (100 ms), giving a
  steady 400-on / 100-off pulse.

### 2.3 The step is wrapped, not replaced

`_as_step_link(text, index, on_click)` returns an `ft.Container` **wrapping the
existing `ft.Text`**, which stays the child untouched.

This is the whole design. `BlinkController._highlight` / `_restore` mutate
`value`, `weight` and `color` on those very objects (FEAT-092 §5.2), so
replacing the `ft.Text` with a button would have broken the seam; wrapping it
leaves the controller unaware that anything changed.

Two consequences that are easy to get wrong and are therefore specified:

- **The selection tint lives on the container.** The blink bolds and un-bolds
  the sentence every 400 ms, so during the off-phase the clicked step looks like
  every other line. `_mark_selected_step` tints the container, which the blink
  never touches.
- **An existing colour wins.** `_as_step_link` colours a line `PRIMARY` only
  when `text.color is None`. The walk-through already spends colour on ✓ done /
  ▶ current / · pending, and overwriting that would trade the more useful signal
  for the less useful one.

With no handler the container is not created at all and the line renders exactly
as before — which is right for the Class Editor's dialogs, as they have no grid
to blink against.

### 2.4 The seam

`ChooserHooks` gains a seventh field:

```python
on_step_clicked: Optional[Callable[[int, object, list], None]] = None
```

and `build_plan_walkthrough_body` gains a keyword-only `on_step_clicked` of the
same shape.

`step_texts` travels with the callback for the same reason `on_plan_selected`
carries it (FEAT-092 §3.1): both screens rebuild their texts — the chooser on
every plan selection, the walk-through on every approve and Back — so a caller
holding an earlier batch would be colouring widgets nothing renders. Passing
only `(index, plan)` would have compiled and then silently blinked dead controls
in the walk-through.

### 2.5 Selecting a plan no longer animates

`grid_dnd.on_plan_selected` calls `controller.stop()` where it used to call
`controller.start(...)`. Selecting a plan shows what it would do; it does not
move. The button labelled **Replay** becomes **Play all steps**, which is the
same handler and the same call.

### 2.6 Revealing a filtered-out row

The grid's search box filters rows out of the row list entirely, and a
filtered-out row has no entry in the registry — so a step touching it would run
its full cycle painting nothing. Scrolling cannot fix that; only widening the
filter can, which is why this is not left to `_bring_into_view`.

`_needs_revealing(controller, plan, step_index)` asks whether any of the step's
projected cells is absent from the registry. If so, `reveal()` runs first.

`reveal` is supplied by `grid.py` and required splitting its rebuild:

| function | header + rows | stops the blink | hides the panel |
|---|---|---|---|
| `rebuild_rows` | yes | no | no |
| `rebuild` | yes | yes | yes |

`rebuild` keeps today's behaviour and stays what `bus.subscribe` and the mode
toggle get — a commit fires `bus.notify()`, and a stale panel must not outlive
its rows (FEAT-094 §4). `reveal` clears the search field and calls `rebuild_rows`
only: tearing down the panel the user just clicked in would be absurd.

**Class-wise mode is not a factor.** Class mode registers no cells and has no
drag-and-drop, so a plan panel only ever exists in teacher mode.

---

## 3. One press, one action

### 3.1 The semantics were already correct

Worth stating plainly, because it changes what the fix is. FEAT-097 §1.2 and §8
already specify strict LIFO, one action per press, "after rolling back the top,
the next-newest becomes the top". `rollback_last_action` already pops exactly
one action. `ui/history.py` already renders one button per row with only
`is_top` enabled, and already re-queries afterwards so the next row lights up.

Nothing about the requirement or the screen was missing. What failed is that
**two user gestures were being recorded as one `action_log` row**, so a correct
single-action pop reversed both. No UI change is needed.

### 3.2 Root cause: a pointer that was written but never committed

`close_action` reset `action_recording.action_id` to `NULL` without committing.
Python's `sqlite3` opens an implicit transaction for that UPDATE and leaves it
pending. Every wrapped verb commits **inside** its own `recorded_action` block
(`reassign` → `db.commit()`), so the last *committed* value of the pointer is
the action's own id, and the reset never reaches disk.

The next `db.rollback()` then restores it — and previews roll back constantly:
`preview_reassign` runs on every dropdown change in the Edit-cell dialog, before
`reassign`. So the following verb's `open_action` saw an action already open,
returned `None`, and `recorded_action` **joined the stale action**. It does not
self-heal; a third gesture joins the same entry.

```
gesture 1: open(1) … commit … reset NULL (pending)
preview:   rollback                       → pointer is 1 again
gesture 2: open() sees 1 → joins action 1 → ONE entry, two edits
```

**The fix:** `close_action` commits the reset. Recording state is
per-connection bookkeeping, not part of the caller's edit, so it does not belong
in the caller's transaction.

This does **not** weaken the property FEAT-097 §4 claims — that a preview which
rolls back discards its own history entry with it. Ordering already guarantees
it: `recorded_action` calls `db.rollback()` *before* the `finally:
close_action(db)`, so the `action_log` row and its steps are already gone and
the commit lands on the pointer alone.

### 3.3 Two verbs that were never wrapped

`place_assignment` and `apply_timetable_import` commit writes to `assignments`
without opening an action. Their rows land with `action_id IS NULL`, and
`rollback_blocked_reason` counts exactly those — so adding one period by hand,
or importing once, disabled **every** Roll back button from then on,
permanently. FEAT-097 §5 lists both as verbs that must be wrapped; they were
specified and not built.

`place_assignment` takes the `@records("Added a period")` decorator.
`apply_timetable_import` uses `recorded_action` as a `with` block instead,
because its description carries the row count and a decorator's string is
static. `importer.py` imports only `timetable.views` and `operations.py` does
not import `importer`, so this adds no cycle.

### 3.4 Why 748 green tests said nothing

The blind spot is precise and worth recording, because it is the second time
this project has had a green suite over something the user could not use
(CLAUDE.md §6).

Every FEAT-097 action test is written as:

```python
with recorded_action(db, "Added a period"):
    put_column(db, 9, 4, 7, 11)
db.commit()          # AFTER the block — flushes close_action's reset
```

Production does the opposite: the verb commits **inside** the block, leaving the
reset pending. The tests were therefore exercising an ordering that never
occurs. No test ran `preview_* → verb → preview_* → verb` at all.

Additionally, `test_every_committing_verb_opens_an_action` parsed only
`operations.py`, so the unwrapped `apply_timetable_import` in `importer.py` was
invisible to the sweep FEAT-097 §5.1 asked to cover both. The sweep now parses
both files, and `place_assignment` is removed from `_ALLOWED_UNWRAPPED`.

### 3.5 One tidy-up in the screen

`on_roll` closed over the loop variable, so every row's handler meant "whatever
action is newest when you click me". Harmless while only the top row's button is
enabled, but the wrong thing to leave behind a strict-LIFO stack. The action id
is now bound per row and checked before popping.

---

## 4. Acceptance criteria

1. Selecting a plan starts no animation.
2. Clicking a step blinks that step's cells and no others, badged with that
   step's own number.
3. A clicked step keeps blinking until another step is clicked.
4. Clicking a second step stops the first.
5. "Play all steps" runs the whole-plan cycle exactly as FEAT-093 specified it.
6. The walk-through's steps are clickable and keep their ✓ / ▶ / · colours.
7. Clicking a step whose row is filtered out clears the filter, and does not
   close the plan panel.
8. Both existing chooser callers — the Class Editor's move and staffing flows —
   render exactly as before, with inert steps.
9. Two edits made through the Edit-cell dialog produce **two** history entries.
10. One press of Roll back reverses exactly one of them; the button then targets
    the one before it.
11. Adding a period by hand, or importing a timetable, leaves Roll back enabled
    and appears in the history.
12. The unwrapped-verb sweep covers `importer.py` as well as `operations.py`.
13. `db.py`, `validation.py`, `views.py`, `resolver.py` unmodified.
14. Suite green with zero skips, `ruff check .` clean, no new requirement.

## 5. Out of scope

- **Redo.** FEAT-097 §9 gave it up and this does not revisit it.
- **Non-top rollback.** Strict LIFO is the specified semantics (FEAT-097 §1.2);
  the user's request — "then rollback option should be shifted to second newest
  change" — is LIFO, not arbitrary selection.
- **Blinking a single day of a column.** No step carries a day; a regular
  subject moves as a whole week (FEAT-090), so there is no day to blink.
- **Class-mode drag and drop**, still.
- Reversing the `class_masters` / `elective_blocks` rows `remove_teacher`
  touches. The triggers watch `assignments` only, as FEAT-097 §9 records.

## 6. Amendments to earlier specs

- **FEAT-092 §3.1** — `ChooserHooks` gains a seventh field, `on_step_clicked`.
- **FEAT-092 §5** — `BlinkController.start` gains `only`; `_one_pass` takes it
  and preserves absolute step numbering.
- **FEAT-093 §3** — the continuous loop is no longer what a plan selection
  starts. It is what "Play all steps" runs. The looping itself is unchanged.
- **FEAT-093 §6** — "running the blink *during* the walkthrough" moves from out
  of scope to shipped, click-driven only.
- **FEAT-094 §4** — the teardown rule is unchanged, but `rebuild` is now split
  from `rebuild_rows`; only the former tears the panel down.
- **FEAT-097 §4** — `close_action` commits the recording pointer. The
  "nothing is committed here" wording in `recorded_action` is narrowed to the
  action row and its steps, which is what it always meant.
- **FEAT-097 §5** — `place_assignment` and `apply_timetable_import` are now
  actually wrapped, as that section always required.

## Cross-References

- `docs/specs/FEAT-092.md` — the projection, the controller, the colour model.
- `docs/specs/FEAT-093.md` — the looping blink, now behind a button.
- `docs/specs/FEAT-094.md` — `PlanBody` and the docked panel.
- `docs/specs/FEAT-097.md` — the action log, LIFO, and the two verbs §5 named.
- `docs/manual-tests/FEAT-099.md` — the by-hand checklist for this feature.
