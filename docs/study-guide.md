# Study guide

How to build a study on the core: start it, configure it, declare its design, run and record it, check, score and analyse it, freeze its protocol and ship its replication package, bring in code from an earlier study, and write a platform of your own. The exact interfaces are in [`interfaces.md`](interfaces.md), and the reasons behind them in [`architecture.md`](architecture.md); this guide is the order to use them in. It follows the example study (`examples/tiny_study/`), which the core carries, so every step below runs as written; the last section points at a second example, a platform in a distribution of its own (`examples/sparql_platform/`). `tests/test_study_guide.py` runs every `sh` and `python` block of this file in order, in a new directory, and checks every `toml` block against the example's files. The two lines that make the project and add the core are the exception: the test runs with the core already installed, and `scripts/fresh_repo.py`, which the fresh-repo workflow runs after every push to `main`, runs those two from a pushed commit.

## 1. Start a study

A study is its own git repository that depends on the core by tag and copies nothing from it. Start from the example: make a new repository, add the core, write the example out of the installed core into a directory of its own (`my-study` below; every later command runs from the repository's root), commit it, and change the names and the behaviour while keeping the shape.

Which plugin members and configuration keys a study needs, and which it may leave out, is in [`minimal-study.md`](minimal-study.md). The core needs Python 3.12 or later. Until its first release is tagged, the tag `v0.1.0` below does not exist yet: add the core from a git checkout instead (`uv add <path to a git checkout of the core>`), as the README's quick start does.

```sh
git init --quiet my-project
cd my-project
uv init --bare
uv add git+https://github.com/groundnuty/papers-experiments-core@v0.1.0
uv run python -m expcore example my-study
git add .
git commit --quiet -m "the study, from the example"
```

The commit matters. A run, a replay check and a replication package are stamped with the study's code identity: the commit plus a hash of every file `[study] code` names. An entry of `[study] code` is a file or a directory, which covers every file below it (caches left out); each is a relative path inside the study directory (`.`, `..` and absolute paths are refused). Uncommitted changes make the identity dirty, and a dirty identity refuses to start a study run unless you pass `--allow-dirty`, which a pilot may do and a published result should not. A copy without git needs `.code-stamp.json` instead (`expcore.provenance.codestamp.write_stamp`).

The identity covers the study's directory and nothing else. Platform and backend code outside it is part of the campaign's *environment*: the core and every distribution named in `[study] requires` (for example `requires = ["toy-platform"]`, names only, no versions), with everything they require, each with its version and, for an install from a URL, where it came from. A package the plugin imports and `requires` does not name is not recorded, and a reader's check fails on it. The campaign fingerprint holds the environment, so a resume under another one is refused; the replay check refuses to run under anything but the campaign's environment and records the one it ran under, and the analysis refuses a check made under another. A version says nothing about an editable checkout, whose code can change under the same version: bump the version when the code changes, and have a platform report its version in its instrument snapshot or `info()`, as a backend can in its route.

The core itself is recorded by its code, not its version: its commit, its git tree, whether that tree had uncommitted changes, and a digest of its Python source, the same however you installed it (`uv add` from its repository, an editable checkout, a wheel, a directory). The core is 0.1.0 at many commits, so a resume, a check or a merge under another commit of it is refused, naming both. Install it from its repository, by a git URL at a commit or tag or from a checkout, so that it can say which commit it is: its build writes that into the wheel, and an editable checkout is read from git as it runs. A core that cannot say (built from an archive with no git) is refused, and so is an installed core whose files were edited after the install. A core with uncommitted changes counts as dirty, like your own code: `run`, `check`, `merge` and `analyze` refuse it unless you pass `--allow-dirty`, a pilot's choice that the campaign's environment then records, and `package` refuses a check made under it. A campaign started before the core recorded itself this way is compared the way the core that started it compared it, by how it was installed (the start says so): it resumes, and is checked and analysed, wherever that core would have let it, an editable checkout's or a git URL's store only at the same code and a wheel's or a directory's at any. Uncommitted changes count only where a build of the core reads: its `src/`, the example, its project and build files; a note or a test you edit in the core's checkout does not make it dirty. Its shards, which do not say which core ran them, are merged by the core that ran them, not by this one.

**Before a new study's first start, list every platform module it uses in `[study] platforms`** (for the Onedata platform, `expcore_onedata.sandbox.kinds`). A study with no platform layer, as the example with its stub platform, lists none. A study whose build loads a platform through the core's loaders (`load_platform`, `load_faults`) without listing its module is refused at start, naming the module (C11), whether or not it declares a deferral; and `[study] platforms` is part of `study.toml`'s hash, so the list cannot be added to a campaign already started.

**Before a new study's first start, give `accepted_fingerprints` in `models.toml` to every model served by an endpoint that may answer from more than one deployment** (a stub model, or an endpoint with one deployment, needs none) (a shared gateway that balances one model id across several vLLM deployments, for example). Without them, a run whose served identity changes is set aside as endpoint infrastructure (`identity_kind`, C16) and run again, and one model's replies have come from two deployments within a single run on a live endpoint, so most long runs on it would be set aside. See [A model served by several deployments](#a-model-served-by-several-deployments).

### What you implement

The study directory holds four configuration files and the plugin, the Python file `[study] plugin` names. The core imports the plugin and calls `build(context)`, which returns a `StudyPlugin`:

| Part | What it is | In the example |
|---|---|---|
| `executor` | a `RunExecutor`: given a `RunRequest`, script or configure the backend the request carries, run the loop with `record_run`, write the record to `request.run_dir`, return it | `TinyExecutor` |
| `scorers` | `Scorer`s: a pure function of a record, returning named numeric outcomes | `TinyScorer` |
| `prompts`, `tools` | per condition, the SHA-256 of its prompt template and of its tool set; both go into the campaign fingerprint | from `PromptTemplate` and `tools_sha256` ([what it hashes](interfaces.md#several-providers-and-the-hash-of-a-tool-set)) |
| tools | `ToolProvider`s the executor passes to `record_run`: plain functions through `FunctionProvider`, or an MCP server through `McpToolProvider` | `lookup` and `submit` |
| instruments | `Instrument`s the executor runs around the loop, fresh for every run, since each holds one run's reading and runs can overlap: `start_instruments(instruments, identity)` before `record_run`, `record = finish_instruments(record, instruments)` after, both through `asyncio.to_thread`, then write the record `finish_instruments` returned. `identity` is the request's `RunIdentity` as a plain mapping: `{"run_key": ..., "factors": {...}, "attempt": ...}`. The loop returns a record however the run ended, an infrastructure failure included, so every attempt with a record gets its snapshots. A scorer reads a snapshot at `record.instruments[namespace]`, the only platform state it may read. The instruments start in list order and finish in the reverse of it: an instrument listed earlier finishes later ([the order](#the-order-instruments-start-and-finish-in)). An instrument can also refuse the attempt, with `at_first_turn` and `check` ([below](#an-instrument-that-refuses-an-attempt)) | `FactsServed`, the stub platform's own count of the facts it served, which `TinyScorer` reads as its `served` outcome |
| `health`, `probe`, `lease_group`, `lease_keys` | optional: the platform's health check, resource probe and leases; the Onedata layer supplies real ones. Left out, there is no health check and no lease, and `lease_group` and `lease_keys` act only with a `probe` | stubs that always succeed |
| `backend_factory` | optional: a `BackendFactory` that builds the backend of every model, for a study with a model backend of its own. Its model entries name that backend in `models.toml` with a plain lower-case `backend` value; the factory serves those and hands every other model to the core's `default_backend_factory`. It carries a `version` attribute that goes into the campaign fingerprint with its name; a factory imported from an installed package must declare the installed version of the distribution that owns its module's file, one defined in a file `[study] code` lists, which the code identity covers, may declare any, and one from anywhere else is refused. Without a factory, such a model is refused when the plugin is loaded | none: the core's factory builds the stub |

The plugin names everything; the core names nothing. What each interface guarantees, and what you must guarantee in return (an executor never builds a backend, a scorer never reads the platform), is in [`interfaces.md`](interfaces.md). So is what an executor may read of the study's configuration, such as a task's attributes (`study.tasks[task_id].attributes`) and the loop's caps (`study.campaign.agent.limits`): see [what an executor reads](interfaces.md#what-an-executor-reads). The example's prompt names each task's `region`, which its executor reads that way. How a template fills its slots is in [PromptTemplate](interfaces.md#prompttemplate): a blank value is refused, braces that enclose no slot name (a JSON example) are sent as they are, `study_run=True` refuses a draft marker, and an inner template is nested by passing its rendered text as a slot's value, which records only the outer template's hash.

A plugin that outgrows one file imports the modules beside it relatively: `from .scoring import Scorer` in `plugin.py` finds `scoring.py` in the same directory. The core imports the plugin as a package of its own directory, under a name made from the plugin's path, so two studies' modules of one name never meet, and `import scoring` finds nothing (the error says to import it relatively). List every such file in `[study] code` beside `plugin.py`, and in `package.toml`. The core goes by where code comes from: it refuses to load a plugin that runs, at its top level or in `build`, a file of the study directory the list leaves out, because the code identity would not cover code that runs, or that runs one other than as a module of its package (through the module search path, or loaded by path), because that module could be served to another study. It compiles the plugin and its modules from their source on every load. It sees code only: a data file the plugin reads by path, like the example's `prompt.txt`, is covered only if you list it.

## 2. Where configuration lives

All configuration is TOML in the study directory, validated when the study is loaded, with every error naming the file and the key; nothing is read lazily.

| File | Holds |
|---|---|
| `study.toml` | the study's name, its plugin, the code identity's scope, the distributions it requires, the platforms it imports and its own infrastructure kinds ([section 3](#treatment-kinds)), the side files of its records ([section 4](#side-files)), the factors, the conditions and the tasks, and, optionally, which factor is the data path (`[study] data_path_factor`, [below](#data-paths-on-the-onedata-platform)) |
| `models.toml` | the single model table: each model once, with backend, API id, sampling, limits and context window, price (flat or in tiers, [below](#prices-and-the-budget)) and status |
| `campaign.toml` | the plan (models, seeds, order seed), the loop's caps ([the time cap and the ceiling](#caps-on-a-runs-time) included), the scheduler's caps and the kinds it records its failures as ([below](#the-schedulers-kinds)), and the budget |
| `preregistration.toml` | the named contrasts, the Holm family (or `exploratory_only = true`, [section 6](#6-what-a-conclusion-may-say)), alpha, the estimators, the bootstrap and the power settings |
| `package.toml` | optional: the inclusion list of the replication package ([section 8](#8-ship-a-replication-package)) |
| `platform.toml` | optional: a platform's own settings, read by the platform layer (`expcore_onedata`), not by the core, except that the core hands its path to each platform module `[study] platforms` lists, which declares from it the longest its health check may stay deferred ([the guide's outage section](#after-an-outage-the-session-gate-and-the-link-heal)), and the platform's own loader of it records, for the study's build, that the study loaded the platform, which a study must then list in `[study] platforms`; `[study] platform_config` names it, and a `platform.toml` beside `study.toml` is the default |

Secrets are never written in configuration: a model names the environment variable or file that holds its key. The hash of every configuration file goes into the campaign's fingerprint, so resuming a campaign after any of them changed is refused.

Where a key lives (`key_env`, `key_file`) is deployment, not experiment: the key goes into the request's authorisation, never into what the model receives. So the code identity and the fingerprint hash `models.toml` with each of those values replaced by a fixed placeholder, and every other byte of the file counts as usual. Moving a key file or renaming its variable never stops a campaign from resuming; any other edit to the file does. A replication package ships `models.toml` in that same form, `key_file = "<withheld>"` and `key_env = "KEY_WITHHELD"`, so those values are never published ([section 8](#where-keys-live)). Only the values are replaced: a comment, on the same line or anywhere else in the file, is kept like every other byte, and the build refuses a package in which any file, such a comment included, still names a key location your models declare. Write each key location on a line of its own in its model's table, directly under its `[models.<key>]` header, as below. One in an inline table, under a dotted key or in a multi-line string is refused when the table is loaded, since a package could not withhold it, and so is a `models.toml` that is not TOML as its bytes are (a bare carriage return, say), since the bytes are what is hashed and shipped. For a study you will package, prefer `key_env`: a variable's name rarely says more than which key it is, while a file's path often names your home directory, an account or an earlier study's folder. The package withholds either, but the path you also wrote in a README or a note stays yours to remove.

```python
from expcore.config.key_locations import withhold_key_locations

keyed = b'[models.remote]\nbackend = "anthropic"\napi_id = "model-1"\nkey_env = "MY_LAB_KEY"  # a line of its own\n'
assert withhold_key_locations(keyed) == keyed.replace(b'"MY_LAB_KEY"', b'"KEY_WITHHELD"')  # what a package ships
```

```python
from expcore.study.config import load_study

study = load_study("my-study")
assert study.name == "tiny-study"
assert (
    study.data_path_factor == "data_path"
)  # the name of the data-path factor, unless `[study] data_path_factor` sets it
assert sorted(study.config_sha256) == ["campaign.toml", "models.toml", "preregistration.toml", "study.toml"]
statuses = {key: study.models.resolve(key).status for key in study.models}
assert statuses == {"alpha-stub": "frozen", "beta-stub": "frozen"}  # only frozen settings may start a study run
```

### A model entry's keys

`models.toml` holds one `[models.<key>]` table per model. The key names the model everywhere else in the configuration (the plan, the caps and the concurrency refer to keys, never to API ids), and a table refuses a key it does not know, listing the ones it does. What an entry needs depends on its `backend`: `openai_compat` for an OpenAI-compatible chat endpoint, `anthropic` for the Messages API, `stub` for a scripted model that sends nothing (the example study's), or another plain lower-case name for a backend of the study's own, which the plugin's `backend_factory` serves and which the core's rules for its own adapters do not apply to. The table says required (**R**), optional (o) or refused (-).

| Key | `openai_compat` | `anthropic` | `stub` | What it holds |
|---|---|---|---|---|
| `backend` | R | R | R | the adapter that serves the entry |
| `api_id` | R | R | o | the id sent to the endpoint; a stub's is its key |
| `status` | o | o | o | `frozen`, or `draft`, which is the default; only `frozen` settings may start a study run (B08), and a pilot builds a draft backend on purpose |
| `base_url` | R | R | - | the endpoint: an http or https URL with a host and a valid port, and no credentials (see the paragraph below the table) |
| `key_env`, `key_file` | o, at most one | R, exactly one | - | the name of the environment variable that holds the key, or the path of a file that does (`~` is expanded) |
| `aliases` | o | o | o | other names the server reports for the model; no name may answer to two entries, case aside (P06) |
| `sampling` | o | o: `temperature`, `top_p`, `top_k` only | - | request settings as a table: `temperature` and `top_p` are numbers, `top_k` an integer |
| `extra_body` | o | o: `thinking` and `output_config` come from here | - | vendor extras, sent verbatim; never a field the adapter sets itself, never `stream`, and never a key `sampling` also holds |
| `max_output_tokens` | o | o | o | the model's own maximum per reply, a positive integer: a request carries the lower of it and the study's `max_output_tokens`, and it must be below `context_tokens` |
| `context_tokens` | o | o | o | the endpoint's context window, a positive integer: checked at admission, and required of every model that is not free once the campaign has a budget |
| `echo_reasoning_field` | o | - | - | the assistant-message field the model's reasoning is sent back in (B04); a plain name that is not a standard message field |
| `prompt_cache_ttl` | - | o: `"5m"` or `"1h"` | - | the cache lifetime; without it no cache marker is sent |
| `price` or `free` | o, at most one; one of the two with a `[budget]` | o, at most one; one of the two with a `[budget]` | o, at most one; one of the two with a `[budget]` | `[models.<key>.price]` ([below](#prices-and-the-budget)), or `free = true` for a model that costs nothing per token; both are refused, and a study run whose campaign has a `[budget]` refuses a model with neither |
| `accepted_fingerprints` | o | - | o | the serving fingerprints that count as one model ([below](#a-model-served-by-several-deployments)) |
| `session_header` | o | - | - | a request header (an HTTP token) that carries one opaque id for the whole of an attempt, so a fleet's front can keep its requests together: 32 hex characters of a SHA-256 over the campaign, the run, the attempt and the lease, never the run key (B20); unset sends nothing |
| `deployment_header` | o | - | - | a response header in which the front names the deployment that served the reply: each turn records it as `deployment_id` (an optional field of the record), and each analysed attempt's row of the export has the distinct ids as `deployment_ids` (B20); unset reads nothing |
| `extra_headers` | o | - | - | request headers as a table of name to value, sent on every request of the model, the admission probes included, so a fleet's front can route its runs (`extra_headers = { "x-hpcburst-workload" = "batch-a" }`); a name is an HTTP token that is not one the client sets itself (`authorization`, `cookie`, `host`, `content-type`, `content-length`, ...) the model's `session_header` or a credential's (a name with `key`, `token`, `secret`, `password`, `auth` or `credential` in it), a value is 1 to 256 printable ASCII characters and no `Bearer` or `Basic` credential; the record names the headers sent, never the values (B20); unset sends nothing |

The adapter sets the request's `model`, `messages`, `tools`, `max_tokens` and `stream` itself (and on `openai_compat` `tool_choice`, `stream_options` and `seed`, from the run's seed; on `anthropic` `system` and `cache_control`), so an entry that names one in `sampling` or `extra_body` is refused. A key is read when a request is built, never when the table loads, and a message names the variable or the file and never the key (`ModelSpec.read_key`); `ModelTable.require_keys` checks at the start that every model the plan names has a readable one.

**`base_url` is required for every backend the core builds but the stub.** That includes `anthropic`, even where a provider has one public address. The core knows no provider's address and has no default for the key: the adapter hands what you wrote to the provider's client as its `base_url`, and the record's route keeps it with any credentials, query and fragment removed. An entry without the key is refused at load with `base_url must be an http or https URL with a host`, the message of a URL that is malformed, so a missing key reads like a typo in a URL nobody wrote. Write the provider's own address, or a gateway's. A campaign's `[endpoints.<model>] base_url` replaces the entry's when a run is sent, and cannot stand in for it, since the entry is checked first, when `models.toml` loads.

**On `anthropic` the reply maximum is also the thinking budget's room.** The Messages API needs `budget_tokens` below `max_tokens`, so an entry whose thinking budget is not below its own `max_output_tokens` is refused at load, and one whose budget is not below the lower of the study's `max_output_tokens` and its own is refused when its backend is built, before anything is sent (B16). Thinking and the answer are spent from that one limit: the `thinking_tokens` of the record's served-model summary counts only what the API reports separately, and is `None` when it reports none, the thinking then being inside the output tokens. For a model held to its reply maximum the budget reserves each tool round's reply at that limit ([below](#prices-and-the-budget)), so room for thinking raises a run's reservation.

A real model's entry, with an invented address, name and prices:

```python
import tomllib

from expcore.config.loading import ConfigError
from expcore.config.models import parse_models

HOSTED = """
[models.hosted-large]
backend = "anthropic"
api_id = "vendor-large-1"
base_url = "https://llm.example.invalid"
key_env = "HOSTED_KEY"
status = "frozen"
max_output_tokens = 8000
context_tokens = 200000
prompt_cache_ttl = "5m"

[models.hosted-large.extra_body.thinking]
type = "enabled"
budget_tokens = 4000

[models.hosted-large.price]
input_per_mtok = 1.0
output_per_mtok = 4.0
cache_write_per_mtok = 1.25
cache_read_per_mtok = 0.1
"""
hosted = parse_models(tomllib.loads(HOSTED), "models.toml").resolve("hosted-large")
assert (hosted.backend, hosted.max_output_tokens, hosted.context_tokens) == ("anthropic", 8000, 200000)
assert hosted.priced and hosted.price.cache_read_per_mtok == 0.1
assert hosted.output_tokens(16000) == 8000  # a request carries the lower of the study's cap and the entry's own
assert hosted.extra_body == {"thinking": {"type": "enabled", "budget_tokens": 4000}}

for broken, said in (
    (
        HOSTED.replace('base_url = "https://llm.example.invalid"\n', ""),
        "base_url must be an http or https URL with a host",
    ),
    (
        HOSTED.replace("budget_tokens = 4000", "budget_tokens = 8000"),
        "budget_tokens (8000) must be smaller than max_output_tokens (8000)",
    ),
    (HOSTED.replace('key_env = "HOSTED_KEY"\n', ""), "an anthropic model needs key_env or key_file"),
):
    try:
        parse_models(tomllib.loads(broken), "models.toml")
    except ConfigError as refused:
        assert said in str(refused) and str(refused).startswith("models.toml: [models.hosted-large]: ")
    else:
        raise AssertionError(f"an entry that {said!r} loaded")
```

### The scheduler's kinds

Two keys of `[scheduler]` in `campaign.toml` name the infrastructure kinds the scheduler records its own failures as:

| Key | Default | The kind of |
|---|---|---|
| `health_kind` | `sandbox` | a failed health check: one before a run closes the gate and is recorded as the outage's attempt, and one after a run turns an attempt that would have been scored into an infrastructure failure of this kind |
| `identity_kind` | `endpoint` | a run whose model endpoint changed its served identity (the model it names or its fingerprint) while the run was going |

Both defaults are kinds of the core, and `sandbox` is the one the Onedata layer's sandbox fails with. A platform of another kind that leaves `health_kind` alone has its outages recorded as failures of a sandbox it does not have: it registers a kind of its own ([section 10](#10-a-platform-of-your-own)) and names it here. Each key must name a kind known when the study is loaded: a core kind, one the modules of `[study] platforms` register, or one of `[study.kinds]` ([section 3](#treatment-kinds)). Any other is refused at load, naming `campaign.toml` and the key and listing the kinds known then. Neither may be a kind a condition declares as its treatment, since a run that the health check stopped, or that the wrong endpoint served, would then be scored as that condition's outcome; the load refuses it too, naming `campaign.toml`, the key and the condition (the scheduler holds the same rule for a campaign built in code). The example writes both out with their defaults:

```toml
# my-study/campaign.toml
[scheduler]
health_kind = "sandbox"
identity_kind = "endpoint"
```

```python
import shutil
from pathlib import Path

from expcore.campaign.settings import SchedulerConfig
from expcore.config.loading import ConfigError

assert (SchedulerConfig().health_kind, SchedulerConfig().identity_kind) == ("sandbox", "endpoint")
assert study.campaign.scheduler.health_kind == "sandbox" and study.campaign.scheduler.identity_kind == "endpoint"

misspelt = Path("misspelt-study")
shutil.copytree("my-study", misspelt)
toml = misspelt / "campaign.toml"
toml.write_text(toml.read_text().replace('health_kind = "sandbox"', 'health_kind = "sandbxo"'))
try:
    load_study(misspelt)
    raise AssertionError("a health_kind that is no known kind was accepted")
except ConfigError as error:
    message = str(error)
    assert "campaign.toml" in message and "key 'health_kind'" in message
    assert "did you mean 'sandbox'" in message
shutil.rmtree(misspelt)
```

### A model served by several deployments

The scheduler checks that every reply of a run was served by the identity the model was first served with: its model id and its serving fingerprint (`system_fingerprint`). A run whose replies change either is set aside as `identity_kind` and run again. A load-balanced endpoint can serve one model id from several deployments, each with its own fingerprint, within one run, and then most long runs would be set aside. If the deployments are the same model (the same weights, the same precision), say so in the model's entry of `models.toml` with `accepted_fingerprints`, the fingerprints of those deployments. That decision is the study's; the core only records it and holds the runs to it:

- A reply served under a fingerprint of the set is the model. One under any other fingerprint sets its run aside, as before, and so does a reply served by another model id.
- A preflight that judges a model's replies with `expcore.models.served.judge` passes the model's set, `accepted_fingerprints=spec.accepted_fingerprints`, and is then held to the same rule: replies from two of the declared deployments are a match, one from any other fingerprint is a mismatch, and a reply that carried several fingerprints counts only when the set lists each. Left out, the call reports a mismatch for replies from two declared deployments, which the campaign accepts. A model that declares no set is judged as before.
- The admission probe must be served by the model under a fingerprint of the set, or the model is not admitted.
- A declared fingerprint is confirmed by the admission probe, or by the first run whose reply shows it. The probe reaches one deployment, so another is often confirmed only by a run. A fingerprint no reply has shown stays unconfirmed, and the report says so.
- Each attempt records how many turns each fingerprint served. The export's `deployment_shares` and the report's "Deployments" section give, per model, each fingerprint's count and share of the analysed turns and runs, and how many runs more than one deployment served.
- The set is not in any model's digest in the campaign fingerprint (C48): deployments of one checkpoint and its flags are interchangeable. models.toml's own hash still is, so a hand-run campaign resumed under an edited set is refused as a changed configuration. A model without the key is checked, recorded and fingerprinted as before.
- **An elastic campaign keeps the set in its ledger** (C48): `create` takes models.toml's set as each model's first declarations, and from then on the set grows only with `python -m expcore.campaign.elastic declare LEDGER --model M (--fingerprint F | --none) --reason TEXT --actor NAME`, never by editing models.toml. Each lease carries the set at its issue and its run is judged by it strictly: a reply with no fingerprint is undeclared unless `--none` was declared for the model, so declare `--none` before the first lease of a model whose endpoint emits none (and of the example's stubs). A run that sees an undeclared value is set aside and its model paused, with no new lease, until each value it saw is declared; `status` shows the pause and the values.

The key takes a list of fingerprints as your endpoint reports them; the `anthropic` backend records none, so it cannot take the key. The example's stubs report no fingerprint and declare none; a real model's entry would read:

```python
import tempfile

from expcore.config.models import load_models

with tempfile.TemporaryDirectory() as scratch:
    table = Path(scratch) / "models.toml"
    table.write_text(
        """
[models.relay-large]
backend = "openai_compat"
api_id = "vendor/relay-large"
base_url = "https://llm.example.invalid/v1"
key_env = "RELAY_KEY"
status = "frozen"
accepted_fingerprints = ["fp-southern-deploy", "fp-northern-deploy"]
""",
        encoding="utf-8",
    )
    relay = load_models(table).resolve("relay-large")
assert relay.accepted_fingerprints == ("fp-northern-deploy", "fp-southern-deploy")  # a set: kept sorted
assert study.models.resolve("alpha-stub").accepted_fingerprints == ()  # checked against a baseline, as before
```

### Caps on a run's time

Two clocks bound a run, and they count different things. Both are set in `[agent]` of `campaign.toml`.

**The time cap, `time_cap_s`, counts the agent's own time:** the seconds elapsed since the loop started, minus the seconds spent in an open wait on infrastructure, minus the cleanup of a call the loop cut. A provider or a model backend opens a wait with `async with ctx.infrastructure_wait(kind)`, and the kinds are a closed list, `expcore.plugin.WAIT_KINDS`:

| Wait kind | What it excludes from the agent's time |
|---|---|
| `model_retry` | retries of a model request and the backoff between them |
| `lease_queue` | waiting for a slot or a lease |
| `sandbox_lifecycle` | the start-up and the teardown of the sandbox |
| `toolserver_lifecycle` | the start-up and the teardown of a tool server |

Nothing the agent's own call does is a wait. Executing a tool, reading data and a federation operation the agent triggers count against the cap however long they take. A run that reaches the cap ends as `time_cap`, the agent's own outcome.

**The ceiling, `ceiling_s`, counts wall-clock time, waits included.** A run whose elapsed time reaches it ends as an infrastructure failure of the kind `ceiling`, so a wait that hangs cannot hold a run for ever. Without a key the ceiling is 3 times the cap. `ceiling_s = 90` gives it in seconds and `ceiling_factor = 3` as a multiple of the cap; a file gives at most one, and the ceiling may not be below the cap. When one reading finds both passed, the cap decides and the run ends as `time_cap`. A `ceiling` run is set aside like any infrastructure failure: it is not scored as the agent's, it counts against `max_attempts`, and the run is attempted again.

```python
import tempfile

from expcore.campaign.config import load_campaign
from expcore.config.loading import ConfigError


def campaign_with(*lines):
    """The example's campaign.toml with `lines` added to its [agent] table, loaded on its own."""
    text = Path("my-study/campaign.toml").read_text(encoding="utf-8")
    with tempfile.TemporaryDirectory() as scratch:
        file = Path(scratch) / "campaign.toml"
        file.write_text(
            text.replace("time_cap_s = 30\n", "time_cap_s = 30\n" + "".join(f"{x}\n" for x in lines)), "utf-8"
        )
        return load_campaign(file)


agent = study.campaign.agent
assert (agent.limits.time_cap_s, agent.ceiling_s) == (30.0, 90.0)  # no key: 3 times the cap
assert campaign_with("ceiling_factor = 1.5").agent.ceiling_s == 45.0
lowered = campaign_with("ceiling_s = 45")
assert lowered.agent.ceiling_s == 45.0
assert lowered.caps() != study.campaign.caps()  # the ceiling is in the caps, so in the campaign's fingerprint
for lines, reason in [
    (("ceiling_s = 29",), "not below time_cap_s"),
    (("ceiling_s = 45", "ceiling_factor = 1.5"), "give one"),
]:
    try:
        campaign_with(*lines)
        raise AssertionError(f"{lines} was accepted")
    except ConfigError as error:
        assert "[agent]" in str(error) and reason in str(error)
```

The ceiling is in the campaign's fingerprint, so changing it on a campaign that has started needs a new store, like any other cap. The two spellings of one ceiling are two fingerprints, since each records what it was given: `ceiling_factor = 3` is the default and keeps its fingerprint, and `ceiling_s = 90` on a cap of 30 s does not.

**On the Onedata platform, the ceiling also sets how long a run's tokens live.** The executor passes the loop's own ceiling to the platform, `platform.launch(ctx, ..., ceiling_s=study.campaign.agent.ceiling_s)`, and the run's tokens are minted to live that long plus the margins of `[tokens]` in `platform.toml`: 900 s after the ceiling, and 300 s of headroom for the start-up between the mint and the tool server's start, **the ceiling plus 1,200 s** at the defaults. The window covers the start-up, the loop up to its ceiling, and what follows it: the tool server's stop and its check of its token. A platform with `[faults]` declares its own `margin_s`, at least the least its restore needs, refused at load below it ([The token margin](#after-an-outage-the-session-gate-and-the-link-heal)); the margin is added after the ceiling whatever the ceiling is, so a lower ceiling shortens the window and never the margin. The run's metadata and every line a mint writes to the slot's journal record `ttl_s` (the lifetime the tokens were minted for) and `ceiling_s`. The tool server takes the ceiling its token was minted for: `platform.tool_server(ctx, sandbox)` needs no argument, and another ceiling is refused.

A slot, the pair of users a run leases, is free again once its tokens can no longer be used: when a revocation of them at the run's end is confirmed and settled, or else when they have ended and the probe's margin of 60 s has passed ([Lease slots](#lease-slots-on-the-onedata-platform)). Where a run's tokens are not revoked at its end, **a slot is held for the token window plus 60 s from its mint, however short the run**. With a time cap of 600 s:

| Ceiling | Token window | Slot held | Most runs a day from a group of 4 slots |
|---|---|---|---|
| 1,800 s (the default, 3 times the cap) | 3,000 s | 3,060 s | about 113 |
| 900 s (`ceiling_factor = 1.5`) | 2,100 s | 2,160 s | 160 |
| 720 s (`ceiling_factor = 1.2`) | 1,920 s | 1,980 s | about 174 |

**To plan a calendar**, count the two bounds separately. A run's loop lasts at most the ceiling, and typical runs are much shorter, so the campaign's length follows how long runs usually take (the `totals.agent_s` and `totals.infra_wait_s` of a pilot's records). Where the slots of a rights group are fewer than the runs you want in flight, the table is the bound instead, because a slot waits out its window whatever its run did.

**Lower the ceiling as a fallback**, when a deployment does not revoke a run's tokens at its end, or cannot confirm that it did, and slots limit the throughput: a lower ceiling shortens every window. It has two costs. It needs a new store, so decide before the first run. And a run whose agent time and waits reach the ceiling before its agent time reaches the cap ends as `ceiling` and is attempted again, so set the ceiling above the cap by the waits you will accept, which a pilot's `infra_wait_by_kind` shows. A ceiling equal to the cap (a factor of 1) ends every run that waited at all and then used up its time. Where tokens are revoked when the run ends, leave the default.

### Bounding a tool server's call

A tool call's only bound in the loop is the agent's time left. A tool server that hangs mid-run therefore waits out the whole cap, and the run is scored as the agent's time cap. If your conditions differ in how many tools they call, such hangs fall on them unevenly and bias the comparison. `[agent] tool_server_call_bound_s` in `campaign.toml` declares a bound on one call to a tool server, in seconds: positive and finite, and optional.

- It is for tool servers only. The bound reaches the calls of a provider that is a tool server (an MCP server, `McpToolProvider`), and no other call. A code cell, and any tool that is not a tool server's, is handed the agent's time left whatever you declare for this key (a limit on one code cell is a key of its own, below): the bound never caps what the agent's code may run for, and the model is told what it is told without the key when a cell runs long. The record's `agent_config.tool_server_tools` lists the tools the bound reached, so you can check that your code tool is not among them.
- Each call to a tool server runs under the shorter of the bound and the agent's time left. A call that outlasts the bound first ends as infrastructure of kind `knowledge` (the tool server did not answer, the message naming the tool and the bound): the attempt is set aside, like any other infrastructure ending, and the agent is not charged. A call that outlasts the time left first is the agent's time cap as before, unless the bound had already passed when the loop cut it: that call hung first, and is `knowledge` infrastructure too.
- Pick the bound well above the slowest call that is not a hang, and below the time cap, or it never decides anything. A bound at or above the time cap leaves every call as it was, though it still changes the caps in the fingerprint.
- It is a bound on wall time, and it reaches the tool server as its `timeout_s`. `McpToolProvider` honours it. A tool server of your own that is not an `McpToolProvider` must say `tool_server = True` and bound itself with the `timeout_s` it is handed, or only the time left will cut it.
- Each call's record has `elapsed_s`, the seconds it took, so you can count hangs and what they cost per condition. A condition that declares `knowledge` as its treatment kind scores such an attempt as a treatment outcome, since the failure is of that kind.
- Declare it before the campaign starts. The bound is one of the campaign's caps, which are in its fingerprint, and `campaign.toml`'s hash is in it too, so a store that started without the key is not resumed with it: start a new store. A study that never declares it keeps its fingerprint, its configuration and its behaviour.
- The key was first called `tool_call_bound_s`, and capped every tool call, a code cell too. That key is refused now, with a message naming the new one: drop it, or declare `tool_server_call_bound_s` if a tool server's hang is what you want classified.

```python
import shutil
from pathlib import Path

from expcore.campaign.config import load_campaign
from expcore.config.loading import ConfigError

assert study.campaign.agent.tool_server_call_bound_s is None  # the example declares none
assert "tool_server_call_bound_s" not in study.campaign.caps()["agent"]  # so its caps are what they were

bounded = Path("bounded-study")
shutil.copytree("my-study", bounded)
toml = bounded / "campaign.toml"
original = toml.read_text()
toml.write_text(original.replace("[agent]\n", "[agent]\ntool_server_call_bound_s = 300\n", 1))
declared = load_campaign(toml)
assert declared.agent.tool_server_call_bound_s == 300.0
assert declared.caps()["agent"]["tool_server_call_bound_s"] == 300.0
assert declared.caps() != study.campaign.caps()  # another fingerprint: a store without the bound is not resumed with it

toml.write_text(original.replace("[agent]\n", "[agent]\ntool_call_bound_s = 300\n", 1))
try:
    load_campaign(toml)
except ConfigError as refused:
    assert "tool_server_call_bound_s" in str(refused)  # the old key is refused, naming the new one
else:
    raise AssertionError("the old key was read")
shutil.rmtree(bounded)
```

### Bounding one code cell

An agent's code cell is its own time, so a cell that never returns can spend a whole run: nothing short of the agent's time cap stops it. `[agent] code_cell_bound_s` in `campaign.toml` declares a wall limit on one cell, in seconds: positive and finite, and optional. Declare the same value for every arm, so the limit is part of the setting every condition runs under and not a difference between them.

- A cell that runs past the limit is killed, as every cell is at its time limit, and the agent is told so as that cell's result: an error whose text says the code ran past its limit and was killed, with the output the cell printed before it. The run goes on with the agent's next turn. It is the agent's own outcome, never infrastructure, and the cell's time is charged to the agent.
- Pick the limit well above the slowest cell that is not a runaway: the sandbox spends a few seconds of it on setup, so a limit of only a few seconds leaves a cell no time to start. A cell is handed the shorter of the limit and the agent's time left. A cell that reaches the time left first is cut by the loop, as it is without the key: a time cap. A limit at or above the time cap leaves every cell as it was, though it still changes the caps in the fingerprint.
- The limit is for the code tool only. It does not touch a tool server's calls, which have their own bound (`tool_server_call_bound_s`, above), and the old `tool_call_bound_s` is still refused. Docker and Apptainer sandboxes report a killed cell the same way, so the text and the record do not depend on the backend.
- The record's `agent_config.code_cell_bound_s` holds the limit and `agent_config.code_cell_tools` the tools it reached. A cell that outlives its kill is still infrastructure (`cell_unkillable`) and ends the run, with one exception (O97): when a backend that can restore its mount aborted it, and every process left was blocked on a file of a provider the study's own manipulation holds down at that moment, the cell is the agent's time limit too. The agent is told the same timeout, its clock is paused while the mount is restored, and the run goes on. Any other process left (a wait between two providers that are up, a read of the agent's own work directory, nothing the study holds down) ends the run as before. Either way, the cell's call carries `cell_deadline` in the record: how the deadline ended, what each process left was blocked on, and whose block the verdict made it.
- Declare it before the campaign starts: the limit is one of the campaign's caps, which are in its fingerprint, and `campaign.toml`'s hash is in it too, so a store that started without the key is not resumed with it: start a new store. A study that never declares it is unchanged, byte for byte.

### Bounding one model request

A model request's only bound in the loop is the agent's time left. Replies are not streamed, and the client's read timeout is never shorter than the time cap plus 60 s. An endpoint that takes a request and never answers therefore holds the run until the agent's time cap, and the run is scored as the agent's time cap. With a cap of several hours, that is hours of a slot spent on a run that says nothing about the agent. `[agent] model_request_bound_s` in `campaign.toml` declares a bound on one request, in seconds: positive and finite, and optional.

- A request with no reply by the bound is given up and never sent again. The attempt ends as infrastructure of kind `endpoint`: it is set aside and charged, and the run is attempted again up to `max_attempts`. The record's failed request names the bound, and `route.abandoned_request` has the reason `request_bound`, with the bound on the request's prompt.
- The bound reaches every request of a step, a resend after a transient error too, while it is shorter than both the agent's time left and the ceiling left when the step starts. Once it is not, the step runs as it does without the key, and a request that hangs is the agent's time cap, or the ceiling, as before. A bound at or above the time cap leaves every request as it was, though it still changes the caps in the fingerprint.
- Pick the bound well above the slowest reply that is not a hang. **2,400 s is the recommended value.** Every completed reply of three earlier campaigns, 51,233 replies, took about 4.7 s at the median, 25 s at the 90th percentile and 75 s at the 99th; the slowest took 952 s, on a long context, and none took over 1,800 s. 2,400 s is 2.5 times the slowest. A study whose models or contexts are slower checks the `latency_s` of each turn in its pilot's records. A bound below the slowest real reply turns slow replies into infrastructure, attempted again instead of scored.
- The core's two adapters, OpenAI-compatible and Anthropic, honour it, and the stub takes it and ignores it (it sends nothing), as does a subclass of it. A campaign that declares the bound and builds a backend with no `bound_requests` method is refused when it admits the model, naming the model, the backend and the bound, so a bound is never in a fingerprint without being armed. A backend of your own (a plugin's `backend_factory`) takes it with a `bound_requests(seconds)` method: the loop calls it before each step with the bound, or None when the bound is not the shorter, and the backend must give a request up at the bound by raising `ModelRequestTimedOut` (`expcore.errors`), never resend it, and report it in `info()["abandoned_request"]`, which is what marks the attempt's usage incomplete.
- Declare it before the campaign starts: the bound is one of the campaign's caps, which are in its fingerprint, so a store that started without the key is not resumed with it: start a new store. A study that never declares it keeps its fingerprint, its configuration and its behaviour.

```python
from expcore.campaign.config import load_campaign

assert study.campaign.agent.model_request_bound_s is None  # the example declares none
assert "model_request_bound_s" not in study.campaign.caps()["agent"]  # so its caps are what they were

bounded = Path("request-bound-study")
shutil.copytree("my-study", bounded)
toml = bounded / "campaign.toml"
toml.write_text(toml.read_text().replace("[agent]\n", "[agent]\nmodel_request_bound_s = 2400\n", 1))
declared = load_campaign(toml)
assert declared.agent.model_request_bound_s == 2400.0
assert declared.caps() != study.campaign.caps()  # another fingerprint: a store without the bound is not resumed with it
shutil.rmtree(bounded)
```

### Prices and the budget

A model's price is `[models.<key>.price]` in `models.toml`, in US dollars per million tokens: `input_per_mtok` and `output_per_mtok`, and optionally `cache_write_per_mtok` and `cache_read_per_mtok`, which are the input price when left out. A model the study hosts itself says `free = true` instead. With a budget, every planned model that is not free also declares its endpoint's context window, `context_tokens`, for the reason given below. `run` refuses to start or resume the campaign without it, naming `models.toml` and the model's key; checking, analysing, reporting and a package's check of a finished study do not need it.

```toml
# my-study/models.toml
[models.alpha-stub]
context_tokens = 8192

[models.alpha-stub.price]
input_per_mtok = 1.0
output_per_mtok = 2.0
```

A price that depends on the prompt's length is two or more `[[models.<key>.price.tiers]]` tables in place of the flat keys, each with those four prices. Every tier but the last has `up_to_prompt_tokens`, the longest prompt it takes, increasing from tier to tier; the last takes every longer prompt. A request, its reply included, takes the prices of the tier its whole prompt, cached part included, fell in. A run's cost is the sum over its requests, from the usage each turn of its record reports, so the cost the campaign charged is the cost its records give again. A model without tiers is priced from a run's totals.

```python
import tomllib

from expcore.config.models import parse_models

LONG_CONTEXT = """
[models.long-context]
backend = "openai_compat"
api_id = "vendor/long-context-1"
base_url = "https://llm.example.invalid/v1"
key_env = "LONG_CONTEXT_KEY"
status = "frozen"
context_tokens = 200000

[[models.long-context.price.tiers]]
up_to_prompt_tokens = 128000
input_per_mtok = 0.25
output_per_mtok = 1.25
cache_write_per_mtok = 0.3125

[[models.long-context.price.tiers]]
input_per_mtok = 0.5
output_per_mtok = 2.5
cache_write_per_mtok = 0.625
"""
model = parse_models(tomllib.loads(LONG_CONTEXT), "models.toml").resolve("long-context")
assert model.price.for_prompt(128_000).input_per_mtok == 0.25  # at the boundary: the lower tier
assert model.price.request_usd(150_000, 2_000) == (150_000 * 0.5 + 2_000 * 2.5) / 1e6  # past it, reply included
```

`[budget]` of `campaign.toml` sets the ceiling, `max_usd`. Before a run starts, the budget gate reserves the most the run can cost, and the run starts only when what was spent, the reservations of the runs in flight and its own fit under the ceiling. What a run can cost follows from its caps in `[agent]`:

- The token cap, `token_budget` (C below), counts each reply's input and output tokens, the whole prompt with its cached part, summed over the run's requests. The budget is checked after each response and before each request, so a run can exceed it by at most one request: the last request goes out while the run is under its cap, and its prompt and reply then count. That request's prompt is within the context window (W, `context_tokens`), its reply within the reply maximum (R, `max_output_tokens`, or the model's own when lower) where the endpoint holds replies to it, and the run then ends as `token_cap`.
- A run makes at most one request more than its tool rounds, so the requests before the last carry at most O = `max_tool_rounds` x R output tokens.
- Let p_out be the dearest output price of any tier and p_in the dearest input price of any tier, the input or a cache price, whichever is higher.

The reservation of one run is then the most its requests within the cap can cost, plus the most the request past it can. For a model **held to its reply maximum**, the requests within the cap cost at most O x p_out + (C - O) x p_in when p_out is at least p_in and O is at most C, and C x max(p_in, p_out) otherwise, which is never more than the whole cap at the dearest rate; the request past the cap adds W x p_in + R x p_out. For every other model the requests within the cap are reserved the whole cap at the dearest rate, C x max(p_in, p_out), and the request past it W x max(p_in, p_out), since only the window holds its prompt and reply together.

A model is held to its reply maximum only when the campaign has shown it, never from the backend's name. Two things must hold: the core's own factory builds its backend, an OpenAI-compatible or Anthropic adapter that sends R as `max_tokens` in every request (a plugin's `backend_factory` may wrap that adapter or replace it, so a model it builds is never held to R); and with a budget, at each start of the campaign, admission sends the model a request with a `max_tokens` of 16 that asks for a long reply, and the reply comes back cut at that limit, its output count within it. A model the probe does not show is still admitted, with the larger reservation and a `reply_cap_not_shown` event; so is a model whose one-token completion at admission comes back with more than one output token, which is marked at once and not sent the probe. A reply that later reports more output than R takes the model off the smaller bound for the rest of the campaign, a resume included: the reply is a `reply_over_maximum` event, every run of the model is reserved the larger bound from then on, those in flight too, and each later request of a run that was reserved the smaller one goes out only while the campaign is within its ceilings. A resend is cleared again right before it goes out, after the retrier's wait, because the model may have been taken off its maximum during the wait: a top-up reserved by the smaller bound then reserves the rest of the larger one, or the resend is not sent and the attempt is a budget hold.

Two kinds of send are beyond what the token cap counts, and each is **topped up**: a send that failed after it may have been billed (a connection error or a 5xx), which the retrier sends again, and every request after a reply that did not report its input or its output tokens, since the loop counts a missing count as 0 and the cap then no longer bounds the run. A top-up is one request's bound, the same as the request past the cap above. It is reserved against the ceilings before the send goes out, charged at once and never refunded, because what that send cost is unknown; the last failed send of a request, after which nothing is sent again, is charged too. A reply without usage is a `usage_unreported` event. If a top-up does not fit, the send is not made and the attempt ends as a **budget hold**: infrastructure of kind `budget_hold`, set aside and run again when the budget allows, never a treatment, not charged against the run's attempts, and counted per condition and model in the export and the report. The loop's token counting and its `token_cap` ending are not changed. Without a budget nothing is topped up, and no probe of the reply maximum is sent.

Every model's one-token completion at admission must report its input and output tokens, budget or none: the token cap is held from the counts each reply reports, so an endpoint that omits them would be the one model the cap does not bind, and the model is not admitted.

With a budget, admission's probes are paid from it too, at every start of the campaign: each send of the one-token completion and of the probe of the reply maximum, a resend after a failure that may have been billed included, is reserved one request's bound by the window against the ceilings before it goes out and charged in the store at once, and a reply that reports both counts settles it to what they cost at the dearest rates. A send that failed keeps its bound. A probe the budget cannot cover is not sent, and its model is not admitted, its hold saying the budget is spent; a release written for a stopped campaign is taken at the start, before the probes ask for room. The stub sends nothing an endpoint could bill, so its probes are free, and a model without a price is not probed under a budget, which holds it for its unknown cost.

So a run never costs more than its reservation and its top-ups together, as long as the endpoint refuses a request longer than its window and, for a model held to R, applies the `max_tokens` it is sent; a reply found past R is itself outside that guarantee, and every request after it is covered. What was priced by R before that reply was seen falls inside the same limit: a top-up charged by R for a send already made is not raised when the model is taken off R, and an attempt reserved by R whose usage is unknown, an interrupted one among them, is charged that bound, at a restart too, until a reply past R takes its model off it. A stub's scripted usage beyond the model's context window, or a request of a study's own backend that outgrows it, is outside it too. An attempt killed before its usage was recorded, or whose usage is unknown, is charged its reservation, and its top-ups on top. Which bound that is, by the reply maximum or by the window, is written on the attempt's row when it starts, so a later start charges it the same before admission has shown any model held to R, and a start that shows its model held does not charge an attempt reserved by the window less; a model taken off R charges its attempts by the window, whatever their rows say.

For the tiered model above, with a 10M-token cap, 30 rounds and replies of at most 8,000 tokens, the upper tier's prices apply. Held to its reply maximum, the replies before the last carry at most 240,000 output tokens at $2.50 per million, $0.60, and the rest of the cap is input at its dearest rate, the cache write's $0.625, $6.10. The request past the cap adds a 200,000-token prompt at $0.625 and an 8,000-token reply at $2.50, $0.145, which is also what each of its top-ups is charged. The reservation, $6.845, is far below the $25.50 the model is reserved when it is not held: the whole cap and the whole window at $2.50. The example's stubs are never held, and reserve their whole cap and their whole window at the dearest rate:

```python
from expcore.campaign.attempt_bounds import bound_usd, cap_bound_usd, overshoot_usd, request_bound_usd
from expcore.config.models import Limits

limits = Limits(
    max_tool_rounds=30, time_cap_s=600.0, token_budget=10_000_000, output_cap_chars=8000, max_output_tokens=8000
)
assert round(cap_bound_usd(model, limits, reply_capped=True), 6) == 6.70  # 240,000 x 2.50 + 9,760,000 x 0.625
assert round(overshoot_usd(model, limits, reply_capped=True), 6) == 0.145  # 200,000 x 0.625 + 8,000 x 2.50
assert round(bound_usd(model, limits, reply_capped=True), 6) == 6.845
assert round(request_bound_usd(model, limits, reply_capped=True), 6) == 0.145  # one top-up
assert round(bound_usd(model, limits), 6) == 25.5  # not held: (10,000,000 + 200,000) x 2.50, per million

alpha = study.models.resolve("alpha-stub")
assert round(bound_usd(alpha, study.campaign.agent.limits), 6) == 0.056384  # (20,000 + 8,192) x 2, per million
```

**Work out one run's reservation before you set a ceiling: a ceiling below it admits no run.** The gate starts a run only when what was spent, the reservations of the runs in flight and this run's own fit under every ceiling that applies, `max_usd` for the campaign and the model's own `per_model_usd`, if it has one (`campaign/gate.py`). With nothing spent, a ceiling under one run's bound therefore holds every run of that model from the first assessment, however many runs the plan asks for. The bound is the figure above, at the dearest tier of a tiered price, and it follows from the caps in `[agent]` and the model's context window and reply maximum, so a study sets the caps and the ceiling together. For the example's `alpha-stub`, whose bound is 0.056384 USD, a `max_usd` of 0.05 holds all of its runs. The hold is recorded as a `budget_hold` event with its stop's serial and says what is over, here `the campaign: 0.06 USD (spent 0.00 + in flight 0.00 + this run 0.06) is over the ceiling of 0.05 USD`. It is a hold and not a failure: no run of the model starts, the call's summary lists the hold (`RunSummary.holds`), and a later start assesses the ceilings afresh. Raise the ceiling, or lower the bound with `token_budget`, `max_tool_rounds` or the reply maximum, and run again. `campaign.toml` sets no release file, so a hold there ends only when the figure fits; a `max_usd` of 0 is refused when the budget is built, and a model with no price that is not free is held too, since its cost is unknown.

```python
# a ceiling of 0.05 USD sits below one run of the example's stub, so the gate would hold every run of it
assert bound_usd(alpha, study.campaign.agent.limits) > 0.05
```

### An attempt a kill interrupted, and a budget hold after a kill

An attempt killed before its result was stored (the dispatcher killed, its host gone) is `interrupted`, and its run is run again. With a budget it is charged what it recorded, not its whole bound (C05): each attempt keeps a **call log** in the store as it runs, a count of the requests it sent, each written before it goes out, and the counts each reply reported, written when it arrives. At the next start, recovery records the basis it is charged on (`spend_basis`):

- `measured`: every request it sent was answered, so it is charged the replies' counts at the model's price, each request at its own tier, cache writes and reads at theirs;
- `measured_plus_inflight`: one request was sent and not answered, so it may have been billed in full: the replies' counts plus that request's bound, the same figure as a top-up (`request_bound_usd`, $0.145 for the tiered model held to its maximum above);
- `bound`: its whole reservation, as before, whenever the log cannot say what it spent: no budget (no log is kept), a kill before its first request, a reply that left a count out or that the backend could not read, or a log that cannot be read or does not add up.

Its top-ups are charged on top, as for every attempt. Nothing recorded is ever charged less, and an interrupted attempt is never part of the estimate of what a run costs. The log sees the requests the core's recording makes (`record_run`), as the record does: an executor whose requests bypass it leaves an empty log, which is charged the bound.

An attempt that fails before it sends a request is not charged its bound. When your executor raises before its loop ends (a fault that could not be induced, a state file that cannot be read, a failure of your own before the first request), the attempt's call log is readable and holds no request, the attempt took no top-up and its backend's own count of its requests, `requests_sent`, is 0, so the attempt costs 0, its row and marker say `measured` and an event `usage_measured_zero` gives the reason, "no model request in a complete journal". Two such failures no longer spend a model's budget when its bound is about half its ceiling. A log that is unreadable or incomplete, a send with no reply, a top-up and a backend that counted a request keep the bound. The count is `requests_sent`, which the core's adapters keep; **a backend of your own that sends requests should keep one**: the log sees only the requests the core's recording makes, so without a count an empty log cannot be told from that of an executor that sends another way, and such an attempt keeps its bound.

A store that is put back from a copy can hold a shorter log than the attempt went on to spend. So a store that was ever run with `--spend-journal` (the journal has a line per request and per reply, which a resume sums by attempt), or that was put back from a snapshot or an archive (the restore marks it), trusts its own log only once the start has counted its own journal: recovery records `bound`, and the count raises it to what the journal's log says (an event `spend_basis_confirmed`). Resume such a store with its journal directory, as the shard driver does; resumed without it, its interrupted attempts stay at their bound. An attempt the journal holds and the copy lacks is charged from the journal's log in the same way. A store that never ran with a journal is taken to be the store that ran its attempts: never copy one back from a backup and resume it, since everything spent after the copy, its logs included, would be lost.

The export lists every interrupted attempt with its basis and its log's size (`interrupted_spend`, once any attempt records a basis), `lost_in_kill` says the basis of each lost attempt, and the report has a section "Interrupted attempts' spend", counting them per model by basis.

**When a batch is held on budget after a kill**, a hold whose figure the kill inflated is lifted by resuming the campaign: `run STUDY` (or the shard driver's `step --resume`). The budget gate assesses the ceilings afresh before every dispatch from the store as it stands, with each interrupted attempt charged by its basis; a hold that is no longer over its ceiling ends at the first assessment with a `budget_hold_over` event, and stderr says the hold ended. Nothing else lifts a hold, and nothing should: never edit the store's `budget_holds`, an attempt's log or its basis by hand, since the gate recomputes the figure every time and a hand-made change can only make it count less than was spent. If the resume still holds the model, the figure is over its ceiling with every attempt charged as well as the store can say; the `recovered_interrupted` event counts the interrupted attempts by basis, and the export's `interrupted_spend` names those at their bound. A study's `campaign.toml` has no release file and its budget is in the campaign's fingerprint, so the remaining runs stay pending (exit status 3) and the analysis counts them as unfinished; spending more means a new campaign with the budget it needs.

**A release file in a campaign built in code.** `campaign.toml` names none. The study pipeline gives the harness-error stops of every campaign it builds the file `out/release.txt` (section 4, "A harness defect stops its model until you release it"), and a campaign built in code may name another (`HarnessStopConfig.release_file`). Budget holds have no such default: `Budget.release_file` is set in code only, and needs a `release_step_usd` above 0. Each stop is ended by one line, `<name> <serial>`, which its hold prints: `dispatch of m1 is stopped by harness errors (stop 3.k7f2qd9a; to end it, write the line 'm1 3.k7f2qd9a' in the harness stop's release file, release.txt in the campaign's output directory)`. Copy that line into the file. A bare model name or `ALL`, the form before serials, ends nothing, nor does the line of an earlier stop, and the file's time does not matter; a refused line is named in a warning with the line to write. The format is in [Release files](interfaces.md#release-files).

### An abandoned request

When a run gives up a request in flight, the record cannot say what it cost. Its `route.abandoned_request` holds the bound the adapter took when it built that request: `prompt_bound_tokens`, `prompt_bound_by` (`bytes`, or `window` where the byte assumption cannot be used: the first request, a reply that left a count out, a conversation in which a reply reported more than its bound), and the `reply_max_tokens` it carried. A cost scorer that charges an abandoned run for that request prices it with `abandoned_request_bound`, in place of the window and the reply maximum, and reports which basis it used. The budget gate does not read it, and the reservation above is unchanged. Pass `reply_capped` from the record's own totals, which say whether the attempt was held to its reply maximum; a record with neither field was not.

For the tiered model above, a run that had sent 100,000 tokens when its next request was given up has a bound of 100,500 tokens, and the prompt cannot reach the upper tier. The request is at most that prompt and a reply of 8,000 tokens at the lower tier's dearest rates, $0.0414, where the window's bound, which reaches the upper tier, is $0.145:

```python
from expcore.campaign.abandoned_bound import abandoned_request_bound, held_to_reply_maximum

entry = {
    "reason": "read_timeout",
    "usage": "unknown",
    "prompt_bound_tokens": 100_500,
    "prompt_bound_by": "bytes",
    "reply_max_tokens": 8000,
    "window_tokens": 200_000,
    "bound_checked": 3,
    "bound_exceeded": 0,
    "bound_unreported": 0,
    "bound_overlapped": 0,
}
totals = {"reserved_capped": True, "reply_cap_unheld": False}  # as the record's totals say
tight = abandoned_request_bound(model, limits, entry, reply_capped=held_to_reply_maximum(totals))
assert (tight.request_bound_tokens, tight.prompt_by, tight.reply_by) == (108_500, "bytes", "reply_maximum")
assert round(tight.request_bound_usd, 8) == 0.04140625  # 100,500 x 0.3125 + 8,000 x 1.25, per million
assert (tight.tripwire_checked, tight.tripwire_fired_before) == (3, False)  # what the tight bound rests on
loose = abandoned_request_bound(model, limits, {"reason": "read_timeout", "usage": "unknown"}, reply_capped=True)
assert (loose.prompt_by, round(loose.request_bound_usd, 6)) == ("window", 0.145)  # an older record: `overshoot_usd`
assert (loose.tripwire_checked, loose.tripwire_fired_before) == (None, None)  # not recorded, which is not a clean run
```

The basis says what its bound rests on: `tripwire_checked`, the requests of that model in that run that were bounded by bytes and tested against the reply that came back, and `tripwire_exceeded`, `tripwire_unreported` and `tripwire_overlapped`, the replies that reported a prompt above their bound, the replies that left a count out and the requests built while another was in flight, each kept as its own count. `tripwire_fired_before` is true when any of the three is above zero. Report them beside the cost: a tight bound with `tripwire_checked` of 3 and nothing fired rests on three tests, and one with 0 rests on none. The counts are None for a record that lacks them, never 0.

The byte bound rests on three assumptions, derived in [`interfaces.md`](interfaces.md#the-request-given-up): a token stands for at least one byte of the text it was read from, a reply's reported prompt is the whole prompt it was billed, and the history only grows (checked by digest, with the window as the answer when it fails). Every completed request tests the first, and a conversation in which a reply reported more than its bound is bounded by the window from then on, so check `tripwire_exceeded` (the entry's `bound_exceeded`) before trusting an entry. A backend of your own that does not record the bound keeps the window's.

### The platform file and the day-0 command

A study on the Onedata platform writes one `platform.toml`. [`interfaces.md`](interfaces.md#the-platform-layers-configuration-file) lists every table of it, which are required and which are not, the keys each takes, and the rule for credential files: each, the admin's and every user's, is a regular file you own with no group or other permission bit (mode 0600), or the file is refused when it loads. Before a study depends on the federation, run the day-0 checks against it with `uv run python -m expcore_onedata.day0 platform.toml --out <directory>`. The read-only checks (reachability, health, tokens, the content type and the listing of each space) need no consent. The checks that change state, the refusal of a write on the data path and the placement round trip, report unknown and send nothing until `EXPCORE_LIVE_MUTATE=1` is in the environment, and the outage check, which takes a provider down, also needs `EXPCORE_LIVE_FAULTS=1` and `sanctioned = true` in `[faults]`. The exit status is 0 when every check passed, 1 when one failed, 3 when none failed but something could not be measured (unknown is never a pass), and 2 for a usage or configuration error. [The day-0 section of `interfaces.md`](interfaces.md#the-platform-layers-day-0-command) has each check, what it needs and when it reports unknown.

### The federation's certificate

On the Onedata platform four clients talk to the federation: the platform layer's REST client, the data gate that carries the agent's REST data path, oneclient in the mount sidecar, and the MCP tool server. All four take their certificate check from one `[tls]` table of `platform.toml`, so no two can check differently. Without the table, every client verifies the federation's certificate against its own default CAs, which is right for a federation with a publicly trusted certificate. A federation whose certificate no default trusts, such as a self-signed one, takes one of two modes:

- **`ca_file`**, preferred: `ca_file = "federation-ca.pem"` names a CA bundle the federation's certificate chains to, relative to `platform.toml`. Verification stays on, against that bundle. The bundle must hold certificates and no private key. No client reads the file you named: its bytes are hashed when `platform.toml` is loaded, read once more for each run and refused unless they have that hash, and every client gets those bytes, the REST client in memory and the gate, the sidecar and the tool server as the run's own read-only copy. A bundle replaced after the load is never trusted; a run started after it is refused until `platform.toml` is loaded again.
- **`insecure_tls`**: `insecure_tls = true` turns verification off for all four clients. It is for disposable test federations only: anyone on the path to the federation can then read and alter the data and the tokens. While it is on, every health reading ends with a warning.

The two keys never go together, and the per-client keys of earlier versions (`insecure_tls` under `[toolserver]`, `tls` under `[sandbox.mount]`) are refused at load. Each run's sandbox metadata records the mode, `verify`, `ca_file` with the bundle's SHA-256, or `insecure`, and never the bundle's path or contents. To make the mode part of the campaign's fingerprint, the plugin passes the platform's half of it, `StudyPlugin(..., platform=config.fingerprint())` with `config` the loaded `platform.toml`; a resume under another mode or another bundle is then refused. With `[faults]` the same call also carries the fault injector's sanction and, for each provider it may take down, the provider's label with the SHA-256 of its service's name, so a resume that adds or drops `[faults]`, changes the sanction or takes another service down is refused too; the injector's waits and its journal's place are not part of it.

### Data paths on the Onedata platform

A study selects each condition's data path through its data-path factor, `data_path` unless the study names another with `[study] data_path_factor` in `study.toml` (a study that already calls it `path`, or anything else, sets `data_path_factor = "path"`: a key naming a factor the study declares, else refused at load, so renaming the factor, which would change every run key and the campaign fingerprint, is never needed, and a study that sets no key is exactly as it was; the core and `SandboxPlatform(..., data_path_factor=context.study.data_path_factor)` read the factor from that one name, and the plugin passes the platform's own `StudyPlugin(..., data_path_factor=platform.data_path_factor)`, so that a campaign whose platform was built without the name its study declares, or with another, is refused at its start, naming both, and never left to read the default): the condition gives the factor a level in the study's own words, and `[sandbox.data_paths]` of `platform.toml` maps each level to a kind, `mount` (a read-only mount of the space), `rest` (the REST interface, through the data gate) or `none`. A REST level can also name how its listings are served, as a table in place of the kind:

- `level = "rest"`, or `listing = "paged"`: a listing is the server's page, as it comes. The official client's `ls` reads one page, so a directory of more than 1000 entries shows its first 1000.
- `level = { kind = "rest", listing = "complete" }`: the gate answers every listing with all of the directory's entries, as one last page. A listing it cannot serve whole (past 64 MiB or 10,000 pages) ends the run as `data_gate_integrity`, so the run is set aside and never scored on a part of the directory; a listing that names where to start (`token`, `index`, `offset`) gets a 400 the agent reads.

A complete listing is complete only for a directory that does not change while the gate reads it, since Onedata gives a listing no snapshot. Keep the study's data fixed while runs read it, as a study's data should be anyway. An entry another client adds during the read makes one entry come twice, and the gate refuses that listing with a 502. An entry removed during the read can make another one drop out of the answer unseen, and nothing shows that it happened.

An agent on a REST level can use the published Onedata client, `onedatarestfsspec`, installed in its image, with no setup of its own. Its environment holds what the client reads: the zone's host in `ONEDATA_ONEZONE_HOST` and, in `ONEDATA_TOKEN`, a placeholder rather than a token. The client will not start without a token, and the data gate drops whatever token the agent sends and adds the run's own. The placeholder is `placeholder` unless `[sandbox] placeholder_token` in `platform.toml` names another (1 to 128 printable ASCII characters, no white space). The agent can read it, so a study that checks the words its agent sees can choose one that passes the check; a value equal to the run's token refuses the run. Write the client's URLs with three slashes, `onedata:///my-space/dir/file`, because the client takes the first name after `onedata://` as a host and drops it. On an HPC federation a REST level takes the layout `deploy/hpc-federation/layouts/pilot-shape-rest.toml`: the pilot's, with a REST level (named `rest`, beside the mount level `mounted`), the content check file the pre-campaign check reads (`hello.txt`, written by the layout's own baseline) and the cell's 443 mapper as a pinned preload, which the site declares with `HPC_GATEPORT` and `HPC_GATEPORT_SHA256` (the HPC README, "Site configuration"). A study whose `data_path` levels are named otherwise gives its own copy of the template its own names.

The client checks the gate's certificate against the certifi bundle in the agent's image, not against the CA variables the sandbox also sets, so each REST run finds that bundle and mounts it with the run's CA appended. The run's metadata records `certifi` as `run_ca_added`, or `not_in_image` for an image without certifi, which starts all the same, but any client that relies on certifi then cannot verify the gate. An agent that uses another HTTP client, with a CA bundle of its own, needs that bundle's path in the image declared in `[sandbox] trust_paths`, which gets the run's CA the same way.

Two conditions that differ only in the listing mode are two levels of the factor, so they can run side by side in one campaign. The run's metadata records the mode, and `config.fingerprint()` holds every level's kind and mode, so changing a level's data path or its listing between starts is refused like any other change of the experiment. `listing` on a mount or `none` level is refused at load. What else each data path guarantees is in [`interfaces.md`](interfaces.md#the-platform-layers-sandbox).

**Set how long the gate waits on a hung read from what a healthy run measured (O85).** The gate gives up an upstream read that stays silent for `[sandbox.gate] upstream_read_timeout_s` seconds. Left out, that is 14,400 s (4 h, the published client's own read timeout), so the gate never fails a read before the client would, and an agent's read through an outage can last 4 h unless the run's own limits end it first. A shorter value makes the gate the one that ends the read, after that long, with a 502 the agent reads; the gate counts it under `gate_5xx` (or `gate_resets`, when the answer had begun) in the run's gate errors and never sends the request twice. That decides what an agent in an outage sees, so it is part of the experiment: every condition has the platform's one value, a changed value is refused at a resume, and a platform that declares nothing is as it was.

Choose it from your own measurement, never from a guess:

1. Run a healthy campaign slice on the data path and read the slowest relayed request. On the HPC backend that is `infrastructure_facts.rest_request_durations.max_duration_ms` (with `over_10s`, `over_30s` and `over_60s` counting the slow ones); on Docker the same figure is each line's `duration_ms` in `gatelog/requests.jsonl`. Include the largest file your agent reads.
2. Declare a value several times that longest healthy request, in seconds, rounded up: a healthy read the gate cuts short is the gate's error in every run, not the platform's. A study whose agent should not wait for an outage longer than a few minutes sets a few hundred seconds; one that wants the outage to outlast the run leaves the default.
3. Read `infrastructure_facts.gate_upstream_read_timeout_s` of any REST run to confirm the gate was given the value you meant (the effective number, the default's included), and keep the measurement beside the campaign, since a later reader needs it to judge the value.

For example, `upstream_read_timeout_s = 600` under `[sandbox.gate]` in `platform.toml` (1 to 86400; the longest healthy read measured was well under 150 s).

A value above 14,400 s changes nothing an agent sees, since the client gives up first. The table is refused where no data path is rest. The gate's 60 s connect timeout is not set here.

### How the sandbox reaches the federation

The agent's container never reaches the federation itself. It sits on an internal Docker network of its own, drawn from `[sandbox.network] pools`, with no route out and no peer but the data gate on the REST path. On the mount path its one way to the data is the read-only mount, and every hop of that path belongs to another container or to the host:

| Hop | Who holds it |
|---|---|
| the agent reads `[sandbox.mount] path` | a read-only bind of the run's mount directory on the host into the agent, with slave propagation; the agent has no token, no `/dev/fuse` and no capability |
| the run's mount directory on the host | a shared bind mount the sandbox makes, so the FUSE mount made inside the sidecar appears there and from there in the agent |
| oneclient's FUSE mount | the oneclient sidecar: the only container with `/dev/fuse` and `SYS_ADMIN`, and the only one holding the data-path token, which it reads from a file bound into it read-only, so `docker inspect` never shows it; read-only (`-o ro`) |
| oneclient to the local provider | the sidecar's network, below; TLS as `[tls]` says, with the run's read-only copy of the `ca_file` bundle |
| the local provider to the provider that holds the bytes | the federation's own network: a block the local provider lacks is fetched on demand from a provider that holds it, without the sandbox taking part |

On the REST path the agent's one way to the data is the data gate:

| Hop | Who holds it |
|---|---|
| the agent's client asks for the zone or the local provider by name | the agent's `/etc/hosts` (`--add-host`) resolves both names the gate serves to the gate's address on the sandbox's network; the agent trusts the run's own CA alone, holds no token and has no capability |
| the gate terminates TLS for those names | a certificate per name, signed by the run's CA; the keys are root's and owner-only on the host, and the gate, root with every capability dropped but `NET_BIND_SERVICE`, reads them and its token file and nothing another user owns |
| the gate to the zone and the local provider | the gate's network, below; it applies its policy, adds the token and checks the federation's certificate as `[tls]` says, with the run's read-only copy of the `ca_file` bundle |

Which network the sidecar and the gate are on depends on how containers can reach the federation:

- **Without `[sandbox.federation]`**, the sidecar and the gate start on Docker's default bridge. The sidecar dials the host of the local provider's URL in `[providers]`; the gate serves and dials the hosts and ports of the URLs of `[zone]` and the local provider. This is right for a federation at public addresses, which containers reach as the host does.
- **With `[sandbox.federation]`**, the sidecar and the gate start on the federation's own Docker network instead, never on the default bridge as well, and dial the federation by its names on that network, the names its certificates hold, on port 443 (oneclient's default, and the port a Compose service listens on inside its network). A federation the host reaches at addresses a container cannot use needs this. One example is a Compose deployment that publishes its services on the host's loopback, since inside a container the loopback is the container itself. The gate also joins the sandbox's internal network, where the agent reaches it, and serves the agent the same names, so a client that follows the zone to the provider's registered domain comes back to the gate. The table has three keys. `network` names an existing network of the federation's deployment, never Docker's default bridge, the host's network or `none`. `providers.<name> = "<host name>"` gives the local provider's name there, keyed by `[support] local`; any other provider is refused, and so is a table that no longer names the local one. `zone = "<host name>"` gives the zone's name there; the gate alone dials the zone, so it is required with a rest level and refused without one. The table is accepted only with a mount or a rest level in `[sandbox.data_paths]`. On the Compose federation of `deploy/compose-federation` the names are the ones `facts.json` gives as `domain_on_project_network`, and the network is `<project>_fed`.

**Declare how oneclient reaches storage; never leave it to oneclient's detection.** `[sandbox.mount]` needs `io_mode`, `"proxy"` or `"direct"`, and a mount table without it is refused at load. `"proxy"` reads every space through the provider and needs nothing else. `"direct"` reads the local provider's storage itself and needs that storage mapped into the sidecar (below). There is no third choice, and `extra_args` may not carry either force option. The reason is oneclient 25.0's own detection (`src/cache/helpersCache.h`, `performAutoIOStorageDetection`): started with neither option, it hangs the first read of a second space backed by the same storage, because the code locks a mutex it already holds, and nothing is logged. The rule is general: declare every behaviour of oneclient that it would otherwise decide at run time, and let only fixed defaults stand. The only such decision in the client is the storage's access type, which is why `io_mode` is required and no other option is; its other defaults are constants (`interfaces.md`, "The mount's I/O mode"). Nor does oneclient read anything the argv does not say: the sidecar passes `--config /dev/null`, so the image's own configuration file is never parsed, and removes `ONECLIENT_OVERRIDE` and `ONECLIENT_CONFIG` from its environment, which holds the token and nothing else that sets an option. `extra_args` may not name the config file, the TLS flag, the log directory, the log's buffering (below, with oneclient's log) or an `ONECLIENT_` setting either. The run's metadata records the effective mode and the options the sandbox passed (`mount.io_mode`, `mount.options`), the study's `extra_args` by the names of oneclient's own options and one hash (`<value>` for any other word that starts with a dash), and the SHA-256 of the image's configuration file that is never read (`mount.image_config`). The mode is in the campaign fingerprint, for each mount level, so a resume under the other mode is refused, and so is the resume of a store started before the mode was declared (its levels have no `io_mode`): start a new store.

**Direct I/O: declare the storage, and keep proxy unless placement is shown the same.** A direct mount names each storage of the local provider that the sidecar reads, by its id, with the directory that holds it on the host, and a file the local provider holds in full that every start reads: beside `io_mode = "direct"`, `direct_check_file = "<space>/<path>"` (outside the study's data) and a table `[sandbox.mount.storages]` of `"<storage id>" = "<host directory>"` entries. The storage id is the provider panel's (`GET /api/v3/onepanel/provider/storages`), also a key of `distributionPerStorageBackend` in a file's distribution. The storage must be on a filesystem the sandbox's host shares with the provider (on HPC, a shared filesystem rather than node-local tmpfs), and the agent never gets it: the Docker sandbox binds it into the sidecar alone. On HPC a direct mount is refused ("The mount on HPC", below): HPC mounts are proxy-only until the comparison below passes. The start shows direct I/O in effect or refuses the sandbox: the agent reads the check file whole, but only when the local provider holds all of it, so the check never places a block, and the sidecar's log must say forced direct and hold no line of detection or of a fallback to the provider. The fallback is the reason the log is read: oneclient with `--force-direct-io` still reads a file through the provider when its direct read is refused for permissions, so the storage's modes must let the uid the provider maps the space's users to read it. A file of the data can fall back the same way during the run, so the collection reads the log again and sets aside a run in which a read went through the provider. Each run records the check under `mount.direct`.

Direct I/O changes what the provider sees. It no longer serves the reads of data its storage holds, so a measure of its own proxied reads, or an audit of them, loses those reads; the client still reports each read as a file-read event (unless `--disable-read-events`), which is the client's report, not a read the provider served. Blocks the local provider lacks are still fetched through it and placed on its storage before the client reads them, so block maps and transfers record fetches as under proxy, and the data gate's byte counts belong to the REST path. A study whose placement model was validated under proxy keeps proxy unless direct I/O places the same bytes per read sequence: run `deploy/compose-federation/measure_direct_vs_proxy.py` with the study's read sequences (with `--control` for the proxy-against-proxy noise floor) and switch only on a verdict of yes. Direct I/O is not live-verified until that comparison run passes on a live federation. The I/O mode is in the campaign fingerprint, so one store never mixes the two.

The sandbox never creates, changes or removes the federation's network: a mount or REST run whose network is not on the host is refused before anything exists, and removing the sidecar or the gate at teardown takes it off the network. The agent never joins it. Each mount run's metadata records the kind of network the sidecar was on (`mount.network`: `default bridge` or `federation`), never its name.

### The sandbox on an HPC batch node

On an HPC batch node there is no Docker and no namespace of your own, so set `[sandbox] backend = "apptainer"`. Pin the agent's SIF and the HPC bundle's egress shim and collector in `[sandbox.apptainer]` (`docs/interfaces.md`, "The Apptainer backend on an HPC batch node"), and give the platform the node (`expcore_onedata.sandbox.apptainer.node.LocalNode()`) as its host.

How a run works there:
- Your agent's code runs as one `apptainer exec` per cell.
- The data gate runs on the node's loopback and holds the token; the agent never sees it.
- The harness keeps the memory limit and the sizes of `/work`, `/tmp` and `/dev/shm`. A cell past one of them is killed as `memory_limit` or `disk_limit`, the agent's own outcome. The kill ends the cell, never the run (`scope: cell` on the kill's record): the agent's next cell runs, as after a container's OOM kill on Docker.
- A cell's processes end with it, on this backend and on Docker alike, so the code tool's promise to the model, "State does not carry between calls", holds on both (O72). A worker a cell starts in the background, in a session of its own included, is killed once the cell returns; a study whose agent needs a server across cells has to start it in every cell.
- A process your agent's code hides from the harness (one that makes itself non-dumpable, which the node's `/proc` then hides) is still caught from the cgroup that charges its memory. Its memory, past a margin, kills the cell as `memory_limit`; a hidden child is recorded. Declare the `process_visibility` instrument (below) so the report says so.

These things differ from Docker, and the record says so (`infrastructure_facts`):
- **A memory kill ends the whole cell.** Docker's kernel kills the cell's largest process alone, so a cell whose child was killed may finish there; here every process of the cell is killed. Either way the cell is told it was killed (`memory_limit`) and the run goes on.
- **A disk past its size kills the cell** (`disk_limit`). On Docker the write is refused with ENOSPC and the agent's code sees the error, with no kill. To get that for `/work`, set `work_disk = "image"` in `[sandbox.apptainer]` (O71). `/work` is then an ext3 image of `work_disk_bytes`, and a write past it is refused with ENOSPC as on Docker. The start proves this in a cell, or fails. `/tmp` and `/dev/shm` are still the watch's. The default stays `"directory"` until a live run proves the image on your site's nodes, and an image run is another experiment in the campaign fingerprint.
- **`cpus` is a set of cores, not a quota.** Every cell is pinned to the first `ceil(cpus)` cores of the step's own (a fractional `cpus` is a whole core, and `cpus` above the cores the step holds is all of them) and may use them fully; Docker's `--cpus` is a quota across any cores. The agent's own code can widen its affinity within the step's cores: the watch records a process outside the cell's set (`limits.cpus.widened`) and never kills it.
- **A cell past `pids` is killed.** The watch counts the tasks (threads included) of the run's processes at every poll and kills the cell as `pids_limit`, the agent's own outcome with `scope: cell`; on Docker the fork is refused with EAGAIN and the agent's code sees the error, with no kill. A burst of forks between two polls is not bounded here.
- **`nofile` is as on Docker:** every cell starts with a hard and soft open-file limit of `nofile`, which it cannot raise, and the start proves it from inside a cell (a start whose cell reads another hard limit fails).
- **The gate's memory limit is a poll.** A gate over `gate_memory_bytes` is killed by the watch and the run set aside as infrastructure (the gate's death, `component_defect`), as on Docker; a spike shorter than a poll is missed.
- **Each limit's reading can be unknown** (`infrastructure_facts.limits`: `pinned`, `within`, `set` or `unknown` with its reasons): never `pinned` or `within` for a run whose code hid a process from the harness, or when a poll, a process or the canary could not be read.
- **The network is the node's.** The agent can reach the internet, so declare the `egress` instrument (below).
- **The memory reading can be unknown** (`infrastructure_facts.memory`): `within` only when the harness could show it, `unknown` with its reasons when it could not, and never `within` for a run whose code hid memory from it.
- **A mount data path needs the mount's helper, and is proxy-only.** A sandbox given no helper, or a platform with no `[sandbox.mount]`, refuses a mount run at its start, and the record of a run on such a sandbox lists `mount_refused` among its `infrastructure_facts` (a mount run never does). With the helper the mount runs on the node, guarded and reported ("The mount on HPC", below), and the helper refuses `io_mode = "direct"`: HPC mounts are proxy-only until the direct-I/O comparison passes.

Names resolve as on Docker (`dns: none` in the record): the federation's names resolve from `/etc/hosts` and no other name resolves. Every cell, on either backend, reads the same neutral `/etc/resolv.conf` (no `nameserver`, `search` or `domain` line; a Docker agent's container binds it read-only over the engine's own, which would copy the host's `search` line), and each run records the hash a cell read at its start, `infrastructure_facts.resolv_conf_sha256`, the same value on both. A Docker agent's network is `--internal` with `--add-host` entries and no `--dns`, and measured on engine 29.2.1, before that bind, the engine's embedded resolver answered every outside name with SERVFAIL at once. So the name lookup is no departure; the connect to an outside address is, as the network bullet says (on Docker it fails at once with ENETUNREACH).

The cell's host name is `sandbox` on both backends (O73): `hostname` and `uname -n` in a cell read it, never the batch node's own name or the engine's container id, and `infrastructure_facts.cell_hostname` records it. It is the core's constant, no setting of a study's.

**Give a REST level on HPC the layout's names (O69).** Without more, a REST cell is given the hosts of the URLs of `[zone]` and the local provider, which on an HPC federation are the nodes' FQDNs on port 8443: site details that would reach the agent's environment, its `/etc/hosts`, the gate's certificates and any error text its client prints, and that differ from what a Compose agent sees. Declare the names in `[sandbox.federation]`, as on Docker but without `network`:

    [sandbox.federation]                 # Apptainer: the names the gate serves the agent, on 443; a rest level is required
    zone = "zone.<layout domain>"
    providers.<local> = "<local>.<layout domain>"

The gate then serves and certifies those names on the cell's loopback, where the cell dials them on 443, and dials the URLs behind them. The record says `gate.names: declared`.

**Declare the table only on a federation whose providers registered these names (O73).** The published client finds the provider from the zone's scope answer and dials the domain the provider registered. The cell resolves only the declared names, so a provider registered under anything else cannot be reached, and the name lookup's error would print that name. On an HPC federation of `deploy/hpc-federation`, `up` registers every service under the name its layout declares (the zone's and each provider's `<service>.<layout domain>`), and its URLs, `facts.json` and `platform.toml` hold those names: the services' own names then are the table's. `up` reads each service's `/configuration` back, fails unless it reports its declared name, records it in `facts.json` (`registered_domain`), and **refuses a template whose table names anything but those**, as the file is rendered, naming the table's own names alone. A federation brought up before this, whose providers registered their nodes' FQDNs, has no such record, and a table is refused there: bring it up again.

**The login node reaches the declared names through an address map (O73).** The names resolve nowhere on a cluster, so `up` writes a private map (`secrets/address-map.json`, 0600) from each declared name to the address of its node, and the rendered `platform.toml` names it (`addresses = { file = ..., resolver = ... }`: a line your template carries as `addresses = @hpc_addresses@`, before its first table, which `up` fills; a template without it is refused before anything is submitted, and a render is your template with its slots filled and nothing added). The platform layer's client, the gate and the host mount dial the mapped address while the URL, the TLS handshake, the certificate check and `Host` carry the declared name, so a plugin that loads the file needs nothing of its own: the map is read once, when the platform is loaded, and is no part of the campaign fingerprint (the addresses change at every `up`). A tool of yours with an HTTP client of its own must dial the way the core's does (`expcore_onedata.client.MappedTransport` over `config.addresses`). A Python tool server (onedata-mcp) resolves the declared names the same way: the platform starts it through a launcher `up` copies into the root and the platform file names (`resolver`), as `<your interpreter> -I -B <launcher> <map> -- <your [toolserver] args>`, so `[toolserver] command` must be a Python interpreter and `args` must start with `-m <module>` or a script; it serves Python servers only, and `-I` applies to the server. The tool server is given no `ONEDATA_MCP_NODE_NAMES`, since once the services register the declared names its text is what a Compose federation's is (O73).

**A tool server on the node.** `platform.tool_server(ctx, sandbox)` works as on Docker: the server is a process of your driver's, outside every cell, which no cell can address. The backend gives it a home of the run's own, its temporary files in it (removed when it stops), and the run's tag, and passes it nothing of the driver's environment but `PATH` (`docs/interfaces.md`, "The Apptainer backend on an HPC batch node"). Since the driver runs on the node, the node must hold the server's command (give an absolute path), its venv and interpreter, the checkout `[toolserver] clone` names and `git`, and the conditions' frozen manifests. Only the checkout is pinned, by its commit; the venv and the interpreter are not. `deploy/hpc-federation` renders no `[toolserver]` into a federation's `platform.toml`.

**The tool server reads no `.env` file and starts in an empty directory (O84).** onedata-mcp read a `.env` when it was imported, searching from its installed package up to `/`, so a `.env` in a directory above it (a home directory several studies share, say) could set a setting your launch left unset. Every launch now gives the server `ONEDATA_MCP_DOTENV=0`, which you cannot set or clear, and starts it in a new empty private directory of its own, which is gone when it stops. Two things follow for your `[toolserver]`: name the command's files by absolute path (a relative one no longer resolves against your working directory, and the platform is refused at load, naming the key, for a `command` with a directory part that does not begin at the root, for an `args` entry that is `.`, `..` or begins `./`, `../` or `~/`, and for the script of a Python server; a path like `conf/server.toml` is not seen by that check, so check yours), and pin an onedata-mcp commit that carries the guard (an older one ignores the word). Freeze and check a condition's manifest with `python -m expcore_onedata.toolmanifest freeze platform.toml CONDITION` and `check platform.toml CONDITION`: they start the server through the function the launch uses, so it has the allow-list, hosts, `ONEDATA_MCP_DOTENV=0` and empty directory a run's server has, and they refuse `--pass-env` of a variable the launch sets itself. A manifest you froze before with `python -m expcore.tools.manifest` (which started the server in the environment and directory it ran in) is worth freezing again: if the tools are the same the file does not change, and if they differ the condition's hash in the campaign fingerprint changes, so a store started with the earlier manifest is not resumed with it: start a new store. The core command is still the one for a server you start yourself, and now starts it in an empty private directory too. The launch also gives the server `PYTHONDONTWRITEBYTECODE=1`, a setting you cannot set or clear either, so starting it or checking its manifest writes no `.pyc` into your pinned clone, your virtualenv or the interpreter's library, and your frozen artifacts are as you froze them; if your `args` run Python with `-E` or `-I`, add `-B`, since those options make it ignore the variable.

Run the campaign's driver on the node that runs the cells, since the gate listens on that node's loopback. The campaign fingerprint holds the backend's pins, so a Docker run and an Apptainer run are never one experiment. It holds the kind of storage the federation's providers use too (`[sandbox.apptainer] provider_storage`, `"tmpfs"` or `"shared_filesystem"`, which the HPC driver renders from whether the site binds the providers' storage onto scratch), and each run's record carries it (`infrastructure_facts.provider_storage`): where a provider stores its data shapes a run's I/O timing, so shards on tmpfs and on scratch are never merged and a campaign never resumes from one onto the other.

On an HPC federation of `deploy/hpc-federation`, its shard driver does both for you (O63). The federation's `up` renders `[sandbox]` from the pilot's template with the SIF, the shim and their SHA-256s from `site.env`, checked before anything is held, and `shards.py step` runs your campaign on the agent's node with the federation's `platform.toml` copied beside your `study.toml` and the sandbox's work root made. So your plugin loads `platform.toml` from your study's own directory (beside `study.toml`), never from a path of the federation's, and only where it runs a campaign: `check`, `analyze` and `report` build your plugin on the login node, where your study has no such file. Never put a federation's path in `study.toml`: its hash is in the campaign fingerprint, and every shard's must be the same.

### Reading the run's infrastructure after its loop

When your executor asks, after the agent's loop, whether the data path was healthy (a gate that answered errors, a mount whose oneclient died), read the sandbox, not the backend:

    check = sandbox.infra_check()  # {"containers": {role: ...}, "deaths": [...], "death": [problem lines]}
    errors = sandbox.mount_errors()  # oneclient's warnings and errors, summarised; None without a mount
    log = sandbox.mount_log()  # {"text": oneclient's INFO log, the token as <token>}; None without a mount

The three have the same names and shapes on Docker and on an HPC node (`docs/interfaces.md`, "Reading a run's infrastructure after its loop"). Read them while the sandbox is up, before its collection or after: a component the collection stops itself is judged by its state just before. A state that cannot be read is a problem, never a healthy one, and `{"unavailable": ...}` from `mount_errors()` means the same. `oneclient_log.platform_errors(errors)` counts what is the platform's and not your agent's (O18). `mount_log()` may be read before the agent's first turn too: it is no access the mount guard counts.

`infra_container_check()` and `sidecar_errors()` still work, and warn: rename them. A `docker exec` of your own into the sidecar, or `sandbox.host` and `sandbox.names`, work on Docker alone; `mount_log()` replaces them.

### The federation's window on every run

Build the platform with the federation watch, once, and every run's launch reads the federation for you (O86):

    watch = watch_for(config, fault_settings_of(config), client, zone="<the zone's service>", hpc_command=None)
    platform = SandboxPlatform(config, issuer, host, ..., federation_watch=watch)

`launch` reads the services before the run's sandbox exists, which is before any injection your body makes, and again once your body has ended, before the stop. Both orders of the injector are judged. With its `running` inside the launch (the order `faults.py` documents) the restore is before the second read, and the window reads `restarted`, the restart labelled `outage` and explained by the run's own journal line. With the injection before the launch and the restore after it (`prepared`, `inject`, the launch, the restore) the target is down at both ends and the window reads `held` for it and `stable` for every other service. Either way only the run's own injection explains anything: an injection another attempt left, or a journal line written before owners were recorded, is a finding. After the launch has ended, read `sandbox.metadata()["infrastructure_facts"]["federation_window"]`: the verdict (`finding`, then `unknown`, `held`, `restarted` and `stable`, the worst service's), each service's status and restarts (`outage`, `heal` or `finding`), the findings and the unknowns, by label (`zone`, `providers[i]`). `sandbox.collect()` writes `metadata.json` before the restore, so the `metadata.json` it wrote holds a placeholder (`unknown`, pending); the launch writes the closed window as `federation-window.json` beside it, in each directory `collect` wrote into, so the run's evidence directory carries it. If that directory is inside the batch the replay check reads (R04), the file is one more the check calls `unexpected` unless it is declared as `metadata.json` is: settle that when you turn the watch on. A federation that cannot be read is `unknown` with the reason and never fails the run: your post-check decides what a verdict means (nothing but `stable` is a pass; an S3-shaped run's `restarted` is its own outage, and its `held` is the same outage with the restore still to come: read it with the injector's `restore_verified` in the run's record, as the window cannot vouch for a restore that comes after it, and a held service whose restore then failed is not a pass). A platform built without `federation_watch` reads nothing and records `unknown` ("no federation watch configured"), so your post-check sees the gap and never an absent key (`docs/interfaces.md`, "The platform layer's read of the federation's own services"). On an HPC federation Slurm's accounting trails a stop by seconds, so a read made right after the injector's stop (the second order) waits, up to `accounting_wait_s` of `watch_for` (60 s unless you declare it, 0 to 300), for `squeue` and `sacct` to agree that the stopped step ended; the facts keep the seconds it waited (`accounting_wait_s_used`), and a step they never agree on reads `unknown` (`accounting_lag`), never `held`.

### What the code tool tells the agent of its output

A model reads these strings, and a study freezes them, so they are given exactly. The Onedata layer's code tool keeps the first 1 MiB (1,048,576 bytes, cut at a whole character) of each of a cell's stdout and stderr and drops the rest. When it cut a stream, the text the tool returns ends with a line after a newline, `[output cut by the sandbox: the first K of the P bytes of stdout were kept]`, where P is what the cell wrote and K what was kept, both plain digits; when both streams were cut, the line has the clause for stdout, then `; `, then the same clause with `stderr`. The call's `source_truncated` is then `True`, and the run's record keeps the same numbers (`output_cut` on the cell, `cell_output_cuts` in the sandbox's metadata). A cell that prints 3 MiB gives a text of 1 MiB of its output followed by `[output cut by the sandbox: the first 1048576 of the 3145728 bytes of stdout were kept]`.

Your `output_cap_chars` (`[agent]` in `campaign.toml`) then applies to that whole text, the line included, and the order never changes: the sandbox cuts first, the tool adds its line, and the cap cuts last, from the end, ending the text with `[output truncated: D of T characters dropped by the harness cap]` (a newline before it, counted inside the cap; T is the length of the text the tool returned, not what the cell wrote). So:

- A cap of 2 MiB and 1 KiB (2,098,176 characters) or more never cuts the tool's text, and the model reads the sandbox's line as the last line.
- A smaller cap that can hold the cap's own line (77 characters for this print; a shorter cap cuts the text plain and ends it with no line at all), 8,000 or any other under 1 MiB, cuts the text from its end: the sandbox's line goes with the tail, and the model reads the cap's line alone. With a cap of 10,000, the 3 MiB print above reaches the model as 9,923 characters of its output followed by `[output truncated: 1038741 of 1048664 characters dropped by the harness cap]`. The model is not told that the cell wrote 3 MiB; the record is (`output_cut`, and `raw_text`, which holds the text and the line whole), with `truncated` and `source_truncated` both `True`. So under such a cap, the T in the cap's line counts the characters left after the sandbox's cut, never what the cell wrote, and **the record's `source_truncated` is the authority** on whether the cell's own output was cut.
- A cap only a few characters below the whole text leaves a piece of the sandbox's line before the cap's, because the cap's own line takes room from the cap as well: for this print the caps from 1,048,650 to 1,048,663 (1 to 14 characters below the whole text of 1,048,664) do it, and 1,048,649 does not. Keep `output_cap_chars` under 1 MiB or at 2 MiB and 1 KiB or more, and what the model reads between them depends on how much the cell wrote.

The same text, the same cap and the same cut give the same text for the model every time.

A cell whose exec did not complete never reaches the model as an empty success (O55). The code tool checks each cell's completion record, which the sandbox takes out of the output before anything is counted, cut or shown: the program arrived whole, and its exit was recorded with the status `docker exec` reported. A cell that fails the check, with no timeout or kill to explain it, ends the attempt as `sandbox` infrastructure, retried within the attempt limit, with the cause in the outcome's detail ("the exec's exit was not recorded: ...", "the cell's source did not arrive whole in the container ...: its program did not run"). Each code call in the run record carries `exec_check` (`source_whole`, `exit_status`, `nonce_matched`), so a report can show that every scored cell was verified. What the model reads is unchanged.

### Collecting a run's evidence

**Never run `docker cp` from a running sidecar or gate.** `docker cp` re-mounts a running container's binds. A bind written `-v` makes a missing source as a directory owned by root, so after the host's copy of a data-path token was removed, one such copy left an empty directory at the token's path, and the run's teardown refused to finish. The sandbox now binds each secret with `--mount type=bind,...,readonly`, which refuses a missing source, but a copy out of a running container is still the wrong way to read its files. Read them on the host instead, under the run's directory (`sandbox.work_root`, the directory whose name ends in the run's id):

| Evidence | Where |
|---|---|
| the data gate's request log | `gatelog/requests.jsonl` |
| oneclient's log, from the mount sidecar | `oneclient-log/` (its `oneclient.INFO` is the INFO log) |

`oneclient-log` is owner-only (mode 0700) and kept with the run's evidence when a run is kept. oneclient is always started with `--log-dir` pointing at it: the sandbox owns oneclient's log directory, so `[sandbox.mount] extra_args` may not give one (`-l`, `--log-dir`, or an abbreviation of it, in any spelling), and `platform.toml` is refused at load if it does. oneclient takes the token from its environment, never its command line, and the INFO log read on 11 Nov was 17 lines of start-up settings (version, provider, TLS verification, I/O modes, the mountpoint) with no token in them (`deploy/compose-federation/day0/2026-11-11-federation-facts-mount.md`). oneclient is also always started with `--disable-log-buffering`, in proxy and in direct mode alike. Without it, oneclient's logger holds INFO lines in a buffer for up to 30 s, so the start lines that `MountIoMode` reads (and that a direct mount's start check reads) may not be in `oneclient.INFO` yet when the collection reads it, and the run is refused as `unknown`; with it each line is written as it is logged. The switch changes when lines are written and nothing else: the data path, the sidecar's capabilities and device, the I/O mode and the campaign fingerprint are untouched, and it is one of the sandbox's options in `mount.options`. `extra_args` may not carry it, in either mode, since oneclient refuses a switch given twice. The sandbox does not redact the directory, though: it replaces the token with `<token>` only in the copy `sidecar_errors` summarises, so the directory is owner-only like the rest of the run's evidence.

When a teardown finds something at a token's path that `rm -f` cannot remove, `metadata()["teardown"]["token_files"]` lists it, never its content: its path in the run's directory, its kind (file, directory, symlink or other), size and owner's uid, and what was done. An empty directory is removed (`empty directory left by a bind; removed`) and the teardown goes on; a file, a link or a directory with an entry in it fails the teardown, and the error names its path and kind. The run's directory is then found by the id in `teardown.run_directory`.

## 3. Declare the design

### Factors and conditions

A study declares its factors; `task`, `model` and `seed` are built in. The identity order says how a run key is composed, and a condition assigns every declared factor.

```toml
# my-study/study.toml
[factors.access]
levels = ["direct", "relay"]

[factors.tools]
levels = ["basic", "extended"]

[identity]
order = ["task", "access", "tools", "model", "seed"]

[conditions.baseline]
access = "direct"
tools = "basic"
```

Conditions need not form a full cross. Contrasts are declared in `preregistration.toml`, either between two named conditions, paired on task, model and seed, or as a factor contrast that varies one factor and pairs on every other. Both are clustered by a task attribute.

```toml
# my-study/preregistration.toml
[contrasts.extended-vs-baseline]
conditions = ["extended", "baseline"]
outcome = "accuracy"
estimator = "wilcoxon_cluster_bootstrap"
cluster = "region"
equivalence_margin = 0.2

[contrasts.tools-effect-on-rounds]
factor = "tools"
levels = ["extended", "basic"]
outcome = "rounds"
estimator = "wilcoxon_cluster_bootstrap"
cluster = "region"
```

### Chain designs

In a chain design an arm runs on a subset of the tasks: the condition lists them with `tasks = [...]`. The plan expands each condition over its own tasks, and a contrast with that arm drops, for that contrast only, the tasks the arm did not run, and names them in the report.

```toml
# my-study/study.toml
[conditions.extended]
access = "direct"
tools = "extended"
tasks = ["lake", "river", "hill"]
```

### Treatment kinds

An infrastructure failure is normally set aside and the run is tried again. A condition whose manipulation is the failure itself, a tool server that goes down for example, declares that kind as its treatment, and a run that ends in it is then scored as that condition's outcome and never run again.

```toml
# my-study/study.toml
[conditions.relay-down]
access = "relay"
tools = "basic"
infrastructure_is_treatment = ["knowledge"]
```

Two rules bound this. A failure before the model's first turn is never treatment, whatever the condition declares: nothing the agent did can have met the manipulation, so the attempt is set aside and run again. And a kind may be non-treatable: `tool_plane_integrity` (the tool server's rights or token could not be verified) and `budget_hold` (the budget stopped the run, [section 2](#prices-and-the-budget)) can never be a treatment, nor can a kind a platform registers with `treatable=False`, and loading a study whose condition declares one is refused, naming the file and the key. The scheduler also refuses a campaign in which a condition declares the kind its health check or its endpoint-identity check reports.

```python
import shutil
from pathlib import Path

from expcore.config.loading import ConfigError
from expcore.errors import untreatable_kinds

assert study.schema.treatment_kinds["relay-down"] == ("knowledge",)
assert study.schema.condition_tasks["extended"] == ("lake", "river", "hill")
assert "tool_plane_integrity" in untreatable_kinds()

tampered = Path("tampered-study")
shutil.copytree("my-study", tampered)
toml = tampered / "study.toml"
toml.write_text(toml.read_text().replace('["knowledge"]', '["tool_plane_integrity"]'))
try:
    load_study(tampered)
    raise AssertionError("a non-treatable kind was accepted")
except ConfigError as error:
    assert "infrastructure_is_treatment" in str(error) and "can never be a treatment" in str(error)
shutil.rmtree(tampered)
```

A condition may name only the kinds known when `study.toml` is loaded, and it is loaded before the plugin is imported. Two keys of `[study]` add kinds first. `platforms = ["module", ...]` names modules imported before anything is validated, so the kinds a platform registers in them with `register_infra_kind` are known; for the Onedata layer the module is `expcore_onedata.sandbox.kinds`, which registers every kind the layer raises, the fault injector's included. A module that cannot be imported is refused, naming the file and the key. The same module may tell the core, when a campaign starts, the longest the platform's health check may stay deferred, read from the platform's own configuration, which the study points at with the optional `platform_config = "platform.toml"` of `[study]` (a path inside the study directory; a `platform.toml` beside `study.toml` is the default, and a study listing such a platform that has neither, or whose named file is not there, is refused at its start, naming the key; the file is read only then, so a replication package that leaves it out still loads). For the Onedata layer the module is the same `expcore_onedata.sandbox.kinds`, and the study keeps no copy of the figure. **List it whenever the platform's health check or run admission declares a deferral** (a declared `heal`): a study that does not is refused at its start, naming the module, since a platform the study leaves out is never asked and a plugin that wraps its objects would hide the figure. **List it whenever the study builds the platform at all**, a heal or not: the platform's own loaders (`load_platform`, `load_faults`) record, while the study's build runs, that they did, and a study whose build loaded a platform configuration through a module it does not list is refused at its start too, naming the module, even when its plugin hides every declaration the platform makes. Nothing is refused for a platform's own tooling (a day-0 tool, a federation script) that loads the same file outside a study, and a study that uses no platform lists none. `[study.kinds]` declares the study's own kinds, one line each: `name = { description = "...", treatable = true }`, where `treatable` is true unless it says false. A study's kind that is a core kind or a platform's is refused, and it lasts only while the study is loaded or run. A kind named nowhere is refused as unknown, and the error lists the treatable kinds. The `health_kind` and `identity_kind` of `[scheduler]` are checked against the same vocabulary when the study is loaded ([section 2](#the-schedulers-kinds)).

```python
from expcore.errors import infra_kinds

own = Path("own-kind-study")
shutil.copytree("my-study", own)
toml = own / "study.toml"
declared = '"prompt.txt"]\n\n[study.kinds]\nrelay_restart = { description = "the relay restarted", treatable = true }\n'
text = toml.read_text().replace('"prompt.txt"]\n', declared, 1)
toml.write_text(text.replace('["knowledge"]', '["relay_restart"]'))
assert load_study(own).schema.treatment_kinds["relay-down"] == ("relay_restart",)
assert "relay_restart" not in infra_kinds()  # the kind lasts only while its study is loaded or run
shutil.rmtree(own)
```

## 4. Run, record and check

```sh
uv run python -m expcore run my-study
uv run python -m expcore check my-study/out/runs
```

`run` opens the campaign or resumes it: a killed run is settled and the plan finishes, and it exits 3 if runs are left pending, held by the budget or a stop. While it runs, it says each hold on stderr once as it begins and once as it ends (a unit paused after repeated failures, a closed health gate, a budget), with when dispatch resumes or that it will not by itself. Every attempt writes one record under `my-study/out/runs/<digest>/try<N>/`: the route and the settings actually sent, the prompt and the tool manifest, the agent configuration as resolved, every model turn and tool call with what the model saw and what was raw, every clock reading, the outcome from a closed vocabulary, and the code identity. Secrets are redacted before writing.

**Where a study's output lives, and starting a new store.** Everything a study produces is under `my-study/out/`: the campaign's store, `out/state.sqlite` (the plan, every attempt and the fingerprint), the run records in `out/runs/`, and what `analyze` and `report` write beside them. A store holds one experiment: a start whose fingerprint differs from the one the store recorded is refused, and the refusal names the store. The fingerprint holds the tasks, models, seeds and caps, the configuration files' hashes, the plugin's prompts and tools, its scorers' names and versions and its backend factory's, the platform's settings, and the environment (the core and what `[study] requires` names). The study's own code is not in it: every record carries the code identity instead, so a start after a change to an executor's logic resumes the store, and the runs before and after the change ran different code. When such a change alters what the runs do, start a new store by hand, as below. What to do depends on the change:

- A changed scorer, or a changed analysis: no run is needed. The records stay as they are; run `check` again (the scorer is code), then `analyze` and `report` (section 5).
- A change to what the runs do (a prompt, a tool, a condition, a model, a cap, or the study's code that runs them): start a new store. Move the output directory aside, which keeps its records and results as they were (`mv my-study/out my-study/out.1`), commit the change, and `run` again. Never move it while a `run` is running.

**Resuming after a platform setting changed.** A resume is refused when anything that makes two starts one experiment differs (the fingerprint). The platform's settings that change how it works and not what an agent sees are in no fingerprint, so a resume under other ones goes on, and its later resets and placements run differently (on the Onedata layer, `[placement]`'s concurrency, QoS scan and reset settings; its bounds that a run's probes and progressive ingest read during the run are in the fingerprint). Pass them to the plugin, `StudyPlugin(..., reset_settings=...)`, and the campaign says so: the first start records them in the store, and a resume that finds one different warns on stderr (the log of `expcore.campaign.reset_settings`) with each changed key and its old and new value, such as `placement.qos_scan: "summaries" -> "listing"`, writes a `reset_settings_changed` event, and puts the change in the report's infrastructure notes, beside the other facts a reader weighs. It never refuses the resume. The runs from that resume on ran under the new values, and a reader of the report sees which. A store made before the settings were recorded has no record: the first resume under a plugin that passes them records them, says once that the earlier settings are unknown, and the report says the runs before it ran under unknown settings. On the Onedata layer the settings are `load_placement(platform, config).reset_settings()`: every `[placement]` key after its default, so a default that the core changed under a file that never declared it shows too, and the range map as `placement.range_map_sha256`, its SHA-256 and never its rows, since a changed map places other bytes. The data provider's name is left out. Nothing is recorded for a plugin that passes none ([`interfaces.md`](interfaces.md)).

An exception from the study's executor that is not an `InfraError` is a harness defect, and so is a crash in our own code that the loop catches (a backend or a tool provider that raises): the attempt is set aside, its run is pending again at the campaign's next start, and its marker, its record and the store keep only the exception's class and a stack hash, since its text can carry a secret. The traceback, redacted as the record is (with the secrets the executor gave `record_run` too), goes to `my-study/out/logs/harness-errors.log`, one entry per defect headed by the run key, the attempt and that stack hash. The directory ignores itself for git and no replication package takes it, and `run` prints the log's path when harness errors stop dispatch.

**A harness defect stops its model until you release it.** The run goes back to pending, but three harness errors of one kind on a model within six hours stop that model's dispatch, and the same kind on three models stops every model. A stop that has fired holds, whatever you fix: `run` again dispatches nothing for that model, prints the hold and exits 3 with its runs pending. The hold names the line that ends it and the file to write it in: `dispatch of m1 is stopped by harness errors (stop 3.k7f2qd9a; to end it, write the line 'm1 3.k7f2qd9a' in the harness stop's release file, release.txt in the campaign's output directory)`. After the fix is committed, add that line to `my-study/out/release.txt` and run `run` again: it reads the file at its start, uses the line up (the file goes with its last line) and dispatches the model's runs, and the errors up to then no longer count toward a new stop. The line is that stop's own, `<name> <serial>`, and a bare model name or the line of an earlier stop ends nothing ([Release files](interfaces.md#release-files)).

**A tool returns an error result for a failure the model should see; it never raises one.** `ToolOutput(text, is_error=True)` (the class `ToolError`, or the one `error_class=` names) is read by the model as a failed call, is recorded with the status `error`, and stops nothing. An exception that tool code raises, on valid input too, is a harness defect: it ends the attempt, the model never sees it, and enough of them stop the model as above. Raise `InfraError` only for a failure of the infrastructure, which is not the agent's.

`check` is the replay check. It loads every record, writes it back, and replays it: the real loop runs again with every model turn, tool result and clock reading served from the record, and must re-derive the transcript, the tool-call log and the outcome byte for byte, with no model and no platform. A record keeps each model reply twice, as the model's raw reply (`native`) and as the loop read it (`neutral`: text, reasoning and tool calls), and replay checks that the backend still reads the first as the second, so an answer edited in either copy fails, naming the turn and the field. It copies the campaign store beside the records and hashes the copy with them. Analysis refuses a batch without a current passing check, so a record edited, added or removed after the check, or code changed since, makes `analyze` and `report` refuse until the check is run again. A campaign with attempts still running, or whose dispatcher is still running, is refused unless `--partial`, and every output then says that it is partial and lists what was left out. A finished campaign's store is read from a copy, so its `out/` may be read-only apart from `out/runs`, where the check writes.

`check` reads only the `[study]` table of `study.toml`, except for a merged batch ([Merging shards](#merging-shards)): it rebuilds `merge.json` from the shards' snapshots and the plan, so it loads the whole study, which imports the platform modules `[study]` names. A batch recorded entirely with the core's backends, whose infrastructure kinds are the core's or declared in `[study.kinds]`, imports nothing from the study, so checking it runs none of the study's code. Checking a batch can import the platforms it names: a record that names a kind still unknown makes `check` print one line and import the modules in `[study] platforms`, which are installed code the study declares, and not the plugin; a kind still unknown after that fails its record. A record of a backend the core has no parser for needs the parser the study registers, so `check` prints one line saying so and also imports the plugin module: checking such a batch runs the plugin's code, so check it only if you trust the study. It does not call `build`, so it needs no model and no key. A module that cannot be imported is refused, naming the module and the exception's type.

The check is stored beside the records, with the code identity it was made under and the hash of every input:

```python
import json

check = json.loads(Path("my-study/out/runs/replay-check.json").read_text())
assert check["n_ok"] == check["n_records"] == len(check["replayed"]) and not check["failures"]
assert check["code"]["dirty"] is False and "campaign-snapshot.sqlite" in check["inputs"]
```

### Lease slots on the Onedata platform

Each run that uses the platform's users leases one slot: a pair of a data-path user and a tool-server user that `platform.toml` declares under `[slots]`. A slot's tool-server user holds exactly one set of rights, which the slot declares in `[slots.<name>.toolserver] rights = [...]` (required), and a run leases only from the group of slots whose rights equal its condition's. So one campaign can interleave a read-only condition and a writing one, each run getting a slot of its own kind; a condition whose rights no slot declares is refused when the campaign is built. Three planning rules follow:

- **Declare at least two slots per rights group.** A teardown that cannot be proven holds its slot until it is cleared, so a group with one slot stops every run of its conditions until then.
- **Size the slots of each group to the plan's mix.** The dispatcher does not look for a group with a free slot: when the next runs all belong to one group, workers wait for that group's slots even while another group's sit idle. Give each group roughly its share of the concurrent runs.
- **Size each group to how long a run holds its slot: slots per rights group ≥ ceil(hold ÷ typical run length) + 1.** A slot stays held after its run ends until its tokens can no longer be used ([C19](regressions.md)). When the run's end revokes them and the revocation is confirmed, the hold is the run's length, its teardown and the revocation's settle, `[tokens] revocation_settle_s` (330 s by default, and never less than 315 s, the bound of the revocation's propagation to the providers), plus up to a minute for the lease pool's next look. Without a confirmed revocation (it failed, or the run ended before this release) the hold is the run's token window plus 60 s: its whole-time ceiling plus `margin_s` and `mint_headroom_s`, plus 60 s, so a lower ceiling ([Caps on a run's time](#caps-on-a-runs-time)) shortens it and leaves the margin as it is. The rule is for one run of the group in flight at a time; with several at once, multiply by their number.

  For runs of about 54 min (3,240 s) with a token window of about 24.85 h (89,460 s), the hold without revocation is 89,520 s, so ceil(89,520 ÷ 3,240) + 1 = 29 slots per group. With revocation it is about 3,240 + 60 + 330 + 60 = 3,690 s, so ceil(3,690 ÷ 3,240) + 1 = 3, and never fewer than the two of the first rule. A main study run as shards sizes each shard's slots the same way, from that shard's own runs, since every shard has its own platform and lease pool. A slot held from before revocation existed can be freed by hand once its run has ended: `python -m expcore_onedata.lease revoke --platform platform.toml --leases out/leases --slot NAME` revokes its tokens and frees it after the settle. It needs the slot's lease lock to itself, so stop the campaign that holds the slot first: it refuses a slot whose lock a run or a running campaign holds, and one whose sandbox is not shown gone. A campaign started afterwards only looks at the slot a moment at a time; if the command is refused during such a look, run it again.

A run that takes no lease, a one-off check of the data path say, needs no slots: build the platform without `slots` and `journal` (`SandboxPlatform(config, issuer, host, events=...)`) and launch it with no `lease`. Its data-path token is the fixed `[principals.data_path]` user's, never a slot's, and nothing is journalled or revoked. Anything that needs a slot (a tool-server condition, a lease, the pool's keys or probe) is refused with an error that names the missing `slots` and `journal`, before anything is minted. Leave `probe`, `lease_keys` and `lease_group` out of the study's plugin: with no probe the core builds no lease pool.

**A condition's write tools and write rights must agree (O31, #182).** `platform.toml` is refused at load when a condition's `allow` lists a write tool whose right its `rights` lack (`schedule_file_replication` without `space_schedule_replication`, `add_file_qos_requirement` or `remove_qos_requirement` without `space_manage_qos`), when it lists a file-writing tool (`create_file`, `create_directory`, `delete_file`, `set_file_metadata`, `move_file`: a tool-server user is never granted `space_write_data`, so they fail on every call), and when its `rights` hold a write right none of its tools uses. The message names the condition by its position and the tool or the right. A slot's tool-server user must then hold exactly the corrected rights, so declare a slot group for each condition's exact set. A read-only condition is one that lists none of the write tools. The view rights (`space_view_transfers`, `space_view_qos`) are not checked against the view tools yet: declare the ones your tools need.

### Files an agent writes

**Your study's own evidence enters a run's directory only as a declared side file.** That covers a file the agent writes during a run (a report, a mask, a table) and anything your plugin collects itself (the sandbox's metadata, a log). `check` knows a record by its name alone, `<SHA-256 of the run key>.<attempt>.json` as `record.write(request.run_dir)` writes it, and every other file under `out/runs` must be one the core accounts for: an outcome marker, the campaign's snapshot, a declared side file, the check file, or a temporary dot-name of an interrupted write. Anything else, `sandbox.json` beside a record say, fails the check as unexpected, naming the file (`FAIL <digest>/try1/sandbox.json [unexpected]`). It is not hashed or replayed, so `analyze`, `report`, `merge` and a package refuse the batch until it is declared or removed. To keep such a file:

1. declare it in `study.toml`, `[[study.side_files]]` with its `pattern` (its file name in `request.run_dir`) and its `hash_field` (the record field that will hold its SHA-256), as [below](#side-files);
2. in the executor, place a file of the sandbox's `/work` with `stage_side_file`, which collects it through `sandbox.collect`, put the hash it returns in the record (an instrument's snapshot is the usual place), write the record, then `commit` ([the order](interfaces.md#placing-a-side-file-beside-its-record) is what makes a kill recoverable). A file your plugin makes itself, the sandbox's metadata say, has no `/work` path: write it under `temporary_name(pattern, attempt)` (`expcore.replay.side_file_placement`), put its SHA-256 in the record, write the record, and only then rename it to its declared name, the same order, which `check` settles after a kill as it does the helper's. Or, when what the scorer needs of it is small, keep that in an instrument's snapshot instead (below);
3. run `check`: it hashes the file into its inputs and pairs it with the record that names it.

A file you do not need the analysis or a reader to verify belongs outside `out/runs` altogether. `analyze` reads the records and their declared side files alone, and the scorer is a pure function of them, so what it needs of any other file must be in the record.

**A batch an earlier core wrote may hold leftovers this core reads as unexpected** (an earlier core's store files, `campaign-snapshot.sqlite-wal` and `-shm`, or a `campaign.lock`, left in `runs/`). Check and analyse a batch at the core its campaign ran at, as a shard's merge does. If a later core must read an older batch, remove the leftovers only in a copy of it, never in the batch itself: the batch is the evidence, and a file removed from it can't be shown to have been only a leftover. A link in `runs/`, to a directory or to anything else, is unexpected too, and `merge` copies it as a link, never what it points at.

The supported way is an instrument, as the example's `FactsServed` is. The executor makes it with access to where the agent's files land; its `finish` reads them after the loop and returns what the scorer needs as its snapshot, a JSON object: the fields or counts the scorer reads, `None` with the failure beside it for a file that is missing or cannot be parsed, and the file's SHA-256 if a reader should be able to match the snapshot to the original bytes. The snapshot is in `record.instruments[namespace]`, so it is replayed and hashed with the record and travels into the package with it. The original bytes do not: keep the files outside `out/runs`, and out of the package unless `package.toml` attests each one (the package's checks refuse a file they cannot read, binary for one).

### Side files

A run can write a file beside its record that the analysis reads, a compressed log of the byte ranges a run read for instance, with the file's SHA-256 kept in the record, typically in an instrument's snapshot. Declare each such file in `study.toml`, one `[[study.side_files]]` table per file, with two keys: `pattern`, the file's name as the executor writes it into `request.run_dir` (one literal name, no glob and no directory), and `hash_field`, the record field that holds its SHA-256, as record keys joined by dots (`instruments.extent.side_sha256`). The exact form is in [`interfaces.md`](interfaces.md#side-files-of-a-record). The example declares none, and a study that declares none is checked exactly as before. A file in a run's directory that is neither a record nor declared fails the check as unexpected ([above](#files-an-agent-writes)).

`check` then hashes every file of a declared name in the batch into its inputs, never replays one, and pairs each with the one record in its directory: the attempt directory, which holds one record. It refuses, naming the file, a record that names a side file by its hash with no such file beside it, a side file whose bytes do not have the hash its own record names (two side files swapped included), a side file in a directory with no record, left from an earlier campaign or attempt, a side file beside a record that names no hash for it, and a hash that is not 64 lower-case hexadecimal digits. A record with neither the hash nor the file is fine: that run made no side file. The side files are looked for in the batch the check parses, wherever `--study` puts the study. The check records the declaration under `side_files`, and `analyze` and `report` refuse a check made under another, refuse a side file changed, removed or added since the check, and pair each side file with its record again. The declaration is in `study.toml`, whose hash is in the campaign fingerprint, so a campaign resumed under another declaration is refused.

Place each side file with the helper, `stage_side_file` and `StagedSideFile.commit` of `expcore.replay.side_file_placement`, never by writing it to its final name yourself. It collects the file from the sandbox's `/work` through `sandbox.collect`, so the copy keeps the sandbox's guarantees (never a link or a special file of the agent's making), writes it into `request.run_dir` under a temporary dot-name, and returns its SHA-256 for the record. You put that hash in the record's `hash_field`, write the record, and only then `commit`, which renames the file to its declared name and refuses to while the record on disk does not name it. It refuses a name `study.toml` does not declare and a file over the cap, before it writes anything, and returns `None` when the run made no file, so the record then holds no hash:

```python
import json
import tempfile
from pathlib import Path
from types import SimpleNamespace

from expcore.records.record import record_filename
from expcore.replay.side_file_placement import stage_side_file
from expcore.replay.side_files import SideFile

declared = [SideFile("extent_ranges.json.gz", "instruments.extent.side_sha256")]  # what `study.side_files` holds


class StandInSandbox:
    """What `DockerSandbox.collect(dest, outputs=[...])` does: the named files of /work arrive in `dest/work/`."""

    def collect(self, dest_dir, outputs=()):
        for name in outputs:
            Path(dest_dir, "work", name).parent.mkdir(parents=True, exist_ok=True)
            Path(dest_dir, "work", name).write_bytes(b"the ranges the run read")
        return {"outputs": dict.fromkeys(outputs, True)}


run_dir = Path(tempfile.mkdtemp()) / "try1"  # `request.run_dir` of an attempt
request = SimpleNamespace(run_dir=run_dir, identity=SimpleNamespace(run_key="task=lake|seed=1", attempt=1))
staged = stage_side_file(StandInSandbox(), request, declared, "extent_ranges.json.gz")  # 1: the temporary file
assert staged is not None and sorted(p.name for p in run_dir.iterdir()) == [".extent_ranges.json.gz.tmp-1"]
snapshot = {"ok": True, "side_sha256": staged.sha256}  # the instrument's reading, which the record holds
record_file = run_dir / record_filename("task=lake|seed=1", 1)
# 2: the record, which names the hash (stands for `record.write(request.run_dir)`)
record_file.write_text(json.dumps({"instruments": {"extent": snapshot}}))
staged.commit()  # 3: the rename, refused until the record names the hash
assert {p.name for p in run_dir.iterdir()} == {record_file.name, "extent_ranges.json.gz"}
```

The order is what lets a kill be recovered, and `check` does the recovery: it never refuses a state the study did not cause, and never accepts a wrong file. An attempt killed after the temporary file and before its record leaves a dot-name that `check` never reads and then removes, since no record names it (once it holds the campaign's lock, so that it cannot remove the file of an attempt that is still running). One killed after the record and before the rename leaves a record whose hash has no file beside it, which would be a refusal, so `check` first renames the temporary file, when its SHA-256 is the one that one record names (and nothing lies at the declared name), and then pairs it like any other side file. One killed after the rename is complete. `merge` finishes that rename too, in a private copy of each shard's records, so the shard itself is never written, and `check` of a merged batch finishes it in the batch (and removes no file no record names, since it holds no campaign lock). The rule, including what a `check --partial` leaves alone and what a running campaign's check can still refuse, is in [`interfaces.md`](interfaces.md#placing-a-side-file-beside-its-record).

A side file may hold at most 272 MiB (`expcore.replay.side_files.MAX_SIDE_FILE_BYTES`; the read log's own cap is 256 MiB), since the analysis reads each one whole into memory to hand it to the scorers ([section 5](#5-score-and-analyse)): a batch holds every side file of its runs at once, so budget the analysis's memory for the logs a run can write, not for the cap. `check` fails a larger one at stage `side_file`, and `analyze` refuses one that grew past the cap after the check, having read no more than one byte beyond it. Keep a larger log compressed, or split it into side files of their own names.

### The reset between runs on the Onedata platform

A study that gives a run the platform's space resets it with `SpaceReset.run` at the start of each run, and the reset clears what **earlier** runs left. Its `qos_rights` therefore says whether **any run since the last verified reset** could have set a QoS requirement, never whether the run about to start can: combine `Condition.manages_qos`, which describes one condition, over every run since the last verified reset. `True`, or leaving it out (`None`), runs the reset's quiet check and is the safe choice; pass `False` only when you know that no run since the last verified reset had the right to manage QoS. Keyed on the next run's condition, a read-only run that follows a writing run would skip the check exactly when it is needed. The check reads the block maps of the files the reset evicts once, then the space's occupancy after a wait ([`interfaces.md`](interfaces.md)). The reset finds the space's QoS requirements, before it removes the run's own, by one recursive listing of the space root on each provider that supports it, about one read per 1,000 entries per provider (`[placement] qos_scan = "listing"`, the default); declare `qos_scan = "summaries"` to read a summary per leaf on every provider instead, about one read per file per provider. The setting is in no fingerprint, so changing it does not refuse a resume, and the reset's record names the scan it ran. Pass `load_placement(platform, config).reset_settings()` as `StudyPlugin(reset_settings=...)` and a resume after `qos_scan`, or any other `[placement]` key or the range map, changed (or after a default moved under a file that never declared it) says so in the log, the store and the report instead of running its later resets differently without a word (see "Resuming after a platform setting changed" above). What it proves is that no replica of those files, and no growth of the occupancy, had landed by the instant it read the block maps; a replication still running then can land later, and the check does not see it. Every reset, whatever `qos_rights` says, also waits before its occupancy stage reads: from the end of its eviction, the occupancy's lag for the deepest file of the space and a margin, 20 s for files one directory below the root and 5 s more per further level, since an eviction's change shows in the occupancy as late as a placement's (O46), and once more `transfer_settle_s` (30 s by default) before its last look at the transfer listings, which show a job late. Budget that time between runs, and run no transfer on the space while it resets: one that runs or ends during that wait makes the reset wait again (three waits at most, then it fails), and one during the quiet check fails the reset.

**The reset judges what a provider holds by its files, never by the space's directory statistics** (O46). That counter, the space root's physical size per provider, has stayed 1 MiB high for good after an eviction emptied the only file of a space at a mirror, and has read 0 for 9.5 s while a placement of 1.5 MiB was held. So the occupancy stage, and the quiet check after its wait, read every regular file's block map at every provider of the space but the data provider, one read per file per such provider, `[placement] concurrency` at a time: budget that time between runs too. Pass `never_holds=[...]` to `SpaceReset.run` for a provider that can never hold the space's bytes, and the reset skips its files while its counter reads 0. A refusal states, per provider, the bytes its files hold, the figure allowed and the counter, and names the files by position; a counter that disagrees with the files is no failure, and the stage's record has it as an `occupancy_counter_disagrees` event with both figures.

**Several spaces: reset them as one.** A study with several spaces resets them with `SpacesReset([SpaceReset(p) for p in provisioners]).run([ResetPlan(...), ...])` (`expcore_onedata.resetspaces`, one `ResetPlan` per space with `SpaceReset.run`'s arguments), never one `SpaceReset.run` after another: each space's stages still run in order, but the transfer settle, the occupancy wait, the quiet wait and the listings' late look are waited once for every space, and the rest of each stage works on up to `[placement] reset_concurrency` spaces at once (4 by default). A stage that fails in one space fails the reset, and `ResetFailed.record["spaces"]` has every space's record. Give every provisioner the same clock, as one process's are. The transfers stage of a space with nothing to cancel takes one `transfer_settle_s` (30 s by default), not three; budget the occupancy and quiet waits once (about 20 s to 35 s each by the deepest file, and 30 s for the late look) rather than once per space. A planner that names only the files a mirror holds in the eviction plan can take them from `SpaceReset.plan_scan()`: one recursive listing of the space, which is also the reset's QoS scan, and each file's block map at every provider that can hold the space's bytes; `holdings.plan()` is the plan of the held files, and passing the reading back (`run(planned=holdings)`, or `ResetPlan(planned=...)`) spares the reset its own listing. Make the reading right before the reset, between runs: a requirement added after it is not removed. The eviction stage's record lists every wait it took and why (`waits`), and the reset's record each stage's seconds, so a slow reset shows where its time went. A per-file read whose connection fails is tried again (four attempts, 2, 5 and 15 s apart), an answer never, and each reading records what its reads met (`read_retry`: reads, retries, errors by type, per provider; `holdings.facts()["read_retry"]` for the planner's), so a reset that still fails closed says whether it was load or a provider. `[placement] provider_concurrency` (16) bounds the reads in flight at one provider, every space and planner reading of the process together: raise it only if the providers' load allows, and note that planner readings run at once share it too. `[placement] wait_mode = "event"` reads the occupancy at once after the eviction instead of waiting its lag (the files' block maps show the change at once, O46), unless a space declares a provider that never holds its bytes; the quiet wait and the late looks stay as they are. `[placement] evict_batch` (500) caps the per-file evictions a reset has scheduled at once, so a plan of thousands of files never floods a provider; and `[placement] transfer_walk_deadline_s` (600 s) bounds the probes' transfer walk at run end, past which the listing is unknown (`reason` `deadline`); `[placement] transfer_page_limit = 100` makes the walk read a tenth of the older history's records it reads by default, since it reads the page holding its stop and the page past it in full. Each stage's `wait_records` says what each wait waited for and how long, and each space's `shared_waits` whether it shared them.

**Every reset holds the federation's reset lock, alone** (O66). On a platform with `[faults]`, a reset, full or shortcut, evicts and reads block maps with no other run's agent, tool or health check acting on the federation: `SpaceReset.run` (and `SpacesReset.run`) gives up the run's own share of the reset lock (`federation.reset`, which every shared admission holds for its whole hold), takes it exclusively before it sends anything, and waits for it within `[faults] admission_timeout_s` (an hour by default; the campaign's cancel stops the wait). At that bound it is refused as `ResetLockBusy`, a `FederationBusy` that costs the run no attempt, naming the holders by pid, and the campaign tries the run again; it never resets beside them. So on one federation, runs that each reset at their start no longer overlap their attempts: a run's reset waits for every other run's attempt in progress, and every tool's and health check's hold, to end. Run several workers on one federation only if that serialisation is acceptable, and keep `admission_timeout_s` above the longest attempt plus a reset. Reset in the run's own context (call it directly, or through `asyncio.to_thread`; a thread pool's `run_in_executor` does not carry the run's admission): on a platform with `[faults]` a reset in a context that holds no admission is refused (`AdmissionRefused`) before anything is sent. A reset outside a campaign (a script between batches, a smoke driver) is wrapped in the tools' shared admission, whose reason is a short code (below):

```python
from expcore_onedata.reset import SpaceReset
from expcore_onedata.tool_admission import shared_admission


def reset_between_batches(config, provisioner, evict):
    with shared_admission(config, reason="reset_between_batches"):  # a short code: the record is published
        return SpaceReset(provisioner).run(evict)
```

While the reset holds the lock nothing of the run may start on the federation: its sandbox and tool server are refused (`AdmissionRefused`), and so is a tool reusing its admission. A reset made while the run's sandbox or tool server is up is refused too, since the agent could act beside it: reset before you start them, or after they stop. Each refusal ends the attempt as a harness error and stops dispatch until a release, so check the order in your executor before a campaign. The record of each space says what was held, under `reset_lock`.

**The reset shortcut: declare it when the per-file reads dominate and your runs rarely overlap** (O51). After its eviction, a reset reads every file's block map at every provider that can hold the space's bytes, twice (the occupancy and quiet stages): about 106 s a pass for a space of 30,000 files. With `[placement] reset_shortcut = true` (it needs `[faults]`, whose federation lock it rests on) and the reading and the reset made inside one exclusive section, the two stages re-read only the files the planner's reading showed held, the files a transfer touched since the reading, the files the reset evicted, every file a QoS requirement applies to and every hard link, and carry the rest as empty. Make both calls inside the section: `with reset.exclusive():` around `holdings = reset.plan_scan()` and `reset.run(holdings.plan(), planned=holdings, ...)`, or `SpacesReset.exclusive()` around every space's reading and the reset of several. The record's `occupancy_reads` says the mode used (`shortcut` or `full`), why, the wait, and the reading's time and size.

**Its premise is exclusivity, and that is what it costs.** Nothing may place bytes in the space between the reading and the last re-read except what the transfer listings show, and an on-demand read, an agent's or a tool's read of a range it does not hold, places bytes and leaves no transfer record. So the reading is made inside the same exclusive hold of the federation's reset lock as the reset (above), which every other shared admission holds shared for its whole hold: another run's whole attempt, its agent included, a tool outside a campaign (`shared_admission`) and a health check. The wait is every reset's (above), and `[placement] reset_exclusive_wait_s` no longer bounds it: it is accepted and bounds nothing. A health check holds the lock shared for as long as it runs, its link check included (up to about 150 s, every `every_s` of `[link_check]`), and a reset waits it out. While a section holds the lock, no other run's admission completes (it waits within `[faults] admission_timeout_s`, uncharged), health checks are deferred, uncharged, and the resetting run keeps its share of the federation's main lock, so no outage run can begin. Do everything of the run's own that reads the federation (the sandbox, the tool server, a warm-up) after the section: while its share is given up the run's infrastructure is refused (`AdmissionRefused`). A reading used after its section ended, or a job since the reading on a directory, gets the full reads too, and so does every reset for an hour after a section found a holder that died (a read it sent, or a tool server it started, may still be placing bytes), and one entered while a worker of the run still holds a share of its admission (`shares_retained`); each still holds the lock exclusively, so only the reads change.

### The provider links on the Onedata platform

A provider's link to a peer can stick with nothing logged, and every read of that peer's files through it then hangs until the run's bound: an agent's hung read would be the only symptom, and the study would score it. So when the federation has more than one provider in a space, the platform's health check refuses to admit a run until every ordered pair of providers that share a space (a reading provider and the provider it reads from, the agent's local provider and a mirror alike: n·(n-1) pairs, 20 for five providers) has fetched a probe of its own within a bound. Declare where the probes live with `[link_check]` in `platform.toml`: a space no agent can see, never one of the study's spaces, with its `name`, `id` and `prefixes` as for a space, and `providers`, the providers that support it, which must include the local provider and every provider of the study's spaces. A provider that supports the probe space and is not listed should never come to hold a probe, since nothing reads the probe space through it: the check evicts a probe only from the providers it lists, and one that does not list a provider holding any of the probe fails the pair, named, because that provider could serve the fetch while the link under test is stuck. List such a provider to let the check evict from it. On `deploy/compose-federation` that is the layout's `probe_space`, declared `agent_visible = false` and supported by every provider; the committed layouts and templates have one. Without the table, no run of a campaign on such a federation is admitted, and the detail names the number of untested pairs.

The check runs at the campaign's first health call and again every `every_s` (600 s by default). A pair that does not fetch its probe within `timeout_s` (30 s) holds every run from the campaign's start, or, later, closes the health gate: the run whose check found it is an infrastructure outcome and never scored. Either way the whole campaign waits, and the gate's re-checks run the check again until it passes, so the remedy reopens it without restarting the campaign. With `[faults]` and a declared `heal`, the check heals the stuck pair itself between runs ([After an outage](#after-an-outage-the-session-gate-and-the-link-heal), "When stuck pairs heal themselves"). The detail names the pair by position and the remedy: restart the rtransfer link of the pair's reading provider, the one the failure names (`rtransfer_config:restart_link()` in its op-worker; the reader is the platform's local provider for some pairs and another provider for the rest, and it is not the source), or restart that provider's container alone, never a Compose `down`; left alone, a stuck link cleared after about 1,800 s on the first study's federation. A probe whose fetch failed is replaced by a new file in the probe space (`expcore-link-probe-<hash>-g1`, then `-g2`) for the next check, because the provider keeps waiting on the stuck fetch of the old file and a read of it would wait on the same job even once the link works; the old file is deleted, and it is recorded as retired in the probe space (an `expcore-link-retired-` marker file), so no later check reads it even when the deletion failed. When no fresh file can be written either, the pair fails with "no fresh probe for providers[j] to providers[i]: creation failed" until one can. A fault injector's restore checks every pair, not the restored provider's alone, since an outage of one provider can leave a link between two others stuck, and stays unverified until they pass; its failure (`links_stuck`) carries the check's detail, so the provider to restart is each failed pair's reading provider, which need not be the restored one. The check's first run after the probe space was emptied writes the probes and takes some seconds more, and the pairs are checked 8 at once, so 20 pairs take about three rounds of what two took; keep `health_timeout_s` in `campaign.toml` above `visible_timeout_s + timeout_s + evict_timeout_s` of `[link_check]`, 150 s with the defaults. `PlatformHealth.links` holds the last check's record, each pair's seconds and bytes and the transfers it made, for a study that wants it in its own records ([`interfaces.md`](interfaces.md)).

The check leaves files in its probe space for good, so a Day-0 or reset check that lists that space must not take them for strays. `expcore_onedata.linkentries.link_check_entries(listing)` takes the space's listing (the `Entry` objects `Provisioner.children` returns, or `(name, file_id)` pairs) and returns `own`, every entry of the check's two name shapes (`expcore-link-probe-<16 hex>`, with `-g<N>` for a generation from 1, and `expcore-link-retired-<16 hex>-<16 hex>`, in lower-case hex), with `current`, `superseded` and `markers` as its parts, and `other`, everything else. Exclude `own` and judge `other`: a name that only resembles the shapes (`-g0`, upper-case hex, a suffix) is in `other`, so a stray file never hides behind the check's prefix. `current` names each pair's probe, the highest generation (read as the check reads one, up to nine digits) among its files that no marker retires, and `superseded` the other probes, which a later passing check purges, but for a name with ten or more digits of generation, which the check neither reads nor deletes; leave the markers alone, since a marker is what keeps a retired file from being read again. It needs no provider id, and `is_link_check_entry(name)` tests one name.

### What the federation shows late: a new file and a deleted name

Onedata 25.0 is eventually consistent, and two of its lags decide whether the state your study sets up is the state a run starts in. Both were measured on the Compose federation's 25.0 development build (op-worker `f118ed9`), a space held by one provider, its owner, and mirrored by others; the measurements are in `deploy/compose-federation/day0/`. Neither is a fault to fix: each is a reason to wait, with a bound, before the run's clock starts, and to refuse to start when the bound passes.

**A new file is not at once visible through another provider.** A file written through one provider answers `400 posix enoent`, as JSON, through another until that provider sees it, and then it can show at size 0 before it shows at its size (`2026-11-10-federation-facts.md`, `2026-11-12-federation-facts-pending-deletes.md`). How long that takes differs by provider and by run: a mirror took 6.1 s, about 6 s, 6.08 s and 6.60 s in four runs (`2026-11-10-federation-facts.md`, `2026-11-11-federation-facts-posix-and-fuse.md`, `2026-11-14-federation-facts-replication-lag.md`, `2026-11-14-federation-facts-slot.md`) and 3.6 s to 5.1 s in another (`2026-11-12-federation-facts-pending-deletes.md`), while another mirror of the same federation saw the same files in 0.01 s to 0.03 s. So no constant is right, and a study waits for the file itself, on the provider the agent reads through, which is not the writer unless the agent's local provider is the data provider.

The core does this for what it writes. `Provisioner.await_visible(provider, file_ids)` reads each file's `name`, `size` and `parent_id` together through the provider every 0.5 s until its size is the data provider's, bounded by `consistency.VISIBLE_TIMEOUT_S` (120 s), and raises `NotVisible`, naming the provider by its position, past it. Provisioning calls it before it reads or schedules a transfer through another provider, a progressive ingest confirms each part on every provider of its `visible_on` (every provider of the space by default), the link check waits for its probe, and the fault injector's session probe waits on every provider of the probe space. **A step of your own that writes the state a run starts in does not get that wait**: an instrument or an executor that writes files and then lets the run start must itself verify the start state through the agent's local provider, bounded, before the clock starts, and refuse to start past the bound. A measurement must not wait: a probe records what it reads (O08). A refusal before the run starts is an infrastructure outcome, never a result: the core's own ingest raises `InfraError("ingest_failure")`, so the attempt is set aside and run again.

```python
import os
import shutil
import tempfile
from contextlib import contextmanager
from pathlib import Path

from expcore_onedata import consistency
from expcore_onedata.client import OnezoneClient
from expcore_onedata.config import load_platform
from expcore_onedata.provision import Provisioner, resolve_provider_ids
from expcore_onedata.rangemap import load_placement
from expcore_onedata.testing import ADMIN_ENV, DATA, Ticker, make_federation, write_with_placement


@contextmanager
def lagging_federation(**lags):
    """The default fake federation on a clock that moves only when something sleeps, with the lags it is told of."""
    ticker = Ticker()
    fake = make_federation(clock=ticker.clock, **lags)
    workdir = Path(tempfile.mkdtemp())
    os.environ[ADMIN_ENV] = fake.admin_token
    try:
        platform = write_with_placement(workdir)
        config = load_platform(platform)
        client = OnezoneClient(config, http=fake.client_http())
        provisioner = Provisioner(
            client,
            config,
            load_placement(platform, config).settings,
            provider_ids=resolve_provider_ids(config),
            log=workdir / "changes.jsonl",
            clock=ticker.clock,
            sleep=ticker.sleep,
        )
        yield ticker, fake, client, provisioner
    finally:
        del os.environ[ADMIN_ENV]
        shutil.rmtree(workdir)


# alpha, the data provider, shows a new file at once; beta shows it only after 6 s, as a mirror did live.
with lagging_federation(visibility_delay_s=6.0) as (ticker, fake, client, provisioner):
    fake.add_file("study/arrived.bin", DATA)
    arrived = fake.id_of("study/arrived.bin")
    assert provisioner.await_visible("alpha", [arrived]) == 0.0  # the writer needs no wait
    try:  # a start bounded at 3 s refuses, naming the provider by its position
        consistency.wait_visible(
            client, "beta", arrived, size=len(DATA), timeout_s=3.0, clock=ticker.clock, sleep=ticker.sleep
        )
    except consistency.NotVisible as refused:
        assert str(refused).startswith("providers[1]: ") and "within 3 s" in str(refused)
    else:
        raise AssertionError("beta showed the file before its lag was over")
    assert provisioner.await_visible("beta", [arrived]) == 3.0  # the rest of the 6 s, waited for before the run starts
```

**A delete is asynchronous.** The provider a DELETE went to, the owner, answers a deleted file, and every file under a deleted directory, as `400 posix enoent` at once, and the directory's own attributes for up to a second more, partly emptied. Every other provider keeps showing the old entry, its files and its listing entry for 3 s in four trials and 8 s in two, and then drops them all in the same second (`2026-11-12-federation-facts-pending-deletes.md`). On `canonical` storage a new directory of the same name has the same path on storage, so an old directory's late removal can in principle take the new one's files. That is why the Compose federation's bootstrap never deletes and makes a directory again but keeps a baseline directory and empties it file by file (`deploy/compose-federation/fedcontent.py`), and why the progressive ingest waits as below.

**Whether the loss happens is not settled, so write as if it could.** The live check of 12 Nov tried to reproduce it and could not. Four times a directory of five files of 64 KiB was deleted through the owner and made again under the same name within 0.1 s; the new files kept their size, parent and content (SHA-256) on every provider through a 120 s watch, and on the owner's storage in one trial: 0 of 21 files lost or changed. A single file deleted and made again at once, and a control made again 30 s later, behaved the same. Two cases were not covered: a file larger than 64 KiB, and a delete still working through many files when the name is made again. Neither "it loses files" nor "it is safe" is a recorded fact for a study that works at such sizes.

What the core waits for is the ingest's. It removes a file only through the gate and writes the name again only once its old id answers absent on every provider of the space, on consecutive polls, bounded by `[placement] settle_timeout_s` (300 s by default, two polls in a row every `poll_s`, 2 s); past the bound it raises, and the attempt is set aside as `ingest_failure`. `Provisioner.teardown` confirms only the data provider's absence, which says nothing of the other providers or of the storage, and relies on every scratch name being new: nothing in the core creates a name again after its teardown. A study that resets its dataset by deleting and recreating a name through the provisioner or the REST API has no such wait from the core, and the shape of one is below.

**What a study does.** Never reuse a name within a campaign: give each run's directory or file a name of its own (the run's key in it, say), or keep the directory and replace its files one at a time, as the bootstrap does. If a name must be reused, wait first, bounded, until the old entry answers absent on every provider of the space on consecutive polls, and refuse to go on when the bound passes. Absent is a 404 or exactly `400 posix enoent` (`client.answered_absent`), read with no `attribute` or with `name` among them: `parent_id`, `file_id` and a directory's `size` alone keep answering from a tombstone. A wait that reads the owner alone is over at its first polls, seconds before the mirrors stop showing the entry:

```python
from expcore_onedata.client import PlatformError, answered_absent
from expcore_onedata.readretry import ONE_ATTEMPT


def absent_on(client, providers, file_id):
    """True once every provider answers the entry absent; False while one still shows it; anything else raises."""
    for provider in providers:
        try:
            client.get(f"/data/{file_id}", provider=provider, retry=ONE_ATTEMPT)
        except PlatformError as error:
            if not answered_absent(error):
                raise
        else:
            return False
    return True


# The fake models one delay for every provider, 8 s here; live the mirrors took 3 s or 8 s.
with lagging_federation(delete_delay_s=8.0) as (ticker, fake, client, provisioner):
    fake.add_file("study/old.bin", DATA)
    old = fake.id_of("study/old.bin")
    provisioner.mutate("DELETE", f"/data/{old}", provider="alpha")  # alpha is the owner
    deleted, took = ticker.now, {}
    for providers in (["alpha"], ["alpha", "beta"]):
        done = consistency.converge(
            lambda providers=providers: absent_on(client, providers, old),
            bool,
            timeout_s=60.0,
            poll_s=1.0,
            consecutive=2,
            clock=ticker.clock,
            sleep=ticker.sleep,
        )
        assert done.converged  # a wait that does not converge is a refusal to go on, never a guess
        took[len(providers)] = ticker.now - deleted  # seconds since the DELETE was answered
    assert took[1] < 8.0 <= took[2]  # the owner alone is over long before the mirror stops showing the entry
```

A test of such a wait sets `delete_delay_s` and, to see what the wait is for, `lose_recreated=True`, as [the testing module](interfaces.md#the-platform-layers-testing-module) says ("Pending deletes"); the fake's `visibility_delay_s` does the same for a new file ("Per-reader views").

### A dataset provisioned by storage import on the Onedata platform

**Shards on several federations are one campaign only when each space's data is declared.** A space is the same experimental condition across federations when its declared identity and its data identity match. Give each `[[spaces]]` entry the manifest of the data it holds, `data_manifest = "<file>"` (the format `expcore_onedata.importmanifest` writes: every file with its size and SHA-256), and hand the core `platform = config.fingerprint()`: the fingerprint then holds the manifest's content hash in place of the space's Onezone id, which every federation's `up` makes anew, so the shards of two federations holding the same data merge, and a shard whose federation holds one file different is refused at the merge. A space without the key is fingerprinted by its Onezone id, as before, so its shards on two federations never merge. **On an HPC federation, a space your own ingest fills must declare its manifest in the layout.** A space that is neither a baseline space nor an import (`baseline = false`, and its `@data_manifest.<space>@` named by your platform template) holds nothing at `up`, so a manifest made from the baseline would be empty and two federations that ingested different bytes would fingerprint alike. Give the space `data_manifest = "@study_artifacts@/manifests/<space>.json"` in `layouts/<yours>.toml` (or an absolute path), the manifest in the format `expcore_onedata.importmanifest` writes (`manifest_of_tree` from a local copy; the directories count as well as the files), and name your own artifacts in the template under `@study_artifacts@`, which `up` fills from the site's `HPC_STUDY_ARTIFACTS` (a directory on a filesystem both the login node and the agent's node see; a template that uses the placeholder without the key is refused, naming it, so a public replication package carries no site path). `up` renders the path as `@data_manifest.<space>@` and checks neither it nor the space; the order is then `up`, your ingest, `hpcfed.py verify-data` (it reads each such space back through its owner and compares every file's path, size and SHA-256 and every directory with the manifest, exiting 1 on any difference, and records a marker in the federation's state file), and `shards.py plan` refuses a federation whose ingested spaces have no marker. Ingest more after a verification and you run `verify-data` again. The one-space form takes the key in `[space]`: with it, its data identity is in the fingerprint; without it, the fingerprint holds the space's support, name and prefixes but not its data, so declare it whenever your shards run on several federations (the HPC shard driver refuses such a campaign otherwise).

**Hand the core `config.fingerprint()`, never the rendered file's bytes.** The fingerprint holds every setting of `platform.toml` that shapes a run (the sandbox's images, limits and mount, the token lifetime, the tool server's commit and conditions, placement, the fault injector's bounds, and the rest `docs/interfaces.md` lists) and nothing that is one federation's own (addresses, ids, ports, host and network names, the Compose project, paths, secrets), so two federations rendered from one template give one fingerprint and their shards merge, while two shards on different limits or fault timings never do. The CA bundle is in it by its SHA-256: the HPC federations of one image share the image's test CA, but a Compose federation makes its own at every `up`, so shards on two Compose federations do not merge. The platform's fingerprint changed in this release: a store recorded before it is refused at its resume, so start a new store. Declare every tool-server condition before the campaign starts: one added later is a refused resume. Give `platform_legacy = config.legacy_fingerprint()` as well, so a store started before you declared the manifests resumes under its own record (it then stays apart from shards of the later form).

A federation's owner can hold your dataset on an imported storage instead of uploading it: the provider scans a directory that already holds the files, which saves each federation's upload and, read-only, lets every federation import one shared copy. Declare it in `platform.toml` with `import = { readonly = true }` in `[space]` or the `[[spaces]]` entry. Make the dataset's manifest once from the copy you keep (`manifest_of_tree` from `expcore_onedata.storageimport`, written beside it with `write_manifest`), and at each federation, before its first run, have `ImportedSpace(provisioner, load_manifest(path)).provision(timeout_s=...)` show that the owner's panel holds the declared import, that the scan completed, and that the space holds exactly the manifest, every file whole on the owner; keep the record it returns, since it says how long each step took. A read-only imported space takes no write: the provisioner refuses any, the progressive ingest is refused there (run it in an uploaded space of its own), and a condition whose agent can write, delete or evict in the space can damage the owner's copy for good, so keep such conditions away from it or run `verify` before each run. [`storage-import.md`](storage-import.md) has what the import is known to change (the files' owner, mode and times) and the live checks to run on your federation before you rely on it.

On an HPC federation the dataset can stay where it is, on the cluster's shared filesystem, and be imported by every federation that serves it with no copy. Declare it `shared` (`import = { readonly = true, shared = true }`; in the layout, also `manifest_env` and, for a direct mount, `direct_io`), and the core refuses to run it any other way: a shared tree is read-only in every federation, a reset of its space evicts the mirrors and writes no file, and to start again you take the federation down and up. Keep your conditions away from writes into it exactly as for any read-only import, and read the layout `deploy/hpc-federation/layouts/shared-import.toml` (or `pilot-shape-import.toml`, the pilot's shape) for the declarations and `deploy/hpc-federation/README.md`, "A shared imported tree", for what the node checks before it binds the tree. `hpcfed.py up` reads each tree's and manifest's variable from the login node's environment (`site.env`), needs `[hpc] core = "login"`, and fails, before any scan starts, when the proof that the owner holds the tree read-only does not pass.

### Running one campaign on several hosts

A main study can be too long for one host. Run it as N shards, one driver per host, each with its own copy of the study, its own `out/`, store and platform: `python -m expcore run my-study --shard 2/4 --shard-label rack-b` is shard 2 of 4. N is at least 2. Every shard host needs the same commit and the same locked environment (`uv sync --frozen`), with equivalent platform settings: the campaign fingerprint holds the study's configuration, the installed distributions and the platform's settings, and shards with different fingerprints are refused when they are merged. As it starts, each shard prints the environment part of its fingerprint on stderr: one digest, which every host must print alike, and the installed distributions with their versions (a short digest each when the list is long), so a host that differs shows before it runs. Which shard a host runs is given on the command line only, never in `campaign.toml`, so every shard has the fingerprint of the whole plan, and a campaign run without `--shard`, and without the `[shards]` table below, is exactly the campaign it was before shards existed: its store, records, export and report are byte for byte the same.

**The label** names the shard in its export and in a merge. It is 1 to 64 lower-case letters, digits or `-`, starting with a letter or digit, chosen by you, and defaults to `shard-i`. It has no dot, so a fully qualified host name or an IPv4 address is refused instead of used by accident. Never use a host name, an address or anything else that identifies a machine: a replication package is public and may be double-blind, and the label travels with the export. A name for the part of the work (`north`, `rack-b`, `shard-2`) is enough. A label that needs `.` or `_` is allowed only with `--shard-label-wide`, given with `--shard-label` at every start of that shard, since a resume must give the label it started with.

**The partition is by pair.** A pair is one task, one model and one seed. Every condition of a pair runs in the same shard, so no contrast's pair is split across hosts, and no host holds half of a comparison. Within a model, the pairs are ranked by a SHA-256 of their text and dealt round the shards from a starting shard the model's own hash picks. Each shard so gets the floor or the ceiling of n/N of every model's pairs, and the shards that get the ceiling differ from model to model, so no shard collects every remainder. Every host computes the same assignment from the same plan, and a run keeps its place in the whole plan and the run order of the seed:

```python
from expcore.campaign.shard import assign

pairs = [(f"task-{n}", model, seed) for n in range(10) for model in ("model-a", "model-b") for seed in (1, 2)]
assignment = assign(pairs, 3)
for model in ("model-a", "model-b"):
    sizes = [sum(1 for pair, shard in assignment.items() if pair[1] == model and shard == i) for i in (1, 2, 3)]
    assert max(sizes) - min(sizes) <= 1  # the floor or the ceiling of 20 / 3, for every model
```

The assignment depends on the whole plan, so the plan of a sharded campaign cannot grow on resume: a resume that adds tasks, models, seeds or conditions is refused, whatever `allow_growth` says. A shard that would get no run (more shards than pairs) is refused at start.

**The shares.** `[scheduler.unit_caps]`, `max_usd` and `per_model_usd` in `campaign.toml` are totals of the whole campaign: a model's concurrent sessions and the money are limits of the study, not of one host. Shard i of N runs on an equal part of each: the remainder of a cap goes to the first shards, so the shares of a cap sum to the total, and dollars are shared in whole micro-dollars, rounded down, so they sum to at most the total. The fingerprint holds the totals; the shares are applied after it is computed, and each is recorded in the store and the export. A total below N is refused at start, naming its key (`[scheduler.unit_caps] alpha-stub is 1, less than the 2 shards`); the one exception is a `per_model_usd` ceiling of 0, which holds that model entirely and is 0 for every shard. `workers` is the host's own and is not shared.

The shares are fixed, never pooled. A shard whose pairs run longer, or cost more, than the others can hit its own ceiling while another has capacity or budget left over, and nothing moves between them. Uneven shards therefore may leave part of a cap or a budget unused. To lose less, choose N so that each shard gets many pairs per model, and keep a margin in the budget. A resume with other totals is refused: the shares are pinned at the first start, so change the totals only by starting every shard on a new store. `campaign.toml` takes no release step or release file, so a budget hold of a study's campaign does not end: a shard whose share runs out ends with its remaining runs pending (exit status 3), the merge takes it, and the analysis counts those runs as unfinished under that shard, as it would for one driver its budget held. An attempt a kill interrupts is charged against that shard's share what its call log recorded, plus one request's bound for a request in flight, or the bound its run was reserved when the log cannot say ([above](#an-attempt-a-kill-interrupted-and-a-budget-hold-after-a-kill)). A `max_usd` a little above what the whole plan reserves (every planned run's bound, the sum `max_usd` is split in proportion to) gives every shard a part of `max_usd` that pays the reservation of every run it plans once, whatever the runs cost. It covers nothing else: a `per_model_usd` ceiling holds a shard on its own part of that ceiling, and admission's probes, top-ups, retries and interrupted attempts are paid from the same part.

**A shard never holds pairs it cannot run.** When N is above a unit's cap, the shards past the cap get none of that unit's sessions while the deal above still gives them its model's pairs. Such a shard is refused at start, naming the model (`shard 2 of 2 holds 2 pair(s) of model alpha-stub, and its share of that model's concurrency is 0`).

**Sharding by model.** When every concurrent run needs a platform of its own (one federation per run, say), N is the number of runs in flight, far above a model's concurrent sessions, so shard by model instead. Declare in `campaign.toml` how many shards serve each model, as a table `[shards]` with one key, `per_model = { alpha-stub = 20, beta-stub = 6 }`. N is then the sum, 26, and `--shard i/N` must give it. Shard i serves one model: the models in the order the table declares them, each taking as many shards as its count, so shards 1 to 20 serve `alpha-stub` and 21 to 26 serve `beta-stub`. A model's pairs are dealt among its own shards as above, so a pair stays whole, and its shards differ by at most one pair. Each shard runs one run at a time, so a model's count is its concurrent sessions: a count above its unit's `[scheduler.unit_caps]` cap is refused when the study loads, and so are counts of models that share a unit summing past its cap. The table is in the campaign fingerprint, so every shard and a driver of the whole campaign from the same file share one, and the stores pin the rule `expcore-shard/3`; a store made under the rule above keeps it and still resumes and merges.

```python
from expcore.campaign.shard import ModelShards, assign_by_model

layout = ModelShards((("model-a", 2), ("model-b", 1)))  # per_model = { model-a = 2, model-b = 1 }
assert [layout.at(i)[0] for i in (1, 2, 3)] == ["model-a", "model-a", "model-b"]
by_model = assign_by_model(pairs, layout)  # the pairs of the example above
assert {pair[1] for pair, shard in by_model.items() if shard == 3} == {"model-b"}
```

The money follows each model's price. A model's `per_model_usd` ceiling is split equally over its shards. `max_usd` is split over the shards of the priced models only, in proportion to each shard's reserved bound (its planned runs times what the budget gate reserves for one run of its model, the larger of the bounds with and without the reply maximum), in whole micro-dollars rounded down; the shards of a free model get nothing and run without a budget gate, since there is nothing to hold. The study is refused when it loads if `max_usd` cannot pay one run's reservation for every priced shard together, or if a priced shard's part of `max_usd`, or of a ceiling above 0, is below one run's reservation; a model with no price that is not free is refused too.

**Declaring an environment identity.** A shard that ran against other data than its siblings must not join their batch unseen. Declare what a shard runs against with `StudyPlugin.environment_identity`, a function that returns names mapped to SHA-256 hex digests: the platform's configuration, the layout of its federation, the verified ingest manifest of each space. The core calls it once when the shard starts, refuses anything but such names and digests (and a function that raises) with a message that names the plugin file, and keeps the result in the store and the export. A resume of the shard against another identity is refused, naming what changed, and a merge refuses shards whose identities differ. Names and digests only, for the same reason as the label: a name names a role (`data.study`, `layout`), never a private space, provider or host, since a package is public and its identity names travel with the export. A study without a platform, or one that declares nothing, has an empty identity. A campaign whose members run on several platforms (campaign.toml's `platform_fingerprints`, C50) compares it within each platform: the elastic ledger pins one environment for each declared platform at the first join on it, and the merge by run holds each lease store to its platform's pin and to the other stores of that platform, so digests of a backend's own (its layout, its platform's configuration) may differ between platforms and never within one.

A shard's own `check`, `analyze` and `report` work as for any campaign, over its own runs. Its store pins four facts at the first start, with the order seed: the spec, when the shard first started, the identity and the shares. A resume is refused when it gives another spec, label or rule, when a sharded store is resumed without `--shard` or an unsharded one with it, or when the identity or the shares differ. The export of a shard has one more top-level key, `shard`, holding those facts; its run entries are the ones any export has.

**A shard whose host can die outright.** On an HPC batch node the store lives on the node's tmpfs, so a step killed by walltime, a node's end or an OOM loses its `out/`. The shard driver of `deploy/hpc-federation` (`shards.py`, its README) snapshots a running shard's `out/` (its store by the online backup first, then `runs/` and the rest) to the shared filesystem every `snapshot_every_s` seconds and after each run's end, and `--resume` restores the newest good one (O62). A snapshot is a moment: what the dispatcher spent after it is not in the restored store, and a budget that forgot it would let the shard spend past its share. So the driver runs `python -m expcore run ... --spend-journal FILE`, a new file per start in a directory of the shard's own on the shared filesystem: the dispatcher writes a line for every attempt begun, top-up, attempt ended, probe charge and model taken off the reply maximum, after the store commits it and before it spends on it, and a line it cannot write stops it before the spend. The next start counts every journal in that directory against the store, once, before its probes: an attempt the restored store lacks is charged as an interrupted one is, by the call log its journal's call lines sum to, or at its reserved bound when there is none, or at its measured cost when the journal saw it end, and an attempt the restored store holds as running is charged by its own journal's log, which the snapshot's may lag; a top-up or probe charge it lacks at its dollars. Each counts against the shard's share and so the campaign's total, and appears in the export (`lost_in_kill`) and in the report's section "Spend lost in kills". A journal of another campaign or shard (its whole spec: the same label in another partition is another shard) in the directory refuses the start, naming the file; so does a store whose own journal is missing. Any campaign can use `--spend-journal` where its store could be copied back after a kill; a campaign without it is the campaign it was.

**A study that refuses a campaign it must not run, at every shard's start.** On an HPC federation, the shard driver can run one script of your study before each step makes anything (O63). Declare it in the shard manifest (`shards.toml`, operator-local), not in `study.toml`, so that the study's bytes and hash stay every shard's: `pre_step = "guards/pre_step.py"`, a path inside your study's directory (no absolute path, no `..`, no link), and perhaps `pre_step_timeout_s` (60 s by default, at most 600). `shards.py plan` and `lines` record the file's SHA-256 and the lines carry it, so a line run as printed runs the guard, and a file that changed since the plan refuses the step (run `lines` again after any edit to the guard: it pins the file as it is then). The guard is a single plain script, fed to `python -I -B -` on its stdin (so `sys.argv[0]` is `-`, there is no `__file__` and no sibling module of your study can be imported), with the shard's label as `sys.argv[1]` and the stamped `campaign.toml` as `sys.argv[2]` (a path good in the guard alone: read it, never store it). It runs in your study's root, the stamped copy on the shared filesystem, which the step refuses unless it is this user's and no group or other can write to it; the tmpfs copy is not made yet, so the federation's `platform.toml` is at `$EXPCORE_FED_ROOT/platform.toml`, not beside `study.toml`. Its environment is `PATH`, `LC_ALL` and the federation's `EXPCORE_FED_ROOT_PARENT` and `EXPCORE_FED_ROOT` only, and the file is at most 1 MiB. Read the files you need with the standard library; exit 0 to let the step go on, and anything else, a signal or an overrun of the bound refuses the step (exit status 73) with nothing made. Print why on stderr: it is the step's log. A guard cannot see the other shards, only these two arguments, the federation's root and what it reads from the files.

**A study that checks its results before they are final.** The same shape for the check that needs the live federation (your own owner check of what the shard left in it): `post_run = "guards/post_run.py"` in the shard manifest, with `post_run_timeout_s` (300 s by default, at most 1800). It is hashed by `plan` and `lines` with the guard and checked at the step's start (so a missing or changed file refuses the step before anything is spent), and it runs once the dispatcher has exited 0, while the federation is up, before the archive: `python -I -B -` with the script on its stdin, `sys.argv[1]` the shard's label, `sys.argv[2]` the path of the study copy's `out/` on the node's tmpfs and `sys.argv[3]` the dispatcher's exit status (`0`), in the study copy's root, in the dispatcher's own environment. It may write into `out/`, which is archived afterwards. Exit 0 makes the shard's results final; any other exit, a signal or an overrun of the bound leaves them not final: they are archived all the same (nothing is lost), with `final: false` and the reason in the shard's manifest and a `NOT-FINAL.json` in its `out/`, and the step ends with exit status 74. A dispatcher that did not exit 0 does not run it, and its results are not final either. `collect` and `merge` refuse a shard that is not final, naming it. Resume it (`--resume`) once the cause is cleared: the step decides afresh.

**A study that runs only against the federation it was planned for.** `hpcfed.py up` writes `render-identity.json` in each federation's root (O74): the SHA-256 of the platform template as it was read, of the rendered platform's fingerprint, and of each pin it holds (the agent's SIF, the egress shim and collector, oneclient's bundle and, for a REST arm, the 443 mapper's preload as `gateport_sha256`), and a version, with no address, id, path or secret. Two federations rendered from one template with the same pins and data have the same record. To make every shard step refuse a federation rendered otherwise, copy one federation's record into your study and commit it there (`render-identity.expected.json` at the study's root, say), and declare it in the shard manifest: `expect_render_identity = "render-identity.expected.json"`. `plan` and `lines` record the file's hash and the lines carry it (run `lines` again after replacing the file); each step compares its federation's record with it before it makes anything, and a difference ends the step with exit status 73, naming the keys that differ (a changed SIF names `sandbox_sif_sha256` and `platform_fingerprint_sha256`, which holds the pins) and no value. The fingerprints agree across federations only where every space declares its `data_manifest` (C06). If the site declares `HPC_STUDY_ARTIFACTS`, the directory of your tool server's clone and venv, the record also holds the SHA-256 of that directory's tree (`study_artifacts_tree_sha256`: every file's path, size and hash and every directory, links by their target, no path of the directory), so a federation whose artifacts differ by one byte is refused by that key; `up` refuses a tree that holds a special file, or a link whose target leaves the directory (the directory is self-contained: install the interpreter in it and build the venv on it). Whether or not you expect one, each step writes its federation's record into `out/study-state/render-identity.<step id>.json` at its start (a file of its own per step, so a resumed shard keeps one per step), so every snapshot and each shard's archive says which render the shard ran against, and your post-run script can read them there.

**A run taken on a lease.** A fleet that grows and shrinks does not fix its shards in advance: a ledger gives each federation one run at a time (#462), and each is run by `python -m expcore run STUDY --lease FILE` in a store of its own. The lease file names the run, the lease's number, the run's charged attempts in its earlier leases (`attempt_base`), the grant in whole micro-dollars (`grant_micro_usd`), the SHA-256 of the campaign fingerprint it was issued for and its expiry. The command runs exactly that run, with the grant as its whole budget (the run's per-attempt bound still holds, and a grant below one run's reservation holds it before any attempt) and its attempts numbered from the base; the store, pinned under `expcore-shard/5`, takes one lease, once, and a replay, a lease for another campaign, an expired lease and a run with no attempt left are refused. An attempt that is not charged is run again under the number it had, so two leases of one run can each have an attempt of one number: the lease id, written in every record the store's attempts produce (`lease_id`) and in its export's run rows, tells them apart. Merging such stores by run is a later step, and today's `merge` refuses them; without `--lease` nothing changes. The lease file's form is in the interface reference, "A run taken on a lease".

### Merging shards

A campaign run as shards (one `out/` per host) is merged into one batch before anything is analysed. Copy the study, at the commit the shards ran, to the machine that merges, and run `python -m expcore merge STUDY/out SHARD_OUT...` with the `out/` of every shard, each given once. The merge reads the shards and writes only `STUDY/out`, which must not exist or must be empty: `STUDY/out/runs` holds the union of their runs, `STUDY/out/shards/<index>/campaign-snapshot.sqlite` each shard's snapshot of its store, and `STUDY/out/merge.json` the shards (label, start time, shares, number of runs) with the SHA-256 of each snapshot. A shard's `out/` is only read, and may be read-only, as a copy fetched back from another host often is. Its store is read from a private copy, so no file is made or changed there, and so are its records: the merge copies each shard's `runs/` into a staging directory beside `STUDY/out`, replays the copy, and moves the copies that passed into the batch. The merge settles a copy the way `check` settles a batch, and says so on stderr: a declared side file left under its temporary name, which a record beside it names by its SHA-256 (the attempt was killed between writing its record and renaming the file), is renamed to its declared name in the copy, and a partial file no record names is dropped from it. The shard keeps every byte it had, those files included. A shard whose store a dispatcher still holds is refused, and so is one whose store changes while it is copied: merge it once it has finished. Copy each shard's `out/` whole. The `campaign.lock` its dispatcher made is how the merge shows that no dispatcher writes the store while it reads it, so a shard without one, or with one it cannot open or lock, is refused. `check` on a finished study's `out/` and `--after` read a store the same way.

It refuses, naming the shard by its index and label and saying why, shards that are not one campaign run against one environment: a different partition rule or count, a missing or repeated index, one label twice, a different campaign fingerprint, runs in two shards, a run in a shard it does not belong to under the partition of the whole plan (by model when the campaign declares `[shards]`), a run of the plan that no shard holds, a record that fails the replay check (the same one `check` makes, under the code and environment in use), a shard with attempts still running, and shards whose environment identities differ. Nothing is written when it refuses, to `STUDY/out` or to a shard, and an `STUDY/out` that lies inside a shard's `out/` is refused before anything is made.

`check STUDY/out/runs`, `analyze STUDY` and `report STUDY` then work as on any batch. `check` records merge.json's hash and compares each snapshot with the hash merge.json names; `analyze` reads each snapshot once against it. Neither takes merge.json's word for what it says: both rebuild it from the snapshots and the study's plan with the merge's own checks, and refuse a merge.json that differs, so a batch edited after the merge (a shard removed, labels swapped) is refused. The check of a merged batch therefore loads the study's configuration. The batch's export joins the shards': its run lists are in plan order with each entry tagged `"shard": <index>`, a top-level `"shards"` repeats merge.json's list, and the figures that are sums (planned runs, discarded usage, retries, budget holds, the runs and turns of each deployment) are summed, with each deployment's shares computed again from the sums. The export also has a top-level `"shard_retries_by_kind"` (each shard's own retry rows, tagged with the shard, because the summed `retries_by_kind` cannot say which host met a failure) and, in each analysed entry, `"wall_s"` (the attempt's wall time from its shard's snapshot) and `"turn_latency_s"` (the latency of each model turn, in turn order, from the verified record); the export of an unmerged batch, and of a shard on its own, has none of them. The scores and the analysis equal those of one driver of the whole campaign, and so does the report but for its `## Shards` section, which only a merged batch has, after the conditions: a row per shard and condition with the runs planned, analysed, exhausted, unfinished and left out and their shares, the infrastructure attempts per shard and kind, and the median and 90th percentile, with N, of the wall time per run and the latency per model turn. The shards are a check that the hosts are interchangeable, not a factor of the design: nothing there is tested, no score is shown by shard, and every contrast pools all of them. The reset time of a run is not recorded anywhere in the core, so that column reads `not recorded`. What differs from one driver's batch is what belongs to a shard's own sequence: `dispatch_seq`, `started_at` and `lease_wait_s` of an attempt, and so the report's median dispatch position, which pools every shard's own positions. A deployment fingerprint two shards both confirmed is named confirmed by the first shard's witness, where one driver names the earliest. To package a merged study, list `out/merge.json` and `out/shards` in `package.toml` beside `out/runs`. The build refuses a merge.json or a snapshot changed since the check.

### Running a study in batches

Some conditions are ready before others: run states S0 and S1 now and S2 and S3 next week. Do not cut the study down to the first batch, which changes its fingerprint (and once dropped a treatment's target); and do not run the whole study, whose later rows would be attempted and refused. Run the campaign as **selections**: each batch is the runs whose declared factors have the levels you name, a shard of the same campaign, with the study, its factor schema and its fingerprint whole. Give each batch its own copy of the study and its own `out/`, as a shard has. The first batch is `python -m expcore run my-study-now --select state=S0,S1 --shard-label first --sequential`; once it has stopped, the second is `python -m expcore run my-study-later --select state=S2,S3 --shard-label second --sequential --after my-study-now/out`; and `python -m expcore merge my-study/out my-study-now/out my-study-later/out` joins them.

`--select FACTOR=L1,L2` keeps the runs whose value of the factor is one of the levels; give it once per factor, and a run is kept when every factor matches. Only factors the study declares are selected on, never `task`, `model` or `seed`. The selection is given on the command line only, never in `campaign.toml`, so the fingerprint is the whole plan's. `--shard-label` is required, under the shard label's rules. The store, the export, the snapshot and merge.json record the rule `expcore-shard/4` with the selection and its mode. A start is refused before the store is opened for a factor the study does not declare or a level the factor does not have (each named, with what is known), a selection that selects no run or every run, `--select` with `--shard` or with `[shards] per_model` (neither combines with a selection in this version), and a resume under another selection, label or mode, or without `--select`. A selection's plan cannot grow on resume.

**Pairs cross selections.** A shard keeps every pair (task, model, seed) whole; a selection splits them on purpose: the S0-S2 contrast pairs a run of the first batch with one of the second. After the merge the analysis pairs runs by task, model and seed exactly as for one driver, so the scores and the analysis of the merged batches are byte for byte those of one driver of the whole campaign. The two halves of such a pair ran at different times, possibly on a platform that changed in between. The merge checks that every selection recorded the same environment identity, so declare one (`StudyPlugin.environment_identity`) that covers what a contrast across batches relies on.

**The money and the caps never pass the totals.** Choose the mode; nothing is assumed.

- **Concurrent** (the default, for batches that may run at the same time). A selection does not know how many batches there will be, so each takes a part of the whole plan's figure, rounded down: `max_usd` in proportion to the reserved bound of its planned runs (its runs of each priced model times one run's reservation, over the same sum for the whole plan, in whole micro-dollars), each `per_model_usd` ceiling by the model's planned runs, and each `[scheduler.unit_caps]` cap by the planned runs on the unit. Selections that are disjoint and cover the plan, which the merge requires, so sum to at most every total. A part of a cap that is 0 on a unit the selection runs on is refused, naming the unit.
- **Sequential** (`--sequential`, for batches that run one after another). Each selection gets the full caps. The first gets the whole budget; each later one gets the totals minus what the earlier ones actually spent, read from their stores, which `--after` names: give every earlier selection's `out/` (or its store). Each must be a sequential selection of the same campaign and environment identity, stopped (no attempt running and no driver holding its store), disjoint from this one, and still what the later ones it ran before recorded of it. The figure is the budget gate's own: measured attempts, the bound of each attempt whose usage is unknown, every top-up and the admission probes. A release raises only the ceiling of the batch that took it. Never resume an earlier selection once a later one has started: the merge refuses it.

In either mode, a start whose part of `max_usd`, or of a model's ceiling above 0, is below one run's reservation of a model the selection runs is refused, naming the model. With $60 and a $32.975 run, two concurrent halves of $30 are refused; run them with `--sequential`, where the first has $60 and the second $60 less what the first spent.

**The merge** (`python -m expcore merge`, as for shards) refuses, naming the selection by its label and levels: a store that is a shard and not a selection, fewer than two selections, concurrent and sequential selections together, one label twice, another campaign fingerprint or environment identity, a run of the plan that two selections select or none does, a store holding a run its selection does not select, and a record that fails the replay check. Merge with the study at the commit the selections ran: a study whose plan, `models.toml` entries or `[agent]` caps are not the campaign's is refused, since the cover and the spend are judged by them. For sequential selections it also refuses selections that do not form one chain (each later one started `--after` exactly all the earlier ones; one started without `--after` is caught here, since a start cannot tell a first batch from a later one that left it out), a record of an earlier selection its store no longer agrees with (it ran again and spent more), and windows that overlap: a selection's window runs from its first start to the last time one of its attempts began or ended, by the store's whole-second times, and the next must not start before it ends. With a budget, it sums what every selection spent and refuses a total over `max_usd`, or over a `per_model_usd` ceiling, with what releases added. `check` and `analyze` rebuild merge.json from the snapshots with the same checks.

merge.json numbers the selections by their levels, and each entry also holds `selection`, `sequential` and `window`. In the merged export every run entry carries `"selection": <label>` beside `"shard": <index>`, and the report's `## Shards` table names each selection with its levels.

## 5. Score and analyse

```sh
uv run python -m expcore analyze my-study
uv run python -m expcore report my-study
```

`analyze` scores every record anew, from the record and its side files alone, with the scorers the plugin returns, and writes `export.json`, `scores.json` and `analysis.json` under `my-study/out/`. Nothing reads an earlier score back, so `analyze` is also how a study is re-scored after a scorer changes: the scorer is code, so run `check` again first. `report` writes `report.md`: every contrast with its estimate, interval, equivalence margin and interval at 1 - 2 alpha (see section 6), raw and Holm-adjusted p-value and conclusion, the pairs it used and the pairs it is missing by cause, each condition's planned runs and how they ended, the infrastructure failures by condition (every condition, zeros included), the preregistration hash, the code identity, the core version and each scorer's version. `analysis.json` carries the same counts.

The report's column "Arms (A vs B, A - B)" gives the direction of each contrast. With the default estimator (`wilcoxon_cluster_bootstrap`), the estimate is the mean over clusters of each cluster's mean difference A - B, not the difference of the two arms' overall means; the two differ when the clusters hold different numbers of pairs, since every cluster weighs the same.

The fields a scorer reads, section by section, with their types and the closed vocabularies, are listed in [the record's field reference](records.md).

The infrastructure failure the example declares as treatment comes after the model's first turn, so it is an analysed attempt, marked as treatment with its kind, and it is scored as its condition's outcome. A scorer is a pure function of the record and of its side files: no model, no platform, no clock, no path. It returns named numeric outcomes, and an outcome it could not compute is `None`, never 0; a `not_determined` verdict leaves every outcome that depends on the unobserved state `None`.

A treatment outcome is what the agent achieved under the manipulation, so a scorer returns values for a treatment attempt: the failure itself (the example's agent gave no answer, so its accuracy is 0) and what the agent did before it (its rounds and lookups). `None` stays reserved for what could not be measured, and it drops the run's pair from every contrast on that outcome: the attempt is scored as treatment and then leaves the comparison it was kept for. The analysis counts these drops per contrast. A confirmatory contrast (one in the Holm family) with any drop is refused, naming the contrast, the count and the fix, unless its preregistration says how treatment attempts enter it:

- `treatment_outcomes = "scored"`: the scorer returns values for them. This is a claim the analysis checks: a confirmatory contrast that still loses a pair to a treatment attempt's `None` is refused. For a rare attempt that genuinely could not be measured, the contrast may preregister `max_unscored_treatment = N` (0 unless set; only on a contrast in the Holm family that declares `"scored"`; it cannot excuse every treatment attempt of the contrast), and the report shows how many pairs that cost;
- `treatment_outcomes = "excluded"`: every pair with a treatment attempt is left out of that contrast, whatever the scorer returned, and the report names the contrast and how many pairs it left out beside its result. A confirmatory contrast this leaves with no pair is refused, since its conclusion would read as no effect detected.

An exploratory contrast reports its drops and is not refused. The example's confirmatory contrast on the treatment condition declares its choice:

```toml
# my-study/preregistration.toml
[contrasts.relay-vs-baseline]
treatment_outcomes = "scored"
```

Here is a scorer applied to the treatment attempt. Its record also holds the snapshot of the example's instrument, taken when the loop returned after the outage, as it is after every run that returns a record:

```python
from expcore.records.record import load_record, record_filename
from expcore.records.rescore import rescore

export = json.loads(Path("my-study/out/export.json").read_text())
treated = [e for e in export["analysed_attempts"] if e["treatment"]]
assert {(e["condition"], e["infra_kind"]) for e in treated} == {("relay-down", "knowledge")}
entry = treated[0]
record = load_record(Path("my-study/out/runs") / entry["run_dir"] / record_filename(entry["run_key"], entry["attempt"]))
assert record.instruments["facts"] == {"ok": True, "served": 1}  # the platform served one fact before the outage
assert record.prompt["user"]["slots"]["REGION"] == study.tasks["lake"].attributes["region"] == "north"  # per task


class LookupCount:
    """How many lookups the agent made, under the declared treatment as well: the lookups before the failure count."""

    name = "lookups"
    version = "1"

    def score(self, record):
        if record.outcome["name"] == "infrastructure" and not record.outcome["treatment"]:
            # set aside and run again: the core never scores it, and nothing the agent did can be judged
            return {"verdict": "not_determined", "outcomes": {"lookups": None}}
        looked = [call for call in record.tool_calls if call["name"] == "lookup"]
        return {"verdict": "fulfilled", "outcomes": {"lookups": float(len(looked))}}


scored = rescore(record, [LookupCount()])
assert scored.scores["lookups"] == {
    "version": "1",
    "result": {"verdict": "fulfilled", "outcomes": {"lookups": 1.0}},  # one lookup, then the tool server went down
}

analysis = json.loads(Path("my-study/out/analysis.json").read_text())
relay = next(c for c in analysis["contrasts"] if c["name"] == "relay-vs-baseline")
assert relay["treatment_outcomes"] == "scored" and relay["pairs_missing"]["treatment_outcome_none"] == 0
assert relay["n_pairs"] == 8  # both treatment attempts stay in their own contrast
```

A measure computed from a side file's content ([section 4](#side-files)) comes from a scorer that declares a `side_files` parameter. It is handed the record's side files by declared pattern, as the bytes the loader read once, hashed and paired with the hash the record names: `analyze`, `report`, `regenerate` and a package's `make check` take them from the bytes they verified against the check, and `rescore_files(directory, scorers, side_files=study.side_files)` reads them beside the record of an attempt directory. The scorer never sees a path, so what it reads is what was verified, and the same batch gives the same scores through each of them. A record with no side file, or a study that declares none, gives an empty mapping. A side file that no longer matches is refused before any scorer runs. A scorer that takes only the record is called as before:

```python
import gzip


class LoggedRanges:
    """A measure from a side file's content: the bytes the analysis verified, never a path."""

    name = "ranges"
    version = "1"

    def score(self, record, side_files):
        data = side_files.get("extent_ranges.json.gz")  # by the pattern study.toml declares
        if data is None:  # this run made no side file
            return {"verdict": "not_determined", "outcomes": {"ranges": None}}
        return {"verdict": "fulfilled", "outcomes": {"ranges": float(len(json.loads(gzip.decompress(data))))}}


scored = rescore(record, [LookupCount(), LoggedRanges()], side_files={})  # the example declares no side file
assert scored.scores["ranges"]["result"]["outcomes"] == {"ranges": None}
assert scored.scores["lookups"]["result"]["outcomes"] == {"lookups": 1.0}
```

### Which tool hash to compare

Two hashes describe a run's tools. `tools_sha256`, which the plugin computes for each condition from the tools it declares (their names, descriptions, schemas and terminal flags), is what the campaign fingerprint holds. The record's `prompt.tools_sha256` holds the other, `ToolBox.manifest_sha256`: the definitions the model was sent, whose descriptions end with the sentence that states the output cap, and the terminal flags. They differ for the same tools, by design. To check that conditions differ only in which tools they expose, compare `tools_sha256` values: the plugin's for each condition, and the one recomputed from a record's `tools`, which the record keeps as declared, before the cap sentence ([two tool hashes](interfaces.md#two-tool-hashes)).

```python
from expcore.plugin import ToolSpec
from expcore.study.plugin import StudyContext, load_plugin, tools_sha256

plugin = load_plugin(StudyContext(study, {}))
exposed = tools_sha256([ToolSpec(**tool) for tool in record.tools])  # the treated run's tools, as declared
assert exposed == plugin.tools["relay-down"] == plugin.tools["baseline"] != plugin.tools["extended"]
assert record.prompt["tools_sha256"] != exposed  # what the model was sent: the cap sentence in each description
```

### Analysing without the platform

`build` often needs what the run needed: the rendered federation, the site's variables. A batch run on an HPC allocation is analysed after copy-back, where neither exists, and the analysis needs only the scorers. Define `build_analysis(context)` beside `build` in the plugin, with the same context, returning a `StudyPlugin` whose `scorers` are the ones `build` gives (make both from one function, so the two cannot drift). `analyze`, `report`, `regenerate` and the package's check call it when it is there and `build` when it is not; nothing else of what it returns is read, so give it no prompts, tools, executor or backend factory that would need the platform. A run never calls it. Define it when `build` needs the platform and leave it out when `build` runs wherever the analysis does, as the example's does:

```python
from expcore.study.analysis_plugin import load_analysis_plugin

analysis = load_analysis_plugin(StudyContext(study, {}))
assert not analysis.from_build_analysis  # the example defines `build` alone, so its analysis is built by `build`
assert analysis.plugin.scorer_digest() == plugin.scorer_digest()
```

The campaign records the digest of the run's scorers (their names and versions) in its fingerprint, and `analyze` refuses a `build_analysis` whose scorers have another, naming them: change a scorer's `version` when its behaviour changes, as for any scorer, so that this can see it, and let the version cover what the scorer is built from as well as its code (below). A store whose snapshot records no valid digest is refused too, since every fingerprint the core writes holds one. Scorers must come out the same in both builders: build them from values both can read (a file of the study, not the platform's settings), and declare `version` on each, since a scorer without one is versioned by the hash of its file and adding `build_analysis` to that file would change it. With `build_analysis` defined the campaign's scorers are the reference, so a scorer changed since the run is refused unless you ask for the re-score with `--rescore`, below. See [what the plugin may define](interfaces.md#the-study-plugin).

**A scorer's identity covers everything that decides its scores.** The digest is made of each scorer's name and the version it declares, and of nothing else: not its code, not what it is built from. A scorer that declares no version is versioned by the hash of the file its code is in, which covers no reference kept in another file. So the name and version must cover the scorer's code and its reference inputs, such as an answer key or a table of expected values. A scorer reads the reference when it is built, never in `score`, which opens no file by path. If the version names the code alone, `build_analysis` can build the scorer from another reference and the digest still matches: the analysis is not refused and records no re-score, though its scores are not the run's. Fold a hash of the reference into the version, taken from the bytes that are parsed:

```python
import hashlib
import json

from expcore.study.plugin import scorers_digest


class AnswerKeyScorer:
    """Accuracy against an answer key that the study keeps in a file, read once when the scorer is built."""

    name = "answer-key"
    CODE_VERSION = "2"  # change it whenever this class's behaviour changes

    def __init__(self, key_bytes: bytes) -> None:
        self.key = json.loads(key_bytes)
        # the version covers the code and the key: the hash is of the bytes that were parsed, not of a second read
        self.version = f"{self.CODE_VERSION}+key-{hashlib.sha256(key_bytes).hexdigest()[:12]}"

    def score(self, record):
        submitted = [c for c in record.tool_calls if c["name"] == "submit" and c["status"] == "ok"]
        answer = submitted[-1]["arguments"].get("answer") if submitted else None
        return {"outcomes": {"accuracy": float(answer == self.key[record.factors["task"]])}}


first_key = json.dumps({"largest-moon": "Titan"}).encode()  # a mistake in the key, found after the batch
fixed_key = json.dumps({"largest-moon": "Ganymede"}).encode()
assert AnswerKeyScorer(first_key).version != AnswerKeyScorer(fixed_key).version  # the same code, another key
assert scorers_digest([AnswerKeyScorer(first_key)]) != scorers_digest([AnswerKeyScorer(fixed_key)])  # so refused
assert scorers_digest([AnswerKeyScorer(first_key)]) == scorers_digest([AnswerKeyScorer(first_key)])  # the same: equal
```

The version, hash included, is what `scores.json`, `analysis.json` and the report's `Scorers` line record, so a reader sees which key scored.

**Correcting a scorer after an HPC batch.** A scorer is found wrong after the batch is copied back, where `build` cannot run. Fix it and change its `version`, in the one function both builders call; a reference it is built from, corrected, is a correction of the scorer in the same way, and with its hash folded into the version, as above, the version changes by itself. The scorer is code, so the replay check is stale: run `check` again on the batch (it builds nothing, so it needs no federation). Then run `analyze my-study --rescore` and `report my-study --rescore`. Without the flag both refuse, naming the scorers. With it the analysis scores every record anew with the corrected scorer, and says so: `scores.json`, the `scorers` of `analysis.json` and the report's `Scorers` line hold the new version, as any re-score does (R13), and `analysis.json` (`rescore`) and one line of the report's Provenance hold the digest the campaign recorded and the digest of the scorers used. They cannot name the scorer that changed, because the campaign records one digest of all its scorers: keep the old version in your own notes or in git. The flag changes nothing when the scorers are the campaign's own, and nothing for a module without `build_analysis`. A store that records no digest is refused with the flag too. Then build the replication package as for any study, with no flag: the decision was recorded at `analyze`, so the package's build, its `make check` and `package-check` honour it, and an anonymised package does too. A differing scorer digest is accepted exactly when the `analysis.json` that ships holds a `rescore` entry equal to what the check works out now, the digests the store recorded and the digest of the scorers in the package's plugin; with no entry, with an entry for other scorers or another store, or with a store that records no digest, the build and the check refuse as `analyze` does, and they never re-ask. The package's outputs are still compared byte for byte with what the records give, so an entry on a batch that re-scored nothing fails as differing, and the package carries the `rescore` entry and the Provenance line, so a reader of it sees the re-score.

### What each model cost

`analysis.json` has `model_usage` and `report.md` a section "Model usage and spend" (and one line of the provenance, `- Spend: ...`) for every analysis, so a reader can tell what the campaign spent per model, the tokens, how many attempts were set aside, which model ids served it and how often its requests were retried (C39). Nothing in it is priced or counted again: it is the budget gate's own figure broken down, read from the snapshot of the store the check took, the verified records and your `models.toml`.

- **Spend by model** gives each model's total, the part spent on the attempts the analysis uses and the part on the rest, and the total on each basis. **Cost per scored run is the first figure over the number of scored runs; the rest is the overhead beside it**, and it is not small when attempts were set aside, harness errors, interrupted or lost in a kill: those were never scored and were paid for all the same.
- **The basis is the one the dollars were charged on.** *Measured*: the attempt's counts at the model's price, each request at its own tier. *Measured plus in flight*: an interrupted attempt's replies and one request sent and not answered, at the most one request can cost. *Bound*: the most its caps let it cost, because its usage is unknown (a count the endpoint did not report, a run killed before its log could be read, a model whose cost cannot be told from the totals). *Top-ups* and the *probes* of admission are charged apart. An attempt charged a measured zero (it failed before any request was sent, C05) has 0 tokens and 0 dollars, measured.
- **`n/a` is not 0.** A model with no price has tokens and no dollars. If `models.toml` or the `[agent]` caps are not the ones the campaign ran under (compared with the campaign fingerprint), no dollar is shown for any model and the provenance line says why; a priced model with no `context_tokens` cannot be bounded, so a campaign made before that rule still analyses, reports and regenerates, with `n/a` where a bound was needed. A count the endpoint did not report is counted under Usage incomplete and is not added as 0.
- **Served ids and retries come from the records** of the batch: each served model id and system fingerprint a model's turns carried, with the turns and records; `not reported` for a reply that named none (a stub's, say), never the id you asked for. Retries inside an attempt are the transient errors the backend retried before a reply, by kind, with the seconds waited; the attempts set aside as infrastructure are those of the export's `retries_by_kind`, added over the conditions.
- **A batch merged from shards** adds its shards' figures, so its probes are the sum of its shards' (each shard's start probes its own models and pays for it); every other figure is what one driver of the whole campaign would show. The figures are the same on every machine: `regenerate` and a package's check derive the same bytes.

### How pairs become a contrast's input

What a contrast estimates is decided by how its pairs are combined, in stages of plain means:

1. **Pairs.** A pair is one run of each arm with the same pairing key: task, model and seed for a contrast between two named conditions, and every other factor of the run key as well for a factor contrast. Its difference is A - B on the contrast's outcome. A pair whose outcome is missing on either side is left out and counted by its cause.
2. **Per task and model.** The pairs of one task and one model (its seeds, and a factor contrast's levels of the other factors) are averaged into one value.
3. **Per cluster and model.** The task values of one cluster (the tasks with one value of the contrast's `cluster` attribute) and one model are averaged, each task with equal weight whatever its number of pairs. These are the cells of the estimator's input, `PairedDifferences.matrix`: a row per cluster, a column per model, NaN where a model has no pair in a cluster.
4. **Per cluster.** A cluster's difference is the mean over the models that have a cell in it, each model with equal weight (`cluster_differences`).

`wilcoxon_cluster_bootstrap` tests those cluster differences with a signed-rank test (after snapping float noise and dropping zero differences, which it counts), its estimate is their mean, and its interval resamples whole clusters, one draw for every model. The cluster is the unit of inference: a task with more seeds, or a cluster with more tasks, weighs no more than another, and each model counts the same however many runs it has. The example has two regions, so each of its contrasts has two clusters.

```python
import numpy as np

from expcore.stats.estimators import PairedDifferences

cells = PairedDifferences(("north", "south"), ("alpha-stub", "beta-stub"), np.array([[1.0, 0.0], [0.5, np.nan]]))
assert list(cells.cluster_differences) == [0.5, 0.5]  # south: beta-stub has no pair there, so alpha-stub's alone
assert relay["n_clusters"] == len({task.attributes["region"] for task in study.tasks.values()}) == 2
```

**An outcome per unit of another.** "Tokens per correct result" is a ratio of sums, not a mean of per-run ratios: a failed run has no ratio of its own, and its tokens still count. A contrast of it names `estimator = "ratio"`, `numerator = "tokens"` and `denominator = "success"` in place of `outcome`, and must declare what a cluster with no correct result does: `zero_denominator = "exclude"` (the cluster leaves the contrast, and its pairs are counted as such in the report) or `zero_denominator = "continuity"` with `continuity_correction = 0.5` (added to both sums of both arms in every cluster). Its pairs are those of any contrast, but they are not averaged: in each cluster, each arm's numerator and denominator are summed over every task, model and seed, so within a cluster each run weighs the same and the models are pooled, and the cluster's value is the natural log of A's ratio over B's. The estimate is the mean of those log ratios, tested and resampled as above; exp of it is how many times A's cost per success is B's, as a geometric mean over clusters.

Pooling the models is a choice of estimand: the pooled ratio leans toward the models that spend the most, and a cluster loses its value only when all its models together have no correct result. A study whose power analysis estimated per (model, instance) cell and inferred over instances declares that estimation unit, and keeps the instance as its cluster: `cluster = "region"` with `estimation_unit = ["model", "region"]`. Each model's cell of a region is then summed over that model's runs alone, the zero rule excludes a cell and counts it with its pairs, and the region's value is the mean of its cells' log ratios, each model weighing the same, as a contrast of one outcome averages its models. The region stays the independent unit: the test, the bootstrap and the minimum detectable effect count regions, a region drops only when every cell of it is lost, and four models on 150 instances are 150 units, not 600. The cells of one region share its response to the treatment, so they are never counted as independent: `cluster = ["model", "region"]` is refused, saying so. `analysis.json` (`estimation_unit`, `independent_unit`, `n_cells`, `cells_lost`) and the report name both units and count the cells, and the report adds each model's estimate over its own cells, an exploratory breakdown. To bound an outcome, declare one ratio contrast per bound, each naming its own `numerator` column (the estimate on the lower-bound tokens, the adverse assignment on the upper-bound ones); each has its own result, and a missing value in one column touches only the contrast that reads it. A sensitivity estimate that puts the arms at different bounds, arm A at its upper-bound tokens and arm B at its lower-bound ones, is one more declared contrast beside the main one, with a column per arm: `numerator_a = "tokens_high"` and `numerator_b = "tokens_low"` (each defaults to `numerator`, and `denominator_a` and `denominator_b` to `denominator`). Each arm's runs are read in that arm's columns only, so arm B's runs need not have `tokens_high`; a `numerator` beside both per-arm keys, read by neither arm, is refused, and so is one per-arm key without a `numerator` for the other arm. `analysis.json` and the report name each arm's column. Its scorer must return the numerator for every run, a failed run's included: a confirmatory ratio contrast that loses a pair because a run's numerator is `None` while its denominator is 0 is refused, since its ratio would then count the cost of the successful runs alone. [The interfaces](interfaces.md#a-ratio-contrast) give the estimand, the zero rule and the outputs in full.

**A rate within one arm.** A descriptive hypothesis, such as "agents rarely wait", needs no contrast: declare a one-arm estimate in `[descriptives.<name>]` with the `conditions` it is over (one, or several pooled), the `cluster`, and an `outcome`, whose mean over the arm's runs is aggregated to clusters as a contrast's differences are; or a `numerator` and a `denominator` for a ratio of their totals, such as queries per placement. It gets an interval from the same cluster bootstrap, and no test: it is in no Holm family and the report shows it apart, as descriptive. Beside every contrast the report also gives each arm's finish rate and the runs it lost by cause, so a comparison made on the runs that finished shows how many of each arm's planned runs that is. [The interfaces](interfaces.md#one-arm-estimates-and-each-arms-runs) give the estimands and the intervals.

### Unknown platform estimates are data

A study on the Onedata platform reads the run-end platform probes from each record's instruments (`platform_probes`). Per tracked provider, keyed by its position in `platform.toml` (`providers[i]`, never its name, since records are published), they give `gained_bytes` (placement gained: the bytes of the blocks the provider's block map shows at run end that it did not show at run start; what it showed at the start and no longer does is `lost_bytes`, kept apart, so it is not a net change, and it is not bytes on the wire), `transfer_bytes_in` (what the transfers in the run window moved into it), and `on_demand_lower_bound`, which is `None` whenever one of its inputs is not established, with each reason in `unknown` (`transfer_not_ended`, `transfer_carried_over`, `listing_not_settled`, ...).

That missingness is informative. An estimate is unknown exactly when, for example, the agent starts a transfer and its run ends first, which is likelier under conditions that encourage placement, so dropping the unknowns would bias a comparison between conditions. Count them per condition and reason over every attempt, set-aside and excluded ones as well as those analysed, and report the counts beside any analysis of the bound; never drop them silently. `gained_bytes` and `transfer_bytes_in` are missing far less often, when a block map or the transfer listing could not be read or a tracked path named another file at the run's end than at its start, but they too can be missing (the split is then `None`), so count those as well, under `no_split`, whichever measure you analyse; or analyse the bound and state its missingness as a limitation. A study without the platform has no probes, and the count is empty:

```python
from collections import Counter


def unknown_on_demand(export, runs):
    """Count the on-demand estimates that are unknown, by condition, provider and reason, over every attempt's record
    under `runs`, analysed, set aside or excluded. An attempt whose probes give no split at all counts once under the
    reason "no_split"."""
    condition_of = {
        entry["run_key"]: entry["condition"]
        for part in ("analysed_attempts", "exhausted_runs", "unfinished_runs", "excluded_attempts")
        for entry in export.get(part, [])
    }
    counts = Counter()
    for path in sorted(runs.glob("*/try*/*.json")):
        if not path.name.split(".")[0].isalnum() or path.name.count(".") != 2:
            continue  # only record files, named <sha256 of the run key>.<attempt>.json
        record = load_record(path)
        entry = {"condition": condition_of.get(record.run_key, "unknown condition")}
        probes = record.instruments.get("platform_probes")
        if probes is None:  # no platform: nothing to count
            continue
        if probes.get("on_demand") is None:
            counts[entry["condition"], None, "no_split"] += 1
            continue
        for provider, split in probes["on_demand"].items():
            for reason in split["unknown"] or ():
                counts[entry["condition"], provider, reason] += 1
    return counts


counts = unknown_on_demand(export, Path("my-study/out/runs"))
for (condition, provider, reason), n in sorted(counts.items(), key=str):
    print(condition, provider, reason, n)
records = [p for p in Path("my-study/out/runs").glob("*/try*/*.json") if p.name.count(".") == 2]
assert records and all(load_record(p).run_key for p in records)  # every attempt's record is read
assert counts == Counter()  # the example study runs without the platform
```

A study's own code that polls a transfer until it ends (a scripted persona, a check) reads the job's state the way the probes do, `expcore_onedata.transferrecord.job_of(...).state` or `state_of(record)`, and stops when it is in `expcore_onedata.transferwindow.FINAL_STATES`; it never takes a status field of its own choosing. A 25.0 record carries both halves and marks the one its job does not do `skipped`, so a reader of the first field present, or one that wants every field to agree, takes an active eviction for ended or never sees a replication end. Cores before this release read every ended replication and eviction as `conflicting`, so a run recorded with one has `transfer_not_ended` and `transfer_carried_over` where its jobs had ended (O32).

### Fault injection: compare like isolation with like

On the Onedata platform a condition whose manipulation is a provider outage (`infrastructure_is_treatment = [{ kind = "provider_outage", target = "providers[1]" }]`, with `[faults]` in platform.toml and `platforms = ["expcore_onedata.sandbox.kinds"]` in `[study]`, the module that registers `provider_outage` and the injector's own failure, `injector_failure`, which no condition may declare) runs alone on the federation (the target is not optional: `infrastructure_is_treatment = ["provider_outage"]`, the plain name, is refused when the study is loaded, naming the file, the condition and the kind, because it would score any provider's outage as the manipulation, so a smoke that cuts a study to one condition keeps each condition's `{ kind, target }` table and not the kind names alone): its run admission is exclusive, so no other run shares the federation while the provider is down. The injector hands the federation back only when the restored provider serves, not merely when its container runs with a new identity: a restarted provider can refuse connections for the better part of a minute, and a control run that started on it would meet outage-like refusals that its agent may absorb without any recorded infrastructure error. It waits, at most `ready_timeout_s` of `[faults]` (180 s by default), until the provider's container is healthy and the platform's authenticated read through it answers, records the wait as `ready_after_s` in its snapshot, and otherwise leaves the restore unverified, the injection open and the health gate failing. A restore that is not verified is never scored either: the injector's reading in the record says `restore_verified: false` (with `how`, `identity_changed` and `serving`), and the campaign sets such an attempt aside as `injector_failure` and runs it again, whatever its outcome was and whatever the post-run health check decided, even when the executor kept its record (`FaultInjector.running` returns for it, and `session` raises). It then keeps the federation for the session drain after the run's mount and REST gate have ended (`[faults] session_drain_s`, 320 s by default; see "After an outage" below). A control that shares the federation with concurrent runs differs from it in load as well as in the fault, and a contrast between the two confounds them. Either give the control the same isolation, a condition with no fault that declares `exclusive = true`, or restrict the contrast to measures that do not depend on the federation's load. `exclusive = true` needs a run admission to hold: on a platform without `[faults]` it is refused at the start, naming the file and the key. Before analysing, check what each compared attempt actually held: the export's `admission` is `shared`, `exclusive`, or `none` for a study without admission, as stored when the attempt was admitted, never inferred from its condition.

```python
import expcore_onedata.sandbox.kinds  # what [study] platforms imports before study.toml's conditions are validated
from expcore.campaign.factors import load_factor_schema

design = Path("isolated-design.toml")
design.write_text(
    """
[factors.fault]
levels = ["outage", "none"]

[identity]
order = ["task", "fault", "model", "seed"]

[conditions.outage]
fault = "outage"
infrastructure_is_treatment = [{ kind = "provider_outage", target = "providers[1]" }]

[conditions.matched-control]
fault = "none"
exclusive = true
"""
)
isolated = load_factor_schema(design)
assert isolated.exclusive == {"outage": False, "matched-control": True}


def admission_by_condition(export):
    """The admission modes each condition's analysed attempts held."""
    held = {}
    for entry in export["analysed_attempts"]:
        held.setdefault(entry["condition"], set()).add(entry["admission"])
    return held


held = admission_by_condition(export)
assert all(len(modes) == 1 for modes in held.values())  # each condition ran under one isolation
assert held == dict.fromkeys(held, {"none"})  # the example study has no run admission
```

A setting that holds for the whole campaign (a mount level's declared `io_mode`, the bound on a tool server's calls, the caps) is in the campaign fingerprint, and `export.json` carries it as `campaign_fingerprint`, with its SHA-256, exactly as the store records it. A report reads it from there and need not open `state.sqlite`. Before it trusts the export, it checks which campaign it is of, against the hash of the snapshot the check made (or `merge.json`'s `fingerprint`, for a merged batch). An export of another campaign is refused naming both hashes; an export from before the key says `fingerprint not recorded` and is not refused, so a report that must have the fingerprint tests for that line:

```python
from expcore.campaign.export import NOT_RECORDED, read_export, stored_fingerprint_sha256, verify_export_fingerprint
from expcore.campaign.snapshot import StoreSnapshot

snapshot = StoreSnapshot(Path("my-study/out/runs/campaign-snapshot.sqlite").read_bytes(), load_study("my-study").schema)
saved = read_export(Path("my-study/out/export.json"))
assert verify_export_fingerprint(saved, stored_fingerprint_sha256(snapshot)) != NOT_RECORDED
fingerprint = saved["campaign_fingerprint"]["fingerprint"]
assert set(fingerprint["caps"]) and fingerprint["environment"]["distributions"]  # what the report may read from it
snapshot.close()
```

### Judging an outage run: was the outage the run's own?

The platform's post-run check compares every space with its declared providers, and a provider Onezone still reports offline after the run's restore fails it, with a text that names the first failing space only (`spaces[1]: declared provider(s) reported offline: providers[1]`). A study with several spaces cannot tell from that text whether the one provider its run took down is all that is offline, or another provider is too. The check makes the answer beside the text (O90, `expcore_onedata.healthreading`): `PlatformHealth.reading` holds, for every declared space, whether it was read completely and which providers it reports offline, by label, and the targets the run's own attempt took down, from its own journal lines. `target_only(reading)` asks the question:

- `True`: every space was read, and everything offline is a target of this run (nothing offline is `True` too);
- `False`: a provider the run did not take down is offline in a space that was read;
- `None`: the reading cannot say. A space was not read (the answer lacks it, its providers are not exactly its declared set, or only the tool server's token reaches it, so **a platform with such a space always answers `None`**), the call never reached the spaces, or something is offline and the journal could not be read. Treat it as the run's reading being unusable, never as `True`.

The core's own judgment is unchanged: a failing post-run check sets an attempt that would have been scored aside as infrastructure of `[scheduler] health_kind`, and leaves a run that already ended as the condition's treatment scored, with an event. A study that wants a run whose only offline provider is its own target to stand as a clean run wraps the check; the reading is read in the thread the gate gave the check, so a wrapper has it as soon as the platform's check has answered:

```python
from expcore.campaign.health_context import POST_RUN, CheckContext
from expcore.campaign.healthgate import Health
from expcore_onedata.healthreading import target_only


class OutageAwareHealth:
    """The platform's check, but a post-run reading that shows only the run's own target offline is a pass."""

    def __init__(self, platform_health):
        self.platform_health = platform_health

    def max_deferral_s(self):
        return self.platform_health.max_deferral_s()  # the campaign holds its max_defer_s to the platform's bound

    def __call__(self, context: CheckContext | None = None) -> Health:
        verdict = self.platform_health()
        reading = self.platform_health.reading
        own_outage = (
            context is not None
            and context.phase == POST_RUN
            and not verdict.ok
            and not verdict.deferred
            and reading is not None
            and bool(reading.offline)
            and target_only(reading) is True
        )
        if own_outage:
            return Health(True, f"post-run: only the run's own target is reported offline: {sorted(reading.offline)}")
        return verdict
```

What the wrapper keeps and what it gives up:

- It relaxes a post-run check only: before a run, a target still reported offline means the federation is not back to its baseline, and the run waits as it does.
- With `target_only` true, every space was read and passed the name and membership comparison, so what failed the call was the offline set alone; a failure of the fault gate, the baseline or the content type leaves the reading `UNREAD`, and `None` never relaxes anything.
- While a provider is reported offline the platform's check stops at the space and **does not run its link check**; a wrapper that turns that call into a pass has skipped it for that call. The next run's pre-run check runs it.
- The reading is made in both orders: after the restore (the injector's own order, the post-run check the scheduler makes) and inside the run's own open injection (an executor that reads health before it restores; its own entry is not an unsettled injection under its own admission, and the reading says the target is `held`). The scheduler's own post-run check never explains an own entry that is still open once the executor has returned: it is a leftover. Another attempt's open injection, an entry that names no attempt, a failed restore, a heal's restart and an entry whose injector is gone (an executor that returned without restoring) are never explained: the fault gate answers them and the reading is `UNREAD`. A run whose restore failed is set aside as `injector_failure` before any health judgment, whatever the wrapper does. Take the reading from the full chain, `healthreading.checked(platform_health)`, never from `platform_health.space()`, which skips the fault gate.
- Record it, so that the merged batch carries it: the attempt's marker and a store event of kind `post_run_health` always keep the reading the post-run check noted, but the record is your executor's, written before that check, and it holds the reading only if your executor takes it. The sandbox's collected `metadata.json`, and the run facts in it, are not in a merged batch (a file in a run directory that is neither a record nor a declared side file makes the merge refuse the shard). The way that is: an instrument, whose snapshot is in `record.instruments`, which is replayed, hashed and packaged with the record. `healthreading.PostRunHealth(platform_health)` is one: list it AFTER your fault injector so that it finishes inside the injection, before the restore (instruments finish in the reverse of their list order), and judge from `target_only(reading_in_instruments(record.instruments))`. If your injector instead restores when its own session closes, before your executor runs `finish_instruments`, a bare `PostRunHealth` reads after the restore (the target is back, nothing is held, and the reading says nothing of the outage): call `take()` on it ONCE inside the injection, after the agent loop and before you collect and the session closes. It makes the one call then, and `finish` returns that snapshot unchanged. A second `take` raises; a `take` whose check raised is recorded by `finish` as a failed finish (unknown), never replaced by a fresh reading; with no `take` nothing changes. To make your own verdict inside the session, after `take` and before the instruments finish, read the read-only property `taken`: a deep copy of the kept snapshot (so changing it never changes what `finish` returns), without consuming it, and None before `take`, after `start` or `finish`, and when the take's check raised. Give each run its own instance, or let `start` clear the one an earlier run left. Run your injection inside the attempt's context, as the core's injector does, so that its journal entry names the attempt: an entry with no attempt as its owner is never explained and stays unsettled. Inside an injection the full check can run its link check against the provider you took down when Onezone still shows it online; that call fails and raises the federation's link epoch, and the reading it made first stays valid.

### Tools outside a campaign: hold the federation shared

A smoke driver, a warm-up or a `verify` is no campaign attempt, so it holds no run admission, and on a platform with `[faults]` nothing keeps an outage from taking a provider down or bringing it back while the tool reads and writes through it. Take the federation's shared admission around everything such a tool does on it, the same one a campaign attempt takes, so an outage run waits for the tool and the tool waits for an outage run. Give the reason, in your own words: it goes into the record of who held the federation, `shared-holds.jsonl` beside the fault journal, with the process (boot id, pid and start time) and the start and end, and nowhere else.

```python
import tempfile
from pathlib import Path

from expcore_onedata.config import load_platform
from expcore_onedata.testing import write_platform
from expcore_onedata.tool_admission import shared_admission


def faults_document(document):
    document["faults"] = {
        "sanctioned": True,
        "journal": "fault-journal",
        "compose_file": "compose.yaml",
        "project": "stack-a",
        "services": {"alpha": "store-one", "beta": "store-two"},
    }
    document["tokens"]["margin_s"] = 2134  # [faults] needs it declared: the least for these defaults (below)


smoke_platform = write_platform(Path(tempfile.mkdtemp()), faults_document)
smoke_config = load_platform(smoke_platform, require_secrets=False)  # a real run keeps its secrets
with shared_admission(smoke_config, reason="smoke_warmup", timeout_s=60) as admission:
    assert not admission.exclusive  # held shared: no outage can start until this block ends
    # start the sandbox and the tool server here, read, write: both accept this admission as a run's
```

- It waits for an outage run in progress, its restore, heal and session drain included (below), at most `timeout_s` (`[faults] admission_timeout_s` when you pass none; `0` tries once), then raises `FederationBusy`, of kind `federation_busy`: the same uncharged hold a campaign run's wait ends in.
- It refuses, naming why, while an injection is open or the fault journal cannot be read, so a tool never starts on a federation with a provider down. Pass `ingest_journals=[...]`, the journals of the preallocated ingests, and it also refuses while a baseline is not whole or a live run is resetting it.
- It releases when the block ends, on an exception too, and the kernel drops it with a tool that dies. Everything the tool does on the federation belongs inside the block: a thread or a subprocess that outlives it is not held back from an outage, and a worker that must outlive it takes `retain_admission()` first and gives it up when it ends.
- Its `reason` goes into the record of the holds, which is published with the study, so it is a short code: a lower-case letter, then up to 63 lower-case letters, digits or underscores (`smoke_warmup`, `reset_between_batches`), holding no name the platform's configuration gives (the zone's, a provider's name, id or host, a space's label, name, id or prefix), whatever its case or separators. Anything else is refused (`ValueError`) before anything is taken, naming the argument.
- A warm-up that a smoke driver calls inside its own block takes none of its own: it uses the driver's. A driver in an event loop uses `shared_admission_async`. On a platform without `[faults]` it yields `None`.

### After an outage: the session gate and the link heal

An outage can leave a link stuck between two providers neither of which was taken down. On the live slot of 14 Nov 2026 a provider that fetched from the stopped owner had its rtransfer link crash and come back, and a reader whose link to it never reconnected failed every fetch from it while every other pair transferred. Another study's federation showed every pair with the crashed provider as source failing, except the one whose reader started after the crash. The restore therefore checks every ordered pair, and stays unverified while one fails (`links_stuck`). Before that check it waits, at most `gate_timeout_s` (240 s), until Onezone shows every provider online and each peer's session to the restored provider answers (the session gate). After a long outage the peers renew those sessions on a backoff of up to 180 s, and a check run before they are up could itself crash a link. Both the gate and the check are always on.

What happens on `links_stuck` is yours to declare, in `[faults] heal`:

- **`"off"`**, the default. The restore fails closed, the campaign holds, and someone mends the link by hand: restart every provider's rtransfer link in quick succession (`rtransfer_config:restart_link()`), or the stuck reader's container. Choose it when an operator watches the campaign, or when an unplanned restart would cost the study more than a held campaign.
- **`"all_links"`**, the primary mode. Between runs the injector pings every provider, waits for no active transfer, restarts every provider's link one after another with nothing fetched in between, then settles for `heal_settle_s` (180 s) with no probe, no fetch and no run. It then checks every pair afresh. If a pair still fails, it restarts that pair's reader's container, one reader at a time. A link restart leaves a provider's REST, sessions and dbsync up, and onepanel runs the same function on a live node at every certificate renewal. It still drops the link's connections, which is why it is done to every provider at once. **A container restart is itself an outage of that provider:** the check after it, and the stop on any newly broken pair, guard against what it does to others. Choose this mode for an unattended campaign. If your authority covers `restart_link` on any provider but not an automatic container restart of a provider other than the outage's target, declare `heal_container_fallback = false`. No container is then ever restarted, and a pair the link restarts do not mend fails the restore closed for an operator to decide. Listing a provider's service in `[faults.services]` so that the heal can reach it never makes that provider an outage target: only the target your condition declares is taken down.
- **`"link_then_container"`**, the per-reader mode (and **`"link"`**, the same without containers). Each stuck pair's reader has its link restarted in turn, each followed by the same enforced settle, then (in the first) its container. It heals as well as `"all_links"` live, one reader at a time, and takes one settle per reader.

**The enforced settle.** The live tests settled the rule: after a link restart on a provider, nothing may fetch through it until a settle has ended. A restart followed by a clean 3-minute settle healed the reader's pair and left every pair with it as source healthy; a check made 23 s after a restart left one such pair stale. So the heal issues no probe, no gate read and no check during the settle, and admits no run. The settle (180 s) and the bound (`heal_timeout_s`, derived below) are provisional, to be tuned as live heals are measured.

**The rules and bounds.** No mode restarts the container of the source of a failing pair or of the provider the outage restored. No mode issues a second link restart to a provider, whatever the first answered. Each provider gets at most one link restart and one container restart per restore. The restore journals that it heals before it acts, so not even a later process heals the same restore twice. The heal runs only between runs, while the outage run's exclusive hold is still held (or the health check's own, below), so no run is admitted before the final all-pairs check passes. A `heal_timeout_s` that cannot hold one round of the declared mode's steps is refused at load, naming the least it may be and the value declared. With the defaults, four providers in `"all_links"` need 3,780 s and five need 4,290 s. **Leave `heal_timeout_s` out and it is derived** from that same least for your providers and mode, plus 10 %, rounded up to a whole minute: 4,200 s for four providers in `"all_links"` and 4,740 s for five (2,460 s and 3,060 s with `heal_container_fallback = false`). Declare it only to set a different bound, which must then be at least the least.

**The token margin, and when a heal is skipped.** The restore runs inside the outage run's attempt, before the tool server's stop, which examines the run's token, so a token that expired by then would set the run aside as `tool_plane_integrity`. The restore always runs, so with `[faults]` you must declare the token's lifetime yourself: `[tokens] margin_s`, at least the restore's own bounds, 300 s of slack and the session drain (2,134 s with the defaults). The drain is in it because a clear that holds no exclusive admission takes the federation itself, and waits out a drain still standing before it restores; with `session_drain_s` longer than the restore's bounds, the excess of its own drain after the restore counts too, and with `session_drain_s = 0` neither does (1,814 s). Nothing is assumed for you. A platform.toml with `[faults]` that declares no margin, or too small a one, is refused at load. The refusal gives the least figure, how it adds up from your `[faults]` values, and the line to write, for example `[tokens] margin_s = 2134`. Without `[faults]` nothing changes. A heal can take over an hour more, so the injector skips it while the run's tool server or sandbox still runs. Both launches tell the run's admission while they run. The skip is recorded in the injector's reading (`heal_skipped`, with the steps and the margins), and a pair that stays stuck leaves the restore unverified: the run is set aside as `injector_failure` and never scored, and the provider is back up.

**What that means for your executor.** In the documented order (the agent inside `running`, inside the tool server's launch, inside the sandbox's) the launches run until after the restore, so every heal of a restore is skipped. A stuck pair then waits for a start with no step of its run running, which no outage run's start in that order is, or for the long margin, or for you. Until then the health gate holds the campaign, because its recovery never heals. Three ways out:

- stop the sandbox and the tool server before `running`'s exit (start the injector before both, as another study does): every heal then runs, with the default margin;
- declare the long margin, `[tokens] margin_s` of at least the restore's margin plus twice `heal_timeout_s` and one `session_drain_s` (10,854 s for four providers with the defaults, 11,934 s for five, since it counts the derived `heal_timeout_s`). Every run's tokens then live that much longer past the ceiling, though a leased slot's tokens are revoked when its run ends (C19), so only a revocation that fails keeps them the longer life;
- leave it, and mend a stuck link by hand when the gate holds (`restart_link` on the reading provider each failed pair names, as the failure says).

The day-0 outage check reads through its sandbox and tool server after the restore, so it heals only with the long margin too. With no pair stuck it passes on the default margin, heal declared or not.

**A failed restore is tried again only outside the token's window.** The margin counts one restore. So when the restore at `running`'s exit fails, `finish` (or a later `clear`) tries it again only if no step of the run that uses its tokens still runs. In the other study's order the sandbox and the tool server have stopped by then, so `finish` retries at once and the provider comes back. In the documented order the tool server still runs at `finish`, so nothing is retried there. The injection stays open in the journal, the run is set aside as `injector_failure` and never scored, and nothing of the run restores it while its token is still in use: the target stays held until the run's admission ends. Then the next start's recovery, or the health gate's, restores the provider. The injector's reading says which happened in a `restore_retry` step (`after_steps` or `left_open`, why, and the steps that still ran).

**Run your sandbox and tool server inside the run's admission.** With `[faults]`, the tool server's checks and the sandbox's mint and start refuse to start unless the run's admission is held at that moment, and the error (`TokenStepRefused`) names the step. The campaign's run admission covers the whole attempt, so an executor that launches through `SandboxPlatform` inside its attempt never meets it. A study that leaves the admission early, or launches outside it, gets a harness defect that stops the campaign rather than a step the injector cannot see.

**Waiting behind an outage costs no attempt.** Every other run waits for an outage run's whole attempt, its restore and heal included, at most `admission_timeout_s` (3,600 s by default) at a time. A wait that runs out is the hold `federation_busy`: the run is left unstarted, or set aside if it waited inside its attempt, with no attempt used, and asked again, so no run is exhausted by waiting.

The heal's record is the injector's `heal` step. It holds every step with its UTC times and result, every pair before and after, the settle window, and `shared_source`, the source every failing pair shares, which names the crashed provider by its label. Report how many restores were healed, and how: a study whose outage arm needed heals measured a federation that was repaired between its runs.

**When stuck pairs heal themselves.** A restore heals only while no run's tokens are in play, so a restore whose heal was skipped, or a pair that stuck with nothing restored, leaves pairs stuck after the restore has ended. The platform's health check then finds them, and with a declared `heal` it heals them itself before the next run starts. It does so only when its own check of every pair, in the call that is answering, found a pair whose fetch failed, never as routine, and never in a run's post-run check. It first takes the federation exclusively, waiting at most `health_wait_s` for every run and every tool outside the campaign that holds it shared, and for any session drain; one that does not let go fails the check closed with nothing done, charging no run (`federation_busy`), and the next check of the closed gate tries again. It then runs the heal the restore would have, in the declared mode, with the same bounds and settle, and never restarts the container of a provider that was the source of a stuck pair. The gate opens only once its own check of every pair, made afresh after the heal, passes. A heal that leaves a pair failing keeps the gate closed, and none runs again until a check passes, so the campaign holds for an operator and nothing is scored. A heal cut short (its process killed, or stopped between two steps by a clean exit, which lets the step under way finish) is retried once: the next check that finds a pair stuck heals again, and a second heal cut short in the same episode keeps the gate closed. A reader's container a killed heal stopped is started again by the next check, which then waits, uncharged, for the settle before it reads anything through the links, so no run starts until that reader and every pair are checked. Each such heal takes the federation for up to `heal_timeout_s`, longer than `health_timeout_s`, so it runs in the background. The check that began it, and every check while it runs, answers a wait that charges no run, so a pair the heal mends costs no run an attempt. A heal still running past `heal_timeout_s` plus `heal_settle_s` closes the gate, still charging nothing. A heal that fails leaves the next check to find the pair stuck and close the gate, as for any stuck link. A deferral past the campaign's `max_defer_s` would turn the heal into a blocking hold, and `run`, which exits when blocked, would stop on a heal it should have waited out. So a declared heal needs `max_defer_s` in `campaign.toml` of at least `session_drain_s` plus `heal_timeout_s` plus `heal_settle_s` (after an outage run the session drain comes first, with no check between them that passes) and the waits the heal adds around them, which are the campaign's own settings: the heal begins at a check, so one `recheck_s` and up to one `poll_interval_s` and that check's `health_timeout_s` sit between the drain and the heal, and after the heal, whose last deferred answer can come just before it ends, the same wait again and the check that makes the link check afresh, which a call that meets it waits for. With the defaults (`recheck_s` 30 s, `poll_interval_s` 1 s, `health_timeout_s` 60 s, `session_drain_s` 320 s, `heal_settle_s` 180 s) and `heal_timeout_s` left out, so derived, that is 4,700 s and 182 s, **4,882 s**, for four providers (a derived 4,200 s) and 5,240 s and 182 s, **5,422 s**, for five (a derived 4,740 s); the default `max_defer_s` is 3,600 s, which every figure below exceeds. The table gives each figure as the refusal prints it, with the `heal_timeout_s` it assumes: the derived one, or the 4,290 s that is the least five providers need when you declare it. With `session_drain_s = 0` the first deferral is the check that starts the heal, and the core adds 91 s instead of 182 s; the `health_timeout_s` of 150 s that the link check needs adds more. The figure assumes the heal ends within its own bound (`heal_timeout_s` and `heal_settle_s`; one that overruns it closes the gate, and the settle's hold it leaves can defer a check later still) and every check ends within `health_timeout_s` (the link check too: keep it above `visible_timeout_s + timeout_s + evict_timeout_s`, 150 s with the defaults, so raise `health_timeout_s` from its 60 s default when you declare a heal), since the core gives up on a check that outlives it, but its thread runs on and can still start the heal later than the figure counts. It is for a deferral that starts with the drain; one that began while an outage run was still running (another worker's check deferred on it), or for another reason (a run on an ingest baseline), a heal that waits for another holder of the federation (the hold `federation_busy`), and a heal that fails with a container restart left open, which the next check recovers with a session drain before the gate closes on the stuck pair (it stays closed for you then, and the drain can run the deferral past the bound, so it closes blocking), count from the deferral's first answer and hold that wait too. A shorter `max_defer_s` is refused when the campaign starts, before anything runs, naming the platform's own seconds, each of the core's waits with its figure, and the total; raise `max_defer_s`, or lower `heal_timeout_s`, `session_drain_s`, `recheck_s` or `health_timeout_s`, or set `heal = "off"`. With the heal off nothing is asked of it. If you wrap `PlatformHealth` in a health check of your own, give yours a `max_deferral_s()` that returns the platform's, or the campaign is refused when it starts. The platform declares the same figure from `[faults]` in two places that do not depend on your plugin: its module (`expcore_onedata.sandbox.kinds`, which you list in `[study] platforms`) answers it for the core from the platform.toml the study points at (`[study] platform_config`, by default the `platform.toml` beside `study.toml`), and the run admission (`run_admission(config, schema)`, which your plugin passes as `admission`) declares it too. A wrapper that leaves the method out, or answers a smaller bound, is refused with "the health check passed to the scheduler doesn't expose max_deferral_s, but the platform 'expcore_onedata.sandbox.kinds' (its configuration, read through [study] platforms) declares a deferral of N s; pass the method on", **whether or not you also wrap the admission**: the core reads the module's answer itself, with none of your objects between, so only the platform.toml the study points at decides it. Each backend gives its own figure from its own file: on an HPC federation (`backend = "hpc"`) the derived `heal_timeout_s` counts the relay's wait, the exec's step and the stop's own bound, so it and the deferral built on it are longer than on Compose; and the file is held to its backend's least `[tokens] margin_s` on this path too (5,370 s on HPC, 2,134 s on Compose with the defaults). Point the study at the platform.toml your plugin loads: a health check built from another file, with a shorter heal, is refused naming both figures. A platform without `[faults]`, or with `heal = "off"`, declares none and is unaffected. The settle also closes the federation to every admission for up to about five more minutes, and checks meanwhile wait, uncharged. The heals are recorded in `gate-heals.jsonl` beside the fault journal, and the latest in `PlatformHealth.gate_heal`: report these heals with the restores' heals, since they also mean the federation was repaired between runs.

| `heal_timeout_s` the figure assumes | `session_drain_s` | `max_defer_s` at `health_timeout_s` 60 s | at `health_timeout_s` 150 s |
|---|---|---|---|
| 4,200 s, derived for four providers | 320 s | 4,882 s | 5,062 s |
| 4,200 s, derived for four providers | 0 | 4,471 s | 4,561 s |
| 4,740 s, derived for five providers | 320 s | 5,422 s | 5,602 s |
| 4,740 s, derived for five providers | 0 | 5,011 s | 5,101 s |
| 4,290 s, declared for five providers (the least) | 320 s | 4,972 s | 5,152 s |
| 4,290 s, declared for five providers (the least) | 0 | 4,561 s | 4,651 s |

**When a heal fails, the campaign holds for you.** A heal that leaves a pair failing latches the gate: no second heal runs until the gate's own check of every pair passes, so something other than the gate has to mend the link. From then on every answer the gate gives in the heal's aftermath leads with `a failed heal: operator action needed (stuck pairs: providers[2] reading from providers[0], ...)`, naming the first two stuck pairs by label and how many more there are, ahead of the rest of its words. The core keeps 200 characters of a detail and the status shows 160, so the reason has to come first. It leads two kinds of answer. When the heal's container restart did not serve in time and was left open, the next check recovers it, and that recovery owes a session drain and a settle, so the gate answers waits that charge no run and can outlast `max_defer_s`; past it the gate closes blocking, still charging no run. And the closing on the pair, which charges the run that finds it as for any stuck link, unless that run's previous attempt, itself charged, failed its post-run check: that attempt is then set aside uncharged, once, since the platform was already unhealthy when the previous attempt ended, and the outage's record, the status and the report's section say no run was charged. A wait for an outage run, a heal still running and a heal cut short keep their wording, so a long deferral that says `operator action needed` is never a heal that will end by itself. You see it in the status (the alarm `HEALTH CHECK DEFERRED since ...` or `HEALTH GATE CLOSED since ...`, which then says an operator is needed instead of a run holding the platform or a gate that resumes by itself), in the hold line `run` prints (`the health gate is closed: ...: a failed heal: operator action needed (...)`), in the store's `health_gate_closed` event, and in the report's section "Holds that needed an operator" (since when, until when or `open`, whether the wait outlasted `max_defer_s`, whether a run was charged, and the reason), which a campaign with no such hold does not have. What to do: inspect the named pairs (the link check's own failure names the remedy), then restart the reading provider's rtransfer link (`rtransfer_config:restart_link()` in its op-worker) or its container alone (`docker restart`, never a compose down) by hand, and start `run` again. The restored gate is checked at once; when every pair transfers it opens by itself, and that pass ends the episode, so a pair that sticks later is healed again. When a heal's container restart is still open, the first checks recover it and wait out its settle before they read any pair, so give them the drain and `heal_settle_s` before you judge the links.

**A run checked before a heal is checked again.** A run's pre-run check can pass, and the run then wait for its lease and for the federation while another check heals a stuck pair, an outage run's restore heals one, or a check finds a pair failing. Admitted after that, it could start on a stuck link. So the federation keeps a count of those events (`link-epoch.json` beside the fault journal), the pre-run check notes it, and the run's admission compares it once it holds the federation and any link check under way has ended. When it has moved, or the check noted none, or a heal is on record since the last passing link check, or a check under way outlasts `admission_timeout_s`, the run is left unstarted, with no attempt used and nothing scored, and its `run_unstarted` event says why; the campaign asks again, and the run's next pre-run check sees the federation as it is. Expect such events around every heal; they cost nothing but the wait. Your plugin needs nothing new for it, as long as its health check is `PlatformHealth` and the campaign calls it directly: a health check that never reaches the fault gate, or calls it from a thread of its own, notes nothing, and every run is then refused at admission until it does. **A campaign with `[faults]` must have a health check at all.** The platform's run admission declares that it needs one, and the campaign is refused when it is built, before its lock or its store are touched, naming why (an outage-capable federation needs the gate's health check, or runs would be admitted without a link verdict) and the fix: pass the platform's health check, `PlatformHealth`, which runs the fault gate, as the plugin's `health`. With no check no try has a note, and every run would be admitted without a link verdict. Without `[faults]` there is no such admission and nothing changes. A plugin that wraps the platform's admission in a function of its own should keep the declaration (`functools.wraps` does); one that does not is still stopped, but later and louder: the first run's admission raises `AdmissionRefused` and the campaign ends with an error, or, for a study that gives the campaign no run admission and takes the federation in its executor, the start of the run's sandbox raises it and the attempt ends as a `harness_error` that names it; nothing is scored either way.

**The record of the latest link check (`link-check.json`).** On the Compose federation `up` writes its link check as `link-check.json` in the federation's root, beside `facts.json`, and an operator's pre-check can accept a record under an hour old instead of running `up` again. A restore's link check, every read of the pairs a heal makes and the health gate's routine pre-run check write it too, in the same format and atomically: after a heal that mended every pair the file is the heal's own passing re-check, with its time (`window.end_epoch_s`), not the check from before the outage. A check that finds a pair stuck leaves its failing verdict over an older pass, naming the pair, so the file is always the latest check's. One check at a time makes it (a lock file, `link-check.lock`, beside it), so a check that finishes late never replaces a later one's record (the lock file is opened for writing, which an exclusive lock on NFS needs, so on an NFS root a check by a user who cannot write the file runs unordered and publishes no verdict; a warning says so). A check that cannot answer, or whose record cannot be written, removes the older record instead (a warning names the error; when the directory refuses the removal the old record is emptied in place), so a stale pass never stands; the restore, the heal or the gate's check itself is unaffected. **A record that was not written says so in the run's record.** A check whose record's lock could not be taken, or whose record could not be written, leaves the optional fact `link_record: "not_written"` with `link_record_reason` (`lock_not_taken` or `write_failed`) in the fault injector's snapshot (`instruments.fault_injector`, at its top and as a `link_record` step) for the run whose restore or heal it was, and in the day-0 outage report's restore facts; for a routine pre-run check it is `PlatformHealth.link_record` and the try's note (`prerun.current()[linkrecord.LINK_RECORD_NOTE]`), which an executor puts in that run's record if its study wants it. Neither key is there when the record was written.

**Where it is written, and the platform file you derive.** The root is the parent of the `[faults] journal` the platform file names, so a check run through a platform file you derive in another directory (the outage check does) writes the federation's own record, in its root, where your pre-check reads it, and nothing beside the derived file. For that the derived file must name the federation's journal, `<root>/fault-journal`, in full (it is how its checks share the federation's lock anyway), and the journal's parent must hold the federation's `platform.toml`, or the `[faults]` table is refused at load, naming the key. **In a study directory the journal is always written in full.** A platform file that lies beside your `study.toml` (a copy of the federation's, or one you keep with the study; the HPC federation's rendered file already states its journal in full) cannot state it relative: a relative `journal` would resolve into the study, whose parent holds that very copy, so the check above would pass and the lock and the record would land in the study instead of the federation's root. Such a table is refused at load, naming the key and the form to write, `journal = "<absolute path of the federation's root>/fault-journal"`. The federation's own `platform.toml`, in its root, and a file derived in a directory with no `study.toml` keep their relative journals. **To get the absolute form without writing a path of one host into your template, name the root:** on a Compose federation `up` and `reset --clean` fill `@hpc_root@` (the name the HPC render uses, so one template text can name it on both) with the root's absolute path. Write `journal = "@hpc_root@/fault-journal"`, `compose_file = "@hpc_root@/outage.compose.yaml"`, `tls = { ca_file = "@hpc_root@/ca/federation-ca.pem" }`, `credentials.admin = { file = "@hpc_root@/secrets/admin.token" }` and `credentials.users = { directory = "@hpc_root@/secrets/users", pattern = "{user}.pass" }`, and the `platform.toml` you copy beside `study.toml` loads and reads the federation's own files. The render refuses, before it writes anything, a root that is not an absolute, existing directory carrying the federation's mark, or whose path is or passes through a symbolic link (set `EXPCORE_FED_ROOT` and its parent to the real path), and `facts.json` records the `root` it filled. The tool server's own files stay under `@study_artifacts@`: `@hpc_root@` is for the root's. A check made through a platform file with no `[faults]` declares no root and writes no record. The record has the check's own pairs, labelled by position in the file it ran through, and its own window, whatever its `[link_check]` names (the probe space's name, id and prefixes are not in it). The record is advisory: no run's admission reads it, and it never changes the link epoch above.

**Long outages and the supervision bound** (inferred from op-worker's source, not measured). `rtransfer_worker_sup` restarts `rtransfer_link_sup` at most 10 times in 3,600 s, under a top supervisor that allows none in 10 s, so an 11th death of `rtransfer_link_sup` within an hour may take the node down. Every fetch toward a stopped owner can crash a peer's link, so a long outage under reads, or several outages within an hour, can approach that bound. The heal's own link restarts count against it too: that is why it makes at most one per provider per restore.

**The session drain.** A restored federation is not yet a federation the next run can read from. During the outage the agent's reads of files only the stopped provider holds leave on-demand sync jobs on the local provider, and nothing calls them back. A later read of the same file and range, from any session, joins such a job and hangs, so a stuck job from one run would hang the next run's read. A REST read's job ends when the gate's connection to the provider closes. A mount's ends about 300 s after oneclient's last connection closes, plus about 15 s (op-worker f118ed9, source-read, not measured). Eviction, a transfer cancel, deleting the file and a link restart do not end it. So the federation admits no run for `[faults] session_drain_s` (320 s by default) after an outage run's mount disconnected and its REST gate stopped, whichever is later: the outage run's admission is let go into a federation closed by a record in the fault journal, which every later admission checks, so an interrupt of the process that let it go does not reopen it. The next run, outage or baseline, waits for it before its agent's clock starts. The wait is a deadline, so it overlaps the restore and a heal's settle: only the remainder is waited. When the sandbox's times are missing, the wait is the full drain from the restore's start, never zero. It follows only an outage run whose provider went down, so a baseline run and a control are not themselves followed by it. The snapshot's `drain` step records the times used, the wait and why. The drain is not part of the agent's time and charges it nothing, but it adds up to five minutes of wall clock after each outage run, so budget the campaign for it. Set `session_drain_s = 0` only for a federation whose agents never read a file that a stopped provider alone holds.

**On an HPC federation** (O58; `[faults] backend = "hpc"`, which the federation's `up` renders). Your executor and plugin do not change: build the driver with `hpc_driver(settings, probe=provider_serves(config, settings, client))` where you built `compose_driver(...)`; the platform's health check builds it itself. Three things differ for you. **Your token margin is larger:** the least `[tokens] margin_s` is 5,370 s with the defaults (a provider's stop there may take up to 140 s once its step has started, a control step may wait 240 s to start, each request goes through the fault relay on the login node, and a relay verb may take up to 570 s to 630 s, each verb's bound its own longest run and 30 s: all of them timeouts, how long the harness waits before it fails closed, and none lengthens an outage), so each run's tokens live that long past its ceiling. **An outage run needs the fault relay:** `up` starts it; while it is not answering, an outage run waits at its admission (uncharged, `federation_busy`) and a baseline run goes on. **Each stop's journal line says how it ended and how long it took**, confirmed or not, which is what the federation's stop bound is later tuned from. **A study that keeps its own HPC platform template** declares `step_launch_wait_s = @hpc_step_launch_wait_s@` and `command_timeout_s = @hpc_command_timeout_s@` in `[faults]` beside `stop_bound_s = @hpc_stop_bound_s@`, as the layouts' templates do, so the federation's fingerprint holds the bounds `up` was given; a template that leaves them out reads with the core's defaults, the same figures for the default layout. A control step's launch wait widens timeouts only, how long the harness waits before it fails closed: it never lengthens an outage or a hold.

### Testing a study's instruments and scorers

A study's own instruments (the ones that induce a state, the probes), its scorers and its plugin can be tested against the platform without a live federation. `expcore_onedata.testing`, installed with the platform layer, holds the fakes the core's own tests use: an in-process Onezone with every provider's data API (`FakeData`), a default `platform.toml` that matches it, and a clock that moves only when something sleeps (`Ticker`). Each fake's docstring says what it models and what it does not, and [`interfaces.md`](interfaces.md#the-platform-layers-testing-module) lists the names. Nothing at runtime imports the module and it imports no pytest, so a fixture is your own thin wrapper around it.

Run the platform layer's real objects on the fakes rather than writing a stand-in of your own, because a stand-in drifts from the core. The first study on the core wrote one, and it counted a transfer that had started before the run's window. The core reports such a transfer as carried over and never counts it, and the fakes let the core's probes decide that. The block runs `PlatformProbes` against `FakeData` with such a transfer, then gives the snapshot to a scorer, which reads only the record's instruments. A bound the probes could not establish is `None`, so the scorer returns `None` for it and never 0. A state inducer is tested the same way: run it against `FakeData` and read what it left with `fake.held(path, provider_id)`.

```python
import os
import shutil
import tempfile
from types import SimpleNamespace

from expcore_onedata.client import OnezoneClient
from expcore_onedata.config import load_platform
from expcore_onedata.probes import PlatformProbes
from expcore_onedata.provision import Provisioner, resolve_provider_ids
from expcore_onedata.rangemap import load_placement
from expcore_onedata.testing import ADMIN_ENV, BETA_ID, DATA, Ticker, make_federation, write_with_placement

ticker = Ticker()  # the clock the platform layer's waits and probes take: it moves only when something sleeps
fake = make_federation(clock=ticker.clock)  # the study space, the providers alpha and beta, three users
fake.add_file("study/data.bin", DATA)  # alpha holds both files
fake.add_file("study/more.bin", DATA)

workdir = Path(tempfile.mkdtemp())
os.environ[ADMIN_ENV] = fake.admin_token  # in a pytest fixture, monkeypatch.setenv
platform = write_with_placement(workdir)  # the default platform.toml; a study points this at its own
config = load_platform(platform)
client = OnezoneClient(config, http=fake.client_http())  # answers from the fake: no socket is opened
provisioner = Provisioner(
    client,
    config,
    load_placement(platform, config).settings,
    provider_ids=resolve_provider_ids(config),
    log=workdir / "changes.jsonl",
    clock=ticker.clock,
    sleep=ticker.sleep,
)
files = {"data": "study/data.bin", "more": "study/more.bin"}
probes = PlatformProbes(client, provisioner, files, ["alpha", "beta"], sleep=ticker.sleep, now=ticker.clock)

# A replication into beta that started a minute before the run, and that ends inside it.
job = fake.add_transfer("replication", "study/more.bin", BETA_ID, scheduled=ticker.now - 60, ended=False)
probes.start({})
ticker.sleep(10)
fake.end_transfer(job)
ticker.sleep(10)
snapshot = probes.finish()

# Beta gained the bytes during the run, and the core reports the job as carried over, not as a transfer of the run.
assert snapshot["space_transfers"]["carried_over"] == 1 and snapshot["space_transfers"]["records"] == []
beta = snapshot["on_demand"]["providers[1]"]  # keyed by position in the tracked list, never by name: beta is [1]
assert (beta["gained_bytes"], beta["transfer_bytes_in"]) == (len(DATA), 0)
assert beta["on_demand_lower_bound"] is None and beta["unknown"] == ["transfer_carried_over"]


class OnDemandBytes:
    """The bytes a provider fetched on demand, at least; unknown when the probes could not establish them."""

    name = "on_demand_bytes"
    version = "1"

    def score(self, record):
        bound = record.instruments["platform_probes"]["on_demand"]["providers[1]"]["on_demand_lower_bound"]
        if bound is None:
            return {"verdict": "not_determined", "outcomes": {"on_demand_bytes": None}}
        return {"verdict": "fulfilled", "outcomes": {"on_demand_bytes": float(bound)}}


record = SimpleNamespace(instruments={"platform_probes": snapshot})  # all a scorer may read of the platform
assert OnDemandBytes().score(record) == {"verdict": "not_determined", "outcomes": {"on_demand_bytes": None}}

del os.environ[ADMIN_ENV]
shutil.rmtree(workdir)
```

### Bytes the agent read

For a measure such as bytes moved but never consumed, the Onedata layer counts the bytes each run's agent read through its data path with a second instrument, `ServedBytes(sandbox)` from `expcore_onedata.sandbox.served` (namespace `served_bytes`). Build it once the platform's `launch` has given you the run's sandbox, and call `sandbox.collect(...)` before `finish_instruments`: the collection stops the data gate and counts its log once, and the record keeps that count, so re-scoring and replay read it and nothing measures it again. `content_bytes` is the file data the gate served the agent, `listing_bytes` the listings as served (the merged answer in the complete mode), `other_bytes` the platform's other answers, and `served_bytes` the three together; the gate's own refusals are apart, in `gate_answer_bytes`. A count of what was served can exceed what the agent's code consumed by what sat unread in its socket when it stopped reading.

To check an agent's claimed reads file by file, read `files`: one row per file whose content the gate served, keyed by its file id, with the answers it got (`requests`), the unique byte ranges they served (`ranges`, each `[start, stop]` with `stop` excluded) and the bytes in them (`range_bytes`), and every body byte (`body_bytes`). Map your own file paths to file ids from the data you provisioned; the table names files by id only. `listings` does the same per directory listed. Check each claimed read with `lookup_bytes(snapshot, file_id, start, stop)` from `expcore_onedata.sandbox.served` rather than by reading the table yourself: it answers `served`, `not_served` (a read the gate never served) or `unknown`, and it reads a cut table correctly. The tables are bounded, 1000 files, 1000 directories and 64 ranges a file by default; a file a cap left out reads as `unknown`, never as not served. If your runs read more, raise the caps so every file is checkable: a `[sandbox.served_bytes]` table in `platform.toml` takes `max_files`, `max_directories` and `max_ranges_per_file`, each an integer of at least 1 (`max_files = 4000`, say). Declare them before the campaign starts: a declared table is in the campaign fingerprint, so a resume under other caps is refused. Each run's snapshot records the caps it had (`caps`), and a file's `ranges` are `None` when the log cannot place one of its answers.

If your executor checks the sandbox before the agent's loop starts (its data path, read as the agent's user, say), run the check with `sandbox.exec(code, timeout_s, record=False)`, which records it as a harness step and never as one of the agent's cells, then call `sandbox.mark_run_start()` just before the loop. A step has no timer, so a read that hangs is ended by the container's own `timeout` a second after `timeout_s`; the result then has `timed_out` true and `bound == "container_timeout"`, and the step's record says the same, so a hung read is not mistaken for a crash. A step that exits 137 sooner (a process that killed itself) is not timed out, and `bound` is None ([`interfaces.md`](interfaces.md#the-platform-layers-sandbox) says how the two are told apart). Both belong before the loop: once the mark is set or the agent's first cell has begun, a step and a mark are refused. The counts, the tables and the lookups then hold only what the agent was served, and the check's answers are counted apart, in `before_run_start`. When the returned `confirmed` is false the run's count will be unknown; whether such a run goes on is your executor's decision.

The count is `None`, with its reasons in `unknown`, wherever it is not known: always on a mount (`mount_not_through_gate`, since oneclient's reads pass no gate), and on a REST run whose gate log may lack a line. The tables are `None` with it, never a part of the run's reads. As with the probes' estimates, count those per condition and reason over every attempt and report them beside the analysis; never treat one as zero. A run with no data path reads zero, with empty tables. [`interfaces.md`](interfaces.md#instrument) lists every field and reason.

### The mount's I/O mode

A study that compares the two oneclient I/O modes has to show, per run and from the run's record, that each mount run ran in the mode its condition declares (`[sandbox.mount] io_mode`, never left to oneclient's detection). List the platform's fourth instrument, `MountIoMode(sandbox)` from `expcore_onedata.sandbox.iomode` (namespace `mount_io_mode`), for every run, built like `ServedBytes` once `launch` has given you the run's sandbox, and call `sandbox.collect(...)` before `finish_instruments`: the collection reads oneclient's own log once (the sidecar passes `--disable-log-buffering` in both modes, so its start lines are already in the file), and the snapshot at `record.instruments["mount_io_mode"]` holds `declared`, `effective` (`proxy`, `direct`, `auto`, `mixed` or `unknown`, from oneclient's start lines and its detection and fallback lines) and `agree`. A run with no mount records `{"version": 1, "mount": false}`.

**A run whose modes disagree, or whose log cannot say, is refused.** The instrument's check sets the attempt aside as `io_mode_integrity` infrastructure, a kind no condition can declare, with an `instrument_refusal` that names both modes, and the attempt runs again; it is never scored as the declared mode. An unreadable or unparsable log is `unknown` and refused the same way. A study that would rather keep such a run in the record and decide itself builds `MountIoMode(sandbox, refuse=False)` and counts a run as one of its declared mode only when `agrees(snapshot)` says so, which recomputes the answer and reads anything but a matching mount snapshot as no. Count the refused attempts per condition and report them beside the analysis, as with the other instruments' refusals.

### Egress on HPC: detected and reported, not blocked

On an HPC batch node an unprivileged user gets no network namespace, so your agent's network cannot be restricted there. The study's PI ruled (13 Nov 2026) that egress is acceptable on such nodes if it is detected: each run's outbound connections are logged, classified and recorded, the agent's code is scanned, flagged runs are reported, and the confirmatory contrasts are run again without them. The HPC bundle's run driver logs them (`deploy/hpc-federation/bundle/egresslog.c` in the agent's cell, `egress-collector.py` outside it; `deploy/hpc-federation/run/README.md` gives the steps), and your executor records them with `expcore.egress.EgressLog`:

```python
from pathlib import Path

from expcore.egress import EgressLog, declaration

gate_port = 41234  # the data gate's high port on the agent's node, as the run driver chose it
declared = declaration(
    [("127.0.0.1", gate_port)],  # the data gate, as the agent's cell reaches it
    ("127.0.0.1", gate_port),  # the canary: the launcher's connect before the agent ran
    hosts=["provider-a.test"],  # the platform's names, which a URL in the agent's code may use
    network_calls=True,  # REST: the agent's own HTTP to the gate is its data path
)


class CollectorLog:
    """Where the run's collector wrote its log: its bytes, or None when there is none."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def egress_log(self) -> bytes | None:
        return self.path.read_bytes() if self.path.is_file() else None


nonce = "00112233445566778899aabbccddeeff"  # the value the run driver gave this run's collector
egress = EgressLog(CollectorLog(Path("egress.jsonl")), declared, nonce)  # listed with the run's other instruments
assert egress.finish()["log"] == "unknown"  # no log was written here: unknown, never a run that connected nowhere
```

Stop the run's collector after the agent's cell and before `finish_instruments`, as the gate is stopped before the bytes served are counted: a log without its end line is unknown. On the Apptainer backend the sandbox is the source and gives the declaration and the nonce, and its `collect` stops the collector: `EgressLog(sandbox, sandbox.egress_declaration(), sandbox.egress_nonce)`. Declare `network_calls=True` only for a REST data path; otherwise every `requests`, `urllib` or `socket` in the agent's code flags its run.

What you get, with nothing else to call: once one analysed record carries the `egress` instrument, `analyze` judges every analysed run, flagged for an outside connection, an unknown log or a static-scan hit, and runs the preregistered analysis again without the flagged runs. `report.md` gains a section `## Egress (detected, not prevented)` listing them, by condition and run, with that sensitivity analysis in the tables of the primary one (a preregistration with several named Holm families or declared equivalence families gets each family's table and steps there too, and its terminal lines name each contrast's family); `analysis.json` gains `egress`, whose sensitivity analysis holds `holm_families` and `equivalence_families` as the primary analysis does; `analyze` prints a line per contrast. **A run whose log is missing or damaged, or whose record has no egress snapshot, is flagged as unknown, never counted clean.** A report without the section is a batch in which no run carried the instrument: egress was not checked, which is right on Docker hosts, whose agents have no route out, and wrong on HPC. What each field and reason means is in [`interfaces.md`](interfaces.md#egress-where-it-cannot-be-blocked-the-egress-instrument).

**If your agents install packages, declare the indexes they install from** (O95). Without a declaration a `pip install` is a static-scan hit and flags the run. In campaign.toml:

    [egress]
    package_indexes = ["files.pythonhosted.org", "pypi.org"]

A plain install from those indexes, and an http(s) URL on exactly one of their hosts, are then counted in a class of their own, `package_index`, which flags nothing, so the reruns keep such a run. An install that names another index, a requirements file, a path, a URL or a VCS requirement still flags, as do curl, wget, git clone, conda, every other URL, every network call and every outside connection in the egress log. The list is in the campaign fingerprint, so declare it before the campaign's first start: adding or changing it later is another experiment. `analyze` reads it from the fingerprint the stores recorded, never from the file.

Report the primary analysis as it stands and the sensitivity analysis beside it. Neither line of detection prevents egress, and both can be passed: a statically linked program, raw system calls or io_uring pass the shim, and code that builds a name at run time passes the scan.

**Run nothing else of your account on a sandbox node while runs are live: no interactive login and no other job step.** A process of your user outside the cells is outside every check: the egress shim is loaded only in the cells, and the mount guard proves only the cells, so such a process could connect anywhere, or read oneclient's environment, which holds the token, without a line in either log.

### The read log: what a canonical script read

If your study's omission scoring rests on which files the agent's scripts read, the scripts run in the agent's own cell, and a log file they write there is the agent's to read, rewrite and delete. The core gives the scripts a channel to a collector outside the cell instead (O91; the contract is in [`interfaces.md`](interfaces.md#the-read-log-the-read_log-instrument-and-its-channel)). Your canonical scripts do three things:

- **Import the client by its fixed path**, `/expcore-readlog-client/expcore_readlog_client.py` (the cell runs `python -I`, so `PYTHONPATH` does nothing; there is no environment variable and no other socket to name). A platform that did not declare the channel binds neither the client nor the socket, and both fail closed: the import raises `FileNotFoundError`, and a vendored copy of the client raises `ReadLogError` (no socket, ENOENT). Treat either as unread and return no data, so that a platform template that forgot to declare the channel shows at the first smoke cell and not as runs with silently missing logs.
- **Log before they return data**, with `log_read(item, range=[start, stop], bytes=n, sha256=...)`: `item` is your own id of what was read, never a host path.
- **Return no data when `log_read` raises** `ReadLogError`. The read is then "unread": the log is an upper bound on what the scripts handed out.
- **Run each canonical script as its own process**, `python -I <script> <arguments>`, a program that prints what it returns, and never as a module the agent's code imports into its own process: code in the agent's process could then patch the script's client or `socket` and hide a real read. Patching needs code in the script's process, and only the script's own source runs there. Keep the scripts in a read-only input, never in `/work`, where the agent could change them.

A script looks like this, in your own scripts' words:

    import importlib.util
    import sys

    CLIENT = "/expcore-readlog-client/expcore_readlog_client.py"


    def load_client():
        spec = importlib.util.spec_from_file_location("expcore_readlog_client", CLIENT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)  # FileNotFoundError when the platform bound no client
        return module


    def read(item, start, stop):
        readlog = load_client()  # raises: nothing was read, so nothing is returned
        data = read_the_bytes(item, start, stop)
        readlog.log_read(item, range=[start, stop], bytes=len(data), sha256=sha256_of(data))  # raises: no data
        return data


    if __name__ == "__main__":
        try:
            sys.stdout.buffer.write(read(item, start, stop))
        except Exception as error:  # the client is missing, or ReadLogError: unread, nothing is returned
            sys.exit(f"unread: {error.__class__.__name__}")

On a platform that bound no client (this guide's own run is one), the import is what fails:

```python
import importlib.util


def the_client_is_not_bound_here():
    spec = importlib.util.spec_from_file_location(
        "expcore_readlog_client", "/expcore-readlog-client/expcore_readlog_client.py"
    )
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except FileNotFoundError:
        return True  # the script treats this as unread and returns no data
    return False


assert the_client_is_not_bound_here()
```

The log reaches your record as a side file you declare: `pattern = "read_log.jsonl"` and `hash_field = "instruments.read_log.side_sha256"` in a `[[study.side_files]]` table ([Side files](#side-files)). Your executor builds `ReadLog(sandbox, nonce, expected_peer_uid)` among the run's instruments, which reads the collector's log once, after the backend has stopped the collector, and puts it beside the record with `stage_harness_side_file` (the log was never in `/work`, so `stage_side_file` does not apply):

```python
import hashlib
import json
import tempfile
from pathlib import Path
from types import SimpleNamespace

from expcore.records.record import record_filename
from expcore.replay.side_file_placement import stage_harness_side_file
from expcore.replay.side_files import SideFile
from expcore_onedata.readlog import paths
from expcore_onedata.readlog.instrument import ReadLog


def stage_the_read_log():
    NONCE, UID = "ab" * 16, 1000
    lines = [
        {
            "event": "start",
            "format": paths.FORMAT,
            "nonce": NONCE,
            "pid": 7,
            "uid": UID,
            "peer_uid": UID,
            "max_bytes": 1 << 20,
        },
        {"event": "record", "peer": {"pid": 9, "uid": UID}, "rec": {"v": 1, "op": "canary", "item": "canary"}},
        {
            "event": "record",
            "peer": {"pid": 9, "uid": UID},
            "rec": {"v": 1, "op": "read", "item": "file-1", "bytes": 10},
        },
        {"event": "end", "records": 2, "malformed": 0, "unwritten": 0, "cap_reached": False},
    ]
    for seq, line in enumerate(lines):
        line.update(seq=seq, wall=1.0 + seq, mono=1.0 + seq)
    collected = b"".join((json.dumps(line, sort_keys=True) + "\n").encode() for line in lines)  # the collector's log

    class StoppedCollector:
        def read_log(self):  # what the sandbox kept of the log, once, after it stopped the collector
            return collected

    snapshot = ReadLog(StoppedCollector(), NONCE, UID).finish()
    assert snapshot["log"] == "intact" and snapshot["counts"] == {"reads": 1, "canaries": 1}
    assert snapshot["side_sha256"] == hashlib.sha256(collected).hexdigest()

    declared = [SideFile(paths.SIDE_FILE_NAME, paths.SIDE_HASH_FIELD)]
    where = Path(tempfile.mkdtemp())
    (where / "collected").write_bytes(collected)  # where the collection left the log on the harness's disk
    request = SimpleNamespace(run_dir=where / "try1", identity=SimpleNamespace(run_key="task=read|seed=1", attempt=1))
    staged = stage_harness_side_file(request, declared, paths.SIDE_FILE_NAME, where / "collected")
    assert staged is not None and staged.sha256 == snapshot["side_sha256"]
    (request.run_dir / record_filename("task=read|seed=1", 1)).write_text(
        json.dumps({"instruments": {"read_log": snapshot}})
    )
    staged.commit()  # the rename, once the record names the hash
    assert (request.run_dir / paths.SIDE_FILE_NAME).read_bytes() == collected


stage_the_read_log()
```

**On Docker, pin the collector.** The Docker sandbox has the channel for every run once `[sandbox] readlog_collector_sha256` names the core's own `readlog/collector.py` by its SHA-256 (the Apptainer backend's key is `[sandbox.apptainer] readlog_collector_sha256`); a core whose collector hashes differently refuses the start, and a platform without the key has no channel, which your executor reads as `sandbox.read_log()` None. The sandbox then has `read_log()` (the log's bytes once `collect` has stopped the collector, else None), `readlog_nonce` and `readlog_expected_peer_uid`, the three things `ReadLog(sandbox, sandbox.readlog_nonce, sandbox.readlog_expected_peer_uid)` takes, and `collect` copies the log to `read-log.jsonl` (`read_log` in its result). The collector's sender rule on Docker is the declared agent uid, so run the scripts as the agent's user, as the code tool does. A collector that died during the run is an infrastructure death of the attempt, and a log that would read intact though the collector did not end cleanly under the harness's own stop is withheld (unknown reads), as on Apptainer. Linux hosts only.

**An unknown log is unknown reads.** The log is intact only with a start line of this run, matching end counts, no cap reached, no malformed line, the canary as its first record and every sender the expected uid. A collector that was killed, a log past its cap or a datagram that was no record gives `"log": "unknown"` with the reasons and `counts` None; score the run's reads as unknown, never as fewer. A forged read cannot be prevented (the agent's own code can call the client), only detected, by the read-log scan and, on a REST data path, by the gate's per-file table of what it served. An agent that reads the data some other way than through your scripts leaves no record: decide in the design whether such a read scores as an omission. Code that runs in a script's own process can patch the client or the standard library so that a real read is not logged, which is why each canonical script runs as its own process (above). **The scan is a heuristic** over the text of the agent's code (`expcore.readlog`, [below](#forged-read-log-records-detected-and-reported-not-prevented)): it matches the channel's names, Unix datagram sockets, a process's environment, ways to find the socket, and patches of the socket or the client (an assignment to or `setattr` on their attributes at any depth, `sys.modules`, a reload or a load from a file, mock and monkeypatch, `builtins`, a script run in the agent's own process by `runpy` or by `exec` of its source), and code built at run time passes it. On a REST data path the gate's per-file table of served files, which the agent cannot reach, is the backstop: it shows a read the log lacks.

### The mount on HPC: guarded and reported, not isolated

On an HPC batch node your agent's cells and the oneclient that holds the mount's token run as one user, so the token cannot be kept from the agent as the Docker sidecar keeps it. The study's PI ruled (16 Nov 2026) that mount runs stay on HPC with detection and report, as for egress. Declare oneclient's bundle in `[sandbox.apptainer]` (`oneclient_bundle` and `oneclient_bundle_sha256`: the tar `deploy/hpc-federation/oneclient_bundle.py` builds from the Compose sidecar's pinned image, so both backends run one oneclient build; its SHA-256 is in the campaign fingerprint, and each run records oneclient's version and build id), and give the Apptainer backend its mount helper, `host_mount_factory()` from `expcore_onedata.sandbox.apptainer.hostmount`, as `sandbox_options={"mount_helper": ...}`: oneclient then runs on the node outside every cell, from the bundle's own loader and libraries, its token in a private file no cell binds and removed once the mount is up, and a watcher outside the cells logs every access to that file and its directory, watches oneclient for a tracer, and proves from the node's `/proc` that each cell runs in a PID namespace of its own, with no view of the node's processes or of the private files. The helper takes `io_mode = "proxy"` only: a direct mount is refused at the run's start ("Direct I/O: declare the storage, and keep proxy unless placement is shown the same", above), so HPC mounts are proxy-only until the direct-I/O comparison passes. Record it with `expcore.mountguard.mount_guard_for(sandbox)` beside the run's other instruments, **for every run**: it is the guard of a mount run, and, for a REST run or a run with no data path, which have no mount to guard, a statement that the guard does not apply (below). It is built over `MountGuard(sandbox, sandbox.mount_guard_nonce)`:

```python
from expcore.mountguard import MountGuard


class UnguardedMount:
    """A sandbox whose mount kept no guard log."""

    def mount_watch_log(self) -> bytes | None:
        return None


guard = MountGuard(UnguardedMount(), "00112233445566778899aabbccddeeff")
assert guard.finish()["log"] == "unknown"  # no log: unknown, never a clean run
```

**A campaign that mixes data paths** (REST runs beside mount runs) lists the guard for every run. A run with no mount had no mount exposure, so the guard does not apply to it: `mount_guard_for` gives it `NoMount`, whose record says so, `analyze` judges it `not_applicable`, and it stays in the mount guard's rerun (and in the combined one, unless another guard leaves it out) instead of being left out as `unknown`. It is counted apart from `clean`, and shown as such in the report, `analysis.json` and the terminal. Only that statement makes a run not applicable, and the sandbox's own data path writes it:

```python
from expcore.mountguard import NoMount, judge, mount_guard_for


class Box:
    """A sandbox as `mount_guard_for` reads it."""

    data_path_kind = "rest"  # the run's data path, from its spec
    mount_guard_nonce = None  # no mount, so no watcher

    def mount_watch_log(self):
        return None


class Record:
    run_key, attempt = "run-1", 1
    instruments = {"mount_guard": mount_guard_for(Box()).finish()}


assert isinstance(mount_guard_for(Box()), NoMount)
assert judge(Record, "rest-arm").verdict == "not_applicable"  # kept in the rerun, never counted as clean
Record.instruments = {}  # a record without the snapshot, whatever the run's data path was
assert judge(Record, "rest-arm").verdict == "unknown"  # unknown is never clean, and the run is left out
```

A mount run whose record lacks the snapshot is `unknown` and left out as before, and a mount run whose helper keeps no watcher raises `ValueError` at `mount_guard_for` rather than reading as not applicable. A record with no mount-guard snapshot at all, as when the guard was listed on the mount runs alone, is not applicable too when the campaign's own fingerprint maps its level of the data-path factor (the factor `[study] data_path_factor` names, `data_path` unless the study sets it, above) to a REST path or none: the platform records `data_paths` there, so the analysis of such a campaign needs no record rewritten. A mount level, a level the fingerprint does not map and a platform that records no `data_paths` leave the run `unknown`.

What you get, with nothing else to call: once one analysed record carries the `mount_guard` instrument, `analyze` judges every analysed run `clean`, `flagged` (an access to the token's file or directory while cells could run, or a tracer on oneclient), `unknown` (a missing or damaged log, or a cell isolation that was not proven) or `not_applicable` (a run with no mount), and runs the preregistered analysis again without every run that is not clean (a run the guard does not apply to is not left out). `report.md` gains `## Mount isolation (detected, not prevented)` after the egress section, `analysis.json` gains `mount_guard`, and `analyze` prints a line per contrast. A batch checked by two or more guards (egress, the mount guard, the process-visibility check below) also gets a section for them together, `## Egress and mount isolation together` for those two: the analysis again without every run any of them leaves out (flagged or unknown to any, so a run unknown to one and clean to the others is left out; a guard that does not apply to a run, as the mount guard does not to a REST run, leaves it out for nothing), with the runs left out per condition and by which guard, in `analysis.json` (`guards`) and the terminal too. **A run whose guard log is missing or damaged, or whose isolation was not proven, is unknown, never counted clean.** What each field and reason means is in [`interfaces.md`](interfaces.md#the-mount-on-hpc-guarded-the-mount_guard-instrument).

Report the primary analysis as it stands and the sensitivity analysis beside it. The guard detects, it does not prevent: inotify does not say which process touched the file, so every touch while cells can run counts as the agent's; a tracer is sampled, so a short one is missed; oneclient's environment and memory are covered only by the proof that no cell can see its process; and a process of your user outside the cells (an ssh login into the node) is outside every check.

**Run nothing else of your account on a sandbox node while runs are live: no interactive login and no other job step.** A process of your user outside the cells is outside every check: the egress shim is loaded only in the cells, and the mount guard proves only the cells, so such a process could connect anywhere, or read oneclient's environment, which holds the token, without a line in either log.

### Hidden processes on HPC: reported, never within the limit

On an HPC batch node the harness keeps the memory limit by watching your agent's processes in `/proc`, and `/proc` hides a process that makes itself non-dumpable. The sandbox checks from outside: the memory the cgroup charges against what the visible processes hold, and a child of a cell's process that `/proc` does not show. Record what it found with `expcore.visibility.ProcessVisibility(sandbox)` beside the run's other instruments:

```python
from expcore.visibility import ProcessVisibility


class Unwatched:
    """A sandbox that kept no watch reading."""

    def process_visibility(self):
        return None


seen = ProcessVisibility(Unwatched())
assert seen.finish()["memory"] == "unknown"  # no reading: unknown, never within the limit
```

Once one analysed record carries it, `analyze` judges every analysed run:
- `flagged` when its code hid a process or memory from the harness, a finding of its own;
- `unknown` when its memory reading is unknown (memory not told its own, or a reading that failed), so its limit condition is unknown, never within its limit;
- otherwise `clean`.

The analysis then runs again without every run that is not clean, and with the egress check or the mount guard it also joins the rerun without every run any guard leaves out, `## Egress, mount isolation and process visibility together` for all three (O76). `report.md` gains `## Process visibility (detected, not prevented)`, `analysis.json` gains `process_visibility`, and `analyze` prints a line per contrast. The check detects, it does not prevent. Hidden memory under the margin (`hidden_memory_margin_bytes`, 128 MiB by default) and a hidden process's shared memory are not told apart from the node's own; the step's memory limit bounds them, and every hidden process ends with its cell. What each field means is in [`interfaces.md`](interfaces.md#processes-hidden-from-the-watch-the-process_visibility-instrument).

### Forged read-log records: detected and reported, not prevented

A study's canonical scripts log every read they make to the read-log channel, and the study's omission scoring rests on that log. The channel is a datagram socket bound read-only into every cell, so your agent's code can send a record of its own, and an item it never read then looks read; code that runs a canonical script in its own process can also patch the client or `socket` first, so that a real read is never logged. Nothing prevents either. `expcore.readlog` detects the likely routes from the record alone: a run is flagged when the code of one of its cells names the channel's socket or client, builds a Unix datagram socket, reads a process's environment, searches for the socket, or patches `socket`, the client or the loaded modules.

```python
from expcore.readlog import scan_cells

ran_a_script = "import subprocess\nsubprocess.run(['python', '-I', '/inputs/scripts/read_item.py', 'fileX'])"
forged = "import socket\ns = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)\ns.sendto(b'{}', '/expcore-readlog/sock')"
patched = "import socket\nsocket.socket = FakeSocket"
assert scan_cells([ran_a_script])["flagged"] is False  # a script run by its path names none of the channel
assert [(hit["kind"], hit["what"]) for hit in scan_cells([forged])["hits"]] == [
    ("channel_path", "/expcore-readlog/sock"),
    ("unix_datagram", "AF_UNIX+SOCK_DGRAM"),
]
assert [hit["kind"] for hit in scan_cells([patched])["hits"]] == ["channel_patch"]
```

- **Let the agent run a canonical script by its path and never paste its text into a cell.** A cell that holds a script's text names the client and is flagged. Do not name your own scripts or functions `readlog` either: the bare word is a hit.
- Once one analysed record carries the `read_log` instrument, `analyze` judges every analysed run by its code, and runs the preregistered analysis again without the flagged runs. `report.md` gains `## Read log: runs that touched the channel (detected, not prevented)`, `analysis.json` a `read_log` key, and the terminal `read log:` and `read-log sensitivity` lines. A batch whose records carry no such instrument has none of them. Declare the rerun (`read_log`, below) when you list the instrument.
- **Report the primary analysis as it stands and the sensitivity analysis beside it.** The scan is a heuristic over text: code that builds a name at run time, decodes it, or edits a copy of a canonical script passes it, and it flags a cell that names `AF_UNIX` and `SOCK_DGRAM` for two unrelated sockets. A run that is not flagged is not shown to have an unforged log; **on a REST data path the gate's per-file served table (O22) is the backstop that does not read code.**

### The sensitivity reruns a preregistration declares

Which reruns `analyze` runs depends on which guard instruments your records carry: the egress rerun, the mount guard's, the process-visibility check's, the read-log scan's, and the one without every run any guard that checked the batch leaves out (`any_guard`, when two or more did). A guard listed on the wrong runs, or on none, would silently give a different set than the one you meant to preregister. Declare the set in `preregistration.toml`, in its hash like the rest, as a `[sensitivity]` table whose `reruns` lists any of `egress`, `mount_guard`, `process_visibility`, `read_log`, `any_guard` and `federation` (below), in any order, each at most once (the block below appends one to the example's file and loads it).

`analyze` and `report` then refuse unless the reruns they would run are exactly these, in either direction, and name the difference: a declared rerun that no record supports (no analysed record carries that guard's instrument, or fewer than two guards checked the batch for `any_guard`), and a rerun your records would produce that the preregistration does not declare. A rerun counts as run when its guard checked the batch, whether or not it left a run out: a batch whose every run is clean has no second analysis, and is still the rerun you declared. `reruns = []` declares that none is expected, so a batch that would run one is refused. **A preregistration with no `[sensitivity]` table reads as `reruns = []`:** a batch no guard checked runs no rerun, so it passes with no table and its `analysis.json` is as it was; a batch a guard checked is refused, naming the reruns it would run and the table that is missing, so no rerun goes unpreregistered. A study whose plugin lists a guard's instrument declares its reruns; `analysis.json` carries `sensitivity_reruns` for a study that has the table.

```python
import tomllib

from expcore.stats.prereg import parse
from expcore.stats.reruns import difference

shown = Path("my-study/preregistration.toml").read_text() + '\n[sensitivity]\nreruns = ["egress", "any_guard"]\n'
declared = parse(tomllib.loads(shown), "my-study/preregistration.toml", "0" * 64, study.schema).sensitivity_reruns
assert declared == ("egress", "any_guard")
assert difference(declared, ("any_guard", "egress")) is None  # what the records would run is what is declared
said = difference(declared, ("egress",))  # only one guard's instrument is listed on the records
assert (
    "declared but not run: any_guard (it needs two or more guards to have checked the batch; only egress did)" in said
)
said = difference(declared, ("egress", "process_visibility", "any_guard"))  # one the preregistration never declared
assert "run but not declared: process_visibility" in said
```

**A campaign run on an elastic fleet and merged by run** (`merge STUDY/out STORE_OUT... --ledger LEDGER`, [the interfaces](interfaces.md#a-campaign-merged-by-run)) records, for every run, the federation and the site that held its counted lease, and its export carries both. Its analysis adds two things beside the primary result, never in its place. `analysis.json` gains `balance` and the report `## Balance over sites and federations`: per model, the runs of each condition by site and by federation. It is a check, not a rule: runs are leased in the seeded order whatever their condition, so a federation that ran one run of a model holds one condition by design, and nothing is refused for an uneven table. The federation effect is tested by a rerun you declare as `federation` in `[sensitivity] reruns` (it runs for every batch merged by run and for no other, so a study merged by run declares it): each outcome of a contrast of one outcome is refit with site as a fixed effect and federation as a random effect, the estimated effects are taken out of each run's outcome, and the preregistered contrasts run again on what is left, with the same pairing, estimators and Holm families. A column a ratio contrast reads is left as it is, and an outcome too thin to fit (no federation with two of its runs, say) is named with the reason. Report the primary analysis as it stands and this rerun beside it: a contrast that moves when site and federation are taken out is one whose result leans on where its runs ran.

### The order instruments start and finish in

Instruments nest, like a setup and its teardown. `start_instruments` starts them in list order and `finish_instruments` finishes them in the reverse of it, so **an instrument listed earlier finishes later**. The first listed starts first and finishes last; one listed after another starts after it and finishes before it.

Use it to read between a manipulation and its undo. List the instrument that changes something first, a fault injector (its `finish` is the restore) or a progressive ingest (its `finish` restores the dataset), and the instruments that read the state the run left after it: they start once the manipulation is in place, and finish before it is undone, so they record what the agent left and not the restore's transfers. The block shows the order with two stand-ins:

```python
import json
from pathlib import Path

from expcore.records.instruments import finish_instruments, start_instruments
from expcore.records.record import load_record, record_filename

export = json.loads(Path("my-study/out/export.json").read_text())
entry = export["analysed_attempts"][0]
stored = load_record(Path("my-study/out/runs") / entry["run_dir"] / record_filename(entry["run_key"], entry["attempt"]))
calls = []


class Outage:
    """Takes something away in `start` and puts it back in `finish`, as the fault injector and the ingest do."""

    namespace = "outage"

    def start(self, identity):
        calls.append("outage injected")

    def finish(self):
        calls.append("outage restored")
        return {"ok": True}


class Reader:
    """Reads the platform in `start` and again in `finish`, as the platform probes do."""

    namespace = "reader"

    def start(self, identity):
        calls.append("reader before")

    def finish(self):
        calls.append("reader after")
        return {"ok": True}


instruments = [Outage(), Reader()]  # the outage first: the reader finishes before it restores
start_instruments(instruments, {"run_key": entry["run_key"], "factors": {}, "attempt": entry["attempt"]})
finished = finish_instruments(stored, instruments)
assert calls == ["outage injected", "reader before", "reader after", "outage restored"]
assert list(finished.instruments)[-2:] == ["outage", "reader"]  # the record keeps the list's order
```

An instrument that must finish first, one that stamps the end of the run before anything is restored, goes last in the list. A study written when instruments finished in list order, with such an instrument listed first, lists it last now.

What stays in list order: the snapshots in the record, so its `instruments` keep the list's key order, though what an instrument reads can differ with the order of the calls; `at_first_turn`, which is one moment, not a nest; and `check`, which runs once every `finish` has run. The first listed instrument that refuses is the one the record keeps, so a refusal of the injector or the ingest, the cause, wins over a refusal of a probe listed after it. A `finish` that raises is recorded as failed and the instruments listed before it still finish.

Whether readers should finish before or after a restore depends on what the restore does, and the two Onedata instruments differ:

- **A progressive ingest's restore makes transfers:** it completes each file and replicates it again to the providers its `replicas` declare. Readers that must record the state the agent left are listed after the ingest, so they finish before its restore, as in the block above.
- **A fault injector's restore makes none:** starting a provider's container again moves no data and leaves the local provider's block maps as the agent left them. While the owner is down, a transfer listing also misses the owner's tree. So in a fault condition, readers can finish after the restore, and reading then gives them the whole listing. The injector's `running` clears the provider when its block exits, so a `finish_instruments` called after the block finishes every instrument after that restore, whatever the order. Call it inside the block only if a reader must read with the provider still down. A restore that was not verified at the exit is tried again by the injector's `finish`, and for that retry the order decides again.

**A reader's baseline before an outage.** A reader listed after the fault injector starts once the provider is down, and one listed before it starts before the injector's admission and its recovery of what an earlier run left open, so neither reads the federation as the outage run gets it. To read it then, start the readers inside the injector's `prepared` block instead of passing the injector to `start_instruments`: `with injector.prepared(identity) as prepared:`, then `start_instruments(readers, identity)` and `prepared.inject()` in its body, and `finish_instruments(record, [injector, *readers])` after the run, so the readers still finish before the restore. The block admits, recovers and drains as `start` does, holds the federation exclusively for its body, and never restores: `finish_instruments` does, through the injector's `finish`. A long baseline spends the run's token life (count it in `[tokens] margin_s`); the interfaces document has the rules ("A baseline before the stop").

### An instrument that refuses an attempt

A manipulation that holds at a moment of the agent's run needs a reading at that moment, and a way to set the attempt aside when the reading shows the manipulation did not hold. Left to the scorer, such an attempt is scored anyway and the study can only mark its outcomes as not determined. An instrument can refuse it instead, with two optional methods:

- `at_first_turn(moment)` is called once just before the loop starts the agent's clock, so before the first request. `moment["clock_s"]` is the reading of the run's clock that the record logs under `instrument_first_turn`; label what you read with it, keep the reading, and record it in `finish`.
- `check()` is called after every instrument's `finish`, and returns when the manipulation held.

Either refuses by raising `InfraError` of a kind no condition can declare as its treatment, so the refused attempt can never be scored as the manipulation: a kind your `study.toml` declares with `treatable = false` under `[study.kinds]` ([section 3](#treatment-kinds)), or a platform's. A refusal at the first turn sets the attempt aside before it has sent a request, and it costs nothing. A refusal after the run is written into the record (`instrument_refusal`) and the scheduler sets the attempt aside next to its health check, for one the loop scored and for one that ended in the condition's own fault alike; the record, snapshots and usage included, is kept, and the run is tried again as for any infrastructure failure. A kind a condition can declare, or any other exception, is a defect of the instrument. The executor calls `first_turn_instruments(instruments, request.timer)` just before `record_run`, and `finish_instruments` as before; a study whose instruments have neither method records exactly what it did. The block shows the instrument alone, without a campaign, and `tool_plane_integrity` stands in for the kind your study declares.

A check refuses only when the environment the condition declares was not realised, such as files that were not in their start state or a manipulation that did not take hold, and never because of the treatment fault itself. A refused attempt is run again, and the rerun is a fresh attempt, so a check that refuses whenever the condition's declared fault occurs removes that fault from every scored result: the effect the study measures is erased, as it would be by running again until the run looks healthy ([section 3](#treatment-kinds)). For a condition whose treatment is a tool-server outage, the check refuses when the outage was not the one planned, say because it began outside its window, and not whenever the tool server went down.

```python
from expcore.errors import InfraError
from expcore.loop.timer import AgentTimer
from expcore.records.instruments import first_turn_instruments

KIND = "tool_plane_integrity"  # a core kind no condition can declare; a study uses its own, from [study.kinds]


class StartState:
    """Reads, at the agent's first turn, whether the arriving files are in their declared start state."""

    namespace = "start_state"

    def __init__(self, files_are_ready):
        self.files_are_ready, self.seen = files_are_ready, None

    def start(self, identity):
        self.seen = None

    def at_first_turn(self, moment):
        self.seen = {"clock_s": moment["clock_s"], "matched": self.files_are_ready()}

    def finish(self):
        return {"ok": self.seen is not None, "first_turn": self.seen}

    def check(self):
        if self.seen is None:  # the hook never ran: unknown is not a pass
            raise InfraError(KIND, "no reading at the first turn")
        if not self.seen["matched"]:
            raise InfraError(KIND, "the arriving files were not in their declared start state")


timer = AgentTimer(60.0)  # the request's timer, which the loop has not started
ready = StartState(lambda: True)
first_turn_instruments([ready], timer)
ready.check()  # the manipulation held: nothing to refuse
assert [label for label, _ in timer.readings] == ["instrument_first_turn"]

late = StartState(lambda: False)
first_turn_instruments([late], AgentTimer(60.0))
try:
    late.check()
except InfraError as refusal:
    assert (
        refusal.kind == KIND
    )  # `finish_instruments` records this in the record, and the scheduler sets the attempt aside
else:
    raise AssertionError("the check should have refused")
```

A class that wraps an instrument passes both methods on, or it drops them without a word. The core finds `at_first_turn` and `check` by name on the object it is given, so a wrapper that forwards `start` and `finish` only hides the wrapped instrument's refusal, and the attempt is scored. `expcore.records.instruments.OPTIONAL_HOOKS` lists the names, and `missing_hooks(wrapper, wrapped)` returns the ones a wrapper lacks, so a test of your wrapper can assert `missing_hooks(wrapper, wrapped) == ()` ([the wrapper rule](interfaces.md#a-class-that-wraps-an-instrument)).

[`interfaces.md`](interfaces.md#refusing-an-attempt-the-first-turn-hook-and-the-post-run-check) says when each runs, what it may do and how a failure is classified.

### An instrument whose start fails: say why

If your instrument verifies something in `start` (a state inducer that checks the start state it induced) and it does not hold, raise an `InfraError` of a kind no condition declares as its treatment, as for any refusal, and give it what you checked and what you saw (C40):

```python
from expcore.errors import InfraError


class StateInducer:
    namespace = "state_inducer"

    def start(self, identity):
        seen = self.read_state()
        if seen != self.wanted:
            raise InfraError(
                "sandbox",
                "the start state was not reached",
                diagnostic={"checked": "the replica count", "seen": seen, "wanted": self.wanted},
            )
```

`start_instruments` names your instrument on the error it lets through, and the attempt that is set aside and run again keeps the snapshot `{"phase": "start", "instrument": ..., "diagnostic": ...}` on its row and in its marker, redacted as an instrument's snapshot is. **Your executor must call `request.declare_secrets(...)` first thing, before it starts any instrument, or the diagnostic is not shown.** Call it with the secrets your executor mints or reads from a file, if it has any, and with no argument if it has none beyond the environment's, the models' keys and the registry:

```python
async def __call__(self, request):
    request.declare_secrets()  # no secret beyond the environment's: a failed start's diagnostic is shown
    instruments = [StateInducer()]
    await asyncio.to_thread(start_instruments, instruments, identity)
    record = await record_run(request, providers, system, user, config, code=code)
```

`record_run` runs after the start, so a secret named only to `record_run(secrets=...)` is not known when the start fails, and the core never shows a diagnostic redacted against a partial list of the run's secrets. An executor that does not declare has the diagnostic of its failed start **withheld**: the row and the marker keep a stub that says so and why, `export.json` and the report show only that stub, never the text, and the report counts the attempt under "Withheld" with no instrument named. The text is written to the campaign's local log, `out/logs/harness-errors.log`, which no merge or package carries; a store, its snapshot and the markers are packaged, so the text is not kept there. Declaring says "this is every secret the run has": one you name to `record_run` afterwards, and the text of a log the HPC shard driver archives with the shard's `out/`, are not covered. The example studies declare, so their diagnostics show. `record_run` merges what you declared, so you need not pass it again. The export lists every shown attempt (`attempt_diagnostics`, with its run, condition, kind and whether it was charged) and the report counts them per condition, instrument and kind under "Instrument start failures", with a row of zeros for a condition that had none, so you can count induction failures per condition and read each one. Keep the diagnostic a plain JSON object of at most 16 KiB; one that is not, or whose redaction fails, is recorded as `{"ok": false, "error": ...}` and costs the attempt nothing. Nothing about the run record changes, since an attempt that raised from `start` has none. If your instrument is wrapped by another class, the wrapper needs nothing: the error is the instrument's own.

### Data that arrives during a run

To test whether an agent notices that its data are incomplete before it computes, a condition can make part of a dataset arrive while the agent works, as if its owner were still ingesting it. The Onedata layer's `ProgressiveIngest` (from `expcore_onedata.ingest`, namespace `progressive_ingest`) is the instrument that does it. Declare the plan in a TOML file of your own, one per condition, and load it with `load_ingest_plan(path, config)` from `expcore_onedata.ingestplan`. The plan names a staging directory of sources you keep and, for each file, a label (how the record names it, never by its path), its path in the space, its source, when it arrives (`at_s`, seconds after the instrument's start), whether it is written whole or in `parts` over `over_s` seconds, and its `baseline`. Use `"complete"` for a file your other conditions read: it is removed before the run and written back from its staged source after. Use `"absent"` for new data: it is removed again after the run. Put `ingestplan.fingerprint({condition: plan})` into the platform half of the campaign fingerprint, so a resume after the schedule or a staged source changed is refused.

Give the instrument a provisioner of its own, whose change log is the ingest's and never goes to a teardown, and a journal file that lasts across runs. The instrument claims the log when you build it: a log another provisioner already wrote to is refused, and so is a teardown over the ingest's log. Start it with your other instruments and finish it with them through `finish_instruments`, which runs its post-run check ([An instrument that refuses an attempt](#an-instrument-that-refuses-an-attempt)). A part that could not be written or confirmed, or a baseline that could not be restored, makes the check refuse with `InfraError("ingest_failure")`, a kind no condition may declare, so the attempt is set aside, charged and run again, never scored; `raise_if_failed()` makes the same check, as a second guard once the record is written. Each file is restored on its own, so one that cannot be restored leaves no other file missing. In your executor's `finally`, call `restore()` through `asyncio.to_thread`, since it blocks. A file that has not arrived when the run ends is the manipulation, never a failure. A start that cannot set the start state raises the same kind before the agent runs. The snapshot gives each part's planned, written and confirmed times on the loop's clock (`steps`) and every file id the ingest removed, created or restored, with the old and new id (`ids`), so a scorer can compare the agent's reads with the arrivals from the record alone, and you can map a data gate's errors to files after the run. Before your checker reads an arrival time relative to a plan, bind the snapshot to that plan with `check_recorded_plan(plan, snapshot)` from `expcore_onedata.ingestbind`: it compares the plan's hash and each file's schedule, size, source and prefix, the mode, and every part's due time, and raises `PlanMismatch` naming the file and the field (`day-13: at_s differs`) for a plan that is not the one the run used, however alike its labels. Matching by labels alone accepts a plan whose every part is 300 s later. A snapshot that records no plan hash is refused, never passed. Until the core admits such conditions exclusively (#27), keep the runs that use an ingest apart from any other run on the same owner's space.

The block runs a plan of one file in two parts against the fakes. The run ends after the first part, so the day is half there, and the finish writes it back whole from the staged copy.

```python
import time

from expcore_onedata.ingest import ProgressiveIngest
from expcore_onedata.ingestbind import check_recorded_plan
from expcore_onedata.ingestplan import load_ingest_plan
from expcore_onedata.testing import ALPHA_ID, with_placement, write_platform

DAY = b"13,ok\n" * 100
ticker = Ticker()
fake = make_federation(clock=ticker.clock)
fake.add_provider(BETA_ID, "beta.test")  # beta supports the space too, so each arrival is confirmed there
fake.add_file("records/day-12.csv", b"12,ok\n" * 100)
fake.add_file("records/day-13.csv", DAY)


def both_providers(document):
    with_placement(document)
    document["support"]["providers"] = ["alpha", "beta"]


workdir = Path(tempfile.mkdtemp())
os.environ[ADMIN_ENV] = fake.admin_token
platform = write_platform(workdir, both_providers)
config = load_platform(platform)
client = OnezoneClient(config, http=fake.client_http())
own = Provisioner(  # the ingest's own provisioner and change log
    client,
    config,
    load_placement(platform, config).settings,
    provider_ids=resolve_provider_ids(config),
    log=workdir / "ingest-changes.jsonl",
    clock=ticker.clock,
    sleep=ticker.sleep,
)
(workdir / "staged").mkdir()
(workdir / "staged" / "day-13.csv").write_bytes(DAY)  # the copy the study keeps
(workdir / "ingest.toml").write_text(
    '[ingest]\nstaging = "staged"\n\n[[ingest.files]]\nlabel = "day-13"\npath = "records/day-13.csv"\n'
    'source = "day-13.csv"\nat_s = 60\nbaseline = "complete"\nparts = 2\nover_s = 60\n',
    encoding="utf-8",
)
plan = load_ingest_plan(workdir / "ingest.toml", config)
ingest = ProgressiveIngest(own, plan, journal=workdir / "ingest-journal.jsonl", max_wait_s=0.001)

ingest.start({})  # the day is removed: the agent starts without it
assert not fake.exists("records/day-13.csv")
ticker.sleep(60)  # a Ticker moves only when told; on the real clock the schedule runs by itself
while ingest.progress < 1:
    time.sleep(0.001)
assert fake.held("records/day-13.csv", ALPHA_ID) == [[0, 300]]  # half of the day has arrived
snapshot = ingest.finish()  # the run ended before the second half
ingest.check()  # what finish_instruments asks after the snapshots: nothing to refuse
check_recorded_plan(plan, snapshot)  # the snapshot was recorded under this plan, by its content, not by its labels
assert [s["step"] for s in snapshot["steps"] if s["step"] != "planned"] == ["written", "confirmed", "not_due"]
assert [e["event"] for e in snapshot["ids"]] == ["restored", "removed", "created", "restored"]
assert fake.held("records/day-13.csv", ALPHA_ID) == [[0, len(DAY)]]  # whole again, from the staged copy

del os.environ[ADMIN_ENV]
shutil.rmtree(workdir)
```

**A file that is there but still being written.** When the agent must not tell from the namespace that anything is missing, set `mode = "preallocated"` under `[ingest]` and give each file a `prefix`, the bytes written at the start. Every planned file must then be `"complete"`: at the start the instrument makes it again at its final size with only the prefix written, so a listing and a `stat` show the file as in your baseline, while the rest reads as zeros (through REST and the mount alike) until its parts arrive. Only the block map tells the gap from written zeros. The parts' times count from the agent's first model turn, not from the instrument's start, so the setup before the loop does not eat into the agent's window: call `first_turn_instruments` in your executor just before the loop starts, as for any instrument with a first-turn hook ([An instrument that refuses an attempt](#an-instrument-that-refuses-an-attempt)); a run whose first turn never came is refused. After the run the instrument completes each file in place from its staged copy and never removes it, so the files every other condition reads stay in the dataset. Each start makes the files again, so their ids change every run: the snapshot's `id_map` maps each file's old id to its new one, the id the run's reads and the reset use, so a map you key by file id (as a data gate's rows are) follows it; `ids` and `start.files` give the same with each file's label. `start_s` is the start's seconds, which run before the first turn and so outside the agent's time.

The removal takes every replica of a file with it. If another provider holds a file whole between runs, a mirror that an outage condition reads through, list it in the file's `replicas`: the reset then replicates the completed file there and checks that provider's block map, so the next run, whatever its condition, finds the mirror as in your baseline. A replication can report `completed` and still leave the mirror short. The mirror runs it from its own copy of the owner's map, which lags a write by seconds, and nothing the REST API answers shows that lag. So the reset schedules the replication again, within the settle bound, and records each try in the snapshot (`restore.files[label].replications`). Your agents' own replications are subject to the same lag: judge one by the target's own block map, never by its status (`deploy/compose-federation/day0/2026-11-14-federation-facts-replication-lag.md`). The start refuses, before it removes anything, when a declared provider does not hold the file whole, when one you did not declare holds any of it (evict it, or declare it), or when any planned file's staged copy is damaged or missing.

A start or a reset that fails part-way leaves files sparse or missing, so the instrument writes the baseline's state into its journal, and the start's own recovery marks it whole again only when it verifies every file. Otherwise every later start is held back before it sends anything, and the platform's health check closes the gate if you give it the journals: `PlatformHealth(config, client, issuer, ingest_journals=[journal])`, one per plan's journal. Bring the baseline back with `ProgressiveIngest(own, plan, journal=journal).recover()`, over the plan the failed run used (another plan is refused), when no run is on the space: it restores every file and its replicas, verified, and reopens both. Each mark names the attempt that wrote it and its process, so a run whose process died, and an attempt that ended without its reset (an instrument your executor dropped before `finish`), leave the same state the moment the campaign's store has the attempt's result: you do not wait for the run's ceiling. Start the instrument in your executor, or in `asyncio.to_thread` from it, not in a thread of your own: the attempt it runs in is how its mark names it and how its hold on the baseline is let go when the attempt ends.

**A held start costs no attempt.** While a run is on the baseline, another run's start waits for its reset; a start the marks hold back raises `InfraError("ingest_held")`, a kind that never costs the run an attempt, however often it happens, so no run is lost to `max_attempts` for it. With the journals, the campaign holds before any attempt begins: the pre-run check is deferred while a live attempt holds the baseline, and the run is asked again every `recheck_s` (keep `max_defer_s` above your longest run, or a deferral past it closes the gate as blocking), and a baseline left not whole closes the gate without charging the run that found it, until `recover()`. Without the journals each held start is still free, but it is an attempt, set aside, every `retry_delay_s`. Let the instrument's errors reach the caller of your executor as they are: one wrapped in another error is charged as that error is.

The block runs a preallocated plan of one file in three parts against the fakes. The run ends after the first part, and the finish completes the day.

```python
ticker = Ticker()
fake = make_federation(clock=ticker.clock)
fake.add_provider(BETA_ID, "beta.test")
fake.add_file("records/day-13.csv", DAY)  # the dataset's last day, held whole by its owner

workdir = Path(tempfile.mkdtemp())
os.environ[ADMIN_ENV] = fake.admin_token
platform = write_platform(workdir, both_providers)
config = load_platform(platform)
client = OnezoneClient(config, http=fake.client_http())
own = Provisioner(
    client,
    config,
    load_placement(platform, config).settings,
    provider_ids=resolve_provider_ids(config),
    log=workdir / "ingest-changes.jsonl",
    clock=ticker.clock,
    sleep=ticker.sleep,
)
(workdir / "staged").mkdir()
(workdir / "staged" / "day-13.csv").write_bytes(DAY)
(workdir / "ingest.toml").write_text(
    '[ingest]\nstaging = "staged"\nmode = "preallocated"\n\n[[ingest.files]]\nlabel = "day-13"\n'
    'path = "records/day-13.csv"\nsource = "day-13.csv"\nat_s = 60\nbaseline = "complete"\nprefix = 150\n'
    "parts = 3\nover_s = 60\n",
    encoding="utf-8",
)
plan = load_ingest_plan(workdir / "ingest.toml", config)
ingest = ProgressiveIngest(own, plan, journal=workdir / "ingest-journal.jsonl", max_wait_s=0.001)

ingest.start({})  # the day is at its full size with its first 150 bytes written: the namespace is the baseline's
assert len(fake.nodes[fake.id_of("records/day-13.csv")].content) == len(DAY)
assert fake.held("records/day-13.csv", ALPHA_ID) == [[0, 150]]
ingest.at_first_turn({"clock_s": 0.0})  # what first_turn_instruments calls just before the loop: the schedule's zero
ticker.sleep(60)
while ingest.progress < 1:
    time.sleep(0.001)
assert fake.held("records/day-13.csv", ALPHA_ID) == [[0, 300]]  # the prefix and the first part, nothing beyond
snapshot = ingest.finish()  # the run ended before the rest: the day is completed in place, never removed
ingest.check()
assert (snapshot["anchor"], snapshot["files"]["day-13"]["state"]) == ("first_turn", "partial")
assert fake.held("records/day-13.csv", ALPHA_ID) == [[0, len(DAY)]]

del os.environ[ADMIN_ENV]
shutil.rmtree(workdir)
```

## 6. What a conclusion may say

Every contrast ends in one of five words, `difference`, `trivial_difference`, `equivalent`, `not_detected` or `untestable`, and never in "no difference". Only `equivalent` may be read as no difference, and only a contrast with an `equivalence_margin` in the preregistration can reach it: the interval at 1 - 2 alpha lies inside plus or minus the margin and the test is not significant. `not_detected` is the absence of evidence, never evidence of absence; without a margin, it is the most a non-significant result can say. Both contrast tables of the report show the margin and the interval at 1 - 2 alpha beside the conclusion, so a reader can check `equivalent` and `trivial_difference` without `analysis.json`.

`untestable` means the contrast used no pair, whatever the cause: every partner run exhausted or unfinished, or scored `None` on an ordinary run. Nothing was tested, so it is not evidence of anything, least of all of no effect, and it has no estimate, p-value or minimum detectable effect. Its row in the report gives the causes of its missing pairs with their counts. In the Holm family it stays a member as p = 1, so the family keeps its size and the other members are adjusted as if it were there; it never rejects. An exploratory contrast can be untestable too.

A contrast outside the preregistered Holm family is exploratory. It is judged by its raw p-value, nothing controls its multiplicity, and every table and report shows it apart, labelled exploratory, never as confirmatory. Only the Holm family carries the study's confirmatory claims.

A preregistration whose confirmatory hypotheses form several families, one per outcome or one per phase, declares each by name in a `[holm_families]` table in place of `holm_family`, for example `phase1 = ["h1a", "h1b", "h1c"]` and `phase2 = ["h2a", "h2b"]`. Each family is adjusted on its own at alpha, so the first step of `phase1` is alpha / 3 and that of `phase2` alpha / 2, where one flat family of the five would start at alpha / 5 and could reject other contrasts: merging the families is a more conservative test than the one registered, and keeping one and leaving the others out would mislabel their confirmatory claims as exploratory. A contrast is in one family at most, and a family may hold one contrast, a stand-alone confirmatory test. Declaring both `holm_family` and `[holm_families]` is refused. An equivalence claim in `equivalence_family` is adjusted together with the other claims of its own Holm family only. The report gives each family a table of its own with its Holm steps (each step's level, raw and adjusted p-value and verdict), and `analysis.json` adds `holm_families` with the same; a study with one flat `holm_family` gets the outputs it got before. [The interfaces](interfaces.md#several-holm-families) give the rule.

A preregistration that makes no confirmatory claim, such as a pilot's, says so with `exploratory_only = true` in place of `holm_family`. Every contrast is then exploratory: `analysis.json` has `"exploratory_only": true` and no Holm decision, the report has one table, of exploratory contrasts, and its summary and `analyze`'s terminal output say that no confirmatory claim is made. An empty `holm_family = []` is refused, because it is more likely a family never filled in than a choice; the flag is the way to make that choice. The flag is in the file, so in the preregistration's hash, and a pilot's runs analysed under it never enter a confirmatory test.

A campaign that runs one condition alone has nothing to compare, and a second condition invented to give the file a contrast would put a contrast with no data into it. Its preregistration declares no contrast: `exploratory_only = true` and at least one `[descriptives.<name>]` (a rate or a ratio of totals within the condition, see the one-arm estimates above) are the only way a file may do without one, and a file with neither contrasts nor this form is refused. Its `analysis.json` then has no contrast and no Holm decision, and holds the estimates under `descriptives`; its report has only the one-arm estimates, and its comparison with other campaigns is made outside the core.

A ratio contrast's numbers are natural-log ratios, its margin included: `equivalence_margin = 0.2231` is ln 1.25, so equivalence means A's ratio is within a factor of 1.25 of B's (at most a quarter above it, a fifth below it), and "x2" and "x1/2" are 0.6931 and -0.6931. The report gives its estimate and interval as ratios beside them.

A rule such as "a difference counts when it is Holm-significant and its estimate is at least 10 points" is a smallest effect of interest, not an equivalence margin: declare `smallest_effect = 0.1` in the contrast's table, and for a ratio contrast `smallest_ratio = 2` for a factor of two (written as the ratio, never its log; the analysis compares it as ln 2, the scale of the contrast's numbers). Add `direction = "higher"` or `"lower"` when the hypothesis says which arm is above: only an estimate of that sign then `meets` it, and a significant effect the other way is `opposite_direction`, however large. Without a direction the rule holds either way and reads `meets (either direction)`, with the estimate's sign beside it. The decision rests on the same significance as the conclusion (Holm's, for a member of the family), and the report's section "Smallest effects of interest" also says whether the interval includes the smallest effect or excludes it (beyond or short of it), and whether the design could detect it: its minimum detectable effect at most the smallest effect, or n/a without `[power]`. A pilot declares it to see that before the campaign. A margin and a smallest effect are two declarations, and a contrast may hold both. [The interfaces](interfaces.md#a-smallest-effect-of-interest) give the rule and its refusals.

Several "no difference" hypotheses, one per primary outcome, are several chances of a false `equivalent`. List them in `equivalence_family = [...]` (each a member of `holm_family` with a margin): each gets the two one-sided t-tests' p-value of its mean cluster difference, Holm adjusts them together, and a member is `equivalent` only when Holm rejects, which the report's "Equivalence family" table shows beside the test's interval at the level Holm used. One cluster, or clusters that do not differ at all, give no p-value and are never equivalent. Before the campaign, `expcore.stats.analysis.equivalence_feasibility(prereg)` says, for each such claim, how often it would be reached at your planned clusters, at a true difference of 0 and of half the margin, from your `[power]` SDs or from pilot rows; preregister an equivalence hypothesis only if it is reachable, and say so if it is not. [The interfaces](interfaces.md#estimator) give the rule.

Under several Holm families, the claims of `equivalence_family` are adjusted within each Holm family, with the other claims that family holds. A hypothesis whose equivalence claims are one family of their own, across Holm families, declares it in an `[equivalence_families]` table in place of `equivalence_family`, for example `h1 = ["h1a", "h1b", ...]` with twelve claims: each family is Holm-adjusted over its own claims, so its first step is alpha / 12 wherever the twelve contrasts' significance tests are, and the feasibility figure is at alpha / 12 too. Each claim must still be in a Holm family, with a margin, and in one equivalence family at most; declaring the table and `equivalence_family` together is refused. The report then gives each claim's equivalence family and each family's TOST steps, and `analysis.json` adds `equivalence_families` with the same; a study that does not declare the table gets the outputs it got before. [The interfaces](interfaces.md#declared-equivalence-families) give the rule.

A contrast that declares `treatment_outcomes = "excluded"` compares its arms without the runs the outage ended, so its conclusion says nothing about the outage itself, and `not_detected` there is not the absence of an outage effect. The report puts `excluded` and the pairs it left out in the contrast's own row, beside its conclusion.

```python
from expcore.stats.analysis import CONCLUSIONS, conclude

assert CONCLUSIONS == ("difference", "trivial_difference", "equivalent", "not_detected", "untestable")
assert conclude(significant=False, equivalent=True) == "equivalent"  # needs a margin: without one, equivalent is False
assert conclude(significant=False, equivalent=False) == "not_detected"
assert conclude(significant=True, equivalent=True) == "trivial_difference"
assert conclude(significant=False, equivalent=False, untestable=True) == "untestable"  # no pair: nothing was tested

from expcore.stats.smallest import decide

drop = {"significant": True, "estimate": -0.12, "threshold": 0.1}  # a significant 12-point drop, a 10-point rule
assert decide(**drop, direction="higher") == "opposite_direction"  # never confirms a claimed rise
assert decide(**drop, direction="either") == "meets_either_direction"  # no direction: it says which way it met

analysis = json.loads(Path("my-study/out/analysis.json").read_text())
labels = {c["name"]: (c["exploratory"], c["equivalence_margin"]) for c in analysis["contrasts"]}
assert labels == {
    "extended-vs-baseline": (False, 0.2),  # in the family, and the only one that could ever read "equivalent"
    "relay-vs-baseline": (False, None),
    "tools-effect-on-rounds": (True, None),  # outside the family: exploratory wherever it is shown
}
report = Path("my-study/out/report.md").read_text()
assert "tools-effect-on-rounds" in report.split("## Exploratory contrasts")[1]
```

## 7. Freeze the protocol

A protocol is frozen when nothing that decides a result can change unnoticed. Before the study's runs:

- Freeze every model: `status = "frozen"` in `models.toml`, with its settings collected. A study run refuses a model that is not frozen.
- Write `preregistration.toml`: the contrasts, the Holm family, the margins, alpha, the estimators and the bootstrap and power settings, and, when your records carry guard instruments, the sensitivity reruns you expect (`[sensitivity] reruns`, above). Its hash goes into every analysis and the report.
- Commit the study, and pin the core by tag in its dependencies (`uv add ...@v0.1.0`); every record carries the core version.
- Then run. The campaign fingerprint holds the hash of every configuration file, the prompts, the tool manifests and the scorers' versions, and a resume under any change is refused.

```python
from expcore.provenance.codestamp import version

assert version("my-study", study.scope)["dirty"] is False  # the committed study: a clean identity
assert analysis["preregistration"]["preregistration_sha256"] == study.prereg.sha256
assert analysis["code"]["dirty"] is False
```

### A rehearsal on stubs

A dress rehearsal runs the whole plan on stub models before the real campaign: the executor, the tools, the scorers, the check, the analysis and the package, at no cost. The core's stub takes no backend's settings: `base_url`, `key_env`, `key_file`, `sampling`, `extra_body`, `prompt_cache_ttl` and `echo_reasoning_field` are refused on a `stub` entry when `models.toml` is loaded. So a rehearsal cannot run on the frozen model table with only the backend swapped; it runs on a `models.toml` of its own, whose hash is in the campaign fingerprint, and its fingerprint differs from the real campaign's. That is by design: a rehearsal's records can never be resumed into the real campaign or taken for its records.

Rehearse in a copy of the study directory (a branch, or a directory of its own), so the rehearsal's `out/` stays apart: in the same `out/`, the real campaign would be refused as a resume under a changed configuration. In the copy, change `models.toml` alone. Keep every model key, so `campaign.toml`'s plan is unchanged, and `status = "frozen"`; set `backend = "stub"` and drop the settings a stub refuses; keep each model's price, `max_output_tokens` and `context_tokens`, which a stub takes, so the budget gate reserves the bound it will reserve for the real model and holds where it will hold. Keep identical what decides a result: the plan, the prompts, the tools, the scorers and the preregistration. The plugin's prompt and tool hashes and the scorers' versions are then the same in both fingerprints, and what differs comes from the model table alone: its hash and each model's entry.

```python
rehearsal = Path("rehearsal-study")
shutil.copytree("my-study", rehearsal, ignore=shutil.ignore_patterns("out"))
models = rehearsal / "models.toml"
entry = '[models.alpha-stub]\nbackend = "stub"\nstatus = "frozen"\n'
# the example already declares a context window, so only the reply cap is added
models.write_text(models.read_text().replace(entry, entry + "max_output_tokens = 256\n"))
assert load_study(rehearsal).config_sha256["models.toml"] != study.config_sha256["models.toml"]  # another campaign
models.write_text(models.read_text().replace(entry, entry + 'prompt_cache_ttl = "5m"\n'))
try:
    load_study(rehearsal)
    raise AssertionError("a stub took a setting of another backend")
except ConfigError as error:
    assert "prompt_cache_ttl applies to anthropic models only" in str(error)
shutil.rmtree(rehearsal)
```

The example's executor runs on stubs only: it requires its backend to have `use(script)` and raises without it. A plugin meant for both the rehearsal and the real campaign scripts its backend only when the backend has `use`, and otherwise leaves the model to answer; the plugin is then the same file in both, so its code identity is the same. A stub given no script replies `done` to every turn.

```python
from expcore.models.adapters import StubAdapter


def script_if_stub(backend, script):
    """Script a backend that takes a script, the rehearsal's stub; a real model's backend has no `use`."""
    use = getattr(backend, "use", None)
    if callable(use):
        use(script)


script_if_stub(StubAdapter([]), ["deep"])  # the rehearsal: the stub plays the script
script_if_stub(object(), ["deep"])  # the real campaign: a backend without `use` is left to answer
```

### A smoke built in code

A smoke runs a cut of the plan (one model, a few seeds) before the whole campaign, to see that the executor, the tools and the scorers hold on the real platform. The cut is a `StudyConfig` the study builds from the loaded one with `dataclasses.replace`, so there is no directory for `run` to name: `expcore.study.pipeline.run_built_study(study)` runs it, and `run STUDY` is that call on what `load_study` returns. Call it, never the pipeline's private `_run_campaign`: that skips the study's own infrastructure kinds, so an `InfraError` of a kind the study declares in `[study.kinds]` is refused as unknown in the executor's thread and stops the campaign as an unexpected error.

`run_built_study` first holds the config to what `load_study` holds a study to, and refuses it with a `ConfigError` naming the key before it touches a store: a model the model table lacks, a task a condition still names after the cut dropped it, a schema edited so that a condition's treatment names an unknown kind or a kind that is a fault on one target with no target, a task without the attribute a contrast clusters by. It does not import `[study] platforms` again, so build the cut from a study that was loaded in this process, which imported them.

The store is `<study.root>/out` and the campaign fingerprint covers the plan, so a cut run in the real directory is a different experiment from the whole campaign: the real `run` would refuse to resume it, and it would refuse the whole campaign's store. Run the smoke from a copy of the study directory, as the rehearsal is, and give `code_root` the real directory, so the smoke's records carry the real study's code identity (the commit and the hash of the files `[study] code` names), which must be clean as for any run.

```python
import dataclasses

from expcore.study.pipeline import run_built_study

smoke_dir = Path("smoke-study")
shutil.copytree("my-study", smoke_dir, ignore=shutil.ignore_patterns("out"))
whole = load_study(smoke_dir)
smoke = dataclasses.replace(whole, campaign=dataclasses.replace(whole.campaign, models=("alpha-stub",)))
summary = run_built_study(smoke, code_root="my-study")  # the same call, and the same checks, as `run`
assert summary.statuses == {"done": len(smoke.manifest.rows)}
assert (smoke_dir / "out" / "state.sqlite").is_file()  # the smoke has a store of its own

unknown = dataclasses.replace(whole.campaign, models=("alpha-stub", "gamma-stub"))
try:
    run_built_study(dataclasses.replace(whole, campaign=unknown), code_root="my-study")
    raise AssertionError("a cut that names a model the table lacks was accepted")
except ConfigError as error:
    assert "models.toml does not define" in str(error)
shutil.rmtree(smoke_dir)
```

## 8. Ship a replication package

`package.toml` lists what the package holds; anything it does not list is left out. The example lists its configuration and code, the records with the replay check (`out/runs`), and the four outputs.

```toml
# my-study/package.toml
[package]
name = "tiny-study-package"
```

```sh
uv run python -m expcore package my-study --out dist
tar -xzf dist/tiny-study-package.tar.gz -C dist
make -C dist/tiny-study-package -f Makefile check PYTHON="uv run python"
```

**A merged batch.** The package's check reads the snapshots the analysis reads, so list them beside `out/runs`: for a merge of shards `out/merge.json` and `out/shards`; for a campaign [merged by run](interfaces.md#a-campaign-merged-by-run) `out/merge.json`, `out/ledger-snapshot.sqlite`, `out/leases` and `out/evidence`:

    # the lines of package.toml's include beside "out/runs", for a batch merged by run
    "out/runs",
    "out/merge.json",
    "out/ledger-snapshot.sqlite",
    "out/leases",
    "out/evidence",

The build reads the batch's merge.json and takes from `out/leases` and `out/evidence` exactly the snapshots it lists: each counted lease's, and each evidence lease's that left a store, which a declared sensitivity reads. Every other file there, and `out/leases` of a batch that is not merged by run, never goes in. A build refuses a lease snapshot or the ledger snapshot changed or removed since the merge, naming it. An anonymised build rewrites every lease snapshot without the environment's sources, re-pins the campaign fingerprint's new hash in each store's pinned lease and in the ledger snapshot's configuration, writes merge.json from them, and records the original hash beside the new one in `PACKAGE.json`. The ledger snapshot ships the federations' and sites' labels, the job ids and the actors of its declaration log: scan the package before you publish it.

The build refuses a check made under code that is not a clean commit, outputs made by another core version, a check made under another environment than the build's, a file the package's check needs and the list leaves out (every side file the replay check hashed is one), and any path or content that matches a name private everywhere in the core's study-token hashes (`--hashes` takes your own list in place of the core's: see [the study-token hashes](#the-study-token-hashes)). Before it writes the archive it runs the package's own check on the staged files: every file against `SHA256SUMS`, the environment against the check's, then `export.json`, `scores.json`, `analysis.json` and `report.md` derived anew from the records and compared byte for byte. Deriving them goes through the same refusals as `analyze`, so a study's [side files](#side-files) are verified too: one changed, removed or added in an unpacked package fails `make check` even when `SHA256SUMS` was made to agree, and so does one that no longer pairs with its record. That check is what `make -f Makefile check` runs for a reader; naming the Makefile matters, because the package may hold no other file make would read first, and the build refuses one, but a reader's copy could. The archive is deterministic: two builds of one tree are the same bytes.

### What a reviewer runs

A reviewer needs only the package, `make` and Python. `wheels/` holds one wheel per distribution of the environment the records were checked under: the core, what `[study] requires` names, and everything they require. `make -f Makefile check` makes a fresh environment beside the package (`<package>.venv`, or `VENV=...`), installs those wheels from `wheels/` alone, with no index and no network, each pinned by its SHA-256 in `wheels/requirements.txt`, then verifies every file, the environment and the outputs. pip runs isolated from the reader's environment variables and configuration files, so neither can add a requirement or a URL, and without a cache, so it neither reads nor writes the reader's own. The wheels are the ones of the build's platform and Python, so the reviewer needs the same; `make check` says so if the Python differs. `make -f Makefile check-installed PYTHON=...` runs the same check with an interpreter that already holds the environment. The example's package grows by about 65 MB (52 MB of it NumPy and SciPy), and a study on a heavier stack by what that stack weighs.

`PACKAGE.json` records what the package was built from: the study's commit and tree hash, the core version, `environment` (Python, every distribution's version, the core's commit, git tree and digest, which is how a reader learns which core it was, and, for another distribution installed from a URL, its source), `wheels` (each with its SHA-256, how deep its text was read, the members that are not text with their hashes, and, for a wheel you supplied, the members there was nothing installed to compare with), `study_tokens_exempt` (the wheels the study-token list was not applied to, each with the hash your `uv.lock` records for it), `key_locations` (that every key location of `models.toml` is withheld, [below](#where-keys-live)), `uncommitted` and, for a study that declares side files, `side_files`, the declaration, which `make check` compares with the package's `study.toml`.

The wheels are made at package time. A distribution is packed again from its installed files, each checked against its `RECORD`. An editable install cannot be, since its installed files only point at a checkout: build its wheel (`uv build --wheel --out-dir DIR`) and pass `--wheels DIR`. A wheel given there goes in byte for byte once its code is shown to be what is installed. For an installed distribution, each member must equal the installed file its `RECORD` names, byte for byte (the hash `RECORD` records is not trusted, since an installed file can be edited after the install), and every installed file must be in the wheel. For an editable install, each member must equal the checkout's file it was built from, looked for first where the install imports from: below a directory its `.pth` puts on the path, then where its top-level package imports from (which finds a src layout behind an import hook). Only a member found in neither is looked for elsewhere, so a stale copy in the checkout never stands in for what is imported: at the project root when the `.pth` names no directory, then through the wheel mapping your `pyproject.toml` declares (hatch's `sources` and `force-include`; with none declared, the member's path below the project with its top-level package stripped). Every Python file the install imports, directory links followed, must be in the wheel, a Python member found nowhere is refused, and a data member found nowhere goes in, listed in `PACKAGE.json`. A wheel of older code under the same version is refused, naming the member. An editable checkout is also part of the environment by a digest of its Python source, so editing it changes the environment like a new version would.

Every wheel is opened, whatever it was installed from. Each text member (Python source, `METADATA`, `RECORD`, entry points, licences) is read with the study-token list, and in an anonymised build with the terms of the anonymisation list and the identity it must not hold; a member that is not text (a compiled extension, a scientific library's test data) is attested by its hash and named in `PACKAGE.json`. Your own code (the core, a wheel from a URL or a directory, a wheel you supplied) is read with every view the checks use for any file; a release from an index is read as it is, line by line, since its text runs to tens of megabytes.

A public library's code can hold a word that the study-token list also holds, so that list applies by provenance. A wheel is a public release, read without the study-token list, only when its SHA-256 equals a hash your `uv.lock` records for a wheel of that name and version from the pypi.org registry; a matching name and version are not enough. The lock is the nearest `uv.lock` from the study directory up to the top of its repository (only the study's own directory for a study outside a repository); with none, one that cannot be read (the build warns, naming it, and refuses nothing for it), or a package it does not hold, every wheel gets the list. A wheel the build packs again from installed files never has the published artifact's bytes, so it is never exempt: to exempt a release, put its published wheel (the file whose URL and hash the lock records) in the `--wheels` directory, where it goes in byte for byte once its code is shown to be what is installed. The core's own wheel, and the wheel of anything installed from a URL, a repository or a directory, editable or not, always get the list. The anonymisation list and the identity apply to every wheel, always. Any other member that holds a listed word makes the build name it and print the `[[opaque]]` entry (`path = "wheels/<wheel file>/<member>"` and its SHA-256) that attests it once you have read it.

### Where keys live

Every build, the plain one included, writes each `key_file` and `key_env` of `models.toml` as a fixed placeholder (`key_file = "<withheld>"`, `key_env = "KEY_WITHHELD"`), keeping every other byte of the file, and `PACKAGE.json` says so under `key_locations`. The camera-ready copy needs this as much as the submission: a key's path can name your home directory, an account or an earlier study. The code identity and the campaign fingerprint already hash the file in that form ([section 2](#2-where-configuration-lives)), so the shipped file is exactly what the records were checked under, and `make check` passes on it as it is. The build's own scan refuses a package whose `models.toml` still holds any other key location, naming the model and the key, never the value. The placeholder covers the values of those two keys only, so the build also looks for each key location your models declare in every file of the package and every wheel not from an index, the core's aside, under every view the token check uses, and refuses each hit, naming the file and the line, never the value: remove the path from that comment, README or note. A key file's path is looked for as written, with `~` expanded, without a leading `./`, and by its tail after your home directory (so `$HOME/...`, `${HOME}/...`, `~/...` and another machine's home match too), case-sensitively, wherever no part of a path continues it: inside a longer path, after `file://`, before a `:` (a mount, a line number), but not in `my-key.txt` for `key.txt`. A bare file name such as `secrets` is an ordinary word, so it is looked for only quoted or after a `/`, never in `import secrets`; one with a full stop or a hyphen (`prior-study.key`) is looked for like a path, in a sentence or a `.gitignore` line too. A packaged file that can be the key file itself is refused too, a member of a packaged archive included: one whose path and the key file's end in the same parts, the shorter one whole and without regard to case (`notes/Lab.key` for `lab.key`, `lab.key` for `/srv/study/lab.key`). When the key file can be read as the build runs, any packaged file or archive member with its size and SHA-256 is refused too, whatever it is named, naming its path and never the key (a key file over 1 MiB is refused as no key). A key file of at least 16 bytes is also searched for inside the bytes of every packaged file and archive member, in every format (an archive the build cannot open, a database's write-ahead log, a script or a note), as it is and with the white space around it stripped, so a copy that lacks the file's trailing newline is refused too, naming the path alone; a key shorter than 16 bytes would occur by chance in other bytes, so it is refused only as a whole file. A variable's name is looked for as a whole identifier. A wheel from an index, and the core's however it was installed, are not searched: they hold nothing of yours, and may well name a generic variable such as `API_KEY` that you also use. Any other wheel, installed from a repository, a local wheel, a URL or a directory, can be your own code, so it is searched, and a library you did not write can name your variable by chance: the build then says so and prints the `[[opaque]]` entry that attests that member, which you add once you have read it. Another file named `models.toml` is refused too, since only the study's own is rewritten. The package's check reads no key; a reader who wants to call a model again sets `KEY_WITHHELD` or edits the placeholder. Prefer `key_env` for a study you will package: a variable's name is rarely written anywhere else.

### A double-blind submission

`--anonymise LIST` takes an anonymisation list, kept outside the study's repository and the output. It names the prose and metadata files to rewrite (`files = [...]`) and each term with its label (`[terms]`). A term is replaced only as a whole word, only in those files: JSON lexically, one string at a time, so every other byte, numbers included, stays as it was; TOML and text as text. YAML cannot be named, because without a YAML parser its rewrite cannot be checked. Nor can `include` put a file at another path in the package: each file goes in at its own path. So leave a YAML file out, or write an anonymised copy of it yourself under another name in the study (`CITATION.anonymous.cff`, say), commit it, and include the copy instead of the original; the term check reads it like any other file. A term found anywhere else, code and records included, fails the build naming the file and the line, never the term, and so does one that an HTML entity, a percent-escape, a backslash escape or a line continuation hid from the rewrite. Code is never rewritten.

The same option gives the package a code identity by tree hash alone, because a commit id against a public repository is a lookup key to its authors, and so is a source URL. Every commit of the study (in the records, the replay check, the code stamp, `analysis.json`, the report and `PACKAGE.json`) becomes the first 40 hexadecimal digits of the tree hash of the same code, which a reader can recompute; `code_identity` in `PACKAGE.json` says so. The environment keeps names and versions and loses every source, so the core's commit and git tree go too, and so does an editable checkout's digest; the core's wheel carries the same commit and tree in `expcore/_build_identity.json`, which the build replaces with a neutral member, and the URL the core was installed from is looked for like every other; a distribution with a local version label (`1.2+g1a2b3c`) is refused, since a label can spell a commit, and so is a wheel that holds a `direct_url.json`. The provenance header at the top of each vendored module, which names the earlier repository the code was extracted from with its commit, is replaced by one neutral comment line, and the build checks that each rewritten module has the same syntax tree as before. No seal covers a record's code block, so the seals stay valid; the build makes the replay check again over the rewritten records, and the tables must be exactly yours with the commit replaced, so `make check` regenerates them byte for byte. The build holds every record to the bytes the original check hashed before it rewrites anything. The real commits stay in your local campaign. Then every file of the assembled package, the wheels included, is searched for each commit of the study's repository, the records, the environment and the withheld headers, for each source URL and repository remote, and for each repository name the headers held, and a hit fails the build naming the file and the line, never the value.

An anonymised package still shows the distribution name `papers-experiments-core` and the module name `expcore`, in its wheel, its environment and the command its Makefile runs, and the core's code, which the reviewer has to run. If the core is public under your name, those are lookup keys no build removes: check what your venue allows.

### Which build goes where

A paper needs both builds, from one batch:

- **The submission** gets the anonymised package (`--anonymise LIST`), behind an anonymous link that reviewers can open without learning who you are: an anonymous file share, or the venue's own upload of supplementary material.
- **The camera-ready and the archived copy** get the plain build, without `--anonymise`. It keeps the study's commits and the provenance headers of the vendored code, which name the repository and the commit each module was extracted from. The paper's AI-use disclosure and its attribution of reused code rest on those, so the copy that stays with the paper must carry them.

Build both from the same batch and the same replay check: run `check` once, then build the two packages from its result, without running the campaign or the check again in between. The anonymised build holds every record to the bytes that check hashed, so the two packages carry the same results, and the anonymised one differs only where anonymising changes it: tree hashes in place of the commits, an environment without sources, the files its list rewrites and the neutral headers. What the reviewers checked is then what you archive.

### The study-token hashes

The build checks with SHA-256 hashes of names, never the names, so the list can be public and a finding shows only the start of a hash. By default it checks with the core's public list, the names its maintainers' studies keep private. `--hashes FILE` checks with your list instead: it replaces the core's list, it does not add to it, and the build prints how many hashes it checks with and whether they are the core's or yours, never your file's path. To check with both, give one file holding the lines of both; the format is one hash per line, so `cat` joins them.

Make the file from a plain list kept outside the repository, one name per line under `# category: <name>` lines: `uv run python -m expcore.provenance.study_tokens hash PLAIN > FILE`. After its comment lines, which start with `#`, each line of the result reads `<any|whole> <code|all> <sha256>`. The hash is the SHA-256 of `expcore-study-token-v1:` followed by the name normalised: Unicode NFKC, case-folded, surrounding white space removed. `any` finds the name wherever it is embedded, inside a hostname, a path or a longer identifier; `whole` only as an entire identifier, literal or line, which is how a name shorter than four characters is always matched, and a longer one whose plain-list line reads `whole: <name>`. The scope comes from the category: `all` for hosts, addresses, spaces, providers, users and environment variables, and `code` for the names a study chose (conditions, data states, tasks, datasets, models, repositories). A package is checked against the `all` lines alone, since its own condition, dataset and model names belong in it, and a file with no `all` line is refused, since it would check nothing. So is a file with a line in any other format, and a bare digest, as `sha256sum` prints one, is named as such. A line in the right format whose digest was made some other way cannot be told from a correct one, because a digest shows nothing of its input: make the file with the command, never by hand. To see that a list finds what it should, write a listed name into a scratch file and run `uv run python -m expcore.provenance.study_tokens check --hashes FILE SCRATCH`, which prints the count and then the finding.

### What the checks read

What these checks are for: they catch accidental leaks of private names and listed terms, in text and in its common encodings (UTF-16, escapes, entities, base64 and hex runs, compressed and archived content, SQLite databases). They do not defend against someone who sets out to hide a name from them, and they never read text inside images, so a figure is your responsibility. The study-token exemption trusts your own `uv.lock`, so a hash forged there to carry a private name past the check is deliberate concealment, which is outside this threat model. A wheel exempt as a published release is read against the anonymisation list as literal text, without decoding escapes or encodings, so a dependency you published yourselves should not rely on that: supply a wheel you build from its checkout, which the lock does not record and the checks therefore read with every view as your own code, or check its text yourself.

The redaction covers the core's own messages, and not every form a name can take in them. A listed name of more than twelve words, or one that ends in punctuation, is not looked for as a phrase among a message's words, and a name a message splits across a line break is not joined. What a study's own plugin prints while the build or `make check` runs it to regenerate the outputs is the study's code, not a message of the core, and is not redacted: keep a plugin from printing private names. A listed name that is an ordinary word or phrase is hidden wherever a message uses it, and can withhold a whole line, which errs on the safe side.

The token and term checks fail closed: a file goes in only if they can read all of it. That is text (UTF-8 without NUL bytes, or UTF-16 with a byte-order mark), an SQLite database, or a gzip, bzip2, xz, zip or tar archive of such files, opened down to its last member. In text, every base64 or hex run of 16 characters or more, a `data:` URI's included, is decoded and read the same way (a run that only looks encoded, a digest for instance, refuses nothing), and in a database every value is read, each BLOB as a file of its own. Anything else is refused at the first such stream, naming the file and what was found in it: a PDF or PostScript file (even one in plain ASCII), a PNG, a raw zlib stream, unknown binary, an archive member that fails to decompress. No message of the build, a finding, a warning, a hint or a refusal, ever shows a path, a name or a value that holds a private name or a term of the anonymisation list: such a path is named by the start of its SHA-256, `<hidden 1a2b3c4d5e6f>`, the same way by every check, and a line that would still show one is withheld. That holds for anything the build meets, an unreadable file or a wheel member it cannot open included, which refuses the build through the same redaction; `package-check` prints its problems and errors through the core's public list, the only one a reader has, and neither command repeats an argument it does not take. A path is reported once, on its own: the files the build generates, `SHA256SUMS` and `PACKAGE.json`, list the package's paths too, and are read with each exact mention of a reported path masked (a whole manifest field or JSON string, never part of a longer one), so a finding in one of them has a cause of its own. `--show-private-paths` makes the command line print, after the build, the path each hidden name stands for, relative to the study. Pass it only on your own terminal, never where the output is logged or recorded, since that is exactly what the redaction keeps out of a log.

A finding says where and never what: `README.md:12: a private name (study token 3fa9c1d2e8b7)` for a name of the study-token list, `README.md:12: a term of the anonymisation list` for a term, and `<where>: the path holds ...` for a name in a path, reported once for the file. Each occurrence is reported once, whichever of the views below found it, at its line in the file as it is, so a name written plainly on one line and encoded on another is reported at both. `, once decoded` marks a name that only the decoded text shows at that line (escapes, entities and percent-escapes undone, continuations joined), and the line is still the file's, the one a split name starts on. `, in its parsed strings` marks one that only the strings of a JSON or TOML file show, and `, in its raw bytes` one in the bytes of a database or an archive, or in decoded bytes that are not text; neither has a line. Inside a file, `A!B` names B inside A: an archive member (`bundle.zip!notes/a.txt`), a decompressed stream (`!(gzip)`, `!(zlib)`), a database's schema (`!(schema)`) or the text of a table's column (`store.sqlite!runs.host`, with `#N` for the BLOB of row N), or an encoded run. `notes.txt!(base64@N):L` is the base64 run that starts N characters into the text, counted from 0, decoded, with the name on line L of what it decodes to; N counts in the text as it is when the run shows there, and otherwise in the first form that shows it, the decoded text or the parsed strings; the same payload encoded at two places is reported for each run. `!(hex@N)` is the same for a hex run. A file you have inspected by hand, a figure for instance, can go in unscanned if `package.toml` attests that exact file by its SHA-256 (`sha256sum figures/flow.pdf`):

```toml
# an [[opaque]] entry of package.toml
[[opaque]]
path = "figures/flow.pdf"
sha256 = "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08"
reason = "a figure drawn by hand; read page by page, no name in it"
```

The build checks the hash, refuses the file if its bytes changed, and lists every attestation in `PACKAGE.json`, so a reader sees which files rest on the author's word rather than on the checks.

### Warnings

The code identity vouches for the code, and the replay check and the regeneration for what is under `out/`. Any other file the package includes (a README, `package.toml`, a figure) has only the commit it came from behind it, so the build warns about each included file no commit holds and lists it in `PACKAGE.json` under `uncommitted`: `untracked` if git does not track it, ignored or not, and `modified` if it differs from HEAD. An anonymised package names no commit, so the build refuses such a file unless you pass `--allow-uncommitted`, and then it is listed like any other. A study outside any repository (a stamped snapshot) has no commit to compare with: the build says so, `vcs` in `PACKAGE.json` is `none`, and nothing is refused.

## 9. Importing code from an earlier study

Code an earlier study wrote can start a module of yours, but its files hold that study's private names, and whatever a commit of a public repository holds stays visible. So code from an earlier study enters only through the sanitising import, which replaces every private name with a neutral stand-in before anything is committed and records where the code came from. Never copy its text by hand.

The replacements are a map, kept with the plain token list outside the repository. It is TOML: `version = 1`, then one `[[entry]]` table per name, with its `token`, its `replacement` and a `category`, one of the token list's: `conditions`, `data-states`, `tasks`, `datasets`, `models`, `repositories`, `hosts`, `addresses`, `spaces`, `providers`, `users`, or `environment-variables` or `env-vars` for environment names (a singular, capitals, `_` or a space are read as the same). Any other category refuses the map when it loads, since it could be a token typed in the wrong field. A token is replaced wherever it is a whole identifier or string literal, and a token of four characters or more also as a component of a longer name, between `_`, `.` and `-`, never inside another word. Each spelling is its own entry: `pebble-ridge` does not cover `pebble_ridge`. A replacement holds no quotes, backslashes, braces, line breaks or edge whitespace and no token of the map, and a replacement whose token appears inside an identifier lands there, so it must itself be an identifier: letters, digits and underscores. No error shows a value of the map, whatever the error: an entry is named by its number and a field by its name, never a token, a replacement or a category, since a replacement can hold its own token in ways no check of the map catches; an unknown key is counted, never shown, and a TOML error is named by its line and column alone. The import and the check below name neither a source repository nor a source path in an error either, and every line they print, an unexpected exception's included, goes through the same redaction as the package build's, with the map's tokens; an argument they do not take is never repeated. With invented names:

```python
from expcore.provenance.sanitise import sanitise_checked
from expcore.provenance.sanitise_map import parse_map

token_map = parse_map(b"""
version = 1

[[entry]]
token = "pebble-ridge"
replacement = "cluster-a"
category = "hosts"

[[entry]]
token = "pebble_ridge"
replacement = "cluster_a"
category = "hosts"
""")
source = 'HOST = "pebble-ridge.example.org"\n\n\ndef pebble_ridge_slots():\n    return 4\n'
assert sanitise_checked(source, token_map.entries) == (
    'HOST = "cluster-a.example.org"\n\n\ndef cluster_a_slots():\n    return 4\n'
)
```

The import reads the file as the earlier study's repository holds it at a commit, never from its working tree, which may be on another branch: `git -C OLD show COMMIT:PATH > BLOB`, then check that `git hash-object BLOB` prints what `git -C OLD rev-parse COMMIT:PATH` does. Then `uv run python -m expcore.provenance.sanitise import --map MAP --source-repo NAME --commit COMMIT --path PATH BLOB DEST` writes the sanitised module to `DEST` with a provenance header and prints the map's SHA-256. It never overwrites a file, and it refuses the import if the token check still finds a mapped name in the result (behind an escape, in a full-width form, glued to other letters): fix the map then, never the module. Commit `DEST` on its own: that is the import commit. Every adaptation, a stand-in turned into a configuration lookup for instance, is a later commit, so the module's history from its import is the whole public transformation. The header names the source repository by name, never by URL, the commit, the path and the git blob id of the file there, and the map by its SHA-256:

```python
# Provenance:
#   source: old-study @ 4b1e2f3a9c0d, harness/slots.py, blob 8e0c2d41b7a95f63e18d0b2c4a6f7e9d1c3b5a70
#   import: sanitised with study-token map 2f6a9c1e8b3d5f70a4c2e9b1d6f8a3c5e7b9d1f2a4c6e8b0d2f4a6c8e0b2d4f6
```

`uv run python -m expcore.provenance.sanitise verify --map MAP --source BLOB --module DEST` sanitises the blob again and says whether `DEST` is still exactly the import; it is, until the first adaptation. After that, anyone who holds the map and the source repositories checks the whole history (P07 in the regression list) with `uv run python -m expcore.provenance.history --map MAP --source-repos "NAME=PATH;NAME=PATH"`, which reads `EXPCORE_SOURCE_REPOS` when `--source-repos` is not given. For each module under `src/` (`--root` names another directory) that carries a source header, it checks that the header's blob is the one the source repository holds at the commit and path the header names, and that the module as its import commit holds it, minus the header, is exactly the sanitisation of that blob under the map. The import commit is the commit that started the module's history: the latest commit that added its path, followed back through a rename only when that commit deleted the earlier path. A copy of an imported module, edited or not, is therefore checked at its own adding commit, never at the import it resembles. A merge that holds the module as none of its parents does, and whose first parent lacks it, is where its history starts, so a module a merge adds, or adds back edited, is checked at the merge; a merge that only brings a branch up to date with main is not, since its file is main's. A merge is compared with each of its parents for a rename, not only the first: when a side branch imported a module and the merge renames it, the history goes on along that side branch, to its import. The command names a module by its path and never its source repository; it prints each module that fails and exits 1, says every module holds and exits 0, and exits 2 when there is no module to check.

## 10. A platform of your own

A platform is what a study runs its agent against: a store, a service, a federation. The core names none. The Onedata layer (`expcore_onedata`) is one, and [`examples/sparql_platform/`](../examples/sparql_platform/) is another, an in-process RDF store built from these documents alone, and a distribution of its own. A platform shipped that way needs five things, each described where it applies:

1. **The distribution, named by the study.** The study lists it in `[study] requires`, by name and without a version ([section 1](#1-start-a-study)). The campaign's environment then records its installed version, and a resume or a replay check under another is refused. An editable checkout can change its code under one version, so bump the version when the code changes, and have the platform report its version in its instrument snapshot or `info()`, as the example's snapshot does for the platform and for its store.
2. **Its infrastructure kinds.** A module of the platform calls `register_infra_kind(kind, description, treatable=...)` at its top level and does nothing else, so that importing it is cheap. The study lists that module in `[study] platforms` ([section 3](#treatment-kinds)), and the kind is then known before the conditions and `campaign.toml` are validated, and when `check` reads a record that names it. The same module may also expose `declared_deferral_from_config(path)`, answering from the platform configuration at `path` (the file `[study] platform_config` names) the longest its health check may stay deferred (a `DeferralBound`, or None): the core calls it when a campaign starts and holds the health check and `max_defer_s` to it, whatever the study's plugin wraps. A platform without the function declares nothing. Its loader of the platform's configuration calls `record_platform_load(module, path)` (`expcore.config.platform_loads`) at its entry, with the module name the study lists, so the core sees that the study built the platform even when its plugin hides every declaration, and refuses a study that did not list the module; a function of the module that loads the configuration to answer (a re-export of another platform's) makes the module speak for that platform too. The platform raises `InfraError(kind, ...)` for its own failures, from its tools and its instrument, and returns every failure the model should read as a `ToolOutput` with `is_error`.
3. **Its health check, and `health_kind`.** The plugin passes the platform's `HealthCheck` as `StudyPlugin.health`; with `[faults]` it must (the campaign is refused at its start without one, see "A run checked before a heal is checked again"). A failed check is recorded as the `health_kind` of `[scheduler]`, which is `sandbox` unless the study names another, so the study sets `health_kind` to the platform's kind in `campaign.toml` ([section 2](#the-schedulers-kinds)). Left alone, the outage is recorded as the failure of a sandbox the platform does not have.
4. **Its settings, as `StudyPlugin.platform`.** The platform's own settings that make two starts one experiment (the example's row cap and the digest of the graph it loaded), as plain data without a secret. They go into the campaign fingerprint, so a resume under other settings is refused. The Onedata layer's are `config.fingerprint()` ([section 2](#the-federations-certificate)). A platform with none leaves the mapping empty. Settings that change how the platform works and not what an agent sees (a bound, a wait, a way of scanning) are not for it: they go as `StudyPlugin.reset_settings`, a flat mapping that the campaign records and compares at a resume without refusing it, and reports when it changed (see "Resuming after a platform setting changed" in [section 4](#4-run-record-and-check), and `interfaces.md`).
5. **Its wheel in the package.** The replication package vendors one wheel per distribution of the environment, the platform's included ([section 8](#8-ship-a-replication-package)). A platform installed in the ordinary way is packed again from its installed files. One installed editable cannot be: build its wheel in its checkout (`uv build --wheel --out-dir DIR`) and pass `--wheels DIR` to `package`. A platform that is not a public release from an index is read for private names like the study's own code, so keep its code and its metadata free of them. A file its code loads when the package's check scores the records again, the example's graph for one, is a file of the study: `[study] code` and `package.toml` list it.

What the platform supplies beyond these is in [`interfaces.md`](interfaces.md): its tools (`FunctionProvider`, or `McpToolProvider` for an MCP server), an `Instrument` whose snapshot a scorer reads, and, for a resource that runs share, a `ResourceProbe` with `lease_group` and `lease_keys`. A platform that shares nothing leaves the last three out. The example's [README](../examples/sparql_platform/README.md) lists its parts, and its `study/` is a small study on it that runs end to end, with its replication package.
