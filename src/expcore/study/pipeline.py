# Provenance: new
"""The pipeline of a study directory: run the campaign, check the records, analyse them (the CLI is a thin shell).

Everything a study produces goes under `<study>/out/`: the campaign store (`state.sqlite`), the leases, the runs
(`runs/<digest>/try<N>/`, one record and one outcome marker each), and what `analyse_study` writes (`export.json`,
`scores.json`, `analysis.json`).

- `run_study` loads a study directory and calls `run_built_study`, the one public way into a campaign, which a study
  that builds its own `StudyConfig` (a smoke cut, a selection) calls too. It checks the config (`config.check_study`),
  holds the study's own kinds in scope, then opens or resumes the campaign and runs the scheduler. The code identity
  is computed once, from the study directory and the scope study.toml names, and every record carries it. The
  environment (the distributions the study's code imports, `provenance.environment`) goes into the campaign
  fingerprint, so a resume under another one is refused (C06). Each hold is said on stderr once, as it begins,
  changes or ends, with when dispatch resumes, so a run waiting out a pause is not silent. With a `shard` (#154) it
  runs that shard's part of the plan: the fingerprint is still computed from the totals, of the whole plan, and only
  then are the caps and the budget replaced by the shard's shares and the plugin's environment identity read, once.
  A shard says its environment on stderr as it starts (`campaign.shard_run.environment_block`), so a host that
  differs from the others shows before it runs.
- `check_batch` is the replay check over `out/runs`. The outcome markers are the campaign's own bookkeeping, not
  records: the check hashes them and does not replay them. It also copies the campaign store into the batch
  (`campaign-snapshot.sqlite`) and hashes the copy, so the analysis never has to read the live store; it refuses a
  store with attempts still running unless `partial`, which the check records. It reads only the study's `[study]`
  table and imports nothing, unless a record needs it, and says so first: a kind still unknown imports the modules
  `[study] platforms` names, and a backend no native parser is registered for also imports the plugin module, so
  what is registered there is known in a new process. `build` is not called, so no model or key is needed. A merged
  batch (`campaign.merge`) is the exception: its merge.json is rebuilt from the shards' snapshots and the study's plan,
  so its check loads the study's configuration, which imports those platforms.
  It refuses to run under another environment than the campaign's, and records the one it ran under. The side
  files study.toml declares (`[[study.side_files]]`) are found in the batch it parses, hashed with the records and
  paired each with the record beside it (`replay.side_files`), and the check records the declaration.
- `analyse_study` refuses unless the batch has a current passing check (R04, R05), made under the environment in use
  and the campaign's (the snapshot's fingerprint) and under the study's declaration of side files, and writes nothing.
  It then uses only bytes the check verified (`study.verified`): the snapshot and the replayed records, each read once
  and compared with the check's hash, cross-validated against each other, and each side file paired with its record
  again; a merged batch's merge.json is rebuilt from the snapshots so read and the plan, and refused when it differs.
  It exports from the snapshot, scores the records in memory (a record is never written after its check, since
  that would change its hash) and runs the preregistered analysis. A scorer that takes `side_files` is handed the
  record's side files as the bytes `load_verified` read and verified, all of them before the plugin is loaded, so
  no scorer runs on a batch that does not verify. Every score is derived anew from a record on each call and none is
  read back: `scores.json` is an output, so `analyze` is how a study is re-scored (R13), offline, after a change to a
  scorer and a new check (a scorer is code the identity covers).
  The plugin it scores with is the module's `build_analysis` where the study defines one, which needs no platform, and
  its `build` otherwise (`analysis_plugin`, R17); a run never builds with `build_analysis`. An analysis built by it is
  refused, before any record is scored, unless its scorers have the digest every snapshot's campaign fingerprint
  recorded, so the outputs are the same bytes whichever builder served an analysis that re-scored nothing. With
  `allow_rescore` (`analyze --rescore`) a digest that differs is let through, and `analysis.json` (`rescore`) and the
  report's provenance say so, naming both digests: a scorer corrected after an HPC batch is re-scored on the record,
  never silently. A package's build and check pass no flag: `regenerate` with `honour_shipped_rescore` (and the
  anonymised package's analysis) give `analyse_study` the `rescore` entry of the analysis.json shipped with the store
  (`shipped_rescore`), which lets a differing digest through exactly when it is what the guard would record now.
- `output_bytes` is the one place the bytes of `export.json`, `scores.json`, `analysis.json` and `report.md` are made;
  `write_analysis` and `write_report` write them and `regenerate` compares them with the files in `out/`, which is
  what a replication package's `make check` runs. Every time in them comes from the records and the store, every
  list has a defined order, and no path of the machine appears, so the same records give the same bytes anywhere.
"""

import collections
import contextlib
import dataclasses
import hashlib
import json
import math
import os
import sys
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from expcore.accounting import condition_accounting
from expcore.campaign.balance import balance_of
from expcore.campaign.by_run_layout import MERGE_BY_RUN_SCHEMA, is_by_run
from expcore.campaign.executor import default_backend_factory
from expcore.campaign.export import (
    EXPORT_FINGERPRINT,
    NOT_RECORDED,
    ExportError,
    export_run_state,
    export_text,
    stored_fingerprint_sha256,
    verify_export_fingerprint,
)
from expcore.campaign.export_join import (
    FEDERATION_KEY,
    LOST_KEY_FLAG,
    PLATFORM_KEY,
    SITE_KEY,
    by_run_export,
    join_exports,
)
from expcore.campaign.lease import LeasePool
from expcore.campaign.lock import CampaignLocked, DispatchLock, LockMissing, LockUnavailable, ReaderLock
from expcore.campaign.manifest import Manifest, build_fingerprint, fingerprint_sha256, shard_manifest
from expcore.campaign.merge import CHECK_KEY as MERGE_KEY
from expcore.campaign.merge import MergeRefused, read_merge
from expcore.campaign.merged import read_held, verify_merged, verify_queried
from expcore.campaign.model_usage import usage_of_batch
from expcore.campaign.resume import FINGERPRINT_KEY, FingerprintMismatch, read_fingerprint, recorded_fingerprint
from expcore.campaign.run_lease import RunLease
from expcore.campaign.scheduler import STATE_FILE, RunSummary, Scheduler, utc_now
from expcore.campaign.selection import RULE_SELECTION, SelectionSpec, Spec
from expcore.campaign.settings import SchedulerConfig
from expcore.campaign.shard import MERGE_FILE, ModelShards, ShardError, ShardSpec, by_model, check_identity, pair_of
from expcore.campaign.shard_run import (
    ShardStart,
    environment_block,
    refuse_unrunnable,
    share_settings,
    share_settings_by_model,
)
from expcore.campaign.snapshot import SNAPSHOT_FILE, SnapshotError, take_snapshot
from expcore.campaign.storecopy import StoreChanged
from expcore.config.key_locations import withheld_entry, withhold_key_locations
from expcore.config.models import ModelSpec
from expcore.config.platform_loads import watching_platform_loads
from expcore.egress.package_index import recorded_package_indexes
from expcore.egress.sensitivity import EgressAnalysis, egress_analysis
from expcore.errors import study_kinds
from expcore.guards import READ_LOG, GuardsAnalysis, guards_analysis
from expcore.models.route import sdk_version
from expcore.mountguard.campaign import recorded_data_paths
from expcore.mountguard.sensitivity import MountGuardAnalysis, mount_guard_analysis
from expcore.provenance.codestamp import require_known
from expcore.provenance.codestamp import version as code_version
from expcore.provenance.core_check import require_core
from expcore.provenance.environment import EnvironmentUnknown, differences, environment, is_earlier_form
from expcore.readlog.scan import SCAN_VERSION
from expcore.readlog.sensitivity import ReadLogAnalysis, read_log_analysis
from expcore.records.build import CORE_DISTRIBUTION
from expcore.records.record import RunRecord, is_record_name
from expcore.records.rescore import rescore, scorer_name, scorer_version
from expcore.replay.check import (
    CHECK_FILE,
    BatchNotVerified,
    require_current_check,
    verify_batch,
    what_records_need,
    with_side_files,
    write_check,
)
from expcore.replay.native import has_native_parser
from expcore.replay.side_file_placement import settle_side_files
from expcore.report import render_report
from expcore.stats.analysis import AnalysisResult, ContrastRefused, analyse
from expcore.stats.federation_effect import FederationAnalysis, federation_analysis
from expcore.stats.ratio import OMIT_NONE
from expcore.stats.reruns import difference as reruns_difference
from expcore.stats.reruns import missing_table, ran_reruns
from expcore.stats.rows import AbsentRun, Row
from expcore.study.analysis_plugin import ScorersDiffer, load_analysis_plugin, require_run_scorers, rescore_entry
from expcore.study.config import (
    MODELS_FILE,
    OUT_DIR,
    StudyConfig,
    StudyIdentity,
    check_study,
    find_study_root,
    import_platforms,
    load_study,
    read_study_identity,
    shard_budgets_of,
)
from expcore.study.core_legacy import earlier_core_fingerprint, earlier_core_hint
from expcore.study.declared_platforms import campaign_platform, own_sha256, require_declared
from expcore.study.factory_version import check_factory_version
from expcore.study.lease_start import lease_start
from expcore.study.merged_times import timed_export, walls_of
from expcore.study.platform_deferral import platform_deferrals
from expcore.study.platform_legacy import legacy_fingerprint_of
from expcore.study.plugin import StudyContext, StudyPlugin, check_data_path_factor, import_plugin_module, load_plugin
from expcore.study.selection_start import pricing_of, selection_start
from expcore.study.verified import UNCOVERED, Unverified, VerifiedBatch, load_verified
from expcore.visibility.sensitivity import VisibilityAnalysis, visibility_analysis

