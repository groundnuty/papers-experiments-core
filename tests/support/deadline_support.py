"""Helpers for the tests of a cell's hard deadline (O34): a fake clock and process tracker for the escalation alone, and
the cell processes, the run to the cap and the kills sent, for the deadline through a sandbox on the fake host.

A real process in uninterruptible sleep cannot be made in a test: the escalation is driven by a fake process tracker,
and through the sandbox by the fake host's processes that ignore every signal (`FakeHost.unkillable`)."""

import sys
import threading
import time
import traceback
from collections.abc import Callable

from expcore_onedata.sandbox import cells, deadline
from expcore_onedata.sandbox.hostops import CmdResult

CELL_S = 1.5  # a cell's limit: more than the second a cell needs once prepared, and short for a test


class Clock:
    """A clock that moves only when the code under test sleeps."""

    def __init__(self) -> None:
        self.now = 100.0
        self.slept = 0.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds
        self.slept += seconds


class Processes:
    """A fake process tracker: the cell's processes and the kills sent to them. A kill ends a process unless it is
    wedged (in D state, a read waiting in the kernel), which ignores SIGTERM and SIGKILL alike until released. With a
    `clock` and `slow_s`, each listing takes `slow_s` of it, as a slow docker daemon's inspect does, and one given less
    time than that times out unknown; the time each listing and kill was given is kept."""

    def __init__(
        self, pids: dict[int, str], *, wedged: tuple[int, ...] = (), clock: Clock | None = None, slow_s: float = 0.0
    ) -> None:
        self.procs = {pid: {"pid": pid, "comm": comm, "state": "S", "start": str(pid)} for pid, comm in pids.items()}
        self.wedged = set(wedged)
        for pid in self.wedged:
            self.procs[pid]["state"] = "D"
        self.kills: list[list[int]] = []
        self.unknown = False
        self.clock, self.slow_s = clock, slow_s
        self.given: list[tuple[str, float]] = []

    def processes(self, timeout_s: float) -> list[dict] | None:
        self.given.append(("processes", timeout_s))
        if self.clock is not None and self.slow_s:
            self.clock.now += min(self.slow_s, timeout_s)
            if self.slow_s > timeout_s:
                return None
        return None if self.unknown else [dict(p) for p in self.procs.values()]

    def kill(self, procs: list[dict], timeout_s: float) -> None:
        self.given.append(("kill", timeout_s))
        self.kills.append(sorted(p["pid"] for p in procs))
        for p in procs:
            if p["pid"] not in self.wedged:
                self.procs.pop(p["pid"], None)

    def release(self) -> None:
        """The wedged read returns (an aborted connection ends it with an errno): the pending SIGKILL takes."""
        for pid in self.wedged:
            self.procs.pop(pid, None)
        self.wedged.clear()


class DecidedByTheClock:
    """The event a cell's timer waits on for its kill's outcome, its bounded waits taken by a fake clock: a wait that
    finds the outcome not decided takes all its seconds of the clock, at once, and says so. An unbounded wait is the
    real one, and the bounds asked for are kept."""

    def __init__(self, event: threading.Event, clock: Clock) -> None:
        self.event, self.clock, self.bounds = event, clock, []

    def set(self) -> None:
        self.event.set()

    def wait(self, timeout: float | None = None) -> bool:
        if timeout is None:
            return self.event.wait()
        self.bounds.append(timeout)
        if self.event.is_set():
            return True
        self.clock.now += timeout
        return False


def timers_by_the_clock(monkeypatch, clock: Clock) -> list[DecidedByTheClock]:
    """Every cell timer made from now on waits for its kill's outcome by `clock` (`DecidedByTheClock`); their events,
    in the order the timers were made."""
    real_timer, decided = cells.CellTimer, []

    def timer_by_the_clock(seconds, kill):
        timer = real_timer(seconds, kill)
        timer._decided = DecidedByTheClock(timer._decided, clock)
        decided.append(timer._decided)
        return timer

    monkeypatch.setattr(cells, "CellTimer", timer_by_the_clock)
    return decided


def escalation(clock: Clock, *, abort=None, grace_s: float = 3.0) -> tuple[deadline.Escalation, list]:
    """The escalation under test, and the list of what it was asked to do, in order, with the time each was given."""
    calls: list[tuple[str, float]] = []

    def aborting(timeout_s: float) -> dict:
        calls.append(("abort", timeout_s))
        return abort(timeout_s) if abort else {"ok": None, "why": "no FUSE mount"}

    return deadline.Escalation(grace_s=grace_s, abort=aborting, sleep=clock.sleep, clock=clock), calls


