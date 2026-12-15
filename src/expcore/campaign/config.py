# Provenance: new
"""Loading campaign.toml: the plan's models and seeds, the loop's caps, the scheduler's limits and the budget.

The file is validated when it is loaded, with messages that name the file and the key; a misspelt key is refused.

    order_seed = 20260101         # the seed of the run order (C08)
    seeds = [1, 2]                # the integer seeds of the plan
    models = ["model-a", "model-b"]   # model keys of models.toml
    platform_fingerprints = ["<64 hex>", "<64 hex>"]   # optional: the members' platforms it accepts (C50)

    [agent]                       # the loop's caps for every run
    max_tool_rounds = 8
    time_cap_s = 120
    token_budget = 50000
    output_cap_chars = 4000
    max_output_tokens = 1024
    malformed_policy = "report"   # optional: "report" (the default) or "end"
    ceiling_s = 270               # optional: the whole-time ceiling in seconds, waits included, not below time_cap_s;
                                  # or `ceiling_factor = 2.25`, a multiple of time_cap_s of at least 1; never both
    tool_server_call_bound_s = 300   # optional: the longest one call to a tool server may take, in seconds (L17)
    code_cell_bound_s = 3600      # optional: the longest one code cell may run, in seconds; past it the cell is killed,
                                  # the agent is told, and the run goes on (L18)
    model_request_bound_s = 2400  # optional: the longest one model request may wait for its reply, in seconds; past
                                  # it the request is given up, not resent, and the attempt is endpoint infrastructure
                                  # (B21)

    [scheduler]                   # optional: every key of `SchedulerConfig` that is a number, a flag or a kind
    max_attempts = 3
    workers = 1
    lease_timeout_s = 600

    [scheduler.unit_caps]         # optional: runs in flight at once per unit
    pool-a = 2

    [budget]                      # optional: without it runs are not held for cost
    max_usd = 20.0
    per_model_usd = { model-a = 10.0 }

    [endpoints.model-a]           # optional: the unit a model's runs count in (default: the model's own key)
    unit = "pool-a"
    base_url = "https://llm.example.test/v1"

    [shards]                      # optional: shard by model first, `expcore-shard/3` (C32)
    per_model = { model-a = 2, model-b = 1 }

    [egress]                      # optional: the package indexes an agent may install from (O95)
    package_indexes = ["files.pythonhosted.org", "pypi.org"]

`[shards] per_model` gives every model of the plan, in the order its shards take, how many shards serve it; N is the
sum, at least 2, and `run --shard i/N` must give that N. Each such shard runs one run at a time, so the counts of the
models on one unit are that unit's concurrent runs: a sum above the unit's `[scheduler.unit_caps]` cap is refused. The
layout is in the campaign's caps, so in the fingerprint every shard shares; without the table nothing changes.

`platform_fingerprints` declares the platforms a campaign's members may run on, each by the SHA-256 of its
fingerprint (`StudyPlugin.platform`, the `platform` a member's identity read prints): the campaign
fingerprint then holds the sorted set in the platform's place, and a start on another platform is refused
(`study.declared_platforms`, C50).

`[egress] package_indexes` names, by bare host, the package indexes whose installs the egress check reports in their
own class instead of flagging (`expcore.egress.package_index`). The sorted list is in the campaign's caps, so in the
fingerprint, and only when the table is given; without it nothing changes.

An `[agent]` that gives no ceiling has one of 3 times `time_cap_s`. The ceiling bounds a run's whole time, waits on
infrastructure included, and a platform that mints tokens for a run lives them as long as it (study guide, "Caps on a
run's time"). It is in the campaign's caps, so in the fingerprint: another ceiling is another experiment.
"""

import dataclasses
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from expcore.campaign.executor import Endpoint
from expcore.campaign.gate import Budget
from expcore.campaign.settings import SchedulerConfig
from expcore.campaign.shard import SHARDS_CAP, ModelShards
from expcore.config.loading import ConfigError, Section, load_toml
from expcore.config.models import Limits
from expcore.egress.package_index import CAP as EGRESS_CAP
from expcore.egress.package_index import KEY as PACKAGE_INDEXES
from expcore.egress.package_index import index_hosts
from expcore.loop.config import MALFORMED_POLICIES, AgentConfig

