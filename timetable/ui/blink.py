"""On-grid preview of a resolution plan — docs/specs/FEAT-092.md §4-§5,
amended by FEAT-093 §3 (the loop) and FEAT-099 §2.2 (`only`, one step at a
time).

`describe_plan` already says what a plan does, one plain sentence per step. A
four-step cascade across three class-sections is still hard to hold in the head
as prose, so this module says the same thing on the grid: per step, the cells it
leaves and the cells it lands on, lit together, numbered, in step order.

Deliberately split in two. `cells_for_step` is a pure projection with no Flet in
it and no knowledge of how a plan was found; `BlinkController` owns timing,
colour and teardown and knows nothing about planning. Neither decides what a
drop *means* — that is `grid_dnd`'s single job.
"""

from __future__ import annotations

import asyncio

import flet as ft

from timetable.models import SENTINEL_TEACHER_ID
from timetable.resolver import StaffStep

# A teacher-grid cell. The grid's rows are teachers and its columns are
# periods, so this is the whole of a cell's identity.
CellKey = tuple[int, int]

_BLINK_MS = 400
_GAP_MS = 100
_SCROLL_MS = 200
# Long enough that one cycle reads as finished before the next begins; without
# it the loop looks like one long sequence rather than a repeat.
_CYCLE_GAP_MS = 700
# Cancellation is sound — every teardown bumps the generation — but an
# unbounded loop inside a coroutine that outlived a missed teardown would burn
# a core forever. This turns that bug into a stopped animation. ~15 minutes for
# a four-step plan, far past any real use.
_MAX_PASSES = 500

PROVISIONAL_COLOR = ft.Colors.ERROR_CONTAINER
_SOURCE_COLOR = ft.Colors.TERTIARY_CONTAINER
_DEST_COLOR = ft.Colors.PRIMARY_CONTAINER

_OFF_SCREEN = "  (not visible in this view)"


def cells_for_step(step) -> tuple[set[CellKey], set[CellKey]]:
    """The cells a step leaves, and the cells it arrives at.

    The two kinds of step land differently on this grid, and that difference is
    worth seeing:

        MoveStep    two periods of ONE row  — the same teacher, later or earlier
        StaffStep   ONE period of TWO rows  — same slot, different person

    Both sides are sets rather than single cells because a split-regular column
    (Req 12a) is held by two teachers across the week; blinking one of them
    would show half the truth.

    The sentinel is filtered from both sides. `generate_teacher_view` excludes
    teacher 0, so an unstaffed column has no row in this grid at all, and
    projecting one would produce a key that is never in the registry — a lookup
    that fails silently rather than loudly.
    """
    if isinstance(step, StaffStep):
        sources = {teacher_id for _, teacher_id in step.from_teachers}
        return (
            _cells(sources, step.period),
            _cells({step.to_teacher_id}, step.period),
        )

    teachers = {teacher_id for _, teacher_id in step.slot.teacher_days}
    return (
        _cells(teachers, step.from_period),
        _cells(teachers, step.to_period),
    )


def _set(control, **attrs) -> bool:
    """Apply presentation attributes, tolerating a control Flet refuses.

    Flet 0.86 marks some controls `_frozen` and raises `RuntimeError: Frozen
    controls cannot be updated` on any assignment. A drop crashed on exactly
    that, inside `set_provisional`, and an unhandled exception in a Flet event
    handler takes the whole gesture with it — the user lost the drop, the plan
    and the panel over a *colour*.

    The blink is decoration. A cell that cannot be tinted is a cosmetic loss;
    the drop flow behind it must still work. Returns whether the write landed,
    so callers can keep their restore bookkeeping honest.

    Deliberately narrow: only RuntimeError, which is what Flet raises here. A
    TypeError from a wrong value is a bug in this module and should still be
    loud.
    """
    try:
        for name, value in attrs.items():
            setattr(control, name, value)
        return True
    except RuntimeError:
        return False


