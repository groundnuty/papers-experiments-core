"""`Sandbox.fetch` on the Docker backend: one file the agent left outside the collected outputs, copied out after the
collection by the collection's own rules (`copyout`), with the container frozen, and recorded in `fetched.jsonl`.

The agent's /tmp is the container's own tmpfs, which the host reaches through `/proc/<init>/root/tmp`: here a directory
of the test's own stands for it (`FETCH.PROC`), with the init's `cgroup` beside it, and the copy helper runs for real on
it, as this user, pinning the process as it does as root.
"""

import hashlib
import json
import os
import stat
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from concurrent_collections import WAIT_S, Parked, decide_together
from locked_work import as_root, lock, locked_afterwards, needs_unprivileged
from sandbox_support import TOKEN, after_first, around_run, fail_copies, is_copy, is_listing, make_spec, start_options

from expcore.errors import InfraError
from expcore_onedata.sandbox import copyout
from expcore_onedata.sandbox import fetch as FETCH
from expcore_onedata.sandbox import teardown as TD
from expcore_onedata.sandbox.api import FileFetch, SandboxError
from expcore_onedata.sandbox.hostops import CmdResult, run_bounded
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


def agent_tmp(world, sbx, proc: Path, cgroup: str = "0::/system.slice/docker-{id}.scope\n") -> Path:
    """The agent container's /tmp as the host reaches it through its init's root, and the init's `cgroup` (by default
    cgroup v2 under docker's systemd driver, naming the container)."""
    agent = TD._inspect(world.host, sbx.names.agent, TD.WAITS)
    tmp = proc / str(agent["pid"]) / "root" / "tmp"
    tmp.mkdir(parents=True)
    (proc / str(agent["pid"]) / "cgroup").write_text(cgroup.format(id=agent["id"]), encoding="utf-8")
    return tmp


def wrap_docker(host, answer):
    """Put `answer(original, args)` around the host's `docker`: its result, or None for the original's."""
    original = host.docker

    def docker(*args, **kwargs):
        got = answer(original, args)
        return original(*args, **kwargs) if got is None else got

    host.docker = docker


def collected(world, level="isolated"):
    sbx = start(world, level)
    sbx.collect(world.tmp_path / "evidence", outputs=["output"])
    return sbx


def records(base: Path) -> list[dict]:
    return [json.loads(line) for line in (base / FETCH.RECORD).read_text(encoding="utf-8").splitlines()]


def outcome(base: Path) -> str:
    return records(base)[-1]["outcome"]


def test_a_file_under_tmp_is_copied_from_the_frozen_container_with_its_bytes_and_hash_recorded(world, proc, tmp_path):
    """O99: A file the agent wrote under /tmp is copied to `base/tmp/<path>`, byte for byte, while the agent's
    container is frozen; the record names the path asked for, the bytes and the copy's sha256. Nothing is run in the
    container and `docker cp` is never used."""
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


def test_a_relative_base_is_made_absolute_so_the_copy_never_lands_in_the_agent_s_tmp(
    world, proc, tmp_path, monkeypatch
):
    """The root copy helper works from the pinned /tmp (`copyhelper.pin`): a relative base is made absolute at the
    fetch's entry, so the copy lands under the driver's base, never in a directory of the same name the agent made."""
    sbx = collected(world)
    try:
        tmp = agent_tmp(world, sbx, proc)
        (tmp / "result.json").write_bytes(CONTENT)
        (tmp / "fetched" / "tmp").mkdir(parents=True)  # where a relative destination would resolve from the pin
        monkeypatch.chdir(tmp_path)
        got = sbx.fetch("/tmp/result.json", "fetched")
        assert got == tmp_path / "fetched" / "tmp" / "result.json"
        assert got.read_bytes() == CONTENT
        assert list((tmp / "fetched" / "tmp").iterdir()) == []
        assert outcome(tmp_path / "fetched") == "copied"
    finally:
        sbx.stop()


