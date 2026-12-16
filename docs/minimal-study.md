# What a minimal study needs

A study supplies a directory of configuration files and one Python plugin file. This page lists what each of them must contain and what it may leave out. The example study (`examples/tiny_study`) is the complete template, and this page says which of its parts can go. Section 1 covers the plugin, section 2 the configuration files and their keys, and section 3 the smallest study that runs, with the four commands that run it.

## How to read the tables

A "Required?" cell says whether a part may be left out. A "Gate" names the step that refuses a missing or wrong value. The steps run in this order, so a refusal at an early step hides every later one:

1. `load_study` reads the files. A `ConfigError` names the file and the key.
2. `check_study` holds the loaded configuration to the loader's rules as a whole, before any store, lease or code identity is touched.
3. The code identity: `require_known`, then `require_core` (section 3.1).
4. `platform_deferrals` reads the deferral that each module listed in `[study] platforms` declares from its configuration.
5. `build`, which the pipeline calls when it imports the plugin. The `StudyPlugin` dataclass constructor raises a `TypeError` for a missing required field.
6. `expcore.study.plugin._check`, on what `build` returned.
7. `check_data_path_factor`, then `require_declared` (the `platform_fingerprints` set).
8. The campaign fingerprint, built at `run`: the hex rule for `prompts` and `tools`, and `check_factory_version`.
9. The `Scheduler` constructor.
10. `Scheduler.open`.
11. `analyze`.

## 1. Plugin members

`[study] plugin` names one Python file. The core imports it and calls its `build` function with a `StudyContext`, which has two fields: `study` (the loaded `StudyConfig`) and `code` (the code identity, which the executor hands to `record_run` unchanged). `build` returns a `StudyPlugin`.

The table lists the two functions the plugin file defines, the fifteen fields of `expcore.study.plugin.StudyPlugin`, and four names that are often listed with them but are not fields (marked "not a `StudyPlugin` field"). Four fields have no default; eleven do.

