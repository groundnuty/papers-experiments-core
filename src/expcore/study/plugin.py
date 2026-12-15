# Provenance: new
"""The study's plugin module: how the core finds the executor, the scorers and the platform's probes.

study.toml names one Python file (`[study] plugin`). The core loads it and calls its `build` function with a
`StudyContext`; `build` returns a `StudyPlugin`:

    def build(context: StudyContext) -> StudyPlugin: ...

The module is the study's own code and lives in the study directory, so the code identity covers it. It may import
modules beside it relatively (`from .scoring import Scorer`), each a file `[study] code` lists. Nothing in the core
imports a study by name.

A study whose `build` needs its platform may also define `build_analysis(context) -> StudyPlugin`, which gives the
analysis the scorers alone (`study.analysis_plugin`). `load_plugin`, the run's loader, never looks for it.
"""

import datetime as dt
import hashlib
import importlib.util
import json
import os
import sys
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from types import ModuleType
from typing import Any

from expcore.campaign.attempt import RunAdmission
from expcore.campaign.defect_log import write_failure
from expcore.campaign.executor import BackendFactory, RunExecutor
from expcore.campaign.factors import DATA_PATH_FACTOR
from expcore.campaign.healthgate import ContextHealthCheck, HealthCheck
from expcore.campaign.lease import ResourceProbe
from expcore.campaign.reset_settings import checked as checked_settings
from expcore.config.loading import ConfigError, Section
from expcore.config.models import ModelTable, not_built_by_core
from expcore.plugin import ToolSpec
from expcore.provenance.codestamp import covered_files
from expcore.provenance.environment import EnvironmentUnknown, closure
from expcore.records.build import redactor_for
from expcore.records.rescore import Scorer, SideFileScorer, scorer_name, scorer_version
from expcore.records.schema import RecordError
from expcore.study.config import DATA_PATH_FACTOR_KEY, OUT_DIR, STUDY_FILE, StudyConfig, StudyIdentity
from expcore.study.plugin_import import (
    PLUGIN_MODULE_PREFIX,
    Locator,
    SourceOnlyLoader,
    forget,
    in_package,
    resolved,
    watching,
)

BUILD = "build"


@dataclass(frozen=True)
class StudyContext:
    """What the core hands the plugin's `build`: the loaded study and the code identity every record will carry.

    `code` is computed once by the core, from the study directory and `StudyConfig.scope`; the plugin passes it to
    `record_run` unchanged and never computes it.
    """

    study: StudyConfig
    code: Mapping[str, Any]