_HEX64 = re.compile(r"[0-9a-f]{64}")
_TOP_KEYS = (
    "order_seed",
    "seeds",
    "models",
    "agent",
    "scheduler",
    "budget",
    "endpoints",
    "shards",
    "platform_fingerprints",
    "egress",
)
_AGENT_KEYS = ("max_tool_rounds", "time_cap_s", "token_budget", "output_cap_chars", "max_output_tokens")
_CEILING_KEYS = ("ceiling_s", "ceiling_factor")  # optional, and at most one of them
# optional, a number of seconds each (L17, L18, B21)
_BOUND_KEYS = ("tool_server_call_bound_s", "code_cell_bound_s", "model_request_bound_s")
# The key the per-call bound had before its scope was fixed (L17): it capped every tool call, the code tool's too, which
# is not what it was for. It is refused with the new name and the reason, never read as the new key.
RENAMED_BOUND = "tool_call_bound_s"
RENAMED_BOUND_REASON = (
    "was renamed tool_server_call_bound_s, because its scope was wrong: it capped every tool call, a code cell too, "
    "while the bound is only for calls to a tool server (an MCP server), so that a hang of one is knowledge "
    "infrastructure and not the agent's time. A code cell and any other tool keep the agent's time left. The old key "
    "is refused rather than read under the new meaning: declare tool_server_call_bound_s if that is what you want"
)
_SCHEDULER_KINDS: dict[str, type] = {
    "max_attempts": int,
    "workers": int,
    "retry_delay_s": float,
    "poll_interval_s": float,
    "unit_fail_threshold": int,
    "unit_pause_s": float,
    "health_kind": str,
    "identity_kind": str,
    "recheck_s": float,
    "health_timeout_s": float,
    "max_defer_s": float,
    "lease_timeout_s": float,
    "exit_when_blocked": bool,
    "allow_growth": bool,
    "refuse_unpriced": bool,
}


@dataclass(frozen=True)
class CampaignConfig:
    """What campaign.toml holds, as values: the plan's models and seeds, the loop's caps, the scheduler's limits."""

    source: str
    order_seed: int
    seeds: tuple[int, ...]
    models: tuple[str, ...]
    agent: AgentConfig
    scheduler: SchedulerConfig
    endpoints: Mapping[str, Endpoint] = field(default_factory=dict)
    shards: ModelShards | None = None  # `[shards] per_model`: shard by model first (C32)
    platform_fingerprints: tuple[str, ...] = ()  # the members' platforms, sorted; empty: the platform's own (C50)
    package_indexes: tuple[str, ...] = ()  # `[egress] package_indexes`, sorted; empty: none declared (O95)

    def caps(self) -> dict[str, Any]:
        """The campaign-wide caps as plain data, for the fingerprint: the loop's, the attempt limit and the budget, and
        the `[shards]` layout and the `[egress]` package indexes only when the campaign declares them."""
        budget = self.scheduler.budget
        caps = {
            "agent": self.agent.as_dict(),
            "max_attempts": self.scheduler.max_attempts,
            "budget": None if budget is None else dataclasses.asdict(budget) | {"release_file": None},
        }
        if self.shards is not None:
            caps[SHARDS_CAP] = self.shards.to_json()
        if self.package_indexes:
            caps[EGRESS_CAP] = {PACKAGE_INDEXES: list(self.package_indexes)}
        return caps


def _typed(section: Section, key: str, kind: type) -> Any:
    """Read an optional value of one scalar type; a boolean is never a number, and an integer may stand for a float."""
    value = section.data[key]
    if kind is float and isinstance(value, int) and not isinstance(value, bool):
        return float(value)
    if isinstance(value, bool) != (kind is bool) or not isinstance(value, kind):
        raise section.fail(key, f"must be a {kind.__name__}, got {type(value).__name__}")
    return value


def _table(root: Section, key: str) -> Section:
    """Return a required sub-table named `[key]` in messages, as TOML writes the table."""
    return Section(root.section(key).data, root.file, f"[{key}]")


def _number(section: Section, key: str) -> float:
    """Read a required number."""
    if key not in section.data:
        raise section.fail(key, "is required")
    return _typed(section, key, float)


