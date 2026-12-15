"""The whole pipeline on the example study, through the command line: run, kill and resume, check, analyze, report.

The stub model plays a script per run, so the campaign meets a finished answer, a malformed tool call, a turn cap and,
under the condition that declares it as its treatment, an infrastructure failure. Everything is local: no network, no
key, and the platform is a stub whose health, probe and leases always succeed.

The campaigns are built once per module (the module-scoped fixtures) and each test asserts one thing about them.
"""

import hashlib
import json
import re
import sqlite3
import subprocess
import sys
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import pytest
from study_crash import KILLED
from study_support import HEAD, ROOT, Campaign, clean_environment, cli, copy_campaign, finish, make_copy, table

from expcore.campaign.model_usage import CLASSES
from expcore.campaign.selection_ledger import spend_of
from expcore.campaign.snapshot import SNAPSHOT_FILE
from expcore.cli import main
from expcore.provenance.codestamp import write_stamp
from expcore.records.record import load_record, record_filename
from expcore.stats.analysis import CONCLUSIONS
from expcore.stats.pairing import MISSING_CAUSES
from expcore.study.config import load_study
from expcore.study.pipeline import OUTPUT_FILES, regenerate
from expcore.study.plugin import import_plugin_module
from expcore.study.selection_start import pricing_of

CRASH = ROOT / "tests" / "support" / "study_crash.py"
TREATMENT, SUBSET = "relay-down", "extended"
CONTRASTS = {"extended-vs-baseline": False, "relay-vs-baseline": False, "tools-effect-on-rounds": True}  # exploratory?

__all__ = ["clean_environment"]  # a fixture the tests below use, imported from the support module


@dataclass
class Killed(Campaign):
    """A campaign killed in the middle, resumed, then checked, analyzed and reported."""

    before: dict[int, int] = field(default_factory=dict)  # attempt id -> dispatch_seq, as the dead process left them


@dataclass
class Pair:
    """Two campaigns that were never killed, with the same seeds; the second was reported by `python -m expcore`."""

    first: Campaign
    second: Campaign
    analyze_before_check: tuple[int, str] = (0, "")


@pytest.fixture(scope="module")
def resumed(tmp_path_factory, clean_environment) -> Killed:
    """Kill the dispatcher before the marker of its fifth attempt, resume with the command, then finish the pipeline."""
    campaign = Killed(make_copy(tmp_path_factory.mktemp("killed"), "study"))
    died = subprocess.run(
        [sys.executable, str(CRASH), str(campaign.root), "before_marker", "5"],
        capture_output=True,
        text=True,
        env=clean_environment,
    )
    assert died.returncode == KILLED, died.stderr
    campaign.before = {r["id"]: r["dispatch_seq"] for r in campaign.sql("SELECT id, dispatch_seq FROM attempts")}
    campaign.codes["run"], _ = cli(clean_environment, "run", str(campaign.root))
    finish(clean_environment, campaign)
    return campaign


@pytest.fixture(scope="module")
def clean_pair(tmp_path_factory, clean_environment) -> Pair:
    """Run the example twice from the start, with the first one's analyze asked for before its check."""
    base = tmp_path_factory.mktemp("clean")
    first, second = Campaign(make_copy(base, "first")), Campaign(make_copy(base, "second"))
    first.codes["run"], _ = cli(clean_environment, "run", str(first.root))
    pair = Pair(first, second, cli(clean_environment, "analyze", str(first.root)))
    finish(clean_environment, first)
    second.codes["run"], _ = cli(clean_environment, "run", str(second.root))
    finish(clean_environment, second, process=("report",))
    return pair


def record_of(campaign: Campaign, entry: dict[str, Any]):
    """The record of an analysed attempt of the export."""
    where = campaign.runs / entry["digest"] / Path(entry["run_dir"]).name
    return load_record(where / record_filename(entry["run_key"], entry["attempt"]))


# --- the campaign ----------------------------------------------------------------------------------------------------


def test_every_planned_run_ends_and_every_command_succeeds(resumed):
    export = resumed.read("export.json")
    assert resumed.codes == {"run": 0, "check": 0, "analyze": 0, "report": 0}
    assert len(resumed.planned()) == len(load_study(resumed.root).manifest.rows) == 22
    assert {r["status"] for r in resumed.sql("SELECT status FROM runs")} == {"done"}
    assert (export["planned_runs"], export["unfinished_runs"], export["exhausted_runs"]) == (22, [], [])
    assert len(export["analysed_attempts"]) == 22


def test_c04_the_attempt_the_kill_cut_short_was_settled_and_run_again(resumed):
    """C04: through the command line: the cut attempt is kept as interrupted, never charged, and run again."""
    states = [(r["state"], r["charged"]) for r in resumed.sql("SELECT state, charged FROM attempts ORDER BY id")]
    assert states.count(("interrupted", 0)) == 1
    assert states.count(("done", 0)) == 22
    assert len(states) == 23


def test_c01_the_treatment_failure_is_scored_and_never_run_again(resumed):
    """C01: under the condition that declares the kind as its treatment, the failure is a final scored attempt."""
    keys = [key for key, condition, task, _ in resumed.planned() if (condition, task) == (TREATMENT, "lake")]
    assert len(keys) == 2  # the task the stub fails, under both models
    for key in keys:
        rows = resumed.sql("SELECT state, charged, treatment, infra_kind FROM attempts WHERE run_key=?", key)
        assert [tuple(r) for r in rows] == [("done", 0, 1, "knowledge")]  # one attempt, ever
    assert resumed.read("export.json")["infrastructure_by_condition"] == [
        {
            "condition": TREATMENT,
            "kind": "knowledge",
            "declared_treatment": True,
            "set_aside": 0,
            "treatment": 2,
            "excluded": 0,
        }
    ]
    for key in keys:
        result = resumed.read("scores.json")[key]["tiny"]["result"]
        assert result["verdict"] == "violated"  # no answer under the outage: measured, not unknown
        assert result["axes"] == {"agent": "no_answer", "platform": "failed"}
        # what it did before the failure, and the one fact the platform served, from the instrument's snapshot
        assert result["outcomes"] == {"accuracy": 0.0, "lookups": 1.0, "rounds": 1.0, "served": 1.0}


