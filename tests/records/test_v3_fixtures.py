"""The merge-point fixtures of record schema 3: a record written at any earlier merge point still validates, loads,
writes back and replays byte for byte under the newest code (R01, R02, R03).

Until v0.1.0 is tagged, `expcore-record/3` is extended by several changes, and live runs write version-3 records before
each one lands. The rule (docs/interfaces.md, the bullet "Extending version 3 before v0.1.0" of "The run record's
schema") is that every extension is strictly additive: a new field is optional, an absent field means "not recorded",
and no existing field changes its meaning or its validation. Two things hold the rule.

Structural tests over the schema itself, whatever the fixtures happen to hold. A `failed_request`, an outcome's
`defect` and the malformed events of the totals are objects a fixture may hold none of, and each is a section of
`SECTIONS` (`failed_request`, `defect`, `malformed_event`), so its keys are versioned like any other. Every field
version 3 adds is listed in its `optional`. And the fields version 3 had at its first merge point, frozen in
`tests/data/record-v3-fields.json`, keep their types, their order and whether they are required, while every field not
in that file is optional: so a required key added to a section, whether or not the version lists it in `added`, fails
here. The objects outside `SECTIONS` are held otherwise. Every record holds a `code` identity and an `agent_config`
with its `limits`, so the fixtures catch a required key added to them; and every key of a retry entry may be left out
(`RETRY_FIELDS`), so a new one is additive as it stands.

And the fixtures: the directory `tests/data/record-v3/` holds one per merge point, numbered in the order they merged,
each written by the code of that merge. A branch that extends version 3 adds the next fixture, written by its own code,
and never edits an earlier one: a change that is not additive makes the earlier fixtures fail here, for the shapes they
hold.
"""

import copy
import dataclasses
import json
import re
from pathlib import Path

import pytest

# The fixtures hold outcomes of the Onedata platform's infrastructure kinds (`cell_unkillable`, for one): the platform
# registers them when its kinds module is imported, as a study names it in `[study] platforms`. Imported here, so this
# file validates them when it runs alone, not only after another test imported the platform (#573).
import expcore_onedata.sandbox.kinds  # noqa: F401  (registers the platform's infrastructure kinds)
from expcore.records.injections import FAULT_NAMESPACE, injected_targets
from expcore.records.record import RunRecord, decode, load_record
from expcore.records.schema import (
    RETRY_FIELDS,
    SCHEMAS,
    SECTIONS,
    RecordError,
    SchemaVersion,
    fields_of,
    optional_in,
    reply_count_rule,
    target_rule,
    validate,
)
from expcore.replay.check import check_record
from expcore.replay.replay import replay_record

DATA = Path(__file__).resolve().parents[1] / "data"
DIRECTORY = DATA / "record-v3"
FIXTURES = sorted(DIRECTORY.glob("*.json"))
NAME = re.compile(r"(\d\d)-[a-z0-9]+(?:-[a-z0-9]+)*\.json")
V3 = "expcore-record/3"
# Version 3 as its first merge point defined it: each section's fields in file order with their types, and the
# fields it marked optional. Frozen like the fixtures: an extension adds optional fields, and never edits this file.
FIRST_FIELDS = json.loads((DATA / "record-v3-fields.json").read_text(encoding="utf-8"))


def required_additions(version: SchemaVersion) -> dict[str, list[str]]:
    """The fields a version adds that it does not mark optional, by section: the ones a record written before it
    would lack. Empty for a version whose additions are all optional."""
    required = {
        section: sorted(set(names) - set(version.optional.get(section, ()))) for section, names in version.added.items()
    }
    return {section: names for section, names in required.items() if names}


def departures(version: str, first: dict, schemas: tuple[SchemaVersion, ...] = SCHEMAS) -> list[str]:
    """What a version's sections, as the code now defines them, change in the fields of its first merge point: a field
    removed, retyped, moved, or made required or optional, and a new field that is required. Empty when every change
    since is an optional field added."""
    found = []
    for section, fields in first["sections"].items():
        now = fields_of(section, version, schemas) if section in SECTIONS else {}
        types = {name: " | ".join(t.__name__ for t in held) for name, held in now.items()}
        was_optional, is_optional = set(first["optional"].get(section, ())), optional_in(section, version, schemas)
        for name in fields:
            if name not in types:
                found.append(f"{section}.{name} is removed")
            elif types[name] != fields[name]:
                found.append(f"{section}.{name} is retyped")
            elif (name in was_optional) != (name in is_optional):
                found.append(f"{section}.{name} changed whether it is required")
        if [name for name in types if name in fields] != [name for name in fields if name in types]:
            found.append(f"{section}: its fields are in another order")
    for section in SECTIONS:
        known, is_optional = first["sections"].get(section, {}), optional_in(section, version, schemas)
        found += [
            f"{section}.{name} is a new required field"
            for name in fields_of(section, version, schemas)
            if name not in known and name not in is_optional
        ]
    return found


