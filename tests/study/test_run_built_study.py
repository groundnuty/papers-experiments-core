"""`run_built_study` (C37): a study built in code, a smoke cut or a selection, runs the way one read from disk does.

`run_study` loads a study directory and runs it; a study that builds its own `StudyConfig` has no directory to name,
and calling the pipeline's private campaign function directly skipped the study's kinds scope, so an `InfraError` of a
kind the study declares was refused in the executor's thread. `run_built_study` is the one public path: `run_study`
loads and calls it.
"""

import dataclasses
import json
import re
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from selection_support import DIRECT, RELAY, make_selection_study, run_selection, select_args
from shard_support import IDENTITY, declaring, meta_of
from study_support import HEAD, Campaign, clean_environment, cli, finish, make_copy

from expcore import errors
from expcore.campaign.manifest import selection_manifest
from expcore.campaign.resume import read_fingerprint
from expcore.campaign.selection import Selection, SelectionSpec
from expcore.campaign.shard import META_SHARES
from expcore.campaign.shard_run import ShardMismatch
from expcore.config.loading import ConfigError
from expcore.provenance.codestamp import write_stamp
from expcore.records.record import load_record
from expcore.stats.onearm import DescriptiveSpec
from expcore.study.config import STUDY_FILE, check_study, load_study
from expcore.study.pipeline import run_built_study, run_study

__all__ = ["clean_environment"]  # a fixture the tests below use, imported from the support module

EXAMPLE = Path(__file__).resolve().parents[2] / "examples" / "tiny_study"
TREATMENT = 'infrastructure_is_treatment = ["knowledge"]'
CODE_END = '"plugin.py", "prompt.txt"]\n'  # the end of [study]
CONDITION = "        condition = study.schema.condition_named(factors, request.run_key)\n"
RAISE_IN_A_THREAD = """\
        if condition == "relay-down":  # the kind is constructed, and so looked up, in a thread the executor starts
            await asyncio.to_thread(raise_relay_flap)
"""
THE_FLAP = """

def raise_relay_flap() -> None:
    raise InfraError("relay_flap", "the relay restarted under the run")
"""


@pytest.fixture
def registry(monkeypatch):
    """Start with only the core's infrastructure kinds and leave no platform or study kind behind."""
    monkeypatch.setattr(errors, "_platform_kinds", {})
    monkeypatch.setattr(errors, "_platform_untreatable", {})
    monkeypatch.setattr(errors, "_platform_uncharged", {})
    monkeypatch.setattr(errors, "_platform_targeted", {})
    monkeypatch.setattr(errors, "_study_kinds", {})


def edit(study: Path, name: str, old: str, new: str) -> None:
    path = study / name
    text = path.read_text(encoding="utf-8")
    assert old in text, old
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def flapping_copy(base: Path) -> Path:
    """A stamped copy of the example whose relay-down runs fail in a worker thread, with a kind of the study's own."""
    copy = base / "flapping"
    shutil.copytree(EXAMPLE, copy, ignore=shutil.ignore_patterns("out", "__pycache__"))
    edit(copy, "study.toml", TREATMENT, 'infrastructure_is_treatment = ["relay_flap"]')
    kinds = '\n[study.kinds]\nrelay_flap = { description = "the relay restarted", treatable = true }\n'
    edit(copy, "study.toml", CODE_END, CODE_END + kinds)
    edit(copy, "plugin.py", CONDITION, CONDITION + RAISE_IN_A_THREAD)
    plugin = copy / "plugin.py"
    plugin.write_text(plugin.read_text(encoding="utf-8") + THE_FLAP, encoding="utf-8")
    write_stamp(copy, HEAD, load_study(copy).scope)
    return copy


def attempts(study: Path) -> list[tuple[str, str]]:
    """The (state, infra kind) of every attempt the study's store holds."""
    connection = sqlite3.connect(study / "out" / "state.sqlite")
    try:
        return connection.execute("SELECT state, infra_kind FROM attempts").fetchall()
    finally:
        connection.close()


