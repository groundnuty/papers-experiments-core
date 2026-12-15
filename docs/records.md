# The run record's fields

One run record is the JSON file of one attempt. This page lists every field of the latest schema, `expcore-record/3`, section by section, in the order the file writes them. It is for a study author writing a scorer; the code is `src/expcore/records/schema.py` (the sections and types), `src/expcore/records/record.py` (the `RunRecord` class) and `src/expcore/loop/` (what fills the fields).

## How a scorer reads a record

A scorer's `score(record)` receives a `RunRecord` (`expcore.records.record`), a frozen dataclass. Its attribute names are the JSON keys: `record.run_key`, `record.factors`, `record.outcome`, `record.tool_calls`, and so on. `schema_version` is also an attribute and the first key of the file, but it is not a field of the `record` table below. Everything under an attribute is a plain `dict` or `list` and is read by key: `record.outcome["name"]`, `record.tool_calls[0]["status"]`.

- Three top-level fields may be missing from the file: `treatment_targets`, `instrument_refusal` and `lease_id`. As attributes they always exist, as `{}`, `None` and `None`.
- An optional field inside a nested section is missing from its dict when it was not recorded, so read it with `.get(...)`. A missing optional field is never filled in as null or zero.
- A count the run did not obtain is `None`, never 0, in a reply's `usage`. `totals.tokens_used` is the exception: it adds an unreported count as 0, so it is a lower bound, and `totals.usage_incomplete` is then true. Numbers are finite, and a `bool` is never accepted as a number.
- The scorer receives a deep copy and must be a pure function of it. A record that is set aside is never scored. `record.set_aside` is true for an infrastructure ending that is not the condition's declared treatment, for a harness defect, and, whatever the outcome, for a record that holds an `instrument_refusal` or an instrument snapshot saying a fault injector's restore was not verified.
- In the tables, `None` in the Type column means JSON null. `Present` is `always` for a required field and `optional: absent means not recorded` otherwise.

## Closed vocabularies