@dataclass(frozen=True)
class StudyPlugin:
    """What a study supplies.

    - `executor`: runs one attempt and returns its record (`campaign.executor.RunExecutor`).
    - `scorers`: pure functions of a record (`records.rescore.Scorer`), or of a record and its side files, handed over
      verified, for one that declares a `side_files` parameter (`records.rescore.SideFileScorer`); their names must
      differ.
    - `prompts`, `tools`: for each condition, the SHA-256 of its prompt template and of its tool manifest
      (`tools_sha256`); they go into the campaign fingerprint, so a resume cannot change either unnoticed.
    - `health`: the platform's quick look at whether runs can start; None when it has no such check. A platform whose
      `admission` declares that it needs one (`campaign.health_required`; the Onedata layer's does with `[faults]`)
      refuses a campaign without it, when the scheduler is built.
    - `probe`, `lease_group`, `lease_keys`: the platform's resources. `lease_group` maps a run's factor values to the
      group of leases it needs (None: no lease) and `lease_keys` the keys of a group; `probe` answers for holders and
      resources. Leave them out for a study that shares nothing.
    - `admission`: the platform's hold on a resource every run shares (`campaign.attempt.RunAdmission`): entered before
      an attempt starts and left after its post-run check, so the check sees what the run left; None when it has none.
      It may also have a method `declared_deferral_s()` answering the longest the platform's health check may stay
      deferred (a `DeferralBound` or None, read from the platform's settings), which the core holds `health` to: a
      health check that exposes no `max_deferral_s`, or a smaller bound, is refused when the campaign starts. The core
      also reads the declaration itself, from the platform's own configuration through the module `[study] platforms`
      names (`study.platform_deferral`), so wrapping `admission` hides nothing, and it refuses a study whose build ran a
      platform's loader for a module `[study] platforms` does not list (`config.platform_loads`), so hiding both
      declarations and listing nothing hides nothing either.
    - `platform`: the platform's settings that make two starts one experiment, as plain data without a secret (the
      Onedata layer's `PlatformConfig.fingerprint()`: every declared setting that shapes a run, such as the TLS mode
      and CA bundle hash, the spaces, the token lifetime, the sandbox's images, limits and data paths, the tool
      server's commit and conditions, placement and the fault injector's targets and bounds, and nothing that is one
      federation's own, so two federations of one template give one). They go into the campaign fingerprint, so a
      resume under another is refused. Leave it empty for a study without a platform.
    - `platform_legacy`: an earlier form of `platform` that a store may have recorded for these same settings, or None
      (the Onedata layer's `PlatformConfig.legacy_fingerprint()`: each space by its Onezone id, as before a space could
      declare its data). A store whose recorded fingerprint is this campaign's with `platform` in that form resumes
      under the fingerprint it recorded, unchanged; nothing else accepts it, and a merge compares the shards'
      recorded fingerprints as they are, so a store of the earlier form never merges with one of the later (C06).
    - `data_path_factor`: the name of the factor the platform reads a run's data path by (the Onedata layer's
      `SandboxPlatform.data_path_factor`, which a study passes from `StudyConfig.data_path_factor` when it builds the
      platform); None for a platform that says nothing, read as the default `data_path`. The campaign refuses to start
      when it is not the name `[study] data_path_factor` gives the study (`check_data_path_factor`, O75), so a platform
      built without the name its study declares is never left to read the default.
    - `reset_settings`: the platform's settings that change how it does its work and not what an agent sees, and so are
      in no fingerprint, after its defaults (the Onedata layer's `Placement.reset_settings()`): a flat mapping
      of names to text, numbers, booleans or None, without a secret or a name that identifies a machine, since it
      travels with the export. The core records it at the first start and compares it at every resume; a resume
      under other values is never refused, and says which keys changed, with their old and new values, in the log,
      in an event of the store and in the report (`campaign.reset_settings`, C35). Empty: nothing is recorded.
    - `backend_factory`: builds the backend of every model, for admission and for each run, in place of the core's
      `default_backend_factory`; None keeps the core's. A model whose backend the core does not build
      (`config.models.BACKENDS`) needs one, and the factory decides which models it serves: it hands the others to
      `default_backend_factory`. It must have a `version` attribute, a non-empty string: the factory's name and version
      go into the campaign fingerprint, so a resume under another factory or version is refused (C06). Code in the
      study directory is covered by the code identity as well; the version speaks for a factory in an installed package,
      and must then be that package's installed version (`factory_version.check_factory_version`).
    - `environment_identity`: for a campaign run as shards on several hosts (#154), what the shard ran against: a
      function that returns names mapped to SHA-256 hex digests (the platform's configuration, the layout of its
      federation, each space's verified ingest manifest). The core calls it once, when a shard starts, never in an
      unsharded campaign, checks its form (`campaign.shard.check_identity`) and keeps the result with the shard; a
      resume of the shard under another identity is refused, and a merge refuses shards whose identities differ (C29).
      Names and digests only: no host name, path or label that identifies a machine. None: an empty identity.
    """

    executor: RunExecutor
    scorers: Sequence[Scorer | SideFileScorer]
    prompts: Mapping[str, str]
    tools: Mapping[str, str]
    health: HealthCheck | ContextHealthCheck | None = None
    probe: ResourceProbe | None = None
    lease_group: Callable[[Mapping[str, Any]], str | None] = lambda factors: None
    lease_keys: Callable[[str], Sequence[str]] = lambda group: ()
    admission: RunAdmission | None = None
    platform: Mapping[str, Any] = field(default_factory=dict)
    backend_factory: BackendFactory | None = None
    environment_identity: Callable[[], Mapping[str, str]] | None = None
    reset_settings: Mapping[str, Any] = field(default_factory=dict)  # last, so positional callers keep their order
    platform_legacy: Mapping[str, Any] | None = None  # after it, for the same reason
    data_path_factor: str | None = None  # after it, for the same reason

    def scorer_digest(self) -> str:
        """The SHA-256 of the scorers' names and versions, for the campaign fingerprint."""
        return scorers_digest(self.scorers)

    def backend_factory_identity(self) -> dict[str, str] | None:
        """The factory's name and version for the campaign fingerprint; None when the plugin supplies no factory.

        The name is qualified by its module, except that a factory in the plugin file goes by its name alone, and one in
        a module beside the plugin by that module's name below the plugin's: a plugin's module name holds the path of
        the study directory, and moving a study is not another experiment.
        """
        factory = self.backend_factory
        if factory is None:
            return None
        module, qualname = factory_name(factory)
        head, _, below = module.partition(".")
        if head.startswith(PLUGIN_MODULE_PREFIX):
            name = f"{below}.{qualname}" if below else qualname
        else:
            name = f"{module}.{qualname}"
        return {"name": name, "version": factory.version}


