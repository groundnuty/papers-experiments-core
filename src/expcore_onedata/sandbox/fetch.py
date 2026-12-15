# Provenance: new
"""One file the agent left outside the collected outputs, copied out after the collection on request: `Sandbox.fetch`.

A study's harness may find in a run's read log that the agent's script named its result at a path under `/tmp`, or under
`/work` but outside the collected `/work/output`. `fetch(path, base)` copies that one file out, after `collect` and
before `stop`: the run's files still exist, and nothing of the agent's runs (the collection quiesced it; an `exec` that
begins or ends after the collection began voids it for a fetch, and a collection that ends while another runs makes
nothing fetchable, the last one to end deciding; no `exec` or `collect` begins while a fetch runs, and a fetch while an
`exec` runs is refused). It is collection only: no cell runs and nothing is added to the sandbox; the only processes are
the collection's own copy helper (as root on Docker; as the driver on Apptainer, with `work_disk = "image"` in the
collection's one-shot execs of the image, each mounting it anew as the collection's do); the only change to the run's
files is the collection's own (the owner's read bit given back to an entry of /work or /tmp the agent locked, by a
helper that owns it, as on Apptainer; Docker's root helper changes no mode, `copyhelper.py`); nothing of it goes in the
run's metadata; and nothing of the agent's runs to observe it.

* `path` is the absolute path the agent saw, read lexically (`locate`): under `/tmp`, or under `/work` but not under
  `/work/output`; no empty, '.' or '..' name, no NUL, no name longer than `NAME_MAX` bytes and no path longer than
  `copyout.MAX_PATH_BYTES`. A path that holds the data-path token is refused before anything is made. Anything else is
  refused.
* The copy is the collection's own (`copyout`), from one listing (`copy_one`): checked first (`precheck`), so a link on
  the way or as the file, a FIFO, socket or device, another file system, a file with another link, more bytes than the
  file system it lies on holds (`work_disk_bytes` for /work, `tmp_bytes` for /tmp), and a directory are refused before
  anything is copied; then copied by the copy helper, which never follows a link and copies only the object listed (its
  device, inode, kind and size), and verified.
* `base` is made absolute once, as the fetch begins (never resolved through a link): the root copy helper works from
  the pinned /tmp (`copyhelper.pin`), where a relative destination would be the agent's.
* It lands at `base/tmp/<path under /tmp>` or `base/work/<path under /work>`, a new regular file: every directory under
  `base` on its way is a directory, never a link, or is made with mode 0700 once the file is found and accepted
  (`destination`); one that already exists is refused. An absent or refused file makes nothing under `base` but the
  record. The copy is created anew (`O_EXCL`) and its device and inode noted as it is (`_copy`, `place`): a fetch
  removes that file and nothing else, never one another put at the destination (`_drop`).
* The copy is scanned for the data-path token, in one pass with its sha256: one that holds it is removed, and the fetch
  returns None (a secret is never evidence, O05); one that cannot be shown removed (only a removal, or an absence the
  system confirms, shows it) is the harness's failure.
* Each call appends one whole line to `base/fetched.jsonl` (`RECORD`, a regular file of one link, never through a link):
  the path asked for (cut at `copyout.SHOWN_NAME_CHARS`, withheld when it holds the token), its outcome (`copied`,
  `absent`, `refused:<why>` or `failed:<why>`), and for a copy its bytes and sha256. A fetch that cannot be recorded is
  the harness's failure, and its copy is removed; a line written in part is cut off again when nothing else was
  appended meanwhile, so the next line stays whole.

What the agent did (no such file, a link, a special file, a directory) and a request that is not one (a path outside
both, a link under `base`, a run not collected, or stopped) return None. The harness's own failure (a copy command that
fails, a copy that is not what was listed, a container that cannot be frozen or thawed, was paused by another, or
changed under the copy, a record that cannot be written) raises
`InfraError` of kind `output_collection`, as the collection's does (`kinds.collection_error`). Log lines name no path of
the agent's.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import re
import shutil
import stat
from collections.abc import Callable
from pathlib import Path
from typing import Any

from expcore_onedata.sandbox import copyout, kinds
from expcore_onedata.sandbox.api import SandboxError
from expcore_onedata.sandbox.hostops import describe_error, describe_stderr

log = logging.getLogger(__name__)

TMP, WORK = "tmp", "work"  # the two places a fetch reads, by the first name of the path the agent saw
COLLECTED = "output"  # /work/output: what the collection copies, never fetched
RECORD = "fetched.jsonl"
NAME_MAX = 255  # bytes of one name: a longer one cannot exist
CHUNK = 1 << 20
PROC = Path("/proc")
DIRECTORY = "directory"
WITHHELD = "<withheld: it holds the data-path token>"
PATH_HELD = "the path holds the data-path token"
CONTENT_HELD = "it holds the data-path token"
NOT_COLLECTED = "the run is not collected"
STOPPED = "the sandbox is stopped"
CREATED = re.compile(r"created (\d+):(\d+)\n")  # the copy helper's whole stdout naming the file it made
CONTAINER_ID = re.compile(r"[0-9a-f]{64}")  # a container's full id, what a fetch's freeze names it by

Made = Callable[[int, int], None]  # told the device and inode of the file a fetch's copy created at its destination


class Unavailable(SandboxError):
    """The place a file would be read from does not exist any more (a container that is not running): None."""


def not_ready(collected: bool, stopped: bool) -> str | None:
    """Why the run's files cannot be fetched now, or None: only after a collection and before the stop, no cell running
    (`collected` is False while one runs)."""
    return STOPPED if stopped else None if collected else NOT_COLLECTED


def locate(path: object) -> tuple[str, str] | str:
    """The place (`TMP` or `WORK`) and the path under it of the absolute path the agent saw, or why it is refused."""
    if not isinstance(path, str) or not path.startswith("/"):
        return "not an absolute path"
    try:
        raw = os.fsencode(path)
    except UnicodeEncodeError:
        return "not a path"
    if b"\0" in raw or len(raw) > copyout.MAX_PATH_BYTES:
        return "not a path, or longer than a copy allows"
    parts = path.split("/")[1:]
    if any(part in ("", ".", "..") or len(os.fsencode(part)) > NAME_MAX for part in parts):
        return "not a normal path"
    if len(parts) < 2 or parts[0] not in (TMP, WORK) or (parts[0] == WORK and parts[1] == COLLECTED):
        return "not under /tmp, or under /work outside /work/output"
    return parts[0], "/".join(parts[1:])


def destination(base: Path, place: str, rel: str, *, make: bool = False) -> Path | str:
    """The new path of the copy under `base`, or why there is none: a link or anything but a directory on its way under
    `base`, or something already at it. Only with `make` (once the file is accepted) is each missing directory made
    (0700); `OSError` when one cannot be."""
    here = base
    for name in (place, *rel.split("/")[:-1]):
        here = here / name
        try:
            info = os.lstat(here)
        except FileNotFoundError:
            if not make:
                continue
            try:
                os.mkdir(here, 0o700)
                continue
            except FileExistsError:  # another fetch under the same base made it between the lstat and the mkdir
                info = os.lstat(here)
        if not stat.S_ISDIR(info.st_mode):
            return "a link or a file on the way under the base"
    target = here / rel.rsplit("/", 1)[-1]
    return "something is already at the destination" if os.path.lexists(target) else target


class BehindRoot:
    """A host for `copyout` over a container's /tmp, which only root reaches, through its init's root: the driver
    cannot tell whether it exists, so it is taken to. Every run of the copy helper pins the init first
    (`copyhelper.pin`): `/proc/<pid>` held by a descriptor, the container's id shown in its `cgroup` read through it,
    and `tmp` reached from its root through it, so a pid another process took is never followed; a process that is not
    the container's fails the copy."""

    def __init__(self, host: Any, pid: int, container: str) -> None:
        self._host = host
        self._pin = {"proc": str(PROC), "pid": pid, "container": container, "under": TMP}

    def exists(self, path: str | Path) -> bool:
        return True

    def run(self, argv: Any, timeout_s: float, *, sudo: bool = False, input: str | None = None) -> Any:
        return self._host.run(argv, timeout_s, sudo=sudo, input=input)

    def copy_helper(self, operation: str, request: dict[str, Any], timeout_s: float) -> Any:
        return copyout._helper(self._host, operation, {**request, "pin": self._pin}, timeout_s)