def test_R02_every_field_version_three_adds_is_optional_in_every_section_whatever_the_fixtures_hold():
    """R02: until v0.1.0 an extension of version 3 is additive, so no section of it may gain a required field. This
    holds over the schema itself, so a required field in a section the fixtures leave empty (a null `failed_request`,
    an outcome's defect, the malformed events of the totals, each a section) is caught too, though every fixture
    would still validate: a live version-3 record of that shape would fail to load."""
    (v3,) = (s for s in SCHEMAS if s.name == V3)
    assert required_additions(v3) == {}


def test_R02_the_fields_of_version_three_at_its_first_merge_point_keep_their_types_order_and_whether_required():
    """R02: a field added to a section without listing it in `added` is required in every version, the older ones too,
    and a field retyped, removed or made required changes the validation of records already written. Each is caught
    over the schema itself, in every section, whatever the fixtures hold; an optional field added is not."""
    assert departures(V3, FIRST_FIELDS) == []


def test_R02_the_structural_check_names_the_required_field_a_version_adds_to_a_section_with_no_fixture():
    """R02: the check is not vacuous: a version that adds a field to `failed_request` or to an outcome's `defect` and
    leaves it required is named, where one that marks it optional, or adds nothing there, is not."""
    required = SchemaVersion("expcore-record/3", added={"failed_request": ("pattern",), "usage": ("extra",)})
    assert required_additions(required) == {"failed_request": ["pattern"], "usage": ["extra"]}
    mixed = SchemaVersion(
        "expcore-record/3",
        added={"failed_request": ("pattern",), "usage": ("extra",)},
        optional={"usage": ("extra",)},
    )
    assert required_additions(mixed) == {"failed_request": ["pattern"]}
    optional = SchemaVersion("expcore-record/3", added={"usage": ("extra",)}, optional={"usage": ("extra",)})
    assert required_additions(optional) == {}
    assert required_additions(SchemaVersion("expcore-record/3")) == {}
    defect = SchemaVersion("expcore-record/3", added={"defect": ("exception",)})
    assert required_additions(defect) == {"defect": ["exception"]}


@pytest.mark.parametrize(("section", "key"), [("defect", {"frame": (str,)}), ("malformed_event", {"column": (int,)})])
def test_R02_the_frozen_fields_name_a_required_key_added_to_a_section_the_fixtures_leave_empty(
    monkeypatch, section, key
):
    """R02: the frozen fields are not vacuous: a key added to an outcome's defect or to a malformed event, and listed in
    no version's `added`, is required in every version and is named, though no fixture holds either object and every
    one still validates."""
    monkeypatch.setitem(SECTIONS, section, {**SECTIONS[section], **key})
    (name,) = key
    assert departures(V3, FIRST_FIELDS) == [f"{section}.{name} is a new required field"]
    for path in FIXTURES:
        validate(decode(path.read_bytes()))


def test_R02_the_frozen_fields_pass_an_optional_field_added_and_name_a_field_retyped_or_made_optional(monkeypatch):
    """R02: an extension that adds an optional field departs from nothing; one that retypes a field of the first merge
    point, or makes a required one optional, is named."""
    monkeypatch.setitem(SECTIONS, "defect", {**SECTIONS["defect"], "frame": (str,)})
    v3 = SCHEMAS[2]
    added = {**v3.added, "defect": ("frame",)}
    extended = (*SCHEMAS[:2], dataclasses.replace(v3, added=added, optional={**v3.optional, "defect": ("frame",)}))
    assert departures(V3, FIRST_FIELDS, extended) == []
    required = (*SCHEMAS[:2], dataclasses.replace(v3, added=added))
    assert departures(V3, FIRST_FIELDS, required) == ["defect.frame is a new required field"]
    monkeypatch.undo()
    retyped = {**FIRST_FIELDS["sections"], "defect": {"exception": "int", "stack_sha256": "str"}}
    assert departures(V3, {**FIRST_FIELDS, "sections": retyped}) == ["defect.exception is retyped"]
    loosened = {**FIRST_FIELDS["optional"], "defect": ["exception"]}
    assert departures(V3, {**FIRST_FIELDS, "optional": loosened}) == ["defect.exception changed whether it is required"]


def test_R02_the_fixtures_are_numbered_from_one_in_merge_order_with_none_missing():
    """R02: the first merge point has its fixture, and a later one cannot be added out of order or replace one."""
    assert FIXTURES, f"no fixture in {DIRECTORY}: the merge point of version 3's first extension has one"
    matches = [NAME.fullmatch(path.name) for path in FIXTURES]
    assert all(matches), f"fixture names are NN-topic.json: {[p.name for p in FIXTURES if not NAME.fullmatch(p.name)]}"
    assert [int(m.group(1)) for m in matches if m] == list(range(1, len(FIXTURES) + 1))


