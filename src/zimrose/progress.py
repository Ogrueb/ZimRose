"""Progress lines for long passes over a ZIM.

A pass over a large ZIM can run for hours; :class:`Progress` prints one line
to stderr every ``every`` seconds with the count done, the share of the total,
the time spent and an estimate of the time left. It prints nothing for passes
that finish before the first interval, so small ZIMs stay quiet.
"""

from __future__ import annotations

import sys
import time
from typing import Callable


def _clock(seconds: float) -> str:
    s = int(seconds)
    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}"


class Progress:
    """Throttled progress reporting: call :meth:`update` as often as you like."""

    def __init__(self, label: str, total: int | None = None, *, unit: str = "",
                 every: float = 15.0, log: Callable[[str], None] | None = None,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.label, self.total, self.unit, self.every = label, total, unit, every
        self._log = log if log is not None else (lambda s: print(s, file=sys.stderr, flush=True))
        self._clock = clock
        self.start = clock()
        self._next = self.start + every
        self.done = 0
        self.printed = 0

    def line(self, extra: str = "") -> str:
        spent = self._clock() - self.start
        unit = f" {self.unit}" if self.unit else ""
        if self.total:
            share = self.done / self.total
            text = f"{self.label}: {self.done:,}/{self.total:,}{unit} ({share:.1%}), {_clock(spent)} spent"
            if 0 < self.done < self.total:
                text += f", about {_clock(spent / self.done * (self.total - self.done))} left"
        else:
            text = f"{self.label}: {self.done:,}{unit}, {_clock(spent)} spent"
        return text + (f", {extra}" if extra else "")

    def update(self, done: int | None = None, *, add: int = 0, extra: str | Callable[[], str] = "") -> None:
        self.done = done if done is not None else self.done + add
        if self.every >= 0 and self._clock() >= self._next:
            self._next = self._clock() + self.every
            self._log(self.line(extra() if callable(extra) else extra))
            self.printed += 1

    def finish(self, extra: str = "") -> None:
        """Print a closing line, but only if the pass printed progress before."""
        if self.printed:
            self._log(self.line(extra))


def quiet(label: str, total: int | None = None, **kw) -> Progress:
    """A :class:`Progress` that never prints."""
    return Progress(label, total, every=-1, **kw)