def test_the_copy_helper_refuses_a_relative_destination_when_it_pins_a_process(tmp_path):
    """The helper's own guard: with `pin` set its working directory is the pinned process's /tmp, so a destination
    that is not absolute stops it (exit 3) before anything is written there."""
    container = "ab" * 32
    process = tmp_path / "proc" / "4242"
    tmp = process / "root" / "tmp"
    (tmp / "fetched").mkdir(parents=True)  # where the relative destination would resolve
    (tmp / "result.json").write_bytes(CONTENT)
    (process / "cgroup").write_text(f"0::/system.slice/docker-{container}.scope\n", encoding="utf-8")
    here, there = os.stat(tmp), os.stat(tmp / "result.json")
    request = {
        "root": ".", "parts": ["result.json"], "dest": "fetched/result.json", "uid": os.getuid(), "gid": os.getgid(),
        "ancestors": [[here.st_dev, here.st_ino]], "expect": [[there.st_dev, there.st_ino, "f", len(CONTENT), 1]],
        "pin": {"proc": str(tmp_path / "proc"), "pid": 4242, "container": container, "under": "tmp"},
    }  # fmt: skip
    source = copyout.HELPER.read_text(encoding="utf-8")
    done = run_bounded([sys.executable, "-I", "-B", "-c", source, "copy"], 60, input=json.dumps(request))
    assert done.returncode == 3
    assert list((tmp / "fetched").iterdir()) == []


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
        assert sorted(p.name for p in base.iterdir()) == [FETCH.RECORD]  # no directory made for it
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
    """O99: A link (as the file or on its way), a FIFO, a directory or a file with another link is the agent's doing:
    the fetch returns None, never raises, records why, copies nothing and never reads through a link."""
    outside = tmp_path / "outside" / "private.txt"
    outside.parent.mkdir()
    outside.write_text(SECRET, encoding="utf-8")
    sbx = collected(world)
    try:
        make(agent_tmp(world, sbx, proc), outside)
        base = tmp_path / "fetched"
        assert sbx.fetch(path, base) is None
        assert outcome(base) == f"refused:{what}"
        assert sorted(p.name for p in base.iterdir()) == [FETCH.RECORD]  # nothing copied, no directory made
        assert SECRET not in (base / FETCH.RECORD).read_text(encoding="utf-8")
        assert sbx.keep_evidence is False
    finally:
        sbx.stop()


@pytest.fixture
def unlocked_afterwards(tmp_path):
    yield from locked_afterwards(lambda: tmp_path)


def _agent_locks(tmp: Path, what: str) -> Path:
    """What the agent, which owns everything under its /tmp, can do: leave the file `notes/result.json` with every bit
    cleared (`what` = "file"), or its directory `notes` cleared (`what` = "directory"), or the file cleared with a
    second name `notes/other.json` (`what` = "linked": a mode belongs to the inode, which the other name holds too).
    Returns the file."""
    notes = tmp / "notes"
    notes.mkdir()
    result = notes / "result.json"
    result.write_bytes(CONTENT)
    if what == "linked":
        os.link(result, notes / "other.json")
    lock(notes if what == "directory" else result)
    return result


@needs_unprivileged
@pytest.mark.parametrize("what", ["file", "directory"])
def test_a_file_the_agent_locked_under_tmp_is_copied_as_the_agent_s_own_tree(
    world, proc, tmp_path, unlocked_afterwards, what
):
    """/tmp is the agent's tree as /work is: a file or directory it locked (its owner's bits cleared) is asked to be
    restored (`restore_locked`), so a helper that owns it gives the read bit back and the file is copied. (Docker's
    helper is root and reads it whatever the mode; this one runs as the test's own uid, which can read it only once
    restored, so the request is what the copy shows.)"""
    sbx = collected(world)
    try:
        _agent_locks(agent_tmp(world, sbx, proc), what)
        base = tmp_path / "fetched"
        got = sbx.fetch("/tmp/notes/result.json", base)
        assert got == base / "tmp" / "notes" / "result.json"
        assert got.read_bytes() == CONTENT
        assert records(base) == [
            {
                "path": "/tmp/notes/result.json",
                "outcome": "copied",
                "bytes": len(CONTENT),
                "sha256": hashlib.sha256(CONTENT).hexdigest(),
            }
        ]
    finally:
        sbx.stop()


@needs_unprivileged
def test_a_locked_file_with_another_link_under_tmp_is_refused_as_unreadable_as_under_work_and_stays_locked(
    world, proc, tmp_path, monkeypatch, unlocked_afterwards
):
    """The helper, as root on Docker, reads a locked file whatever the mode; but a mode belongs to the inode, which
    another name may hold outside the tree, so a file the agent locked that has another link is listed as unreadable
    wherever the request restores (`copyhelper.readable`), root included. /tmp is asked to restore as /work is, so it
    is refused as an entry that cannot be read, as on Apptainer and as under /work, never as a link out of the output;
    nothing is copied and the file is left as the agent made it."""
    sbx = collected(world)
    try:
        locked = _agent_locks(agent_tmp(world, sbx, proc), "linked")
        source = copyout._helper_source()
        monkeypatch.setattr(copyout, "_helper_source", lambda: as_root(source))
        base = tmp_path / "fetched"
        assert sbx.fetch("/tmp/notes/result.json", base) is None
        assert outcome(base) == f"refused:{copyout.UNREADABLE}"
        assert sorted(p.name for p in base.iterdir()) == [FETCH.RECORD]  # nothing copied, no directory made
        assert stat.S_IMODE(locked.stat().st_mode) == 0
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
    """A secret is never evidence: a copy holding the data-path token is removed and the fetch returns None."""
    sbx = collected(world, "via-gate")
    try:
        tmp = agent_tmp(world, sbx, proc)
        (tmp / "result.json").write_bytes(b"x" * (FETCH.CHUNK - 3) + TOKEN.encode() + b"\n")  # across two chunks
        base = tmp_path / "fetched"
        assert sbx.fetch("/tmp/result.json", base) is None
        assert not (base / "tmp" / "result.json").exists()
        assert outcome(base) == f"refused:{FETCH.CONTENT_HELD}"
        assert TOKEN not in (base / FETCH.RECORD).read_text(encoding="utf-8")
    finally:
        sbx.stop()