| Member | Required? | Default when left out | What it is for |
|---|---|---|---|
| `build(context) -> StudyPlugin` (function) | Required. Gate: `call_builder` raises `ConfigError` for a missing or non-callable `build` ("must define a function build(context)") and for a return value that is not a `StudyPlugin` instance. | none | Returns the plugin. `run` calls it on every start, resume and shard. `analyze`, `report` and `package-check` call it too, unless the module defines `build_analysis`, so `build` must also work where the platform is not available (`analysis_plugin.load_analysis_plugin`). |
| `build_analysis(context) -> StudyPlugin` (function) | Optional. | The analysis uses `build`. | A plugin for the analysis only: just its `scorers` are read and checked (`check_scorers`), so `executor=None, prompts={}, tools={}` is accepted. The scorers' names and versions must give the digest the campaign ran with (`StudyPlugin.scorer_digest`), else `analyze` refuses unless `--rescore` is passed. |
| `executor` (`StudyPlugin.executor`) | Required. Gate: the dataclass `TypeError`, raised inside `build`; a value that is not callable (`None`, for one) is refused by `_check`, `ConfigError`. | none | A `RunExecutor`: an async callable `(RunRequest) -> RunRecord` that runs one attempt (section 1.1). |
| `scorers` (`StudyPlugin.scorers`) | Required: at least one, names distinct. Gate: `check_scorers`, `ConfigError`, for an empty list and for a repeated name. The same check runs for `build_analysis`. | none | Pure functions of a record: an object with a `score(record)` method and a `name` attribute, or a plain function. A plain function may omit the name (it falls back to `__name__`); an object may not. `version` is optional for both and falls back to the SHA-256 of the file that defines the scorer (`rescore.scorer_name`, `rescore.scorer_version`). A scorer with a `side_files` parameter also receives the record's verified side files. The result must hold an `outcomes` mapping of names to a number or `None`, else `analyze` refuses (`pipeline._outcomes_of`); `{"outcomes": {...}}` alone is enough. |
| `prompts` (`StudyPlugin.prompts`) | Required, one entry per condition of `study.toml`. Gates: the dataclass `TypeError`; `_check` names the first condition with no entry; a value that is not a 64-character lower-case hex digest is refused when the campaign fingerprint is built, at `run`. | none | Per condition, the SHA-256 of its prompt template. Goes into the campaign fingerprint so a resume cannot change the prompt unnoticed. The core never checks that the hash matches a prompt. |
| `tools` (`StudyPlugin.tools`) | Required, one entry per condition. The same gates as `prompts`. | none | Per condition, the SHA-256 of its tool manifest (`tools_sha256(specs)`). Goes into the fingerprint. |
| `health` (`StudyPlugin.health`) | Optional. Conditional: required when `admission` declares `requires_health_check`; the scheduler refuses the campaign when it is built (`campaign.health_required`). | `None`: no health check. | The platform's quick look at whether runs can start: a callable returning `Health(ok, detail)`, optionally taking a `context` parameter, optionally with `max_deferral_s()`. Run before and after every attempt (the same callable), and by the dispatcher while the gate is closed (`campaign.healthgate`). A failed post-run check sets the attempt aside. |
| `probe` (`StudyPlugin.probe`) | Optional. | `None`: no lease pool, so no lease is taken. `lease_group` and `lease_keys` do nothing without it, because the pipeline builds the pool only for a non-`None` probe (`pipeline._build`). | A `ResourceProbe`: `holder_gone(owner) -> bool \| None` and `resource_gone(key, note) -> bool`; answers for the holders and resources of the leases. |
| `lease_group` (`StudyPlugin.lease_group`) | Optional; read only if `probe` is given. | `lambda factors: None`: no lease for any run. | Maps a run's factor values to the name of the lease group it needs, or `None`. |
| `lease_keys` (`StudyPlugin.lease_keys`) | Optional; read only if `probe` is given. | `lambda group: ()`: no keys. | Maps a lease group to the keys (slots) in it. |
| `admission` (`StudyPlugin.admission`) | Optional. Conditional: required when any condition sets `exclusive = true`; `Scheduler.__init__` refuses otherwise. | `None`: nothing is held around a run. | The platform's hold on a resource every run shares: a callable of four positional arguments (a tuple of strings, a mapping of strings, a `threading.Event`, a bool) returning a context manager that yields `"shared"` or `"exclusive"`; entered before an attempt and left after its post-run check (`campaign.attempt.RunAdmission`). May expose `declared_deferral_s()`. |
| `platform` (`StudyPlugin.platform`) | Optional. Gate: `_check` requires a `Mapping`. | `{}` | Plain data, no secret, for the settings that make two starts one experiment. Goes into the campaign fingerprint. With `platform_fingerprints` in `campaign.toml` the fingerprint holds that declared set instead, and a start on a platform outside it is refused (`study.declared_platforms`). |
| `backend_factory` (`StudyPlugin.backend_factory`) | Optional. Conditional: required when a model's `backend` is not `openai_compat`, `anthropic` or `stub`; the model is refused as "a backend the core does not build". When given it needs a non-empty string attribute `version`, else `ConfigError`. A factory from an installed package must declare that distribution's installed version; one defined in a file that `[study] code` covers may declare any non-empty string; one that nothing owns and the code identity does not cover is refused (`factory_version.check_factory_version`). | `None`: the core's `default_backend_factory` builds every backend. | Builds the backend of every model, for admission and for each run. Its qualified name and `version` go into the fingerprint. |
| `environment_identity` (`StudyPlugin.environment_identity`) | Optional. Gate: `_check` requires a callable if given. | `None`: an empty identity. | For a campaign run as shards, selections or leases: a function returning names mapped to 64-hex digests. Called once at the start of such a run, never in an unsharded campaign (`pipeline._identity_of`); a resume of the shard under another identity is refused. |
| `reset_settings` (`StudyPlugin.reset_settings`) | Optional. Gate: `_check`, through `reset_settings.checked`. | `{}`: nothing is recorded. | Settings that change how a platform works and not what an agent sees, in no fingerprint: a flat mapping of text names to text, int, bool, finite float or `None`. Recorded at the first start and compared at each resume; a change is logged, never refused. |
| `platform_legacy` (`StudyPlugin.platform_legacy`) | Optional. Gate: `_check`: a `Mapping` or `None`. | `None` | An earlier form of `platform` that an existing store may have recorded; lets such a store resume. |
| `data_path_factor` (`StudyPlugin.data_path_factor`) | Optional. Conditional: must equal `[study] data_path_factor` (default `data_path`) at the start of `run`; if the study key names another factor and the plugin passes nothing, `run` refuses, naming both. | `None`, read as `data_path` | Which factor the platform reads a run's data path by. |
| `instruments` (not a `StudyPlugin` field) | Optional. | none | The executor's own: it builds `Instrument`s (attribute `namespace`, `start(identity)`, `finish() -> dict`) and runs them around `record_run` with `expcore.records.instruments.start_instruments` and `finish_instruments`. A scorer reads a snapshot at `record.instruments[namespace]`. Without the instruments, the example's `served` outcome is `null` in every score. |
| `declare_secrets` (not a `StudyPlugin` field) | Optional. | none | A method of the request the executor receives: `RunRequest.declare_secrets(secrets=(), secret_env=(), environ=None)`, called first in the executor, before instruments start. Nothing breaks without it, but only a call lets the diagnostic of a failed instrument start appear in the export and the report; without one it is withheld. |
| `health_kind` (not a `StudyPlugin` field) | Optional. | `"sandbox"` (`SchedulerConfig.health_kind`) | A `[scheduler]` key of `campaign.toml`: the infrastructure kind a failed health check is charged as. Must be a known kind and not the declared treatment of any condition (`SchedulerConfig.check_kinds`). The core's kinds are `expcore.errors.CORE_KINDS`: `endpoint`, `key_rejected`, `sandbox`, `knowledge`, `unattributed_kill`, `ceiling`, `tool_plane_integrity`, `budget_hold` and `post_check_unverified`; the last three are never treatable (`CORE_UNTREATABLE`). A module listed in `[study] platforms` registers more, and `[study.kinds.<kind>]` declares a study's own. |
| `identity_kind` (not a `StudyPlugin` field) | Optional. | `"endpoint"` (`SchedulerConfig.identity_kind`) | A `[scheduler]` key: the kind of a run whose endpoint changed its served model identity. Same rules as `health_kind`. |