def test_c37_an_executor_thread_sees_the_kinds_of_a_study_built_in_code(tmp_path, registry):
    """C37: a cut of the study (one model) run through `run_built_study` holds the study's kinds for the whole run, so
    an `InfraError` of the study's own kind, constructed in a thread the executor starts, is recorded as the attempt's
    infrastructure kind and never refused as an unknown one (a harness defect that stops dispatch)."""
    root = flapping_copy(tmp_path)
    loaded = load_study(root)
    smoke = dataclasses.replace(loaded, campaign=dataclasses.replace(loaded.campaign, models=("alpha-stub",)))
    summary = run_built_study(smoke)
    assert "harness_errors" not in {hold.kind for hold in summary.holds.values()}, summary.holds
    assert summary.harness_log is None
    kinds = {kind for _, kind in attempts(root)}
    assert "relay_flap" in kinds
    assert kinds <= {"relay_flap", None}, kinds
    assert errors.infra_kinds() == errors.CORE_KINDS  # and the run leaves none of them behind


def test_c37_the_runs_of_a_cut_are_the_cut_s_and_no_more(tmp_path, registry):
    """C37: the plan a built config runs is its own: the cut's models and no other."""
    root = flapping_copy(tmp_path)
    loaded = load_study(root)
    smoke = dataclasses.replace(loaded, campaign=dataclasses.replace(loaded.campaign, models=("alpha-stub",)))
    run_built_study(smoke)
    connection = sqlite3.connect(root / "out" / "state.sqlite")
    try:
        models = {json.loads(factors)["model"] for (factors,) in connection.execute("SELECT factors FROM runs")}
    finally:
        connection.close()
    assert models == {"alpha-stub"}


def test_c37_run_and_run_built_study_give_the_same_campaign_and_the_same_scores(tmp_path, clean_environment):
    """C37: `run_study` loads and calls `run_built_study`, so the same study through either gives the same summary, the
    same campaign fingerprint and byte-identical scores and analysis; and a campaign one of them started the other
    resumes, finding nothing left to run."""
    by_path, by_config = make_copy(tmp_path, "by-path"), make_copy(tmp_path, "by-config")
    first, second = run_study(by_path), run_built_study(load_study(by_config))
    assert (first.statuses, first.attempts, first.dispatched) == (second.statuses, second.attempts, second.dispatched)
    assert first.statuses.get("done", 0) > 0
    assert read_fingerprint(by_path / "out" / "state.sqlite") == read_fingerprint(by_config / "out" / "state.sqlite")
    finished = []
    for root in (by_path, by_config):
        campaign = Campaign(root)
        finish(clean_environment, campaign)
        assert campaign.codes == {"check": 0, "analyze": 0, "report": 0}
        finished.append(campaign)
    for name in ("scores.json", "analysis.json"):
        assert (by_path / "out" / name).read_bytes() == (by_config / "out" / name).read_bytes(), name
    assert run_built_study(load_study(by_path)).dispatched == 0  # resumed, not refused
    assert run_study(by_config).dispatched == 0


def test_c37_a_smoke_runs_from_a_copy_of_the_study_under_the_code_identity_of_the_real_directory(tmp_path, registry):
    """C37: the documented way to run a cut: the study directory is copied, the cut is made from the copy and run with
    `code_root` the real directory, so the smoke's store and records are in the copy and its records carry the real
    directory's identity; the real directory gets no `out/`, so the whole campaign can still start there."""
    real = make_copy(tmp_path, "real")
    smoke_dir = tmp_path / "smoke"
    shutil.copytree(real, smoke_dir, ignore=shutil.ignore_patterns("out", "__pycache__"))
    write_stamp(real, "b" * 40, load_study(real).scope)  # the real directory's identity is not the copy's
    loaded = load_study(smoke_dir)
    smoke = dataclasses.replace(loaded, campaign=dataclasses.replace(loaded.campaign, models=("alpha-stub",)))
    summary = run_built_study(smoke, code_root=real)
    assert summary.statuses == {"done": len(smoke.manifest.rows)}
    assert not (real / "out").exists()
    records = [
        p for p in (smoke_dir / "out" / "runs").rglob("*.json") if re.fullmatch(r"[0-9a-f]{64}\.\d+\.json", p.name)
    ]
    assert len(records) == len(smoke.manifest.rows)
    assert {load_record(p).code["commit"] for p in records} == {"b" * 40}


