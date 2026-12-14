"""`Sandbox.fetch` on the Apptainer backend: one file the agent left under /tmp (the run's `tmp/`), or under /work
outside /work/output (the run's `work/`, or its ext3 image), copied out after the collection by the collection's own
rules (`copyout`) and recorded in `fetched.jsonl`."""

import hashlib
import json
import os
import threading
from pathlib import Path

import pytest
from apptainer_support import LIMITS, TOKEN, make_settings, make_spec, start
from fake_node import FakeNode
from sandbox_support import after_first, is_listing

from expcore.errors import InfraError
from expcore_onedata.sandbox import copyout
from expcore_onedata.sandbox import fetch as FETCH
from expcore_onedata.sandbox.api import FileFetch
from expcore_onedata.sandbox.apptainer import workdisk
from expcore_onedata.sandbox.hostops import CmdResult

CONTENT = b'{"answer": 42}\n'


@pytest.fixture
def node() -> FakeNode:
    return FakeNode()


def records(base: Path) -> list[dict]:
    return [json.loads(line) for line in (base / FETCH.RECORD).read_text(encoding="utf-8").splitlines()]


def outcome(base: Path) -> str:
    return records(base)[-1]["outcome"]


def helper_ops(node: FakeNode) -> list[str]:
    """The copy helper's operations the image's execs ran, in order."""
    return [
        done.command[5] for done in node.execs if done.command[1:5] == ["-I", "-B", "-c", workdisk.wrapper_source()]
    ]


@pytest.mark.parametrize(("path", "where"), [("/tmp/scratch/result.json", "tmp"), ("/work/notes/result.json", "work")])
def test_a_file_under_tmp_or_under_work_outside_the_output_is_copied_with_its_hash_recorded(
    node, tmp_path, path, where
):
    """O99: A file of the run's `tmp/` (every cell's /tmp) or `work/` is copied to `base/<tmp|work>/<path>`, byte for
    byte, and recorded with its bytes and sha256."""
    box = start(node, make_settings(tmp_path))
    try:
        rel = path.split("/", 2)[2]
        source = box.dir / where / rel
        source.parent.mkdir(parents=True)
        source.write_bytes(CONTENT)
        box.collect(tmp_path / "evidence", ["output"])
        base = tmp_path / "fetched"
        got = box.fetch(path, base)
        assert got == base / where / rel
        assert got.read_bytes() == CONTENT
        assert records(base) == [
            {"path": path, "outcome": "copied", "bytes": len(CONTENT), "sha256": hashlib.sha256(CONTENT).hexdigest()}
        ]
    finally:
        box.stop()


def test_a_file_of_the_work_image_is_copied_out_through_the_collection_s_execs(node, tmp_path):
    """With `work_disk = "image"`, /work is read through the copy helper in execs of the image, as the collection reads
    it: listed once and checked, then exactly what was listed copied, and the staging directory removed."""
    box = start(node, make_settings(tmp_path, work_disk="image"))
    try:

        def leave(cell):
            (cell.work_dir() / "notes").mkdir()
            (cell.work_dir() / "notes" / "result.json").write_bytes(CONTENT)
            return CmdResult(0, "")

        node.cell_handler = leave
        box.exec("leave()", 30)
        box.collect(tmp_path / "evidence", ["output"])
        before = len(helper_ops(node))
        base = tmp_path / "fetched"
        got = box.fetch("/work/notes/result.json", base)
        assert got == base / "work" / "notes" / "result.json"
        assert got.read_bytes() == CONTENT
        assert helper_ops(node)[before:] == ["list", "copy"]
        assert not (box.dir / "export").exists()
    finally:
        box.stop()


def test_a_directory_of_the_work_image_is_refused_before_anything_of_it_is_copied(node, tmp_path):
    box = start(node, make_settings(tmp_path, work_disk="image"))
    try:

        def leave(cell):
            (cell.work_dir() / "notes").mkdir()
            (cell.work_dir() / "notes" / "result.json").write_bytes(CONTENT)
            return CmdResult(0, "")

        node.cell_handler = leave
        box.exec("leave()", 30)
        box.collect(tmp_path / "evidence", ["output"])
        before = len(helper_ops(node))
        base = tmp_path / "fetched"
        assert box.fetch("/work/notes", base) is None
        assert outcome(base) == f"refused:{FETCH.DIRECTORY}"
        assert helper_ops(node)[before:] == ["list"]
        assert not (base / "work" / "notes").exists()
    finally:
        box.stop()


def _link(tmp: Path) -> None:
    (tmp / "result.json").symlink_to(tmp.parent / "work")


def _fifo(tmp: Path) -> None:
    os.mkfifo(tmp / "result.json")


def _hard_link(tmp: Path) -> None:
    (tmp / "other.json").write_bytes(CONTENT)
    os.link(tmp / "other.json", tmp / "result.json")