def _agent(root: Section) -> AgentConfig:
    section = _table(root, "agent")
    if RENAMED_BOUND in section.data:  # refused before the generic message of an unknown key: it names the new key
        raise section.fail(RENAMED_BOUND, RENAMED_BOUND_REASON)
    section.reject_unknown([*_AGENT_KEYS, *_CEILING_KEYS, "malformed_policy", *_BOUND_KEYS])
    for key in _AGENT_KEYS:
        if key not in section.data:
            raise section.fail(key, "is required")
    given = [key for key in _CEILING_KEYS if key in section.data]
    if len(given) > 1:
        raise section.fail(given[1], f"is given with {given[0]}: they are two ways to say one ceiling, so give one")
    limits = Limits(
        max_tool_rounds=_typed(section, "max_tool_rounds", int),
        time_cap_s=_number(section, "time_cap_s"),
        token_budget=_typed(section, "token_budget", int),
        output_cap_chars=_typed(section, "output_cap_chars", int),
        max_output_tokens=_typed(section, "max_output_tokens", int),
    )
    policy = section.optional_string("malformed_policy") or MALFORMED_POLICIES[0]
    ceiling = {key: _typed(section, key, float) for key in given}  # at most one; none gives the default factor
    bounds = {key: _typed(section, key, float) for key in _BOUND_KEYS if key in section.data}  # optional, each alone
    try:
        return AgentConfig(limits, malformed_policy=policy, **bounds, **ceiling)
    except ValueError as error:
        raise ConfigError(f"{root.file}: {section.where}: {error}") from None


def _budget(root: Section) -> Budget | None:
    if "budget" not in root.data:
        return None
    section = _table(root, "budget")
    section.reject_unknown(["max_usd", "per_model_usd"])
    per_model = {name: _typed(Section(section.table("per_model_usd"), root.file, "[budget.per_model_usd]"), name, float)
                 for name in section.table("per_model_usd")}  # fmt: skip
    try:
        return Budget(_number(section, "max_usd"), per_model)
    except ValueError as error:
        raise ConfigError(f"{root.file}: {section.where}: {error}") from None


def _scheduler(root: Section, budget: Budget | None) -> SchedulerConfig:
    section = Section(root.table("scheduler"), root.file, "[scheduler]")
    section.reject_unknown([*_SCHEDULER_KINDS, "unit_caps"])
    values: dict[str, Any] = {
        key: _typed(section, key, kind) for key, kind in _SCHEDULER_KINDS.items() if key in section.data
    }
    caps = Section(section.table("unit_caps"), root.file, "[scheduler.unit_caps]")
    values["unit_caps"] = {unit: _typed(caps, unit, int) for unit in caps.data}
    try:
        return SchedulerConfig(**values, budget=budget)
    except ValueError as error:
        raise ConfigError(f"{root.file}: {section.where}: {error}") from None


def _endpoints(root: Section, models: tuple[str, ...]) -> dict[str, Endpoint]:
    declared = Section(root.table("endpoints"), root.file, "[endpoints]")
    unknown = [name for name in declared.data if name not in models]
    if unknown:
        raise declared.fail(unknown[0], f"is not one of the plan's models: {', '.join(models)}")
    endpoints = {}
    for model in models:
        entry = declared.section(model) if model in declared.data else Section({}, root.file, f"[endpoints.{model}]")
        entry.reject_unknown(["unit", "base_url"])
        endpoints[model] = Endpoint(model, entry.optional_string("unit") or model, entry.optional_string("base_url"))
    return endpoints


def _shards(
    root: Section, models: tuple[str, ...], scheduler: SchedulerConfig, endpoints: Mapping[str, Endpoint]
) -> ModelShards | None:
    """`[shards] per_model`, in declared order; every model of the plan once, and no unit past its cap (C32)."""
    if "shards" not in root.data:
        return None
    section = _table(root, "shards")
    section.reject_unknown(["per_model"])
    if "per_model" not in section.data:
        raise section.fail("per_model", "is required: each model of the plan with how many shards serve it")
    table = Section(section.table("per_model"), root.file, "[shards.per_model]")
    counts = []
    for model in table.data:
        if model not in models:
            raise table.fail(model, f"is not one of the plan's models: {', '.join(models)}")
        count = _typed(table, model, int)
        if count < 1:
            raise table.fail(model, f"is {count}: a model with no shard has pairs that no shard runs")
        counts.append((model, count))
    missing = [model for model in models if model not in table.data]
    if missing:
        raise section.fail("per_model", f"gives no count for model {missing[0]}: every model of the plan needs one")
    total = sum(count for _, count in counts)
    if total < 2:
        raise section.fail("per_model", f"sums to {total}: a sharded campaign has at least 2 shards")
    _refuse_past_caps(table, counts, scheduler.unit_caps, endpoints)
    return ModelShards(tuple(counts))


