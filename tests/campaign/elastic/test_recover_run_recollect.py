"""`recover-run --recollect LISTFILE`: an operator sets aside the counted lease of a `done` run whose result the harness
lost, so that the run is collected again. It is the one way a done run goes back to pending: a recovery never erases a
completed run silently, so the run must be named in a list file the verb reads once and hashes, its latest lease must be
the counted one that ended it `done`, and the charged count it is given is from its own count to that count plus the
number of its counted leases. Each refusal changes one thing of the done run the success test accepts, and must leave
every table of the working copy, `sqlite_sequence` included, and the sealed final's bytes as they were."""

import errno
import hashlib
import json
import os
import sqlite3

import pytest
from elastic_support import FakeClock, assert_invariants, finish, leased
from recover_support import (
    FED,
    WHY,
    assert_only_the_run_and_one_event_changed,
    done_run,
    event_detail,
    events_of,
    list_naming,
    lost_run,
    open_ledger,
    recollect_arguments,
    recollect_found,
    recover_found,
    write_list,
)
from recover_support import assert_refused as _refused_as_is
from reopen_support import dump, sha256_of, sql

from expcore.campaign.elastic import Ledger, awareness, recollectlist
from expcore.campaign.elastic import recoverrun as module
from expcore.campaign.elastic.recollectlist import MAX_BYTES
from expcore.campaign.elastic.records import RecoverRefused
from expcore.campaign.lock import DispatchLock

OTHER = "task=task-1|model=m1|condition=api-none"
BUDGET = {"max_usd": 10.0, "grants_usd": {"m1": 1.0}}


def _refused(found, number, phrase, **changes) -> str:
    return _refused_as_is(found, number, phrase, **recollect_arguments(found, changes))


def _run_row(tables: dict, found) -> tuple:
    return next(row for row in tables["runs"] if row[0] == found.run_key)


def test_a_done_run_goes_back_to_pending_and_only_its_row_and_one_event_change_and_its_counted_lease_stays_counted(
    tmp_path,
):
    """The success: the run is pending with the chosen count and no latest lease, every lease row (the old counted lease
    among them), every settlement and every other table is as it was, the log has one more row, and the sealed final is
    byte for byte as it was."""
    found = done_run(tmp_path)
    listing = list_naming(found)
    before, final = dump(found.path), sha256_of(found.source)
    done = recollect_found(found, recollect=listing, charged=0)
    after = dump(found.path)
    assert (done.run_key, done.prior_state, done.prior_charged, done.charged, done.rule) == (
        found.run_key,
        "done",
        0,
        0,
        "recollect",
    )
    assert (done.prior_lease_id, done.leases, done.list_sha256) == (found.leases[-1], found.leases, sha256_of(listing))
    assert_only_the_run_and_one_event_changed(found, before, after)
    old, new = _run_row(before, found), _run_row(after, found)
    assert (old[5], old[6], new[5], new[6]) == ("done", 0, "pending", 0)
    assert (old[7], new[7]) == (found.leases[-1], None)
    assert [row[1:] for row in after["leases"] if row[0] == found.leases[-1]] == [
        row[1:] for row in before["leases"] if row[0] == found.leases[-1]
    ]
    with sqlite3.connect(found.path) as db:
        assert db.execute("SELECT state FROM leases WHERE id=?", (found.leases[-1],)).fetchone() == ("counted",)
    (event,) = events_of(found.path)
    assert (event["run_key"], event["lease_id"], event["federation"], event["seq"]) == (
        found.run_key,
        None,
        None,
        done.event_seq,
    )
    assert sha256_of(found.source) == final == done.source_sha256


def test_the_event_names_the_rule_the_lease_set_aside_the_lists_hash_the_source_the_reason_and_the_actor(tmp_path):
    found = done_run(tmp_path, charges=(1,))
    listing = list_naming(found)
    recollect_found(found, recollect=listing, charged=2)
    assert event_detail(found.path) == {
        "actor": "op-1",
        "charged": 2,
        "leases": [1, 2],
        "prior_charged": 1,
        "prior_lease_id": found.leases[-1],
        "prior_state": "done",
        "reason": WHY,
        "recollect_list_sha256": hashlib.sha256(listing.read_bytes()).hexdigest(),
        "rule": "recollect",
        "run_key": found.run_key,
        "source_sha256": sha256_of(found.source),
    }