def test_the_scripts_end_as_a_finished_answer_a_malformed_call_a_turn_cap_and_an_infrastructure_failure(resumed):
    records = [record_of(resumed, entry) for entry in resumed.read("export.json")["analysed_attempts"]]
    assert {r.outcome["name"] for r in records} == {"finished", "turn_cap", "infrastructure"}
    assert any(r.totals["malformed_calls"] == 1 and r.outcome["name"] == "finished" for r in records)


def test_the_example_scorer_counts_only_the_lookups_that_reached_the_tool(resumed):
    """A turn-capped run ends with a `skipped` placeholder for each call of the reply past the cap, and a malformed call
    never runs: neither is a lookup, and neither fails the platform axis (#571)."""
    scores = resumed.read("scores.json")
    seen = set()
    for entry in resumed.read("export.json")["analysed_attempts"]:
        record = record_of(resumed, entry)
        statuses = [c["status"] for c in record.tool_calls if c["name"] == "lookup"]
        result = scores[entry["run_key"]]["tiny"]["result"]
        if record.outcome["name"] == "turn_cap":
            seen.add("turn_cap")
            assert statuses == ["ok"] * 4 + ["skipped"]  # max_tool_rounds = 4, then the reply past the cap
            assert (result["outcomes"]["lookups"], result["axes"]["platform"]) == (4.0, "served")
        elif "malformed" in statuses:
            seen.add("malformed")
            assert statuses == ["malformed", "ok"]
            assert (result["outcomes"]["lookups"], result["axes"]["platform"]) == (1.0, "served")
    assert seen == {"turn_cap", "malformed"}


def test_the_example_s_rule_for_a_call_that_reached_its_tool(resumed):
    plugin = import_plugin_module(load_study(resumed.root))

    def call(status, error_class=None):
        return {"status": status, "error_class": error_class}

    reached = [call("ok"), call("error", "ToolError"), call("error", "LookupFailed"), call("cut", "skipped")]
    reached.append(call("failed", "skipped"))
    never = [call("skipped", "skipped"), call("malformed", "MalformedArguments")]
    never += [call("error", "UnknownTool"), call("error", "InvalidArguments")]
    assert [plugin.reached_the_tool(c) for c in reached] == [True] * len(reached)
    assert [plugin.reached_the_tool(c) for c in never] == [False] * len(never)


def test_the_example_scorer_on_lookups_that_ran_failed_or_never_reached_the_tool(resumed):
    """The scorer itself, on varied calls of one finished record: a lookup that ran and failed counts and fails the
    platform axis; one the loop refused before dispatch counts neither way; a run whose only lookup never ran reads
    failed, as a run with no lookup does."""
    plugin = import_plugin_module(load_study(resumed.root))
    records = [record_of(resumed, entry) for entry in resumed.read("export.json")["analysed_attempts"]]
    clean = [r for r in records if r.outcome["name"] == "finished" and {c["status"] for c in r.tool_calls} == {"ok"}]
    record = clean[0]
    ok = next(c for c in record.tool_calls if c["name"] == "lookup")
    others = [c for c in record.tool_calls if c["name"] != "lookup"]

    def scored(*lookups):
        result = plugin.TinyScorer().score(replace(record, tool_calls=[*lookups, *others]))
        return result["outcomes"]["lookups"], result["axes"]["platform"]

    def like(status, error_class):
        return {**ok, "status": status, "error_class": error_class}

    assert scored(ok) == (1.0, "served")
    assert scored(ok, like("error", "ToolError")) == (2.0, "failed")
    assert scored(like("error", "UnknownTool"), ok) == (1.0, "served")
    assert scored(like("error", "InvalidArguments"), ok) == (1.0, "served")
    assert scored(like("malformed", "MalformedArguments")) == (0.0, "failed")


def test_the_subset_condition_only_ran_on_its_tasks(resumed):
    ran = {task for _, condition, task, _ in resumed.planned() if condition == SUBSET}
    assert ran == {"lake", "river", "hill"}
    everywhere = {task for _, condition, task, _ in resumed.planned() if condition == "baseline"}
    assert everywhere == {"lake", "river", "hill", "dune"}


def test_every_record_holds_the_instruments_snapshot_and_the_scorer_reads_its_count(resumed):
    """The example's instrument runs around every attempt, the treatment failure's included, and counts what the
    platform served: a malformed lookup was never executed, so it served nothing."""
    scores = resumed.read("scores.json")
    for entry in resumed.read("export.json")["analysed_attempts"]:
        record = record_of(resumed, entry)
        served = len([c for c in record.tool_calls if c["name"] == "lookup" and c["status"] == "ok"])
        assert record.instruments == {"facts": {"ok": True, "served": served}}
        assert scores[entry["run_key"]]["tiny"]["result"]["outcomes"]["served"] == float(served)


