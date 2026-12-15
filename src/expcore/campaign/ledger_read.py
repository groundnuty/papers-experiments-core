# Provenance: new
"""The elastic ledger as a merge by run reads it (#462 step 4, C45): a snapshot, its facts, and its rule recomputed.

A merge by run never opens the ledger as the dispatcher does (`elastic.Ledger.open` takes the dispatcher's lock and
writes beside the file). It copies the file it is given, with its -wal, into a private directory
(`storecopy.store_copy`), makes one self-contained snapshot of it with SQLite's online backup in the rollback-journal
mode (`take_ledger_snapshot`, as `snapshot.take_snapshot` copies a store), and reads every fact from the bytes of that
snapshot (`read_ledger`), which the merged batch keeps and binds by its SHA-256.

**The tables are not trusted on their own word.** `read_ledger` replays the counting rule from the ledger's events, in
their global sequence, and refuses a ledger whose tables say anything else:

- `issue` makes a lease its run's latest, and lease ids rise with the sequence (the fencing token); `operator_recover`
  clears the run's latest lease (the run goes back to pending with none, as a run never leased) and must name, as its
  `prior_lease_id` (a whole number, never a boolean), the latest the events gave until then, and is refused for a run
  the events give as done, unless its rule is `recollect` (an operator set aside the counted lease that ended the run
  done, `recoverrun`) and it names that lease: the run is then not done, and its old counted completion stays in the
  history. The rule `recollect` is read only so, never for a run that is not done, and only with the SHA-256 of the
  operator's list and a charged count N that is the run's charged count at that point (`prior_charged`, recomputed
  from the last recovery's count and the `charged_added` of the leases issued since) or at most one more for each
  counted lease of the run, and below `max_attempts`; both are whole numbers of 0 or more, as the `charged_added` of
  each lease read for it is. A run whose last event is a recovery, with no lease since, must be `pending` in its row
  with the charged count that event gave;
- `report` counts exactly when its lease is its run's latest and the run is not done; any other is superseded;
- `counted` and `superseded` settle a lease whose completion was read so; a `counted` completion that ended `done`
  makes its run done; `lost` settles a lease too, and a lease is settled once.

Each run's latest lease and whether it is done, each lease's settlement (counted, superseded, lost), and the outcome
of a terminal run's counted lease (done, harness_error, or infra_fail for infra_exhausted) must be what the events
give. The ledger's own arithmetic of charged attempts and money (losses, `settle`, raised ceilings) is not repeated:
the merge reads each lease's charge and the ceilings in force (`elastic.ceilings.effective`). A run's **counted
lease** is its latest lease when the run is terminal (done, infra_exhausted or harness_error) and that lease is
`counted`; a run ended by lost leases has none. A lease counted earlier, whose run went back to pending and was
leased again, is not the run's counted lease.
"""

import json
import os
import re
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from expcore.campaign.elastic.config import LedgerConfig
from expcore.campaign.elastic.records import HELD, RECOLLECT, RECOVER, Ceilings, Declaration, Settlement
from expcore.campaign.elastic.schema import SCHEMA
from expcore.campaign.elastic.views import LedgerViews
from expcore.campaign.storecopy import StoreChanged, store_copy

LEDGER_SNAPSHOT = "ledger-snapshot.sqlite"
TERMINAL = ("done", "infra_exhausted", "harness_error")
_SETTLED = ("counted", "superseded", "lost")
_OUTCOME = {"done": "done", "harness_error": "harness_error", "infra_exhausted": "infra_fail"}  # a counted lease's
_SHA256 = re.compile(r"[0-9a-f]{64}")


class LedgerRefused(RuntimeError):
    """The ledger cannot be read, or its tables are not what its events give; the message names what."""


@dataclass(frozen=True)
class LeaseRow:
    """One lease as the ledger holds it."""

    lease_id: int
    run_key: str
    federation: str
    site: str
    model: str
    state: str
    verdict: str | None
    grant_micro: int
    charge_micro: int
    completion: Mapping[str, Any] | None
    proven: bool = False  # its federation's job is proven ended
    platform: str | None = None  # the platform its federation joined on, when the campaign declares its set (C50)
    charged_added: int = 0  # the charged attempts counted into its run's for it (`attempts`): what the replay sums