@pytest.mark.parametrize(
    ("charges", "ended_charged", "charged"),
    [
        ((), 0, 0),  # kept: a successful attempt added none
        ((), 0, 1),  # the lost attempt counted too
        ((1,), 0, 1),
        ((1,), 0, 2),  # above the run's own count by one
        ((0,), 0, 2),  # above the run's own count by two: its two counted leases (the first charged nothing)
        ((), 1, 1),
        ((), 1, 2),
    ],
)
def test_the_run_is_pending_with_any_count_from_its_own_to_its_own_plus_its_counted_leases_below_max_attempts(
    tmp_path, charges, ended_charged, charged
):
    found = done_run(tmp_path, charges=charges, ended_charged=ended_charged)
    before = dump(found.path)
    done = recollect_found(found, charged=charged)
    after = dump(found.path)
    assert (done.prior_charged, done.charged, done.rule) == (found.charged, charged, "recollect")
    assert_only_the_run_and_one_event_changed(found, before, after)
    assert (_run_row(after, found)[5], _run_row(after, found)[6]) == ("pending", charged)
    assert event_detail(found.path)["rule"] == "recollect"


def test_the_list_is_one_run_key_per_line_with_blank_lines_comments_spaces_and_carriage_returns_left_out(tmp_path):
    found = done_run(tmp_path)
    listing = found.root / "crlf.txt"
    listing.write_bytes(f"# header\r\n\r\n   # indented comment\r\n{OTHER}\r\n  {found.run_key}  \r\n".encode())
    done = recollect_found(found, recollect=listing, dry_run=True)
    assert done.list_sha256 == sha256_of(listing)
    assert recollectlist.read_run_list(listing).keys == frozenset({OTHER, found.run_key})


def test_a_list_of_exactly_the_largest_size_is_read(tmp_path):
    found = done_run(tmp_path)
    head = f"{found.run_key}\n# ".encode()
    listing = found.root / "largest.txt"
    listing.write_bytes(head + b"x" * (MAX_BYTES - len(head)))
    assert listing.stat().st_size == MAX_BYTES
    assert recollect_found(found, recollect=listing, dry_run=True).list_sha256 == sha256_of(listing)


def test_a_dry_run_decides_every_condition_writes_nothing_and_says_what_the_real_call_does(tmp_path):
    found = done_run(tmp_path)
    before, final = dump(found.path), sha256_of(found.source)
    done = recollect_found(found, dry_run=True)
    assert (done.event_seq, done.rule, done.source_sha256, done.prior_lease_id) == (
        None,
        "recollect",
        final,
        found.leases[-1],
    )
    assert dump(found.path) == before
    assert sha256_of(found.source) == final
    assert events_of(found.path) == []
    did = recollect_found(found)
    assert (did.event_seq is not None, did.rule, did.prior_lease_id, did.list_sha256) == (
        True,
        done.rule,
        done.prior_lease_id,
        done.list_sha256,
    )


def test_a_recollected_run_is_leased_again_with_the_chosen_count_as_its_base_and_ends_as_any_other(tmp_path):
    """The rule's purpose, on the ledger's own paths: the run is the first pending one, its lease takes N as its
    attempt base, a completion of it counts, and the ledger keeps its invariants."""
    found = done_run(tmp_path, charges=(1,))
    recollect_found(found, charged=2)
    ledger = open_ledger(found)
    try:
        run = ledger.run(found.run_key)
        assert (run.state, run.charged, run.lease_id) == ("pending", 2, None)
        again = leased(ledger, FED)
        assert (again.run_key, again.attempt_base, again.lease_id) == (found.run_key, 2, found.leases[-1] + 1)
        found.clock.advance(60)
        assert finish(ledger, again, state="done", charged=0) == "counted"
        done = ledger.run(found.run_key)
        assert (done.state, done.charged, done.lease_id) == ("done", 2, again.lease_id)
        assert ledger.lease(found.leases[-1]).state == "counted"  # the old lease is still counted
    finally:
        ledger.close()


def test_a_second_call_on_the_same_run_is_refused(tmp_path):
    found = done_run(tmp_path)
    recollect_found(found)
    _refused(found, 1, f"run {found.run_key} is pending, not done")
    assert len(events_of(found.path)) == 1


def test_without_recollect_a_done_run_is_refused_as_before(tmp_path):
    found = done_run(tmp_path)
    assert (
        _refused_as_is(found, 1, f"run {found.run_key} is done, not infra_exhausted or harness_error")
        == f"condition 1 (the run): run {found.run_key} is done, not infra_exhausted or harness_error"
    )


def test_a_list_alone_does_not_recollect_a_run_that_is_lost(tmp_path):
    """The rule is for a done run: a lost one is recovered without a list, as before."""
    found = lost_run(tmp_path)
    _refused(found, 1, f"run {found.run_key} is infra_exhausted, not done", charged=0)


