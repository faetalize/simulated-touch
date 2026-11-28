"""interpolated paths and steps that run on a schedule."""

from __future__ import annotations

import math
import time
from collections.abc import Callable, Iterable, Iterator, Sequence
from typing import Protocol, TypeVar

RATE = 120.0

Point = tuple[float, float]
T = TypeVar("T")


def linear(t: float) -> float:
    return t


def ease_in_out(t: float) -> float:
    return t * t * (3.0 - 2.0 * t)


def path(
    points: Sequence[Point],
    duration: float,
    rate: float = RATE,
    easing: Callable[[float], float] = ease_in_out,
) -> Iterator[Point]:
    """positions along the polyline through points, one per tick of rate.

    the easing spans the whole path, by distance travelled. the first point is
    left out, since that is where the contact already is; the last one is
    included. a path between equal points holds still.
    """
    if len(points) < 2:
        raise ValueError("a path needs at least two points")
    if duration < 0 or rate <= 0:
        raise ValueError("duration cannot be negative and rate must be positive")

    lengths = [math.dist(a, b) for a, b in zip(points, points[1:])]
    total = sum(lengths)
    steps = max(1, round(duration * rate))
    return (_along(points, lengths, easing(index / steps) * total) for index in range(1, steps + 1))


def _along(points: Sequence[Point], lengths: list[float], distance: float) -> Point:
    index = 0
    while index < len(lengths) - 1 and distance > lengths[index]:
        distance -= lengths[index]
        index += 1

    (ax, ay), (bx, by) = points[index], points[index + 1]
    fraction = distance / lengths[index] if lengths[index] else 1.0
    return ax + (bx - ax) * fraction, ay + (by - ay) * fraction


class Clock(Protocol):
    def now(self) -> float: ...

    def sleep(self, seconds: float) -> None: ...


class MonotonicClock:
    def now(self) -> float:
        return time.monotonic()

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)


class Timeline:
    """steps at exact offsets, in seconds, from the moment run() is called.

    each step waits for its own deadline, so slow steps and late wakeups do not
    push the following ones back. steps due at the same time run in the order
    they were added.
    """

    def __init__(self, clock: Clock | None = None) -> None:
        self._clock = MonotonicClock() if clock is None else clock
        self._steps: list[tuple[float, Callable[[], object]]] = []
        self.end = 0.0

    def at(self, seconds: float, step: Callable[[], object]) -> None:
        if seconds < 0:
            raise ValueError("a step cannot be scheduled before the start")
        self._steps.append((seconds, step))
        self.end = max(self.end, seconds)

    def follow(self, start: float, values: Iterable[T], step: Callable[[T], object], rate: float = RATE) -> float:
        """call step with each value, one per tick of rate, the first one at start.

        returns the time one tick after the last value, where the next part of a
        gesture can begin.
        """
        count = 0
        for value in values:
            self.at(start + count / rate, lambda value=value: step(value))
            count += 1
        end = start + count / rate
        self.end = max(self.end, end)
        return end

    def run(self) -> None:
        """run every step, then wait out the rest of the timeline."""
        start = self._clock.now()
        for seconds, step in sorted(self._steps, key=lambda item: item[0]):
            self._wait_until(start + seconds)
            step()
        self._wait_until(start + self.end)

    def _wait_until(self, deadline: float) -> None:
        # a loop, because a sleep may return early
        while (remaining := deadline - self._clock.now()) > 1e-6:
            self._clock.sleep(remaining)