RUNS_DIR = "runs"
MARKER_PATTERN = "*attempt-marker.json"
HASHED_ONLY = (MARKER_PATTERN, SNAPSHOT_FILE)  # the campaign's own bookkeeping in a batch: hashed, never replayed
EXPORT_FILE = "export.json"
SCORES_FILE = "scores.json"
ANALYSIS_FILE = "analysis.json"
REPORT_FILE = "report.md"
RELEASE_FILE = "release.txt"  # in out/, written by hand: the lines that end a harness-error stop (#587)
OUTPUT_FILES = (EXPORT_FILE, SCORES_FILE, ANALYSIS_FILE, REPORT_FILE)  # what `analyze` and `report` write to out/
SNAPSHOT_KEY = "snapshot"  # the key of the check that says what its snapshot of the store held


class Refused(RuntimeError):
    """A command refused to go on; the message says why and what to do, and the command line names the command."""


@dataclass(frozen=True)
class StudyAnalysis:
    """The preregistered analysis of a study's records with everything that went into it."""

    study: StudyConfig
    code: Mapping[str, Any]
    core_version: str | None
    export: Mapping[str, Any]
    scores: Mapping[str, Any]
    rows: tuple[Row, ...]
    result: AnalysisResult
    scorers: Mapping[str, str]  # the version of each scorer that scored the records, by name
    egress: EgressAnalysis | None = None  # a batch checked for egress: the verdicts and the sensitivity analysis
    mount_guard: MountGuardAnalysis | None = None  # a batch whose mount was guarded: the same, of the mount (O60)
    guards: GuardsAnalysis | None = (
        None  # a batch checked by two or more guards: the rerun without the runs any leaves out
    )
    visibility: VisibilityAnalysis | None = None  # a batch watched for hidden processes: the same, of those (O56)
    rescore: Mapping[str, Any] | None = None  # `--rescore` let through scorers other than the run's: the digests (R17)
    # what each model spent, by what became of the attempt and on which basis, and what its records say of the served
    # model and the retries (`campaign.model_usage`, C39); None for an analysis built without it
    model_usage: Mapping[str, Any] | None = None
    read_log: ReadLogAnalysis | None = (
        None  # a batch whose records carry `read_log`: the scan's verdicts and rerun (S20)
    )
    # a batch merged by run (C45): its runs' balance over sites and federations, and the federation-effect rerun
    balance: Mapping[str, Any] | None = None
    federation: FederationAnalysis | None = None


def out_dir(study: StudyConfig | StudyIdentity) -> Path:
    """The directory a study writes to."""
    return study.root / OUT_DIR


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str, separators=(",", ":")).encode()).hexdigest()


def model_digest(spec: ModelSpec) -> str:
    """The digest of a model entry in the campaign fingerprint: every field of it (its checkpoint, sampling and request
    settings), each key location as its placeholder (K13), its fleet headers only when it sets them (B20), and
    never its declared set of accepted fingerprints (C48): deployments of one checkpoint and its flags are
    interchangeable, so a set that grows is the same experiment, and an elastic campaign keeps the set in its ledger's
    declaration log. An entry that names no key location and sets no header keeps the digest it had before them,
    whatever set it declares."""
    return _digest(_fingerprinted(withheld_entry(spec)))


def _counted_digest(spec: ModelSpec) -> str:
    """The digest a core before K13 gave a model entry, where each key lives counted; for a refused resume's hint."""
    return _digest(_fingerprinted(dataclasses.asdict(spec)))


# the keys a model entry leaves out of its digest while it sets none: each came after the first digests were taken
_OPTIONAL_DIGEST_KEYS = ("session_header", "deployment_header", "extra_headers")


def _fingerprinted(entry: Mapping[str, Any]) -> dict[str, Any]:
    """A model entry as its digest takes it: never with `accepted_fingerprints` (C48), and without `session_header`,
    `deployment_header` or `extra_headers` when it sets none (B20), so an entry from before them keeps its digest."""
    return {k: v for k, v in entry.items() if k != "accepted_fingerprints" and (k not in _OPTIONAL_DIGEST_KEYS or v)}


def study_environment(study: StudyConfig | StudyIdentity) -> dict[str, Any]:
    """The environment of the study's code: the core and what `[study] requires` names, with their requirements."""
    try:
        return environment(study.requires)
    except EnvironmentUnknown as error:
        raise Refused(f"{study.root}: {error}") from None


def environment_like(study: StudyConfig | StudyIdentity, recorded: object) -> dict[str, Any]:
    """The environment in use, in the form `recorded` holds the core in: by how it was installed for a campaign an
    earlier core recorded (`study.core_legacy`), which its own resume, check, analysis and package compare it with,
    else by its identity, as `study_environment` gives it."""
    if not is_earlier_form(recorded):
        return study_environment(study)
    try:
        return environment(study.requires, earlier_core=True)
    except EnvironmentUnknown as error:
        raise Refused(f"{study.root}: {error}") from None


def campaign_environment(fingerprint: Mapping[str, Any] | None) -> Any:
    """The environment a campaign's fingerprint records; None when it records none."""
    return None if fingerprint is None else fingerprint.get("environment")


def fingerprint_of(study: StudyConfig, plugin: StudyPlugin) -> dict[str, Any]:
    """The campaign fingerprint: what makes two starts one experiment (C06), from the study and its plugin.

    A plugin's `backend_factory` enters as its name and its `version`. Code that lives in the study directory is
    already covered by the code identity every record carries; the version is what speaks for a factory that lives
    in an installed package, and it is refused unless it is that package's installed version (`factory_version`).
    Where a model's key lives is left out, of each model's digest and of models.toml's hash (K13).
    """
    check_factory_version(plugin, study)
    return build_fingerprint(
        study.schema,
        tasks={task.id: _digest(dict(task.attributes)) for task in study.tasks.values()},
        models={key: model_digest(study.models.resolve(key)) for key in study.campaign.models},
        seeds=study.campaign.seeds,
        caps=study.campaign.caps(),
        prompts=plugin.prompts,
        tools=plugin.tools,
        scorer_digest=plugin.scorer_digest(),
        configs=study.config_sha256,
        platform=campaign_platform(study.campaign.platform_fingerprints, plugin.platform),  # C50: a declared set
        backend_factory=plugin.backend_factory_identity(),
        environment=study_environment(study),
    )


def campaign_fingerprint(path: str | os.PathLike[str]) -> dict[str, Any]:
    """The campaign fingerprint a start of the study at `path` pins (C06), without starting it or opening a store:
    its configuration checked and its code vouched for as `run` holds them (`require_known`, no dirty code), its plugin
    loaded with the study's kinds in scope, and `fingerprint_of` of both, in the earlier form of a store `out/` already
    holds when the platform keeps one (C06), as `_build` makes it. The HPC shard driver's
    `resume-line` (deploy/hpc-federation/shardresume.py) compares it with what a shard's snapshot pins before a node
    is taken for its resume."""
    study = load_study(path)
    check_study(study)
    with study_kinds(study.kinds):
        code = require_known("run", study.root, study.scope, allow_dirty=False)
        plugin = load_plugin(StudyContext(study, code))
        fingerprint = fingerprint_of(study, plugin)
        store = out_dir(study) / STATE_FILE
        if plugin.platform_legacy is not None and store.is_file():  # C06: a store of the earlier form, as `_build`
            fingerprint = legacy_fingerprint_of(read_fingerprint(store), fingerprint, plugin.platform_legacy)
        return fingerprint


def campaign_identity(path: str | os.PathLike[str]) -> tuple[dict[str, Any], dict[str, str]]:
    """What a federation joins the elastic ledger with (#462 step 6), for the study at `path` as it stands beside the
    federation's `platform.toml`: the campaign fingerprint a start pins (`campaign_fingerprint`) and the environment
    identity its plugin declares, which a lease store pins as `environment_identity` (`lease_start`'s own call). Nothing
    is started and no store is opened."""
    fingerprint, environment, _ = campaign_member_identity(path)
    return fingerprint, environment


def campaign_member_identity(path: str | os.PathLike[str]) -> tuple[dict[str, Any], dict[str, str], str]:
    """`campaign_identity` and the SHA-256 of the federation's own platform fingerprint beside them
    (`declared_platforms.own_sha256`), which a campaign that declares its platforms admits at the join or refuses
    (C50), and records as the identity each of the federation's runs ran under. A core whose commit is unknown (or
    whose install is stale) is refused, as a run refuses it: the fingerprint holds the core's identity, so a join on it
    would take leases no run serves."""
    require_core("identity", allow_dirty=True)
    study = load_study(path)
    check_study(study)
    with study_kinds(study.kinds):
        code = require_known("run", study.root, study.scope, allow_dirty=False)
        plugin = load_plugin(StudyContext(study, code))
        return fingerprint_of(study, plugin), _identity_of(study, plugin), own_sha256(plugin.platform)


def run_study(
    path: str | os.PathLike[str],
    *,
    allow_dirty: bool = False,
    code_root: str | os.PathLike[str] | None = None,
    crash_hook: Callable[[str, str], None] | None = None,
    shard: Spec | None = None,
    after: Sequence[str | os.PathLike[str]] = (),
    spend_journal: str | os.PathLike[str] | None = None,
    lease: RunLease | None = None,
) -> RunSummary:
    """Load the study at `path` and run its campaign: `run_built_study` of what `load_study` returned.

    Every argument but the path is `run_built_study`'s. A study that builds its own configuration, a smoke cut to
    fewer conditions or a selection, has no directory to name and calls `run_built_study` with it.
    """
    return run_built_study(
        load_study(path),
        allow_dirty=allow_dirty,
        code_root=code_root,
        crash_hook=crash_hook,
        shard=shard,
        after=after,
        spend_journal=spend_journal,
        lease=lease,
    )