@pytest.mark.parametrize("name", [TOKEN, f"before-{TOKEN}-after"])
def test_a_path_that_holds_the_token_is_refused_before_anything_is_listed_or_made(world, proc, tmp_path, name):
    """A requested path that holds the data-path token is refused before anything is listed or made under the base (no
    directory or file named by it), and the record withholds the path."""
    sbx = collected(world, "via-gate")
    try:
        (agent_tmp(world, sbx, proc) / name).write_bytes(CONTENT)
        before = len(world.host.calls)
        base = tmp_path / "fetched"
        assert sbx.fetch(f"/tmp/{name}", base) is None
        assert records(base) == [
            {"path": FETCH.WITHHELD, "outcome": f"refused:{FETCH.PATH_HELD}", "bytes": None, "sha256": None}
        ]
        assert sorted(p.name for p in base.iterdir()) == [FETCH.RECORD]
        assert TOKEN not in (base / FETCH.RECORD).read_text(encoding="utf-8")
        assert world.host.calls[before:] == []  # nothing listed, nothing frozen
    finally:
        sbx.stop()


@needs_unprivileged
@pytest.mark.parametrize("mode", [0o500, 0o000], ids=["no-write", "no-search"])
def test_a_token_bearing_copy_that_cannot_be_removed_is_the_harness_s_failure(world, proc, tmp_path, monkeypatch, mode):
    """A copy that holds the token and cannot be removed is never left as an ordinary refusal: the fetch raises
    `output_collection` and keeps the run's disks. Only an absence the system confirms is gone: a directory that
    cannot be searched hides the copy from `lexists` without removing it."""
    sbx = collected(world, "via-gate")
    base = tmp_path / "fetched"
    try:
        (agent_tmp(world, sbx, proc) / "result.json").write_bytes(b"prefix " + TOKEN.encode() + b" suffix\n")
        scan = FETCH.scan

        def scan_then_lock(path, token):
            got = scan(path, token)
            path.parent.chmod(mode)  # the copy's directory refuses its removal
            return got

        monkeypatch.setattr(FETCH, "scan", scan_then_lock)
        with pytest.raises(InfraError) as failed:
            sbx.fetch("/tmp/result.json", base)
        assert failed.value.kind == "output_collection"
        assert outcome(base).startswith("failed:")
        assert TOKEN not in (base / FETCH.RECORD).read_text(encoding="utf-8")
        assert sbx.keep_evidence is True
    finally:
        if (base / "tmp").exists():
            (base / "tmp").chmod(0o700)
        sbx.keep_evidence = False
        sbx.stop()


@pytest.mark.parametrize(
    "cgroup",
    [
        "12:pids:/docker/{id}\n11:memory:/docker/{id}\n0::/\n",  # cgroup v1, the cgroupfs driver
        "0::/docker/{id}\n",  # cgroup v2, the cgroupfs driver
        "0::/system.slice/docker-{id}.scope/inner\n",  # a cgroup below the container's
    ],
)
def test_the_container_s_id_in_its_init_s_cgroup_is_accepted_on_each_layout(world, proc, tmp_path, cgroup):
    sbx = collected(world)
    try:
        (agent_tmp(world, sbx, proc, cgroup) / "result.json").write_bytes(CONTENT)
        base = tmp_path / "fetched"
        assert sbx.fetch("/tmp/result.json", base) == base / "tmp" / "result.json"
    finally:
        sbx.stop()