@pytest.mark.parametrize("path", FIXTURES, ids=lambda p: p.name)
def test_R01_every_merge_point_fixture_is_version_three_validates_and_writes_back_byte_for_byte(path):
    """R01: a record written at an earlier merge point of version 3 is still valid under the newest schema, loads, and
    writing it back gives its bytes: an extension that added a required field or changed a check fails here."""
    stored = path.read_bytes()
    assert validate(decode(stored)) == "expcore-record/3" == SCHEMAS[2].name
    record = load_record(path)
    assert record.dumps().encode("utf-8") == stored
    assert RunRecord.from_json(decode(stored)).dumps() == stored.decode("utf-8")


@pytest.mark.parametrize("path", FIXTURES, ids=lambda p: p.name)
def test_R03_every_merge_point_fixture_replays_byte_for_byte_under_the_newest_code(path):
    """R03: the replay re-runs the loop on the record and writes the same bytes, and the check stages pass: a field the
    older writer left out is not filled in by the newer code, as a null or as a zero."""
    stored = path.read_bytes()
    replayed = replay_record(load_record(path))
    assert replayed.schema_version == "expcore-record/3"
    assert replayed.dumps().encode("utf-8") == stored
    assert check_record(stored) is None


def test_R02_the_first_fixture_pins_the_extra_usage_fields_present_absent_reported_empty_and_cut():
    """R02: the first merge point added `usage.extra` and `usage.extra_cut`, both optional: the fixture has a turn
    with fields, a turn whose backend reported none (both absent), a turn that reported an empty set, and a cut."""
    first = [p for p in FIXTURES if p.name.startswith("01-")]
    assert [p.name for p in first] == ["01-usage-extra.json"]
    usages = [turn["usage"] for turn in load_record(first[0]).transcript]
    assert [u.get("extra") for u in usages] == [
        {"completion_tokens_details.reasoning_tokens": 7, "used_credits": 1.5},
        None,
        {},
        {"used_credits": 0.25},
    ]
    assert [u.get("extra_cut") for u in usages] == [0, None, 0, 3]
    assert "extra" not in usages[1]
    assert "extra_cut" not in usages[1]


def test_C26_the_second_fixture_pins_a_billed_reply_that_became_no_turn_as_incomplete_usage():
    """C26 and R03: version 3 is the first under the reply-count rule, which changes what a version-3 record writes, so
    the second fixture was written by the code that applies it: a tool round, then a billed reply the adapter counted
    and could not read. The backend counted one reply more than the record kept turns, the totals say the usage is
    incomplete, and the record replays to those bytes."""
    second = [p for p in FIXTURES if p.name.startswith("02-")]
    assert [p.name for p in second] == ["02-billed-unread-reply.json"]
    record = load_record(second[0])
    assert reply_count_rule(record.schema_version)
    assert record.route["usage_seen"]["responses"] == len(record.transcript) + 1 == 2
    assert record.failed_request["kind"] == "infra"
    assert record.totals["usage_incomplete"] is True


def test_C01_the_third_fixture_pins_a_targeted_fault_with_the_injectors_reading_and_its_verified_restore():
    """C01 and R02: the third merge point added the target of a fault, `outcome.infra_target` and `treatment_targets`,
    both optional, with version 3's target rule. Its fixture, written by that code on the record tests' fake clock, is
    a run whose tool server failed naming the declared target after one completed turn, with the fault injector's
    reading of that target injected, cleared and verified in this attempt: it is treatment, not set aside, and both
    fields come last in their sections. The earlier fixtures hold neither field."""
    third = [p for p in FIXTURES if p.name.startswith("03-")]
    assert [p.name for p in third] == ["03-fault-target.json"]
    record = load_record(third[0])
    assert target_rule(record.schema_version)
    assert len(record.transcript) == 1
    assert record.treatment_kinds == ["knowledge"]
    assert record.treatment_targets == {"knowledge": "servers[1]"}
    assert (record.outcome["infra_kind"], record.outcome["infra_target"]) == ("knowledge", "servers[1]")
    assert (record.outcome["treatment"], record.set_aside) == (True, False)
    reading = record.instruments[FAULT_NAMESPACE]
    assert injected_targets(record.instruments, record.run_key, record.attempt) == {"servers[1]"}
    assert reading["injections"] == [{"target": "servers[1]", "injected": True, "cleared": True, "verified": True}]
    assert [step["step"] for step in reading["steps"]] == ["sanctioned", "injected", "cleared", "verified"]
    assert reading["steps"][-1]["identity_changed"] is True
    data = decode(third[0].read_bytes())
    assert list(data)[-1] == "treatment_targets"
    assert list(data["outcome"])[-1] == "infra_target"
    for earlier in FIXTURES[:2]:
        held = decode(earlier.read_bytes())
        assert "treatment_targets" not in held
        assert "infra_target" not in held["outcome"]