def run_built_study(
    study: StudyConfig,
    *,
    allow_dirty: bool = False,
    code_root: str | os.PathLike[str] | None = None,
    crash_hook: Callable[[str, str], None] | None = None,
    shard: Spec | None = None,
    after: Sequence[str | os.PathLike[str]] = (),
    spend_journal: str | os.PathLike[str] | None = None,
    lease: RunLease | None = None,
) -> RunSummary:
    """Open or resume the campaign of a `StudyConfig` and run the scheduler until nothing more can start.

    The one way into a campaign, for a study read from disk (`run_study` loads it and calls this) and for one that
    built its configuration in code (`dataclasses.replace` of a loaded study's campaign or tasks: a smoke, a
    selection). It first holds the config to what the loader holds a study to (`config.check_study`), refusing with a
    `ConfigError` naming the key before any store, lease or code identity is touched, then holds the study's own kinds
    in scope for the whole run (`errors.study_kinds`), so the attempts end in them and every thread the run starts,
    the executor's included, sees them. Calling the private `_run_campaign` instead skips both.

    Refuses code that cannot be vouched for (unknown, stale, or dirty unless `allow_dirty`). The scheduler returns when
    no run is in flight and every pending run is held by something that will not end by itself (a budget, a stop):
    a command line has no one to release it. Every backend is built by the plugin's `backend_factory`, or the core's
    when it supplies none. `crash_hook` is the scheduler's own test seam for killing the process at a chosen point of
    an attempt. With `shard` the campaign is that shard of N: its part of the plan, its shares of the caps and the
    budget, and the environment identity the plugin gives, kept in the store (`campaign.shard_run`); a shard that has
    no run, or whose share of a total is nothing, is refused before the store is touched. A `SelectionSpec` runs the
    selected runs instead (C38, `study.selection_start`), after the earlier selections `after` names when sequential:
    the same entry for a selection of a study read from disk and of one built in code, so either keeps the study's
    kinds in scope. With `spend_journal`, a new file, the dispatcher journals what it spends there, and first counts
    what the other journals beside it hold that the store lacks (a store copied back after a kill, O62:
    `campaign.lost_spend`). With a `lease` (`campaign.run_lease`, C41) the campaign runs exactly the one run the lease
    names, in a store that holds it and no other, with the lease's grant as its whole budget and its attempts numbered
    from the lease's attempt base (`study.lease_start`); a lease is a form of its own, so it is not given with a `shard`
    or `after`, and a store is started with one lease, once.

    The store is `<study.root>/out`, and the campaign fingerprint covers the plan (the schema, tasks, models and
    seeds), so a cut config refuses to resume the store of the whole study (C06): run a smoke from a copy of the study
    directory, or from one whose `out/` is not the real campaign's.
    """
    if not isinstance(study, StudyConfig):
        raise TypeError(
            f"run_built_study takes a StudyConfig, not {type(study).__name__}; run_study takes the path of a study "
            "directory"
        )
    check_study(study)
    if lease is not None and (shard is not None or after):
        raise Refused("a lease is a form of its own: it is not combined with a shard, a selection or --after")
    journal = None if spend_journal is None else Path(spend_journal)
    with study_kinds(study.kinds):  # the attempts of the run end in these kinds, and its threads see them
        return _run_campaign(study, allow_dirty, code_root, crash_hook, shard, [Path(p) for p in after], journal, lease)


def _run_campaign(
    study: StudyConfig,
    allow_dirty: bool,
    code_root: str | os.PathLike[str] | None,
    crash_hook: Callable[[str, str], None] | None,
    shard: Spec | None = None,
    after: Sequence[Path] = (),
    spend_journal: Path | None = None,
    lease: RunLease | None = None,
) -> RunSummary:
    """Internal: the body of `run_built_study`, which is the one to call.

    It runs the campaign of a study whose kinds are already in scope (`errors.study_kinds`) and whose configuration is
    already checked (`config.check_study`), and does neither itself: a caller that reaches it directly gets a run
    whose threads refuse the study's own `InfraError` kinds as unknown ones, and a config no one has checked.
    """
    code = require_known("run", code_root or study.root, study.scope, allow_dirty=allow_dirty)
    require_core("run", allow_dirty=allow_dirty)  # the core is held to the rule the study's code is (P01)
    declared = platform_deferrals(study)  # from each platform's own configuration, before any study code runs (C11)
    # the study's build, from its plugin's import to what the pipeline derives from it, is watched for the platform
    # loaders it runs, and the watch ends before the scheduler starts: it holds no build open for the campaign's length
    with watching_platform_loads() as loaded:
        plugin, leases, settings, fingerprint, manifest, started = _build(study, code, shard, after, lease)
    out = out_dir(study)
    options: dict[str, Any] = {} if crash_hook is None else {"crash_hook": crash_hook}
    if spend_journal is not None:
        options["spend_journal"] = spend_journal
    try:
        with Scheduler(
            out,
            study.schema,
            manifest,
            fingerprint,
            plugin.executor,
            agent_config=study.campaign.agent,
            models=study.models,
            endpoints=study.campaign.endpoints,
            settings=settings,
            health=plugin.health,
            leases=leases,
            lease_group=plugin.lease_group,
            admission=plugin.admission,
            backend_factory=default_backend_factory if plugin.backend_factory is None else plugin.backend_factory,
            on_hold=_say_hold,
            shard=started,
            reset_settings=plugin.reset_settings,
            platform_deferrals=declared,
            listed_platforms=study.platforms,
            platform_loads=tuple(loaded),  # what the build loaded through the core's loaders, whatever the plugin hides
            **options,
        ) as scheduler:
            _say_lost(scheduler.lost_counted)
            return scheduler.run()
    except FingerprintMismatch as refused:
        recorded = read_fingerprint(out / STATE_FILE)
        hint = _counted_key_locations(study, recorded) + earlier_core_hint(recorded, refused.differences)
        raise FingerprintMismatch(refused.differences, hint=hint + new_store_hint(out)) from None


def _build(
    study: StudyConfig,
    code: Mapping[str, Any],
    shard: Spec | None,
    after: Sequence[Path],
    lease: RunLease | None = None,
) -> tuple[StudyPlugin, LeasePool | None, SchedulerConfig, dict[str, Any], Manifest, ShardStart | None]:
    """The study's plugin and what the pipeline derives from it before a scheduler starts: the lease pool, the
    scheduler's settings, the campaign's fingerprint, and the manifest and the start of a shard or a selection. This is
    the study's build, which runs the study's own code (`run_built_study` watches it for platform loaders)."""
    plugin = load_plugin(StudyContext(study, code))
    check_data_path_factor(study, plugin)  # before any run: the platform reads the data path by the study's factor
    # C50: a campaign that declares its platforms runs on one of them, or not at all
    require_declared(study.campaign.platform_fingerprints, plugin.platform, study.campaign.source)
    leases = None if plugin.probe is None else LeasePool(out_dir(study) / "leases", plugin.lease_keys, plugin.probe)
    settings = _with_release_file(dataclasses.replace(study.campaign.scheduler, exit_when_blocked=True), study)
    fingerprint = fingerprint_of(study, plugin)  # from the totals, so every shard has the whole plan's fingerprint
    issued = None if lease is None else fingerprint_sha256(fingerprint)  # what a lease is issued for, as made here
    recorded = _store_fingerprint(out_dir(study) / STATE_FILE)
    fingerprint = earlier_core_fingerprint(  # C06: a store an earlier core recorded
        recorded, fingerprint, lambda: environment_like(study, campaign_environment(recorded))
    )
    if plugin.platform_legacy is not None and recorded is not None:  # C06: a store of the earlier form
        fingerprint = legacy_fingerprint_of(recorded, fingerprint, plugin.platform_legacy)
    manifest, started = study.manifest, None
    if isinstance(shard, SelectionSpec):
        try:
            manifest, settings, started = selection_start(
                study, settings, shard, fingerprint=fingerprint, environment=_identity_of(study, plugin), after=after
            )
        except ShardError as error:
            raise Refused(str(error)) from None
        print(environment_block(started.spec, fingerprint["environment"]), file=sys.stderr)  # before a store refuses
    elif shard is not None:
        manifest, settings, started = _shard_of(study, plugin, settings, shard)
        print(environment_block(started.spec, fingerprint["environment"]), file=sys.stderr)  # before a store refuses
    elif lease is not None:
        assert issued is not None
        try:
            manifest, settings, started = lease_start(
                study, settings, lease, campaign_sha256=issued, environment=_identity_of(study, plugin), now=utc_now()
            )
        except ShardError as error:
            raise Refused(str(error)) from None
        print(environment_block(started.spec, fingerprint["environment"]), file=sys.stderr)  # before a store refuses
    return plugin, leases, settings, fingerprint, manifest, started


def _with_release_file(settings: SchedulerConfig, study: StudyConfig) -> SchedulerConfig:
    """`settings` with the harness-error stop's release file defaulted to `out/release.txt` (#587).

    `campaign.toml` cannot name a release file, and without one a stop that has fired never ends: its model's runs stay
    pending for ever. A file a campaign built in code names is kept. The file is no part of the campaign's fingerprint
    (`CampaignConfig.caps` reads neither the stop nor its file), so a store recorded without one resumes as before.
    """
    stop = settings.harness_stop
    if stop.release_file is not None:
        return settings
    return dataclasses.replace(
        settings, harness_stop=dataclasses.replace(stop, release_file=out_dir(study) / RELEASE_FILE)
    )


def _store_fingerprint(store: Path) -> dict[str, Any] | None:
    """The fingerprint a store records, for a start to present it in the form the store holds; None without a store,
    or when a dispatcher is writing it as it is copied (the scheduler then refuses the start under its lock)."""
    if not store.is_file():
        return None
    try:
        return read_fingerprint(store)
    except StoreChanged:
        return None