@pytest.mark.parametrize("state", ["pending", "leased", "infra_exhausted", "harness_error"])
def test_a_run_that_is_not_done_is_refused(tmp_path, state):
    found = done_run(tmp_path)
    sql(found.path, "UPDATE runs SET state=? WHERE run_key=?", state, found.run_key)
    _refused(found, 1, f"is {state}, not done")


def test_a_run_the_ledger_does_not_hold_is_refused(tmp_path):
    found = done_run(tmp_path)
    _refused(
        found, 1, "the ledger has no run task=none", run_key="task=none", recollect=list_naming(found, "task=none")
    )


@pytest.mark.parametrize(
    "lines",
    [
        [],  # a list of comments and blank lines
        [OTHER],
        ["TASK=TASK-0|MODEL=M1|CONDITION=API-NONE"],  # a run key is matched as it is, not folded
        ["task=task-0|model=m1|condition=api-none|"],  # not a prefix or a longer key either
        ["task=task-0|model=m1|condition=api"],
    ],
)
def test_a_run_that_is_not_one_of_the_lists_keys_is_refused(tmp_path, lines):
    found = done_run(tmp_path)
    listing = write_list(found.root, "# only these", "", *lines)
    message = _refused(found, 6, f"run {found.run_key} is not in the list", recollect=listing)
    assert f"({len(set(lines))} run keys, SHA-256 {sha256_of(listing)})" in message


def test_a_list_that_is_not_there_is_refused(tmp_path):
    found = done_run(tmp_path)
    _refused(found, 6, "cannot be opened", recollect=found.root / "none.txt")


def test_a_symbolic_link_to_a_list_is_refused(tmp_path):
    found = done_run(tmp_path)
    link = found.root / "link.txt"
    link.symlink_to(list_naming(found))
    _refused(found, 6, "is a symbolic link", recollect=link)


def test_a_directory_and_a_named_pipe_are_not_lists(tmp_path):
    found = done_run(tmp_path)
    _refused(found, 6, "is not a regular file", recollect=found.root)
    pipe = found.root / "pipe.txt"
    os.mkfifo(pipe)
    _refused(found, 6, "is not a regular file", recollect=pipe)


class _Unreadable:
    """The list's open file, as `os.fdopen` gave it, whose read fails; it notes its descriptor when it is closed."""

    def __init__(self, handle, closed: list[int]) -> None:
        self.handle, self.fd, self.closed = handle, handle.fileno(), closed

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> None:
        self.handle.close()
        if self.handle.closed:
            self.closed.append(self.fd)

    def read(self, size: int) -> bytes:
        raise OSError(errno.EIO, "Input/output error")


class _OsFailingAfterTheOpen:
    """The `os` of the list's reader, whose `fstat` or whose file's `read` fails once the list is open, and which keeps
    the descriptors it opened and the ones that were closed."""

    def __init__(self, failing: str) -> None:
        self.failing, self.opened, self.closed = failing, [], []

    def __getattr__(self, name):
        return getattr(os, name)

    def open(self, *args):
        self.opened.append(os.open(*args))
        return self.opened[-1]

    def close(self, fd):
        self.closed.append(fd)
        os.close(fd)

    def fstat(self, fd):
        if self.failing == "fstat":
            raise OSError(errno.EIO, "Input/output error")
        return os.fstat(fd)

    def fdopen(self, fd, mode):
        handle = os.fdopen(fd, mode)
        return _Unreadable(handle, self.closed) if self.failing == "read" else handle


@pytest.mark.parametrize("failing", ["fstat", "read"])
def test_a_list_that_cannot_be_read_once_it_is_open_is_refused_as_condition_6_and_its_descriptor_is_closed(
    tmp_path, monkeypatch, failing
):
    found = done_run(tmp_path)
    fake = _OsFailingAfterTheOpen(failing)
    monkeypatch.setattr(recollectlist, "os", fake)
    message = _refused(found, 6, "cannot be read (OSError: Input/output error)", recollect=list_naming(found))
    assert "recollect list" in message
    assert len(fake.opened) == 1
    assert fake.closed == fake.opened


def test_a_list_over_the_largest_size_is_refused_whatever_it_says(tmp_path):
    found = done_run(tmp_path)
    listing = found.root / "big.txt"
    listing.write_bytes(f"{found.run_key}\n# ".encode() + b"x" * MAX_BYTES)
    _refused(found, 6, f"is larger than {MAX_BYTES} bytes", recollect=listing)


def test_a_list_that_is_not_utf8_is_refused_though_its_run_key_is_in_it(tmp_path):
    found = done_run(tmp_path)
    listing = found.root / "latin.txt"
    listing.write_bytes(f"{found.run_key}\n# caf\xe9\n".encode("latin-1"))
    _refused(found, 6, "is not UTF-8 text", recollect=listing)