Every Python file of the study directory that runs at import or inside `build` must be a module of the plugin's package (imported relatively) and be covered by `[study] code` (`check_plugin_modules`). Removing `plugin.py` from `[study] code` is refused.

### 1.1 What the executor itself must do

The executor is the study's own code, not a member, but the example hides its minimum among optional parts. For a study with no tools, an executor must:

1. Call `await record_run(request, providers, system, user, study.campaign.agent, code=dict(context.code))`. `providers` may be an empty list; a reply with text only ends the run.
2. Call `record.write(request.run_dir)`. Without it, `run` reports the attempts as done and exits 0, and `check` refuses the batch because it holds no record.
3. Return the record.

A failure is told to the core by what is raised or returned. An exception from the executor or from a tool that is not an `InfraError` is a harness defect: the attempt is set aside, its run goes back to pending, and three of one kind on a model stop that model's dispatch until the line its hold names is written in `out/release.txt` (study guide, section 4). A tool returns `ToolOutput(text, is_error=True)`, an error result of class `ToolError`, for a failure the model should see; it never raises one.

The core builds the backend; an executor never builds one. `request.backend.use(script)` is needed only to script something other than the stub's default reply, a single text turn, `"done"`, which ends the run. The example calls it because it plays a different script for each run.

## 2. Configuration files

Each file is looked for in the study directory (`CONFIG_FILES` in `expcore.study.config`). A missing required file is refused as "file not found".

| File | Required? | Notes |
|---|---|---|
| `study.toml` | Required | |
| `models.toml` | Required | |
| `campaign.toml` | Required | |
| `preregistration.toml` | Required | |
| `platform.toml` | Optional. Not required by the core. | A `[study] platform_config` naming a file that does not exist loads, and so does an empty `platform.toml` beside `study.toml`. The core reads the file only through a listed platform module that defines `declared_deferral_from_config`; such a module with no platform config pointed at is refused (`study.platform_deferral`). |
| `package.toml` | Required only by `expcore package`. Not read by `run`, `check`, `analyze` or `report`. | Without it `package` refuses with "package.toml: not found". In an editable install of the core, `package` also refuses until `--wheels DIR` is given. |
| `plugin.py` (any name) | Required: `[study] plugin` names it. | |
| `README.md`, `prompt.txt`, `.gitignore` | Not read by the core. | The example plugin reads `prompt.txt`; the core does not. |

