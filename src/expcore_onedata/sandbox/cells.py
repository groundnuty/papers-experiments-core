# Provenance: new
#   merged: icsa-2027-experiments @ 6fc798cf, icsa/sandbox/sandbox.py:807-1085 (exec, kill facts per cell, quiesce)
#   changes: the cell runner is its own class over HostOps; the earlier study's tracer and cell tags are not carried
"""Running the agent's code in the sandbox, and saying why a cell was killed (O17).

One cause per cell, whatever the exit code: the cgroup's counters and the container's state are read after every cell,
because a killed worker may leave a parent that exits 1, or 0, and a cell may exit 137 or 143 by itself; the journal of
the host's out-of-memory killer likewise. An exit code alone never makes a kill. A cell that printed
bytes that are not UTF-8 is the agent's own outcome: they are replaced, never an exception. The only time limit is the
`timeout_s` the caller sets, so no hidden per-cell limit can creep back.

That limit is a hard deadline (deadline.py, O34): at the cap every process of the cell is killed, and one that outlives
the kill past the grace period has the mount aborted under it, or the sandbox stopped. Its record is the cell's
`deadline`, and a cell that outlived its kill is `kill_survived`, infrastructure, and ends the run (`ended`). The record
is published from the timer's thread under `meta_lock`, before the sandbox's stop, which runs after it. Every wait for
that outcome, the cell's own included, lasts at most the margin and `SETTLE_SLACK_S`: an outcome not decided by then,
like an escalation that raised and whose quiesce did not show the cell gone, is `survived_kill`, never a clean kill.
The first end published stands: an outcome decided later is kept among the cell's deadlines, never made the run's end.

A deadline whose abort freed the cell, on a backend that can restore its mount and with a verdict that the survivors
were the agent's (`deadline.Escalation.restorable`, `attribute`), does not end the run (`deadline.ends_run`): its
record is `mount_aborted` with `restore: "pending"`, the cell's kill stays the agent's time limit, and the caller runs
the restore (`CellRunner.restore`), which publishes `mount_restored`, or ends the run (`mount_lost`, by `restore`)
when it fails. Nothing runs while a restore is pending (`refuse_while_restoring`); a run whose body ends first needs
none (`settle`).

**A cell's processes end with it** (O56): the code tool tells the agent that state does not carry between calls
(`codetool.DEFAULT_DESCRIPTION`), so whatever of the agent's is left in the container once a cell's `docker exec` has
returned, a worker it detached into a session of its own included, is killed and shown gone (`_sweep`: every process
of the container but its init and the init's `sleep`, as the quiesce kills them), and counted on the cell's record
(`left_after_exec`). The Apptainer backend's cells end so too, since each is an exec of its own PID namespace. One
that cannot be shown gone, or a listing that fails, ends the run as `survived_kill`, as a process that outlives its
kill at the cap does (O34): the next cell would find it running.

Every signal goes only to the process that was listed (`procsignal`, `killhelper`, O72): the listing carries each
process's start tick and the digest of its command line, and a pid that ended and was reused since is never signalled.
A process no signal reached is not marked done: it is listed again, and while one is alive it is never quiet.

A cell runs under the completion bootstrap (`completion.py`, O55): its program is checked whole in the container before
it runs, and a record written after the interpreter's exit carries this exec's nonce and the exit status. The record's
lines are taken out of the streams as they are read, so the output is the program's own; what it showed is the
result's `exec_check`, kept on the cell's record. An exec not known to have completed (the program not delivered whole,
no record, a record on one stream only, a status docker reports other than the recorded one) that no timeout and no
kill explains raises `ExecIncomplete`, naming its cause: never a cell that ran and printed nothing.
"""

from __future__ import annotations

import dataclasses
import logging
import threading
import time
from collections.abc import Callable, Mapping
from typing import Any

from expcore_onedata.sandbox import bounds as BD
from expcore_onedata.sandbox import deadline as DL
from expcore_onedata.sandbox import earlyoom as EO
from expcore_onedata.sandbox import killcause as KC
from expcore_onedata.sandbox import procsignal as PS
from expcore_onedata.sandbox import teardown as TD
from expcore_onedata.sandbox.api import NOT_STARTED, RAN, ExecResult, SandboxError
from expcore_onedata.sandbox.completion import Completion, ExecIncomplete
from expcore_onedata.sandbox.containers import Names
from expcore_onedata.sandbox.hostops import TIMED_OUT, HostOps, describe_error
from expcore_onedata.sandbox.observe import Observer
from expcore_onedata.sandbox.registry import Registry
from expcore_onedata.sandbox.settings import SandboxSettings

log = logging.getLogger(__name__)

SIGNAL_EXITS = (137, 143, -9, -15)  # a cell that ended by SIGKILL or SIGTERM, what earlyoom sends
CAP_MARGIN_S = 1.0  # `timeout` inside the container is the backstop: it fires this long after the harness's own timer
QUIESCE_ROUNDS = (
    5  # a forking worker can start a child between the listing and the kill: listed again until none is new
)
HOST_CALL_MARGIN_S = 30.0  # what the docker client may take beyond the cell's own limit before it is given up on
KILL_S = 20.0  # a `kill` of the agent's processes through the host's privilege
SETTLE_SLACK_S = 30.0  # beyond a deadline's margin, what its commands' own timeouts may overrun it by
RESTORE_WAIT_S = 100.0  # the most a settle or a stop waits for a restore under way: the mount's start (60 s), its watch
# armed (30 s) and slack; one still running after it is given up on, and the run is ended (`_abandon_restore`)
RESTORE_WHY_CHARS = 200  # what the record keeps of why a restore failed: a sentence, never a path or a log
OUTPUT_CAP_BYTES = (
    1 << 20
)  # what is kept of each of a cell's stdout and stderr: the first bytes, the rest read and dropped


