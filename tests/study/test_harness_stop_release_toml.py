"""A model stopped by harness errors in a campaign.toml study is released by the line its stop's message names (#587).

`campaign.toml` sets no release file, so the study pipeline gives every campaign it builds one in the study's output
directory. The test is the whole path: a copy of the example whose tool raises on valid input (a harness defect), a
`run` that stops each model after three errors, the fix and a new stamp, the line the stop's message names written into
the file it names, and a `run` that dispatches the models' runs and finishes them.
"""

import json
import re
import sqlite3
from pathlib import Path

from study_support import HEAD, clean_environment, make_copy

from expcore.provenance.codestamp import write_stamp
from expcore.study.config import load_study
from expcore.study.pipeline import run_study

__all__ = ["clean_environment"]  # a fixture the tests below use, imported from the support module

AFTER_LOOKUP = '    topic = arguments.get("topic")\n'
DEFECT = '    raise RuntimeError("the tool code has a bug")\n'
# What the stop's message says: the line to write and the file it goes in, as a study author would read them.
MESSAGE = re.compile(r"write the line '(?P<line>[^']+)' in the harness stop's release file, (?P<file>\S+) in ")


def defective_copy(base: Path) -> Path:
    """A stamped copy of the example whose lookup tool raises an exception on every call (valid input included)."""
    copy = make_copy(base, "defective")
    plugin = copy / "plugin.py"
    text = plugin.read_text(encoding="utf-8")
    assert text.count(AFTER_LOOKUP) == 1, "the lookup's first statement after its wait is the one this test replaces"
    plugin.write_text(text.replace(AFTER_LOOKUP, DEFECT + AFTER_LOOKUP), encoding="utf-8")
    write_stamp(copy, HEAD, load_study(copy).scope)
    return copy


def fix(root: Path) -> None:
    """Remove the defect and stamp the copy again, as the study's author does after the fix."""
    plugin = root / "plugin.py"
    plugin.write_text(plugin.read_text(encoding="utf-8").replace(DEFECT, ""), encoding="utf-8")
    write_stamp(root, HEAD, load_study(root).scope)


def runs_by_model(root: Path) -> dict[str, dict[str, int]]:
    """The planned runs of each model by status."""
    connection = sqlite3.connect(root / "out" / "state.sqlite")
    try:
        found: dict[str, dict[str, int]] = {}
        for factors, status in connection.execute("SELECT factors, status FROM runs"):
            by_status = found.setdefault(json.loads(factors)["model"], {})
            by_status[status] = by_status.get(status, 0) + 1
        return found
    finally:
        connection.close()


def test_a_model_stopped_by_harness_errors_is_released_by_the_line_its_stop_names(tmp_path, clean_environment):
    """#587: the stop's message names the file and the line; written there after the fix, the line ends the stop and
    the model's runs are dispatched and finish. Before it, nothing could end the stop of a campaign.toml study."""
    root = defective_copy(tmp_path)

    first = run_study(root)
    assert first.statuses.get("done", 0) == 0, first.statuses
    stops = {subject: hold for subject, hold in first.holds.items() if hold.kind == "harness_errors"}
    assert set(stops) == {"alpha-stub", "beta-stub"}, first.holds  # each model stopped on its own three errors

    fix(root)
    second = run_study(root)
    assert second.attempts == 0, "a stop that has fired holds the models' runs until its line is in the file"
    assert "pending" in second.statuses, second.statuses
    assert "done" not in second.statuses, second.statuses

    files = set()
    for subject, hold in second.holds.items():
        told = MESSAGE.search(hold.reason)
        assert told is not None, f"the stop's message names no line and no file: {hold.reason}"
        assert told["line"].startswith(f"{subject} "), told["line"]
        files.add(told["file"])
        with (root / "out" / told["file"]).open("a", encoding="utf-8") as release:
            release.write(told["line"] + "\n")
    assert len(files) == 1, f"one release file serves every stop of the campaign: {files}"

    third = run_study(root)
    assert third.attempts > 0
    assert not any(hold.kind == "harness_errors" for hold in third.holds.values()), third.holds
    assert set(third.statuses) == {"done"}, third.statuses
    assert all(set(by_status) == {"done"} for by_status in runs_by_model(root).values())
    assert not (root / "out" / files.pop()).exists(), "the lines are used once: the file goes with its last line"