def test_R02_the_target_fields_are_absent_when_there_is_none_never_null_or_empty():
    """R02 and R10: a version-3 record that holds `treatment_targets` as an empty table, or `infra_target` as null,
    would not write back to its own bytes, since the writer leaves both out when there is nothing to say, so both are
    refused. The third fixture with both fields taken out is a record of a condition that declares the kind with no
    target, which the kind and the first turn alone decide: still valid, still treatment."""
    data = decode(FIXTURES[0].read_bytes())
    empty = {**copy.deepcopy(data), "treatment_targets": {}}
    with pytest.raises(RecordError, match="treatment_targets: a condition that declares no target"):
        validate(empty)
    null = copy.deepcopy(data)
    null["outcome"]["infra_target"] = None
    with pytest.raises(RecordError, match=r"outcome\.infra_target: expected str"):
        validate(null)
    third = decode(next(p for p in FIXTURES if p.name.startswith("03-")).read_bytes())
    untargeted = {k: v for k, v in copy.deepcopy(third).items() if k != "treatment_targets"}
    del untargeted["outcome"]["infra_target"]
    assert validate(untargeted) == V3
    assert untargeted["outcome"]["treatment"] is True


def test_c31_the_fourth_fixture_pins_an_instruments_refusal_after_the_run_and_the_first_turn_reading_in_the_clock():
    """C31 and R03: the fourth merge point added the optional `instrument_refusal` of a record, and a clock reading the
    executor takes for an instrument's first-turn hook before the loop starts its clock. The fixture was written by the
    code of that merge: a finished attempt whose instrument then refused it with a kind no condition can declare. It
    replays to its own bytes, with the executor's reading and the refusal served back as recorded, and it holds none
    of the target fields of the third merge point, which the condition did not declare."""
    fourth = [p for p in FIXTURES if p.name.startswith("04-")]
    assert [p.name for p in fourth] == ["04-instrument-refusal.json"]
    record = load_record(fourth[0])
    assert record.outcome["name"] == "finished"  # what the loop saw; the refusal came after the run
    assert record.instrument_refusal == {
        "namespace": "manipulation",
        "infra_kind": "tool_plane_integrity",
        "detail": "the arriving files were not in their declared start state",
    }
    assert record.set_aside is True
    assert [label for label, _ in record.clock][:2] == ["instrument_first_turn", "start"]
    assert record.instruments["manipulation"]["start_state_clock_s"] == record.clock[0][1]
    data = decode(fourth[0].read_bytes())
    assert list(data)[-1] == "instrument_refusal"
    assert "treatment_targets" not in data
    assert "infra_target" not in data["outcome"]
    for earlier in FIXTURES[:3]:  # earlier records stay without it
        assert "instrument_refusal" not in decode(earlier.read_bytes())


@pytest.mark.parametrize(
    "entry",
    [{}, dict.fromkeys(RETRY_FIELDS)],
    ids=["no-key", "every-key-null"],
)
def test_R02_a_retry_entry_of_version_three_needs_no_key_and_takes_any_value(entry):
    """R02: retry entries are checked by a key list rather than a section, so neither the frozen fields nor the
    fixtures (whose turns hold no retry) would see a later branch make a retry key required or typed: a version 3
    record whose retry entry holds no key, or every key null (a connection error writes no status), stays valid."""
    record = decode(FIXTURES[0].read_bytes())
    record["transcript"][0]["retries"] = [entry]
    assert validate(record) == V3


def test_c27_the_fifth_fixture_pins_whether_the_attempt_was_held_to_the_reservation_and_the_first_four_hold_neither():
    """C27 and R03: the fifth merge point added `totals.reserved_capped` and `totals.reply_cap_unheld`, both optional
    booleans after the last of the totals. Its fixture, written by the code of that merge on the record tests' fake
    clock, is a run the budget gate reserved by the reply maximum and whose model the campaign had since taken off it.
    It validates and replays to its own bytes (the parametrized tests above); the four fixtures before it hold neither
    field, and a record without them gains nothing."""
    fifth = [p for p in FIXTURES if p.name.startswith("05-")]
    assert [p.name for p in fifth] == ["05-reserved-capped.json"]
    record = load_record(fifth[0])
    assert (record.totals["reserved_capped"], record.totals["reply_cap_unheld"]) == (True, True)
    assert list(record.totals)[-2:] == ["reserved_capped", "reply_cap_unheld"]
    assert replay_record(record).totals == record.totals
    for earlier in FIXTURES[:4]:
        held = load_record(earlier)
        assert "reserved_capped" not in held.totals
        assert "reply_cap_unheld" not in held.totals
        assert replay_record(held).dumps().encode("utf-8") == earlier.read_bytes()