@pytest.mark.parametrize(
    "cgroup",
    [
        "0::/system.slice/docker-" + "e" * 64 + ".scope\n",  # another container's (a pid given to another process)
        "0::/user.slice/session-1.scope\n",  # a host process (a pid read in another PID namespace)
        "0::/system.slice/docker-{id}.scopex\n",  # the id only inside a name
        "0::/\n",  # a cgroup namespace that hides the path
        "",
    ],
)
def test_a_pid_whose_process_is_not_the_container_s_fails_the_fetch_and_reads_nothing(world, proc, tmp_path, cgroup):
    """The copy helper pins the process the frozen container's inspection names and reads its `cgroup` through that
    pin: a process that is not the container's (another one given the pid, or one of another PID namespace) is the
    harness's failure, before its /tmp is listed; the container is thawed and the run's disks kept."""
    sbx = collected(world)
    try:
        (agent_tmp(world, sbx, proc, cgroup) / "result.json").write_bytes(CONTENT)
        base = tmp_path / "fetched"
        with pytest.raises(InfraError) as failed:
            sbx.fetch("/tmp/result.json", base)
        assert failed.value.kind == "output_collection"
        assert sorted(p.name for p in base.iterdir()) == [FETCH.RECORD]
        assert outcome(base).startswith("failed:")
        assert world.host.calls[-1] != ("paused", sbx.names.agent)
        assert world.host.containers[sbx.names.agent].paused is False
        assert sbx.keep_evidence is True
    finally:
        sbx.keep_evidence = False
        sbx.stop()


def test_a_process_root_that_is_gone_fails_the_fetch_as_the_harness_s(world, proc, tmp_path):
    """A process root that is not there when the fetch runs fails it as the harness's failure, with its record kept.
    (That the helper reads /tmp through the pinned descriptor rather than a path resolved again is not shown here: a
    path read would fail too. A test that tells them apart needs the fake host to move the process mid-fetch.)"""
    sbx = collected(world)
    try:
        tmp = agent_tmp(world, sbx, proc)
        (tmp / "result.json").write_bytes(CONTENT)
        tmp.parent.rename(tmp.parent.with_name("gone"))
        base = tmp_path / "fetched"
        with pytest.raises(InfraError):
            sbx.fetch("/tmp/result.json", base)
        assert sorted(p.name for p in base.iterdir()) == [FETCH.RECORD]
    finally:
        sbx.keep_evidence = False
        sbx.stop()


def test_a_container_already_paused_is_refused_and_never_thawed_by_the_fetch(world, proc, tmp_path):
    """A fetch thaws only what it paused: a container someone else paused fails the fetch as the harness's, and is
    left paused."""
    sbx = collected(world)
    agent = world.host.containers[sbx.names.agent]
    try:
        (agent_tmp(world, sbx, proc) / "result.json").write_bytes(CONTENT)
        agent.paused = True
        before = len(world.host.calls)
        base = tmp_path / "fetched"
        with pytest.raises(InfraError) as failed:
            sbx.fetch("/tmp/result.json", base)
        assert failed.value.kind == "output_collection"
        assert agent.paused is True
        assert ("unpaused", sbx.names.agent) not in world.host.calls[before:]
        assert not [c for c in world.host.calls[before:] if c[0] == "docker" and c[1] in ("pause", "unpause")]
    finally:
        agent.paused = False
        sbx.keep_evidence = False
        sbx.stop()


@pytest.mark.parametrize("path", ["/tmp/result.json", "/work/notes/result.json"])
def test_a_pause_that_fails_is_the_harness_s_failure_and_nothing_is_thawed(world, proc, tmp_path, path):
    """A container that ends between the fetch's inspection and its pause is never copied unfrozen: the failed pause
    raises, and no unpause is sent for what the fetch did not pause."""
    sbx = collected(world)
    agent = world.host.containers[sbx.names.agent]
    try:
        (agent_tmp(world, sbx, proc) / "result.json").write_bytes(CONTENT)
        (sbx.dir / "work" / "notes").mkdir()
        (sbx.dir / "work" / "notes" / "result.json").write_bytes(CONTENT)

        def ended_first(original, args):
            if args[0] == "pause":
                agent.running = False
                return CmdResult(1, "", "the container is not running")
            return None

        wrap_docker(world.host, ended_first)
        before = len(world.host.calls)
        base = tmp_path / "fetched"
        with pytest.raises(InfraError) as failed:
            sbx.fetch(path, base)
        assert failed.value.kind == "output_collection"
        assert not [c for c in world.host.calls[before:] if c[0] == "docker" and c[1] == "unpause"]
        assert sorted(p.name for p in base.iterdir()) == [FETCH.RECORD]
    finally:
        agent.running = True
        sbx.keep_evidence = False
        sbx.stop()


def test_a_freeze_the_cgroup_does_not_show_is_the_harness_s_failure_and_thawed(world, proc, tmp_path):
    sbx = collected(world)
    try:
        (agent_tmp(world, sbx, proc) / "result.json").write_bytes(CONTENT)
        world.host.pause_without_freezing = True
        before = len(world.host.calls)
        base = tmp_path / "fetched"
        with pytest.raises(InfraError):
            sbx.fetch("/tmp/result.json", base)
        assert ("unpaused", sbx.names.agent) in world.host.calls[before:]
        assert world.host.containers[sbx.names.agent].paused is False
        assert sorted(p.name for p in base.iterdir()) == [FETCH.RECORD]
    finally:
        world.host.pause_without_freezing = False
        sbx.keep_evidence = False
        sbx.stop()