def _too_big(tmp: Path) -> None:
    with open(tmp / "result.json", "wb") as handle:
        handle.truncate(LIMITS.tmp_bytes + 1)


@pytest.mark.parametrize(
    ("make", "what"),
    [
        (_link, "symbolic link"),
        (_fifo, "FIFO"),
        (_hard_link, copyout.OUTSIDE_LINK),
        (_too_big, copyout.TOO_BIG),
    ],
)
def test_what_cannot_be_copied_safely_from_tmp_is_none_with_why_recorded(node, tmp_path, make, what):
    box = start(node, make_settings(tmp_path))
    try:
        make(box.dir / "tmp")
        box.collect(tmp_path / "evidence")
        base = tmp_path / "fetched"
        assert box.fetch("/tmp/result.json", base) is None
        assert outcome(base) == f"refused:{what}"
        assert not (base / "tmp" / "result.json").exists()
        assert box.keep_evidence is False
    finally:
        box.stop()


def test_before_the_collection_and_after_the_stop_a_fetch_is_none(node, tmp_path):
    box = start(node, make_settings(tmp_path))
    (box.dir / "tmp" / "result.json").write_bytes(CONTENT)
    base = tmp_path / "fetched"
    try:
        assert box.fetch("/tmp/result.json", base) is None
        assert outcome(base) == f"refused:{FETCH.NOT_COLLECTED}"
        box.collect(tmp_path / "evidence")
    finally:
        box.stop()
    assert box.fetch("/tmp/result.json", base) is None
    assert outcome(base) == f"refused:{FETCH.STOPPED}"
    assert not (base / "tmp").exists()


def test_a_copy_that_holds_the_token_is_removed_and_none(node, tmp_path):
    box = start(node, make_settings(tmp_path), make_spec("via-gate"))
    try:
        (box.dir / "tmp" / "result.json").write_bytes(b"prefix " + TOKEN.encode() + b" suffix\n")
        box.collect(tmp_path / "evidence")
        base = tmp_path / "fetched"
        assert box.fetch("/tmp/result.json", base) is None
        assert not (base / "tmp" / "result.json").exists()
        assert outcome(base) == "refused:it holds the data-path token"
        assert TOKEN not in (base / FETCH.RECORD).read_text(encoding="utf-8")
    finally:
        box.stop()


def test_the_apptainer_sandbox_declares_fetch(node, tmp_path):
    box = start(node, make_settings(tmp_path))
    try:
        assert isinstance(box, FileFetch)
    finally:
        box.stop()


def test_a_failed_copy_is_the_harness_s_failure_and_keeps_the_run(node, tmp_path, monkeypatch):
    box = start(node, make_settings(tmp_path))
    try:
        (box.dir / "tmp" / "result.json").write_bytes(CONTENT)
        box.collect(tmp_path / "evidence")

        def mismatch(*args, **kwargs):
            raise copyout.CopyMismatch("a copy out of the sandbox is not what was listed")

        monkeypatch.setattr(FETCH, "_copy", mismatch)
        base = tmp_path / "fetched"
        with pytest.raises(InfraError) as failed:
            box.fetch("/tmp/result.json", base)
        assert failed.value.kind == "output_collection"
        assert outcome(base).startswith("failed:CopyMismatch")
        assert box.keep_evidence is True
    finally:
        box.keep_evidence = False
        box.stop()


def test_an_object_changed_after_its_listing_is_never_copied(node, tmp_path):
    """The copy takes exactly the regular file the one listing showed: another object at that name by the time of the
    copy fails the fetch as the harness's, and nothing is handed on."""
    box = start(node, make_settings(tmp_path))
    try:
        tmp = box.dir / "tmp"
        (tmp / "result.json").write_bytes(CONTENT)
        box.collect(tmp_path / "evidence")

        def swap():
            (tmp / "other.json").write_bytes(CONTENT.upper())  # another inode (made while the first lives), same size
            os.replace(tmp / "other.json", tmp / "result.json")

        after_first(node, is_listing, swap)
        base = tmp_path / "fetched"
        with pytest.raises(InfraError) as failed:
            box.fetch("/tmp/result.json", base)
        assert failed.value.kind == "output_collection"
        assert not (base / "tmp" / "result.json").exists()
    finally:
        box.keep_evidence = False
        box.stop()


