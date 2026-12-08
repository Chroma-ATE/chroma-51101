"""Software filtering and alarm evaluation (no GUI dependencies)."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from statistics import median

MEDIAN_CHOICES = [0, 3, 5, 7, 9]              # 0 = off
AVERAGE_CHOICES = [0, 2, 4, 8, 16, 32, 60]    # 0 = off


class ChannelFilter:
    """Median spike filter followed by a moving average, on valid values only.

    An invalid sample (TC open, over-range, ...) passes through as None and
    resets the filter so stale values are never mixed with new ones.
    """

    def __init__(self, median_n: int = 0, average_n: int = 0):
        self.median_n = median_n
        self.average_n = average_n
        self._med = deque(maxlen=max(1, median_n))
        self._avg = deque(maxlen=max(1, average_n))

    @property
    def active(self) -> bool:
        return bool(self.median_n or self.average_n)

    def reset(self) -> None:
        self._med.clear()
        self._avg.clear()

    def process(self, value: float | None) -> float | None:
        if value is None:
            self.reset()
            return None
        v = value
        if self.median_n:
            self._med.append(v)
            v = median(self._med)
        if self.average_n:
            self._avg.append(v)
            v = sum(self._avg) / len(self._avg)
        return v

    def describe(self) -> str:
        parts = []
        if self.median_n:
            parts.append(f"Med{self.median_n}")
        if self.average_n:
            parts.append(f"MA{self.average_n}")
        return "+".join(parts) or "None"


@dataclass
class AlarmConfig:
    low_on: bool = False
    low: float = 0.0
    high_on: bool = False
    high: float = 100.0
    open_on: bool = True


@dataclass
class AlarmEvent:
    event: str      # "ALARM" or "CLEAR"
    kind: str       # "HIGH", "LOW" or "OPEN"
    value: float | None
    limit: float | None


@dataclass
class AlarmState:
    active: set[str] = field(default_factory=set)

    def evaluate(self, value: float | None, status: str, cfg: AlarmConfig,
                 deadband: float) -> list[AlarmEvent]:
        """Update state for one sample; return the transitions it caused.

        HIGH sets at value >= high and clears below high - deadband.
        LOW sets at value <= low and clears above low + deadband.
        OPEN follows the logger's TC-open status. HIGH/LOW hold their state
        while the value is invalid (no reading to judge by).
        """
        ev: list[AlarmEvent] = []

        def set_(kind, limit):
            if kind not in self.active:
                self.active.add(kind)
                ev.append(AlarmEvent("ALARM", kind, value, limit))

        def clear(kind, limit):
            if kind in self.active:
                self.active.discard(kind)
                ev.append(AlarmEvent("CLEAR", kind, value, limit))

        # OPEN
        if cfg.open_on and status == "OPEN":
            set_("OPEN", None)
        else:
            clear("OPEN", None)

        # HIGH
        if not cfg.high_on:
            clear("HIGH", cfg.high)
        elif value is not None:
            if value >= cfg.high:
                set_("HIGH", cfg.high)
            elif value < cfg.high - deadband:
                clear("HIGH", cfg.high)

        # LOW
        if not cfg.low_on:
            clear("LOW", cfg.low)
        elif value is not None:
            if value <= cfg.low:
                set_("LOW", cfg.low)
            elif value > cfg.low + deadband:
                clear("LOW", cfg.low)
        return ev