def _refuse_past_caps(
    table: Section, counts: list[tuple[str, int]], caps: Mapping[str, int], endpoints: Mapping[str, Endpoint]
) -> None:
    """Refuse shard counts above a concurrency cap: each shard runs one run at a time, so the shards of the models on
    one unit are that many of its runs at once."""
    by_unit: dict[str, list[tuple[str, int]]] = {}
    for model, count in counts:
        by_unit.setdefault(endpoints[model].unit, []).append((model, count))
    for unit, held in by_unit.items():
        cap, total = caps.get(unit), sum(count for _, count in held)
        if cap is None or total <= cap:
            continue
        cause = f"[scheduler.unit_caps] {unit} = {cap}: each shard runs one run at a time, so its shards would run more"
        if len(held) == 1:
            raise table.fail(held[0][0], f"is {total}, above the concurrency cap of its unit, {cause}")
        names = " + ".join(f"{model} {count}" for model, count in held)
        message = f"with the other models of unit {unit} gives {names} = {total} shards, above {cause}"
        raise table.fail(held[0][0], message)


def check_unit_caps(campaign: CampaignConfig) -> None:
    """Refuse a cap on a unit no model of the plan counts in: a misspelt unit would cap nothing (#580). A model's unit
    is its `[endpoints.<model>] unit`, or its own key. The study's loader calls it on the files as read, after it has
    checked the plan's models against the model table, so a misspelt model is named as that first."""
    endpoints = campaign.endpoints
    units = sorted({endpoints[model].unit if model in endpoints else model for model in campaign.models})
    unknown = [unit for unit in campaign.scheduler.unit_caps if unit not in units]
    if unknown:
        raise ConfigError(
            f"{campaign.source}: [scheduler.unit_caps]: key {unknown[0]!r} is no unit of the plan's models, so its "
            f"cap would hold nothing; the units: {', '.join(units)}"
        )


def load_campaign(path: str | os.PathLike[str]) -> CampaignConfig:
    """Read and validate campaign.toml; raise ConfigError naming the file and the key of the first problem."""
    root = Section(load_toml(path), path, "top level")
    root.reject_unknown(_TOP_KEYS)
    if "order_seed" not in root.data:
        raise root.fail("order_seed", "is required")
    order_seed = _typed(root, "order_seed", int)
    seeds = root.data.get("seeds")
    if not isinstance(seeds, list) or not seeds or not all(type(s) is int for s in seeds):
        raise root.fail("seeds", "must be a non-empty array of integers")
    models = root.strings("models")
    if not models:
        raise root.fail("models", "must name at least one model of models.toml")
    if len(set(models)) != len(models):
        raise root.fail("models", "names a model more than once")
    budget = _budget(root)
    agent, scheduler, endpoints = _agent(root), _scheduler(root, budget), _endpoints(root, models)
    return CampaignConfig(
        source=str(path),
        order_seed=order_seed,
        seeds=tuple(seeds),
        models=models,
        agent=agent,
        scheduler=scheduler,
        endpoints=endpoints,
        shards=_shards(root, models, scheduler, endpoints),
        platform_fingerprints=_platforms(root),
        package_indexes=_egress(root),
    )


def _egress(root: Section) -> tuple[str, ...]:
    """`[egress] package_indexes`: bare host names, each once, sorted; none when the table is absent."""
    if "egress" not in root.data:
        return ()
    section = _table(root, "egress")
    section.reject_unknown([PACKAGE_INDEXES])
    if PACKAGE_INDEXES not in section.data:
        raise section.fail(PACKAGE_INDEXES, "is required: the host names of the package indexes, such as pypi.org")
    try:
        return index_hosts(section.data[PACKAGE_INDEXES])
    except ValueError as error:
        raise section.fail(PACKAGE_INDEXES, str(error)) from None


def _platforms(root: Section) -> tuple[str, ...]:
    """`platform_fingerprints`: at least one SHA-256 (64 lower-case hex digits), each once, sorted; none when absent."""
    found = root.strings("platform_fingerprints")
    if "platform_fingerprints" in root.data and not found:
        raise root.fail(
            "platform_fingerprints", "must list at least one platform fingerprint; leave it out to declare none"
        )
    for value in found:
        if not _HEX64.fullmatch(value):
            raise root.fail("platform_fingerprints", "must hold SHA-256 digests, 64 lower-case hex digits each")
    if len(set(found)) != len(found):
        raise root.fail("platform_fingerprints", "lists a platform fingerprint more than once")
    return tuple(sorted(found))