Unknown keys are refused in every table below, with the known keys listed (`Section.reject_unknown`). The exceptions are the keys of the `[identity]` table of `study.toml` (an unknown key is ignored), the keys of a `[tasks.<id>]` table (which are the task's attributes), and the model tables `sampling`, `extra_body` and `extra_headers`, which pass their contents through to the backend. `study.toml` reads only the tables listed in section 2.1.

### 2.1 study.toml

| Key | Required? | Default when left out | Notes |
|---|---|---|---|
| `[study] name` | Required | none | Non-empty string. |
| `[study] plugin` | Required | none | A file inside the study directory. |
| `[study] code` | Required | none | Non-empty array of relative paths. A directory is accepted: it covers every file beneath it, skipping `__pycache__`, `.pytest_cache`, `.venv`, `.git` and `*.pyc` (`CodeScope`), so the plugin may live in a subdirectory (`plugin = "code/plugin.py"`, `code = ["code"]`). Each path must exist. Must list the plugin file and every Python file of the directory that runs when the plugin loads. It need not list the four configuration files or non-Python files such as a prompt text. Refused: `"."`, absolute paths, `..`. |
| `[study] requires` | Optional | `()` | Names of installed distributions, each once, no versions. |
| `[study] platforms` | Optional | `()` | Module names. Each is imported at load; an unimportable name is refused. Imported so the infrastructure kinds the module registers are known before conditions are validated. The core also asks each listed module for `declared_deferral_from_config`. A study whose build runs a platform's loader for a module that is not listed is refused when the scheduler is built (`config.platform_loads.check_loads_listed`). |
| `[study] platform_config` | Optional | `platform.toml` beside `study.toml` if the file exists, else none | A path inside the study directory. Existence is checked only when a listed platform module reads it. |
| `[study.kinds.<kind>]` | Optional | none | A study's own infrastructure kinds: `description` required, `treatable` default `true`. |
| `[[study.side_files]]` | Optional | none | `pattern` (one literal file name) and `hash_field` (dotted record path), both required in an entry. |
| `[study] data_path_factor` | Optional | `"data_path"` | Must name a declared factor when set. With a platform that reads another factor, the plugin must agree (the `data_path_factor` row in section 1). |
| `[factors.<name>]` | Optional (no table means no declared factor) | none | Each declared factor needs `levels`, a non-empty array of distinct non-empty strings. Names: `[a-z][a-z0-9_]{0,31}`; `task`, `model`, `seed` are built in and cannot be declared; `tasks`, `exclusive`, `infrastructure_is_treatment` are reserved. |
| `[identity] order` | Required | none | An array naming every factor once, built-in (`task`, `model`, `seed`) and declared. Without `[identity]` the loader refuses: "key 'identity' is required". |
| `[conditions.<name>]` | Required, at least one | none | Each condition assigns every declared factor a declared level, and no two conditions assign the same levels. A study with no declared factor can therefore have one condition only (`FactorSchema._check_conditions`); that condition is an empty table. An empty or missing `[conditions]` is refused. |
| `[conditions.<name>] tasks` | Optional | every task of the plan | Restricts the condition to some tasks. Removing it from the example's `extended` condition makes the plan 24 runs instead of 22. |
| `[conditions.<name>] infrastructure_is_treatment` | Optional | `[]` | Infrastructure kinds that are the condition's treatment. Setting it changes what a failure of that kind means for scoring. |
| `[conditions.<name>] exclusive` | Optional | `false` | `true` needs the plugin's `admission` (section 1). |
| `[tasks.<id>]` | Required, at least one | none | Each key is a text attribute with a non-empty string value (any key name is accepted). Every contrast's `cluster` must be an attribute of every task, refused at load. A descriptive's `cluster` must be an attribute of every task too. |

### 2.2 campaign.toml

| Key | Required? | Default when left out | Notes |
|---|---|---|---|
| `order_seed` | Required | none | Integer. |
| `seeds` | Required | none | Non-empty array of integers. |
| `models` | Required | none | Non-empty, no repeats, each a key of `models.toml` (`_check_models`). Models of `models.toml` that no plan names are accepted. |
| `[agent]` | Required table | none | |
| `[agent] max_tool_rounds`, `time_cap_s`, `token_budget`, `output_cap_chars`, `max_output_tokens` | Required, each | none | The five loop caps. |
| `[agent] malformed_policy` | Optional | `"report"` | `"report"` or `"end"`. |
| `[agent] ceiling_s` or `ceiling_factor` | Optional, at most one | `3.0 * time_cap_s` | Whole-time ceiling, never below `time_cap_s`. |
| `[agent] tool_server_call_bound_s`, `code_cell_bound_s`, `model_request_bound_s` | Optional | none, and left out of the record | Positive seconds. |
| `[scheduler]` | Optional table | every default below | `harness_stop` is not readable from TOML: its limits are the defaults (three harness errors of one kind on a model within six hours stop that model), and its release file is `out/release.txt`, which the stop's hold names with the line to write in it. |
| `[scheduler] max_attempts`, `workers` | Optional | `3`, `1` | |
| `[scheduler] retry_delay_s`, `poll_interval_s` | Optional | `60.0`, `1.0` | The example sets `retry_delay_s = 0`; a set-aside run waits `retry_delay_s` before its next attempt. |
| `[scheduler] unit_fail_threshold`, `unit_pause_s` | Optional | `3`, `300.0` | |
| `[scheduler] health_kind`, `identity_kind` | Optional | `"sandbox"`, `"endpoint"` | The last two rows of the table in section 1. |
| `[scheduler] recheck_s`, `health_timeout_s`, `max_defer_s` | Optional | `30.0`, `60.0`, `3600.0` | `max_defer_s` must cover a platform's declared deferral. |
| `[scheduler] lease_timeout_s` | Optional | `600.0` | |
| `[scheduler] exit_when_blocked`, `allow_growth`, `refuse_unpriced` | Optional | `false`, `false`, `true` | `run` forces `exit_when_blocked = true` (`pipeline._build`). `refuse_unpriced` matters only with a `[budget]`. |
| `[scheduler.unit_caps]` | Optional | `{}`: no cap on any unit | Unit name to integer of at least 1. A model's unit is its key unless `[endpoints.<model>] unit` says otherwise; name only units of the plan. |
| `[budget]` | Optional table | none: runs are not held for cost | When present: `max_usd` required and above 0; `per_model_usd` optional. `release_step_usd` and `release_file` exist on `Budget` but are not readable from TOML. |
| `[endpoints.<model>]` | Optional | `unit = <the model's key>`, `base_url` none | `<model>` must be in the plan. `base_url` replaces the entry's for the campaign. |
| `[shards] per_model` | Optional | none | Needs a count for every model of the plan; sum at least 2. |
| `platform_fingerprints` | Optional | `()`: the platform's own fingerprint | Array of 64-hex SHA-256; a start on a platform outside the set is refused. |
| `[egress] package_indexes` | Optional | none | Bare host names. |

Prices and the budget:

- There is no separate prices file. A price is `[models.<key>.price]` in `models.toml` (section 2.3), or `free = true`.
- With no `[budget]`, a model needs no price, no `free` and no `context_tokens`.
- With a `[budget]`, every model of the plan must have a price or `free = true`, else `run` refuses "no price for model(s)". Every model that is not free also needs `context_tokens`, else `run` refuses "no context window". A model with `free = true` needs neither. `refuse_unpriced = false` turns the first refusal into a hold at the budget gate (`Scheduler._open_store`); it does not affect the context window rule.

### 2.3 models.toml

A top-level `[models]` table with at least one entry; unknown top-level keys are refused. One `[models.<key>]` per model; the key is letters, digits, dot, dash, underscore, starting with a letter or digit.

| Key | Required? | Default when left out | Notes |
|---|---|---|---|
| `backend` | Required | none | `openai_compat`, `anthropic`, `stub`, or a plain lower-case name that the plugin's `backend_factory` serves. Missing: "key 'backend' is required". |
| `api_id` | Required, except for `stub` | the key, for `stub` | |
| `status` | Optional | `"draft"` | The loader accepts `draft`; `run` refuses it: "settings are 'draft', not 'frozen'". The message names the model and no file, and comes from building the backend (`models.factory.build_backend`), not from the loader. `"frozen"` is what lets a study run start. |
| `price` or `free` | Optional without a `[budget]`; one of the two required with one | none; `free = false` | See "Prices and the budget" in section 2.2. Both together are refused. Flat price: `input_per_mtok` and `output_per_mtok` required; `cache_write_per_mtok` and `cache_read_per_mtok` optional, default the input price. Tiered price: `[[models.<key>.price.tiers]]`, at least two, the last without `up_to_prompt_tokens`. |
| `context_tokens` | Optional without a `[budget]`; required with one for a model that is not free | none | Positive integer. |
| `accepted_fingerprints` | Optional | `()`: the model's served identity is checked against a baseline pinned at the first observation | Array of fingerprints; `[]` is refused ("leave it out to declare none"); refused on `anthropic`. The set is in no model's digest, but it is in `models.toml`, and the whole file's hash is in the campaign fingerprint. For a plain campaign the set must therefore be right before the first start: resuming under an edited file is refused as a changed configuration. Only an elastic campaign grows the set, through its ledger (`python -m expcore.campaign.elastic declare`). The study guide asks for it before a first start for an endpoint that load-balances one model across deployments. |
| `base_url` | Required for `openai_compat` and `anthropic`; refused on `stub` | none | http or https with a host. |
| `key_env` / `key_file` | `anthropic`: exactly one required. `openai_compat`: optional, at most one. `stub`: refused. | none | |
| `aliases`, `sampling`, `extra_body`, `max_output_tokens`, `echo_reasoning_field`, `prompt_cache_ttl`, `session_header`, `deployment_header`, `extra_headers` | Optional | `()`, `{}`, `{}`, none, none, none, none, none, `{}` | Per-backend rules in `config.models._rule_problems`. A stub takes no `sampling` or `extra_body`. Beyond those rules (an `anthropic` entry's `sampling` takes only `temperature`, `top_p` and `top_k`; fields the adapter sets itself, a key in both `sampling` and `extra_body`, and header names that the client sets or that look like a secret are refused), the keys inside `sampling`, `extra_body` and `extra_headers` are passed to the backend unchecked. |

### 2.4 preregistration.toml

| Key | Required? | Default when left out | Notes |
|---|---|---|---|
| `alpha` | Required | none | Strictly between 0 and 1. Missing: "key 'alpha' is required", also in a study with `exploratory_only = true`. |
| `[bootstrap]` | Required table | none | Required in every study, `exploratory_only` ones included. |
| `[bootstrap] replicates` | Required | none | Integer, at least 1. |
| `[bootstrap] seed` | Required | none | Integer, at least 0. |
| `[bootstrap] ci_level` | Optional | `0.95` | Strictly between 0 and 1. |
| `holm_family` | Required, unless `holm_families` is given or `exploratory_only = true` | none | Non-empty array of declared contrast names. |
| `holm_families` | Alternative to `holm_family` | none | Named families, each adjusted on its own. |
| `exploratory_only` | Optional | `false` | `true` with at least one `[descriptives.<name>]` allows no contrast at all; given with `holm_family` is refused. |
| `[contrasts.<name>]` | Required, at least one, unless `exploratory_only = true` with descriptives | none | Either `conditions` (two different conditions of `study.toml`) or `factor` with `levels`. `estimator` and `cluster` are required; `outcome` is required except for a ratio estimator. `cluster` names one task attribute that every task must have. A file with neither a contrast nor `exploratory_only` with descriptives is refused. |
| `[contrasts.<name>] equivalence_margin` | Optional | none: no "equivalent" conclusion is possible | Positive. Without it the report's Margin column shows `-`. |
| `[contrasts.<name>] treatment_outcomes` | Conditional | none (undeclared) | `"scored"` or `"excluded"`. Matters only where a confirmatory (Holm-family) contrast would lose pairs to a treatment attempt whose outcome is `None` (header of `stats/prereg.py`). In that case `analyze` refuses, after the runs were spent, unless the key is `"excluded"`, or `"scored"` together with a `max_unscored_treatment` of at least the number of pairs lost; `"scored"` alone is refused. A scorer that never returns `None` for a treatment attempt, like the example's, needs no key. |
| `[contrasts.<name>] max_unscored_treatment`, `smallest_effect`, `direction`, ratio keys | Optional | `0`, none, none | |
| `[power]` | Optional table | none | Without it the report loses its "Min. detectable effect" column. When present, `seed`, `n_simulations` (at least 1), `target_clusters` (at least 2), `target_difference` (above 0) and `sd_grid` (non-empty, positive) are required; `target_power` is optional, default `0.8`. |
| `[estimators.<name>]` | Optional | the estimator's own defaults | |
| `[descriptives.<name>]` | Optional (required with `exploratory_only = true` and no contrast) | none | `conditions`, `cluster`, and `outcome` or `numerator` with `denominator`. The `cluster` must be an attribute of every task (section 2.1). |
| `[sensitivity] reruns` | Optional table | read as `reruns = []` | A guard-checked batch that would run a rerun not declared is refused at `analyze` (`stats/reruns.py`). |
| `equivalence_family`, `equivalence_families` | Optional | none | |

## 3. The smallest working study

### 3.1 Prerequisites outside the files

- The study directory is a git repository with its changes committed, or carries a readable `.code-stamp.json`. Without either, `run` refuses: "the code version is unknown". Code that is unknown is refused even with `--allow-dirty`.
- The dirty check covers the whole worktree's tracked files, not only the files `[study] code` names: an uncommitted edit to `campaign.toml` is refused as "uncommitted changes" even when `code` does not list it. An untracked file outside `code`, `out/` included, is not dirty. `--allow-dirty` runs anyway.
- The core's own identity is held to the same refusal (`require_core`), but a core checkout counts as dirty only where a build of the core reads (`src/`, the example, and its project and build files), and an installed wheel by its recorded build.

### 3.2 The example with everything removable removed

The table lists the parts of `examples/tiny_study` and whether a study can do without each. "Yes" means the part can go with no other change; the parts marked "Yes" can all go together. "Loader only" means the loader and the core do not require the part, but something else in the example depends on it, as the note says.

| Part of the example | Can go? | Note |
|---|---|---|
| `README.md`, `.gitignore` | Yes | |
| `package.toml` | Yes, unless `expcore package` is wanted | |
| `[scheduler]` table (including `unit_caps`, `health_kind`, `identity_kind`) and `[budget]` | Yes | Every key has a default (section 2.2). |
| `price` tables and `context_tokens` of the models | Yes, once there is no `[budget]` | |
| `[power]`, `[estimators.*]`, `ci_level`, `equivalence_margin`, `treatment_outcomes` | Yes | `treatment_outcomes` can go only because `TinyScorer` never returns `None` for a treatment attempt. |
| `[study] code` entries for the four TOML files | Yes | `["plugin.py", "prompt.txt"]` suffices. |
| Plugin members `health`, `probe`, `lease_group`, `lease_keys` | Yes | Without `probe` no lease is taken. |
| `request.declare_secrets()` and the instruments (`FactsServed`, `start_instruments`, `finish_instruments`) | Yes | Without the instruments, `served` is `None` in every run, and no contrast reads it. |
| The exploratory contrast `tools-effect-on-rounds`, `[conditions.extended] tasks`, `infrastructure_is_treatment` | Loader only | All three are optional for the loaders. Dropping `tasks` makes the `extended` condition run on every task (24 runs instead of 22). `infrastructure_is_treatment = ["knowledge"]` is tied to the example's stub script, which makes the `relay-down` run on `lake` fail with that kind on purpose: without the declaration that failure is a set-aside attempt, retried after `retry_delay_s`, and not a scored treatment. |
| `prompt.txt` | Loader only | The core does not read it, but the example plugin does (`TinyExecutor` and `build`), so it stays until the plugin stops reading it. |
| `study.toml`, `models.toml`, `campaign.toml`, `preregistration.toml` | No | Each is refused when missing. |
| `plugin.py` | No | `[study] plugin` is required, and the file it names must exist. |
| In `StudyPlugin`: `executor`, `scorers`, `prompts`, `tools` | No | |
| In `study.toml`: `[study] name`, `plugin`, `code`; `[identity] order`; at least one task | No | |
| In `study.toml`: the `[conditions]` table | No | At least one condition. |
| In `campaign.toml`: `order_seed`, `seeds`, `models`, the five `[agent]` caps | No | |
| In `models.toml`: per model `backend`, and `status = "frozen"` | No | |
| In `preregistration.toml`: `alpha`, `[bootstrap] replicates` and `seed`, and either a Holm family with one contrast (its `conditions`, or a `factor` with `levels`; its `estimator`, `cluster`, and `outcome` or ratio keys) or `exploratory_only = true` with one descriptive | No | |

### 3.3 A study from scratch

The smallest study has five files: one condition, no declared factor, no contrast. It uses four plugin members: `executor`, `scorers`, `prompts` and `tools`. It plans two runs.

```toml
# study.toml
[study]
name = "minimal"
plugin = "plugin.py"
code = ["plugin.py"]

[identity]
order = ["task", "model", "seed"]

[conditions.only]

[tasks.t1]
group = "a"

[tasks.t2]
group = "b"
```

```toml
# campaign.toml
order_seed = 1
seeds = [1]
models = ["m"]

[agent]
max_tool_rounds = 2
time_cap_s = 30
token_budget = 20000
output_cap_chars = 500
max_output_tokens = 256
```

```toml
# models.toml
[models.m]
backend = "stub"
status = "frozen"
```

```toml
# preregistration.toml
alpha = 0.05
exploratory_only = true

[bootstrap]
replicates = 100
seed = 1

[descriptives.d]
conditions = ["only"]
outcome = "x"
cluster = "group"
```

```python
# plugin.py
import hashlib

from expcore.campaign.executor import record_run
from expcore.study.plugin import StudyContext, StudyPlugin


class Scorer:
    name = "s"

    def score(self, record):
        return {"outcomes": {"x": 1.0}}


class Executor:
    def __init__(self, context):
        self.context = context

    async def __call__(self, request):
        agent = self.context.study.campaign.agent
        record = await record_run(request, [], "system", "user", agent, code=dict(self.context.code))
        record.write(request.run_dir)
        return record


def build(context: StudyContext) -> StudyPlugin:
    digest = hashlib.sha256(b"x").hexdigest()
    hashes = dict.fromkeys(context.study.schema.conditions, digest)
    return StudyPlugin(Executor(context), [Scorer()], hashes, hashes)
```

The names must agree across the files. The descriptive's `conditions` name conditions of `study.toml`, its `outcome` is a key of the `outcomes` the scorer returns, and its `cluster` is an attribute of every task. `models` in `campaign.toml` lists keys of `models.toml`. The plugin gives `prompts` and `tools` one hash for the only condition; a real study hashes its prompt template and its tool manifest.

A confirmatory contrast compares two conditions, so it needs at least one declared factor: a study with no declared factor has one condition only. A study without a contrast must say `exploratory_only = true` and declare a descriptive, as this one does. To add a contrast: declare a factor in `[factors.<name>]`, add a second condition, give each condition a level of the factor, add the factor to `[identity] order`, write a `[contrasts.<name>]` table and a `holm_family` as the example's `preregistration.toml` does, and remove `exploratory_only = true`, which a Holm family refuses.

### 3.4 Running it

Put the study in its own git repository and commit it (section 3.1). Then run the four commands in this order, from the core's checkout, where `STUDY` is the study directory:

```
uv run python -m expcore run STUDY
uv run python -m expcore check STUDY/out/runs
uv run python -m expcore analyze STUDY
uv run python -m expcore report STUDY
```

`check` takes the batch directory `STUDY/out/runs`, not the study directory. `analyze` and `report` refuse until `check` has written its result ("no replay-check.json ... run python -m expcore check ... first"). For the five-file study, `run` dispatches 2 attempts of 2 runs, `check` prints "2 of 2 records passed", `analyze` writes `out/export.json`, `out/scores.json` and `out/analysis.json`, and `report` writes `out/report.md`. A second `run` resumes the finished campaign and dispatches nothing.

## Mistakes the loader does not catch yet

The loader accepts each of these, and the study fails later or silently. They are tracked in issue #580.

- An unknown key under `[identity]` in `study.toml`: ignored, with no message.
- A vendor key in a model's `sampling`, `extra_body` or `extra_headers` that passes the backend's rules is sent as it is, by design: a misspelt one reaches the endpoint, which may ignore it.
- A `health_kind` (or `identity_kind`) equal to the treatment kind of a condition: `Scheduler.__init__` raises a raw `ValueError` traceback, not a `ConfigError`.
