"""`python -m expcore.campaign.elastic recover-run --recollect LISTFILE`: what it prints, its exit status, and that a
refusal or a dry run changes nothing."""

import pytest
from recover_support import WHY, done_run, events_of, list_naming, lost_run, write_list
from reopen_support import dump, sha256_of

from expcore.campaign.elastic.__main__ import main


def _args(found, *, charged="0", listing=None, recollect=True):
    args = [
        "recover-run",
        str(found.path),
        "--run",
        found.run_key,
        "--charged",
        charged,
        "--source",
        str(found.source),
        "--reason",
        WHY,
        "--actor",
        "op-1",
    ]
    return [*args, "--recollect", str(listing or list_naming(found))] if recollect else args


def test_the_command_recollects_prints_one_line_and_a_second_call_is_refused(tmp_path, capsys):
    found = done_run(tmp_path)
    final = sha256_of(found.source)
    assert main(_args(found)) == 0
    detail = events_of(found.path)[0]
    out = capsys.readouterr()
    assert out.out == (
        f"recovered run {found.run_key}: done with 0 charged -> pending with 0 charged, rule recollect, "
        f"lease {found.leases[-1]} set aside, event #{detail['seq']}\n"
    )
    assert out.err == ""
    before = dump(found.path)
    assert main(_args(found)) == 1
    assert "condition 1 (the run): run " in capsys.readouterr().err
    assert dump(found.path) == before
    assert sha256_of(found.source) == final


def test_a_dry_run_says_what_it_would_do_and_writes_nothing(tmp_path, capsys):
    found = done_run(tmp_path, charges=(1,))
    before = dump(found.path)
    assert main([*_args(found, charged="2"), "--dry-run"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        f"would recover run {found.run_key}: done with 1 charged -> pending with 2 charged, rule recollect, "
        f"lease {found.leases[-1]} set aside",
        "dry run: nothing written",
    ]
    assert dump(found.path) == before
    assert events_of(found.path) == []


def test_a_run_that_is_not_in_the_list_is_refused_with_exit_one(tmp_path, capsys):
    found = done_run(tmp_path)
    before = dump(found.path)
    listing = write_list(found.root, "task=task-1|model=m1|condition=api-none")
    assert main(_args(found, listing=listing)) == 1
    assert f"condition 6 (recollect list): run {found.run_key} is not in the list" in capsys.readouterr().err
    assert dump(found.path) == before


def test_a_list_that_is_not_there_is_refused_with_exit_one(tmp_path, capsys):
    found = done_run(tmp_path)
    assert main(_args(found, listing=found.root / "none.txt")) == 1
    assert "condition 6 (recollect list)" in capsys.readouterr().err


def test_a_done_run_is_refused_without_recollect_as_before(tmp_path, capsys):
    found = done_run(tmp_path)
    before = dump(found.path)
    assert main(_args(found, recollect=False)) == 1
    assert (
        f"condition 1 (the run): run {found.run_key} is done, not infra_exhausted or harness_error"
        in capsys.readouterr().err
    )
    assert dump(found.path) == before


def test_a_lost_run_is_refused_with_recollect_and_recovered_without_it(tmp_path, capsys):
    found = lost_run(tmp_path)
    before = dump(found.path)
    assert main(_args(found)) == 1
    assert f"condition 1 (the run): run {found.run_key} is infra_exhausted, not done" in capsys.readouterr().err
    assert dump(found.path) == before
    assert main(_args(found, recollect=False)) == 0
    assert "rule waiver" in capsys.readouterr().out


@pytest.mark.parametrize("charged", ["-1", "2", "7"])
def test_a_charged_count_outside_the_range_of_a_recollect_is_refused_by_the_ledger(tmp_path, capsys, charged):
    found = done_run(tmp_path)  # 0 charged, one counted lease: N is 0 or 1
    before = dump(found.path)
    assert main(_args(found, charged=charged)) == 1
    assert "condition 3 (charged count): " in capsys.readouterr().err
    assert dump(found.path) == before


@pytest.mark.parametrize("charged", ["0", "1"])
def test_a_charged_count_from_the_runs_own_to_one_more_is_recollected(tmp_path, capsys, charged):
    found = done_run(tmp_path)
    assert main(_args(found, charged=charged)) == 0
    assert f"-> pending with {charged} charged, rule recollect" in capsys.readouterr().out
