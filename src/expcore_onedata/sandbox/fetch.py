# Provenance: new
"""One file the agent left outside the collected outputs, copied out after the collection on request: `Sandbox.fetch`.

A study's harness may find in a run's read log that the agent's script named its result at a path under `/tmp`, or under
`/work` but outside the collected `/work/output`. `fetch(path, base)` copies that one file out, after `collect` and
before `stop`: the run's files still exist, and nothing of the agent's runs (the collection quiesced it; an `exec` after
the collection voids it for a fetch). It is collection only: no cell runs and nothing is added to the sandbox; the only
processes are the collection's own copy helper (as root on Docker; as the driver on Apptainer, with `work_disk =
"image"` in the collection's one-shot execs of the image, each mounting it anew as the collection's do); the only change
to the run's files is the collection's own (on Apptainer, the owner's read bit given back to an entry of /work the agent
locked, `copyhelper.py`); nothing of it goes in the run's metadata; and nothing of the agent's runs to observe it.

* `path` is the absolute path the agent saw, read lexically (`locate`): under `/tmp`, or under `/work` but not under
  `/work/output`; no empty, '.' or '..' name, no NUL, no name longer than `NAME_MAX` bytes and no path longer than
  `copyout.MAX_PATH_BYTES`. Anything else is refused.
* The copy is the collection's own (`copyout`): listed and checked first (`precheck`), so a link on the way or as the
  file, a FIFO, socket or device, another file system, a file with another link, more bytes than the file system it lies
  on holds (`work_disk_bytes` for /work, `tmp_bytes` for /tmp), and a directory are refused before anything is copied;
  then copied by the copy helper, which never follows a link, and verified.
* It lands at `base/tmp/<path under /tmp>` or `base/work/<path under /work>`, a new regular file: every directory under
  `base` on its way is a directory, never a link, or is made with mode 0700 (`destination`); one that already exists is
  refused.
* The copy is scanned for the data-path token, in one pass with its sha256: one that holds it is removed, and the fetch
  returns None (a secret is never evidence, O05).
* Each call appends one line to `base/fetched.jsonl` (`RECORD`): the path asked for (cut at `copyout.SHOWN_NAME_CHARS`,
  withheld when it holds the token), its outcome (`copied`, `absent`, `refused:<why>` or `failed:<why>`), and for a copy
  its bytes and sha256. A copy that cannot be recorded is removed.

What the agent did (no such file, a link, a special file, a directory) and a request that is not one (a path outside
both, a link under `base`, a run not collected, or stopped) return None. The harness's own failure (a copy command that
fails, a copy that is not what was listed, a container that cannot be frozen or changed under the copy) raises
`InfraError` of kind `output_collection`, as the collection's does (`kinds.collection_error`). Log lines name no path of
the agent's.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import stat
from collections.abc import Callable
from pathlib import Path
from typing import Any

from expcore_onedata.sandbox import copyout, kinds
from expcore_onedata.sandbox.api import SandboxError
from expcore_onedata.sandbox.hostops import describe_error

log = logging.getLogger(__name__)

TMP, WORK = "tmp", "work"  # the two places a fetch reads, by the first name of the path the agent saw
COLLECTED = "output"  # /work/output: what the collection copies, never fetched
RECORD = "fetched.jsonl"
NAME_MAX = 255  # bytes of one name: a longer one cannot exist
CHUNK = 1 << 20
PROC = Path("/proc")
DIRECTORY = "directory"
WITHHELD = "<withheld: it holds the data-path token>"
NOT_COLLECTED = "the run is not collected"
STOPPED = "the sandbox is stopped"


class Unavailable(SandboxError):
    """The place a file would be read from does not exist any more (a container that is not running): None."""


def not_ready(collected: bool, stopped: bool) -> str | None:
    """Why the run's files cannot be fetched now, or None: only after a collection and before the stop."""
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


def destination(base: Path, place: str, rel: str) -> Path | str:
    """The new path of the copy under `base`, its directories made (0700), or why there is none: a link or anything but
    a directory on its way under `base`, or something already at it. `OSError` when a directory cannot be made."""
    here = base
    for name in (place, *rel.split("/")[:-1]):
        here = here / name
        try:
            info = os.lstat(here)
        except FileNotFoundError:
            os.mkdir(here, 0o700)
            continue
        if not stat.S_ISDIR(info.st_mode):
            return "a link or a file on the way under the base"
    target = here / rel.rsplit("/", 1)[-1]
    return "something is already at the destination" if os.path.lexists(target) else target