def test_c31_the_example_declares_no_instrument_hook_so_no_record_of_it_has_a_trace_of_one(resumed):
    """C31: a study that declares no hook behaves as it did. No record on disk, the attempts that were set aside and
    the one the kill cut short included, has the first-turn reading in its clock or a refusal in it, and every
    instrument of the example is the one that only starts and finishes."""
    from expcore.plugin import FIRST_TURN_LABEL

    plugin = import_plugin_module(load_study(resumed.root))
    assert not hasattr(plugin.FactsServed, "at_first_turn")
    assert not hasattr(plugin.FactsServed, "check")
    paths = [p for p in resumed.runs.rglob("*.json") if p.name not in ("attempt-marker.json", "replay-check.json")]
    assert len(paths) == 23
    for path in paths:
        data = json.loads(path.read_text(encoding="utf-8"))
        assert "instrument_refusal" not in data
        assert FIRST_TURN_LABEL not in [label for label, _ in data["clock"]]
        assert data["clock"][0][0] == "start"


def test_b15_each_record_holds_the_prompt_filled_from_its_tasks_own_attributes(resumed):
    """B15: adds that the user prompt a record keeps is the one the model was sent, filled per task: the example's
    executor reads the task's `region` from `study.tasks`, and the record holds the slot values and the template's
    hash beside the text."""
    study = load_study(resumed.root)
    template = (resumed.root / "prompt.txt").read_text(encoding="utf-8")
    for entry in resumed.read("export.json")["analysed_attempts"]:
        record = record_of(resumed, entry)
        user, task = record.prompt["user"], study.tasks[record.factors["task"]]
        region = task.attributes["region"]
        assert (user["slots"]["TASK"], user["slots"]["REGION"]) == (task.id, region)
        assert user["text"].startswith(f"You are answering a question about one place: {task.id}, in the {region}.")
        assert user["template_sha256"] == hashlib.sha256(template.encode("utf-8")).hexdigest()


def test_the_example_scorer_takes_a_failed_snapshot_as_unmeasured_never_as_zero(resumed):
    entry = resumed.read("export.json")["analysed_attempts"][0]
    record = record_of(resumed, entry).with_instrument("facts", {"ok": False, "error": "TimeoutError"})
    plugin = import_plugin_module(load_study(resumed.root))
    assert plugin.TinyScorer().score(record)["outcomes"]["served"] is None


# --- the replay check ------------------------------------------------------------------------------------------------


def test_the_replay_check_passes_over_every_record(resumed):
    check = json.loads((resumed.runs / "replay-check.json").read_text(encoding="utf-8"))
    on_disk = [p for p in resumed.runs.rglob("*.json") if p.name not in ("attempt-marker.json", "replay-check.json")]
    assert (check["failures"], check["n_ok"], check["n_records"]) == ([], 23, 23)  # 22 attempts and the cut one
    assert len(on_disk) == 23


def test_a_tampered_record_makes_analyze_and_report_refuse(resumed, clean_environment):
    path = next(resumed.runs.rglob("*.1.json"))
    original = path.read_bytes()
    data = json.loads(original)
    data["totals"]["rounds"] += 1
    path.write_text(json.dumps(data), encoding="utf-8")
    try:
        for command in ("analyze", "report"):
            code, errors = cli(clean_environment, command, str(resumed.root))
            assert code == 1
            assert "inputs changed since the replay check" in errors
            assert f"python -m expcore check {resumed.runs}" in errors  # the command that makes the check again
    finally:
        path.write_bytes(original)
    assert cli(clean_environment, "analyze", str(resumed.root))[0] == 0  # the refusal was the tampering's


def test_analyze_refuses_a_batch_that_was_never_checked(clean_pair):
    code, errors = clean_pair.analyze_before_check
    assert code == 1
    assert "never shown to replay" in errors


# --- dispatch order survives the kill ------------------------------------------------------------------------------


def test_each_analysed_attempt_says_where_it_stood_and_how_it_got_its_lease(resumed):
    entries = resumed.read("export.json")["analysed_attempts"]
    assert all(e["lease_outcome"] == "granted" and e["lease_wait_s"] >= 0 for e in entries)  # the stub platform leases
    assert all(e["started_at"].endswith("Z") for e in entries)
    places = [r["dispatch_seq"] for r in resumed.sql("SELECT dispatch_seq FROM attempts ORDER BY id")]
    assert places == sorted(places) == list(range(1, 24))  # monotone in the order the attempts began, none skipped


def test_c04_the_attempts_the_kill_left_keep_their_places_and_the_resumed_ones_come_after(resumed):
    """C04: the dead process's attempts are unchanged by the resume, and what the next process dispatches is later."""
    now = {r["id"]: r["dispatch_seq"] for r in resumed.sql("SELECT id, dispatch_seq FROM attempts")}
    assert len(resumed.before) == 5  # four settled attempts and the one the kill cut short
    assert {i: now[i] for i in resumed.before} == resumed.before
    assert min(now[i] for i in now if i not in resumed.before) > max(resumed.before.values())


def test_the_analyze_summary_gives_every_conclusion_with_its_holm_p_or_the_word_exploratory(resumed, capsys):
    assert main(["analyze", str(resumed.root)]) == 0
    lines = {line.split(":")[0]: line for line in capsys.readouterr().out.splitlines() if "estimate" in line}
    assert set(lines) == set(CONTRASTS)
    for name, exploratory in CONTRASTS.items():
        basis = ", Holm p exploratory, " if exploratory else ", Holm p "
        assert basis in lines[name]
        assert lines[name].endswith("(exploratory)") == exploratory
        assert lines[name].removesuffix(" (exploratory)").split(", ")[-1] in CONCLUSIONS


