"""Refresh bus — audit remediation Stage 1.

Every P5 screen used to be built exactly once, inside app.py's main(), so a
successful mutation left the grid, the status bar and the validation panel
all showing pre-mutation data until the app was restarted. Working writes
looked like failures.

Screens now register a rebuild callback here, and every mutation calls
notify(). One write updates every view derived from it — CLAUDE.md law 4.1
("teacher-view and class-view are always regenerated from one source and
can never disagree") applied to the UI layer, where it was being violated,
not just to the data layer, where it never was.

Deliberately Flet-free so it is unit-testable without a UI (law 4.2).
Subscriber exceptions propagate: a screen that fails to rebuild is a
programming error and must surface, not be silently swallowed into a
half-refreshed window.
"""

from __future__ import annotations

from typing import Callable

Subscriber = Callable[[], None]


class RefreshBus:
    """Fan-out of 'the database changed' to every view that renders it.

    Subscribers fire in registration order, so app.py registers the
    page-repaint last — every panel has already rebuilt its controls by the
    time the repaint runs.
    """

    def __init__(self) -> None:
        self._subscribers: list[Subscriber] = []

    def subscribe(self, callback: Subscriber) -> Subscriber:
        """Register a rebuild callback. Returns it, so it can be used as a
        decorator or kept for an immediate first paint."""
        self._subscribers.append(callback)
        return callback

    def unsubscribe(self, callback: Subscriber) -> None:
        """Drop a callback whose screen is gone (e.g. a closed chain-move
        session), so it cannot rebuild controls detached from the page."""
        if callback in self._subscribers:
            self._subscribers.remove(callback)

    def notify(self) -> None:
        """Rebuild every subscribed view. Iterates a copy so a subscriber
        may unsubscribe itself mid-notify."""
        for callback in list(self._subscribers):
            callback()

    @property
    def subscriber_count(self) -> int:
        return len(self._subscribers)