def test_l17_the_sixth_fixture_pins_a_declared_tool_server_call_bound_and_each_started_call_elapsed_time():
    """L17 and R03: the sixth merge point added `agent_config.tool_server_call_bound_s`, which a study that declares no
    bound leaves out, with the names of the tools it reached beside it (`tool_server_tools`), and the optional
    `elapsed_s` of a tool call that started. Its fixture, written by the code of that merge on the record tests' fake
    clock, declares a bound of 60 s over two tools: a code-like `echo`, which the bound does not reach, and a tool
    server's `search`. It holds a call that took 10 s, a call to the tool server that outlasted the bound and failed
    as `knowledge` infrastructure, and a call answered as skipped, which has no elapsed time. It validates and replays
    to its own bytes (the parametrized tests above); the five fixtures before it hold none of these, and a record
    without them gains nothing. (The bound was first merged as `tool_call_bound_s`, capping every call, and renamed
    before any release.)"""
    sixth = [p for p in FIXTURES if p.name.startswith("06-")]
    assert [p.name for p in sixth] == ["06-tool-call-bound.json"]
    record = load_record(sixth[0])
    assert record.agent_config["tool_server_call_bound_s"] == 60.0
    assert list(record.agent_config)[-3:] == ["tool_server_call_bound_s", "terminal_tools", "tool_server_tools"]
    assert record.agent_config["tool_server_tools"] == ["search"]  # the bound did not reach `echo`
    assert "tool_call_bound_s" not in record.agent_config
    assert [(c["status"], c.get("elapsed_s")) for c in record.tool_calls] == [
        ("ok", 10.0),
        ("failed", 60.0),
        ("skipped", None),
    ]
    assert "elapsed_s" not in record.tool_calls[2]
    assert (record.outcome["name"], record.outcome["infra_kind"]) == ("infrastructure", "knowledge")
    assert "within 60 s" in record.outcome["detail"]
    assert replay_record(record).dumps().encode("utf-8") == sixth[0].read_bytes()
    for earlier in FIXTURES[:5]:
        held = load_record(earlier)
        assert "tool_server_call_bound_s" not in held.agent_config
        assert "tool_server_tools" not in held.agent_config
        assert all("elapsed_s" not in call for call in held.tool_calls)
        assert replay_record(held).dumps().encode("utf-8") == earlier.read_bytes()


def test_o55_the_seventh_fixture_pins_each_code_cells_exec_check_and_a_call_without_one():
    """O55 and R03: the seventh merge point added the optional `exec_check` of a tool call, what a code tool verified of
    the exec that ran the call's program. Its fixture, written by the code of that merge on the record tests' fake
    clock, holds a code tool's three calls, a verified success that printed nothing, a verified failure with its exit
    status and a cell its time limit ended, with no completion record (nothing known, no nonce matched), and a call of
    another tool, which has none. It validates and replays to its own bytes (the parametrized tests above); the six
    fixtures before it hold none, and a record without it gains nothing."""
    seventh = [p for p in FIXTURES if p.name.startswith("07-")]
    assert [p.name for p in seventh] == ["07-exec-check.json"]
    record = load_record(seventh[0])
    assert [(c["name"], c["status"], c.get("exec_check")) for c in record.tool_calls] == [
        ("python", "ok", {"source_whole": True, "exit_status": 0, "nonce_matched": True}),
        ("python", "error", {"source_whole": True, "exit_status": 1, "nonce_matched": True}),
        ("python", "error", {"source_whole": None, "exit_status": None, "nonce_matched": False}),
        ("echo", "ok", None),
    ]
    assert "exec_check" not in record.tool_calls[3]
    assert list(record.tool_calls[0])[-2:] == ["elapsed_s", "exec_check"]
    assert replay_record(record).dumps().encode("utf-8") == seventh[0].read_bytes()
    for earlier in FIXTURES[:6]:
        held = load_record(earlier)
        assert all("exec_check" not in call for call in held.tool_calls)
        assert replay_record(held).dumps().encode("utf-8") == earlier.read_bytes()


def test_o60_the_eighth_fixture_pins_a_mount_guard_snapshot_and_the_seven_before_it_hold_none():
    """O60 and R03: the eighth merge point added the `mount_guard` instrument of a mount run on an HPC node, an entry
    of `instruments` (an object under a lower-case namespace, as every instrument's), so no field of the schema
    changes. Its fixture, written by the code of that merge, is the seventh's record with the snapshot of a clean run's
    watcher log put in by the record's own API: it validates and replays to its own bytes (the parametrized tests
    above), the record's redaction leaves its counts as they are (none is under a key it takes for a secret's), and
    the judge reads it as clean. The seven fixtures before it hold none."""
    from expcore.mountguard import NAMESPACE, judge

    eighth = [p for p in FIXTURES if p.name.startswith("08-")]
    assert [p.name for p in eighth] == ["08-mount-guard.json"]
    record = load_record(eighth[0])
    snapshot = record.instruments[NAMESPACE]
    assert snapshot["accesses"] == {"token_file": 0, "token_dir": 0}
    assert judge(record, "cond").verdict == "clean"
    assert record.redacted_paths == load_record(FIXTURES[6]).redacted_paths
    assert replay_record(record).dumps().encode("utf-8") == eighth[0].read_bytes()
    for earlier in FIXTURES[:7]:
        assert NAMESPACE not in load_record(earlier).instruments


