"""Collections that really overlap, for the tests of what makes a run fetchable (`Sandbox.fetch`, O99).

A collection counts itself in when it begins and out when it ends, and the last one to end decides whether the run
may be fetched from. If counting out is a step of its own, apart from that decision, a bug shows only when two
collections end close together. The helpers here run two `collect` calls on two threads and hold them at the exact
points that make the overlap the same on every run (a deadline on every wait, never a sleep).
"""

from __future__ import annotations

import itertools
import threading
from collections.abc import Callable
from typing import Any

WAIT_S = 30.0  # every wait is bounded: a hung overlap fails the test, never the run of the suite


class Parked:
    """The first `count` runs of a collection's copy step each stop once they have copied, until `release()`.

    The copies themselves run one after the other (a call parks before the next is started), as one harness's would.
    With `then_raise` a parked run fails once released, as a copy that fails at the end of its work does."""

    def __init__(self, count: int, *, then_raise: BaseException | None = None) -> None:
        self.arrived = [threading.Event() for _ in range(count)]
        self._go = threading.Event()
        self._calls = itertools.count()
        self._then_raise = then_raise

    def around(self, copy: Callable[..., Any]) -> Callable[..., Any]:
        def copy_then_wait(*args: Any, **kwargs: Any) -> Any:
            result = copy(*args, **kwargs)
            number = next(self._calls)
            if number < len(self.arrived):
                self.arrived[number].set()
                if not self._go.wait(WAIT_S):
                    raise TimeoutError("a parked collection was never released")
                if self._then_raise is not None:
                    raise self._then_raise
            return result

        return copy_then_wait

    def wait_for(self, number: int) -> None:
        assert self.arrived[number].wait(WAIT_S), f"collection {number} never reached the end of its copy"

    def release(self) -> None:
        self._go.set()


def decide_together(sandbox: Any, parties: int = 2) -> threading.Barrier:
    """Hold each collection at the moment it has taken its decision on whether the run is now fetchable, until
    `parties` collections have taken theirs: a collection that ends its count in a later step of its own then ends it
    only after every other has decided, and each sees the others still counted. Wraps `_fetchable_after`, whatever
    its arguments, and returns the barrier (the test aborts it on the way out)."""
    gate = threading.Barrier(parties, timeout=WAIT_S)
    decide = sandbox._fetchable_after

    def decided(*args: Any, **kwargs: Any) -> None:
        decide(*args, **kwargs)
        gate.wait()

    sandbox._fetchable_after = decided
    return gate