@dataclass(frozen=True)
class RunRow:
    """One run as the ledger holds it: its state, its latest lease and the charged attempts of its counted leases."""

    run_key: str
    seq: int
    model: str
    state: str
    lease_id: int | None
    charged: int
    condition: str = ""


@dataclass(frozen=True)
class LedgerFacts:
    """What a merge by run reads of the ledger, from the snapshot whose SHA-256 is `sha256`."""

    sha256: str
    config: LedgerConfig
    environment: str | None
    runs: Mapping[str, RunRow]
    leases: Mapping[int, LeaseRow]
    ceilings: Ceilings  # the ceilings in force: as pinned, or as raised since
    settlements: Mapping[int, Settlement] = field(default_factory=dict)  # lost leases settled, by lease id
    locked_micro: int = 0  # what unsettled leases hold as their grants (`elastic.records.Status.locked_micro`)
    contradicted: frozenset[int] = frozenset()  # leases whose settlement later evidence showed too low
    declarations: tuple[Declaration, ...] | None = None  # the declaration log (C48); None: a ledger made before it
    environments: Mapping[str, str] = field(default_factory=dict)  # each declared platform's pinned environment (C50)

    def unsettled(self, run_key: str) -> list[LeaseRow]:
        """The run's leases in flight, expired, reported or lost that no settlement gave its charged attempts: any of
        them can still change what the run was charged (a settle with them, a return, a late completion), and so
        whether it is exhausted. A settlement of the spend alone leaves the loss's provisional attempt open."""
        return [
            lease
            for lease in self.leases.values()
            if lease.run_key == run_key
            and lease.state in HELD
            and (lease.lease_id not in self.settlements or self.settlements[lease.lease_id].charged is None)
        ]

    def leases_of(self, run_key: str) -> list[LeaseRow]:
        """The run's leases, in lease order."""
        return sorted((lease for lease in self.leases.values() if lease.run_key == run_key), key=lambda r: r.lease_id)

    def counted(self, run_key: str) -> int | None:
        """The run's counted lease: its latest when the run is terminal; None for a run that is not."""
        run = self.runs[run_key]
        if run.state not in TERMINAL or run.lease_id is None or self.leases[run.lease_id].state != "counted":
            return None
        return run.lease_id


def take_ledger_snapshot(source: Path, destination: Path) -> None:
    """Copy the ledger at `source` (with its -wal) privately and write one self-contained snapshot of it at
    `destination`, checked for integrity and flushed; refuse a file that cannot be copied or changes meanwhile."""
    if not source.is_file():
        raise LedgerRefused(f"{source}: no ledger here")
    scratch = destination.with_name(f".{destination.name}.{os.getpid()}.tmp")
    scratch.unlink(missing_ok=True)
    try:
        with store_copy(source) as copied:
            origin = sqlite3.connect(copied)
            copy = sqlite3.connect(scratch)
            try:
                origin.backup(copy)
                copy.execute("PRAGMA journal_mode = DELETE")
                verdict = copy.execute("PRAGMA integrity_check").fetchall()
            finally:
                copy.close()
                origin.close()
        if [tuple(row) for row in verdict] != [("ok",)]:
            raise LedgerRefused(f"{source}: the copy of the ledger failed its integrity check")
        with open(scratch, "rb") as handle:
            os.fsync(handle.fileno())
        os.replace(scratch, destination)
    except (sqlite3.Error, OSError, StoreChanged) as error:
        raise LedgerRefused(f"{source}: cannot copy the ledger ({type(error).__name__}: {error})") from None
    finally:
        scratch.unlink(missing_ok=True)