def test_analysis_json_carries_the_kernels_exploratory_flag_and_holm_decides_only_the_family(resumed):
    """The machine-readable table labels the contrast outside the family exploratory with the flag the report uses."""
    analysis = resumed.read("analysis.json")
    flags = {c["name"]: (c["exploratory"], c["in_family"]) for c in analysis["contrasts"]}
    assert flags == {name: (flag, not flag) for name, flag in CONTRASTS.items()}
    assert {d["name"] for d in analysis["holm"]} == {name for name, flag in CONTRASTS.items() if not flag}


# --- the report ----------------------------------------------------------------------------------------------------


def test_the_report_shows_each_contrast_with_an_allowed_conclusion_beside_its_significance(resumed):
    family = table(resumed.report, "## Preregistered contrasts")
    exploratory = table(resumed.report, "## Exploratory contrasts")
    assert set(family) == {n for n, flag in CONTRASTS.items() if not flag}
    assert set(exploratory) == {n for n, flag in CONTRASTS.items() if flag}
    for cells in family.values():
        assert cells[9] in CONCLUSIONS  # the conclusion column, beside the raw and the Holm p-values at 7 and 8
        assert cells[8] != "exploratory"
    for cells in exploratory.values():
        assert cells[9].split(" (")[0] in CONCLUSIONS
        assert cells[8] == "exploratory"
        assert cells[9].endswith("(exploratory)")
    analysis = json.loads((resumed.root / "out" / "analysis.json").read_text(encoding="utf-8"))
    for contrast in analysis["contrasts"]:  # the margin and the 1 - 2 alpha interval behind the word, as analysis.json
        cells = (exploratory if contrast["exploratory"] else family)[contrast["name"]]
        margin, interval = contrast["equivalence_margin"], contrast["equivalence_interval"]
        assert cells[5] == ("-" if margin is None else f"{margin:.4g}")
        if interval is None:
            assert cells[6] == "-"
        else:
            assert cells[6].startswith("[")
    assert resumed.report.count("| 95% interval | Margin | 90% equivalence interval | p | Holm p | Conclusion |") == 2


def test_the_report_names_the_preregistration_the_code_and_the_core(resumed):
    prereg = resumed.read("analysis.json")["preregistration"]["preregistration_sha256"]
    assert f"`{prereg}`" in resumed.report
    assert f"commit `{HEAD}`" in resumed.report
    assert "Core version:" in resumed.report
    assert "+override" not in resumed.report


def test_the_report_counts_the_treatment_failure_and_gives_each_condition_a_median_dispatch_position(resumed):
    kinds = table(resumed.report, "### Infrastructure failures")
    assert kinds[TREATMENT] == [TREATMENT, "knowledge", "yes", "0", "2", "0"]  # set aside, scored, left out
    conditions = table(resumed.report, "## Conditions")
    assert set(conditions) == {"baseline", SUBSET, TREATMENT}
    assert {name: cells[2] for name, cells in conditions.items()} == {"baseline": "8", SUBSET: "6", TREATMENT: "8"}
    assert {cells[5] for cells in conditions.values()} == {"0"}  # nothing is left out of a complete analysis
    assert all(cells[7] != "n/a" for cells in conditions.values())


def test_c23_analysis_json_and_the_report_account_for_every_planned_run_and_every_pair(resumed):
    """C23: per condition, the planned runs and how each ended; per contrast, the pairs used and the pairs missing by
    cause, zeros included; every condition in the infrastructure table. The JSON and the report say the same."""
    analysis = resumed.read("analysis.json")
    ended = {
        c["condition"]: (c["planned"], c["analysed"], c["exhausted"], c["unfinished"], c["left_out"], c["set_aside"])
        for c in analysis["conditions"]
    }
    assert ended == {"baseline": (8, 8, 0, 0, 0, 0), SUBSET: (6, 6, 0, 0, 0, 0), TREATMENT: (8, 8, 0, 0, 0, 0)}
    zero = dict.fromkeys(MISSING_CAUSES, 0)
    pairs = {c["name"]: (c["n_pairs"], c["pairs_missing"]) for c in analysis["contrasts"]}
    assert pairs == {
        "extended-vs-baseline": (6, {**zero, "unpaired_or_left_out": 2}),  # the subset arm did not run dune
        "relay-vs-baseline": (8, zero),  # the treatment attempts are scored, so their pairs are used
        "tools-effect-on-rounds": (6, {**zero, "unpaired_or_left_out": 10}),  # no condition is relay with extended
    }
    shown = {
        **table(resumed.report, "### Pairs of the family's contrasts"),
        **table(resumed.report, "### Pairs of the exploratory contrasts"),
    }
    for name, (used, missing) in pairs.items():
        assert shown[name][1:] == [str(used), *(str(missing[cause]) for cause in MISSING_CAUSES)]
    kinds = table(resumed.report, "### Infrastructure failures")
    assert kinds["baseline"] == ["baseline", "none", "no", "0", "0", "0"]
    assert kinds[SUBSET] == [SUBSET, "none", "no", "0", "0", "0"]


def test_s10_the_example_scores_its_treatment_attempts_and_declares_so_for_its_confirmatory_contrast(resumed):
    """S10: the manipulated condition's treatment attempts stay in its own contrast, and the report says how."""
    relay = next(c for c in resumed.read("analysis.json")["contrasts"] if c["name"] == "relay-vs-baseline")
    assert (relay["in_family"], relay["treatment_outcomes"], relay["n_pairs_missing"]) == (True, "scored", 0)
    assert table(resumed.report, "## Preregistered contrasts")["relay-vs-baseline"][12] == "scored"


SCORED_TREATMENT = 'if outcome["name"] == "infrastructure" and not outcome["treatment"]:'
NONE_FOR_TREATMENT = 'if outcome["name"] == "infrastructure":'  # the pattern that leaves a treatment attempt None
DECLARED = 'treatment_outcomes = "scored"\n'


