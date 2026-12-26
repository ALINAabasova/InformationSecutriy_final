"""Turns a stream of good and bad samples into incidents."""
from enum import Enum


class Event(Enum):
    NONE = "none"
    OPEN = "open"
    CLOSE = "close"


class IncidentTracker:
    """Opens an incident after `needed` bad samples in a row
    and closes it after `needed` good samples in a row."""

    def __init__(self, needed: int = 3, active: bool = False) -> None:
        if needed < 1:
            raise ValueError("needed must be at least 1")
        self.needed = needed
        self.active = active
        self.streak = 0

    def update(self, is_bad: bool) -> Event:
        # Count samples that argue against the current state.
        self.streak = self.streak + 1 if is_bad != self.active else 0
        if self.streak < self.needed:
            return Event.NONE
        self.streak = 0
        self.active = not self.active
        return Event.OPEN if self.active else Event.CLOSE