When a record is built, an unknown value is refused. When a record file is read (`expcore.records.schema.validate`), the outcome names, infrastructure kinds, tool-call statuses, failed-request kinds and wait kinds are checked; the values under `agent_config` (the malformed-call policy, the ceiling's kind, the limits) are checked only when the configuration is built, as a replay does. The lists are in code; `docs/interfaces.md` ("Closed vocabularies") repeats all but the failed-request kinds.

| Vocabulary | Values | Defined in |
|---|---|---|
| Tool-call statuses | `ok`, `error`, `malformed`, `skipped`, `cut`, `failed` | `expcore.loop.records.TOOL_STATUSES` |
| Outcome names | `finished`, `turn_cap`, `time_cap`, `token_cap`, `output_cap`, `malformed_end`, `leaked_tool_call`, `harness_defect`, `error`, `infrastructure` | `expcore.loop.outcomes.OUTCOMES` |
| Infrastructure kinds | core: `endpoint`, `key_rejected`, `sandbox`, `knowledge`, `unattributed_kill`, `ceiling`, `tool_plane_integrity`, `budget_hold`, `post_check_unverified`; a platform registers more and a study may declare its own (`[study.kinds]`) | `expcore.errors.CORE_KINDS`, `infra_kinds()` |
| Wait kinds | `model_retry`, `lease_queue`, `sandbox_lifecycle`, `toolserver_lifecycle` | `expcore.plugin.WAIT_KINDS` |
| Failed-request kinds | `infra`, `context_overflow`, `abandoned`, `error`, `cut` | `expcore.records.schema.FAILURE_KINDS` |
| Malformed-call policy | `report`, `end` | `expcore.loop.config.MALFORMED_POLICIES` |

A platform layer registers further kinds when its kinds module is imported (the Onedata layer's is `expcore_onedata.sandbox.kinds`); `expcore.errors.infra_kinds()` lists every kind registered in the process now.

### Outcome names

`src/expcore/loop/outcomes.py` defines them. `turn_cap`, `time_cap`, `token_cap` and `output_cap` are caps and the agent's own outcomes.

| Name | The attempt ended because |
|---|---|
| `finished` | the model gave a reply without a tool call, within the output limit and the token budget, or a call to a terminal tool succeeded |
| `turn_cap` | the model asked for another round of tool calls after `max_tool_rounds` rounds |
| `time_cap` | the agent's time (elapsed, less waits on infrastructure and cleanup) reached its cap; also when too little of it was left to start a tool call (`min_call_s`), and when a model request that went out was not answered in time and was not resent |
| `token_cap` | the tokens used reached `token_budget` |
| `output_cap` | a reply with no tool call stopped at the output limit, so it is no answer |
| `malformed_end` | a tool call had malformed arguments and `malformed_policy` is `end` |
| `leaked_tool_call` | a reply with no tool call wrote a call to an offered tool as text or in its reasoning; the call was not run |
| `harness_defect` | harness or tool code crashed on valid input; `outcome.defect` identifies the crash. Set aside and never scored: the run is held as `harness_error`. In a single-host campaign store it goes back to pending when the campaign next opens, after the fix, but three such errors of one kind on a model stop that model's dispatch until the line the stop's hold names is written in `out/release.txt` (study guide, section 4); in an elastic campaign ledger it stays so until an operator reopens it (`reopen-run`). An exception from tool code is a harness defect: a tool returns an error result (`ToolOutput(..., is_error=True)`, class `ToolError`) for a failure the model should see |
| `error` | the model or endpoint failed in a way that is the attempt's own (a context overflow, a plain 400); `outcome.error_type` names it |
| `infrastructure` | the endpoint, sandbox or a tool server failed; `outcome.infra_kind` names the kind. The attempt is set aside and re-run unless `outcome.treatment` is true (and even then when `record.set_aside` holds) |

### Tool-call statuses

`tool_calls[i].status`, one of the six values below. Source paths in this section are relative to `src/expcore/`, except those starting with `examples/`.

The statuses are defined at `loop/records.py`. A scorer that wants the calls that actually ran should filter on `status`, not on `error_class`: a `cut` or `failed` call also carries `error_class` `skipped`.

| Status | Meaning | `error_class` | Source |
|---|---|---|---|
| `ok` | the tool ran and returned a result | null | `loop/toolbox.py` |
| `error` | the model saw an error result: an unknown tool, arguments that fail the tool's input schema, or an error the tool returned | `UnknownTool`, `InvalidArguments`, or the tool's own class (default `ToolError`) | `loop/toolbox.py` |
| `malformed` | the arguments were not a JSON object; the call did not run. `arguments` is `{"_raw": <text>}` and `raw_arguments` holds the text | `MalformedArguments` | `loop/toolbox.py` |
| `skipped` | the call did not run: see below | `skipped` | `loop/toolbox.py` |
| `cut` | the run's time ran out while the call was running, or the call outlasted a declared tool-server bound; the attempt ends as `time_cap` or as infrastructure | `skipped` | `loop/agent_loop.py` |
| `failed` | the tool provider raised: an infrastructure failure (the attempt ends as `infrastructure`) or a crash in tool code (it ends as `harness_defect`) | `skipped` | `loop/agent_loop.py` |

### What a `skipped` tool call is

A `skipped` entry is a placeholder for a call the model made and the loop did not run. It has `error_class` `skipped` and a `text` of the form `skipped: <reason>`; `detail` is empty (the reason is in `text` and `raw_text`) and `started_s`, `ended_s` and `elapsed_s` are null or absent (`loop/toolbox.py`; `loop/agent_loop.py`). Three reasons give status `skipped`, in four situations:

| `text` after `skipped: ` | When | `round` | Answered to the model |
|---|---|---|---|
| `not executed: the attempt ended at an earlier call in this turn` | in a round, a call after one that ended the attempt in the same reply (any call that ended the attempt other than as a time cap: a successful terminal call, a cut or failed call, a call that could not start past the ceiling) | the reply's round (1 or more) | yes (`loop/agent_loop.py`) |
| `not executed: the attempt ended at an earlier call in this turn` | under `malformed_policy = "end"`, the non-malformed calls of a reply that held a malformed call, which is logged `malformed`; the attempt ends as `malformed_end` | the reply's round | no: the attempt ends with no results handed back (`loop/agent_loop.py`) |
| `not executed: the run's time was used up before this call started` | in a round, the call could not start (under `min_call_s` of agent time left, or past the ceiling), or it follows a call that ended the attempt as a time cap | the reply's round | yes (`loop/agent_loop.py`) |
| `not executed: the attempt ended on a cap before any call of this reply ran` | every call of the reply that ends the attempt as `turn_cap` or `token_cap` | 0 | no: the backend is given no results (`loop/agent_loop.py`) |

**A turn-capped run ends with `skipped` calls.** When a reply makes tool calls and `rounds + 1 > max_tool_rounds`, the loop logs every call of that reply as `skipped` with `round` 0, then ends the attempt as `turn_cap` (`loop/agent_loop.py`). The reply is the last turn of the transcript and has empty `tool_messages`. The round counter is not incremented first, so `totals.rounds` equals `max_tool_rounds` and does not include it, and `totals.final_text` is null. A reply with no tool call after the last round is not a cap (`finished`). `round == 0` marks only these cap skips; the other skips above carry their reply's round.

**Counting it.** The core sets no counting rule: a scorer chooses, and should say which calls it counts. What the code shows is that a `skipped` call is not a call that ran:

- `round` is documented as "0 when the call was never part of one [a round]" (`loop/records.py`), and the capped reply is not in `totals.rounds`.
- It was never started, so it has no timings, and the replay treats it as a call that never reaches a tool provider (`replay/recorded.py`).
- Inside a round it is the answer that keeps every call of the reply answered and the history valid (`loop/agent_loop.py`). On the cap path and under `malformed_policy = "end"` the model is given no results, and the loop's own note says only that it logs the reply's calls (`loop/agent_loop.py`).

So a call with status `skipped` or `malformed`, or an error of class `UnknownTool` or `InvalidArguments`, never reached the tool. No single field says so: `started_s` is null for the first two only. The example study's scorer counts only the calls that reached the tool (`reached_the_tool` in `examples/tiny_study/plugin.py`); `status == "ok"` counts the calls that returned a result.

## Sections and fields

### `record`

Where: the top level of the record file (the `RunRecord` attributes).

| Field | Type | Present | Meaning |
|---|---|---|---|
| `run_key` | str | always | The run's identity text: the factors' `name=value` pairs in the study's identity order, joined by `\|`, each value percent-encoded. The record's file name is the SHA-256 of this text, a dot and the attempt number (`<sha256>.<attempt>.json`). |
| `factors` | dict | always | The factor values the run key was built from, name to level: the built-in `task`, `model` and `seed` plus the study's own factors. |
| `attempt` | int | always | The attempt number of this run, a non-negative integer. It is not unique: an attempt that cost the run no attempt (interrupted, or an uncharged infrastructure failure such as `key_rejected` or `budget_hold`) runs again under the same number, and two leases of one run can each have an attempt of one number. |
| `treatment_kinds` | list | always | The infrastructure kinds the run's condition declares as its treatment, sorted, each once; empty when it declares none. `outcome.treatment` is derived from it. |
| `route` | dict | always | How the requests went: the backend's description (`backend`, `model`, `base_url` without credentials, `sdk_versions`, `seed`, `seed_honoured`, `retries`, `retry_events`, `read_timeouts`, `abandoned_request`, `rate_limited_429`, `usage_seen`, and what the server reported: `served_model_ids`, `system_fingerprints`, `served_settings`, and others), plus `settings` (each distinct settings set a request carried, keyed by its SHA-256) and `settings_sent_sha256` (the key of the latest). The keys vary with the backend; a stub backend has fewer. |
| `prompt` | dict | always | The prompts and the tool manifest the model was given; see `prompt`. |
| `tools` | list | always | The tools offered to the model, one `tool` entry each. |
| `agent_config` | dict | always | The agent configuration as resolved for the run: `limits` (`max_tool_rounds`, `time_cap_s`, `token_budget`, `output_cap_chars`, `max_output_tokens`), `malformed_policy` (`report` or `end`), `ceiling_s`, `ceiling_factor`, `ceiling_kind`, `min_call_s`, `cleanup_deadline_s`, `terminal_tools` (names), and, only when the study declares them, `tool_server_call_bound_s` with `tool_server_tools`, `code_cell_bound_s` with `code_cell_tools`, and `model_request_bound_s`. |
| `agent_config_sha256` | str | always | SHA-256 of the canonical JSON (sorted keys) of `agent_config`, so two conditions' configurations compare at a glance. |
| `code` | dict | always | The study's code identity: `commit`, `dirty`, `source` (`git`, `stamp` or `none`), `stale`, `why` (the reason it is dirty, or null), `tree_sha256` (null when the version is unknown). Unknown code counts as dirty. |
| `core_version` | str or None | always | The installed version of the core distribution when the record was built; null when it is not installed. |
| `transcript` | list | always | The model's replies in order, one `turn` entry per reply. |
| `failed_request` | dict or None | always | The model request that raised instead of returning a reply, as a `failed_request` entry; null when no request failed. |
| `tool_calls` | list | always | Every tool call the model made, in order, one `tool_call` entry per call, including calls that did not run (see the status table above). |
| `clock` | list | always | The run's clock readings as `[label, value]` pairs in reading order. Labels: `start`, `before_model`, `before_tool`, `after_tool`, `end`, `time_left`, `watch`, `cancelled`, `wait_start:<kind>`, `wait_end:<kind>`, `cleanup_end`, `cleanup_end_timed_out`, `instrument_first_turn`. The values are raw readings of the injected clock, not seconds since the start: subtract the `start` reading (`tool_calls[i].started_s` and `ended_s` are already relative). |
| `outcome` | dict | always | How the attempt ended; see `outcome`. |
| `totals` | dict | always | Counts and times of the whole attempt; see `totals`. |
| `instruments` | dict | always | Instrument snapshots by namespace (a lower-case name): the JSON object each instrument's `finish` returned. A snapshot whose `finish` raised is `{"ok": false, "error": <exception class>}`. A scorer reads platform state only from here. |
| `scores` | dict | always | Scorer results by scorer name, each `{"version": <scorer version>, "result": <the scorer's mapping>}`. Empty when the run's record is built; filled by scoring. |
| `redacted_paths` | list | always | The field paths (such as `tool_calls[3].raw_text`) where a secret was replaced before writing; empty when none was. |
| `treatment_targets` | dict | optional: absent means not recorded | Declared treatment kind to the target the condition manipulates, a position label such as `providers[1]`, written sorted by kind. Absent when the condition declares no target, never empty; the attribute is then `{}`. |
| `instrument_refusal` | dict | optional: absent means not recorded | `{"namespace", "infra_kind", "detail"}` of the instrument whose post-run check refused the attempt; absent when none did (the attribute is then `None`). A record that holds one is set aside. |
| `lease_id` | int | optional: absent means not recorded | The fencing token (a whole number from 1) of the lease the attempt ran on. Absent when it ran on no lease, as in an unsharded campaign, a shard or a selection (the attribute is then `None`). |

### `prompt`

Where: `prompt`.

| Field | Type | Present | Meaning |
|---|---|---|---|
| `system` | dict | always | The system prompt, as a `prompt_part`. |
| `user` | dict | always | The user prompt, as a `prompt_part`. |
| `tools_sha256` | str | always | SHA-256 of the tool manifest the model was given: every tool's name, description (with the output-cap sentence), input schema and terminal flag. |

### `prompt_part`

Where: `prompt.system` and `prompt.user`.

| Field | Type | Present | Meaning |
|---|---|---|---|
| `text` | str | always | The prompt text exactly as the model received it (after redaction). |
| `sha256` | str | always | SHA-256 of `text` (UTF-8). |
| `template_sha256` | str or None | always | SHA-256 of the template the prompt was rendered from; null for a prompt given as plain text. |
| `slots` | dict or None | always | The slot values the template was rendered with, name to text; null for a prompt given as plain text. |

### `tool`

Where: each element of `tools`.

| Field | Type | Present | Meaning |
|---|---|---|---|
| `name` | str | always | The tool's name (1 to 64 letters, digits, underscores or dashes). |
| `description` | str | always | The description as the provider gave it, before the harness adds the output-cap sentence. |
| `input_schema` | dict | always | The JSON schema (type `object`) of the tool's arguments. |
| `terminal` | bool | always | True when a successful call to this tool ends the attempt, as a submission does. |

### `turn`

Where: each element of `transcript`.

| Field | Type | Present | Meaning |
|---|---|---|---|
| `index` | int | always | The position of the reply in the transcript, from 0; `tool_calls[i].turn` refers to it. |
| `neutral` | dict | always | The reply in the core's backend-independent form; see `neutral`. |
| `native` | dict | always | The backend's own assistant message as appended to the conversation (role `assistant`). |
| `tool_messages` | list | always | The messages the backend appended to carry this reply's tool results back; empty when the attempt ended before any result was handed back. |
| `request_sha256` | str | always | SHA-256 of the conversation the request for this reply carried. |
| `settings_sha256` | str | always | SHA-256 of the settings that request carried; the key of those settings in `route.settings`. |
| `stop_reason` | str or None | always | The provider's own finish or stop reason; null when it gave none. `length` and `max_tokens` mean the reply was cut at the output limit. |
| `usage` | dict | always | The token counts the reply reported; see `usage`. |
| `latency_s` | float or int | always | Seconds from before the request was built to the reply being read, retries and their waits included. |
| `served_model` | str or None | always | The model id the server said it ran; null when the reply named none. |
| `system_fingerprint` | str or None | always | The system fingerprint the reply carried (several distinct ones in one reply are joined into one string); null when none. |
| `retries` | list | always | The retries this reply took, one event each with the keys `retry`, `kind`, `error`, `status`, `retry_after_s`, `wait_s`, `message` (each optional); empty when none. |
| `waits_left_open` | int | always | How many waits on infrastructure the request left open; the loop closed them when it returned. |
| `infra_wait_by_kind` | dict | always | Seconds this request waited on infrastructure, by wait kind (`model_retry`, `lease_queue`, `sandbox_lifecycle`, `toolserver_lifecycle`). |
| `deployment_id` | str | optional: absent means not recorded | The deployment that served the reply, as named by the response header the model entry's `deployment_header` names; 1 to 128 printable characters. Absent when the model sets no such header or the reply had none. |

### `neutral`

Where: `transcript[i].neutral`.

| Field | Type | Present | Meaning |
|---|---|---|---|
| `text` | str | always | The reply's text; empty when it had none. |
| `reasoning` | str or None | always | The reasoning text the reply carried; null when none. |
| `tool_calls` | list | always | The tool calls the reply made, one `neutral_call` each, as the model sent them. |

### `neutral_call`

Where: each element of `transcript[i].neutral.tool_calls`.

| Field | Type | Present | Meaning |
|---|---|---|---|
| `id` | str | always | The provider's id of the call; `tool_calls[i].call_id` is the same id. |
| `name` | str | always | The name of the tool the model called. |
| `arguments` | dict | always | The parsed arguments; `{}` when they were not a JSON object. |
| `parse_error` | str or None | always | Why the arguments could not be read as a JSON object; null when they could. |
| `raw_arguments` | str or None | always | The model's original argument text, kept only when it did not parse; otherwise null. |

### `usage`

Where: `transcript[i].usage`.

| Field | Type | Present | Meaning |
|---|---|---|---|
| `input_tokens` | int or None | always | Prompt tokens the reply reported; with prompt caching, the whole prompt (the sum of the three parts below). Null when the reply did not report it. |
| `output_tokens` | int or None | always | Completion tokens the reply reported; null when it did not report them. |
| `uncached_input_tokens` | int or None | always | Prompt tokens that were neither written to nor read from the cache; null for a backend that reports no cache split. |
| `cache_creation_input_tokens` | int or None | always | Prompt tokens written to the cache; null for a backend that reports no cache split. |
| `cache_read_input_tokens` | int or None | always | Prompt tokens read from the cache; null for a backend that reports no cache split. |
| `extra` | dict | optional: absent means not recorded | The provider's other numeric usage fields (a credit count, reasoning tokens), name to number, at most 32, kept for the record only. A field the reply left out is absent, never 0. Absent when the backend reads no such fields. |
| `extra_cut` | int | optional: absent means not recorded | How many of those fields the cap of 32 left out. Absent when the backend reads no such fields. |

### `tool_call`

Where: each element of `tool_calls`.

| Field | Type | Present | Meaning |
|---|---|---|---|
| `turn` | int | always | The index (from 0) of the transcript turn whose reply made the call. |
| `round` | int | always | The 1-based round of tool calls the call belongs to; the turn cap counts rounds. 0 when the call was never part of a round, which is how a call skipped on a turn or token cap is logged. |
| `call_id` | str | always | The provider's id of the call. |
| `name` | str | always | The tool the model called. |
| `arguments` | dict | always | The arguments as the model sent them; `{"_raw": <text>}` when they were not a JSON object. |
| `status` | str | always | What became of the call: `ok`, `error`, `malformed`, `skipped`, `cut` or `failed` (table above). |
| `text` | str | always | Exactly what the model was shown, after the output cap; an error result starts with its error class. For a call logged when the attempt ended on a cap or as `malformed_end`, it was rendered but never sent to the model. |
| `raw_text` | str | always | The full result or error text before the cap. |
| `raw_chars` | int | always | The length of `raw_text` in characters before redaction, so a replay can check a cut. |
| `truncated` | bool | always | True when the harness output cap cut what the model saw. Not the data source's own limit; see `source_truncated`. |
| `error_class` | str or None | always | The error class of a call that did not return normally: `UnknownTool`, `InvalidArguments`, `MalformedArguments`, `skipped` (also on `cut` and `failed` calls), or the tool's own class (default `ToolError`). Null for `ok`. |
| `raw_arguments` | str or None | always | The model's own argument text, kept when it did not parse; otherwise null. |
| `infra_wait_s` | int or float | always | Seconds the call spent in waits on infrastructure, as the harness measured them; not charged to the agent. |
| `started_s` | int or float or None | always | Seconds since the run started when the call began; null when the call never started (skipped and malformed calls). |
| `ended_s` | int or float or None | always | Seconds since the run started when the call ended; null when it never started. |
| `detail` | str | always | Set only for `failed` calls (`infrastructure: <kind>`, or the exception class name for a crash in tool code) and for a `cut` that outlasted the declared tool-server bound; empty otherwise, a skipped call's reason being in `text`. |
| `source_truncated` | bool or None | always | True when the data source hit its own row or size limit, False when the provider checked and it did not, null when the provider said nothing. Distinct from `truncated`. |
| `waits_left_open` | int | always | How many waits on infrastructure the call left open; the loop closed them when it ended. |
| `terminal` | bool | always | True when the called tool is a terminal one, whether or not this call succeeded or ran. A successful terminal call ends the attempt. |
| `infra_wait_by_kind` | dict | always | Seconds the call waited on infrastructure, by wait kind. A kind counts the union of its own waits, so the kinds can add up to more than `infra_wait_s`. |
| `rendering_verified` | bool | always | True unless redaction changed the text the output cap and error rendering are computed from; then False, and a replay serves the recorded rendering. |
| `elapsed_s` | int or float | optional: absent means not recorded | Wall seconds from the reading before the call to the one that ended it, waits on infrastructure included (`ended_s - started_s`). Absent for a call that never started. |
| `exec_check` | dict | optional: absent means not recorded | What a code tool verified of the exec that ran the call's program, as the tool gave it; see `exec_check`. Absent for a tool that gives none. |
| `cell_deadline` | dict | optional: absent means not recorded | What a code tool says of a cell whose process outlived its kill at the cell's deadline; see `cell_deadline`. Absent unless the deadline fired with a survivor. |

### `exec_check`

Where: `tool_calls[i].exec_check`.

| Field | Type | Present | Meaning |
|---|---|---|---|
| `source_whole` | bool or None | optional: absent means not recorded | Whether the program arrived whole in the container; null when no completion record came. |
| `exit_status` | int or None | optional: absent means not recorded | The exit status the completion record saw; null when none came or the program did not run. |
| `nonce_matched` | bool | optional: absent means not recorded | Whether a record of that exec came back. |

### `cell_deadline`

Where: `tool_calls[i].cell_deadline`.

| Field | Type | Present | Meaning |
|---|---|---|---|
| `outcome` | str | optional: absent means not recorded (a present `cell_deadline` must hold it: `expcore.records.cell_deadline.problem`) | How the escalation after the cell's kill ended, a plain name. The platform layer writes `survived_kill`, `mount_aborted`, `sandbox_stopped` or `mount_restored`. |
| `utc` | str | optional: absent means not recorded (a present `cell_deadline` must hold it: `expcore.records.cell_deadline.problem`) | The wall-clock time of the cap, as text of at most 40 characters. |
| `grace_s` | int or float | optional: absent means not recorded (a present `cell_deadline` must hold it: `expcore.records.cell_deadline.problem`) | Seconds the escalation waits for the cell's processes to go after the kill, and again after the mount abort (platform layer). |
| `margin_s` | int or float | optional: absent means not recorded (a present `cell_deadline` must hold it: `expcore.records.cell_deadline.problem`) | The most the escalation lasts past the cap: two graces plus 20 s of commands (platform layer). |
| `restore` | str | optional: absent means not recorded | What became of the mount's restore, a plain name; the platform layer writes `pending`, `running`, `restored`, `not_needed` or `failed`. |
| `steps` | list | optional: absent means not recorded (a present `cell_deadline` must hold it: `expcore.records.cell_deadline.problem`) | The escalation's steps in order, each an object with a plain `step` name and its seconds since the cap (`t_s`); at most 32. |
| `survivors` | list | optional: absent means not recorded | The processes left after the kill, at most 8, each by `comm`, `state`, `tasks`, `tasks_cut`, `waits_on` and `cwd_mount`; never a command line or an environment. |
| `survivors_cut` | int | optional: absent means not recorded | How many survivors the reading left out beyond the cap of 8. |
| `connection` | dict | optional: absent means not recorded | Whether the mount's connection could be aborted without the kernel's own help: `{"fusectl": <plain name>}`. |
| `attribution` | dict | optional: absent means not recorded | Whose block the verdict made it: `verdict` (`agent` or `infrastructure`), `why` (a plain name), and `target` and `space_holder` (position labels or null). |

### `failed_request`

Where: `failed_request`, when it is not null.

| Field | Type | Present | Meaning |
|---|---|---|---|
| `kind` | str | always | Why the request returned no reply: `infra` (an infrastructure failure), `context_overflow` (the conversation outgrew the model's window), `abandoned` (sent, then slow, never resent), `error` (any other exception), `cut` (the loop gave up on it while in flight). |
| `infra_kind` | str or None | always | The infrastructure kind; set only for kind `infra`, otherwise null. |
| `detail` | str or None | always | The infrastructure failure's detail; set only for kind `infra`, otherwise null. |
| `status` | int or None | always | The HTTP status; set only for kind `context_overflow` (and null if the error carried none). |
| `pattern` | str or None | always | The id of the context-overflow pattern the provider's error matched (a row id of `CONTEXT_OVERFLOW_PATTERNS`, such as `prompt_too_long`, or `code` when the error's code named the overflow); set only for kind `context_overflow`. |
| `error_type` | str or None | always | The exception class name; set only for kind `error`. |
| `settings_sha256` | str | always | SHA-256 of the settings the failed request carried; a key of `route.settings`. |
| `request_sha256` | str | always | SHA-256 of the conversation the failed request carried. |

### `outcome`

Where: `outcome`.

| Field | Type | Present | Meaning |
|---|---|---|---|
| `name` | str | always | How the attempt ended, one of the outcome names above. |
| `detail` | str | always | A short cause, at most 500 characters. For `error` it is the exception class name (a context overflow keeps its status and pattern); for `harness_defect` the exception class. |
| `infra_kind` | str or None | always | The infrastructure kind; set exactly when `name` is `infrastructure`, otherwise null. |
| `error_type` | str or None | always | The exception class name (`ContextOverflow` when the conversation outgrew the window); set exactly when `name` is `error`, otherwise null. |
| `defect` | dict or None | always | The harness defect, as a `defect` entry; set exactly when `name` is `harness_defect`, otherwise null. |
| `treatment` | bool | always | True when the outcome is its condition's manipulation, so the attempt is final and scored unless the record is set aside (`record.set_aside`): an infrastructure outcome of a kind the condition declares as treatment, that can be one, after at least one completed model turn, and, where a target is declared, naming it while the fault injector held it down. False otherwise. |
| `infra_target` | str | optional: absent means not recorded | The position label (such as `providers[1]`) of the target an infrastructure failure was attributed to. Absent when the failure names none. |

### `defect`

Where: `outcome.defect`, when it is not null.

| Field | Type | Present | Meaning |
|---|---|---|---|
| `exception` | str | always | The class name of the exception that crashed harness or tool code. |
| `stack_sha256` | str | always | SHA-256 of the exception class and the line-free stack (file and function per frame), so one defect has one hash on every machine. |

### `malformed_event`

Where: each element of `totals.malformed_events`.

| Field | Type | Present | Meaning |
|---|---|---|---|
| `round` | int | always | The round the malformed call counted against (the round it would have been, if a cap ended the attempt first). |
| `call_id` | str | always | The provider's id of the call. |
| `name` | str | always | The tool the model called. |
| `error` | str | always | Why the arguments could not be read, such as `arguments are not valid JSON (...)`. |
| `raw` | str | always | The model's argument text, cut to its first 2000 characters. |

### `totals`

Where: `totals`.

| Field | Type | Present | Meaning |
|---|---|---|---|
| `rounds` | int | always | The number of rounds of tool calls the attempt made, which the turn cap counts. The reply that hits the cap is not a round, so a turn-capped attempt shows `agent_config.limits.max_tool_rounds`. A `malformed_end` attempt counts the round whose calls never ran. |
| `malformed_calls` | int | always | How many tool calls had arguments that were not a JSON object. |
| `malformed_events` | list | always | One `malformed_event` entry per malformed call. |
| `tokens_used` | int | always | Input plus output tokens summed over the replies; a count a reply did not report adds 0 (see `usage_incomplete`). |
| `usage_incomplete` | bool | always | True when the token totals are a lower bound: a reply that did not report its input or output count, a model request abandoned or cut in flight, or a billed reply that became no turn. |
| `agent_s` | int or float | always | Seconds charged to the agent: elapsed, less waits on infrastructure and less cleanup. The time cap is judged on this. |
| `elapsed_s` | int or float | always | Wall seconds from the run's start to its end. |
| `infra_wait_s` | int or float | always | Seconds spent in waits on infrastructure (the union of all kinds), not charged to the agent. |
| `infra_wait_by_kind` | dict | always | Seconds waited, by wait kind; a kind counts its own union, so the figures can add up to more than `infra_wait_s`. |
| `cleanup_s` | int or float | always | Harness time spent stopping a call after a cut; never part of `agent_s`. |
| `cleanup_timed_out` | bool | always | True when a cut call did not stop within the cleanup deadline and was given up on. |
| `abandoned_threads` | int | always | Worker threads of cancelled calls that may still have been running when the attempt ended. |
| `final_text` | str or None | always | The model's last reply text. Set when the last reply had no tool call and the attempt ended on it (`finished`, `leaked_tool_call`, and `output_cap`, where it is the cut reply); "" when that reply had no content. Null when the attempt ended with no such reply (`turn_cap`, `token_cap` (even when its last reply had no tool call: the answer is then only in `transcript[-1].neutral.text`), `time_cap`, `malformed_end`, an error, an infrastructure failure, a terminal tool call). |
| `reserved_capped` | bool | optional: absent means not recorded | Whether the budget gate reserved the run by the reply maximum (True) or by the window (False). Absent when no gate decided it. |
| `reply_cap_unheld` | bool | optional: absent means not recorded | Whether the campaign had taken the attempt's model off the reply maximum when the loop ended. Absent when no gate decided it. |
| `deployment_switched` | bool | optional: absent means not recorded | True when the turns show more than one deployment, by their `deployment_id` or `system_fingerprint`. Written only when true. |