def test_c37_a_valid_built_config_passes_the_check_a_loaded_one_has_had(tmp_path):
    """C37: `check_study` accepts what `load_study` returned, so the entry refuses nothing the loader let through."""
    check_study(load_study(make_copy(tmp_path, "valid")))


def built(tmp_path: Path, **changes):
    """A loaded copy of the example with parts of it replaced: what a study that builds its config might hand over."""
    loaded = load_study(make_copy(tmp_path, "built"))
    return dataclasses.replace(loaded, **changes), loaded


def test_c37_a_cut_that_names_a_model_the_table_lacks_is_refused_before_anything_is_written(tmp_path):
    """C37: the loader refuses a campaign whose models are not all in models.toml, naming both files; so does the
    entry, before the store, the leases or the code identity are touched."""
    loaded = load_study(make_copy(tmp_path, "unknown-model"))
    cut = dataclasses.replace(
        loaded, campaign=dataclasses.replace(loaded.campaign, models=("alpha-stub", "gamma-stub"))
    )
    with pytest.raises(ConfigError, match=r"key 'models' names 'gamma-stub'.*models.toml does not define"):
        run_built_study(cut)
    assert not (loaded.root / "out").exists()


def test_c37_a_cut_of_tasks_that_leaves_a_condition_naming_a_task_it_dropped_is_refused(tmp_path):
    """C37: the extended condition runs on the lake, river and hill; a cut that drops the hill leaves it naming a task
    the plan lacks, which the plan's expansion refuses, naming the condition and the task, before any run starts."""
    loaded = load_study(make_copy(tmp_path, "cut-tasks"))
    tasks = {name: task for name, task in loaded.tasks.items() if name != "hill"}
    with pytest.raises(ConfigError, match=r"\[conditions\.extended\]: key 'tasks' names unknown task 'hill'"):
        run_built_study(dataclasses.replace(loaded, tasks=tasks))
    assert not (loaded.root / "out").exists()


@pytest.mark.parametrize(
    ("seeds", "fragment"), [((), "the plan needs at least one seed"), ((1, 1), "seed 1 appears more than once")]
)
def test_c37_a_plan_that_does_not_expand_is_a_config_error_naming_campaign_toml(tmp_path, seeds, fragment):
    """C37: an empty or repeated seed list is a plan error of the schema; the entry names it for campaign.toml as a
    ConfigError, so a caller has the one error to expect, and nothing is written."""
    loaded = load_study(make_copy(tmp_path, "bad-seeds"))
    cut = dataclasses.replace(loaded, campaign=dataclasses.replace(loaded.campaign, seeds=seeds))
    with pytest.raises(ConfigError, match=rf"campaign\.toml: the plan does not expand: {fragment}"):
        run_built_study(cut)
    assert not (loaded.root / "out").exists()


def test_c37_a_schema_whose_conditions_were_swapped_is_refused_before_anything_is_written(tmp_path):
    """C37: the schema's lookup of a run's condition is derived when it is built; a config whose conditions were swapped
    afterwards would score a run under the other condition's treatment, so the entry refuses it."""
    loaded = load_study(make_copy(tmp_path, "swapped"))
    conditions = loaded.schema.conditions
    conditions["baseline"], conditions["relay-down"] = conditions["relay-down"], conditions["baseline"]
    with pytest.raises(ConfigError, match=r"the schema: no longer matches .*\(its lookup of a condition"):
        run_built_study(loaded)
    assert not (loaded.root / "out").exists()