@pytest.mark.parametrize("answer", ["timed out", "raised"])
def test_a_pause_that_errs_after_it_took_effect_is_thawed_by_the_container_s_id(world, proc, tmp_path, answer):
    """A pause can take effect while its client fails (a timeout): the fetch inspects the container by its id, thaws
    it by that id when it shows paused, and fails as the harness's."""
    sbx = collected(world)
    agent = world.host.containers[sbx.names.agent]
    try:
        (agent_tmp(world, sbx, proc) / "result.json").write_bytes(CONTENT)

        def late(original, args):
            if args[0] == "pause":
                original(*args)  # the pause takes effect
                if answer == "raised":
                    raise SandboxError("the docker client gave up")
                return CmdResult(124, "", "timed out after 60s")
            return None

        wrap_docker(world.host, late)
        before = len(world.host.calls)
        base = tmp_path / "fetched"
        with pytest.raises(InfraError) as failed:
            sbx.fetch("/tmp/result.json", base)
        assert failed.value.kind == "output_collection"
        assert agent.paused is False
        assert ("docker", "unpause", (agent.id,)) in world.host.calls[before:]
        assert sorted(p.name for p in base.iterdir()) == [FETCH.RECORD]
    finally:
        agent.paused = False
        sbx.keep_evidence = False
        sbx.stop()


def test_the_fetch_pauses_thaws_and_inspects_the_container_by_its_id(world, proc, tmp_path):
    """The container's name is read once, for its id; every pause, unpause and later inspection names that id, so a
    container given the name meanwhile is never the one thawed or inspected."""
    sbx = collected(world)
    agent = world.host.containers[sbx.names.agent]
    try:
        (agent_tmp(world, sbx, proc) / "result.json").write_bytes(CONTENT)
        before = len(world.host.calls)
        assert sbx.fetch("/tmp/result.json", tmp_path / "fetched") is not None
        docker = [call for call in world.host.calls[before:] if call[0] == "docker"]
        assert [call[1:] for call in docker if call[1] in ("pause", "unpause")] == [
            ("pause", (agent.id,)),
            ("unpause", (agent.id,)),
        ]
        inspected = [call[2] for call in docker if call[1] == "inspect"]
        assert inspected[0] == (sbx.names.agent,)
        assert len(inspected) > 1
        assert set(inspected[1:]) == {(agent.id,)}
    finally:
        sbx.stop()


@pytest.mark.parametrize("thaw", ["fails", "leaves it paused"])
def test_a_thaw_that_fails_or_leaves_it_paused_fails_the_fetch_and_drops_the_copy(world, proc, tmp_path, thaw):
    """After the copy the fetch's pause must be undone: an unpause that fails, or one after which docker still says the
    container is paused, is the harness's failure, and the copy is removed."""
    sbx = collected(world)
    agent = world.host.containers[sbx.names.agent]
    try:
        (agent_tmp(world, sbx, proc) / "result.json").write_bytes(CONTENT)

        def stuck(original, args):
            if args[0] == "unpause":
                return CmdResult(1, "", "invented failure") if thaw == "fails" else CmdResult(0, "")
            return None

        wrap_docker(world.host, stuck)
        base = tmp_path / "fetched"
        with pytest.raises(InfraError) as failed:
            sbx.fetch("/tmp/result.json", base)
        assert failed.value.kind == "output_collection"
        assert not (base / "tmp" / "result.json").exists()
        assert outcome(base).startswith("failed:")
        assert sbx.keep_evidence is True
    finally:
        agent.paused = False
        sbx.keep_evidence = False
        sbx.stop()


def test_a_container_left_paused_fails_a_refused_fetch_too(world, proc, tmp_path):
    """The fetch's thaw is checked on every way out: a refused file (a link, the agent's doing) with an unpause after
    which docker still says the container is paused is the harness's failure, never an ordinary None."""
    sbx = collected(world)
    agent = world.host.containers[sbx.names.agent]
    try:
        (agent_tmp(world, sbx, proc) / "result.json").symlink_to(tmp_path)
        wrap_docker(world.host, lambda original, args: CmdResult(0, "") if args[0] == "unpause" else None)
        base = tmp_path / "fetched"
        with pytest.raises(InfraError) as failed:
            sbx.fetch("/tmp/result.json", base)
        assert failed.value.kind == "output_collection"
        assert sbx.keep_evidence is True
    finally:
        agent.paused = False
        sbx.keep_evidence = False
        sbx.stop()