def precheck(
    host: Any, root: Path, rel: str, *, max_bytes: int, restore_locked: bool = False
) -> copyout._Output | None:
    """`rel` of `root` as one listing shows it, checked as the collection checks one (`copyout.check`), nothing copied
    yet; None when it is absent; `copyout.UnsafeOutput` for what cannot be copied safely, anything but one regular file
    included."""
    if not host.exists(root):
        return None
    entries = copyout.list_tree(host, root, restore_locked=restore_locked)
    outputs, refused = copyout.check(entries, [rel], max_bytes=max_bytes)
    if refused:
        raise copyout.UnsafeOutput(refused)
    out = outputs[rel]
    if out.present and (out.dirs or out.files != 1):
        raise copyout.UnsafeOutput([copyout.Refusal(rel, DIRECTORY)])
    return out if out.present else None


def copy_one(
    host: Any,
    root: Path,
    rel: str,
    dst: Path,
    *,
    accepted: Callable[[], None],
    made: Made | None,
    max_bytes: int,
    restore_locked: bool = False,
) -> bool:
    """Copy the one regular file `rel` of `root` to the new path `dst` from one listing (`precheck`), `accepted()`
    called once it is found and accepted, before anything is written; the copy helper copies only the object listed
    (its device, inode, kind and size, `_copy`), `made` told the file it created, and the copy is verified
    (`copyout.verify`). Whether it was there; raises as `copyout.copy_tree` does, but removes nothing: the caller
    removes what `made` was told (`_drop`)."""
    out = precheck(host, root, rel, max_bytes=max_bytes, restore_locked=restore_locked)
    if out is None:
        return False
    accepted()
    _copy(host, root, out, dst, made)
    why = copyout.verify(dst, out)
    if why is not None:
        log.error("a fetched copy was refused after it was made: %s", why)
        raise copyout.CopyMismatch(f"a copy out of the sandbox is not what was listed: {why}")
    return True