def test_c37_a_task_without_the_attribute_a_contrast_clusters_by_is_refused(tmp_path):
    """C37: a contrast clusters by an attribute every task has; a task built without it would silently leave the
    contrast, and the loader refuses that, so the entry does too."""
    loaded = load_study(make_copy(tmp_path, "no-attribute"))
    bare = dataclasses.replace(loaded.tasks["lake"], attributes={})
    with pytest.raises(ConfigError, match=r"clusters by 'region', which task 'lake' of tiny-study does not have"):
        run_built_study(dataclasses.replace(loaded, tasks={**loaded.tasks, "lake": bare}))
    assert not (loaded.root / "out").exists()


def test_check_refuses_the_batch_of_a_run_whose_executor_wrote_no_record(tmp_path, clean_environment):
    """#580: a run whose executor returns its records without writing them ends at exit 0, and `check` passed its
    batch as 0 of 0 records, so nothing said the study recorded nothing until `analyze`; `check` now refuses it, after
    the store is read and the batch checked, saying why."""
    root = make_copy(tmp_path, "no-records")
    plugin = root / "plugin.py"
    source = plugin.read_text(encoding="utf-8")
    write = "        record.write(request.run_dir)"
    assert source.count(write) == 1
    plugin.write_text(source.replace(write, "        pass  # the record is never written"), encoding="utf-8")
    write_stamp(root, HEAD, load_study(root).scope)
    run, _ = cli(clean_environment, "run", str(root))
    assert run == 0
    code, errors = cli(clean_environment, "check", str(root / "out" / "runs"))
    assert code == 1
    assert "the batch holds no record, so there is nothing to check" in errors
    assert "write each attempt's record into request.run_dir" in errors
    assert not (root / "out" / "runs" / "replay-check.json").exists()


def test_every_kind_of_batch_is_refused_when_its_check_counted_no_record(tmp_path):
    """#580: the refusal is one step that a campaign's batch and a merged batch both pass before the check is written,
    so neither writes a check of no record."""
    from expcore.study import pipeline

    with pytest.raises(pipeline.Refused, match="the batch holds no record"):
        pipeline._refuse_empty(tmp_path, {"n_records": 0})
    pipeline._refuse_empty(tmp_path, {"n_records": 1})  # one record is a batch to check
    source = Path(pipeline.__file__).read_text(encoding="utf-8")
    assert source.count("write_check(directory, check)") == source.count("_refuse_empty(directory, check)") == 3


def test_a_one_arm_estimate_clustering_by_an_attribute_a_task_lacks_is_refused_before_anything_runs(tmp_path):
    """#580: a one-arm estimate clusters by a task attribute as a contrast does. A task without it was found only by
    `analyze`, after the whole campaign ran, as a bare ValueError; the loader now refuses it, so the entry does too."""
    loaded = load_study(make_copy(tmp_path, "descriptive-attribute"))
    estimate = DescriptiveSpec(name="accuracy-alone", conditions=("baseline",), cluster="terrain", outcome="accuracy")
    prereg = dataclasses.replace(loaded.prereg, descriptives={"accuracy-alone": estimate})
    with pytest.raises(ConfigError, match=r"descriptive 'accuracy-alone' clusters by 'terrain', which task '"):
        run_built_study(dataclasses.replace(loaded, prereg=prereg))
    assert not (loaded.root / "out").exists()


def test_a_one_arm_estimate_s_cluster_that_one_task_lacks_is_refused_when_the_study_loads(tmp_path):
    """#580: the same rule read from the files: a one-arm estimate in preregistration.toml clusters by an attribute
    every task but one has, and load_study refuses it, naming the estimate, the attribute, the task and the study."""
    root = make_copy(tmp_path, "descriptive-attribute-file")
    study_toml = root / "study.toml"
    text = study_toml.read_text(encoding="utf-8")
    for task in ("lake", "river", "hill"):  # every task but dune
        text = text.replace(f"[tasks.{task}]\n", f'[tasks.{task}]\nterrain = "flat"\n', 1)
    study_toml.write_text(text, encoding="utf-8")
    prereg = root / "preregistration.toml"
    estimate = '\n[descriptives.accuracy-alone]\nconditions = ["baseline"]\noutcome = "accuracy"\ncluster = "terrain"\n'
    prereg.write_text(prereg.read_text(encoding="utf-8") + estimate, encoding="utf-8")
    pattern = r"descriptive 'accuracy-alone' clusters by 'terrain', which task 'dune' of tiny-study does not have"
    with pytest.raises(ConfigError, match=pattern):
        load_study(root)