def test_an_object_changed_after_its_listing_is_never_copied(world, proc, tmp_path):
    """The copy takes exactly the regular file the fetch's one listing showed (its device, inode and size): another
    object at that name by the time of the copy fails it as the harness's, and nothing is handed on."""
    sbx = collected(world)
    try:
        tmp = agent_tmp(world, sbx, proc)
        (tmp / "result.json").write_bytes(CONTENT)

        def swap():
            (tmp / "other.json").write_bytes(CONTENT.upper())  # another inode (made while the first lives), same size
            os.replace(tmp / "other.json", tmp / "result.json")

        after_first(world.host, is_listing, swap)
        base = tmp_path / "fetched"
        with pytest.raises(InfraError) as failed:
            sbx.fetch("/tmp/result.json", base)
        assert failed.value.kind == "output_collection"
        assert not (base / "tmp" / "result.json").exists()
    finally:
        sbx.keep_evidence = False
        sbx.stop()


def test_no_cell_begins_while_a_fetch_runs(world, proc, tmp_path):
    """A fetch holds every `exec` back until it is done: a cell asked for while the file is listed begins only after
    the fetch returns, and then voids the collection for the next fetch."""
    sbx = collected(world)
    try:
        (agent_tmp(world, sbx, proc) / "result.json").write_bytes(CONTENT)
        base = tmp_path / "fetched"
        ran: list[bool] = []  # whether the fetch had recorded its copy, its last step, when the cell began
        world.host.exec_handler = lambda container, argv, stdin: (
            ran.append((base / FETCH.RECORD).exists() and outcome(base) == "copied"),
            CmdResult(0, ""),
        )[1]
        cell = threading.Thread(target=sbx.exec, args=("print(1)", 30))
        after_first(world.host, is_listing, cell.start)
        got = sbx.fetch("/tmp/result.json", base)
        cell.join(30)
        assert got == base / "tmp" / "result.json"
        assert ran == [True]
        assert sbx.fetch("/tmp/result.json", tmp_path / "again") is None
        assert outcome(tmp_path / "again") == f"refused:{FETCH.NOT_COLLECTED}"
    finally:
        sbx.stop()


def test_a_cell_that_runs_after_the_quiesce_and_ends_before_the_collection_voids_it(world, proc, tmp_path):
    """A cell that begins after the collection quiesced the agent and ends before the collection does leaves the
    collection void for a fetch: the cell's end never lets the collection's end make the run fetchable."""
    sbx = start(world)
    try:
        (agent_tmp(world, sbx, proc) / "result.json").write_bytes(CONTENT)
        copy_out = sbx._collect

        def then_a_cell(dest, outputs):
            result = copy_out(dest, outputs)
            sbx.exec("print(1)", 30)
            return result

        sbx._collect = then_a_cell
        sbx.collect(tmp_path / "evidence", outputs=["output"])
        base = tmp_path / "fetched"
        assert sbx.fetch("/tmp/result.json", base) is None
        assert outcome(base) == f"refused:{FETCH.NOT_COLLECTED}"
    finally:
        sbx.stop()


def test_a_collection_that_ends_while_another_runs_leaves_a_fetch_refused_until_the_last_ends(world, proc, tmp_path):
    """Two collections at once: the one that ends first never makes the run fetchable while the other still runs;
    the last one to end does. The slow one runs on its own thread, held after its copy, while the quick one begins and
    ends on this one."""
    sbx = start(world)
    try:
        (agent_tmp(world, sbx, proc) / "result.json").write_bytes(CONTENT)
        park = Parked(1)
        sbx._collect = park.around(sbx._collect)
        with ThreadPoolExecutor(max_workers=1) as pool:
            try:
                slow = pool.submit(sbx.collect, tmp_path / "slow-evidence", ["output"])
                park.wait_for(0)
                sbx.collect(tmp_path / "quick-evidence", outputs=["output"])  # begins and ends while the slow one runs
                assert sbx.fetch("/tmp/result.json", tmp_path / "during") is None
                assert outcome(tmp_path / "during") == f"refused:{FETCH.NOT_COLLECTED}"
            finally:
                park.release()
            slow.result(timeout=WAIT_S)
        base = tmp_path / "fetched"
        assert sbx.fetch("/tmp/result.json", base) == base / "tmp" / "result.json"
    finally:
        sbx.stop()