def _cells(teacher_ids, period: int) -> set[CellKey]:
    return {
        (teacher_id, period)
        for teacher_id in teacher_ids
        if teacher_id != SENTINEL_TEACHER_ID
    }


class BlinkController:
    """Runs a plan's steps across the grid, one pair of cells at a time.

    `sleep` and `spawn` are injectable for one reason: the tests must be able
    to drive this without waiting 400 ms per step and without `pytest-asyncio`,
    which is not a dependency of this project (FEAT-092 §5.4). Tests pass a
    no-op sleep and a collector that captures the coroutine, then run it with
    stdlib `asyncio.run`.
    """

    def __init__(
        self,
        page,
        registry: dict[CellKey, ft.Container],
        rows_view,
        row_keys: dict[int, object],
        *,
        sleep=None,
        spawn=None,
    ) -> None:
        self.page = page
        # Held by reference, never copied: `build_grid_rows` clears and refills
        # this same dict on every rebuild, so a running sequence keeps
        # addressing live controls rather than orphaned ones.
        self.registry = registry
        self.rows_view = rows_view
        self.row_keys = row_keys
        self._sleep = sleep or asyncio.sleep
        self._spawn = spawn or (lambda fn, *args: page.run_task(fn, *args))

        # Bumping this is how a sequence is cancelled. A frame checks it and
        # returns, so two sequences can never interleave and no cell can be
        # left stuck — true by construction rather than by bookkeeping.
        self._generation = 0
        self._cells: dict[CellKey, tuple] = {}
        self._texts: list[tuple] = []
        self._provisional: set[CellKey] = set()
        self._scrolled_to: int | None = None

    # -- provisional -------------------------------------------------------

    def set_provisional(self, key: CellKey) -> None:
        """Mark the dragged cell. Survives the blink that runs over it."""
        container = self.registry.get(key)
        if container is not None and _set(container, bgcolor=PROVISIONAL_COLOR):
            self._provisional.add(key)

    def clear_provisional(self) -> None:
        for key in self._provisional:
            container = self.registry.get(key)
            if container is not None:
                _set(container, bgcolor=None)
        self._provisional.clear()

    # -- the sequence ------------------------------------------------------

    def start(
        self,
        plan,
        step_texts: list[ft.Text],
        *,
        passes: int | None = None,
        only: int | None = None,
    ) -> None:
        """Cancel whatever is running and play `plan` from step 1.

        `passes=None` means keep cycling for as long as the plan window is
        open — one pass was over before the user had found the row. An integer
        runs exactly that many, which is what the tests use to stay
        deterministic; the app never passes it.

        `only` narrows the sequence to a single step, which is what clicking a
        step in the written plan asks for: that step's two cells, pulsing until
        another step is clicked. Cancellation needs nothing extra — `start`
        already bumps the generation, so the previous step's pulse stops the
        moment a new one begins.
        """
        self.stop()
        self._generation += 1
        self._scrolled_to = None
        self._spawn(self._run, self._generation, plan, step_texts, passes, only)

    def stop(self) -> None:
        """Cancel and put every cell and line back the way it was found."""
        self._generation += 1
        self._restore()

    async def _run(
        self, generation: int, plan, step_texts, passes=None, only=None
    ) -> None:
        # One step repeating reads as a pulse, so it wants the short gap. The
        # 700 ms pause exists to separate one whole-PLAN pass from the next,
        # and between two blinks of the same cell it just looks like a stall.
        gap = _GAP_MS if only is not None else _CYCLE_GAP_MS
        for pass_number in range(passes if passes is not None else _MAX_PASSES):
            if generation != self._generation:
                return
            if pass_number:
                # Between cycles, not before the first one.
                await self._sleep(gap / 1000)
            await self._one_pass(generation, plan, step_texts, only)

    async def _one_pass(self, generation: int, plan, step_texts, only=None) -> None:
        # Numbering stays absolute: a clicked step 3 is badged "3", not "1".
        steps = (
            list(enumerate(plan.steps))
            if only is None
            else [(only, plan.steps[only])]
        )
        for index, step in steps:
            if generation != self._generation:
                return
            sources, destinations = cells_for_step(step)
            here = {key for key in sources | destinations if key in self.registry}
            off_screen = bool((sources | destinations) - here)

            if await self._bring_into_view(here):
                await self._sleep(_SCROLL_MS / 1000)
            if generation != self._generation:
                return

            for key in sources & here:
                self._paint(key, _SOURCE_COLOR, index + 1)
            for key in destinations & here:
                self._paint(key, _DEST_COLOR, index + 1)
            self._highlight(step_texts, index, off_screen)
            self._update()

            # A step with nothing on screen still takes its full turn, so the
            # written list and the grid stay in step (FEAT-092 §5.3).
            await self._sleep(_BLINK_MS / 1000)

            self._restore()
            self._update()
            if generation != self._generation:
                return
            await self._sleep(_GAP_MS / 1000)

    async def _bring_into_view(self, keys: set[CellKey]) -> bool:
        """Scroll to the first row this step touches, if it is not the row we
        scrolled to last. Returns whether a scroll was actually issued, so
        only the steps that move the list pay the settling time."""
        if not keys:
            return False
        teacher_id = min(teacher for teacher, _ in keys)
        if teacher_id == self._scrolled_to:
            return False
        scroll_key = self.row_keys.get(teacher_id)
        if scroll_key is None:
            return False
        # `scroll_to` is a COROUTINE in Flet 0.86 (CLAUDE.md §8's rule, which
        # `FilePicker.pick_files` taught this project). Called without await it
        # returned a coroutine object, warned once to stderr and scrolled
        # nothing — so "bring the row into view" had never actually worked.
        await self.rows_view.scroll_to(scroll_key=scroll_key, duration=_SCROLL_MS)
        self._scrolled_to = teacher_id
        return True

    # -- painting, and putting it back -------------------------------------

    def _paint(self, key: CellKey, colour: str, number: int) -> None:
        container = self.registry[key]
        first_touch = key not in self._cells
        if first_touch:
            # Snapshot what was THERE, not what "normal" means. The dragged
            # cell is provisional red underneath its blink, and one cell can
            # be step 1's destination and step 2's source; a blanket reset
            # would silently wipe the first and mis-restore the second.
            self._cells[key] = (container.bgcolor, container.badge)
        # ft.Badge's caption is `label`; there is no `text` field on it.
        painted = _set(container, bgcolor=colour, badge=ft.Badge(label=str(number)))
        if not painted and first_touch:
            # Nothing was changed, so there is nothing to put back. Keeping the
            # entry would have `_restore` try to write the same frozen control
            # on every frame for no reason.
            self._cells.pop(key, None)

    def _highlight(self, step_texts, index: int, off_screen: bool) -> None:
        if index >= len(step_texts):
            return
        text = step_texts[index]
        snapshot = (text, text.value, text.weight, text.color)
        attrs = {"weight": ft.FontWeight.BOLD, "color": ft.Colors.PRIMARY}
        if off_screen and _OFF_SCREEN not in (text.value or ""):
            attrs["value"] = f"{text.value}{_OFF_SCREEN}"
        if _set(text, **attrs):
            self._texts.append(snapshot)

    def _restore(self) -> None:
        for key, (bgcolor, badge) in self._cells.items():
            container = self.registry.get(key)
            if container is not None:
                _set(container, bgcolor=bgcolor, badge=badge)
        self._cells.clear()
        for text, value, weight, colour in self._texts:
            _set(text, value=value, weight=weight, color=colour)
        self._texts.clear()

    def _update(self) -> None:
        # A rebuild elsewhere can detach these controls mid-sequence; a repaint
        # that fails is not a reason to strand the grid mid-blink.
        try:
            self.page.update()
        except Exception:  # pragma: no cover - depends on Flet's page state
            pass