def edit_once(path: Path, old: str, new: str) -> None:
    """Replace one exact piece of a file, which must occur exactly once."""
    text = path.read_text(encoding="utf-8")
    assert text.count(old) == 1, f"{path.name}: {old!r} occurs {text.count(old)} times"
    path.write_text(text.replace(old, new), encoding="utf-8")


def test_s10_a_scorer_that_leaves_treatment_attempts_none_is_refused_until_the_contrast_declares_how_they_enter(
    resumed, tmp_path, clean_environment
):
    """S10: through the command line: with the treatment attempts scored None and nothing declared, `analyze` refuses,
    naming the confirmatory contrast, the count and the fix; declared scored, it still refuses, since the claim is
    false; declared excluded, it goes on, and analysis.json and the report name the contrast that excludes them and
    how many pairs that left out."""
    copy = copy_campaign(resumed, tmp_path, "none-for-treatment")
    edit_once(copy.root / "plugin.py", SCORED_TREATMENT, NONE_FOR_TREATMENT)
    prereg = copy.root / "preregistration.toml"
    edit_once(prereg, DECLARED, "")
    write_stamp(copy.root, HEAD, load_study(copy.root).scope)  # the scorer and the preregistration are code
    assert cli(clean_environment, "check", str(copy.runs))[0] == 0
    code, errors = cli(clean_environment, "analyze", str(copy.root))
    assert code == 1
    assert "confirmatory contrast 'relay-vs-baseline' drops 2 pair(s)" in errors
    assert 'treatment_outcomes = "scored"' in errors
    assert 'treatment_outcomes = "excluded"' in errors
    edit_once(prereg, "\n\n# Not in the family", '\ntreatment_outcomes = "scored"\n\n# Not in the family')
    write_stamp(copy.root, HEAD, load_study(copy.root).scope)
    assert cli(clean_environment, "check", str(copy.runs))[0] == 0
    code, errors = cli(clean_environment, "analyze", str(copy.root))
    assert code == 1  # declaring them scored does not excuse a scorer that leaves them None
    assert 'declares treatment_outcomes = "scored", but 2 pair(s)' in errors
    edit_once(
        prereg,
        '\ntreatment_outcomes = "scored"\n\n# Not in the family',
        '\ntreatment_outcomes = "excluded"\n\n# Not in the family',
    )
    write_stamp(copy.root, HEAD, load_study(copy.root).scope)
    steps = {"check": str(copy.runs), "analyze": str(copy.root), "report": str(copy.root)}
    assert {name: cli(clean_environment, name, target)[0] for name, target in steps.items()} == dict.fromkeys(steps, 0)
    relay = next(c for c in copy.read("analysis.json")["contrasts"] if c["name"] == "relay-vs-baseline")
    assert (relay["treatment_outcomes"], relay["n_pairs"], relay["pairs_missing"]["treatment_excluded"]) == (
        "excluded",
        6,
        2,
    )
    report = (copy.root / "out" / "report.md").read_text(encoding="utf-8")
    assert table(report, "## Preregistered contrasts")["relay-vs-baseline"][12] == "excluded (2 pair(s) left out)"


FAMILY = 'holm_family = ["extended-vs-baseline", "relay-vs-baseline"]'


def test_s12_an_exploratory_only_preregistration_runs_through_analyze_and_report_with_no_confirmatory_claim(
    resumed, tmp_path, clean_environment, capsys
):
    """S12: through the command line: with the family replaced by exploratory_only = true, check, analyze and report
    succeed; analysis.json says so and holds no Holm decision; every contrast is exploratory in it, in the report's
    one exploratory table and on the terminal; the report's summary says no confirmatory claim is made; and an empty
    family alone is refused, naming exploratory_only."""
    copy = copy_campaign(resumed, tmp_path, "exploratory-only")
    prereg = copy.root / "preregistration.toml"
    edit_once(prereg, FAMILY, "holm_family = []")
    code, errors = cli(clean_environment, "analyze", str(copy.root))  # refused at load, before the code is looked at
    assert code == 1
    assert "key 'holm_family' is empty" in errors
    assert "exploratory_only = true" in errors
    edit_once(prereg, "holm_family = []", "exploratory_only = true")
    write_stamp(copy.root, HEAD, load_study(copy.root).scope)
    steps = {"check": str(copy.runs), "analyze": str(copy.root), "report": str(copy.root)}
    assert {name: cli(clean_environment, name, target)[0] for name, target in steps.items()} == dict.fromkeys(steps, 0)
    analysis = copy.read("analysis.json")
    assert (analysis["exploratory_only"], analysis["holm"]) == (True, [])
    assert {c["name"]: (c["exploratory"], c["in_family"]) for c in analysis["contrasts"]} == dict.fromkeys(
        CONTRASTS, (True, False)
    )
    report = (copy.root / "out" / "report.md").read_text(encoding="utf-8")
    assert "makes no confirmatory claim" in report.split("## Exploratory contrasts")[0]
    assert "## Preregistered contrasts" not in report
    assert set(table(report, "## Exploratory contrasts")) - {"Contrast"} == set(CONTRASTS)
    capsys.readouterr()
    assert main(["analyze", str(copy.root)]) == 0
    printed = capsys.readouterr().out.splitlines()
    summary = [line for line in printed if "estimate" in line]
    assert any("No confirmatory claim" in line for line in printed[: printed.index(summary[0])])
    assert len(summary) == len(CONTRASTS)
    assert all(line.endswith("(exploratory)") for line in summary)


NAMED_FAMILIES = '[holm_families]\nextended = ["extended-vs-baseline"]\nrelay = ["relay-vs-baseline"]'