def test_two_collections_that_decide_before_either_ends_its_count_leave_the_run_fetchable(world, proc, tmp_path):
    """The last of two collections to end makes the run fetchable however they interleave. Here both have copied and
    both end at once, and each takes its decision on the run while the other is still counted: a decision made apart
    from the count of collections under way leaves both seeing two, and nothing fetchable, though the last one to end
    is the one that decides (`fetch.py`)."""
    sbx = start(world)
    try:
        (agent_tmp(world, sbx, proc) / "result.json").write_bytes(CONTENT)
        park = Parked(2)
        sbx._collect = park.around(sbx._collect)
        gate = decide_together(sbx)
        with ThreadPoolExecutor(max_workers=2) as pool:
            try:
                first = pool.submit(sbx.collect, tmp_path / "first-evidence", ["output"])
                park.wait_for(0)
                second = pool.submit(sbx.collect, tmp_path / "second-evidence", ["output"])
                park.wait_for(1)
            finally:
                park.release()  # both go on to end
            try:
                first.result(timeout=WAIT_S)
                second.result(timeout=WAIT_S)
            finally:
                gate.abort()
        base = tmp_path / "fetched"
        assert sbx.fetch("/tmp/result.json", base) == base / "tmp" / "result.json"
    finally:
        sbx.stop()


def test_a_collection_that_fails_last_leaves_a_fetch_refused_and_the_count_of_collections_right(world, proc, tmp_path):
    """A collection that ends by failing, last, leaves the run unfetchable even though the other, which ended while it
    ran, succeeded; each collection is counted out once, whatever way it ends, so a collection alone afterwards makes
    the run fetchable again."""
    sbx = start(world)
    try:
        (agent_tmp(world, sbx, proc) / "result.json").write_bytes(CONTENT)
        park = Parked(1, then_raise=SandboxError("the copy failed"))
        sbx._collect = park.around(sbx._collect)
        with ThreadPoolExecutor(max_workers=1) as pool:
            try:
                failing = pool.submit(sbx.collect, tmp_path / "failing-evidence", ["output"])
                park.wait_for(0)
                sbx.collect(tmp_path / "quick-evidence", outputs=["output"])
            finally:
                park.release()
            with pytest.raises(SandboxError, match="the copy failed"):
                failing.result(timeout=WAIT_S)
        assert sbx._collections == 0
        assert sbx.fetch("/tmp/result.json", tmp_path / "after-failure") is None
        assert outcome(tmp_path / "after-failure") == f"refused:{FETCH.NOT_COLLECTED}"
        sbx.collect(tmp_path / "alone-evidence", outputs=["output"])
        base = tmp_path / "fetched"
        assert sbx.fetch("/tmp/result.json", base) == base / "tmp" / "result.json"
    finally:
        sbx.stop()


def test_a_failing_fetch_never_removes_a_file_another_put_at_its_destination(world, proc, tmp_path):
    """A shared base: a file another fetch puts at the destination after this fetch checked it and before its copy
    is created makes this fetch fail, and is never removed by it: a fetch removes only the file it created."""
    sbx = collected(world)
    try:
        (agent_tmp(world, sbx, proc) / "result.json").write_bytes(CONTENT)
        base = tmp_path / "fetched"
        theirs = base / "tmp" / "result.json"

        def another_first(original, argv, timeout_s, **kwargs):
            if is_copy(argv) and not theirs.exists():
                theirs.write_bytes(b"another fetch's copy\n")
            return original(argv, timeout_s, **kwargs)

        undo = around_run(world.host, another_first)
        with pytest.raises(InfraError) as failed:
            sbx.fetch("/tmp/result.json", base)
        undo()
        assert failed.value.kind == "output_collection"
        assert theirs.read_bytes() == b"another fetch's copy\n"
        assert outcome(base).startswith("failed:")
    finally:
        sbx.keep_evidence = False
        sbx.stop()


def test_a_copy_the_helper_created_before_it_failed_is_removed(world, proc, tmp_path):
    """The helper names the file it created before it writes to it: a copy command that fails after that leaves
    nothing of the fetch's at the destination."""
    sbx = collected(world)
    try:
        (agent_tmp(world, sbx, proc) / "result.json").write_bytes(CONTENT)

        def created_then_failed(original, argv, timeout_s, **kwargs):
            done = original(argv, timeout_s, **kwargs)
            return CmdResult(1, done.stdout, "invented failure") if is_copy(argv) else done

        undo = around_run(world.host, created_then_failed)
        base = tmp_path / "fetched"
        with pytest.raises(InfraError) as failed:
            sbx.fetch("/tmp/result.json", base)
        undo()
        assert failed.value.kind == "output_collection"
        assert not os.path.lexists(base / "tmp" / "result.json")
    finally:
        sbx.keep_evidence = False
        sbx.stop()