def test_no_cell_begins_while_a_fetch_runs_and_a_fetch_while_one_runs_is_refused(node, tmp_path):
    """A cell asked for while a fetch lists the file begins only after the fetch returns; a fetch asked for while a cell
    runs, even one after a collection that ended meanwhile, is refused."""
    box = start(node, make_settings(tmp_path))
    try:
        (box.dir / "tmp" / "result.json").write_bytes(CONTENT)
        box.collect(tmp_path / "evidence")
        base = tmp_path / "fetched"
        ran: list[bool] = []  # whether the fetch had recorded its copy, its last step, when the cell began
        seen: list[object] = []

        def cell_handler(cell):
            ran.append((base / FETCH.RECORD).exists() and outcome(base) == "copied")
            box._collected = True  # a collection that ended while this cell ran
            seen.append(box.fetch("/tmp/result.json", tmp_path / "during"))
            return CmdResult(0, "")

        node.cell_handler = cell_handler
        cell = threading.Thread(target=box.exec, args=("print(1)", 30))
        after_first(node, is_listing, cell.start)
        got = box.fetch("/tmp/result.json", base)
        cell.join(30)
        assert got == base / "tmp" / "result.json"
        assert ran == [True]
        assert seen == [None]
        assert outcome(tmp_path / "during") == f"refused:{FETCH.NOT_COLLECTED}"
        assert box.fetch("/tmp/result.json", tmp_path / "again") is None
    finally:
        box.stop()


def test_a_cell_that_runs_after_the_quiesce_and_ends_before_the_collection_voids_it(node, tmp_path):
    """A cell that begins after the collection stopped the agent and ends before the collection does leaves the
    collection void for a fetch."""
    box = start(node, make_settings(tmp_path))
    try:
        (box.dir / "tmp" / "result.json").write_bytes(CONTENT)
        copy_out = box.collection.run

        def then_a_cell(dest, outputs):
            result = copy_out(dest, outputs)
            box.exec("print(1)", 30)
            return result

        box.collection.run = then_a_cell
        box.collect(tmp_path / "evidence")
        base = tmp_path / "fetched"
        assert box.fetch("/tmp/result.json", base) is None
        assert outcome(base) == f"refused:{FETCH.NOT_COLLECTED}"
    finally:
        box.stop()


def test_a_collection_that_ends_while_another_runs_leaves_a_fetch_refused_until_the_last_ends(node, tmp_path):
    box = start(node, make_settings(tmp_path))
    try:
        (box.dir / "tmp" / "result.json").write_bytes(CONTENT)
        copy_out = box.collection.run
        seen: list[object] = []

        def overlapped(dest, outputs):
            result = copy_out(dest, outputs)
            if not seen:
                seen.append("outer")
                box.collect(tmp_path / "inner-evidence")  # begins and ends while this one runs
                seen.append(box.fetch("/tmp/result.json", tmp_path / "during"))
            return result

        box.collection.run = overlapped
        box.collect(tmp_path / "evidence")
        assert seen == ["outer", None]
        assert outcome(tmp_path / "during") == f"refused:{FETCH.NOT_COLLECTED}"
        base = tmp_path / "fetched"
        assert box.fetch("/tmp/result.json", base) == base / "tmp" / "result.json"
    finally:
        box.stop()


def test_a_file_another_put_at_the_destination_is_never_replaced_or_removed(node, tmp_path, monkeypatch):
    """With `work_disk = "image"` the copy is staged, then placed: a file another fetch put at the destination after
    this fetch checked it is never replaced by the placing, nor removed when this fetch fails."""
    box = start(node, make_settings(tmp_path, work_disk="image"))
    try:

        def leave(cell):
            (cell.work_dir() / "notes").mkdir()
            (cell.work_dir() / "notes" / "result.json").write_bytes(CONTENT)
            return CmdResult(0, "")

        node.cell_handler = leave
        box.exec("leave()", 30)
        box.collect(tmp_path / "evidence", ["output"])
        base = tmp_path / "fetched"
        theirs = base / "work" / "notes" / "result.json"
        helper = workdisk.ImageCopyHost.copy_helper

        def another_first(host, operation, request, timeout_s):
            if operation == "copy" and not theirs.exists():
                theirs.write_bytes(b"another fetch's copy\n")
            return helper(host, operation, request, timeout_s)

        monkeypatch.setattr(workdisk.ImageCopyHost, "copy_helper", another_first)
        with pytest.raises(InfraError) as failed:
            box.fetch("/work/notes/result.json", base)
        assert failed.value.kind == "output_collection"
        assert theirs.read_bytes() == b"another fetch's copy\n"
        assert not (box.dir / "export").exists()
    finally:
        box.keep_evidence = False
        box.stop()


def test_an_absent_file_of_the_work_image_makes_nothing_under_the_base(node, tmp_path):
    box = start(node, make_settings(tmp_path, work_disk="image"))
    try:
        box.collect(tmp_path / "evidence", ["output"])
        base = tmp_path / "fetched"
        assert box.fetch("/work/notes/missing.json", base) is None
        assert outcome(base) == "absent"
        assert sorted(p.name for p in base.iterdir()) == [FETCH.RECORD]
        assert not (box.dir / "export").exists()
    finally:
        box.stop()