def _say_lost(counted: Mapping[str, Any] | None) -> None:
    """Say what this start counted of the spend journals beside its own (O62), when it counted anything lost."""
    if not counted or not (counted["attempts"] or counted["charges_usd"]):
        return
    charges = ", ".join(f"{model} {usd:.6f} USD" for model, usd in counted["charges_usd"].items()) or "none"
    print(
        f"run: the store lacked spend that the spend journals hold ({counted['journals']} journal(s)): "
        f"{counted['attempts']} attempt(s), and top-ups and probe sends of {charges}; counted as lost_in_kill",
        file=sys.stderr,
    )


def new_store_hint(out: Path) -> str:
    """What a refused start says about the store (#570): where it is, how to start a new one without losing what this
    one holds, and that a changed scorer or analysis needs no run at all."""
    return (
        f" (the store is {out / STATE_FILE}. To start a new store, move {out} aside, which keeps its records and "
        f"results, for instance mv {out} {out}.1, and run again. A change to a scorer or to the analysis needs no "
        f"run: run check, analyze and report again)"
    )


def _counted_key_locations(study: StudyConfig, recorded: Mapping[str, Any] | None) -> str:
    """Name the leaves of a recorded fingerprint that hold exactly what an earlier core gave by counting where each key
    lives, which this one leaves out (K13), so a refused resume says why they differ; empty when none does."""
    configs = recorded.get("configs") if isinstance(recorded, Mapping) else None
    models = recorded.get("models") if isinstance(recorded, Mapping) else None
    raw = (study.root / MODELS_FILE).read_bytes()
    leaves = []
    if isinstance(configs, Mapping) and raw != withhold_key_locations(raw):
        leaves += [f"configs.{MODELS_FILE}"] if configs.get(MODELS_FILE) == hashlib.sha256(raw).hexdigest() else []
    for key in study.campaign.models if isinstance(models, Mapping) else ():
        spec = study.models.resolve(key)
        counted = _counted_digest(spec)
        leaves += [f"models.{key}"] if counted != model_digest(spec) and models.get(key) == counted else []
    if not leaves:
        return ""
    return (
        f" ({', '.join(leaves)}: recorded with where each key lives, which the core that started the campaign counted "
        "and this one leaves out (K13); finish the campaign with that core, or start a new store)"
    )


def _shard_of(
    study: StudyConfig, plugin: StudyPlugin, settings: SchedulerConfig, spec: ShardSpec
) -> tuple[Manifest, SchedulerConfig, ShardStart]:
    """A shard's part of the plan, its shares of the caps and the budget and the identity it runs against.

    A campaign that declares `[shards] per_model` shards by model (`expcore-shard/3`, C32): the command line's spec
    takes that rule, and its N must be the layout's sum. Every refusal is made here, before the store is opened: an N
    that is not the sum, a shard with no run, a shard holding pairs of a model whose concurrency share is 0 (the
    message names the model), a total smaller than the number of shards (the message names the key), a budget that
    cannot pay for a run of every priced shard, and an environment identity that the plugin cannot give or that is
    not names mapped to SHA-256 digests (the message names the plugin).
    """
    layout = study.campaign.shards
    try:
        spec = spec if layout is None else by_model(spec, layout)
        manifest = shard_manifest(study.manifest, spec, layout)
    except ShardError as error:
        raise Refused(str(error)) from None
    if not manifest.rows:
        raise Refused(_no_run(spec, layout))
    unit_of = {model: endpoint.unit for model, endpoint in study.campaign.endpoints.items()}
    pairs = collections.Counter(model for _, model, _ in {pair_of(row.key.factors) for row in manifest.rows})
    try:
        refuse_unrunnable(spec, pairs, unit_of, settings.unit_caps, layout)
        if layout is None:
            shared, shares = share_settings(settings, spec)
        else:
            model = layout.at(spec.index)[0]
            budget = None if settings.budget is None else shard_budgets_of(study)[spec.index]
            shared, shares = share_settings_by_model(settings, spec, layout, unit_of[model], budget)
    except ShardError as error:
        raise Refused(str(error)) from None
    return manifest, shared, ShardStart(spec, _identity_of(study, plugin), shares)


def _no_run(spec: ShardSpec, layout: ModelShards | None) -> str:
    """Why a shard with no run of the plan is refused, and what to change."""
    if layout is None:
        return (
            f"shard {spec.index} of {spec.count} gets no run of this plan: there are fewer pairs of task, model and "
            "seed than shards; run with fewer shards"
        )
    model, k, count = layout.at(spec.index)
    return (
        f"shard {spec.index} of {spec.count} (model {model}, its shard {k} of {count}) gets no run of this plan: the "
        f"model has fewer pairs of task, model and seed than shards; give it fewer in [shards] per_model"
    )


def _identity_of(study: StudyConfig, plugin: StudyPlugin) -> dict[str, str]:
    """The plugin's environment identity, read once and checked; empty when it declares none.

    The plugin's own function can raise, and what it returns can be of a form no identity has: each is a refusal that
    names the plugin's file (by its name, not the path of this machine), not a traceback.
    """
    if plugin.environment_identity is None:
        return {}
    where = f"{study.plugin_file.name}: the plugin's environment_identity()"
    try:
        given = plugin.environment_identity()
    except Exception as error:  # the plugin is the study's code, and whatever it raises is the study's to fix
        detail = f": {error}" if str(error) else ""
        raise Refused(f"{where} raised {type(error).__name__}{detail}") from error
    try:
        return check_identity(given)
    except ShardError as error:
        raise Refused(f"{where} gave an unusable identity: {error}") from None


def _say_hold(line: str) -> None:
    """Say a hold of the campaign as it begins, changes or ends, on stderr."""
    print(f"run: {line}", file=sys.stderr)


def check_batch(
    batch: str | os.PathLike[str],
    *,
    study_root: str | os.PathLike[str] | None = None,
    allow_dirty: bool = False,
    code_root: str | os.PathLike[str] | None = None,
    partial: bool = False,
) -> dict[str, Any]:
    """Copy the campaign store into the batch, run the replay check over it, store the check and return it.

    The study is the one at `study_root`, or the nearest directory above the batch that holds a study.toml; its scope
    decides which code the check covers. The snapshot of the store is hashed with the records, so the analysis can use
    it instead of the live store. A store with attempts still running is refused unless `partial`; the check records
    how many were running and that a partial snapshot was asked for.
    """
    study = read_study_identity(find_study_root(study_root if study_root is not None else batch))
    with study_kinds(study.kinds):  # a replayed record may end in one of the study's own kinds
        return _check_batch_of(study, batch, allow_dirty, code_root, partial)


def _check_batch_of(
    study: StudyIdentity,
    batch: str | os.PathLike[str],
    allow_dirty: bool,
    code_root: str | os.PathLike[str] | None,
    partial: bool,
) -> dict[str, Any]:
    """Snapshot the store and replay the batch of a study, with its own infrastructure kinds in scope."""
    code = require_known("replay check", code_root or study.root, study.scope, allow_dirty=allow_dirty)
    require_core("replay check", allow_dirty=allow_dirty)
    directory = Path(batch)
    if not directory.is_dir():
        raise Refused(f"{directory}: no batch of records here; run the study first")
    store = out_dir(study) / STATE_FILE
    if (out_dir(study) / MERGE_FILE).is_file():
        if store.is_file():
            raise Refused(
                f"{out_dir(study)}: holds a merged batch ({MERGE_FILE}) and a campaign store; use one or the other"
            )
        return _check_merged(study, directory, code, partial)
    if not store.is_file():
        raise Refused(f"{store}: no campaign store here; run the study first")
    lock, in_place = _hold_for_check(store, partial)
    try:
        try:
            recorded = read_fingerprint(store, in_place=in_place)
        except StoreChanged as error:
            raise Refused(str(error)) from None
        env = environment_like(study, campaign_environment(recorded))
        changed = differences(campaign_environment(recorded), env)
        if changed:
            raise Refused(
                f"{store}: the campaign ran under another environment than this check would; check under the "
                "campaign's environment:\n  " + "\n  ".join(changed)
            )
        import_what_the_records_need(study, directory)
        try:
            running = take_snapshot(store, directory / SNAPSHOT_FILE, allow_running=partial, in_place=in_place)
        except SnapshotError as error:
            raise Refused(str(error)) from None
    finally:
        lock.release()
    _settle_side_files(study, directory)
    check = verify_batch(
        directory, code=code, hashed_only=list(HASHED_ONLY), environment=env, side_files=study.side_files
    )
    check[SNAPSHOT_KEY] = {"file": SNAPSHOT_FILE, "attempts_running": running, "partial": partial}
    _refuse_empty(directory, check)
    write_check(directory, check)
    return check


def _refuse_empty(directory: Path, check: Mapping[str, Any]) -> None:
    """Refuse a check that counted no record, before it is written: passing "0 of 0" would vouch for a study that
    recorded nothing, on a batch of a campaign or a merged one alike (#580)."""
    if not check["n_records"]:
        raise Refused(
            f"{directory}: the batch holds no record, so there is nothing to check; the study's executor must write "
            "each attempt's record into request.run_dir, as the example's does"
        )


def _hold_for_check(store: Path, partial: bool) -> tuple[ReaderLock, bool]:
    """How the check reads the store: a reader's hold of its lock and whether to read it in place (R16).

    A finished store (no dispatcher holds it, its directory read-only too) is held as a reader, so no dispatcher
    starts while it is read, and read from a private copy (False). A store a dispatcher holds is being written, so no
    copy of its files is one state: the check is refused unless `partial`, and then the store is backed up in place
    over a read-only connection (True), the one consistent read of a live store. A store whose lock file is missing
    or cannot be opened or locked cannot be shown to have no writer, so it is refused, `partial` or not.
    """
    lock = ReaderLock(store.parent)
    try:
        return lock.acquire(), False
    except CampaignLocked as error:
        if not partial:
            raise Refused(
                f"{store}: {error}; a dispatcher holds the store while it runs: check it once the dispatcher has "
                "stopped, or pass --partial to check the store as it stands"
            ) from None
        return lock, True
    except LockMissing as error:
        raise Refused(
            f"{store}: {error}; a campaign's out/ keeps the lock file its dispatcher made: copy out/ whole"
        ) from None
    except LockUnavailable as error:
        raise Refused(f"{store}: {error}; the store cannot be shown to have no dispatcher") from None