def test_c37_a_scheduler_kind_the_vocabulary_lacks_is_refused_naming_campaign_toml_and_the_key(tmp_path):
    """C37: the kinds the scheduler charges its own failures to must be known kinds."""
    loaded = load_study(make_copy(tmp_path, "scheduler-kind"))
    scheduler = dataclasses.replace(loaded.campaign.scheduler, health_kind="wifi")
    cut = dataclasses.replace(loaded, campaign=dataclasses.replace(loaded.campaign, scheduler=scheduler))
    with pytest.raises(
        ConfigError, match=r"\[scheduler\]: key 'health_kind' names a kind that is not an infrastructure"
    ):
        run_built_study(cut)
    assert not (loaded.root / "out").exists()


@pytest.mark.parametrize("kind", ["endpoint", "Bad-Kind"])
def test_c37_a_kind_the_study_may_not_declare_is_refused_naming_the_file_and_the_kind(tmp_path, registry, kind):
    """C37: a core kind, or a name no kind may have, declared in the built config's `kinds` is refused as it is in
    `[study.kinds]`, naming the key, instead of surfacing as a bare ValueError from the scope."""
    loaded = load_study(make_copy(tmp_path, "bad-kind"))
    declared = {kind: errors.StudyKind("the relay restarted", True)}
    with pytest.raises(ConfigError, match=rf"{STUDY_FILE}: \[study\.kinds\]: key '{kind}' cannot be declared"):
        run_built_study(dataclasses.replace(loaded, kinds=declared))
    assert not (loaded.root / "out").exists()
    assert errors.infra_kinds() == errors.CORE_KINDS


def test_c37_a_schema_whose_treatment_names_a_kind_not_in_scope_is_refused(tmp_path, registry):
    """C37: the schema is checked again against the vocabulary the study's own kinds make: a condition's treatment
    that names a kind neither the core, a platform nor the config's `kinds` holds is refused, as `load_study` refuses
    it, naming the condition."""
    loaded = load_study(make_copy(tmp_path, "unknown-treatment"))
    loaded.schema.treatment_kinds["relay-down"] = ("relay_flap",)
    with pytest.raises(
        ConfigError, match=r"\[conditions\.relay-down\]: key 'infrastructure_is_treatment' names unknown"
    ):
        run_built_study(loaded)
    assert not (loaded.root / "out").exists()


def test_c37_a_schema_that_lost_a_treatment_target_is_refused(tmp_path, registry):
    """C37: a kind that is a fault on one target is declared with its target (C34). A schema edited after it was built,
    its target dropped, would score any target's failure as the manipulation; the entry builds the schema again from
    its parts and the constructor refuses the plain name, naming the condition."""
    errors.register_infra_kind("provider_down", "a provider that is down", requires_target=True)
    loaded = load_study(make_copy(tmp_path, "lost-target"))
    schema = loaded.schema
    schema.treatment_kinds["relay-down"] = ("provider_down",)  # a target-less declaration of a targeted kind
    schema.treatment_targets["relay-down"] = {}
    with pytest.raises(ConfigError, match=r"\[conditions\.relay-down\]: key 'infrastructure_is_treatment'.*no target"):
        run_built_study(loaded)
    assert not (loaded.root / "out").exists()