@pytest.mark.parametrize("state", ["superseded", "lost", "cancelled", "returned"])
def test_a_latest_lease_that_is_not_counted_is_refused(tmp_path, state):
    found = done_run(tmp_path, charges=(1,))
    sql(found.path, "UPDATE leases SET state=? WHERE id=?", state, found.leases[-1])
    _refused(found, 1, f"its latest lease {found.leases[-1]} is {state} and its completion ended done")


def test_a_latest_lease_whose_completion_did_not_end_done_is_refused(tmp_path):
    found = done_run(tmp_path)
    with sqlite3.connect(found.path) as db:
        (text,) = db.execute("SELECT completion FROM leases WHERE id=?", (found.leases[-1],)).fetchone()
        ended = json.dumps({**json.loads(text), "state": "infra_fail"}, sort_keys=True)
        db.execute("UPDATE leases SET completion=? WHERE id=?", (ended, found.leases[-1]))
    _refused(found, 1, f"its latest lease {found.leases[-1]} is counted and its completion ended infra_fail")


def test_a_done_run_with_no_latest_lease_is_refused(tmp_path):
    found = done_run(tmp_path)
    sql(found.path, "UPDATE runs SET lease_id=NULL WHERE run_key=?", found.run_key)
    _refused(found, 1, "it has no latest lease of its own (lease None)")


@pytest.mark.parametrize("state", ["issued", "sent", "reported"])
def test_an_earlier_lease_of_the_run_in_flight_or_reported_is_refused(tmp_path, state):
    """The earlier lease is the one set to a state in flight: the latest is the counted one the rule needs."""
    found = done_run(tmp_path, charges=(1,))
    sql(found.path, "UPDATE leases SET state=? WHERE id=?", state, found.leases[0])
    _refused(found, 2, f"lease {found.leases[0]} ({state})")


def test_an_earlier_lease_expired_with_its_holder_not_proven_ended_is_refused(tmp_path):
    found = done_run(tmp_path, charges=(1,))
    sql(found.path, "UPDATE leases SET state='expired' WHERE id=?", found.leases[0])
    _refused(found, 2, f"lease {found.leases[0]} (expired)")


def test_an_earlier_lease_lost_with_no_settle_in_a_ledger_with_a_budget_is_refused(tmp_path):
    """Condition 2b holds as for a lost run: the count of that lease may still move."""
    found = done_run(tmp_path, charges=(1,), **BUDGET)
    sql(found.path, "UPDATE leases SET state='lost' WHERE id=?", found.leases[0])
    _refused(found, "2b", f"lease {found.leases[0]} (lost)")


@pytest.mark.parametrize(
    ("charges", "charged", "phrase"),
    [
        ((1,), 0, "from 1 (its charged attempts now) to 3 (and one more for each of its 2 counted leases)"),
        ((), 2, "from 0 (its charged attempts now) to 1 (and one more for each of its 1 counted leases)"),
        ((1,), 3, "to 3 (and one more for each of its 2 counted leases), and below the ledger's max_attempts (3)"),
        ((1, 1), 3, "from 2 (its charged attempts now) to 5"),  # inside the bounds, but not below max_attempts
        ((), -1, "is not a count the recollect of run"),
        ((), 100, "is not a count the recollect of run"),
    ],
)
def test_a_charged_count_outside_the_runs_own_to_its_own_plus_its_counted_leases_below_max_attempts_is_refused(
    tmp_path, charges, charged, phrase
):
    found = done_run(tmp_path, charges=charges)
    _refused(found, 3, phrase, charged=charged)


@pytest.mark.parametrize("dry_run", [False, True])
def test_a_ledger_made_before_the_column_charged_added_is_refused_as_condition_3_and_left_as_it_was(tmp_path, dry_run):
    """The replay recomputes the run's count from each lease's `charged_added` and reads a ledger without the column as
    0 for every lease, so it would refuse the event the verb committed: the verb refuses it first, as condition 3."""
    found = done_run(tmp_path)
    sql(found.path, "ALTER TABLE leases DROP COLUMN charged_added")
    message = _refused(found, 3, "predates the column charged_added", dry_run=dry_run)
    assert f"run {found.run_key}" in message
    assert events_of(found.path) == []


def test_a_ledger_made_before_the_column_charged_added_still_has_a_lost_run_recovered_without_recollect(tmp_path):
    found = lost_run(tmp_path)
    sql(found.path, "ALTER TABLE leases DROP COLUMN charged_added")
    done = recover_found(found, charged=1)
    assert (done.rule, done.charged) == ("waiver", 1)


