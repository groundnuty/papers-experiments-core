"""The merge's replay (`ledger_read.read_ledger`) refuses an `operator_recover` of a run its events give as done, so
that a recovery never erases a completed run silently. The one exception is a recollect (`recover-run --recollect`): an
event whose rule is `recollect` and whose `prior_lease_id` is the counted lease that ended the run done. The run is then
pending with no latest lease, and the old counted completion stays in the history. Every other recovery of a done run
is refused with the same message, whatever the tables say, and so is a recollect the tables do not show."""

import json
import re

import pytest
from elastic_support import leased
from recover_support import (
    FED,
    Lost,
    done_run,
    ended_again,
    events_of,
    lost_run,
    open_ledger,
    recollect_found,
)
from recover_support import recover_found as _recover
from reopen_support import sql

from expcore.campaign.ledger_read import LedgerFacts, LedgerRefused, read_ledger, take_ledger_snapshot

REMOVED = "<removed>"  # a field of the forged event given this value is taken out of it
DONE_REFUSED = r"recovers run .*, which its events give as done: the ledger's tables are not what its events give"


def _facts(found: Lost) -> LedgerFacts:
    snapshot = found.root / "ledger-snapshot.sqlite"
    take_ledger_snapshot(found.path, snapshot)
    return read_ledger(snapshot.read_bytes(), "0" * 64)


def _forge_the_last_event(found: Lost, **changes) -> None:
    """Change the detail of the ledger's last `operator_recover` event by hand; a field given `REMOVED` is taken out."""
    event = events_of(found.path)[-1]
    detail = {key: value for key, value in (json.loads(event["detail"]) | changes).items() if value != REMOVED}
    sql(found.path, "UPDATE events SET detail=? WHERE seq=?", json.dumps(detail, sort_keys=True), event["seq"])


def test_the_replay_accepts_a_recollected_ledger_and_the_old_counted_completion_stays_in_its_history(tmp_path):
    found = done_run(tmp_path, charges=(1,))
    before = _facts(found)
    assert (before.runs[found.run_key].state, before.counted(found.run_key)) == ("done", found.leases[-1])
    recollect_found(found, charged=1)
    facts = _facts(found)
    run = facts.runs[found.run_key]
    assert (run.state, run.lease_id, run.charged) == ("pending", None, 1)
    assert facts.counted(found.run_key) is None
    leases = facts.leases_of(found.run_key)
    assert [(lease.lease_id, lease.state) for lease in leases] == [(1, "counted"), (2, "counted")]
    assert leases[-1].completion["state"] == "done"  # the set-aside lease's completion is still in the history


def test_the_replay_accepts_a_recollected_run_after_its_next_issue(tmp_path):
    found = done_run(tmp_path)
    recollect_found(found, charged=1)
    ledger = open_ledger(found)
    try:
        again = leased(ledger, FED)
    finally:
        ledger.close()
    facts = _facts(found)
    assert (facts.runs[found.run_key].state, facts.runs[found.run_key].lease_id) == ("leased", again.lease_id)


@pytest.mark.parametrize(
    "forged",
    [
        {"rule": "declared"},
        {"rule": "waiver"},
        {"rule": "Recollect"},
        {"rule": REMOVED},
        {"prior_lease_id": 1},  # an earlier counted lease of the run, not the one that ended it done
        {"prior_lease_id": None},
        {"prior_lease_id": 3},  # a lease the run never had
        {"prior_lease_id": "2"},
    ],
    ids=str,
)
def test_the_replay_refuses_a_recovery_of_a_done_run_unless_its_rule_is_recollect_and_it_names_the_counted_lease(
    tmp_path, forged
):
    """A real recollect, with the one field of its event changed by hand: the run row is already pending with no latest
    lease, so only the replay's check of the event can refuse it, and it does, with the message every recovery of a done
    run has had."""
    found = done_run(tmp_path, charges=(1,))
    recollect_found(found, charged=1)
    _facts(found)  # the event as the verb wrote it is accepted
    _forge_the_last_event(found, **forged)
    with pytest.raises(LedgerRefused, match=DONE_REFUSED):
        _facts(found)