def _copy(host: Any, root: Path, out: copyout._Output, dst: Path, made: Made | None) -> None:
    """`copyout._copy`'s copy through the same helper, but removing nothing, so a file another put at `dst` (its
    `O_EXCL` creation fails) is never taken: with `made` the helper says which file it created anew, its device and
    inode, and `made` is told before anything else, even when the copy then fails. Without `made` (a copy into the
    collection's own staging directory, removed with it) nothing is asked."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    request = {
        "root": str(root),
        "parts": list(out.parts),
        "dest": str(dst),
        "uid": os.getuid(),
        "gid": os.getgid(),
        "ancestors": [list(key) for key in out.ancestors],
        "expect": [[*key, count] for key, count in out.expect.items()],
    }
    if made is not None:
        request["report_created"] = True
    done = copyout._helper(host, "copy", request, copyout.COPY_TIMEOUT_S)
    key = _created(done.stdout) if made is not None else None
    if key is not None:
        made(*key)
    if done.returncode == 0:
        if made is not None and key is None:
            raise SandboxError("the copy helper did not name the file it made")
        return
    log.error("copying a fetched file failed (%s): %s", done.returncode, describe_stderr(done.stderr))
    if done.returncode == 3:  # the helper found an object the listing did not show, and stopped
        raise copyout.CopyMismatch("a copy out of the sandbox is not what was listed: the tree changed after it")
    raise SandboxError("copying a file out of the sandbox failed")


def _created(stdout: str | None) -> tuple[int, int] | None:
    """The device and inode of the file the copy helper said it created, or None when it said none."""
    match = CREATED.fullmatch(stdout or "")
    return (int(match[1]), int(match[2])) if match else None


def place(staged: Path, dst: Path, made: Made) -> None:
    """Put the driver's own verified copy `staged` at the new path `dst`: created anew (`O_EXCL`, never through a link)
    and `made` told it before a byte is written, so a file another put at `dst` is never replaced, as a rename would
    replace it, nor taken for this fetch's; then given the copy helper's mode, its bytes counted against `staged`'s."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
    with (
        os.fdopen(os.open(staged, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC), "rb") as source,
        os.fdopen(os.open(dst, flags, 0o600), "wb") as target,
    ):
        info = os.fstat(target.fileno())
        made(info.st_dev, info.st_ino)
        shutil.copyfileobj(source, target, CHUNK)
        target.flush()
        os.fchmod(target.fileno(), 0o644)
        if os.fstat(target.fileno()).st_size != os.fstat(source.fileno()).st_size:
            raise SandboxError("a fetched copy was not placed whole")