def docker_failed(rc: int, err: str) -> bool:
    """`docker exec`, or the `timeout` under it, could not run the cell, as they say themselves on stderr. Not an exit
    code or words alone: a cell may exit 126, or print "the scheduler is not running" in its traceback, and either is
    its own outcome."""
    if rc == 0 or not any(m in err for m in ("Error response from daemon", "OCI runtime", "docker: ", "timeout: ")):
        return False
    return rc in (125, 126) or "is not running" in err or "No such container" in err


def _running(procs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The processes that can still run code: neither in D (a pending SIGKILL ends it on its return) nor a zombie."""
    return [p for p in procs if p["state"] not in ("D", "Z")]


def _left_record(left: list[dict[str, Any]]) -> dict[str, Any]:
    """What a quiesce's record keeps of the processes left: the first 16 by pid, comm and state, and how many of all
    of them can still run (`left_running`) or are not dead (`left_alive`), which decide what follows."""
    return {
        "left": [{k: p[k] for k in ("pid", "comm", "state")} for p in left[:16]],
        "left_running": len(_running(left)),
        "left_alive": sum(1 for p in left if p["state"] != "Z"),
    }


def _output_cut(done: Any, gave_up: bool) -> dict[str, dict[str, int]] | None:
    """The streams of a finished `docker exec` that were cut to the output cap (O43), by what each wrote and what was
    kept; None when none was. The stderr of a call that was given up on is the harness's own words, not the cell's."""
    streams = {"stdout": done.stdout_count, "stderr": None if gave_up else done.stderr_count}
    cut = {name: count.record() for name, count in streams.items() if count is not None and count.cut}
    return cut or None


class CellTimer:
    """The harness's own timer of a cell, the one that decides `time_limit` (O17). At the cell's limit it records that
    it fired, then kills what runs; the record and the cell's end are taken under one lock, so a cell that ended first
    never has a fired timer, and one this timer ended always has. No time limit is inferred from how long a cell ran.

    The kill may hand back what is to run once its outcome is decided (the sandbox's stop a deadline ordered, O34): the
    timer runs it after it marks the outcome decided, so `end`, which waits for the outcome, never waits for that. Every
    wait for the outcome is bounded by the caller's seconds: an escalation that stalls never holds a cell for ever."""

    def __init__(self, seconds: float, kill: Callable[[], Callable[[], None] | None]) -> None:
        self._lock = threading.Lock()
        self._ended = self._fired = False
        self._decided = threading.Event()  # the kill has recorded its outcome
        self._kill = kill
        self._timer = threading.Timer(seconds, self._fire)
        self._timer.daemon = True

    def start(self) -> None:
        self._timer.start()

    def _claim(self) -> bool:
        """Mark the timer fired, unless the cell has ended or it already has; whether this call did."""
        with self._lock:
            if self._ended or self._fired:
                return False
            self._fired = True
            return True

    def _fire(self) -> None:
        if self._claim():
            self._run_kill()

    def _run_kill(self) -> None:
        then = None
        try:
            then = self._kill()
        finally:
            self._decided.set()
        if then is not None:
            then()

    def fire_now(self, timeout_s: float) -> bool | None:
        """The run's body is over while the cell still runs (the loop cut it at the agent's cap, which is the cell's):
        fire now, in a thread of the timer's own, unless the cell has ended or the timer has fired; then wait for the
        outcome, at most `timeout_s`. Whether the timer fired; None when its outcome was not decided in time."""
        if self._claim():
            self._timer.cancel()
            threading.Thread(target=self._run_kill, name="cell-deadline", daemon=True).start()
        return self.wait_decided(timeout_s)

    def wait_decided(self, timeout_s: float) -> bool | None:
        """Whether the timer fired, once its kill's outcome is decided, waited for at most `timeout_s`; never fires it.
        None when it fired and the outcome was not decided in time."""
        with self._lock:
            fired = self._fired
        if fired and not self._decided.wait(timeout_s):
            return None
        return fired

    def end(self, timeout_s: float) -> bool | None:
        """The cell has ended: from now on the timer does nothing. Whether it fired, after its kill's outcome is
        decided, so that what is read next is read after it; waited for at most `timeout_s`, never for ever (O34): None
        when it fired and the outcome was not decided in that time."""
        with self._lock:
            self._ended = True
            fired = self._fired
        self._timer.cancel()
        if fired and not self._decided.wait(timeout_s):
            return None
        return fired


class _CellProcesses:
    """The deadline's tracker (deadline.Tracker): the cell's processes are every process of the agent's container but
    its init and the init's `sleep`, from its cgroup, so a worker in a session of its own is one; SIGKILLed through the
    host's privilege, as the quiesce does. Each command is given at most the time the deadline has left for it."""

    def __init__(self, runner: CellRunner) -> None:
        self._runner = runner

    def processes(self, timeout_s: float) -> list[dict] | None:
        try:
            return self._runner.agent_processes(timeout_s)
        except Exception as e:  # unknown, never none
            log.error("the processes of a cell could not be listed at its deadline: %s", describe_error(e))
            return None

    def kill(self, procs: list[dict], timeout_s: float) -> list[tuple]:
        """SIGKILL each process, only while it is the one listed (`procsignal`, O72). The deadline's keys of the ones
        reached; one that was not (its command line changed, its identity could not be read, the command failed) is not
        among them, so the deadline lists it again and tries once more, and never counts it as signalled."""
        sent = PS.signal_processes(self._runner._host, procs, "KILL", min(KILL_S, timeout_s))
        return [DL.key_of(p) for p in procs if sent.reached(p)]

    def fallback(self) -> list[dict] | None:
        """After a step of the deadline raised: the sandbox's quiesce kills what is left; what it left, None when the
        processes could not be listed. Not bounded by the margin: the cell's own wait for the outcome is (O34)."""
        state = self._runner.quiesce("time cap")
        return None if state["killed"] is None else state["left"]

    def diagnose(self, left: list[dict], timeout_s: float) -> dict[str, Any] | None:
        """What the survivors wait on, read through the host's privilege within the time given (`deadline.Diagnosing`,
        O97): None when the run was given no `diagnosis` (a run with no mount), so such a run is never the agent's."""
        diagnosis = self._runner.diagnosis
        return None if diagnosis is None else diagnosis(left, timeout_s)


class CellRunner:
    """Runs cells in one agent container and keeps what is known about their kills."""

    def __init__(
        self,
        host: HostOps,
        observer: Observer,
        names: Names,
        settings: SandboxSettings,
        meta: dict[str, Any],
        registry: Registry,
        roles: dict[str, str],
        started_epoch: float,
        escalation: DL.Escalation | None = None,
        stop: Callable[[], dict[str, Any]] | None = None,
        meta_lock: threading.RLock | None = None,
        output_cap_bytes: int = OUTPUT_CAP_BYTES,
    ) -> None:
        self._output_cap = output_cap_bytes  # the most kept of a cell's stdout, and of its stderr (O43)
        self._host, self._obs, self._names, self._s = host, observer, names, settings
        self._meta, self._registry, self.roles, self._started = meta, registry, roles, started_epoch
        # past the kill at a cell's deadline: by default the grace alone, with nothing to abort and no stop
        self._escalation = escalation or DL.Escalation(settings.kill_grace_s, lambda _: {"ok": None, "why": "no abort"})
        self._stop = stop or (lambda: {"ok": None, "why": "no stop"})  # the sandbox's, after a deadline's outcome
        # what the deadline's thread writes into the metadata, and whoever reads it whole (`DockerSandbox.metadata`)
        self.meta_lock = meta_lock or threading.RLock()
        # the agent's init's `sleep`, by pid and start time from the container's start (`teardown.init_sleep`): the one
        # process besides the init that a kill of the agent's processes spares; a process merely named `sleep` is killed
        self.init_sleep: dict[str, Any] | None = None
        # what the deadline reads a survivor with: `(left, timeout_s) -> the diagnosis` (`dockerdiag.DockerDiagnosis`),
        # set by the sandbox of a mount run; None reads nothing, so nothing is the agent's (O97)
        self.diagnosis: Callable[[list[dict], float], dict[str, Any] | None] | None = None
        self._deadline: dict[str, Any] | None = None  # the record of the running cell's deadline, once it fired
        self.ended: dict[str, Any] | None = None  # the deadline that ended the run: a process outlived its kill
        # the record of the deadline whose mount restore is pending or under way (`deadline.RESTORING`), else None
        self.pending_restore: dict[str, Any] | None = None
        # set when no restore is running: a restore clears it for its whole run, so that a settle, a collection and a
        # stop never run beside it (the teardown would remove a token file that a restore writes, and miss the oneclient
        # it starts); the loop may cut the call that runs it, and its thread goes on
        self._restore_idle = threading.Event()
        self._restore_idle.set()
        self._running: CellTimer | None = None  # the timer of the cell running now, while its `run` lasts
        self.cells: list[dict[str, Any]] = []
        self._events_seen: dict[str, int] | None = None
        self._earlyoom_seen = 0
        self._journal_kills: list[EO.Kill] = []
        self._seen_pids: dict[str, dict[int, list[list[float]]]] = {}
        self._pid_lock = threading.Lock()

    # ------------------------------------------------------------------------------------------------ sampling
    def sample_pids(self) -> None:
        """Host PIDs in each of this run's containers, kept for the whole run: what the host's killer names is gone from
        /proc by the time anyone reads it, so this is how a kill is traced to its run."""
        now = time.time()
        with self._pid_lock:
            for role, container in self.roles.items():
                text = self._obs.procs(container)
                if text is None:
                    continue  # the container has gone; what was seen stays
                EO.note_pids(self._seen_pids.setdefault(role, {}), text, now)
                self._registry.note_pids(set(self._seen_pids[role]))

    def earlyoom_scan(self) -> list[dict]:
        """The earlyoom kills of this run so far, kept in the metadata. An unreadable journal is unknown, never none."""
        self.sample_pids()  # what a cell that has just ended left behind
        kills = self._obs.earlyoom_kills(self._started)
        self._meta["earlyoom_log_readable"] = kills is not None
        prev = self._meta.setdefault("earlyoom_kills", [])
        if kills is None:  # not known: what is already on record stays
            return prev
        self._journal_kills = kills
        found = prev + [k for k in EO.attribute(kills, self._seen_pids) if k not in prev]
        self._meta["earlyoom_kills"] = found
        return found

    def step_earlyoom(self) -> list[dict] | None:
        """After a harness step (O24): the host killer's kills of this run since the last cell or step, which are the
        step's, moved past so that the agent's next cell never takes them. None when its journal could not be read."""
        try:
            found = self.earlyoom_scan()
        except Exception as e:
            self._meta["earlyoom_log_readable"] = False
            self._meta["earlyoom_scan_error"] = describe_error(e)
            return None
        if self._meta.get("earlyoom_log_readable") is not True:
            return None
        new, self._earlyoom_seen = found[self._earlyoom_seen :], len(found)
        return new

    # ------------------------------------------------------------------------------------------------ processes
    def agent_processes(self, timeout_s: float | None = None) -> list[dict] | None:
        """Every process of the agent's container except its init and the init's `sleep` (`init_sleep`, O34); [] when it
        has stopped, None when that cannot be read (within `timeout_s`, when given). A zombie leader that a thread of
        still waits is one of them (`teardown._readers`, O97), as an Apptainer cell's is."""
        waits = TD.WAITS
        if timeout_s is not None:
            waits = dataclasses.replace(waits, command_s=min(waits.command_s, timeout_s))
        info = TD._inspect(self._host, self._names.agent, waits)
        if info is None:
            return []
        if info.get("unknown"):
            return None
        if self.init_sleep is not None:
            info = {**info, "sleep": self.init_sleep}
        return TD._readers(self._host, info, zombie_threads=True) if info["running"] else []

    def quiesce(self, reason: str = "end of run") -> dict[str, Any]:
        """Kill everything the agent left running, before any evidence is collected: a worker started in a new session
        is outside `timeout`'s group, and could go on changing outputs after the cap. The container stays up, since its
        cgroup's counters classify the kills and a mount has its own teardown; only its init and `sleep` remain.
        `killed` None means the processes could not be listed, so nothing is known. It never raises."""
        state = self._kill_all(reason)
        self._meta.setdefault("quiesced", []).append(state)
        return state

    def _sweep(self, cell: int) -> int | None:
        """After a cell's exec: kill whatever of the agent's is left and show it gone (the module's docstring). How many
        were left, None when that is unknown; the state is on the record when anything was left or nothing is known, and
        a process that is not shown gone ends the run (O34). It never raises."""
        state = self._kill_all("end of cell")
        if state["killed"] != 0:
            with self.meta_lock:
                self._meta.setdefault("quiesced", []).append({"cell": cell, **state})
        if not self.quiet(state):
            log.error("a process of a cell outlived its exec and its kill: the run is ended as %s", DL.SURVIVED)
            why = "a process of the cell outlived its exec and its kill"
            with self.meta_lock:
                if self.ended is None:  # the run's ending is the sweep's, said apart from the cell's own result (O72)
                    self.ended = self._unknown(why, by=DL.SWEEP, cell=cell)
                    self._meta["run_ended"] = {"by": DL.SWEEP, "cell": cell, "outcome": DL.SURVIVED, "why": why}
            return None
        return state["killed"]

    def _kill_all(self, reason: str) -> dict[str, Any]:
        """`quiesce` without its record. A process is signalled only while it is the one listed (`procsignal`, O72): one
        the signal did not reach (its command line changed, its identity could not be read, the command failed) is
        listed again, with what it is then, in the next round, and is never marked done; one still alive at the end
        that no signal reached is not quiet, however the signals went for the rest."""
        state: dict[str, Any] = {"reason": reason, "killed": None, "left": None}
        try:
            listed, seen, reached, left = set(), set(), set(), []
            for _ in range(QUIESCE_ROUNDS):
                procs = self.agent_processes()
                if procs is None:
                    listed = None
                    break
                left = procs
                fresh = [p for p in procs if DL.key_of(p) not in seen]
                if not fresh:
                    break
                sent = PS.signal_processes(self._host, fresh, "KILL", 20.0)
                done = [p for p in fresh if sent.reached(p)]
                listed.update((p["pid"], p["start"]) for p in fresh)
                reached.update((p["pid"], p["start"]) for p in done)
                seen.update(DL.key_of(p) for p in done)
                if sent.failed is not None:  # it failed as a whole, perhaps after signalling: asking again won't help
                    left = self.agent_processes()  # so what is left is listed anew, never taken from before the signals
                    listed = None if left is None else listed
                    break
                if done:  # what no signal reached is not waited for: it is listed again at once
                    TD._wait_gone(self._host, done, 10.0, 0.2)
            else:
                left = self.agent_processes()
                listed = None if left is None else listed
            if listed is not None:
                state.update(killed=len(listed), **_left_record(left))
                if any((p["pid"], p["start"]) not in reached for p in left):
                    state.update(killed=None, error="a signal did not reach a process that is left")
        except Exception as e:
            state.update(killed=None, left=None, error=describe_error(e))
        return state

    @staticmethod
    def quiet(state: dict[str, Any]) -> bool:
        """Nothing of the agent's can run any more. A process in D (a read of a slow mount) or a zombie has
        SIGKILL pending or is dead: it returns to no user code, so it changes nothing. Judged on every process left,
        never only the ones the record keeps (`left_running`)."""
        if state["killed"] is None:
            return False
        running = state.get("left_running")
        return (running if running is not None else len(_running(state["left"]))) == 0

    def _kill_at_the_cap(self, cell: int) -> Callable[[], None] | None:
        """In the timer's thread, when a cell's time runs out: its deadline (deadline.py). Every process of the agent's
        except its init and `sleep`, the cell's own and any worker it detached, is killed, and one that outlives the
        kill past the grace has the mount aborted or the sandbox's stop ordered. The record is published under the
        metadata's lock, under `cell_deadlines` and, when a process outlived the kill, as `ended`: the run is classified
        before anything else happens. The stop is handed back to the timer, which runs it only once the outcome is
        decided, so its teardown neither holds up the classification nor counts in the cell's time. A listing or kill
        that raises ends in the quiesce (`deadline.enforce`, `_CellProcesses.fallback`): a clean kill only when it
        shows every process gone, and not even then once the mount was aborted (an outcome never gets less severe than a
        step already taken). Anything else that raises is `survived_kill`, never a clean kill. It never raises."""
        procs = _CellProcesses(self)
        try:
            record = DL.enforce(procs, self._escalation, fallback=procs.fallback)
        except Exception as e:  # past the escalation's own steps: its outcome is unknown, so never a clean kill
            log.error("the deadline of a cell failed: %s", describe_error(e))
            record = self._unknown(f"the deadline raised {type(e).__name__}")
        return self._publish(cell, record)

    def _publish(self, cell: int, record: dict[str, Any]) -> Callable[[], None] | None:
        """Publish a deadline's record under the metadata's lock, under `cell_deadlines` and, for an escalated outcome,
        as `ended` unless the run's end is published already; the sandbox's stop it orders, for the timer to run once
        the outcome is decided."""
        outcome = record["outcome"]
        ends = DL.ends_run(record)  # fails closed: an outcome it does not know ends the run
        with self.meta_lock:
            if ends or outcome in DL.ESCALATED:
                record["cell"] = cell  # the run's end says whose deadline it was: the cell ran, its result stands (O72)
            self._deadline = record
            self._meta.setdefault("cell_deadlines", []).append({"cell": cell, **record})  # shares the record's steps
            # the run is over from now, whatever the cell's record makes of it after. An end already published stands:
            # a bounded wait that gave up on this outcome ended the run as `survived_kill` (`_end`, `settle`), and the
            # cell and its attempt were classified by it, so a late outcome is kept above and never replaces it (#226)
            if ends and self.ended is None:
                self.ended = record
            elif record.get("restore") == DL.RESTORE_PENDING and not ends and self.ended is None:
                self.pending_restore = record  # the run stands: the caller restores the mount (`restore`)
        if ends:
            log.error("a process of a cell outlived its kill at the cap: the deadline ended %s", outcome)
        elif outcome in DL.ESCALATED:
            log.warning("a process of a cell outlived its kill at the cap: the mount was aborted and is to be restored")
        return (lambda: self._stop_after(record)) if outcome in DL.STOPS else None

    def _unknown(self, why: str, **facts: Any) -> dict[str, Any]:
        """The record of a deadline whose outcome is not known: `survived_kill`, since unknown is never a clean kill. It
        is the most severe outcome (`deadline.SEVERITY`), so never below a step the escalation took. `facts` say what
        else ended the run, when it was not a deadline (`by`), and the `cell` it followed or whose deadline it was."""
        esc = self._escalation
        return {
            "grace_s": esc.grace_s, "margin_s": esc.margin_s, "outcome": DL.SURVIVED, "why": why, "steps": [], **facts,
        }  # fmt: skip

    @property
    def decide_s(self) -> float:
        """The most anyone waits for a deadline's outcome: its margin and `SETTLE_SLACK_S` (O34)."""
        return self._escalation.margin_s + SETTLE_SLACK_S

    def _end(self, timer: CellTimer, cell: int) -> tuple[bool, dict[str, Any] | None]:
        """End the cell's timer: whether it fired, and its deadline's record. The outcome is waited for at most
        `decide_s`, as `settle` waits; one not decided by then, or decided with no record, is published for the cell as
        `survived_kill` and ends the run, as a settle's does: unknown is never a clean kill (O34). It never raises."""
        fired = timer.end(self.decide_s)
        if fired is False:
            return False, None
        with self.meta_lock:
            record = self._deadline if fired else None
            if record is not None:
                return True, record
            why = "not decided within its margin" if fired is None else "decided with no record"
            record = self._unknown(why, cell=cell)
            self._meta.setdefault("cell_deadlines", []).append({"cell": cell, **record})
            self.ended = self.ended or record
        log.error("a cell's deadline was %s: the run is ended as %s", why, DL.SURVIVED)
        return True, record

    def settle(self) -> dict[str, Any] | None:
        """The run's body is over (`launch` leaves it, or `collect` begins): a cell still running is past its cap, the
        agent's own, so its deadline is enforced now if its timer has not fired, and one under way is waited for, at
        most its margin and `SETTLE_SLACK_S`. Only then may anyone decide how the run ended (O34). The deadline that
        ended the run, or None; a deadline whose outcome was not decided in that time ends it too, as `survived_kill`:
        unknown is never a clean kill. It never raises."""
        with self.meta_lock:
            timer = self._running
        if timer is not None and timer.fire_now(self.decide_s) is None:
            log.error("a cell's deadline was not decided within its margin: the run is ended as %s", DL.SURVIVED)
            with self.meta_lock:
                self.ended = self.ended or self._unknown("not decided within its margin")
        self._settle_restore()  # a restore not begun is retired, one under way is waited for: nothing runs beside it
        with self.meta_lock:
            return self.ended

    # ------------------------------------------------------------------------------------------------ the restore
    @property
    def restoring(self) -> bool:
        """Whether a mount restore is pending or under way: nothing may run on the mount until it is done."""
        with self.meta_lock:
            return self.pending_restore is not None

    def refuse_while_restoring(self) -> None:
        """Refuse an exec while a restore is pending or under way: the mount was aborted, and a cell would read a dead
        directory. `SandboxError` (kind `sandbox`) fails closed; the code tool's own path restores before it returns, so
        it never meets this."""
        if self.restoring:
            raise SandboxError("the mount was aborted at a cell's deadline and has not been restored: nothing may run")

    def _amend(self, record: dict[str, Any], **changes: Any) -> None:
        """Change a published deadline's record, and its entry under `cell_deadlines`, which is a copy of it (the steps
        are shared, the other keys are not). Under `meta_lock`."""
        record.update(changes)
        for entry in self._meta.get("cell_deadlines", []):
            if entry.get("steps") is record["steps"]:
                entry.update(changes)

    def restore(self, fn: Callable[[], Mapping[str, Any]]) -> dict[str, Any]:
        """Run the restore of the mount a restorable abort left pending (`deadline.Escalation.restorable`), which is
        `fn`: it answers `{"ok": True, "generation": n, ...}` when the mount is back as the start made it, and anything
        else (`ok` not exactly True, a raise) is a failure. Called by the sandbox's `restore_mount`, in the code tool's
        call, inside the agent's paused clock. The record's `restore` is `running` meanwhile, and `meta_lock` is not
        held: a restore may take a minute and a half. Success makes the deadline `mount_restored`, with a `restored`
        step, and the run goes on. Failure ends the run (`mount_lost`, by `restore`): every later exec and the
        collection raise `sandbox` (`kinds.run_ended_error`), and the cell's own result, a timeout, stands. It never
        raises. The answer is the restore's own: `{"ok": None, "why": ...}` when nothing was pending (a no-op)."""
        with self.meta_lock:
            record = self.pending_restore
            if record is None or record.get("restore") != DL.RESTORE_PENDING:
                return {"ok": None, "why": "no restore is pending"}
            self._amend(record, restore=DL.RESTORE_RUNNING)
            self._restore_idle.clear()
        began = time.monotonic()
        try:
            try:
                note: dict[str, Any] = dict(fn())
            except Exception as e:
                note = {"ok": False, "why": f"the restore raised {type(e).__name__}"}
            self._publish_restore(record, note, round(time.monotonic() - began, 3))
        finally:
            self._restore_idle.set()
        return note

    def _publish_restore(self, record: dict[str, Any], note: dict[str, Any], took: float) -> None:
        """How the restore went, on the record and as the run's end when it failed (`restore`). A restore the run had
        already given up on (`_abandon_restore`: it outlasted `RESTORE_WAIT_S` of a settle or a stop) changes nothing:
        the run is ended, and a late success never makes a stopped run's mount good."""
        with self.meta_lock:
            if record.get("restore") != DL.RESTORE_RUNNING:
                return
            if note.get("ok") is True:
                generation = note.get("generation")
                step = {"step": "restored", "s": took}
                if isinstance(generation, int) and not isinstance(generation, bool):
                    step["generation"] = generation
                record["steps"].append(step)
                self._amend(record, outcome=DL.MOUNT_RESTORED, restore=DL.RESTORE_DONE)
            else:
                why = note.get("why") if isinstance(note.get("why"), str) else "the restore did not complete"
                why = why[:RESTORE_WHY_CHARS]
                record["steps"].append({"step": "restore_failed", "s": took, "why": why})
                self._amend(record, restore=DL.RESTORE_FAILED)
                if self.ended is None:  # an end already published stands (#226)
                    self.ended = {"outcome": DL.MOUNT_LOST, "by": DL.RESTORE, "cell": record.get("cell"), "why": why}
                log.error("the mount could not be restored after its abort at a cell's deadline: %s", why)
            self.pending_restore = None

    def _abandon_restore(self) -> None:
        """A restore still running when the run's body is over, or its stop begins, and after `RESTORE_WAIT_S`: the run
        is ended as the restore's failure (`mount_lost`, by `restore`, "not finished before the run's end"), so nothing
        more runs on a mount that is half made, and the late answer of the restore changes nothing."""
        with self.meta_lock:
            record = self.pending_restore
            if record is None or record.get("restore") != DL.RESTORE_RUNNING:
                return
            why = "not finished before the run's end"
            record["steps"].append({"step": "restore_failed", "why": why})
            self._amend(record, restore=DL.RESTORE_FAILED)
            if self.ended is None:
                self.ended = {"outcome": DL.MOUNT_LOST, "by": DL.RESTORE, "cell": record.get("cell"), "why": why}
            self.pending_restore = None
        log.error("the mount's restore had not finished when the run ended: the run is ended as %s", DL.MOUNT_LOST)

    def wait_restored(self, timeout_s: float = RESTORE_WAIT_S) -> bool:
        """Wait for a restore under way, at most `timeout_s`; whether none is running now. A settle and a stop call it
        first (`_settle_restore`)."""
        return self._restore_idle.wait(timeout_s)

    def _settle_restore(self) -> None:
        """Before a settle, a collection or a stop goes on, once the cell's deadline is decided: retire a restore not
        begun, then wait for one under way, at most `RESTORE_WAIT_S`, and give up on one that outlasts it.

        The retirement comes first, under `meta_lock`: the body is over and nothing reads the mount again, so a pending
        restore is `not_needed`, and a `restore()` that reaches its lock after this finds nothing pending and does
        nothing (the loop cut the call as the code tool handed the restore to its thread: that thread enters
        `restore()` after the settle began, and would otherwise run beside the teardown). `restore()` takes its lock
        to set `running` and clear the idle flag in one hold, so what is not retired here is already running, the flag
        already clear, and the wait below sees it."""
        with self.meta_lock:
            pending = self.pending_restore
            if pending is not None and pending.get("restore") == DL.RESTORE_PENDING:
                self._amend(pending, restore=DL.RESTORE_NOT_NEEDED)
                self.pending_restore = None
        if not self.wait_restored(RESTORE_WAIT_S):
            self._abandon_restore()

    def wait_decided(self) -> None:
        """Wait for the outcome of a cell's deadline already under way, at most its margin and `SETTLE_SLACK_S`; never
        fire one. A stop calls this first, so that its teardown never races an escalation (O34)."""
        with self.meta_lock:
            timer = self._running
        if timer is not None:
            timer.wait_decided(self.decide_s)
        self._settle_restore()  # the teardown never runs beside a restore: it would miss what the restore starts

    def _stop_after(self, record: dict[str, Any]) -> None:
        """The sandbox's stop a deadline ordered, once its outcome is recorded; how it went is the record's last step,
        `stopped`. It never raises."""
        began = time.monotonic()
        try:
            note = dict(self._stop())
        except Exception as e:  # the step has its class; the log says it too (with a sandbox error's own text or an OS
            # error's errno, never a value it was given), since nothing else reports what this thread raised
            log.error("the sandbox's stop at a cell's deadline raised: %s", describe_error(e))
            note = {"ok": False, "error": f"the stop raised {type(e).__name__}"}
        with self.meta_lock:
            record["steps"].append({"step": "stopped", "teardown_s": round(time.monotonic() - began, 3), **note})

    # ------------------------------------------------------------------------------------------------ the cell
    def run(self, code: str, timeout_s: float, *, record: bool = True) -> ExecResult:
        """Run Python source in the container as the unprivileged user (cwd /work); the only time limit is `timeout_s`.

        Its clock starts here, not when Docker gets round to starting the process. When it runs out, the harness's own
        timer records that it fired and kills every process of the agent's container, a detached worker included; the
        container and the run's evidence stay. `timeout` inside the container is only a backstop, `CAP_MARGIN_S` later,
        should that kill not land. A time limit is that record and nothing else: never the elapsed time, nor 137 (O17).
        With `record=False` no timer runs, and the backstop is the only bound: a cell it killed after the whole of its
        limit (exit 137 or 124) is `timed_out` with `bound` naming it, and one that exited so sooner is its own (O39,
        `bounds`). A cell left less than a second once it is prepared is not started at all (`NOT_STARTED`): no timer
        ran, so none fired, and it is no timeout; the loop's own time rule says what the run's time running out means.
        """
        if not timeout_s >= 1:
            raise ValueError("timeout_s must be at least 1 second (GNU timeout treats 0 as no limit)")
        entered = time.monotonic()
        agent, uid = self._names.agent, self._s.agent_uid
        before = (self._events_seen or self._obs.memory_facts(agent)["events"]) if record else None
        up0 = self._obs.uptime() if record else None
        remaining = timeout_s - (time.monotonic() - entered)
        limit_s = max(remaining, 1.0) + CAP_MARGIN_S  # the backstop; the harness's timer below comes first
        limit = f"{limit_s:.3f}"
        completion = Completion.for_source(code)  # the program checked whole, and its exit recorded (O55)
        argv = [
            "exec",
            "-i",
            "-u",
            f"{uid}:{uid}",
            "-w",
            "/work",
            agent,
            "timeout",
            "-s",
            "KILL",
            limit,
            *completion.argv(self._s.python),
        ]
        if remaining < 1:  # too little left to start it: nothing runs, no timer was started, so none fired
            return self._not_started(record)
        t0, wall0 = time.monotonic(), time.time()
        with self.meta_lock:
            self._deadline = None  # this cell's, once its timer fires
        cell = len(self.cells) + 1
        timer = CellTimer(remaining, lambda: self._kill_at_the_cap(cell))
        gave_up = fired = timer_ended = False
        try:
            if record:  # the probes kill nothing of the agent's
                with self.meta_lock:
                    self._running = timer  # what `settle` enforces when the run's body ends while it runs
                timer.start()
            done = self._host.docker(
                *argv,
                input=code,
                timeout=remaining + HOST_CALL_MARGIN_S,
                check=False,
                output_cap=self._output_cap,
                marker=completion.marker,
            )
            (fired, deadline), timer_ended = self._end(timer, cell), True  # its outcome waited for at most `decide_s`
            rc, out, err = done.returncode, done.stdout, done.stderr
            if rc == TIMED_OUT and err.startswith("timed out after"):
                gave_up, err = True, "docker exec did not return"
            used = time.monotonic() - entered
            check = completion.check(done)
            res = ExecResult(
                out,
                err,
                rc,
                time.monotonic() - t0,
                timed_out=gave_up or fired,
                output_cut=_output_cut(done, gave_up),
                exec_check=check.facts,
            )
            bound = BD.named(fired=fired, gave_up=gave_up, exit_code=rc, ran_s=res.duration_s, limit_s=limit_s)
            # incomplete, and no bound or kill of the harness's own to say how it ended: never a result (O55)
            incomplete = check.cause if not gave_up and not fired else None
            # state does not carry between calls: nothing of the cell outlives it, its time measured before (the sweep
            # is the harness's). At the cap the deadline has killed every process already and said what outlived it,
            # and a run already ended is the stop's to end
            with self.meta_lock:
                ended = self.ended is not None
            left = self._sweep(cell) if not fired and not ended else None
            if record:
                self._record_cell(code, res, before, up0, used, timeout_s, gave_up, fired, deadline, wall0, incomplete)
                self.cells[-1]["left_after_exec"] = left
                res.bound = bound if res.timed_out else None
            else:  # no timer ran: only the container's own bound, or the host's giving up, can have ended it (O39)
                res.timed_out, res.bound = bound is not None, bound
            if incomplete is not None and not res.timed_out and res.kill is None:
                log.error("a cell's exec did not complete: %s", incomplete)
                raise ExecIncomplete(incomplete, res)
        finally:  # whatever was raised: a timer that has not fired must not kill the next cell's processes
            if not timer_ended:  # one wait for the outcome, bounded, whichever way the cell ended
                self._end(timer, cell)
            with self.meta_lock:
                if self._running is timer:
                    self._running = None
        return res

    def _not_started(self, record: bool) -> ExecResult:
        """A cell its time ran out for while it was being prepared: `NOT_STARTED`, with no exit, no timeout and no kill.
        Only the `CellTimer` firing makes a time limit; a timer that never ran fired nothing (O17)."""
        res = ExecResult("", "the cell was not started: too little of its time was left", -1, 0.0, status=NOT_STARTED)
        if record:
            self.cells.append(
                {
                    "cell": len(self.cells) + 1,
                    "status": NOT_STARTED,
                    "exit_code": None,
                    "duration_s": 0.0,
                    "timed_out": False,
                }
            )
        return res

    def _record_cell(
        self,
        code: str,
        res: ExecResult,
        before: dict[str, int] | None,
        up0: float | None,
        used: float,
        timeout_s: float,
        gave_up: bool,
        fired: bool,
        deadline: dict[str, Any] | None,
        wall0: float,
        incomplete: str | None = None,
    ) -> None:
        rc = res.exit_code
        entry: dict[str, Any] = {
            "cell": len(self.cells) + 1,
            "status": RAN,
            "exit_code": rc,
            "duration_s": res.duration_s,
            "exec_check": res.exec_check,
        }
        events = self._obs.memory_facts(self._names.agent)["events"]
        if events is None:  # not known whether anything of this cell was killed
            self._meta.setdefault("oom_counters_unreadable_cells", []).append(entry["cell"])
        killed = (events or {}).get("oom_kill", 0) > (before or {}).get("oom_kill", 0)
        running = self._obs.running(self._names.agent)  # the container's own state, after every cell, whatever its code
        if running is None:  # not known whether the container died under this cell
            self._meta.setdefault("container_state_unreadable_cells", []).append(entry["cell"])
        # a kill only on the kernel's or the container's evidence, or the harness's own: an OOM kill counted, a
        # container that stopped, the harness's timer or its giving up, docker saying it could not run the cell. Never
        # the exit code alone: `sys.exit(137)` with the counters unchanged and the container running is the agent's
        # own exit (O17)
        if gave_up or fired or killed or running is False or docker_failed(rc, res.stderr):
            # when the harness gave up, the cell had all the time it could have: `used` may be less
            kill = self._obs.kill_facts(
                self._names.agent, before, timeout_s if gave_up else used, timeout_s, up0, timer_fired=fired
            )
            entry["kill"] = res.kill = kill
            self._meta.setdefault("cell_kills", []).append({"cell": entry["cell"], **kill})
        self._events_seen = events
        res.kill = self._with_earlyoom(res, entry, before, up0, used, timeout_s, gave_up, fired, wall0)
        escalated = self._with_deadline(res, entry, deadline)
        if res.kill:  # from what caused it, not from an exit code that a memory kill shares
            res.timed_out = entry["timed_out"] = gave_up or res.kill["reason"] in ("time_limit", KC.KILL_SURVIVED)
        entry["timed_out"] = res.timed_out
        if res.output_cut:  # what the agent was told was cut (the code tool's notice) is on the run's record (O43)
            entry["output_cut"] = res.output_cut
            with self.meta_lock:
                self._meta.setdefault("cell_output_cuts", []).append({"cell": entry["cell"], **res.output_cut})
        if res.timed_out and not escalated:  # now, and not only from the timer: a worker that closed the pipes must
            self.quiesce("time cap")  # not run on (after an escalation the deadline has done all a kill can)
        if incomplete is not None and not res.timed_out and not res.kill:  # it raises: its cause is on its record
            entry["incomplete"] = incomplete
            with self.meta_lock:
                self._meta.setdefault("exec_incomplete", []).append({"cell": entry["cell"], "cause": incomplete})
        self.cells.append(entry)

    def _with_deadline(self, res: ExecResult, entry: dict[str, Any], record: dict[str, Any] | None) -> bool:
        """The record of the cell's deadline, when its timer fired (`_end`: the timer's thread has put it under
        `cell_deadlines` already, or `_end` did, for one not decided in time); and when a process of the cell outlived
        its kill, or the outcome is not known, its kill becomes `kill_survived`, whatever else the counters said (after
        an abort or a stop they describe the harness's doing); the run is already ended (`ended`). Whether the
        deadline escalated (a process outlived its kill and the mount was aborted or the sandbox stopped). One that
        restores its mount ends nothing (`deadline.ends_run`): the cell's kill stays the agent's time limit, and the
        result says that a restore is pending (`ExecResult.restore_pending`) for the code tool to run it."""
        with self.meta_lock:
            if record is None:
                return False
            entry["deadline"] = record
            if record["outcome"] == DL.KILLED:
                return False
            res.deadline = record  # a process outlived the kill: the code tool says so on the call (`cell_deadline`)
            if record["outcome"] == DL.MOUNT_RESTORED:
                return False
            if not DL.ends_run(record):
                res.restore_pending = record.get("restore") == DL.RESTORE_PENDING
                return True
            kill = {**(entry.get("kill") or {}), **KC.survived_cause(record)}
            entry["kill"] = res.kill = kill
            cell_kills = self._meta.setdefault("cell_kills", [])
            if cell_kills and cell_kills[-1]["cell"] == entry["cell"]:
                cell_kills[-1] = {"cell": entry["cell"], **kill}
            else:
                cell_kills.append({"cell": entry["cell"], **kill})
            return True

    def _with_earlyoom(self, res, entry, before, up0, used, timeout_s, gave_up, fired, wall0) -> dict[str, Any] | None:
        """Whatever the exit code, the host's killer's victim may be another container of the run, and the cell may
        survive that; when it does hit this cell its cause is infrastructure."""
        try:
            found = self.earlyoom_scan()
        except Exception as e:
            found = []
            self._meta["earlyoom_log_readable"] = False
            self._meta["earlyoom_scan_error"] = describe_error(e)
        new = found[self._earlyoom_seen :]
        if not new and res.exit_code in SIGNAL_EXITS:
            sampled = [
                k for k in EO.unsampled_kills(self._journal_kills, found, wall0, time.time(), self._s.agent_uid)
                if not self._registry.has_seen(k["pid"])
            ]  # fmt: skip
            if sampled:
                self._meta["earlyoom_kills"] = found = [*found, *sampled]
                new = sampled
        if not new:
            return res.kill
        self._earlyoom_seen = len(found)
        facts = entry.get("kill") or self._obs.kill_facts(
            self._names.agent, before, timeout_s if gave_up else used, timeout_s, up0, timer_fired=fired
        )
        kill = {**facts, **KC.earlyoom_cause(new), "oom_killed": True}
        cell_kills = self._meta.setdefault("cell_kills", [])
        if cell_kills and cell_kills[-1]["cell"] == entry["cell"]:
            cell_kills[-1] = {"cell": entry["cell"], **kill}
        else:
            cell_kills.append({"cell": entry["cell"], **kill})
        entry["kill"] = kill
        self._meta["oom_killed"] = True
        return kill
