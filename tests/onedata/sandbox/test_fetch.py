"""`Sandbox.fetch` on the Docker backend: one file the agent left outside the collected outputs, copied out after the
collection by the collection's own rules (`copyout`), with the container frozen, and recorded in `fetched.jsonl`.

The agent's /tmp is the container's own tmpfs, which the host reaches through `/proc/<init>/root/tmp`: here a directory
of the test's own stands for it (`FETCH.PROC`), and the copy helper runs for real on it, as this user.
"""

import hashlib
import json
import os
from pathlib import Path

import pytest
from sandbox_support import TOKEN, after_first, fail_copies, is_copy, make_spec, start_options

from expcore.errors import InfraError
from expcore_onedata.sandbox import copyout
from expcore_onedata.sandbox import fetch as FETCH
from expcore_onedata.sandbox import teardown as TD
from expcore_onedata.sandbox.api import FileFetch
from expcore_onedata.sandbox.sandbox import DockerSandbox

CONTENT = b'{"answer": 42}\n'
SECRET = "host-only secret text"


def start(world, level="isolated"):
    return DockerSandbox.start(world.host, world.s, make_spec(world, level), **start_options(world))


@pytest.fixture
def proc(world, monkeypatch) -> Path:
    """Where the host reaches a container's root (`/proc/<pid>/root`): a directory of the test's own."""
    root = world.tmp_path / "proc"
    monkeypatch.setattr(FETCH, "PROC", root)
    return root


def agent_tmp(world, sbx, proc: Path) -> Path:
    """The agent container's /tmp as the host reaches it through its init's root."""
    pid = TD._inspect(world.host, sbx.names.agent, TD.WAITS)["pid"]
    tmp = proc / str(pid) / "root" / "tmp"
    tmp.mkdir(parents=True)
    return tmp


def collected(world, level="isolated"):
    sbx = start(world, level)
    sbx.collect(world.tmp_path / "evidence", outputs=["output"])
    return sbx


def records(base: Path) -> list[dict]:
    return [json.loads(line) for line in (base / FETCH.RECORD).read_text(encoding="utf-8").splitlines()]


def outcome(base: Path) -> str:
    return records(base)[-1]["outcome"]


def test_a_file_under_tmp_is_copied_from_the_frozen_container_with_its_bytes_and_hash_recorded(world, proc, tmp_path):
    """A file the agent wrote under /tmp is copied to `base/tmp/<path>`, byte for byte, while the agent's container is
    frozen; the record names the path asked for, the bytes and the copy's sha256. Nothing is run in the container and
    `docker cp` is never used."""
    sbx = collected(world)
    try:
        tmp = agent_tmp(world, sbx, proc)
        (tmp / "scratch").mkdir()
        (tmp / "scratch" / "result.json").write_bytes(CONTENT)
        before = len(world.host.calls)
        base = tmp_path / "fetched"
        got = sbx.fetch("/tmp/scratch/result.json", base)
        assert got == base / "tmp" / "scratch" / "result.json"
        assert got.read_bytes() == CONTENT
        assert not got.is_symlink()
        assert records(base) == [
            {
                "path": "/tmp/scratch/result.json",
                "outcome": "copied",
                "bytes": len(CONTENT),
                "sha256": hashlib.sha256(CONTENT).hexdigest(),
            }
        ]
        assert oct(os.stat(base / "tmp").st_mode & 0o777) == "0o700"
        after = world.host.calls[before:]
        assert ("paused", sbx.names.agent) in after
        assert after.index(("paused", sbx.names.agent)) < after.index(("unpaused", sbx.names.agent))
        assert not [call for call in after if call[0] == "docker" and call[1] in ("cp", "exec")]
    finally:
        sbx.stop()


def test_a_file_under_work_outside_the_output_is_copied(world, tmp_path):
    """A file under /work but outside /work/output is copied to `base/work/<path>`."""
    sbx = start(world)
    try:
        (sbx.dir / "work" / "notes").mkdir()
        (sbx.dir / "work" / "notes" / "result.json").write_bytes(CONTENT)
        sbx.collect(tmp_path / "evidence", outputs=["output"])
        base = tmp_path / "fetched"
        got = sbx.fetch("/work/notes/result.json", base)
        assert got == base / "work" / "notes" / "result.json"
        assert got.read_bytes() == CONTENT
        assert outcome(base) == "copied"
    finally:
        sbx.stop()