def test_the_replay_refuses_a_recovery_of_a_done_run_that_has_a_rule_the_verb_never_wrote_for_it(tmp_path):
    """The two rules of a lost run, with the right prior lease: a done run is not lost."""
    found = done_run(tmp_path)
    recollect_found(found)
    _forge_the_last_event(found, rule="declared")
    with pytest.raises(LedgerRefused, match=DONE_REFUSED):
        _facts(found)


def test_the_replay_refuses_a_recollect_event_the_tables_do_not_show(tmp_path):
    """The event is of the right rule and lease, but the run row was never changed: the event is accepted, and the run
    is then done on a lease its events say it no longer has."""
    found = done_run(tmp_path)
    recollect_found(found)
    sql(found.path, "UPDATE runs SET state='done', lease_id=? WHERE run_key=?", found.leases[-1], found.run_key)
    with pytest.raises(
        LedgerRefused, match=rf"run {re.escape(found.run_key)} is done on lease 1, .*events give lease None, not done"
    ):
        _facts(found)


def test_the_replay_refuses_a_recollected_run_whose_latest_lease_was_set_back_by_hand(tmp_path):
    found = done_run(tmp_path)
    recollect_found(found)
    sql(found.path, "UPDATE runs SET lease_id=? WHERE run_key=?", found.leases[-1], found.run_key)
    with pytest.raises(LedgerRefused, match="its events give lease None"):
        _facts(found)


def test_the_rule_recollect_does_not_excuse_a_prior_lease_the_events_do_not_give_for_a_run_that_is_not_done(tmp_path):
    """The prior-lease check of every recovery stays: an event of the rule recollect on a lost run that names an earlier
    lease than the run's latest is refused by it."""
    found = lost_run(tmp_path)
    _recover(found, charged=0)
    _forge_the_last_event(found, rule="recollect", prior_lease_id=found.leases[0])
    with pytest.raises(LedgerRefused, match=r"records prior lease 1 for run .*, where its events give 3"):
        _facts(found)


def test_a_run_recovered_then_leased_and_done_then_recollected_replays_at_each_step(tmp_path):
    """Three events of one run: a recovery of a lost run, its next lease counted done, and then the recollect of that
    lease, which was never the run's first."""
    found = lost_run(tmp_path)
    _recover(found, charged=1)
    assert _facts(found).runs[found.run_key].state == "pending"
    done = ended_again(found, work="work2")
    facts = _facts(done)
    assert (facts.runs[found.run_key].state, facts.counted(found.run_key)) == ("done", done.leases[-1])
    recollect_found(done, charged=1)
    facts = _facts(done)
    run = facts.runs[found.run_key]
    assert (run.state, run.lease_id, run.charged) == ("pending", None, 1)
    assert facts.counted(found.run_key) is None
    assert [lease.state for lease in facts.leases_of(found.run_key)] == ["counted"] * 4
    first, second = (json.loads(event["detail"]) for event in events_of(done.path))
    assert (first["rule"], second["rule"], second["prior_lease_id"]) == ("waiver", "recollect", done.leases[-1])
    assert second["prior_state"] == "done"


def test_a_run_recollected_twice_replays_and_the_second_event_names_the_second_lease(tmp_path):
    found = done_run(tmp_path)
    recollect_found(found, charged=0)
    again = ended_again(found, work="work2")
    assert _facts(again).counted(found.run_key) == again.leases[-1]
    recollect_found(again, charged=0)
    facts = _facts(again)
    assert (facts.runs[found.run_key].state, facts.runs[found.run_key].lease_id) == ("pending", None)
    first, second = (json.loads(event["detail"]) for event in events_of(again.path))
    assert (first["prior_lease_id"], second["prior_lease_id"]) == (found.leases[0], again.leases[-1])
    # the first lease was set aside by the first recollect: the second recollect cannot name it
    _forge_the_last_event(again, prior_lease_id=found.leases[0])
    with pytest.raises(LedgerRefused, match=DONE_REFUSED):
        _facts(again)