def read_ledger(data: bytes, sha256: str, where: object = LEDGER_SNAPSHOT) -> LedgerFacts:
    """The facts of the ledger whose snapshot's bytes are `data`, after its rule is recomputed from its events."""
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    try:
        try:
            db.deserialize(data)
            meta = {row["key"]: row["value"] for row in db.execute("SELECT key, value FROM meta")}
            if meta.get("schema") != SCHEMA:
                raise LedgerRefused(f"{where}: not a ledger of {SCHEMA}")
            config = LedgerConfig.from_json(meta["config"])
            runs = {row["run_key"]: _run_row(row) for row in db.execute("SELECT * FROM runs ORDER BY seq")}
            leases = {row["id"]: _lease_row(row) for row in db.execute("SELECT * FROM leases ORDER BY id")}
            charged_column = "charged_added" in {row["name"] for row in db.execute("PRAGMA table_info(leases)")}
            joined_on = _platforms(db)
            events = [dict(row) for row in db.execute("SELECT * FROM events ORDER BY seq")]
            views = _Views(db, config)  # the ledger's own reads of its money and settlements, over the snapshot
            in_force, settled, locked = views.ceilings(), views.settlements(), views.status().locked_micro
            logged = views.declaration_log()
            environments = views.platform_environments()
            proven = {lease.lease_id for lease in views.leases() if lease.proven}
        except (sqlite3.Error, KeyError, TypeError, ValueError) as error:
            raise LedgerRefused(f"{where}: cannot read the ledger ({type(error).__name__}: {error})") from None
    finally:
        db.close()
    leases = {
        key: replace(lease, proven=key in proven, platform=joined_on.get(lease.federation))
        for key, lease in leases.items()
    }
    by_lease = {settlement.lease_id: settlement for settlement in settled}
    facts = LedgerFacts(sha256, config, meta.get("environment"), runs, leases, in_force, by_lease, locked)
    facts = replace(facts, declarations=None if logged is None else tuple(logged), environments=environments)
    _replay(facts, events, where, charged_column=charged_column)
    low = frozenset(e["lease_id"] for e in events if e["kind"] in ("settle_contradicted", "cap_failed"))
    return replace(facts, contradicted=low)


class _Views(LedgerViews):
    """The ledger's views over a connection to the snapshot's bytes: no lock is taken and nothing is written."""

    def __init__(self, db: sqlite3.Connection, config: LedgerConfig) -> None:
        self.db = db
        self.config = config