def test_s17_named_holm_families_run_through_analyze_and_report_each_adjusted_on_its_own(
    resumed, tmp_path, clean_environment, capsys
):
    """S17: through the command line: the two confirmatory contrasts declared as two families of one, check, analyze
    and report succeed; analysis.json gives each family its one step at alpha / 1, where the flat family of two
    adjusted them together, and the report and the terminal show each family apart, the exploratory contrast outside
    every family."""
    copy = copy_campaign(resumed, tmp_path, "named-families")
    edit_once(copy.root / "preregistration.toml", FAMILY, NAMED_FAMILIES)
    write_stamp(copy.root, HEAD, load_study(copy.root).scope)
    steps = {"check": str(copy.runs), "analyze": str(copy.root), "report": str(copy.root)}
    assert {name: cli(clean_environment, name, target)[0] for name, target in steps.items()} == dict.fromkeys(steps, 0)
    analysis = copy.read("analysis.json")
    assert [(f["name"], f["members"]) for f in analysis["holm_families"]] == [
        ("extended", ["extended-vs-baseline"]),
        ("relay", ["relay-vs-baseline"]),
    ]
    for family in analysis["holm_families"]:
        [step] = family["steps"]
        assert (step["step"], step["level"], step["p_holm"]) == (1, 0.05, step["p_value"])  # m = 1: unadjusted
    flat = {d["name"]: d for d in resumed.read("analysis.json")["holm"]}
    assert {d["level"] for d in flat.values()} == {0.05 / 2, 0.05}  # one flat family of two
    assert {d["name"]: d["level"] for d in analysis["holm"]} == dict.fromkeys(flat, 0.05)
    report = (copy.root / "out" / "report.md").read_text(encoding="utf-8")
    assert "### Holm family extended (1 contrast)" in report
    assert "Holm steps of relay:" in report
    assert set(table(report, "## Exploratory contrasts (outside every Holm family)")) == {"tools-effect-on-rounds"}
    capsys.readouterr()
    assert main(["analyze", str(copy.root)]) == 0
    summary = {line.split(":")[0]: line for line in capsys.readouterr().out.splitlines() if "estimate" in line}
    assert "(family relay)" in summary["relay-vs-baseline"]


def test_c25_a_budgeted_study_without_context_windows_still_analyses_reports_and_regenerates_but_does_not_run(
    resumed, tmp_path, clean_environment
):
    """C25: the context window bounds what a run is reserved, so only starting or resuming a run needs it: a finished
    study whose models declare none (one made before the rule) is checked, analysed, reported and regenerated as a
    replication package's check does, and `run` refuses it, naming models.toml and the models."""
    copy = copy_campaign(resumed, tmp_path, "no-windows")
    models = copy.root / "models.toml"
    models.write_text(models.read_text(encoding="utf-8").replace("context_tokens = 8192\n", ""), encoding="utf-8")
    assert "context_tokens" not in models.read_text(encoding="utf-8")
    write_stamp(copy.root, HEAD, load_study(copy.root).scope)
    steps = {"check": str(copy.runs), "analyze": str(copy.root), "report": str(copy.root)}
    assert {name: cli(clean_environment, name, target)[0] for name, target in steps.items()} == dict.fromkeys(steps, 0)
    assert regenerate(copy.root, stamped=True) == []
    code, errors = cli(clean_environment, "run", str(copy.root))
    assert code != 0
    assert "models.toml" in errors
    assert "no context window for model(s) 'alpha-stub', 'beta-stub'" in errors


def test_c23_an_exhausted_run_is_counted_under_its_condition_and_as_the_cause_of_the_pairs_it_costs(
    tmp_path, clean_environment
):
    """C23: through the command line: a run that fails on infrastructure at every attempt is seen under its own
    condition, and each contrast that needed it counts the pair as missing because of the exhausted run."""
    campaign = Campaign(make_copy(tmp_path, "study"))
    edit_once(
        campaign.root / "plugin.py", "SPECIAL = {\n", 'SPECIAL = {\n    ("baseline", "dune"): "infrastructure",\n'
    )
    write_stamp(campaign.root, HEAD, load_study(campaign.root).scope)
    campaign.codes["run"], _ = cli(clean_environment, "run", str(campaign.root))
    finish(clean_environment, campaign)
    assert campaign.codes == {"run": 0, "check": 0, "analyze": 0, "report": 0}
    analysis = campaign.read("analysis.json")
    baseline = next(c for c in analysis["conditions"] if c["condition"] == "baseline")
    assert baseline == {
        "condition": "baseline",
        "planned": 8,
        "analysed": 6,
        "exhausted": 2,  # the task under both models
        "unfinished": 0,
        "left_out": 0,
        "set_aside": 6,  # three charged attempts each
    }
    zero = dict.fromkeys(MISSING_CAUSES, 0)
    assert {c["name"]: (c["n_pairs"], c["pairs_missing"]) for c in analysis["contrasts"]} == {
        "extended-vs-baseline": (6, {**zero, "exhausted": 2}),
        "relay-vs-baseline": (6, {**zero, "exhausted": 2}),
        "tools-effect-on-rounds": (6, {**zero, "exhausted": 2, "unpaired_or_left_out": 8}),
    }
    assert table(campaign.report, "## Conditions")["baseline"][1:7] == ["8", "6", "2", "0", "0", "6"]
    assert table(campaign.report, "### Pairs of the family's contrasts")["relay-vs-baseline"][1:] == [
        "6",
        *(str({**zero, "exhausted": 2}[cause]) for cause in MISSING_CAUSES),
    ]


EVERY_EXTENDED_RUN_FAILS = "".join(
    f'    ("extended", "{task}"): "infrastructure",\n' for task in ("lake", "river", "hill")
)