@pytest.mark.parametrize(
    "path",
    [
        "/work/output/result.json",
        "/work/output",
        "/etc/passwd",
        "/tmp",
        "/work",
        "tmp/result.json",
        "/tmp/../etc/passwd",
        "/tmp/./result.json",
        "/tmp//result.json",
        "/tmp/result.json/",
        "/tmp/result\0.json",
        "/tmp/" + "n" * 300,
        "/tmp/" + "/".join(["deep"] * 500),
    ],
)
def test_a_path_outside_tmp_and_work_or_not_normal_is_refused_and_recorded(world, proc, tmp_path, path):
    """Only a normal absolute path under /tmp, or under /work but not /work/output (collected already), is fetched: the
    rest is refused lexically, before anything is listed, and recorded; nothing is written but the record."""
    sbx = collected(world)
    try:
        (agent_tmp(world, sbx, proc) / "result.json").write_bytes(CONTENT)
        (sbx.dir / "work" / "output").mkdir(exist_ok=True)
        (sbx.dir / "work" / "output" / "result.json").write_bytes(CONTENT)
        base = tmp_path / "fetched"
        assert sbx.fetch(path, base) is None
        assert outcome(base).startswith("refused:")
        assert sorted(p.name for p in base.iterdir()) == [FETCH.RECORD]
    finally:
        sbx.stop()


def test_an_absent_file_is_none_and_recorded_absent(world, proc, tmp_path):
    sbx = collected(world)
    try:
        agent_tmp(world, sbx, proc)
        base = tmp_path / "fetched"
        assert sbx.fetch("/tmp/missing.json", base) is None
        assert records(base) == [{"path": "/tmp/missing.json", "outcome": "absent", "bytes": None, "sha256": None}]
        assert not (base / "tmp" / "missing.json").exists()
    finally:
        sbx.stop()


def _link(tmp: Path, outside: Path) -> None:
    (tmp / "result.json").symlink_to(outside)


def _fifo(tmp: Path, outside: Path) -> None:
    os.mkfifo(tmp / "result.json")


def _directory(tmp: Path, outside: Path) -> None:
    (tmp / "result.json").mkdir()
    (tmp / "result.json" / "inner.txt").write_bytes(CONTENT)


def _hard_link(tmp: Path, outside: Path) -> None:
    (tmp / "other.json").write_bytes(CONTENT)
    os.link(tmp / "other.json", tmp / "result.json")


def _link_on_the_way(tmp: Path, outside: Path) -> None:
    (tmp / "scratch").symlink_to(outside.parent, target_is_directory=True)


@pytest.mark.parametrize(
    ("make", "path", "what"),
    [
        (_link, "/tmp/result.json", "symbolic link"),
        (_fifo, "/tmp/result.json", "FIFO"),
        (_directory, "/tmp/result.json", FETCH.DIRECTORY),
        (_hard_link, "/tmp/result.json", copyout.OUTSIDE_LINK),
        (_link_on_the_way, "/tmp/scratch/private.txt", "symbolic link"),
    ],
)
def test_what_cannot_be_copied_safely_is_none_and_recorded_with_why_and_nothing_is_copied(
    world, proc, tmp_path, make, path, what
):
    """A link (as the file or on its way), a FIFO, a directory or a file with another link is the agent's doing: the
    fetch returns None, never raises, records why, copies nothing and never reads through a link."""
    outside = tmp_path / "outside" / "private.txt"
    outside.parent.mkdir()
    outside.write_text(SECRET, encoding="utf-8")
    sbx = collected(world)
    try:
        make(agent_tmp(world, sbx, proc), outside)
        base = tmp_path / "fetched"
        assert sbx.fetch(path, base) is None
        assert outcome(base) == f"refused:{what}"
        assert not (base / "tmp").exists() or not any(p.is_file() for p in (base / "tmp").rglob("*"))
        assert SECRET not in (base / FETCH.RECORD).read_text(encoding="utf-8")
        assert sbx.keep_evidence is False
    finally:
        sbx.stop()


def test_a_file_bigger_than_the_tmpfs_is_refused_before_it_is_copied(world, proc, tmp_path):
    """A (sparse) file of more bytes than /tmp holds is refused from the listing, never read."""
    sbx = collected(world)
    try:
        with open(agent_tmp(world, sbx, proc) / "result.json", "wb") as handle:
            handle.truncate(world.s.limits.tmp_bytes + 1)
        base = tmp_path / "fetched"
        assert sbx.fetch("/tmp/result.json", base) is None
        assert outcome(base) == f"refused:{copyout.TOO_BIG}"
        assert not (base / "tmp" / "result.json").exists()
    finally:
        sbx.stop()


def test_a_base_with_a_linked_directory_on_the_way_is_refused_and_nothing_written_through_it(world, proc, tmp_path):
    sbx = collected(world)
    try:
        (agent_tmp(world, sbx, proc) / "result.json").write_bytes(CONTENT)
        elsewhere = tmp_path / "elsewhere"
        elsewhere.mkdir()
        base = tmp_path / "fetched"
        base.mkdir()
        (base / "tmp").symlink_to(elsewhere, target_is_directory=True)
        assert sbx.fetch("/tmp/result.json", base) is None
        assert outcome(base).startswith("refused:")
        assert list(elsewhere.iterdir()) == []
    finally:
        sbx.stop()