def test_c37_a_config_that_is_not_a_study_config_is_refused_naming_what_arrived(tmp_path):
    """C37: the entry takes a `StudyConfig`; a path, which `run_study` takes, is named in the refusal."""
    root = make_copy(tmp_path, "a-path")
    with pytest.raises(
        TypeError, match=r"run_built_study takes a StudyConfig, not PosixPath; run_study takes the path"
    ):
        run_built_study(root)  # type: ignore[arg-type]


# --- a selection through the one entry (C37 with C38) ----------------------------------------------------------------

KILLED = 9
KILL_AFTER_THE_FIRST_RESULT = """\
import dataclasses, json, os, sys
from pathlib import Path
from expcore.campaign.selection import Selection, SelectionSpec
from expcore.study import pipeline
from expcore.study.config import load_study

root, after, select, identity = sys.argv[1], sys.argv[2], sys.argv[3], json.loads(sys.argv[4])
real = pipeline.load_plugin
pipeline.load_plugin = lambda context: dataclasses.replace(real(context), environment_identity=lambda: dict(identity))

def hook(at, run_key):
    if at == "after_metadata":  # the store has recorded the first result: die as a kill does, with no clean-up
        os._exit(9)

spec = SelectionSpec("later", Selection.parse([select]), True)
pipeline.run_built_study(load_study(root), shard=spec, after=[Path(after)], crash_hook=hook)
os._exit(0)
"""


def later_after(select: str) -> SelectionSpec:
    """The second of two sequential selections, as a launcher builds it in code."""
    return SelectionSpec("later", Selection.parse([select]), True)


def selected(root: Path, select: str) -> set[str]:
    """The run keys of the plan a selection keeps, from the study's own manifest."""
    study = load_study(root)
    return {
        row.key.text for row in selection_manifest(study.manifest, Selection.parse([select]).checked(study.schema)).rows
    }


def stored(root: Path, query: str) -> list[tuple]:
    connection = sqlite3.connect(root / "out" / "state.sqlite")
    try:
        return connection.execute(query).fetchall()
    finally:
        connection.close()


def first_selection(base: Path, env: dict[str, str], root: Path | None = None) -> Path:
    """The first sequential selection (access=direct, labelled now), run by the command line; its store's out/."""
    if root is None:
        return run_selection(base, "now", env, [DIRECT], "now", sequential=True).root / "out"
    with pytest.MonkeyPatch.context() as patch:
        declaring(patch, IDENTITY)
        code, stderr = cli(env, "run", str(root), *select_args([DIRECT], "now", sequential=True))
    assert code == 0, stderr
    return root / "out"


def test_c37_a_sequential_selection_of_a_study_built_in_code_runs_after_an_earlier_one_with_its_kinds_in_scope(
    tmp_path, registry, clean_environment
):
    """C37, C38: the path a launcher of batches takes: `run_built_study` with a selection and the store of the
    earlier sequential selection (`after`, as `--after`). It runs exactly the selected runs, its shares name the earlier
    one, and the study's own kind, raised in a thread the executor starts, ends its attempts instead of being refused
    as an unknown one: one entry carries the selection and keeps the kinds in scope."""
    now = first_selection(tmp_path, clean_environment, flapping_copy(tmp_path / "now"))
    root = flapping_copy(tmp_path / "later")
    with pytest.MonkeyPatch.context() as patch:
        declaring(patch, IDENTITY)
        summary = run_built_study(load_study(root), shard=later_after(RELAY), after=[now])
    assert "harness_errors" not in {hold.kind for hold in summary.holds.values()}, summary.holds
    assert summary.harness_log is None
    assert {key for (key,) in stored(root, "SELECT run_key FROM runs")} == selected(root, RELAY)
    assert "pending" not in {status for (status,) in stored(root, "SELECT status FROM runs")}
    kinds = {kind for (kind,) in stored(root, "SELECT infra_kind FROM attempts")}
    assert "relay_flap" in kinds
    assert kinds <= {"relay_flap", None}, kinds
    shares = json.loads(meta_of(Campaign(root))[META_SHARES])
    assert [entry["label"] for entry in shares["after"]] == ["now"]
    assert errors.infra_kinds() == errors.CORE_KINDS