def _platforms(db: sqlite3.Connection) -> dict[str, str]:
    """Each federation's platform as it joined on it (C50); none in a ledger made before the table or declaring none."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='federation_platforms'").fetchone():
        return {}
    return {row["label"]: row["platform"] for row in db.execute("SELECT label, platform FROM federation_platforms")}


def _run_row(row: Any) -> RunRow:
    return RunRow(
        row["run_key"], row["seq"], row["model"], row["state"], row["lease_id"], row["charged"], row["condition"]
    )


def _lease_row(row: Any) -> LeaseRow:
    completion = None if row["completion"] is None else json.loads(row["completion"])
    columns = row.keys()  # a sqlite3.Row: `in` on the row itself looks at its values, not its columns
    return LeaseRow(
        row["id"],
        row["run_key"],
        row["federation"],
        row["site"],
        row["model"],
        row["state"],
        row["verdict"],
        row["grant_micro"],
        row["charge_micro"],
        completion,
        charged_added=row["charged_added"] if "charged_added" in columns else 0,  # a ledger before the column
    )


class _Replay:
    """The counting rule, applied to the events in their sequence."""

    def __init__(self, facts: LedgerFacts, where: object, *, charged_column: bool = True) -> None:
        self.facts, self.where = facts, where
        self.charged_column = charged_column  # False: the ledger predates `charged_added`, so no recollect is checked
        self.done: set[str] = set()
        self.ended_by: dict[str, int] = {}  # the counted lease that made each done run done
        self.counted: dict[str, int] = {}  # how many leases of each run were settled counted so far
        self.since: dict[str, list[int]] = {}  # each run's leases issued since its last recovery
        self.base: dict[str, int | None] = {}  # the charged count its last recovery gave (None: it gave none)
        self.recovered: dict[str, tuple[int, Any]] = {}  # runs whose last event is a recovery: its seq and count
        self.latest: dict[str, int | None] = {}
        self.verdicts: dict[int, str] = {}
        self.settled: dict[int, str] = {}
        self.last_issued = 0

    def refuse(self, event: Mapping[str, Any], why: str) -> LedgerRefused:
        return LedgerRefused(
            f"{self.where}: event {event['seq']} ({event['kind']} of lease {event['lease_id']}) {why}: the ledger's "
            "tables are not what its events give"
        )

    def apply(self, event: Mapping[str, Any]) -> None:
        kind, lease_id, run = event["kind"], event["lease_id"], event["run_key"]
        if run is not None and run not in self.facts.runs:
            raise self.refuse(event, f"names run {run}, which the ledger does not hold")
        try:
            detail = json.loads(event["detail"]) if event["detail"] else {}
        except ValueError:
            raise self.refuse(event, "holds a detail that is not JSON") from None
        if kind in _SETTLED and lease_id in self.settled:
            raise self.refuse(event, f"settles a lease already settled as {self.settled[lease_id]}")
        if kind == "issue":
            if lease_id <= self.last_issued:
                raise self.refuse(event, "issues a lease id not above every earlier one")
            self.last_issued = self.latest[run] = lease_id
            self.since.setdefault(run, []).append(lease_id)
            self.recovered.pop(run, None)
        elif kind == "report":
            expected = "counts" if self.latest.get(run) == lease_id and run not in self.done else "superseded"
            if detail.get("verdict") != expected:
                raise self.refuse(
                    event, f"records the verdict {detail.get('verdict')!r} where the rule gives {expected!r}"
                )
            self.verdicts[lease_id] = expected
        elif kind in ("counted", "superseded"):
            wanted = "counts" if kind == "counted" else "superseded"
            if self.verdicts.get(lease_id) != wanted:
                raise self.refuse(event, f"settles a lease whose completion was not read as {wanted!r}")
            self.settled[lease_id] = kind
            completion = self.facts.leases[lease_id].completion or {}
            if kind == "counted":
                self.counted[run] = self.counted.get(run, 0) + 1
            if kind == "counted" and completion.get("state") == "done":
                self.done.add(run)
                self.ended_by[run] = lease_id
        elif kind == "lost":
            self.settled[lease_id] = "lost"
        elif kind == RECOVER:  # an operator put the run back to pending with no latest lease (`recoverrun`)
            if run in self.recovered:  # `recover-run` refuses a pending run: a recovery always follows an issue
                raise self.refuse(
                    event,
                    f"recovers run {run} again with no lease issued since its recovery at event "
                    f"{self.recovered[run][0]}",
                )
            was_done = run in self.done
            if was_done:
                self.recollect(event, run, detail)
            if not _is_lease(detail.get("prior_lease_id"), self.latest.get(run)):
                raise self.refuse(
                    event,
                    f"records prior lease {detail.get('prior_lease_id')!r} for run {run}, where its events give "
                    f"{self.latest.get(run)!r}",
                )
            if detail.get("rule") == RECOLLECT and not was_done:
                raise self.refuse(event, f"is a recollect of run {run}, which its events do not give as done")
            charged = detail.get("charged")
            self.latest[run] = None
            self.since[run] = []
            self.base[run] = charged if _count(charged) else None
            self.recovered[run] = (event["seq"], charged)

    def recollect(self, event: Mapping[str, Any], run: str, detail: Mapping[str, Any]) -> None:
        """A recovery of a run the events give as done is read only as a recollect (rule `recollect`) of the counted
        lease that ended it, with the SHA-256 of the operator's list and a charged count within the bounds of the rule:
        the run is not done afterwards, and the lease's counted completion stays in the history. Any other recovery of
        a done run is refused. The caller then checks that the lease is also the run's latest."""
        if detail.get("rule") != RECOLLECT or not _is_lease(detail.get("prior_lease_id"), self.ended_by[run]):
            raise self.refuse(event, f"recovers run {run}, which its events give as done")
        listed = detail.get("recollect_list_sha256")
        if not (isinstance(listed, str) and _SHA256.fullmatch(listed)):
            raise self.refuse(event, f"recollects run {run} with no SHA-256 of the operator's list: {listed!r}")
        charged, prior = detail.get("charged"), detail.get("prior_charged")
        known = self.charged_before(event, run)
        if known is None:
            raise self.refuse(
                event, f"recollects run {run}, whose last recovery gave no whole charged count of 0 or more"
            )
        if detail.get("prior_state") != "done" or not _count(charged) or not _count(prior) or prior != known:
            raise self.refuse(
                event,
                f"recollects run {run} from {detail.get('prior_state')!r} with {prior!r} charged attempts to "
                f"{charged!r}, where its events give done with {known} charged attempts before it",
            )
        counted, most = self.counted.get(run, 0), self.facts.config.max_attempts
        if not prior <= charged <= prior + counted or charged >= most:
            raise self.refuse(
                event,
                f"recollects run {run} to {charged} charged attempts: from {prior} (its count then) to "
                f"{prior + counted} (one more for each of its {counted} counted leases so far) and below "
                f"max_attempts ({most})",
            )
        self.done.discard(run)
        del self.ended_by[run]

    def charged_before(self, event: Mapping[str, Any], run: str) -> int | None:
        """The run's charged attempts as its events give them now: the count its last recovery set (0 for a run never
        recovered) and the charged attempts counted for each lease issued since. Every lease the run had at a recovery
        had a final count (`recoverrun`, condition 2b), so none of them moves it afterwards. None: the last recovery
        gave no whole count of 0 or more. A lease whose `charged_added` is not one is refused here, naming it: only a
        recollect reads the column."""
        total = self.base.get(run, 0)
        if total is None:
            return None
        for lease_id in self.since.get(run, ()):
            added = self.facts.leases[lease_id].charged_added
            if not self.charged_column:
                raise self.refuse(
                    event,
                    f"recollects run {run}, but the ledger predates the column charged_added, so the run's charged "
                    "count before the recollect cannot be checked",
                )
            if not _count(added):
                raise self.refuse(
                    event,
                    f"recollects run {run}, whose lease {lease_id} holds {added!r} as its charged_added, not a whole "
                    "number of 0 or more",
                )
            total += added
        return total