def test_o56_the_ninth_fixture_pins_a_process_visibility_snapshot_and_the_eight_before_it_hold_none():
    """O56 and R03: the ninth merge point added the `process_visibility` instrument of a run on an HPC node, another
    entry of `instruments`, so no field of the schema changes. Its fixture is the eighth's record with a clean run's
    snapshot put in by the record's own API: it validates and replays to its own bytes (the parametrized tests above),
    the redaction leaves it as it is, and the judge reads it as clean. The eight fixtures before it hold none."""
    from expcore.visibility import NAMESPACE, judge

    ninth = [p for p in FIXTURES if p.name.startswith("09-")]
    assert [p.name for p in ninth] == ["09-process-visibility.json"]
    record = load_record(ninth[0])
    assert record.instruments[NAMESPACE]["memory"] == "within"
    assert judge(record, "cond").verdict == "clean"
    assert record.redacted_paths == load_record(FIXTURES[7]).redacted_paths
    assert replay_record(record).dumps().encode("utf-8") == ninth[0].read_bytes()
    for earlier in FIXTURES[:8]:
        assert NAMESPACE not in load_record(earlier).instruments


def test_o72_the_tenth_fixture_pins_a_cell_that_ran_and_a_run_the_end_of_cell_sweep_ended():
    """O72 and R03: the tenth merge point adds no field. Its fixture, written by the code of that merge through the real
    agent loop over the code tool and a Docker sandbox on the fake host, is the case a study's post-check reads: a cell
    whose exec returned normally (its exit status, its output and its completion record on the call), then a sweep that
    could not end a worker the cell left. The cell's call is that result, whole; the attempt's outcome is the run's
    ending, infrastructure of kind `cell_unkillable` whose detail names the end-of-cell sweep and the cell it followed,
    and the agent's next call is the one the run refused. It validates and replays to its own bytes (the parametrized
    tests above)."""
    tenth = [p for p in FIXTURES if p.name.startswith("10-")]
    assert [p.name for p in tenth] == ["10-sweep-survivor.json"]
    record = load_record(tenth[0])
    cell, refused = record.tool_calls
    assert (cell["name"], cell["status"], cell["text"], cell["error_class"]) == (
        "python",
        "ok",
        "worker started\n",
        None,
    )
    assert cell["exec_check"] == {"source_whole": True, "exit_status": 0, "nonce_matched": True}
    assert (refused["status"], refused["detail"]) == ("failed", "infrastructure: cell_unkillable")
    assert "exec_check" not in refused
    assert (record.outcome["name"], record.outcome["infra_kind"]) == ("infrastructure", "cell_unkillable")
    assert "end-of-cell sweep after cell 1" in record.outcome["detail"]
    assert "deadline" not in record.outcome["detail"]
    assert replay_record(record).dumps().encode("utf-8") == tenth[0].read_bytes()


def test_o72_the_eleventh_fixture_pins_a_cell_that_hit_its_deadline_and_a_run_that_deadline_ended():
    """O72 and R03: the eleventh merge point adds no field. Its fixture, written by the code of that merge through the
    real agent loop over the code tool and a Docker sandbox on the fake host, is the other case a study's post-check
    reads: a cell that hit its own deadline, whose kill could not end a process of it. The cell's call is what it did,
    a timeout of a call that ran (its kept output, the killed exec's check), never one the loop skipped; the run's
    ending is the outcome's, infrastructure of kind `cell_unkillable` whose detail names that cell's deadline, with the
    agent's next call the one the run refused, as in the tenth. It validates and replays to its own bytes (the
    parametrized tests above)."""
    eleventh = [p for p in FIXTURES if p.name.startswith("11-")]
    assert [p.name for p in eleventh] == ["11-deadline-unkillable.json"]
    record = load_record(eleventh[0])
    cell, refused = record.tool_calls
    assert (cell["name"], cell["status"], cell["error_class"], cell["detail"]) == ("python", "error", "timeout", "")
    assert cell["text"] == "timeout: partial output\nthe code did not finish within the time limit and was stopped"
    assert cell["exec_check"] == {"source_whole": None, "exit_status": None, "nonce_matched": False}
    assert (refused["status"], refused["error_class"], refused["detail"]) == (
        "failed",
        "skipped",
        "infrastructure: cell_unkillable",
    )
    assert "exec_check" not in refused
    assert (record.outcome["name"], record.outcome["infra_kind"]) == ("infrastructure", "cell_unkillable")
    assert "cell 1's deadline (survived_kill)" in record.outcome["detail"]
    assert "sweep" not in record.outcome["detail"]
    assert replay_record(record).dumps().encode("utf-8") == eleventh[0].read_bytes()