def test_s11_a_contrast_whose_partners_are_all_exhausted_is_untestable_in_the_json_the_report_and_the_summary(
    tmp_path, clean_environment, capsys
):
    """S11: through the command line: when every run of one arm exhausts its attempts, the confirmatory contrast and
    the exploratory one that need it conclude untestable, never not_detected, with no p-value and no minimum
    detectable effect; the other member's Holm adjustment counts it as p = 1."""
    campaign = Campaign(make_copy(tmp_path, "study"))
    edit_once(campaign.root / "plugin.py", "SPECIAL = {\n", "SPECIAL = {\n" + EVERY_EXTENDED_RUN_FAILS)
    write_stamp(campaign.root, HEAD, load_study(campaign.root).scope)
    campaign.codes["run"], _ = cli(clean_environment, "run", str(campaign.root))
    finish(clean_environment, campaign)
    assert campaign.codes == {"run": 0, "check": 0, "analyze": 0, "report": 0}
    analysis = campaign.read("analysis.json")
    contrasts = {c["name"]: c for c in analysis["contrasts"]}
    for name in ("extended-vs-baseline", "tools-effect-on-rounds"):
        empty = contrasts[name]
        assert (empty["conclusion"], empty["n_pairs"], empty["significant"]) == ("untestable", 0, False)
        assert (empty["p_value"], empty["minimum_detectable_effect"]) == (None, None)  # NaN is written as null
        assert empty["pairs_missing"]["exhausted"] == 6
    decisions = {d["name"]: d for d in analysis["holm"]}
    assert (decisions["extended-vs-baseline"]["p_holm"], decisions["extended-vs-baseline"]["reject"]) == (None, False)
    relay = contrasts["relay-vs-baseline"]["p_value"]
    assert decisions["relay-vs-baseline"]["p_holm"] == pytest.approx(min(1.0, 2 * relay))  # m = 2, the other is p = 1
    row = table(campaign.report, "## Preregistered contrasts")["extended-vs-baseline"]
    assert (row[9], row[11]) == ("untestable", "0 (missing: exhausted run 6, unpaired or left out 2)")
    exploratory = table(campaign.report, "## Exploratory contrasts")["tools-effect-on-rounds"]
    assert exploratory[9] == "untestable (exploratory)"
    capsys.readouterr()
    assert main(["analyze", str(campaign.root)]) == 0
    summary = {line.split(":")[0]: line for line in capsys.readouterr().out.splitlines() if "estimate" in line}
    assert summary["extended-vs-baseline"].endswith(", Holm p n/a, untestable")
    assert summary["tools-effect-on-rounds"].endswith(", untestable (exploratory)")


def test_the_contrast_that_left_a_task_out_names_it(resumed):
    row = table(resumed.report, "## Preregistered contrasts")["extended-vs-baseline"]
    assert "dune" in row  # the subset condition did not run it


def test_the_report_is_identical_across_two_runs_with_the_same_seeds_and_across_processes(clean_pair):
    assert clean_pair.first.codes == clean_pair.second.codes == {"run": 0, "check": 0, "analyze": 0, "report": 0}
    assert clean_pair.first.report == clean_pair.second.report
    assert "tiny-study" in clean_pair.first.report


def test_c29_the_report_of_an_unsharded_campaign_is_the_bytes_it_was_before_shards_existed(clean_pair):
    """C29: a campaign run without `--shard` has no shard section and its report is the one the core made before shards:
    `tests/data/tiny_study_report.md` was made by the code of that time. Only the two lines that name the code and the
    core version are masked, so a release or a change of the example's code does not break the pin; any other change
    of the unsharded report's text is a deliberate one, and regenerates the file."""
    golden = (ROOT / "tests" / "data" / "tiny_study_report.md").read_text(encoding="utf-8")
    report = re.sub(r"^- (Code|Core version): .*$", r"- \1: (not pinned)", clean_pair.first.report, flags=re.M)
    assert report == golden
    assert "Shards" not in clean_pair.first.report


def test_s17_the_analysis_json_of_one_holm_family_is_the_bytes_it_was_before_named_families(clean_pair):
    """S17: a preregistration with one flat `holm_family` gets the analysis.json the core wrote before several named
    families existed: `tests/data/tiny_study_analysis.json` was made by the code of that time. Only the core version
    and the example's tree hash are masked, as the report's pin masks them; every other byte is pinned, so a key
    the families added to a single family's output (a null family name, a steps table) fails here."""
    golden = (ROOT / "tests" / "data" / "tiny_study_analysis.json").read_text(encoding="utf-8")
    written = (clean_pair.first.root / "out" / "analysis.json").read_text(encoding="utf-8")
    masked = re.sub(r'^( *"(?:core_version|tree_sha256)": )"[^"]*"', r'\1"(not pinned)"', written, flags=re.M)
    assert masked == golden
    assert "holm_families" not in written


def test_every_output_regenerates_from_the_records_byte_for_byte_and_regenerating_writes_nothing(clean_pair, tmp_path):
    """What a replication package's check runs: the four outputs derived anew equal the files, and none is touched."""
    copy = copy_campaign(clean_pair.second, tmp_path, "copy").root
    out = copy / "out"
    before = {name: (out / name).stat().st_mtime_ns for name in OUTPUT_FILES}
    assert regenerate(copy) == []
    assert {name: (out / name).stat().st_mtime_ns for name in OUTPUT_FILES} == before
    (out / "scores.json").write_text("{}\n", encoding="utf-8")
    assert regenerate(copy) == ["scores.json: differs from what the records give"]