def _whole(value: object) -> bool:
    """A whole number as JSON gives it: `true` equals 1 and `1.0` equals 1 to Python's ==, and neither is one."""
    return type(value) is int


def _count(value: object) -> bool:
    """A charged count as the ledger writes one: a whole number (as `_whole`) of 0 or more."""
    return type(value) is int and value >= 0


def _is_lease(found: object, expected: int | None) -> bool:
    """`found`, a lease id read from an event, is `expected`: the run's lease, or None for a run with none."""
    return found == expected and (found is None or _whole(found))


def _replay(facts: LedgerFacts, events: list[Mapping[str, Any]], where: object, *, charged_column: bool = True) -> None:
    """Refuse a ledger whose runs' latest leases, done runs, settled leases or counted outcomes are not what its events
    give. The ledger's own arithmetic of charged attempts and money (losses, settlements, ceilings) is not repeated:
    the merge reads each lease's charge, and each run's attempts come from its counted store."""
    replay = _Replay(facts, where, charged_column=charged_column)
    for event in events:
        if event["lease_id"] is not None and event["lease_id"] not in facts.leases:
            raise replay.refuse(event, "names a lease the ledger does not hold")
        replay.apply(event)
    for key, run in facts.runs.items():
        if run.lease_id != replay.latest.get(key) or (run.state == "done") != (key in replay.done):
            raise LedgerRefused(
                f"{where}: run {key} is {run.state} on lease {run.lease_id}, but its events give lease "
                f"{replay.latest.get(key)}{', done' if key in replay.done else ', not done'}: the ledger's tables are "
                "not what its events give"
            )
        if key in replay.recovered:  # its last event is a recovery and no lease since: the row is what it left
            seq, charged = replay.recovered[key]
            if run.state != "pending" or not _count(charged) or run.charged != charged:
                raise LedgerRefused(
                    f"{where}: run {key} is {run.state} with {run.charged} charged attempts, but its last event "
                    f"({seq}) is a recovery that put it back to pending with {charged!r}: the ledger's tables are "
                    "not what its events give"
                )
        latest = facts.leases.get(run.lease_id) if run.lease_id is not None else None
        ended = None if latest is None or latest.completion is None else latest.completion.get("state")
        if run.state in _OUTCOME and latest is not None and latest.state == "counted" and ended != _OUTCOME[run.state]:
            raise LedgerRefused(
                f"{where}: run {key} is {run.state}, but its counted lease {run.lease_id} ended {ended}: the ledger's "
                "tables are not what its events give"
            )
    for lease in facts.leases.values():
        if (lease.state if lease.state in _SETTLED else None) != replay.settled.get(lease.lease_id):
            raise LedgerRefused(
                f"{where}: lease {lease.lease_id} is {lease.state}, but its events settle it as "
                f"{replay.settled.get(lease.lease_id) or 'nothing'}: the ledger's tables are not what its events give"
            )