def test_c37_a_selection_store_built_in_code_refuses_another_selection(tmp_path, clean_environment):
    """C37, C38: the store of a selection run through `run_built_study` resumes only as that selection: another one
    handed to the same entry is refused before it runs anything."""
    now = first_selection(tmp_path, clean_environment)
    root = make_selection_study(tmp_path, "later")
    with pytest.MonkeyPatch.context() as patch:
        declaring(patch, IDENTITY)
        run_built_study(load_study(root), shard=later_after(RELAY), after=[now])
        attempts = stored(root, "SELECT id, run_key, state FROM attempts")
        with pytest.raises(ShardMismatch, match="resumes only as itself"):
            run_built_study(load_study(root), shard=SelectionSpec("later", Selection.parse([DIRECT]), False))
    assert stored(root, "SELECT id, run_key, state FROM attempts") == attempts


def test_c37_a_killed_sequential_selection_built_in_code_resumes_without_running_a_finished_run_again(
    tmp_path, clean_environment
):
    """C37, C38: a batch run through `run_built_study` with `after` is killed once the store has its first result; the
    same call resumes it, finishing the selected runs, and no run whose result the store had gets another attempt."""
    now = first_selection(tmp_path, clean_environment)
    root = make_selection_study(tmp_path, "later")
    child = tmp_path / "kill_after_the_first_result.py"
    child.write_text(KILL_AFTER_THE_FIRST_RESULT, encoding="utf-8")
    died = subprocess.run(
        [sys.executable, str(child), str(root), str(now), RELAY, json.dumps(IDENTITY)],
        capture_output=True,
        text=True,
        env=clean_environment,
    )
    assert died.returncode == KILLED, died.stderr
    finished = {key for (key, status) in stored(root, "SELECT run_key, status FROM runs") if status == "done"}
    before = {row for row in stored(root, "SELECT id, run_key, state FROM attempts") if row[1] in finished}
    assert finished, "the kill came after the store recorded a result"
    with pytest.MonkeyPatch.context() as patch:
        declaring(patch, IDENTITY)
        run_built_study(load_study(root), shard=later_after(RELAY), after=[now])
    assert {key for (key,) in stored(root, "SELECT run_key FROM runs")} == selected(root, RELAY)
    assert {status for (status,) in stored(root, "SELECT status FROM runs")} == {"done"}
    after = {row for row in stored(root, "SELECT id, run_key, state FROM attempts") if row[1] in finished}
    assert after == before  # a finished run is never run again


def test_c37_the_command_line_runs_a_sequential_selection_after_an_earlier_one_as_the_entry_does(
    tmp_path, clean_environment
):
    """C37, C38: `run --select access=relay --shard-label later --sequential --after <now>/out`, end to end, goes
    through the same entry: it runs the same selected runs, with the same shares, as `run_built_study` with that
    selection and `after`."""
    now = first_selection(tmp_path, clean_environment)
    by_cli, by_entry = make_selection_study(tmp_path, "by-cli"), make_selection_study(tmp_path, "by-entry")
    with pytest.MonkeyPatch.context() as patch:
        declaring(patch, IDENTITY)
        args = select_args([RELAY], "later", sequential=True, after=[now])
        code, stderr = cli(clean_environment, "run", str(by_cli), *args)
        assert code == 0, stderr
        run_built_study(load_study(by_entry), shard=later_after(RELAY), after=[now])
    for root in (by_cli, by_entry):
        assert {key for (key,) in stored(root, "SELECT run_key FROM runs")} == selected(root, RELAY)
        assert {status for (status,) in stored(root, "SELECT status FROM runs")} == {"done"}
    shares = [json.loads(meta_of(Campaign(root))[META_SHARES]) for root in (by_cli, by_entry)]
    assert shares[0] == shares[1]
    assert [entry["label"] for entry in shares[0]["after"]] == ["now"]