@pytest.mark.parametrize("platform_loaded", [False, True], ids=["core-only", "platform-loaded"])
def test_k07_the_outputs_regenerate_alike_whether_or_not_the_platform_is_loaded(clean_pair, tmp_path, platform_loaded):
    """K07: the outputs depend on the study, never on which modules a process imported: in a fresh process, with the
    platform layer's kinds registered or not, every output regenerates byte for byte."""
    copy = copy_campaign(clean_pair.second, tmp_path, "copy").root
    preload = (
        "import expcore_onedata.sandbox.kinds\n"
        "from expcore.errors import infra_kinds\n"
        "assert 'data_gate_integrity' in infra_kinds(), 'the platform registered no kind'\n"
        if platform_loaded
        else ""
    )
    code = preload + (
        "import sys\nfrom expcore.study.pipeline import regenerate\n"
        f"problems = regenerate({str(copy)!r})\nprint(problems)\nsys.exit(1 if problems else 0)\n"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stdout + done.stderr


# --- what each model spent (C39) -------------------------------------------------------------------------------------


def snapshot_query(campaign: Campaign):
    """A query over the snapshot of the store the check took, as the analysis reads it."""
    connection = sqlite3.connect(campaign.runs / SNAPSHOT_FILE)
    connection.row_factory = sqlite3.Row
    return connection, lambda sql, args=(): connection.execute(sql, args).fetchall()


def test_c39_analysis_json_says_what_each_model_spent_and_each_total_is_the_budget_gates_own_figure(resumed):
    """C39: `analysis.json` gains `model_usage`: every model of the plan, its attempts and tokens by what became of
    them and its dollars on each basis, whose total is `spend_of`, the figure the gate counts."""
    usage = resumed.read("analysis.json")["model_usage"]
    assert usage["format"] == "model-usage-1"
    assert usage["dollars"] == {"known": True, "reason": None}
    assert [m["model"] for m in usage["models"]] == ["alpha-stub", "beta-stub"]
    connection, query = snapshot_query(resumed)
    try:
        gate = spend_of(query, pricing_of(load_study(resumed.root)))
        for entry in usage["models"]:
            assert entry["usd"]["total"] == pytest.approx(gate.per_model[entry["model"]])
            assert [c["class"] for c in entry["classes"]] == [
                c for c in CLASSES if c in {k["class"] for k in entry["classes"]}
            ]
            [done] = [c for c in entry["classes"] if c["class"] == "analysed"]
            (counted,) = connection.execute(
                "SELECT COUNT(*), SUM(a.input_tokens), SUM(a.output_tokens) FROM attempts a JOIN runs r USING(run_key) "
                "WHERE a.state='done' AND r.f_model=?",
                (entry["model"],),
            ).fetchall()
            assert (done["attempts"], done["input_tokens"], done["output_tokens"]) == tuple(counted)
    finally:
        connection.close()
    assert sum(m["usd"]["total"] for m in usage["models"]) == pytest.approx(gate.total)


def test_c39_the_report_has_the_section_and_a_provenance_line_for_each_model(resumed):
    """C39: the report names each model's spend by basis, and its provenance line says which part is measured."""
    report = resumed.report
    assert "## Model usage and spend" in report
    spend = table(report, "### Spend by model")
    assert set(spend) == {"alpha-stub", "beta-stub"}
    assert all(cell != "n/a" for row in spend.values() for cell in row)
    [line] = [line for line in report.splitlines() if line.startswith("- Spend: ")]
    assert " measured, " in line
    assert " at a bound, " in line
    assert report.index("## Conditions") < report.index("## Model usage and spend")


def test_c39_the_served_ids_and_retries_are_the_records_and_the_stub_reports_no_served_id(resumed):
    """C39: what the records say of each model: how many, their turns, and the served id and fingerprint those turns
    carried (a stub names none: `not reported`, never the id asked for), with the retries of their requests."""
    for entry in resumed.read("analysis.json")["model_usage"]["models"]:
        assert entry["records"] > 0
        assert sum(seen["turns"] for seen in entry["served"]) == entry["turns"] > 0
        assert {(s["served_model"], s["system_fingerprint"]) for s in entry["served"]} == {(None, None)}
        assert entry["retries"]["events"] == sum(k["events"] for k in entry["retries"]["by_kind"]) == 0
    served = table(resumed.report, "### Served model ids and fingerprints")
    assert served["alpha-stub"][1:3] == ["not reported", "not reported"]


def test_c39_a_study_whose_models_changed_since_the_run_is_reported_with_tokens_and_unknown_dollars(
    resumed, tmp_path, clean_environment
):
    """C39: prices that are not the ones the campaign ran under are never applied: the analysis still runs, the
    dollars are n/a with the reason, and the tokens are the store's. `regenerate` agrees with what was written."""
    copy = copy_campaign(resumed, tmp_path, "other-prices")
    models = copy.root / "models.toml"
    models.write_text(models.read_text(encoding="utf-8").replace("input_per_mtok = 1.0", "input_per_mtok = 9.0"))
    write_stamp(copy.root, HEAD, load_study(copy.root).scope)
    steps = {"check": str(copy.runs), "analyze": str(copy.root), "report": str(copy.root)}
    assert {name: cli(clean_environment, name, target)[0] for name, target in steps.items()} == dict.fromkeys(steps, 0)
    usage = copy.read("analysis.json")["model_usage"]
    assert usage["dollars"]["known"] is False
    assert "models.toml entries are not the ones the campaign ran under" in usage["dollars"]["reason"]
    assert all(m["usd"] is None and m["records"] > 0 for m in usage["models"])
    assert "n/a" in table(copy.root.joinpath("out", "report.md").read_text(), "### Spend by model")["alpha-stub"]
    assert regenerate(copy.root, stamped=True) == []