def steps(record: dict) -> list[str]:
    return [s["step"] for s in record["steps"]]


def cell_processes(world, sandbox, *, wedged: bool = False) -> dict[str, int]:
    """The cell's processes in the agent's cgroup beside its init and the init's `sleep` (the one docker-init started
    with the container): the cell's python, its child, and a grandchild in a session of its own (a detached worker);
    the python wedged in D when asked."""
    agent = world.host.containers[sandbox.names.agent]
    pids = {"sleep": agent.init_child, "python": 7002, "child": 7003, "grandchild": 7004}
    world.host.add_stat(pids["python"], "python", 6999, state="D" if wedged else "S")  # the exec's, not the init's
    world.host.add_stat(pids["child"], "python", pids["python"])
    world.host.add_stat(pids["grandchild"], "worker", pids["child"])
    world.host.add_cgroup(agent, [agent.pid, *pids.values()])
    if wedged:
        world.host.unkillable.add(pids["python"])
    return pids


def run_to_the_cap(sandbox, world, code: str = "open('/data/x').read()"):
    """Run a cell that is still running at its cap: the fake docker returns once the harness's timer has fired (the
    real one returns when the cell's processes end or its container goes), and the deadline then runs to its end. Any
    other exec meanwhile goes to the handler the test set; the cell's result, and every exec other than the cell, by
    the container it ran in and its command."""
    cells, firing, others = sandbox._cells, threading.Event(), []
    kill, handler = cells._kill_at_the_cap, world.host.exec_handler

    def the_harness_kills(*args):  # the fake docker holds its lock while a cell runs: the kill proceeds once it returns
        firing.set()
        return kill(*args)

    def runs_until_its_cap(container, argv, stdin):
        if stdin != code:
            others.append((container.name, argv))
            return handler(container, argv, stdin)
        assert firing.wait(10), "the harness's timer did not fire"
        return CmdResult(137, "", "")

    cells._kill_at_the_cap, world.host.exec_handler = the_harness_kills, runs_until_its_cap
    try:
        return sandbox.exec(code, CELL_S), others
    finally:
        cells._kill_at_the_cap, world.host.exec_handler = kill, handler


def killed_pids(world) -> set[int]:
    return {int(p) for argv in world.host.sudo_commands if argv[:3] == ["kill", "-s", "KILL"] for p in argv[3:]}


def thread_stacks() -> str:
    """Where every live thread is now (`sys._current_frames`), for a wait that ran out: a stop that did not finish says
    what it is waiting on."""
    names = {thread.ident: thread.name for thread in threading.enumerate()}
    return "\n".join(
        f"--- thread {names.get(ident, '?')} ({ident})\n{''.join(traceback.format_stack(frame))}"
        for ident, frame in sys._current_frames().items()
    )


def stopped_step(record: dict | Callable[[], dict], within_s: float = 60.0) -> dict:
    """The `stopped` step of a deadline that ordered the sandbox's stop: the stop runs in the timer's thread once the
    outcome is recorded, so it may still be under way when the cell returns. The wait returns as soon as the step is
    there; its bound is only for a loaded runner.

    `record` is the runner's own record of the deadline (`result.kill["deadline"]`), which the stop's thread appends its
    step to, or a function that reads the record again each time it is asked, such as a read of the sandbox's
    `metadata()["cell_deadlines"]`. A record taken from `metadata()` once is a copy made at that moment: the step of a
    stop that ended after it is never in it, and no wait can bring it there (the O72 test failed so on Python 3.12, four
    times, after waits of 10 s and then 60 s).

    When the wait runs out, the failure holds the steps of the last record read and every thread's stack."""
    deadline_at, poll_s = time.monotonic() + within_s, 0.05 if callable(record) else 0.01
    while True:
        current = record() if callable(record) else record
        found = [s for s in current["steps"] if s["step"] == "stopped"]
        if found:
            return found[-1]
        if time.monotonic() >= deadline_at:
            break
        time.sleep(poll_s)
    raise AssertionError(
        f"the sandbox's stop did not finish within {within_s} s; the deadline's steps were "
        f"{[s['step'] for s in current['steps']]}, and the threads:\n{thread_stacks()}"
    )