def _settle_side_files(study: StudyIdentity, batch: Path) -> None:
    """Finish or remove what a kill left of the placement of a declared side file in the batch (R15), and say so.

    A temporary file no record names is removed only while this process holds the lock of the campaign the batch belongs
    to (the batch lies under the study's `out/`, so a copy named with `--study` is not that campaign's): with no
    dispatcher alive no attempt can be staging a file of its own, and none can start before the lock is released. A lock
    that cannot be taken (a campaign runs, the file system refuses `flock`, or the lock file is read-only, as in a
    campaign fetched read-only), or a batch that is not the study's own, leaves such a file where it is; a rename that a
    record names is finished either way. A study that declares no side file is not touched at all.
    """
    if not study.side_files:
        return
    lock = DispatchLock(out_dir(study))
    if Path(batch).resolve().is_relative_to(out_dir(study).resolve()):
        # a dispatcher is alive, or the lock file cannot be opened for writing (a campaign fetched read-only, R16):
        # either way only what the records name is finished
        with contextlib.suppress(CampaignLocked, PermissionError):
            lock.acquire()
    try:
        for settled in settle_side_files(batch, study.side_files, remove_unnamed=lock.held):
            print(f"check: {settled}", file=sys.stderr)
    finally:
        lock.release()


def _settle_merged_side_files(study: StudyIdentity, batch: Path) -> None:
    """Finish what a kill left of the placement of a declared side file in a merged batch (R15, #304), and say so.

    Only a rename that a record names is finished (the hash is the record's, so it is safe whenever it is made), and
    only a copy of a file already in place is removed. A file no record names is left: removing it needs the campaign's
    lock as a proof that no attempt is staging, and a merged batch has none to take (it holds no store, `check` makes
    no `campaign.lock` beside it, R16, and nothing prevents a campaign from being started in its out/ later); the
    merge that wrote the batch dropped such files from its copy. Only `batch`, the merged batch's `runs/`, is walked:
    merge.json, the shards' snapshots and the shards themselves are never touched. A directory that cannot be written
    is reported as left, and the pairing of the check then says what is missing.
    """
    for settled in settle_side_files(batch, study.side_files):
        print(f"check: {settled}", file=sys.stderr)


def _check_merged(study: StudyIdentity, directory: Path, code: Mapping[str, Any], partial: bool) -> dict[str, Any]:
    """The replay check of a merged batch: merge.json is bound by its hash, each shard's snapshot is compared with the
    hash merge.json names and read under the environment in use, merge.json is rebuilt from the snapshots and the
    study's plan and must be that document (`campaign.merged`), and the records are replayed as one batch.

    There is no live store to copy: the shards' snapshots were taken at the merge. Rebuilding merge.json needs the
    plan, so the check of a merged batch loads the study's configuration, which imports the platforms `[study]` names.
    The check records the SHA-256 of merge.json (`check["merge"]`), and the analysis reads the snapshots against the
    hashes that file holds."""
    out = out_dir(study)
    raw = (out / MERGE_FILE).read_bytes()
    if is_by_run(raw):  # an elastic campaign merged by run (C45); every other merged batch reads as before
        return _check_merged_by_run(study, directory, code, partial, raw)
    try:
        merged = read_merge(raw, out / MERGE_FILE)
        loaded = load_study(study.root) if merged["rule"] == RULE_SELECTION else None
        pricing = None if loaded is None else pricing_of(loaded)  # a selection's spend is checked again (C38)
        held = read_held(out, merged, pricing)
    except MergeRefused as error:
        raise Refused(str(error)) from None
    first = held[min(held)].fingerprint if held else None  # one form of the core in every shard, or refused below
    env = environment_like(study, campaign_environment(first))
    for shard in held.values():
        changed = differences(campaign_environment(shard.fingerprint), env)
        if changed:
            raise Refused(
                f"{shard.name}: its campaign ran under another environment than this check would; check under the "
                "campaign's environment:\n  " + "\n  ".join(changed)
            )
    try:
        verify_merged(merged, held, (loaded or load_study(study.root)).manifest, pricing)
    except MergeRefused as error:
        raise Refused(str(error)) from None
    import_what_the_records_need(study, directory)
    _settle_merged_side_files(study, directory)
    check = verify_batch(
        directory, code=code, hashed_only=[MARKER_PATTERN], environment=env, side_files=study.side_files
    )
    check[MERGE_KEY] = {"file": MERGE_FILE, "sha256": hashlib.sha256(raw).hexdigest(), "partial": partial}
    _refuse_empty(directory, check)
    write_check(directory, check)
    return check


def _check_merged_by_run(
    study: StudyIdentity, directory: Path, code: Mapping[str, Any], partial: bool, raw: bytes
) -> dict[str, Any]:
    """The replay check of a batch merged by run (C45, `campaign.merged_by_run`): merge.json is bound by its hash, the
    ledger snapshot and every lease snapshot are compared with the hashes it names, merge.json is rebuilt from them and
    the study's plan and must be that document, each counted store ran under the environment in use, and the records
    of the counted leases are replayed as one batch. The evidence's records are not in the batch. The merge by run's
    modules are imported here, on its branch only, so today's forms load nothing of the elastic ledger (C42)."""
    from expcore.campaign.lease_facts import record_leases
    from expcore.campaign.merge_by_run import require_records
    from expcore.campaign.merged_by_run import read_by_run, verify_by_run

    out = out_dir(study)
    loaded = load_study(study.root)
    try:
        document = read_by_run(raw, out / MERGE_FILE)
        counted = verify_by_run(document, out, loaded.manifest, pricing_of(loaded))
    except MergeRefused as error:
        raise Refused(str(error)) from None
    env = environment_like(study, campaign_environment(counted[0].fingerprint))
    for store in counted:
        changed = differences(campaign_environment(store.fingerprint), env)
        if changed:
            raise Refused(
                f"{store.name}: its campaign ran under another environment than this check would; check under the "
                "campaign's environment:\n  " + "\n  ".join(changed)
            )
    try:  # before anything is replayed: every record is a counted lease's own, by path and by the lease it names
        require_records(counted, record_leases(directory, _record_paths(directory)))
    except MergeRefused as error:
        raise Refused(str(error)) from None
    import_what_the_records_need(study, directory)
    _settle_merged_side_files(study, directory)
    check = verify_batch(
        directory, code=code, hashed_only=[MARKER_PATTERN], environment=env, side_files=study.side_files
    )
    try:  # the records replayed are exactly the counted leases': no evidence's, none missing
        require_records(counted, record_leases(directory, check["replayed"]))
    except MergeRefused as error:
        raise Refused(str(error)) from None
    check[MERGE_KEY] = {"file": MERGE_FILE, "sha256": hashlib.sha256(raw).hexdigest(), "partial": partial}
    _refuse_empty(directory, check)
    write_check(directory, check)
    return check


def _record_paths(batch: Path) -> list[str]:
    """Every record file under a batch, by its path relative to it."""
    return [str(path.relative_to(batch)) for path in sorted(batch.rglob("*")) if is_record_name(path.name)]


def import_what_the_records_need(study: StudyIdentity, batch: Path) -> None:
    """Import only what a record of the batch cannot be read without, and say so first.

    The study's own kinds are in scope already, read as data. A record that names a kind still unknown imports the
    modules `[study] platforms` names, installed code the study declares, and not the plugin; a kind still unknown after
    that fails its record. A record that names a backend no parser is registered for also imports the plugin, whose
    code is the study's own. A batch that needs neither imports nothing.
    """
    needs = what_records_need(batch, with_side_files(HASHED_ONLY, study.side_files))  # a side file is no record
    if needs.kinds and study.platforms:
        print(
            f"check: importing the study's platforms ({', '.join(study.platforms)}) to read the records of "
            f"infrastructure kind {', '.join(map(repr, needs.kinds))}; this runs those modules",
            file=sys.stderr,
        )
        import_platforms(study.study_file, study.platforms)
    unread = [backend for backend in needs.backends if not has_native_parser(backend)]  # a platform may have added it
    if not unread:
        return
    names = ", ".join(map(repr, unread))
    print(
        f"check: importing the study's platforms and plugin ({study.plugin_file.name}) to read the records of backend "
        f"{names}; this runs the study's code",
        file=sys.stderr,
    )
    import_platforms(study.study_file, study.platforms)
    import_plugin_module(study, error_text=False)


def _json_text(data: Any) -> str:
    """JSON with sorted keys and no non-finite number (a missing value is null), ending with a newline."""
    return json.dumps(_finite(data), indent=1, sort_keys=True, allow_nan=False) + "\n"


def _write_text(path: Path, text: str) -> None:
    """Write a file atomically and owner-only: a temporary file in its directory, then a rename."""
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(name, path)
    except BaseException:
        Path(name).unlink(missing_ok=True)
        raise


