# Provenance: new
"""The operator's list of the runs that `recover-run --recollect` may set aside: one plain text file, read once.

The file names the runs whose result the harness lost, one run key per line; a blank line and a line that starts with
`#` (after the spaces around it are taken off) say nothing. It is read through one file descriptor opened without
following a link, must be a regular file of at most `MAX_BYTES` and valid UTF-8, and its SHA-256 is the digest of the
bytes that were read, which the recovery's event records. A refusal is condition 6 of `recover-run` (`RecoverRefused`;
a failing `fstat` or read of the open file is one too, never a raw `OSError`), decided before the ledger is opened, so a
bad list costs no reading of the ledger or the sealed final.
"""

import hashlib
import os
import stat
from dataclasses import dataclass
from pathlib import Path

from expcore.campaign.elastic.records import RecoverRefused

MAX_BYTES = 1 << 20  # a list of the runs an operator sets aside is a few hundred lines; a larger file is not one
CONDITION = "condition 6 (recollect list)"


@dataclass(frozen=True)
class RunList:
    """What the list said when it was read: its path, the SHA-256 of the bytes that were read and its run keys."""

    path: Path
    sha256: str
    keys: frozenset[str]


def _refused(why: str) -> RecoverRefused:
    return RecoverRefused(f"{CONDITION}: {why}")


def _read_bytes(path: Path) -> bytes:
    """The bytes of the regular file at `path`, read once, never through a link and never more than `MAX_BYTES`."""
    try:
        if stat.S_ISLNK(os.lstat(path).st_mode):
            raise _refused(f"{path} is a symbolic link: it is a regular file, never followed")
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError as error:
        raise _refused(f"{path} cannot be opened ({type(error).__name__}: {error.strerror or error})") from None
    try:
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise _refused(f"{path} is not a regular file")
            handle = os.fdopen(fd, "rb")  # the descriptor is the handle's from here
        except BaseException:
            os.close(fd)
            raise
        with handle:
            data = handle.read(
                MAX_BYTES + 1
            )  # one byte more than the cap shows a file that is over it, however it grew
    except (
        OSError
    ) as error:  # the file is open: a failing fstat or read is the same refusal as a file that did not open
        raise _refused(f"{path} cannot be read ({type(error).__name__}: {error.strerror or error})") from None
    if len(data) > MAX_BYTES:
        raise _refused(f"{path} is larger than {MAX_BYTES} bytes: it is not a list of run keys")
    return data


def keys_of(text: str) -> frozenset[str]:
    """The run keys of the text of a list: one per line, the spaces around each taken off, blank lines and lines that
    start with `#` left out."""
    lines = (line.strip() for line in text.split("\n"))
    return frozenset(line for line in lines if line and not line.startswith("#"))


def read_run_list(path: Path) -> RunList:
    """Read the list at `path` once. Refused (`RecoverRefused`, condition 6) unless it is a regular file, never a link,
    of at most `MAX_BYTES`, that is valid UTF-8."""
    path = Path(path)
    data = _read_bytes(path)
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise _refused(f"{path} is not UTF-8 text") from None
    return RunList(path, hashlib.sha256(data).hexdigest(), keys_of(text))


def require_run(listing: RunList, run_key: str) -> None:
    """Refuse (`RecoverRefused`, condition 6) unless `run_key` is one of the list's run keys."""
    if run_key not in listing.keys:
        raise _refused(
            f"run {run_key} is not in the list {listing.path} ({len(listing.keys)} run keys, SHA-256 "
            f"{listing.sha256}): the operator names each run to set aside"
        )


__all__ = ["CONDITION", "MAX_BYTES", "RunList", "keys_of", "read_run_list", "require_run"]