def test_a_fetch_while_a_cell_runs_is_refused_even_after_a_collection_meanwhile(world, proc, tmp_path):
    """A cell under way (an `exec` that began before a collection ended) makes a fetch refused, and its end voids the
    collection for the next fetch."""
    sbx = collected(world)
    try:
        (agent_tmp(world, sbx, proc) / "result.json").write_bytes(CONTENT)
        base = tmp_path / "fetched"
        seen: list[object] = []

        def during(container, argv, stdin):
            sbx._collected = True  # a collection that ended while this cell ran
            seen.append(sbx.fetch("/tmp/result.json", base))
            return CmdResult(0, "")

        world.host.exec_handler = during
        sbx.exec("print(1)", 30)
        assert seen == [None]
        assert outcome(base) == f"refused:{FETCH.NOT_COLLECTED}"
        assert sbx.fetch("/tmp/result.json", base) is None
        assert [r["outcome"] for r in records(base)] == [f"refused:{FETCH.NOT_COLLECTED}"] * 2
    finally:
        sbx.stop()


def _symlinked(record: Path, tmp_path: Path) -> None:
    record.symlink_to(tmp_path / "elsewhere.jsonl")


def _hard_linked(record: Path, tmp_path: Path) -> None:
    record.write_text("", encoding="utf-8")
    os.link(record, tmp_path / "second-name.jsonl")


def _a_fifo(record: Path, tmp_path: Path) -> None:
    os.mkfifo(record)


def _a_directory(record: Path, tmp_path: Path) -> None:
    record.mkdir()


@pytest.mark.parametrize("make", [_symlinked, _hard_linked, _a_fifo, _a_directory])
@pytest.mark.parametrize("path", ["/tmp/missing.json", "/etc/passwd", "/tmp/result.json"])
def test_a_fetch_that_cannot_be_recorded_is_the_harness_s_failure(world, proc, tmp_path, make, path):
    """Each fetch is one line of the record or a failure: a record that is a link, has another link, is a FIFO (never
    waited on) or a directory fails the fetch as the harness's, whatever its outcome would have been (absent, refused,
    copied), and a copy is removed."""
    sbx = collected(world)
    try:
        (agent_tmp(world, sbx, proc) / "result.json").write_bytes(CONTENT)
        base = tmp_path / "fetched"
        base.mkdir()
        make(base / FETCH.RECORD, tmp_path)
        with pytest.raises(InfraError) as failed:
            sbx.fetch(path, base)
        assert failed.value.kind == "output_collection"
        assert not (base / "tmp" / "result.json").exists()
        assert not (tmp_path / "elsewhere.jsonl").exists()
        assert sbx.keep_evidence is True
    finally:
        sbx.keep_evidence = False
        sbx.stop()


def test_a_record_line_written_short_is_the_harness_s_failure_and_taken_back(world, proc, tmp_path, monkeypatch):
    """A line the record took only part of is the harness's failure, and is cut off again, so the next fetch's line
    is a whole line of its own."""
    sbx = collected(world)
    try:
        base = tmp_path / "fetched"
        write = os.write

        def short(descriptor, data):
            if os.readlink(f"/proc/self/fd/{descriptor}").endswith(FETCH.RECORD):
                return write(descriptor, data[:-1])
            return write(descriptor, data)

        monkeypatch.setattr(os, "write", short)
        with pytest.raises(InfraError) as failed:
            sbx.fetch("/etc/passwd", base)
        monkeypatch.undo()
        assert failed.value.kind == "output_collection"
        assert (base / FETCH.RECORD).read_bytes() == b""
        assert sbx.fetch("/etc/passwd", base) is None
        assert [r["outcome"].split(":")[0] for r in records(base)] == ["refused"]
    finally:
        sbx.keep_evidence = False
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


def test_a_directory_another_fetch_made_meanwhile_is_taken_as_made(tmp_path, monkeypatch):
    """O99: two fetches under one missing directory of a shared base race to make it; the one whose mkdir finds it made
    by the other takes it, as a directory, instead of failing as the harness's failure."""
    real = os.mkdir

    def made_by_another(path, mode=0o777):
        real(path, mode)
        raise FileExistsError(path)

    monkeypatch.setattr(FETCH.os, "mkdir", made_by_another)
    assert FETCH.destination(tmp_path, "tmp", "a/result.json", make=True) == tmp_path / "tmp" / "a" / "result.json"
    assert (tmp_path / "tmp" / "a").is_dir()


def test_a_file_put_where_a_directory_was_being_made_is_refused(tmp_path, monkeypatch):
    """What another writer put at a missing directory's path between the check and the mkdir is checked as any other:
    anything but a directory is refused."""

    def a_file_instead(path, mode=0o777):
        Path(path).write_bytes(b"")
        raise FileExistsError(path)

    monkeypatch.setattr(FETCH.os, "mkdir", a_file_instead)
    assert (
        FETCH.destination(tmp_path, "tmp", "a/result.json", make=True) == "a link or a file on the way under the base"
    )