def _finite(value: Any) -> Any:
    """Reduce a value to JSON data: dataclasses and mappings to dicts, sequences to lists, NaN and infinity to None.

    A dataclass field whose metadata sets `OMIT_NONE` is left out while it is None (a ratio contrast's per-arm columns,
    S13; a contrast's smallest effect of interest, S16), so a record that declares none is written byte for byte as
    before the field existed; every other field is written, None as null."""
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {
            f.name: _finite(getattr(value, f.name))
            for f in dataclasses.fields(value)
            if not (f.metadata.get(OMIT_NONE) and getattr(value, f.name) is None)
        }
    if isinstance(value, Mapping):
        return {str(k): _finite(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_finite(v) for v in value]
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def _outcomes_of(record: RunRecord) -> dict[str, float | None]:
    """The named numeric outcomes of every scorer of a scored record; two scorers may not give one name."""
    merged: dict[str, float | None] = {}
    for scorer, held in record.scores.items():
        outcomes = held["result"].get("outcomes")
        if not isinstance(outcomes, Mapping):
            raise Refused(f"scorer {scorer!r} returned no 'outcomes' mapping for {record.run_key}")
        clash = sorted(set(merged) & set(outcomes))
        if clash:
            raise Refused(f"scorer {scorer!r} gives outcome {clash[0]!r}, which another scorer already gives")
        merged.update(outcomes)
    return merged


ABSENT_LISTS = (("exhausted_runs", "exhausted"), ("unfinished_runs", "unfinished"), ("excluded_attempts", "excluded"))


def _absent_runs(export: Mapping[str, Any]) -> list[AbsentRun]:
    """The planned runs the export lists with no analysed attempt, each with the reason, for the pair accounting."""
    return [AbsentRun.from_export(entry, reason) for part, reason in ABSENT_LISTS for entry in export.get(part, [])]


def analyse_study(
    path: str | os.PathLike[str],
    *,
    allow_dirty: bool = False,
    code_root: str | os.PathLike[str] | None = None,
    partial: bool = False,
    stamped: bool = False,
    allow_rescore: bool = False,
    shipped_rescore: Mapping[str, Any] | None = None,
) -> StudyAnalysis:
    """Export the campaign, score its records and run the preregistered analysis; refuse without a current check.

    Only bytes the check verified are used: the snapshot of the store and the replayed records, each read once and
    compared with the check's hash (`study.verified`). Nothing is written, into the batch or anywhere else. With
    `partial`, attempts still running at the check are tolerated and a final attempt that no replayed record covers is
    left out of the analysis and named in the result. With `stamped`, the code identity comes from the stamp beside
    the study and never from a repository around it, as in a replication package. With `allow_rescore`, an analysis
    built by a plugin module's `build_analysis` may score with scorers other than the campaign's (R17): the result then
    holds `rescore`, the digests of both, and every output says so; a module without `build_analysis` is unaffected.
    `shipped_rescore` is the `rescore` entry of the analysis.json shipped with the store, which a package's build and
    check pass instead of the flag: the same differing digest is let through exactly when the entry equals what the
    guard would record now (`analysis_plugin.require_run_scorers`), and nothing else is relaxed.
    """
    study = load_study(path)
    with study_kinds(study.kinds):  # the snapshot's attempts and the records may end in one of the study's own kinds
        return _analyse_loaded(study, allow_dirty, code_root, partial, stamped, allow_rescore, shipped_rescore)


def _analyse_loaded(
    study: StudyConfig,
    allow_dirty: bool,
    code_root: str | os.PathLike[str] | None,
    partial: bool,
    stamped: bool,
    allow_rescore: bool = False,
    shipped_rescore: Mapping[str, Any] | None = None,
) -> StudyAnalysis:
    """Analyse the records of a loaded study, with its own infrastructure kinds in scope."""
    out = out_dir(study)
    batch = out / RUNS_DIR
    if not batch.is_dir():
        raise Refused(f"{out}: no campaign here; run the study first")
    code = code_version(code_root or study.root, study.scope, use_git=not stamped)
    if not stamped:  # a package's check runs on the core its wheels install, pinned by hash (`core_check`)
        require_core("analysis", allow_dirty=allow_dirty)
    env = environment_like(study, _checked_environment(batch))
    try:
        check = require_current_check(
            batch,
            code=code,
            allow_dirty=allow_dirty,
            rerun_command=f"python -m expcore check {batch}",
            environment=env,
            compare_sources=not stamped,
            side_files=study.side_files,
        )
        if (out / MERGE_FILE).is_file() and MERGE_KEY not in check:
            raise BatchNotVerified(
                f"{batch}: the replay check was made without {MERGE_FILE}, which is here now; "
                f"run `python -m expcore check {batch}` again"
            )
        verified = load_verified(batch, check, study.schema, partial=partial, side_files=study.side_files)
    except (BatchNotVerified, Unverified) as error:
        raise Refused(str(error)) from None
    if verified.merge is not None:  # what merge.json says must be what its snapshots say, for this plan
        try:
            queries = {index: snapshot.q for index, snapshot in verified.snapshots.items() if index is not None}
            if verified.merge.get("schema") == MERGE_BY_RUN_SCHEMA:  # merged by run (C45): rebuilt with its ledger
                from expcore.campaign.merged_by_run import verify_by_run  # on this branch only (C42)

                verify_by_run(verified.merge, out, study.manifest, pricing_of(study), queries)
            else:
                verify_queried(verified.merge, queries, out, study.manifest, pricing_of(study))
        except MergeRefused as error:
            verified.close()
            raise Refused(str(error)) from None
    fingerprints, recorded_paths = [], []
    for snapshot in verified.snapshots.values():
        rows = snapshot.q("SELECT value FROM meta WHERE key=?", (FINGERPRINT_KEY,))
        fingerprint = recorded_fingerprint(rows)
        fingerprints.append(fingerprint)
        recorded_paths.append(recorded_data_paths(fingerprint))
        changed = differences(campaign_environment(fingerprint), check["environment"])
        if changed:
            verified.close()
            raise Refused(
                "the replay check ran under another environment than the campaign's:\n  " + "\n  ".join(changed)
            )
    # the data path of each level of `data_path`, as every snapshot's campaign fingerprint records it; none when the
    # snapshots disagree, so a run the guard might not apply to is then left unknown (O75)
    data_paths = recorded_paths[0] if recorded_paths and all(p == recorded_paths[0] for p in recorded_paths) else None
    # the package indexes the campaign declared, as every snapshot's fingerprint records them; none when they disagree,
    # so every install then flags as it would without them (O95)
    indexes = [recorded_package_indexes(fingerprint) for fingerprint in fingerprints]
    package_indexes = indexes[0] if indexes and all(i == indexes[0] for i in indexes) else ()
    loaded = load_analysis_plugin(StudyContext(study, code))  # the one place a `build_analysis` is built (R17)
    plugin = loaded.plugin
    rescored = None
    if loaded.from_build_analysis:  # the run's own `build` is not compared: re-scoring after a scorer change is R13
        try:
            rescored = require_run_scorers(
                plugin.scorers, study.plugin_file.name, fingerprints, rescore=allow_rescore, shipped=shipped_rescore
            )
        except ScorersDiffer as error:
            verified.close()
            raise Refused(str(error)) from None
    try:
        export = _export_of(verified, study.manifest)
        _require_campaign(export, verified)
        usage = _model_usage(study, verified)
    finally:
        verified.close()
    rows, scores, runs = [], {}, []
    for entry in export["analysed_attempts"]:
        where = (entry["digest"], Path(entry["run_dir"]).name, entry["run_key"], entry["attempt"])
        record = verified.record_for(*where)
        if record is None:  # load_verified guarantees one for every attempt it did not exclude
            raise Refused(f"no verified record for {entry['run_key']}")
        scored = rescore(record, plugin.scorers, side_files=verified.side_files_for(*where))
        scores[entry["run_key"]] = scored.scores
        task = study.tasks[str(entry["factors"]["task"])]
        rows.append(Row.from_export(entry, _outcomes_of(scored), task.attributes))
        runs.append((record, entry["condition"]))
    absent = _absent_runs(export)
    try:
        result = analyse(rows, study.prereg, absent)
    except ContrastRefused as error:  # a treatment attempt's None (S10), a failed run's None numerator (S13)
        raise Refused(str(error)) from None
    egress = egress_analysis(runs, rows, absent, study.prereg, package_indexes=package_indexes)  # None: not checked
    guard = mount_guard_analysis(runs, rows, absent, study.prereg, data_paths, study.data_path_factor)  # O75
    seen = visibility_analysis(runs, rows, absent, study.prereg)  # None for a batch not watched for hidden processes
    scanned = read_log_analysis(runs, rows, absent, study.prereg)  # None for a batch with no `read_log` record (S20)
    both = guards_analysis(rows, absent, study.prereg, egress, guard, seen, scanned)  # None unless two guards checked
    balance = balance_of(export)  # None unless the batch was merged by run (C45)
    federation = None if balance is None else federation_analysis(rows, absent, study.prereg, _placement(export))
    _require_declared_reruns(study, ran_reruns(egress, guard, seen, both, scanned, federation))
    versions = {scorer_name(s): scorer_version(s) for s in plugin.scorers}
    core = sdk_version(CORE_DISTRIBUTION)
    return StudyAnalysis(
        study,
        code,
        core,
        export,
        scores,
        tuple(rows),
        result,
        versions,
        egress,
        guard,
        both,
        seen,
        rescored,
        model_usage=usage,
        read_log=scanned,  # by name, so the order of the fields cannot swap them
        balance=balance,
        federation=federation,
    )


def _placement(export: Mapping[str, Any]) -> dict[str, tuple[str, str]]:
    """Each analysed run's site and federation, from an export of a batch merged by run (C45)."""
    return {entry["run_key"]: (entry[SITE_KEY], entry[FEDERATION_KEY]) for entry in export["analysed_attempts"]}


def _model_usage(study: StudyConfig, verified: VerifiedBatch) -> dict[str, Any]:
    """What each model spent and what served and retried its requests (C39), from the snapshots the check held and the
    records it replayed: the budget gate's own figures, charged by the study's prices where the campaign's fingerprint
    shows them to be the ones it ran under, the shards of a merged batch added in shard order."""
    stores = []
    for _, snapshot in sorted(verified.snapshots.items(), key=lambda item: (item[0] is not None, item[0] or 0)):
        fingerprint = recorded_fingerprint(snapshot.q("SELECT value FROM meta WHERE key=?", (FINGERPRINT_KEY,)))
        stores.append((snapshot.q, fingerprint))
    return usage_of_batch(
        stores, pricing_of(study), left_out=frozenset(verified.excluded), records=verified.records.values()
    )


def _require_declared_reruns(study: StudyConfig, ran: tuple[str, ...]) -> None:
    """Refuse an analysis whose sensitivity reruns are not exactly those the preregistration declares in
    `[sensitivity] reruns` (S19), in either direction, naming the difference. An absent table reads as `reruns = []`:
    a batch no guard checked runs no rerun and passes, and one a guard checked is refused, naming the reruns it would
    run and the table that is missing."""
    declared = study.prereg.sensitivity_reruns
    said = reruns_difference(() if declared is None else declared, ran)
    if said is not None:
        missing = "" if declared is not None else f"\n  {missing_table(study.prereg.source, ran)}"
        raise Refused(
            f"{study.prereg.source}: the sensitivity reruns this analysis would run are not the ones [sensitivity] "
            f"reruns declares:\n  {said}{missing}\nlist the guard's instrument on the runs it applies to, or change "
            "the declaration before the analysis"
        )


def _checked_environment(batch: Path) -> Any:
    """The environment a batch's stored check records, for the analysis to compute the one in use in its form; None
    when there is no readable check, which `require_current_check` then refuses, naming why."""
    try:
        check = json.loads((batch / CHECK_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return check.get("environment") if isinstance(check, dict) else None


def _export_of(verified: VerifiedBatch, plan: Manifest) -> dict[str, Any]:
    """The export the analysis reads: the campaign's from its snapshot, or, for a merged batch, the shards' exports
    joined in the order of the whole plan (`campaign.export_join`)."""
    left_out = dict.fromkeys(verified.excluded, UNCOVERED)
    if None in verified.snapshots:
        return export_run_state(verified.snapshots[None], excluded=left_out)
    parts = {}
    for index, snapshot in verified.snapshots.items():
        held = {row["run_key"] for row in snapshot.q("SELECT run_key FROM runs")}
        own = export_run_state(snapshot, excluded={key: why for key, why in left_out.items() if key in held})
        parts[index] = timed_export(own, walls_of(snapshot), verified.record_for)  # the merged export's only (#154)
    seq_of = {row.key.text: row.seq for row in plan.rows}
    if verified.merge is None or verified.merge.get("schema") != MERGE_BY_RUN_SCHEMA:
        return join_exports(parts, seq_of, verified.shards)
    lost = _lost_runs(verified.merge["exhausted"], plan)  # merged by run (C45): runs exhausted with no store
    planned = {key: seq for key, seq in seq_of.items() if key not in lost}
    joined = join_exports(parts, planned, verified.shards, growing_sets=True)  # each lease's declared set (C48)
    declared = verified.merge.get("declarations")
    return by_run_export(joined, verified.shards, verified.merge["spend"], list(lost.values()), seq_of, declared)


def _lost_runs(exhausted: Sequence[Mapping[str, Any]], plan: Manifest) -> dict[str, dict[str, Any]]:
    """The runs merge.json lists as exhausted for their lost leases, as a store's export lists an exhausted run: its
    identity from the plan, its charged attempts, a reason per lease, an admission unknown per attempt, and its last
    lease's id, federation and site (C45)."""
    rows = {row.key.text: row for row in plan.rows}
    found = {}
    for entry in exhausted:
        key = rows[entry["run_key"]].key
        found[key.text] = {
            "run_key": key.text,
            "digest": key.digest,
            "condition": entry["condition"],
            "factors": dict(key.factors),
            "attempts": entry["attempts"],
            "reasons": list(entry["reasons"]),
            "admissions": [None] * entry["attempts"],
            "lease_id": entry["lease_id"],
            FEDERATION_KEY: entry["federation"],
            SITE_KEY: entry["site"],
            **({PLATFORM_KEY: entry[PLATFORM_KEY]} if PLATFORM_KEY in entry else {}),  # C50: a declared platform
            LOST_KEY_FLAG: True,
        }
    return found


def _require_campaign(export: Mapping[str, Any], verified: VerifiedBatch) -> None:
    """Refuse an export that is not of the campaign the analysis read: its campaign fingerprint's hash must be that of
    every snapshot, and, for a merged batch, the `fingerprint` merge.json names (C36). A snapshot that records no
    fingerprint has nothing to compare with."""
    held = [stored_fingerprint_sha256(snapshot) for snapshot in verified.snapshots.values()]
    if verified.merge is not None:
        held.append(verified.merge["fingerprint"])
    try:
        for expected in held:
            if expected is not None:
                verify_export_fingerprint(export, expected)
    except ExportError as error:
        raise Refused(str(error)) from None


def _holm_entries(result: AnalysisResult) -> dict[str, Any]:
    """The Holm decisions `analysis.json` holds: `holm`, every member's decision as its own family made it, and,
    only for several named families (S17), `holm_families`, each family's name, members, steps and equivalence
    decisions. One flat family gets no such key, so its analysis.json is the one it was before families were named.
    Only for declared equivalence families (S18), `equivalence_families`: each one's name, members and steps over
    their TOST p-values; a study that declares none keeps its analysis.json byte for byte. A sensitivity analysis
    (egress, the mount guard, both) holds the same entries of its own result beside its `left_out` and `contrasts`."""
    entries: dict[str, Any] = {"holm": result.holm}
    if result.holm_families:
        entries["holm_families"] = result.holm_families
    if result.equivalence_families:
        entries["equivalence_families"] = result.equivalence_families
    return entries


def _summary(analysis: StudyAnalysis) -> dict[str, Any]:
    """What `analysis.json` holds: the preregistration, the code, the core, each condition's planned runs and how they
    ended (C23), and each contrast with its pairs used and missing by cause, its treatment declaration (S10) and its
    Holm decision, with each named family's steps (S17) and each declared equivalence family's (S18). `exploratory_only`
    is true when the preregistration makes no confirmatory claim (S12): there is then no Holm decision, and every
    contrast is exploratory. A preregistration that declares its sensitivity reruns (S19) has them under
    `sensitivity_reruns`. An analysis that `--rescore` let score with other scorers than the run's has the digests of
    both under `rescore` (R17), and no other analysis has the key."""
    return (
        {
            "preregistration": dict(analysis.result.manifest),
            "exploratory_only": analysis.result.exploratory_only,
            "alpha": analysis.result.alpha,
            "code": {key: analysis.code.get(key) for key in ("commit", "tree_sha256", "dirty")},
            "core_version": analysis.core_version,
            "scorers": dict(analysis.scorers),
            "partial": analysis.export["partial"],
            "running_attempts": analysis.export["running_attempts"],
            "excluded_attempts": analysis.export["excluded_attempts"],
            "conditions": condition_accounting(analysis.export),
            "contrasts": analysis.result.contrasts,
            **_holm_entries(analysis.result),
        }
        | _descriptives_entry(analysis.result)
        | ({} if analysis.egress is None else {"egress": _egress_summary(analysis.egress)})
        | ({} if analysis.mount_guard is None else {"mount_guard": _mount_guard_summary(analysis.mount_guard)})
        | ({} if analysis.guards is None else {"guards": _guards_summary(analysis.guards)})
        | ({} if analysis.visibility is None else {"process_visibility": _visibility_summary(analysis.visibility)})
        | ({} if analysis.model_usage is None else {"model_usage": analysis.model_usage})
        | ({} if analysis.read_log is None else {"read_log": _read_log_summary(analysis.read_log)})
        | ({} if analysis.balance is None else {"balance": analysis.balance})
        | ({} if analysis.federation is None else {"federation": _federation_summary(analysis.federation)})
        | _declared_reruns_entry(analysis.study.prereg.sensitivity_reruns)
        | ({} if analysis.rescore is None else {"rescore": dict(analysis.rescore)})
    )


def _descriptives_entry(result: AnalysisResult) -> dict[str, Any]:
    """`descriptives` (S21): the one-arm estimates of an analysis that has no contrast, whose analysis.json would
    otherwise hold none of its numbers. An analysis with a contrast has no such key: its analysis.json is as it was."""
    return {} if result.contrasts or not result.descriptives else {"descriptives": result.descriptives}


def _declared_reruns_entry(declared: tuple[str, ...] | None) -> dict[str, Any]:
    """`sensitivity_reruns` (S19): the reruns the preregistration declares, which the analysis ran exactly; nothing for
    a preregistration that declares none, so its analysis.json is as it was."""
    return {} if declared is None else {"sensitivity_reruns": list(declared)}


def _egress_summary(egress: EgressAnalysis) -> dict[str, Any]:
    """What `analysis.json` holds of a batch checked for egress (#179): each analysed run's verdict (its flags, its
    log's state and reasons, its outside destinations by address and port, its static-scan hits) and the sensitivity
    analysis without the flagged runs (its Holm decisions and, as the primary analysis's, its named and equivalence
    families, S17 and S18), or why there is none; and the package indexes the campaign declared, when it did (O95)."""
    sensitivity = egress.sensitivity
    return {
        "counts": egress.counts(),
        "runs": [
            {
                "run_key": run.run_key,
                "attempt": run.attempt,
                "condition": run.condition,
                "flags": list(run.flags),
                "log": run.log,
                "unknown": list(run.unknown),
                "outside": [
                    {key: entry.get(key) for key in ("address", "port", "type", "attempts")} for entry in run.outside
                ],
                "scan": dict(run.scan),
            }
            for run in egress.runs
        ],
        "sensitivity": None
        if sensitivity is None
        else {"left_out": [run.run_key for run in egress.flagged], "contrasts": sensitivity.contrasts,
              **_holm_entries(sensitivity)},
        "sensitivity_refused": egress.refused,
    } | ({"package_indexes": list(egress.package_indexes)} if egress.package_indexes else {})  # fmt: skip


def _mount_guard_summary(guard: MountGuardAnalysis) -> dict[str, Any]:
    """What `analysis.json` holds of a batch whose mount was guarded (O60): each analysed run's verdict (its flags, its
    log's and its isolation's state and reasons, its accesses and tracers; `not_applicable` with its `data_path` for a
    run that had no mount) and the sensitivity analysis without the runs that are not clean, or why there is none."""
    sensitivity = guard.sensitivity
    return {
        "counts": guard.counts(),
        "runs": [
            {
                "run_key": run.run_key, "attempt": run.attempt, "condition": run.condition, "verdict": run.verdict,
                "flags": list(run.flags), "log": run.log, "unknown": list(run.unknown), "isolation": run.isolation,
                "unproven": list(run.unproven), "accesses": dict(run.accesses), "traced": run.traced,
                "data_path": run.not_applicable,  # `rest` or `none` for a run the guard does not apply to, else None
                "data_path_from": run.data_path_from,  # `record` or `campaign` for such a run, else None
            }
            for run in guard.runs
        ],
        "sensitivity": None
        if sensitivity is None
        else {"left_out": [run.run_key for run in guard.left_out], "contrasts": sensitivity.contrasts,
              **_holm_entries(sensitivity)},
        "sensitivity_refused": guard.refused,
    }  # fmt: skip


def _guards_summary(guards: GuardsAnalysis) -> dict[str, Any]:
    """What `analysis.json` holds of a batch checked by two or more guards (O60, O76): the guards that checked it, the
    runs any leaves out, overall and per condition, each run as each guard found it (None for a guard that did not
    check the batch), and the rerun without the left-out runs, or why there is none."""
    sensitivity = guards.sensitivity
    return {
        "guards": list(guards.guards),
        "counts": guards.counts(),
        "by_condition": guards.by_condition(),
        "runs": [
            {"run_key": run.run_key, "attempt": run.attempt, "condition": run.condition, "egress": run.egress,
             "mount": run.mount, "visibility": run.visibility, "left_out_by": run.by,
             **({"read_log": run.read_log} if READ_LOG in guards.guards else {})}
            for run in guards.runs
        ],
        "sensitivity": None
        if sensitivity is None
        else {"left_out": [run.run_key for run in guards.left_out], "contrasts": sensitivity.contrasts,
              **_holm_entries(sensitivity)},
        "sensitivity_refused": guards.refused,
    }  # fmt: skip


def _visibility_summary(seen: VisibilityAnalysis) -> dict[str, Any]:
    """What `analysis.json` holds of a batch watched for hidden processes (O56): each analysed run's verdict (its flags,
    its memory reading and why it is unknown, its hidden processes and cells killed for hidden memory, the watch's
    figures) and the sensitivity analysis without the runs that are not clean, or why there is none."""
    sensitivity = seen.sensitivity
    return {
        "counts": seen.counts(),
        "runs": [
            {
                "run_key": run.run_key, "attempt": run.attempt, "condition": run.condition, "verdict": run.verdict,
                "flags": list(run.flags), "memory": run.memory, "unknown": list(run.unknown),
                "hidden_process": run.hidden_process, "hidden_memory": run.hidden_memory, "figures": dict(run.figures),
            }
            for run in seen.runs
        ],
        "sensitivity": None
        if sensitivity is None
        else {"left_out": [run.run_key for run in seen.left_out], "contrasts": sensitivity.contrasts,
              **_holm_entries(sensitivity)},
        "sensitivity_refused": seen.refused,
    }  # fmt: skip


def _federation_summary(federation: FederationAnalysis) -> dict[str, Any]:
    """What `analysis.json` holds of the federation-effect rerun of a batch merged by run (C45): each adjusted outcome's
    fit, the outcomes left as they are and why, and the contrasts refit on the adjusted outcomes, or why there are
    none. The primary analysis's own entries are untouched by it."""
    sensitivity = federation.sensitivity
    return {
        "fits": [dataclasses.asdict(fit) for fit in federation.fits],
        "unadjusted": [{"outcome": outcome, "reason": reason} for outcome, reason in federation.unadjusted],
        "sensitivity": None
        if sensitivity is None
        else {"contrasts": sensitivity.contrasts, **_holm_entries(sensitivity)},
        "sensitivity_refused": federation.refused,
    }


def _read_log_summary(scanned: ReadLogAnalysis) -> dict[str, Any]:
    """What `analysis.json` holds of a batch whose records carry the `read_log` instrument (S20): the scan's version,
    each analysed run's verdict (its hits, by cell, kind and fixed name, never the cell's text) and the sensitivity
    analysis without the flagged runs, or why there is none."""
    sensitivity = scanned.sensitivity
    return {
        "scan_version": SCAN_VERSION,
        "counts": scanned.counts(),
        "runs": [
            {
                "run_key": run.run_key, "attempt": run.attempt, "condition": run.condition, "flagged": run.flagged,
                "kinds": list(run.kinds),
                "hits": [{"cell": h["cell"], "kind": h["kind"], "what": h["what"]} for h in run.scan["hits"]],
                "hits_cut": run.scan["hits_cut"],
            }
            for run in scanned.runs
        ],
        "sensitivity": None
        if sensitivity is None
        else {"left_out": [run.run_key for run in scanned.flagged], "contrasts": sensitivity.contrasts,
              **_holm_entries(sensitivity)},
        "sensitivity_refused": scanned.refused,
    }  # fmt: skip


def report_text(analysis: StudyAnalysis) -> str:
    """The Markdown report of an analysis (`expcore.report`)."""
    return render_report(
        analysis.result,
        analysis.export,
        study=analysis.study.name,
        code=analysis.code,
        core_version=analysis.core_version,
        scorers=analysis.scorers,
        rescore=analysis.rescore,
        interval_level=analysis.study.prereg.bootstrap.ci_level,
        egress=analysis.egress,
        mount_guard=analysis.mount_guard,
        guards=analysis.guards,
        visibility=analysis.visibility,
        model_usage=analysis.model_usage,
        read_log=analysis.read_log,
        balance=analysis.balance,
        federation=analysis.federation,
    )


def output_bytes(analysis: StudyAnalysis) -> dict[str, bytes]:
    """The bytes of every file `analyze` and `report` write to out/, by file name, in OUTPUT_FILES order."""
    texts = {
        EXPORT_FILE: export_text(analysis.export),
        SCORES_FILE: _json_text(analysis.scores),
        ANALYSIS_FILE: _json_text(_summary(analysis)),
        REPORT_FILE: report_text(analysis),
    }
    return {name: texts[name].encode("utf-8") for name in OUTPUT_FILES}


def write_analysis(analysis: StudyAnalysis) -> list[Path]:
    """Write the export, the scores and the analysis to out/, each atomically and owner-only; return the files."""
    out, made = out_dir(analysis.study), output_bytes(analysis)
    written = [out / name for name in (EXPORT_FILE, SCORES_FILE, ANALYSIS_FILE)]
    for path in written:
        _write_text(path, made[path.name].decode("utf-8"))
    return written


def write_report(analysis: StudyAnalysis) -> Path:
    """Write out/report.md and return it."""
    target = out_dir(analysis.study) / REPORT_FILE
    target.write_text(report_text(analysis), encoding="utf-8")
    return target


def regenerate(
    path: str | os.PathLike[str],
    *,
    allow_dirty: bool = False,
    partial: bool = False,
    stamped: bool = False,
    allow_rescore: bool = False,
    honour_shipped_rescore: bool = False,
) -> list[str]:
    """Derive every output anew from the records and compare it byte for byte with the file in out/; write nothing.

    Returns one line per output that is missing or differs, empty when all four match. The refusals of
    `analyse_study` (no current check, records changed since) are raised as they are. `allow_rescore` is as for
    `analyse_study`: outputs written by a re-score derive only with it. `honour_shipped_rescore` is what a package's
    build and check pass: out/analysis.json is read once and its `rescore` entry, if it has one, is given to the
    analysis as `shipped_rescore`, so a batch re-scored at `analyze` derives what was written with no flag; the bytes
    compared with the derived ones are those same bytes, and a store with no such entry is refused as ever.
    """
    study = load_study(path)
    out, problems = out_dir(study), []
    held_analysis = _held(out / ANALYSIS_FILE)
    shipped = rescore_entry(held_analysis) if honour_shipped_rescore else None
    with study_kinds(study.kinds):
        analysis = _analyse_loaded(study, allow_dirty, None, partial, stamped, allow_rescore, shipped)
    for name, made in output_bytes(analysis).items():
        held = held_analysis if name == ANALYSIS_FILE else _held(out / name)
        if held is None:
            problems.append(f"{name}: missing")
        elif held != made:
            why = _export_difference(analysis.export, held) if name == EXPORT_FILE else None
            problems.append(f"{name}: {why or 'differs from what the records give'}")
    return problems


def _held(target: Path) -> bytes | None:
    """The bytes of a file in out/, or None when there is none."""
    return target.read_bytes() if target.is_file() else None


def _export_difference(derived: Mapping[str, Any], held: bytes) -> str | None:
    """Say how a saved export that differs from the derived one differs in the campaign fingerprint, if it does: it is
    of another campaign (or its entry is not the hash of its fingerprint), or it records none (an export from before the
    key, which is read as it was and only said so, C36). None when the fingerprint is not what differs."""
    try:
        saved = json.loads(held)
    except ValueError:
        return None
    if not isinstance(saved, dict):
        return None
    expected = derived.get(EXPORT_FINGERPRINT)
    try:
        said = verify_export_fingerprint(saved, None if expected is None else expected["sha256"])
    except ExportError as error:
        return str(error)
    return f"differs from what the records give ({NOT_RECORDED})" if said == NOT_RECORDED and expected else None