def test_a_second_fetch_of_the_same_path_is_refused_and_the_first_copy_kept(world, proc, tmp_path):
    sbx = collected(world)
    try:
        (agent_tmp(world, sbx, proc) / "result.json").write_bytes(CONTENT)
        base = tmp_path / "fetched"
        first = sbx.fetch("/tmp/result.json", base)
        assert sbx.fetch("/tmp/result.json", base) is None
        assert [r["outcome"].split(":")[0] for r in records(base)] == ["copied", "refused"]
        assert first.read_bytes() == CONTENT
    finally:
        sbx.stop()


def test_before_the_collection_after_a_cell_since_and_after_the_stop_a_fetch_is_none(world, proc, tmp_path):
    """Only between a collection and the stop: before it, after a cell that ran since, and after the stop, None."""
    sbx = start(world)
    (agent_tmp(world, sbx, proc) / "result.json").write_bytes(CONTENT)
    base = tmp_path / "fetched"
    try:
        assert sbx.fetch("/tmp/result.json", base) is None
        assert outcome(base) == f"refused:{FETCH.NOT_COLLECTED}"
        sbx.collect(tmp_path / "evidence")
        sbx.exec("print('again')", 30)
        assert sbx.fetch("/tmp/result.json", base) is None
        assert outcome(base) == f"refused:{FETCH.NOT_COLLECTED}"
    finally:
        sbx.stop()
    assert sbx.fetch("/tmp/result.json", base) is None
    assert outcome(base) == f"refused:{FETCH.STOPPED}"
    assert not (base / "tmp").exists()


def test_a_copy_that_holds_the_token_is_removed_and_none_and_the_record_never_holds_it(world, proc, tmp_path):
    """A secret is never evidence: a copy holding the data-path token is removed and the fetch returns None; a path
    holding the token is withheld from the record."""
    sbx = collected(world, "via-gate")
    try:
        tmp = agent_tmp(world, sbx, proc)
        (tmp / "result.json").write_bytes(b"x" * (FETCH.CHUNK - 3) + TOKEN.encode() + b"\n")  # across two chunks
        (tmp / TOKEN).write_bytes(CONTENT)
        base = tmp_path / "fetched"
        assert sbx.fetch("/tmp/result.json", base) is None
        assert not (base / "tmp" / "result.json").exists()
        assert outcome(base) == "refused:it holds the data-path token"
        assert sbx.fetch(f"/tmp/{TOKEN}", base) == base / "tmp" / TOKEN
        assert records(base)[-1]["path"] == FETCH.WITHHELD
        assert TOKEN not in (base / FETCH.RECORD).read_text(encoding="utf-8")
    finally:
        sbx.stop()


def test_a_container_that_changed_under_the_copy_fails_the_fetch_as_the_harness_s_and_drops_the_copy(
    world, proc, tmp_path
):
    """The path through /proc names the agent's /tmp only while its init is the same process: one whose pid changed
    under the copy is the harness's failure (`output_collection`), the copy removed, the run's disks kept."""
    sbx = collected(world)
    try:
        (agent_tmp(world, sbx, proc) / "result.json").write_bytes(CONTENT)
        agent = world.host.containers[sbx.names.agent]
        after_first(world.host, is_copy, lambda: setattr(agent, "pid", agent.pid + 1))
        base = tmp_path / "fetched"
        with pytest.raises(InfraError) as failed:
            sbx.fetch("/tmp/result.json", base)
        assert failed.value.kind == "output_collection"
        assert not (base / "tmp" / "result.json").exists()
        assert outcome(base).startswith("failed:")
        assert sbx.keep_evidence is True
    finally:
        sbx.keep_evidence = False
        sbx.stop()


def test_a_copy_command_that_fails_is_the_harness_s_failure(world, proc, tmp_path):
    sbx = collected(world)
    try:
        (agent_tmp(world, sbx, proc) / "result.json").write_bytes(CONTENT)
        undo = fail_copies(world.host)
        base = tmp_path / "fetched"
        with pytest.raises(InfraError) as failed:
            sbx.fetch("/tmp/result.json", base)
        undo()
        assert failed.value.kind == "output_collection"
        assert not (base / "tmp" / "result.json").exists()
        assert outcome(base).startswith("failed:")
    finally:
        sbx.keep_evidence = False
        sbx.stop()


def test_a_container_that_is_not_running_has_no_tmp_to_fetch(world, proc, tmp_path):
    sbx = collected(world)
    try:
        world.host.containers[sbx.names.agent].running = False
        base = tmp_path / "fetched"
        assert sbx.fetch("/tmp/result.json", base) is None
        assert outcome(base).startswith("refused:the agent's container is not running")
    finally:
        world.host.containers[sbx.names.agent].running = True
        sbx.stop()


def test_the_docker_sandbox_declares_fetch(world):
    sbx = start(world)
    try:
        assert isinstance(sbx, FileFetch)
    finally:
        sbx.stop()