def scorers_digest(scorers: Iterable[Any]) -> str:
    """The SHA-256 of scorers' names and versions: what the campaign fingerprint records as `scorer_digest`."""
    entries = sorted([scorer_name(s), scorer_version(s)] for s in scorers)
    return hashlib.sha256(json.dumps(entries, separators=(",", ":")).encode("utf-8")).hexdigest()


def factory_name(factory: Any) -> tuple[str, str]:
    """The module and qualified name of a factory, or of its class when it is a callable instance."""
    named = factory if hasattr(factory, "__qualname__") else type(factory)
    return str(named.__module__), str(named.__qualname__)


def tools_sha256(specs: Sequence[ToolSpec]) -> str:
    """The SHA-256 of a tool set: each tool's name, description, schema and terminal flag, in name order."""
    entries = sorted(
        [{"name": s.name, "description": s.description, "input_schema": s.input_schema, "terminal": s.terminal}
         for s in specs],
        key=lambda entry: entry["name"],
    )  # fmt: skip
    return hashlib.sha256(json.dumps(entries, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def import_plugin_module(
    study: StudyConfig | StudyIdentity,
    *,
    error_text: bool = True,
    models: ModelTable | None = None,
    log_root: Path | None = None,
) -> ModuleType:
    """Import the study's plugin module from its file, running its top level, and return it; ConfigError if it cannot.

    The plugin is imported as a package whose path is its own directory, under a name made from a hash of its path, so
    it imports a module beside it relatively (`from .scoring import Scorer`), and two studies' modules of one name never
    meet. Every import compiles the files anew from their source, after dropping every module an earlier import of the
    study left (`plugin_import`). Every file of the study directory whose code runs must be a module of the package and
    a file `[study] code` lists (`check_plugin_modules`).

    `build` is not called, so no model or key is read. What the module registers when imported, the native parser of a
    backend of the study's own, is then there for a step that needs nothing else of the plugin: the replay check. That
    step passes `error_text=False`, so a refusal names the file and the exception's type and never its text, which can
    hold a credential. Otherwise the text is shown redacted as a record is, with the secrets of the environment, the
    registered ones and the keys of `models` (the value of each `key_env`, the contents of each `key_file`); a value
    too short to redact everywhere is redacted where it stands as a token of its own, so it cannot wipe the rest of
    the diagnostic; and with `log_root` (a study's `out/`) the redacted
    traceback goes to the harness-error log there, which the message names.
    """
    file = study.plugin_file
    module_name = f"{PLUGIN_MODULE_PREFIX}{hashlib.sha256(str(file).encode()).hexdigest()[:12]}"
    loader = SourceOnlyLoader(module_name, str(file))
    spec = importlib.util.spec_from_file_location(
        module_name, file, loader=loader, submodule_search_locations=[str(file.parent)]
    )
    if spec is None or spec.loader is None:
        raise ConfigError(f"{file}: cannot be loaded as a Python module")
    _forget(study, module_name)
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module  # dataclasses and pickling look the module up by name
    try:
        with watching() as ran:
            spec.loader.exec_module(module)
    except Exception as error:
        _forget(study, module_name)
        hint = _beside_hint(file, error)
        if not error_text:
            raise ConfigError(f"{file}: failed on import ({type(error).__name__}){hint}") from None
        redactor = partial(redactor_for, None, models=models, short_tokens=True)
        text = redactor().with_lines().text(str(error))
        message = f"{file}: failed on import ({type(error).__name__}: {text}){hint}"
        if log_root is not None:
            stamp = dt.datetime.now(dt.UTC).isoformat(timespec="seconds").replace("+00:00", "Z")
            title = f"importing {file.name}: {type(error).__name__}"
            logged = write_failure(log_root, error, title=title, stamp=stamp, redactor=redactor)
            message += f"; its traceback, redacted, is in {logged}"
        raise ConfigError(message) from error
    check_plugin_modules(study, module, ran)
    return module


def _where(study: StudyConfig | StudyIdentity) -> tuple[str, frozenset[str], frozenset[str]]:
    """The study directory, resolved, the directories the code identity never enters, and the distributions the
    environment record covers (their names only: no source is read). A required distribution that is not installed
    is refused here, by name, so it is never mistaken for uncovered study code."""
    try:
        recorded = frozenset(closure(getattr(study, "requires", ())))
    except EnvironmentUnknown as error:  # the real cause, before any file is refused as uncovered for want of it
        raise ConfigError(f"{study.root / 'study.toml'}: [study] requires: {error}") from None
    return os.path.realpath(study.root), frozenset(study.scope.skip_dirs), recorded


def _forget(study: StudyConfig | StudyIdentity, module_name: str) -> None:
    """Drop the plugin's package and every module whose file lies in the study directory, so none is served again."""
    forget(module_name, *_where(study))


def _beside_hint(file: Path, error: Exception) -> str:
    """The fix for an absolute import of a module that lies beside the plugin; empty for any other error.

    It names a file of the study, never the exception's text, so the replay check may show it too.
    """
    name = getattr(error, "name", None) if isinstance(error, ModuleNotFoundError) else None
    if not isinstance(name, str) or "." in name:
        return ""
    if not ((file.parent / f"{name}.py").is_file() or (file.parent / name).is_dir()):
        return ""
    return (
        f"; {name!r} is a module beside the plugin: import it relatively (from .{name} import ...) and list its file "
        "in [study] code"
    )


def check_plugin_modules(study: StudyConfig | StudyIdentity, module: ModuleType, ran: Iterable[str] = ()) -> None:
    """Refuse code of the study directory that the code identity does not vouch for, and forget the study's modules.

    The files are found by location (`plugin_import`): every module in `sys.modules` whose file lies in the study
    directory, and every file whose code ran (`ran`, from `plugin_import.watching`). Each must be a file `[study] code`
    covers, or a change to it would leave the identity, and so the replay check's and the package's claims about the
    code, as they were. Each must also be a module of the plugin's package: one found through the module search path or
    loaded by path is cached under a name another study could be served, or runs from cached bytecode.
    """
    root, skip_dirs, recorded = _where(study)
    package = module.__name__
    locator = Locator(root, skip_dirs, recorded)
    modules = locator.modules(package)
    own = {code.path for name, code in modules.items() if in_package(name, package)}
    elsewhere = {code.path: name for name, code in sorted(modules.items()) if not in_package(name, package)}
    found = {code.path: code for code in modules.values()}
    for file in ran:
        if resolved(file) not in found and (code := locator.locate(file)) is not None:
            found[code.path] = code
    listed = [os.path.join(root, name) for name in covered_files(root, study.scope)]
    covered = {resolved(file) for file in listed} | {os.path.realpath(file) for file in listed}  # links either side
    section = Section({}, Path(root) / STUDY_FILE, "[study]")
    ordered = sorted(found.values(), key=lambda code: code.relative)
    for code in ordered:
        if code.path not in covered and os.path.realpath(code.path) not in covered:
            _forget(study, package)
            raise section.fail(
                "code",
                f"does not list {code.relative!r}, whose code runs when the plugin is loaded; list every file of the "
                "study directory the plugin runs in [study] code, so the code identity covers the code that runs",
            )
    for code in ordered:
        if code.path not in own:
            _forget(study, package)
            shown = f" (as {elsewhere[code.path]!r})" if code.path in elsewhere else ""
            raise section.fail(
                None,
                f"{code.relative!r} runs from the study directory outside the plugin's package{shown}; "
                f"{_relative_import(study, code.path)}, so it is compiled from the source the code identity hashed and "
                "no other study can be served it",
            )


def _relative_import(study: StudyConfig | StudyIdentity, path: str) -> str:
    """How the plugin imports a file relatively, by the file's path from the plugin's own directory."""
    home = os.path.realpath(study.plugin_file.parent)
    if not path.startswith(home + os.sep):
        return "move it into the plugin's directory and import it relatively from the plugin"
    stem = Path(os.path.relpath(path, home)).with_suffix("").as_posix().replace("/", ".").removesuffix(".__init__")
    return f"import it relatively from the plugin (from .{stem} import ...)"


def load_plugin(context: StudyContext) -> StudyPlugin:
    """Import the study's plugin module from its file and call its `build`; raise ConfigError when it cannot serve.

    This is the run's loader: every start, resume and shard of a campaign builds its plugin here, and nothing here ever
    looks for `build_analysis` (`analysis_plugin`, which only the analysis calls).
    """
    return call_builder(context, import_for_build(context), BUILD)


def import_for_build(context: StudyContext) -> ModuleType:
    """Import the study's plugin module as a build imports it: the study's models redact a failure's text, and the
    traceback of one goes to the study's `out/`."""
    return import_plugin_module(context.study, models=context.study.models, log_root=context.study.root / OUT_DIR)


def call_builder(context: StudyContext, module: ModuleType, name: str, *, scorers_only: bool = False) -> StudyPlugin:
    """Call the function `name` of the imported plugin module with the context and return the `StudyPlugin` it gives,
    after the same refusals for each builder: not a function, a file of the study run outside its covered code, and not
    a `StudyPlugin`. The plugin is then checked against the study (`_check`), or, with `scorers_only`, for its
    scorers alone (`check_scorers`), as an analysis, which reads nothing else of it, needs."""
    file = context.study.plugin_file
    builder = getattr(module, name, None)
    if not callable(builder):
        raise ConfigError(f"{file}: must define a function {name}(context) that returns a StudyPlugin")
    with watching() as ran:
        plugin = builder(context)
    check_plugin_modules(context.study, module, ran)  # again: the builder may import or run a file of the study too
    if not isinstance(plugin, StudyPlugin):
        raise ConfigError(f"{file}: {name}(context) returned {type(plugin).__name__}, not a StudyPlugin")
    if scorers_only:
        check_scorers(file, plugin)
    else:
        _check(file, context.study, plugin)
    return plugin


def check_scorers(file: Any, plugin: StudyPlugin) -> None:
    """Refuse a plugin with no scorer, or with two of one name: the one thing every use of a plugin needs of it."""
    try:
        names = [scorer_name(s) for s in plugin.scorers]
    except RecordError as error:  # a scorer object with no `name`: say so at load, not as a traceback (#580)
        raise ConfigError(
            f"{file}: {error}: give a scorer object a `name` attribute (a plain function is named by its own name)"
        ) from None
    if not names or len(set(names)) != len(names):
        raise ConfigError(f"{file}: the plugin needs at least one scorer, and their names must differ: {names}")


def _check(file: Any, study: StudyConfig, plugin: StudyPlugin) -> None:
    """Refuse a plugin that does not cover the study: no scorer or one twice (`check_scorers`), a condition without a
    prompt or tool hash, a model whose backend nothing can build."""
    check_scorers(file, plugin)
    if not callable(plugin.executor):  # None would load and make every attempt a harness error (#580)
        kind = type(plugin.executor).__name__
        raise ConfigError(
            f"{file}: the plugin's executor must be a RunExecutor, an object called with each RunRequest, not a {kind}"
        )
    for label, hashes in (("prompts", plugin.prompts), ("tools", plugin.tools)):
        missing = [c for c in study.schema.conditions if c not in hashes]
        if missing:
            raise ConfigError(f"{file}: the plugin's {label} has no entry for condition {missing[0]!r}")
    if not isinstance(plugin.platform, Mapping):
        kind = type(plugin.platform).__name__
        raise ConfigError(f"{file}: the plugin's platform must be a mapping of plain data, not a {kind}")
    factor = plugin.data_path_factor
    if factor is not None and (not isinstance(factor, str) or not factor.strip()):
        raise ConfigError(
            f"{file}: the plugin's data_path_factor must be the name of a factor, or None, not {factor!r}"
        )
    if plugin.platform_legacy is not None and not isinstance(plugin.platform_legacy, Mapping):
        kind = type(plugin.platform_legacy).__name__
        raise ConfigError(f"{file}: the plugin's platform_legacy must be a mapping of plain data or None, not a {kind}")
    if not isinstance(plugin.reset_settings, Mapping):
        kind = type(plugin.reset_settings).__name__
        raise ConfigError(f"{file}: the plugin's reset_settings must be a mapping of plain data, not a {kind}")
    try:
        checked_settings(plugin.reset_settings)
    except ValueError as error:
        raise ConfigError(f"{file}: the plugin's reset_settings: {error}") from None
    if plugin.environment_identity is not None and not callable(plugin.environment_identity):
        kind = type(plugin.environment_identity).__name__
        raise ConfigError(
            f"{file}: the plugin's environment_identity must be a function returning a mapping, not a {kind}"
        )
    if plugin.backend_factory is None:
        _check_backends(study)
    else:
        version = getattr(plugin.backend_factory, "version", None)
        if not isinstance(version, str) or not version.strip():
            raise ConfigError(
                f"{file}: the plugin's backend_factory needs a 'version' attribute, a non-empty string, for the "
                "campaign fingerprint; change it whenever the factory's behaviour changes"
            )


def check_data_path_factor(study: StudyConfig, plugin: StudyPlugin) -> None:
    """Refuse a campaign whose platform reads a run's data path by another factor than the study names, naming both.

    The study names its data-path factor in `[study] data_path_factor` (`data_path` unset), and the plugin says which
    one its platform reads (`StudyPlugin.data_path_factor`, None: the default). The platform maps the level of that
    factor to a mount, a REST path or none, so one built without the name its study declares would read the default,
    or a factor that is not the study's data path, and give a run the wrong sandbox; this refuses it before any run.
    It holds at a campaign's start only: analysis builds no platform (O75).
    """
    study_name = study.data_path_factor
    platform_name = DATA_PATH_FACTOR if plugin.data_path_factor is None else plugin.data_path_factor
    if platform_name != study_name:
        where = Section({}, study.root / STUDY_FILE, "[study]")
        how = "set" if study_name != DATA_PATH_FACTOR else "the default"
        build = f"data_path_factor={study_name!r}"
        raise where.fail(
            DATA_PATH_FACTOR_KEY,
            f"names {study_name!r} as the study's data-path factor ({how}), and the plugin's platform reads a run's "
            f"data path by {platform_name!r}: build the platform with `{build}` "
            "(`SandboxPlatform(..., data_path_factor=context.study.data_path_factor)`) and pass "
            "`StudyPlugin(..., data_path_factor=platform.data_path_factor)`, or make the two names one",
        )


def _check_backends(study: StudyConfig) -> None:
    """Without a factory of the plugin's, every model of the table must name a backend the core builds."""
    for key in study.models:
        spec = study.models.resolve(key)
        if not spec.core_backend:
            raise Section({}, study.models.source, f"[models.{key}]").fail("backend", not_built_by_core(spec.backend))