@pytest.mark.parametrize("charged", [True, 1.0, "1", None])
def test_a_charged_count_that_is_not_a_whole_number_is_a_usage_error(tmp_path, charged):
    found = done_run(tmp_path)
    with pytest.raises(ValueError, match="whole number"):
        recollect_found(found, charged=charged)


@pytest.mark.parametrize("dry_run", [False, True])
def test_a_controller_that_says_it_honours_operator_writes_refuses_the_recollect_as_any_recovery(tmp_path, dry_run):
    found = done_run(tmp_path)
    ledger = open_ledger(found)
    try:
        _refused(found, 5, "a controller holds this ledger and says it honours operator writes", dry_run=dry_run)
    finally:
        ledger.close()


def test_a_controller_that_does_not_say_it_honours_operator_writes_refuses_it_too(tmp_path):
    found = done_run(tmp_path)
    before = dump(found.path)
    with DispatchLock(found.path.parent), pytest.raises(RecoverRefused, match="a controller holds this ledger:"):
        recollect_found(found)
    assert dump(found.path) == before


def test_a_probe_that_cannot_tell_refuses_it(tmp_path, monkeypatch):
    found = done_run(tmp_path)
    monkeypatch.setattr(awareness, "controller_of", lambda path: awareness.UNKNOWN)
    _refused(found, 5, "could not tell whether a controller holds this ledger")


@pytest.mark.parametrize(
    ("change", "phrase"),
    [
        ("state='pending'", "holds run {run} as pending with 0 charged attempts"),
        ("state='infra_exhausted'", "as infra_exhausted with 0 charged attempts"),
        ("charged=1", "as done with 1 charged attempts"),
    ],
)
def test_a_sealed_final_whose_run_differs_from_the_working_copys_is_refused_as_for_any_recovery(
    tmp_path, change, phrase
):
    found = done_run(tmp_path)
    sql(found.source, f"UPDATE runs SET {change} WHERE run_key=?", found.run_key)
    message = _refused(found, 4, "the copy has diverged for this run")
    assert phrase.format(run=found.run_key) in message


def test_a_sealed_final_that_is_not_there_is_refused(tmp_path):
    found = done_run(tmp_path)
    _refused(found, 4, "cannot be opened", source=found.root / "none.sqlite")


@pytest.mark.parametrize("dry_run", [False, True])
def test_a_latest_lease_that_changed_while_the_sealed_final_was_read_is_refused_by_the_last_decision(
    tmp_path, monkeypatch, dry_run
):
    """The first decision passed; the lease is set aside by another hand while the sealed final is read, and the
    decision under the lock, which a dry run makes too, sees it."""
    found = done_run(tmp_path, charges=(1,))
    reader = module.read_source

    def interleaved(*args):
        sql(found.path, "UPDATE leases SET state='superseded' WHERE id=?", found.leases[-1])
        return reader(*args)

    monkeypatch.setattr(module, "read_source", interleaved)
    with pytest.raises(
        RecoverRefused, match=r"^condition 1 \(the run\): .*is superseded and its completion ended done"
    ):
        recollect_found(found, dry_run=dry_run)
    assert events_of(found.path) == []


def test_a_ledger_that_a_recollect_changed_keeps_every_invariant_of_the_ledger_until_the_run_is_done_again(tmp_path):
    """At the run's own count the sum of what its leases were counted for is the run's count. Once the run ends `done`
    again, two of its leases are counted done, by design: the old one stays counted, set aside, and the helper's
    check that a run is counted done once is not asked of that ledger."""
    found = done_run(tmp_path, charges=(1,))
    recollect_found(found, charged=1)
    ledger = open_ledger(found)
    try:
        assert_invariants(ledger)
        again = leased(ledger, FED)
        assert_invariants(ledger)
        found.clock.advance(60)
        assert finish(ledger, again, state="done", charged=0) == "counted"
        counted_done = [
            lease.lease_id
            for lease in ledger.leases()
            if lease.run_key == found.run_key and lease.state == "counted" and lease.completion_state == "done"
        ]
        assert counted_done == [found.leases[-1], again.lease_id]
    finally:
        ledger.close()


def test_a_sweep_leaves_a_recollected_run_pending(tmp_path):
    found = done_run(tmp_path)
    recollect_found(found, charged=1)
    ledger = Ledger.open(found.path, clock=FakeClock(found.clock() + 10))
    try:
        ledger.sweep()
        run = ledger.run(found.run_key)
        assert (run.state, run.charged, run.lease_id) == ("pending", 1, None)
    finally:
        ledger.close()