def test_c41_the_twelfth_fixture_pins_the_lease_an_attempt_ran_on_and_the_eleven_before_it_hold_none():
    """C41 and R03: the twelfth merge point adds one optional field to the record, `lease_id`: the fencing token of the
    lease a run was taken on (`campaign.run_lease`), whole numbers from 1, absent for an attempt that ran on none. Its
    fixture is the fifth's record with lease 3 written by the code of that merge; it validates and replays to its own
    bytes (the parametrized tests above), the replay serving the lease back as it serves the instruments' output. None
    of the eleven before it holds the key, and none is filled in with one."""
    twelfth = [p for p in FIXTURES if p.name.startswith("12-")]
    assert [p.name for p in twelfth] == ["12-lease-id.json"]
    record = load_record(twelfth[0])
    assert record.lease_id == 3
    assert list(json.loads(twelfth[0].read_text(encoding="utf-8")))[-1] == "lease_id"
    assert all("lease_id" not in json.loads(p.read_text(encoding="utf-8")) for p in FIXTURES if p != twelfth[0])
    fifth = load_record(DIRECTORY / "05-reserved-capped.json")
    assert dataclasses.replace(record, lease_id=None) == fifth
    assert replay_record(record).lease_id == 3


def test_f02_the_thirteenth_fixture_pins_the_deployment_a_turn_names_and_the_twelve_before_it_hold_none():
    """B20 and R03: the thirteenth merge point adds one optional field to a turn, `deployment_id`: the deployment a
    front named in the reply's header, the last field of the turn, absent for a turn whose reply named none. Its fixture
    is the fifth's record with a name on its second turn, written by the code of that merge; it validates and replays
    to its own bytes (the parametrized tests above). None of the twelve before it holds the key, and none is filled in
    with one."""
    thirteenth = [p for p in FIXTURES if p.name.startswith("13-")]
    assert [p.name for p in thirteenth] == ["13-deployment-id.json"]
    record = load_record(thirteenth[0])
    assert ["deployment_id" in turn for turn in record.transcript] == [False, True]
    assert list(record.transcript[1])[-1] == "deployment_id"
    earlier = [json.loads(p.read_text(encoding="utf-8")) for p in FIXTURES if p != thirteenth[0]]
    assert all("deployment_id" not in turn for body in earlier for turn in body["transcript"])
    assert all("deployment_switched" not in body["totals"] for body in earlier)
    fifth = load_record(DIRECTORY / "05-reserved-capped.json")
    bare = [{k: v for k, v in turn.items() if k != "deployment_id"} for turn in record.transcript]
    unswitched = {k: v for k, v in record.totals.items() if k != "deployment_switched"}
    assert record.totals["deployment_switched"] is True  # a turn without the id among turns with it is one more
    assert list(record.totals)[-1] == "deployment_switched"
    assert dataclasses.replace(record, transcript=bare, totals=unswitched) == fifth
    named = [turn.get("deployment_id") for turn in replay_record(record).transcript]
    assert named == [None, record.transcript[1]["deployment_id"]]


def test_l18_the_fourteenth_fixture_pins_a_declared_code_cell_limit_and_the_thirteen_before_it_hold_none():
    """L18 and R03: the fourteenth merge point adds `agent_config.code_cell_bound_s`, the study's optional wall limit on
    one code cell, which a study that declares none leaves out, with the names of the tools it reached beside it
    (`code_cell_tools`). Its fixture, written by the code of that merge on the record tests' fake clock, declares a
    limit of 60 s over a code tool and another tool: the code cell ran past it and was killed there, which is the code
    tool's timeout result of 60 s, and the agent's next call, to the other tool, was answered and the run finished. It
    validates and replays to its own bytes (the parametrized tests above); none of the thirteen before it holds either
    key, and none is filled in with one."""
    fourteenth = [p for p in FIXTURES if p.name.startswith("14-")]
    assert [p.name for p in fourteenth] == ["14-code-cell-bound.json"]
    record = load_record(fourteenth[0])
    assert record.agent_config["code_cell_bound_s"] == 60.0
    assert list(record.agent_config)[-3:] == ["code_cell_bound_s", "terminal_tools", "code_cell_tools"]
    assert record.agent_config["code_cell_tools"] == ["python"]  # the limit did not reach `echo`
    assert [(c["name"], c["status"], c["error_class"], c["elapsed_s"]) for c in record.tool_calls] == [
        ("python", "error", "timeout", 60.0),
        ("echo", "ok", None, 0.0),
    ]
    assert "ran past its 60 s limit and was killed" in record.tool_calls[0]["text"]
    assert (record.outcome["name"], record.outcome["infra_kind"]) == ("finished", None)
    assert replay_record(record).dumps().encode("utf-8") == fourteenth[0].read_bytes()
    for earlier in FIXTURES[:13]:
        held = load_record(earlier)
        assert "code_cell_bound_s" not in held.agent_config
        assert "code_cell_tools" not in held.agent_config
        assert replay_record(held).dumps().encode("utf-8") == earlier.read_bytes()


