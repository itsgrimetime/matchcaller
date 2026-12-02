"""Refresh coordination helpers for the tournament display."""

from dataclasses import dataclass
from datetime import datetime
from math import ceil
from time import monotonic
from typing import Callable, Sequence

from textual.app import App

from ..models.match import MatchRow, MatchState, TournamentState


@dataclass(frozen=True)
class DisplaySnapshot:
    """Display state derived from a tournament state payload."""

    event_name: str
    title: str
    matches: list[MatchRow]
    total_sets: int
    ready_sets: int
    in_progress_sets: int
    last_update: str
    finals_pending: bool = False


def _count_matches(matches: Sequence[MatchRow], state: MatchState) -> int:
    """Count matches in the given effective display state."""
    return sum(1 for match in matches if match.effective_state == state)


def build_display_snapshot(
    data: TournamentState,
    *,
    timestamp: datetime | None = None,
) -> DisplaySnapshot:
    """Build a display snapshot from API/simulator tournament data."""
    now = timestamp or datetime.now()
    matches = [MatchRow(set_data) for set_data in data.sets]
    event_name = data.event_name
    tournament_name = data.tournament_name
    return DisplaySnapshot(
        event_name=event_name,
        title=f"{tournament_name} - {event_name}",
        matches=matches,
        total_sets=len(matches),
        ready_sets=_count_matches(matches, MatchState.READY),
        in_progress_sets=_count_matches(matches, MatchState.IN_PROGRESS),
        last_update=now.strftime("%H:%M:%S"),
        finals_pending=data.finals_pending,
    )


def build_error_timestamp(*, timestamp: datetime | None = None) -> str:
    """Build the last-update string for a failed fetch."""
    now = timestamp or datetime.now()
    return f"Error at {now.strftime('%H:%M:%S')}"


class RefreshController:
    """Own refresh scheduling and queued UI update bookkeeping."""

    def __init__(self, app: App[None], *, poll_interval: float) -> None:
        self.app = app
        self.poll_interval = poll_interval
        self._next_refresh_at: float | None = None
        self._refreshing = False
        self.has_snapshot = False
        self.refresh_failed = False
        self._ui_mutation_in_progress = False
        self._ui_update_pending = False

    @property
    def ui_busy(self) -> bool:
        """Return True while a UI mutation is in progress."""
        return self._ui_mutation_in_progress

    def start(
        self,
        *,
        update_display: Callable[[], None],
        fetch_tournament_data: Callable[[], None],
        fetch_alerts: Callable[[], None] | None = None,
    ) -> None:
        """Register periodic refresh timers with the Textual app."""
        def scheduled_refresh() -> None:
            self._next_refresh_at = monotonic() + self.poll_interval
            fetch_tournament_data()

        self._next_refresh_at = monotonic() + self.poll_interval
        self.app.set_interval(1.0, update_display)
        self.app.set_interval(self.poll_interval, scheduled_refresh)
        if fetch_alerts is not None:
            self.app.set_interval(15.0, fetch_alerts)
            fetch_alerts()

    def begin_refresh(self) -> bool:
        """Let an in-flight request finish before attempting another refresh."""
        if self._refreshing:
            return False
        self._refreshing = True
        return True

    def finish_refresh(self, *, succeeded: bool) -> None:
        self._refreshing = False
        self.refresh_failed = not succeeded
        self.has_snapshot = self.has_snapshot or succeeded

    def status_text(self) -> str:
        """Describe the data's freshness and the next automatic refresh."""
        if self._refreshing:
            if self.refresh_failed:
                return "Stale · retrying" if self.has_snapshot else "No data · retrying"
            return "Refreshing…"

        seconds = (
            max(0, ceil(self._next_refresh_at - monotonic()))
            if self._next_refresh_at is not None else None
        )
        if self.refresh_failed:
            status = "Stale" if self.has_snapshot else "No data"
            return f"{status} · retry {seconds}s" if seconds is not None else status
        return f"Refresh in {seconds}s" if seconds is not None else ""

    def begin_ui_mutation(self) -> None:
        """Mark a UI mutation as active."""
        self._ui_mutation_in_progress = True

    def mark_ui_update_pending(
        self,
        reason: str,
        *,
        log_fn: Callable[[str], None],
    ) -> None:
        """Queue one follow-up UI update when the current mutation completes."""
        if not self._ui_update_pending:
            log_fn(f"⏳ Deferring UI update while table mutation is active: {reason}")
        self._ui_update_pending = True

    def finish_ui_mutation(self, *, flush_update: Callable[[], None]) -> None:
        """Release the mutation lock and flush any queued UI update."""
        self._ui_mutation_in_progress = False
        if self._ui_update_pending:
            self._ui_update_pending = False
            self.app.call_later(flush_update)

    def refresh_now(self, *, fetch_tournament_data: Callable[[], None]) -> None:
        """Trigger an immediate refresh and notify the user."""
        if self._refreshing:
            return
        fetch_tournament_data()
        self.app.notify("Refreshing tournament data...")
