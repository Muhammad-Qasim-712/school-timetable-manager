# FEAT-080 — Refresh Bus (one write repaints every view)

**Phase:** P8 (audit remediation, Stage 1)
**Feature:** FEAT-080 (`timetable/ui/refresh.py` — `RefreshBus`)
**Upstream deps:** none. This is deliberately the first P8 feature: every other
screen in the phase subscribes to it.
**Downstream gates:** FEAT-081, FEAT-082, FEAT-084, FEAT-086, FEAT-087 and every
existing P5 screen — all of them rebuild through this bus.

---

## 1. Goal

Close audit finding #2 (P8-OVERVIEW §1): **nothing on screen refreshed after a
write.** `app.py` built the status bar and every tab body exactly once, inside
`main()`. A successful mutation therefore left the grid, the status bar, the
validation panel and every panel derived from the same rows showing
pre-mutation data until the app was restarted — **working writes looked like
failures.** `builder.py`'s docstring claimed it re-rendered the grid and status
bar; no such code existed.

This is CLAUDE.md law 4.1 — *"teacher-view and class-view are always regenerated
from one source and can never disagree"* — applied to the UI layer, where it was
being violated, and not to the data layer, where it never was. The data layer
was always right; the screen was stale.

## 2. Functional Requirements

### 2.1 `RefreshBus` — `timetable/ui/refresh.py`

```python
Subscriber = Callable[[], None]


class RefreshBus:
    def subscribe(self, callback: Subscriber) -> Subscriber: ...
    def unsubscribe(self, callback: Subscriber) -> None: ...
    def notify(self) -> None: ...

    @property
    def subscriber_count(self) -> int: ...
```

Four properties are load-bearing and each is pinned by a test:

- **Registration order is fire order.** `app.py` subscribes `page.update`
  **last**, so every panel has already rebuilt its own controls by the time the
  repaint runs. A bus that fired in arbitrary order would repaint a window that
  is half-rebuilt.
- **`subscribe` returns the callback**, so it can be used as a decorator or kept
  for an immediate first paint (every screen calls its own `rebuild()` once
  after subscribing, rather than waiting for the first mutation).
- **`unsubscribe` exists** for screens that go away — a closed chain-move
  session must not keep rebuilding controls that are detached from the page.
- **`notify` iterates a copy**, so a subscriber may unsubscribe itself
  mid-notify without skipping its neighbour.

### 2.2 Placement — why `ui/` and not `views.py`

`refresh.py` lives under `timetable/ui/` because it exists only for the UI, but
it contains **no Flet import at all** and is a plain-Python unit test target
(CLAUDE.md law 4.2's reasoning, applied one level up: purity is about
testability, not about which directory a file sits in). Every other module in
`timetable/ui/` imports Flet; this one deliberately does not.

### 2.3 Subscriber exceptions propagate

`notify` does **not** wrap subscribers in `try/except`. A screen that fails to
rebuild is a programming error (CLAUDE.md law 4.7 — exceptions are for genuine
programming errors, violations are values), and swallowing it would produce
exactly the failure mode this feature exists to remove: a window that is
silently half-refreshed and looks like a broken write.

### 2.4 The contract every mutation now carries

Any screen that commits **must** call `bus.notify()` after the commit and never
before it — the preview/commit split (CLAUDE.md law 4.3) means the DB is only
authoritative after the commit verb returns.

## 3. Acceptance Criteria

- [ ] `notify()` calls every subscriber, in registration order.
- [ ] `notify()` is repeatable — a second call rebuilds everything again (a
      one-shot bus would work for the first write only).
- [ ] `unsubscribe` stops further rebuilds for that callback and leaves the
      others intact.
- [ ] A subscriber that unsubscribes itself during `notify` does not cause the
      next subscriber to be skipped.
- [ ] Every screen `app.py` builds is subscribed: `subscriber_count` after
      `main()` equals the number of tab bodies plus the status bar plus
      `page.update`.
- [ ] A write through any commit verb is visible in the status bar without a
      restart.

Tests: `test_refresh_bus_notify_calls_every_subscriber_in_order`,
`test_refresh_bus_notify_is_repeatable`,
`test_refresh_bus_unsubscribe_stops_further_rebuilds`,
`test_refresh_bus_subscriber_may_unsubscribe_itself_during_notify`,
`test_every_screen_subscribes_to_the_refresh_bus`,
`test_status_bar_reflects_writes_without_a_restart` (all in
`tests/test_ui_wiring.py`).

## 4. Out-of-Scope

- **Fine-grained/partial refresh** (only repainting the panels a given mutation
  could have affected). At this data scale a full rebuild of every panel is not
  a demonstrated problem, and a selective bus would reintroduce exactly the
  class of bug this feature removes — a view that "shouldn't have changed" and
  did. Revisit only if real usage shows a visible lag.
- **Undo/redo.** The bus carries no payload and no history; it says only "the
  database changed".
- **Any polling or timer.** Single-user, single-process, offline (CLAUDE.md §1):
  nothing can change the database without the app's own knowledge, so a poll
  would only add needless recomputation (FEAT-050 §7 Open Question 1, resolved
  the same way).

## Cross-References

- **CLAUDE.md law 4.1** — one source of truth; the reason a screen may never
  keep its own copy of schedule state and must rebuild from the DB instead.
- **CLAUDE.md law 4.2 / 4.3 / 4.7** — purity, preview-then-commit, and errors as
  values, all applied above.
- **`docs/specs/FEAT-050.md` §2.1** — the shell this bus is wired into.
- **`docs/specs/P8-OVERVIEW.md` §1 finding #2** — the defect this closes.

---

**End of FEAT-080 Spec**