def test_o97_the_fifteenth_fixture_pins_a_cell_deadline_of_a_restored_mount_and_the_fourteen_before_it_hold_none():
    """O97 and R03: the fifteenth merge point adds the optional `cell_deadline` of a tool call, what a code tool says of
    a cell whose process outlived its kill at the cell's deadline. Its fixture, written by the code of that merge on the
    record tests' fake clock, holds a code tool's call whose cell was blocked on a file of the provider the study held
    down, freed by the abort of its mount and restored, with the deadline as a restored mount leaves it (its steps, the
    survivor read before the abort, the verdict that made it the agent's), and a call of another tool, which has none.
    It validates and replays to its own bytes (the parametrized tests above); none of the fourteen before it holds the
    field, and none is filled in with one."""
    fifteenth = [p for p in FIXTURES if p.name.startswith("15-")]
    assert [p.name for p in fifteenth] == ["15-cell-deadline.json"]
    record = load_record(fifteenth[0])
    cell, other = record.tool_calls
    assert list(cell)[-1] == "cell_deadline"
    assert "cell_deadline" not in other
    held = cell["cell_deadline"]
    assert (held["outcome"], held["restore"]) == ("mount_restored", "restored")
    assert [s["step"] for s in held["steps"]] == ["kill", "survived", "abort", "ended", "restored"]
    assert held["attribution"] == {
        "verdict": "agent",
        "why": "blocked_on_held_down_holder",
        "target": "providers[1]",
        "space_holder": "providers[1]",
    }
    waits = held["survivors"][0]["tasks"][0]["waits_on"][0]
    assert (waits["mount"], waits["fd"]) == ("data", 3)
    assert "blocking" not in held["survivors"][0]["tasks"][0]  # what the verdict read, never what the record keeps
    assert (record.outcome["name"], record.outcome["infra_kind"]) == ("finished", None)
    assert replay_record(record).dumps().encode("utf-8") == fifteenth[0].read_bytes()
    for earlier in FIXTURES[:14]:
        held = load_record(earlier)
        assert all("cell_deadline" not in call for call in held.tool_calls)
        assert replay_record(held).dumps().encode("utf-8") == earlier.read_bytes()


def test_b21_the_sixteenth_fixture_pins_a_declared_model_request_bound_and_the_fifteen_before_it_hold_none():
    """B21 and R03: the sixteenth merge point adds `agent_config.model_request_bound_s`, the study's optional bound on
    one model request, which a study that declares none leaves out, with no list beside it. Its fixture, written by the
    code of that merge through the core's OpenAI-compatible adapter against a fake client, on the record tests' fake
    clock, declares a bound of 2 s: one turn and one tool call were answered, the next request was taken and never
    answered, and the bound gave it up after 2 s on the clock, as `endpoint` infrastructure and the route's abandoned
    request of reason `request_bound`. It validates and replays to its own bytes (the parametrized tests above); none of
    the fifteen before it holds the key, and none is filled in with one."""
    sixteenth = [p for p in FIXTURES if p.name.startswith("16-")]
    assert [p.name for p in sixteenth] == ["16-model-request-bound.json"]
    record = load_record(sixteenth[0])
    assert record.agent_config["model_request_bound_s"] == 2.0
    assert list(record.agent_config)[-2:] == ["model_request_bound_s", "terminal_tools"]
    assert (record.outcome["name"], record.outcome["infra_kind"]) == ("infrastructure", "endpoint")
    failed = record.failed_request
    assert (failed["kind"], failed["infra_kind"]) == ("infra", "endpoint")
    assert failed["detail"] == "the model endpoint did not answer a request within 2 s; not resent"
    assert record.route["abandoned_request"]["reason"] == "request_bound"
    assert record.clock[-2:] == [["before_model", 1000.0], ["end", 1002.0]]
    assert record.totals["usage_incomplete"] is True
    assert replay_record(record).dumps().encode("utf-8") == sixteenth[0].read_bytes()
    for earlier in FIXTURES[:15]:
        held = load_record(earlier)
        assert "model_request_bound_s" not in held.agent_config
        assert replay_record(held).dumps().encode("utf-8") == earlier.read_bytes()