class BehindRoot:
    """A host for `copyout` over a root only root can reach (a container's /tmp through /proc): the driver cannot tell
    whether it exists, so it is taken to, and the copy helper, which runs as root, fails when it does not."""

    def __init__(self, host: Any) -> None:
        self._host = host

    def exists(self, path: str | Path) -> bool:
        return True

    def run(self, argv: Any, timeout_s: float, *, sudo: bool = False, input: str | None = None) -> Any:
        return self._host.run(argv, timeout_s, sudo=sudo, input=input)


def precheck(host: Any, root: Path, rel: str, *, max_bytes: int, restore_locked: bool = False) -> bool:
    """Whether `rel` of `root` is there to copy, from a listing checked as the collection checks one (`copyout.check`),
    nothing copied yet; `copyout.UnsafeOutput` for what cannot be copied safely, a directory included."""
    if not host.exists(root):
        return False
    entries = copyout.list_tree(host, root, restore_locked=restore_locked)
    outputs, refused = copyout.check(entries, [rel], max_bytes=max_bytes)
    if refused:
        raise copyout.UnsafeOutput(refused)
    if outputs[rel].dirs:
        raise copyout.UnsafeOutput([copyout.Refusal(rel, DIRECTORY)])
    return outputs[rel].present


def copy_one(host: Any, root: Path, rel: str, dst: Path, *, max_bytes: int, restore_locked: bool = False) -> bool:
    """Copy the one regular file `rel` of `root` to the new path `dst` (`precheck`, then `copyout.copy_tree`, which
    lists and checks again); whether it was there. Raises as `copy_tree` does."""
    if not precheck(host, root, rel, max_bytes=max_bytes, restore_locked=restore_locked):
        return False
    copied = copyout.copy_tree(host, root, [(rel, dst)], max_bytes=max_bytes, restore_locked=restore_locked)
    return copied[rel] is not None


def fetch(
    path: object, base: str | Path, *, refused: str | None, copy: Callable[[str, str, Path], bool], token: str
) -> Path | None:
    """The module's docstring: `refused` says why the run's files cannot be fetched now (`not_ready`); `copy(place, rel,
    dst)` copies one file of the run (`copy_one`), returns whether it was there, raises `copyout.UnsafeOutput` or
    `Unavailable` for a refusal and `SandboxError` for the harness's own failure."""
    base = Path(base)
    where = locate(path) if refused is None else refused
    if isinstance(where, str):
        return _refused(base, path, where, token)
    place, rel = where
    dst: Path | None = None
    try:
        base.mkdir(parents=True, exist_ok=True)
        found = destination(base, place, rel)
        if isinstance(found, str):
            return _refused(base, path, found, token)
        dst = found
        try:
            there = copy(place, rel, dst)
        except copyout.UnsafeOutput as unsafe:  # the agent's own doing
            return _refused(base, path, ", ".join(sorted({r.what for r in unsafe.refused})), token)
        except Unavailable as gone:
            return _refused(base, path, str(gone), token)
        if not there:
            _note(base, path, "absent", token)
            return None
        size, digest, held = scan(dst, token)
        if held:
            _drop(dst)
            return _refused(base, path, "it holds the data-path token", token)
        if not _note(base, path, "copied", token, size=size, digest=digest):
            raise SandboxError("the fetch could not be recorded")
        return dst
    except (SandboxError, OSError) as failed:
        if dst is not None:
            _drop(dst)
        why = describe_error(failed)
        log.error("a fetch from /%s failed: %s", place, why)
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
) -> bool:
    """Append the fetch's line to `base/fetched.jsonl` (never through a link); whether it was written."""
    shown = path[: copyout.SHOWN_NAME_CHARS] if isinstance(path, str) else None
    if token and isinstance(path, str) and token in path:
        shown = WITHHELD
    line = json.dumps({"path": shown, "outcome": outcome, "bytes": size, "sha256": digest}, sort_keys=True) + "\n"
    try:
        base.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(
            base / RECORD, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600
        )
        try:
            os.write(descriptor, line.encode())
        finally:
            os.close(descriptor)
    except OSError as error:
        log.error("a fetch could not be recorded: %s", describe_error(error))
        return False
    return True


def _drop(path: Path) -> None:
    """Remove a copy that is not handed on (the driver's own, a directory of it included); a failure is logged."""
    try:
        if os.path.isdir(path) and not os.path.islink(path):
            shutil.rmtree(path)
        else:
            path.unlink(missing_ok=True)
    except OSError as error:
        log.error("a fetched copy could not be removed: %s", describe_error(error))


__all__ = [
    "COLLECTED",
    "RECORD",
    "BehindRoot",
    "Unavailable",
    "copy_one",
    "destination",
    "fetch",
    "locate",
    "not_ready",
    "precheck",
    "scan",
]