def fetch_one(
    path: object,
    base: str | Path,
    *,
    refused: str | None,
    copy: Callable[[str, str, Path, Callable[[], None], Made], bool],
    token: str,
) -> Path | None:
    """The module's docstring: `refused` says why the run's files cannot be fetched now (`not_ready`); `copy(place, rel,
    dst, accepted, made)` copies one file of the run (`copy_one`, which calls `accepted` before it writes and tells
    `made` the file it creates), returns whether it was there, raises `copyout.UnsafeOutput` or `Unavailable` for a
    refusal and `SandboxError` for the harness's own failure."""
    base = Path(base)
    made: tuple[int, int] | None = None  # the file this fetch created at its destination: the only one it removes
    try:
        base = base.absolute()  # once, before anything: the root copy helper works from the pinned /tmp
        held_in_path = bool(token) and isinstance(path, str) and token in path
        where = refused or (PATH_HELD if held_in_path else locate(path))
        if isinstance(where, str):
            return _refused(base, path, where, token)
        place, rel = where
        found = destination(base, place, rel)
        if isinstance(found, str):
            return _refused(base, path, found, token)

        def accepted() -> None:  # the file is found and accepted: the directories on its way are made
            base.mkdir(parents=True, exist_ok=True)
            if destination(base, place, rel, make=True) != found:
                raise SandboxError("the fetch's destination changed under the base")

        def created(device: int, inode: int) -> None:  # from here on, that file at `found` is this fetch's to remove
            nonlocal made
            made = (device, inode)

        try:
            there = copy(place, rel, found, accepted, created)
        except copyout.UnsafeOutput as unsafe:  # the agent's own doing
            return _refused(base, path, ", ".join(sorted({r.what for r in unsafe.refused})), token)
        except Unavailable as gone:
            return _refused(base, path, str(gone), token)
        if not there:
            _note(base, path, "absent", token)
            return None
        size, digest, held = scan(found, token)
        if held:
            if not _drop(found, made):
                raise SandboxError("a fetched copy that holds the data-path token could not be removed")
            made = None
            return _refused(base, path, CONTENT_HELD, token)
        _note(base, path, "copied", token, size=size, digest=digest)
        return found
    except (SandboxError, OSError) as failed:
        if made is not None:
            _drop(found, made)
        why = describe_error(failed)
        log.error("a fetch failed: %s", why)
        with contextlib.suppress(SandboxError):  # a record that cannot be written is logged by `_note`; this raises
            _note(base, path, f"failed:{why}", token)
        raise kinds.collection_error("a fetched file", why) from None


def scan(path: Path, token: str) -> tuple[int, str, bool]:
    """The copy's size, its sha256 and whether it holds `token`, in one pass by chunks, never following a link."""
    digest, size, held, tail = hashlib.sha256(), 0, False, b""
    needle = token.encode()
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC), "rb") as handle:
        while block := handle.read(CHUNK):
            digest.update(block)
            size += len(block)
            if needle and not held:
                window = tail + block
                held = needle in window
                tail = window[1 - len(needle) :] if len(needle) > 1 else b""  # what a token across chunks needs
    return size, digest.hexdigest(), held


def _refused(base: Path, path: object, why: str, token: str) -> None:
    log.warning("a fetch was refused: %s", why)
    _note(base, path, f"refused:{why}", token)
    return None


def _note(
    base: Path, path: object, outcome: str, token: str, *, size: int | None = None, digest: str | None = None
) -> None:
    """Append the fetch's whole line to `base/fetched.jsonl`, a regular file of one link opened never through a link
    and never waiting on a FIFO; `SandboxError` when it cannot be. A line written in part is cut off again when the
    record grew by that part alone (nothing else appended meanwhile), so the next line stays whole."""
    shown = path[: copyout.SHOWN_NAME_CHARS] if isinstance(path, str) else None
    if token and isinstance(path, str) and token in path:
        shown = WITHHELD
    line = json.dumps({"path": shown, "outcome": outcome, "bytes": size, "sha256": digest}, sort_keys=True) + "\n"
    data = line.encode()
    flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
    try:
        base.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(base / RECORD, flags, 0o600)
        try:
            info = os.fstat(descriptor)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise SandboxError("the fetch record is not a regular file of one link")
            written = os.write(descriptor, data)
            if written != len(data):
                if os.fstat(descriptor).st_size == info.st_size + written:  # the part is this line's alone
                    os.ftruncate(descriptor, info.st_size)
                raise SandboxError("the fetch record took part of its line")
        finally:
            os.close(descriptor)
    except (SandboxError, OSError) as error:
        log.error("a fetch could not be recorded: %s", describe_error(error))
        raise SandboxError(f"the fetch could not be recorded ({describe_error(error)})") from None


def _drop(path: Path, made: tuple[int, int] | None) -> bool:
    """Remove the copy this fetch created at `path` (`made`, its device and inode), never anything else: a file another
    put there stays. Whether nothing of this fetch's is left there: only its removal, or an absence the system confirms
    (`FileNotFoundError`), shows that. Any other error (a directory that cannot be searched hides the file from a check
    without removing it), or another object at `path`, is a copy that could not be removed, logged."""
    if made is None:
        return True
    try:
        info = os.lstat(path)
        if (info.st_dev, info.st_ino) != made or not stat.S_ISREG(info.st_mode):
            log.error("a fetched copy could not be removed: another object is at its path")
            return False
        os.unlink(path)
    except FileNotFoundError:
        return True
    except OSError as error:
        log.error("a fetched copy could not be removed: %s", describe_error(error))
        return False
    return True


__all__ = [
    "COLLECTED",
    "RECORD",
    "BehindRoot",
    "Unavailable",
    "copy_one",
    "destination",
    "fetch_one",
    "locate",
    "not_ready",
    "place",
    "precheck",
    "scan",
]
