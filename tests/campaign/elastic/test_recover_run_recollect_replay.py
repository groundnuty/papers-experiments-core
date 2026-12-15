"""The merge's replay (`ledger_read.read_ledger`) refuses an `operator_recover` of a run its events give as done, so
that a recovery never erases a completed run silently. The one exception is a recollect (`recover-run --recollect`): an
event whose rule is `recollect` and whose `prior_lease_id` is the counted lease that ended the run done. The run is then
pending with no latest lease, and the old counted completion stays in the history. Every other recovery of a done run
is refused with the same message, whatever the tables say, and so is a recollect the tables do not show."""

import hashlib
import json
import re

import pytest
from elastic_support import leased
from recover_support import (
    FED,
    Lost,
    done_after_losses,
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
LIST_SHA = hashlib.sha256(b"the operator's list").hexdigest()


def _facts(found: Lost) -> LedgerFacts:
    snapshot = found.root / "ledger-snapshot.sqlite"
    take_ledger_snapshot(found.path, snapshot)
    return read_ledger(snapshot.read_bytes(), "0" * 64)


def _forge_the_last_event(found: Lost, *, index: int = -1, **changes) -> None:
    """Change the detail of the ledger's last `operator_recover` event (the `index`-th) by hand; a field given `REMOVED`
    is taken out."""
    event = events_of(found.path)[index]
    detail = {key: value for key, value in (json.loads(event["detail"]) | changes).items() if value != REMOVED}
    sql(found.path, "UPDATE events SET detail=? WHERE seq=?", json.dumps(detail, sort_keys=True), event["seq"])


def _forge_the_last_event_and_the_row(found: Lost, **changes) -> None:
    """`_forge_the_last_event`, and the run row's charged count made the event's when that is a whole number, so that
    the row is what the forged event says and only the event's own fields can be refused."""
    _forge_the_last_event(found, **changes)
    if type(changes.get("charged")) is int:
        sql(found.path, "UPDATE runs SET charged=? WHERE run_key=?", changes["charged"], found.run_key)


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


@pytest.mark.parametrize(
    "listed",
    [
        pytest.param(REMOVED, id="missing"),
        pytest.param(None, id="null"),
        pytest.param("", id="empty"),
        pytest.param(5, id="number"),
        pytest.param("0" * 63, id="too-short"),
        pytest.param("0" * 65, id="too-long"),
        pytest.param("A" * 64, id="uppercase"),
        pytest.param("g" * 64, id="not-hex"),
        pytest.param(LIST_SHA + "\n", id="trailing-newline"),
    ],
)
def test_the_replay_refuses_a_recollect_that_carries_no_sha256_of_the_operators_list(tmp_path, listed):
    found = done_run(tmp_path, charges=(1,))
    recollect_found(found, charged=1)
    _facts(found)  # the event as the verb wrote it, with the list's hash, is accepted
    _forge_the_last_event(found, recollect_list_sha256=listed)
    with pytest.raises(LedgerRefused, match=r"recollects run .* with no SHA-256 of the operator's list"):
        _facts(found)


@pytest.mark.parametrize("charged", [2, 3, 4, 5])
def test_the_replay_accepts_every_count_the_verb_accepts_at_and_between_both_bounds(tmp_path, charged):
    """The run is done on 2 charged attempts with 3 counted leases (two `infra_fail`, one `done`): the verb accepts 2 to
    5 under a `max_attempts` of 6."""
    found = done_run(tmp_path, charges=(1, 1), max_attempts=6)
    recollect_found(found, charged=charged)
    run = _facts(found).runs[found.run_key]
    assert (run.state, run.lease_id, run.charged) == ("pending", None, charged)


@pytest.mark.parametrize("charged", [2, 3])
def test_the_replay_accepts_a_recollect_of_a_run_whose_earlier_attempts_were_lost_and_settled(tmp_path, charged):
    """The run's two charged attempts are the losses' settles, which its counted lease does not carry: the replay's
    count of the run before the recollect is the one the verb read, whatever made it."""
    found = done_after_losses(tmp_path, max_attempts=6)
    recollect_found(found, charged=charged)
    run = _facts(found).runs[found.run_key]
    assert (run.state, run.lease_id, run.charged) == ("pending", None, charged)


def test_the_replay_accepts_a_run_recollected_twice_with_its_count_raised_each_time(tmp_path):
    found = done_run(tmp_path, charges=(1,), max_attempts=6)
    recollect_found(found, charged=2)
    again = ended_again(found, work="work2", charged=1)  # the second done attempt charges one more: 3
    recollect_found(again, charged=5)  # from 3 to 3 plus its four counted leases, below 6
    run = _facts(again).runs[found.run_key]
    assert (run.state, run.lease_id, run.charged) == ("pending", None, 5)
    first, second = (json.loads(event["detail"]) for event in events_of(again.path))
    assert (first["prior_charged"], first["charged"], second["prior_charged"], second["charged"]) == (1, 2, 3, 5)


@pytest.mark.parametrize(
    ("max_attempts", "forged"),
    [
        (6, {"charged": 1}),  # below the run's own count: the charge lowered
        (6, {"charged": 0, "prior_charged": 0}),  # lowered to nothing, with a prior count that says there was none
        (7, {"charged": 6}),  # above the run's count plus its counted leases (2 + 3)
        (5, {"charged": 5}),  # inside those bounds, but not below max_attempts
        (6, {"prior_charged": 1, "charged": 2}),  # a prior count the events do not give (they give 2)
        (6, {"prior_charged": 3, "charged": 3}),
        (6, {"prior_charged": 1, "charged": 1}),
        (6, {"prior_state": "pending"}),
        (6, {"prior_state": REMOVED}),
        (6, {"charged": True}),  # `true` is 1 to Python's ==, and a count is a whole number
        (6, {"charged": 2.0}),
        (6, {"charged": "2"}),
        (6, {"charged": None}),
        (6, {"charged": REMOVED}),
        (6, {"prior_charged": True}),
        (6, {"prior_charged": 2.0}),
        (6, {"prior_charged": None}),
        (6, {"prior_charged": REMOVED}),
    ],
    ids=lambda value: str(value).replace("<removed>", "removed").replace(" ", ""),
)
def test_the_replay_refuses_a_recollect_whose_charge_is_not_the_one_the_rule_and_the_events_give(
    tmp_path, max_attempts, forged
):
    """A real recollect of a run done on 2 charged attempts with 3 counted leases, with the event's charge fields
    changed by hand and the run row made to say the same, so that only the replay's check of the event can refuse it."""
    found = done_run(tmp_path, charges=(1, 1), max_attempts=max_attempts)
    recollect_found(found, charged=2)
    _facts(found)
    _forge_the_last_event_and_the_row(found, **forged)
    with pytest.raises(LedgerRefused, match=r"recollects run .* (from .* with .* charged attempts to|to \d+ charged)"):
        _facts(found)


def test_the_replay_refuses_a_recollect_after_a_recovery_whose_charged_count_was_not_a_whole_number(tmp_path):
    """The run was recovered once as a lost run, its next lease ended it done, and it is recollected: the count the
    replay starts from is the first recovery's, which the event gave as a boolean."""
    found = lost_run(tmp_path)
    _recover(found, charged=1)
    _forge_the_last_event(found, charged=True)
    done = ended_again(found, work="work2")
    recollect_found(done, charged=1)
    with pytest.raises(LedgerRefused, match=r"recollects run .*, whose last recovery gave no whole charged count"):
        _facts(done)


def test_the_replay_refuses_a_recovered_run_with_no_lease_since_whose_event_gave_no_whole_count(tmp_path):
    found = lost_run(tmp_path)
    _recover(found, charged=1)
    _forge_the_last_event(found, charged="1")
    with pytest.raises(
        LedgerRefused, match=r"its last event \(\d+\) is a recovery that put it back to pending with '1'"
    ):
        _facts(found)


def test_the_replay_refuses_a_prior_lease_that_is_a_boolean_for_a_run_whose_lease_is_the_first(tmp_path):
    """Lease 1 is the run's counted lease, and JSON `true` equals 1 to Python's ==: it is not a lease id."""
    found = done_run(tmp_path)
    recollect_found(found)
    _facts(found)
    _forge_the_last_event(found, prior_lease_id=True)
    with pytest.raises(LedgerRefused, match=DONE_REFUSED):
        _facts(found)


def test_the_replay_refuses_a_prior_lease_that_is_a_boolean_for_a_lost_run_whose_lease_is_the_first(tmp_path):
    found = lost_run(tmp_path, charges=(1,), max_attempts=1)
    assert found.leases == (1,)
    _recover(found, charged=0)
    _facts(found)
    _forge_the_last_event(found, prior_lease_id=True)
    with pytest.raises(LedgerRefused, match=r"records prior lease True for run .*, where its events give 1"):
        _facts(found)


def test_the_replay_refuses_the_rule_recollect_on_a_run_the_events_do_not_give_as_done(tmp_path):
    """A recovery of a lost run, the right prior lease and a list's hash, relabelled `recollect`: the run never ended
    done, so there is no counted lease to set aside, whatever the event says."""
    found = lost_run(tmp_path)
    _recover(found, charged=1)  # a waiver
    _forge_the_last_event(found, rule="recollect", recollect_list_sha256=LIST_SHA)
    with pytest.raises(LedgerRefused, match=r"is a recollect of run .*, which its events do not give as done"):
        _facts(found)


@pytest.mark.parametrize("made", ["recollect", "waiver"])
@pytest.mark.parametrize(
    "corrupted",
    [
        ("UPDATE runs SET state='harness_error' WHERE run_key=?", ()),  # the row the verb left, with its state changed
        ("UPDATE runs SET state='infra_exhausted' WHERE run_key=?", ()),
        ("UPDATE runs SET state='leased' WHERE run_key=?", ()),
        ("UPDATE runs SET charged=charged+1 WHERE run_key=?", ()),
        ("UPDATE runs SET charged=0 WHERE run_key=?", ()),
    ],
    ids=lambda corrupted: corrupted[0].split(" SET ")[1].split(" WHERE")[0],
)
def test_the_replay_refuses_a_recovered_run_with_no_lease_since_whose_row_is_not_pending_with_the_events_count(
    tmp_path, made, corrupted
):
    """After a recovery that no lease followed, the run row is pending with the charged count the event gave and no
    latest lease. A row that says anything else with its latest lease still cleared is refused, by the recollect rule's
    event and by the old rules' alike."""
    if made == "recollect":
        found = done_run(tmp_path, charges=(1,))
        recollect_found(found, charged=1)
    else:
        found = lost_run(tmp_path)
        _recover(found, charged=1)
    _facts(found)  # as the verb left it
    statement, _ = corrupted
    sql(found.path, statement, found.run_key)
    with pytest.raises(LedgerRefused, match=r"its last event \(\d+\) is a recovery that put it back to pending with 1"):
        _facts(found)


def test_a_ledger_made_before_the_column_charged_added_still_replays_as_it_did_when_no_recollect_is_in_it(tmp_path):
    """The replay reads `charged_added` only to check a recollect: a ledger without the column is read as before, its
    leases' counts as 0."""
    found = lost_run(tmp_path)
    _recover(found, charged=1)
    sql(found.path, "ALTER TABLE leases DROP COLUMN charged_added")
    facts = _facts(found)
    assert {lease.charged_added for lease in facts.leases.values()} == {0}
    assert facts.runs[found.run_key].state == "pending"


@pytest.mark.parametrize(("made", "charged"), [("waiver", 0), ("declared", 1)])
def test_the_replay_refuses_a_recovered_run_with_no_lease_since_whose_event_gave_a_negative_count(
    tmp_path, made, charged
):
    """The row says what the event says, -1, and the event was never one the verb writes (it requires 0 or more): the
    row check of every rule refuses a count that is below 0, as one that is not a whole number."""
    found = lost_run(tmp_path, state="harness_error", charges=(1,))
    assert _recover(found, charged=charged).rule == made
    _facts(found)
    _forge_the_last_event(found, charged=-1)
    sql(found.path, "UPDATE runs SET charged=-1 WHERE run_key=?", found.run_key)
    with pytest.raises(
        LedgerRefused, match=r"its last event \(\d+\) is a recovery that put it back to pending with -1"
    ):
        _facts(found)


def test_the_replay_refuses_a_recollect_that_follows_a_recovery_whose_count_was_negative_and_charges_negatively(
    tmp_path,
):
    """A waiver of -1 gives the replay a count of -1 for the run, the recollect after it names -1 as the run's count
    then and as the count it sets, and the row says -1: every comparison holds, and only the lower bound refuses."""
    found = lost_run(tmp_path)
    _recover(found, charged=1)
    done = ended_again(found, work="work2")
    recollect_found(done, charged=1)
    _facts(done)
    _forge_the_last_event(done, index=0, charged=-1)
    _forge_the_last_event(done, index=1, prior_charged=-1, charged=-1)
    sql(done.path, "UPDATE runs SET charged=-1 WHERE run_key=?", done.run_key)
    with pytest.raises(LedgerRefused, match=r"recollects run .*, whose last recovery gave no whole charged count of 0"):
        _facts(done)


@pytest.mark.parametrize("added", ["bad", 1.5, -1], ids=repr)
def test_the_replay_refuses_a_recollect_of_a_run_with_a_lease_whose_charged_added_is_not_a_count_naming_the_lease(
    tmp_path, added
):
    """The run's count before the recollect is summed from its leases' `charged_added`: a text or a fraction in the
    column is a refusal of the ledger, not a `TypeError` of the sum, and a negative number is refused as the writer
    would never have written it."""
    found = done_run(tmp_path, charges=(1,), max_attempts=6)
    recollect_found(found, charged=1)
    _facts(found)
    sql(found.path, "UPDATE leases SET charged_added=? WHERE id=?", added, found.leases[0])
    with pytest.raises(
        LedgerRefused,
        match=rf"recollects run .*, whose lease {found.leases[0]} holds {re.escape(repr(added))} as its charged_added",
    ):
        _facts(found)


def test_the_replay_refuses_a_recollect_on_a_ledger_made_before_the_column_charged_added(tmp_path):
    """A ledger without `charged_added` gives the replay no count to check a recollect's charge against, so a recollect
    there is refused rather than read as every lease adding 0: here the forged event lowers a run done on 1 charged
    attempt to 0, which a ledger with the column refuses as below the run's own count."""
    found = done_run(tmp_path, charges=(1,))
    recollect_found(found, charged=1)
    _facts(found)
    sql(found.path, "ALTER TABLE leases DROP COLUMN charged_added")
    _forge_the_last_event_and_the_row(found, prior_charged=0, charged=0)
    with pytest.raises(LedgerRefused, match=r"recollects run .*, but the ledger predates the column charged_added"):
        _facts(found)


def test_the_replay_refuses_a_second_recovery_with_no_lease_issued_since_the_first(tmp_path):
    """`recover-run` refuses a pending run, so a recovery always follows an issue. A forged recovery right after a
    recollect, with a rule that names no lease, would otherwise lower the recollected run's count below its own."""
    found = done_run(tmp_path, charges=(1,))
    recollect_found(found, charged=1)
    _facts(found)
    last = events_of(found.path)[-1]
    detail = {"rule": "waiver", "prior_lease_id": None, "prior_state": "pending", "prior_charged": 1, "charged": 0}
    sql(
        found.path,
        "INSERT INTO events(at, kind, run_key, lease_id, federation, detail) VALUES (?, ?, ?, NULL, NULL, ?)",
        last["at"] + 1,
        last["kind"],
        found.run_key,
        json.dumps(detail, sort_keys=True),
    )
    sql(found.path, "UPDATE runs SET charged=0 WHERE run_key=?", found.run_key)
    with pytest.raises(LedgerRefused, match=r"recovers run .* again with no lease issued since its recovery at event"):
        _facts(found)
