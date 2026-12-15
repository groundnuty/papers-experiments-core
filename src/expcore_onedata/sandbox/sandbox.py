# Provenance:
#   source: icsa-2027-experiments @ 6fc798cf6ef196700854d6ff3ec0d353da030e85, icsa/sandbox/sandbox.py, blob 6e2fc30132ac38e62270de4bf334f100e1d85d40
#   import: sanitised with study-token map 60f68a1c2af4b0fc87651bf88bc2e52f8aed546687dd3099f912a69a027ddf59
#   changes: see the history of this file from its import commit
"""One sandboxed run: container lifecycle, exec, collect, metadata, over an injectable `HostOps`.

Per run, named `<prefix>-<id>` where the id starts with the lease key when there is one:
  * a loop-mounted disk of the configured size, mounted at /work (the home and working directory of the unprivileged
    user; ENOSPC beyond the quota);
  * an INTERNAL docker network from the dedicated pool (no route out) holding the agent container, and in REST mode the
    gate container, the agent's only network peer (O14);
  * REST data path: the data gate (gate.py, gatepolicy.py, gateboundary.py), whose files are mounted from this package,
    read-only. It holds the token, read at its start from a file bound into it alone, and adds it to the requests it
    forwards, and no answer it passes back holds the token; the agent holds no credential, only the placeholder token
    the published client needs to start (O23), which the gate drops. The agent trusts the run's CA through the CA
    variables, each declared trust path and its image's certifi bundle, which the published client verifies against:
    one-shot containers of the agent image find that bundle and read each one, and the run's copy with the CA appended
    is mounted over it read-only;
  * mount data path: a oneclient sidecar that owns the mount and the token (from a file bound into it alone), exported
    read-only to the agent through bind propagation; the agent has neither the token, nor FUSE, nor a route to any host.
    oneclient's log goes to `LOG_DIR` of the run's directory (owner-only, a bind), so it is part of the run's evidence
    and is read from the host: `docker cp` from a running sidecar or gate is never used, since it re-mounts the
    container's binds;
  * no token is ever given to docker, so `docker inspect` shows none, and the host's file of it goes once its holder has
    started and again at every teardown (`_write_token_file`, `_remove_token_files`); a run killed outright before that
    leaves it until the next start on the root removes it (`reap.reap_token_files`). Each secret is bound with
    `--mount`, which refuses a missing source where `-v` makes a directory of it (`containers.bind`);
  * the read-log channel, when the platform pins its collector (`readlog_collector_sha256`; `readlog_channel`, Linux
    only): a collector container with no
    network that the agent's scripts log their reads to through a socket directory bound read-only into the agent. Its
    log is bound into the collector alone, read once at the collection after the collector was stopped with SIGTERM
    (so that it writes its end line), scanned for the token and exposed as `read_log()`;
  * no data path: neither;
  * the agent container: read-only root, all capabilities dropped, no-new-privileges, fixed cpus, memory and pids;
  * each read-only input of the spec: copied into the run's directory, hashed into the metadata, and mounted read-only
    in the agent from that copy (inputs.py, O20).

The data path is read-only in every condition (O05). The token is examined by `tokens.py` before it gets here; the gate
passes only reads; the mount and the root filesystem are read-only, and `start` proves the last two by trying to write
and requiring the refusal, so a sandbox whose root or mount is writable is never handed out; a read-only input is
proved the same way, every change refused with EROFS, and hashed again. Images are started by the
resolved id they were pinned to, and a moved tag refuses the start before anything is created (O13). Teardown runs on
every path that ends a sandbox, in order, and is verified (O15).
"""

from __future__ import annotations

import contextlib
import errno
import ipaddress
import json
import logging
import os
import re
import secrets
import stat
import sys
import threading
import time
import uuid
import warnings
from collections.abc import Callable, Iterator, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from expcore.config.loading import ConfigError
from expcore_onedata import tls
from expcore_onedata.fault_drain import GATE, MOUNT
from expcore_onedata.readlog import facts as readlog_facts
from expcore_onedata.readlog import reader as readlog_reader
from expcore_onedata.sandbox import (
    attribution,
    cellhost,
    cellresolv,
    copyout,
    directio,
    gatelog,
    gatepolicy,
    hostfacts,
    hostops,
    infrafacts,
    inputs,
    iomode,
    kinds,
    netpool,
    reap,
    tokenfiles,
)
from expcore_onedata.sandbox import deadline as DL
from expcore_onedata.sandbox import fetch as FETCH
from expcore_onedata.sandbox import infradeath as ID
from expcore_onedata.sandbox import readlog_channel as RL
from expcore_onedata.sandbox import remount as RM
from expcore_onedata.sandbox import teardown as TD
from expcore_onedata.sandbox import termination as TERM
from expcore_onedata.sandbox.api import (
    RAN,
    DataPathMode,
    ExecResult,
    ReadOnlyInput,
    SandboxError,
    SandboxIntegrityError,
    SandboxSpec,
    StartRefused,
)
from expcore_onedata.sandbox.cells import OUTPUT_CAP_BYTES as CELL_OUTPUT_CAP_BYTES
from expcore_onedata.sandbox.cells import CellRunner
from expcore_onedata.sandbox.completion import ExecIncomplete
from expcore_onedata.sandbox.containers import (
    GATE_CA_PATH,
    GATE_TOKEN_PATH,
    READLOG_READY,
    SIDECAR_LOG_DIR,
    Names,
    agent_run_args,
    certifi_bundle,
    certifi_probe_args,
    collector_run_args,
    extra_args_record,
    gate_run_args,
    gate_upstreams,
    image_config_record,
    sidecar_abort_args,
    sidecar_options,
    sidecar_run_args,
    trust_targets,
)
from expcore_onedata.sandbox.dockerdiag import DockerDiagnosis
from expcore_onedata.sandbox.hostops import HostOps, describe_error, describe_stderr, stderr_digest
from expcore_onedata.sandbox.observe import Observer
from expcore_onedata.sandbox.oneclient_args import DIRECT
from expcore_onedata.sandbox.oneclient_build import sidecar_build
from expcore_onedata.sandbox.oneclient_log import summarize as summarize_oneclient_log
from expcore_onedata.sandbox.registry import DEFAULT, Registry
from expcore_onedata.sandbox.settings import SandboxSettings

log = logging.getLogger(__name__)

RUN_KEY = re.compile(r"[\x21-\x7e]{1,200}")  # it becomes an HTTP header value at the gate
GATE_FILES = Path(__file__).resolve().parent  # gate.py and its siblings are mounted from here into the gate container
MOUNT_RECORDS = "_mounts"  # under the work root: one <sid>.json per sandbox, the mounts it made (C19)
TOKEN_FILE = Path("sidecar-secret", "oneclient-token")  # under the run directory, owner-only, while the sidecar starts
GATE_TOKEN_FILE = Path("gate-secret", "gate-token")  # likewise while the gate starts, owned by the gate's user
LOG_DIR = "oneclient-log"  # under the run directory, owner-only: the sidecar's oneclient logs here, kept as evidence
GATE_STOP_WAIT_S = 3.0  # how long `collect` waits for a gate that was sent SIGTERM; the gate's own budget is 1 s
RUN_START_POLLS = 50  # reads of the gate's log, 0.1 s apart, for the mark of the run's start it was signalled to write
INIT_SLEEP_POLLS = 50  # reads of the agent's cgroup, 0.1 s apart, for the `sleep` its init starts (O34)
TEARDOWN_TROUBLE = ("GATE TEARDOWN INCOMPLETE", "GATE TEARDOWN FAILED", "GATE TEARDOWN LINE FAILED")  # gate.teardown
MOUNT_NOT_THROUGH_GATE = "mount_not_through_gate"  # a mount's reads go through oneclient: no gate counts them (O22)
NOT_COLLECTED = "gate_not_collected"  # the gate has not been stopped by a collection: its log may still grow (O22)
MOUNT_WAIT_S = 60.0
READLOG_POLLS = (
    100  # reads of the collector's state, 0.1 s apart, for its ready line, and again for its exit after a signal
)
READ_ONLY_PROBE = (
    "try:\n"
    "    open({path!r}, 'w').close()\n"
    "except OSError as e:\n"
    "    print('blocked', e.errno)\n"
    "else:\n"
    "    print('WRITABLE')\n"
)


class DockerSandbox:
    """The `Sandbox` of the platform layer, over docker. Build it with `start`; stop it with `stop` (or `with`)."""

    _collected = False  # a collection succeeded and no cell ran since: what `fetch` waits for
    _execs = 0  # execs under way: a fetch meanwhile is refused
    _exec_generation = 0  # one more at each exec's start and end: a collection compares it with what it noted first
    _collections = 0  # collections under way: one that ends while another runs makes nothing fetchable

    def __init__(
        self,
        host: HostOps,
        settings: SandboxSettings,
        spec: SandboxSpec,
        *,
        registry: Registry = DEFAULT,
        waits: TD.Waits | None = None,
        sample_period_s: float | None = 1.0,
        sleep: Callable[[float], None] = time.sleep,
        config_sha256: str | None = None,
        clock: Callable[[], float] = time.monotonic,
        output_cap_bytes: int = CELL_OUTPUT_CAP_BYTES,
    ) -> None:
        self._output_cap = output_cap_bytes  # what is kept of each of a cell's output streams (O43)
        self.host, self.s, self.spec, self.registry = host, settings, spec, registry
        self.waits, self._sample_period, self._sleep = waits or TD.WAITS, sample_period_s, sleep
        self._clock = clock  # what a cell's deadline counts its graces and its margin by (O34), with `sleep`
        key = spec.lease_key or re.sub(r"[^A-Za-z0-9_.-]", "_", spec.run_key)[:48]
        self.sid = f"{key}-{uuid.uuid4().hex[:8]}"
        self.names = Names.make(settings.name_prefix, self.sid)
        self.dir = settings.work_root / self.sid
        self.labels = netpool.Labels(settings.label_namespace)
        self.obs = Observer(host, settings.agent_uid)
        self._mounts: list[Path] = []
        self._mount_log: list[dict[str, Any]] = []  # what the record file holds: each mount's path and identity
        self._refusals_seen = 0  # the data gate's refusals already handed back with a cell
        self._phase = threading.Lock()  # orders the agent's first cell, the harness's steps and the mark (O24)
        self._agent_began = False  # an agent's cell has been entered: no harness step or mark from then on
        self._steps_running = 0  # harness steps under way: no mark meanwhile
        self._containers: list[str] = []
        self._net: str | None = None
        # how far a stop under way has got, for `teardown_left` (O42): the phase it is in, and what it has shown gone
        self._teardown_step: str | None = None
        self._removed: set[str] = set()
        self._net_removed = False
        self._unmounted: set[Path] = set()
        self._ends: dict[str, float] = {}  # when the mount and the gate were shown gone, on `time.monotonic`
        self._watched: dict[str, dict[str, Any]] = {}
        self._meta: dict[str, Any] = {
            "run_key": spec.run_key,
            "data_path": spec.mode.value,
            "listing": spec.listing if spec.mode is DataPathMode.REST else None,  # the gate's listing mode (O21)
            "images": {},
            "tls": settings.tls.record(),  # the mode every client of the federation used, a bundle by its hash (O12)
            "certifi": None,  # a REST agent's: `run_ca_added`, or `not_in_image` (O23); never the bundle's path
            # each cell's deadline: `cell_deadlines`, each bounded by the margin past its cap (deadline.margin_s, O34)
            "cell_deadline": {"grace_s": settings.kill_grace_s, "margin_s": DL.margin_s(settings.kill_grace_s)},
        }
        self._meta_lock = threading.RLock()  # a cell's deadline writes here from its timer's thread (cells.py)
        self._facts = infrafacts.InfrastructureFacts(self._meta, self._meta_lock)  # the one writer of its facts (O89)
        self._evidence: list[Path] = []  # where `collect` wrote its evidence: never in the metadata, a host path
        if config_sha256:  # the configuration is named by its hash in a record, never by a value in it (O12)
            self._meta["platform_config_sha256"] = config_sha256
        self._stopped, self._stop_lock = True, threading.Lock()
        self._fetch_lock = threading.Lock()  # held by a fetch throughout; by `exec` and `collect` only to change state
        self._abandoned = (
            threading.Event()
        )  # set by `abandon`: the start thread is to stop creating things and clean up
        self._created, self._created_lock = 0, threading.Lock()  # counts what was registered; a stop compares it
        self._sampler_stop = threading.Event()
        self._cells: CellRunner | None = None
        self._ca_bytes: bytes | None = None  # the verified bytes of the platform's CA bundle, when a data path takes it
        self._ca_copy: Path | None = None  # the run's own read-only copy of them, which the containers mount
        self._inputs: tuple[ReadOnlyInput, ...] = ()  # the spec's read-only inputs, their sources resolved
        self._input_copies: list[tuple[Path, str]] = []  # each input's copy in the run's directory, and its path
        self._token_files: list[Path] = []  # the run's files of the token, on the host only while their holder starts
        # the oneclient sidecar's generations, the live one last: one at the start, one more for each restore after a cell's
        # deadline aborted the mount (O97). Each is what the record keeps of it, as the Apptainer host mount keeps it
        # (`wait_s`, `fusectl`, `abort`), and, once a restore has closed it, what its oneclient log showed (`io_mode`, and
        # for a direct mount `direct_lines`), read from the run's own log directory before the next one began
        self._gens: list[dict[str, Any]] = [{"wait_s": None, "fusectl": None, "abort": None}]
        # the read-log channel (`readlog_channel`): the nonce the collector is told, the one sender uid it accepts (the
        # declared agent uid: a cell runs as it), what the start made, and the log as the collection read it
        self._readlog_pin = settings.readlog_collector_sha256  # None: this run has no channel
        self.readlog_nonce = secrets.token_hex(16)
        self.readlog_expected_peer_uid = settings.agent_uid
        self._readlog: RL.Prepared | None = None
        self._readlog_bytes: bytes | None = None
        self._readlog_stopped = False  # the harness stopped the collector, once: its stop and its note stand
        self._readlog_collected = False  # the stopped collector's log was read AND scanned for the token, once
        self._readlog_token_hit = False  # that log held the token: every later collection fails the same way
        self.keep_evidence = False
        self._init_sleep: dict[str, Any] | None = None  # the agent's init's `sleep`, by pid and start time (O34)
        self._uptime0: float | None = None
        self.teardown_log: list[dict] = []

    # ------------------------------------------------------------------------------------------------ start
    @classmethod
    def start(cls, host: HostOps, settings: SandboxSettings, spec: SandboxSpec, **options: Any) -> DockerSandbox:
        """Check the spec and pin the images, then build the sandbox; a failure after anything exists stops it first."""
        self = cls(host, settings, spec, **options)
        self.begin()
        return self

    def abandon(self) -> None:
        """Ask a start that is running in another thread to stop creating things: it cleans up what it made and raises.
        The constructor has no effect on the host, so whoever holds the sandbox can call this and then `stop` it, even
        while `begin` is still inside a docker call (a cancelled launch, O15)."""
        self._abandoned.set()

    def _checkpoint(self) -> None:
        """Before each step that creates something: an abandoned start creates nothing more."""
        if self._abandoned.is_set():
            raise SandboxError("the start was abandoned")

    def _register_creation(self) -> None:
        """Count a resource about to be created: a `stop` that ran before it is not the last word on this sandbox."""
        with self._created_lock:
            self._created += 1

    def begin(self) -> None:
        """The blocking half of `start`: check, pin, build. A failure after anything exists stops it first."""
        TERM.raise_if_requested()  # a SIGTERM reached this process: nothing new starts
        self._validate()
        self._pin_images()  # a moved tag refuses the start (O13), before anything exists
        self._require_federation_network()  # likewise a network the sidecar would join and that is not there
        self._checkpoint()
        self._stopped = False  # from here, `stop` has something to verify
        self._meta["pending_cleanups_left"] = self.registry.drain()
        try:
            self._meta["reaped_orphans"] = netpool.reap_orphans(self.host, self.labels)  # never fails the start
        except Exception as e:
            self._meta["reaped_orphans"] = {"error": describe_error(e)}
        try:  # the files of the token that a run killed outright left on this root, which `reap_orphans` never touches
            self._meta["reaped_token_files"] = reap.reap_token_files(
                self.host, self.s.work_root, (TOKEN_FILE, GATE_TOKEN_FILE)
            )  # never fails the start
        except Exception as e:
            self._meta["reaped_token_files"] = {"error": describe_error(e)}
        try:
            self._build()
            self._checkpoint()
            TERM.register(self)  # before the check: a SIGTERM after it finds this sandbox in the list
            TERM.raise_if_requested()  # one that came during the start: stopped below, never handed out
        except BaseException as exc:
            self._cleanup_after(exc)
            raise

    def _validate(self) -> None:
        sp, s = self.spec, self.s
        if not RUN_KEY.fullmatch(sp.run_key):
            raise StartRefused("the run key must be 1 to 200 printable ASCII characters without spaces")
        if (sp.token is None) != (sp.mode is DataPathMode.NONE):
            raise StartRefused("a data path takes the data-path token, and no data path takes none")
        if sp.mode is not DataPathMode.NONE and sp.provider is None:
            raise StartRefused("a data path needs the agent's local provider")
        if sp.mode is DataPathMode.REST and sp.zone is None:
            raise StartRefused("a REST data path needs the zone")
        if sp.mode is DataPathMode.REST and s.federation is not None and s.federation.zone is None:
            raise StartRefused("a REST data path on [sandbox.federation] needs the zone's name on its network (zone)")
        if sp.mode is DataPathMode.REST and sp.token is not None and s.placeholder_token == sp.token.reveal():
            raise StartRefused(  # the agent's environment would hold the run's token (O05, O23)
                "[sandbox] placeholder_token is the run's data-path token: the agent may hold no credential"
            )
        if sp.mode is DataPathMode.MOUNT and (s.mount is None or s.oneclient is None):
            raise StartRefused("a mount data path needs [sandbox.mount] and the oneclient image")
        if sp.listing not in gatepolicy.LISTINGS or (
            sp.mode is not DataPathMode.REST and sp.listing != gatepolicy.PAGED
        ):
            raise StartRefused("the listing mode must be paged or complete, and complete is for a REST data path only")
        if cellhost.is_node_name(sp.node_names):  # O73: the neutral host name is never a node's
            raise StartRefused(cellhost.REFUSAL)
        if self._readlog_pin is not None:
            if not _linux():
                raise StartRefused(
                    "the read-log channel passes a Unix socket through a bind, which only a Linux host does"
                )
            if not RL.pin_matches(self._readlog_pin):  # before anything exists: no run on another collector than pinned
                raise StartRefused(
                    "[sandbox] readlog_collector_sha256 is not the read-log collector of this core: its SHA-256 differs"
                )
        if sp.mode is not DataPathMode.NONE and s.tls.ca_file is not None:
            try:  # the bytes the record names by their hash, read once: the containers get these and never the path
                self._ca_bytes = s.tls.bundle()
            except ConfigError as error:
                raise StartRefused(str(error)) from None
        if sp.mode is DataPathMode.MOUNT:
            self._require_storages()
        # in every data path, so an input never differs by condition; a declared one is hashed again here
        self._inputs = inputs.validate(sp.inputs, inputs.taken_paths(s), storages=inputs.storage_paths(s))

    def _require_storages(self) -> None:
        """Each storage a direct mount maps must be a directory on this host before anything exists (O40): docker's
        `--mount` would refuse it only once the sidecar starts. Named by its position, never by its id or path."""
        for position, (_, path) in enumerate(self.s.mount.storages):
            if not os.path.isdir(path):
                raise StartRefused(f"[sandbox.mount.storages] entry {position}: is not a directory on this host")

    def _images(self) -> dict[str, Any]:
        s, mode = self.s, self.spec.mode
        images = {"agent": s.agent}
        if mode is DataPathMode.REST or self._readlog_pin is not None:
            images["gate"] = s.gate  # the read-log collector runs on the gate's image, pinned like the gate's own
        if mode is DataPathMode.MOUNT:
            images["oneclient"] = s.oneclient
        return images

    def _pin_images(self) -> None:
        """Every image the sandbox starts must resolve to the id it is pinned to; never run another image (O13)."""
        for role, ref in self._images().items():
            resolved = self.host.image_id(ref.name)
            if resolved != ref.id:
                raise StartRefused(f"the {role} image no longer resolves to the id it is pinned to")
            self._meta["images"][role] = resolved

    def _require_federation_network(self) -> None:
        """A mount sidecar or a REST gate that joins `[sandbox.federation]`'s network needs it on this host: it is the
        federation's own deployment's, never the sandbox's to make, so one docker does not show refuses the start before
        anything exists (O15). Only a lookup by name: the network is never inspected for more, changed or removed."""
        federation = self.s.federation
        if self.spec.mode is DataPathMode.NONE or federation is None:
            return
        found = hostops.network_exists(self.host, federation.network)
        if found is None:
            raise StartRefused("docker could not say whether the network [sandbox.federation] names is on this host")
        if not found:
            raise StartRefused("the network [sandbox.federation] names is not on this host: bring the federation up")

    def _cleanup_after(self, exc: BaseException) -> None:
        """Stop what a failed start left. A cleanup that fails too is registered for the next start, and reachable on the
        exception, so whoever holds a lease on it can try again."""
        try:
            self.stop(force=self._abandoned.is_set())  # an abandoned start may have created more after a stop
        except Exception as e:
            self.registry.add_pending(self)
            exc.sandbox = self  # type: ignore[attr-defined]
            log.error("cleanup after a failed start was incomplete: %s", describe_error(e))

    # ------------------------------------------------------------------------------------------------ build
    def _build(self) -> None:
        s, _sp, mode = self.s, self.spec, self.spec.mode
        self._checkpoint()
        self._write_mount_record()  # before anything exists: a mount is never made that the probe cannot be told of
        self._register_creation()
        self.dir.mkdir(parents=True, exist_ok=False)
        if self._ca_bytes is not None:  # written once, from the bytes that were hashed, before any container exists
            self._ca_copy = tls.write_private_copy(self._ca_bytes, self.dir)
        self._input_copies = self._snapshot_inputs()  # copied and hashed before any container exists
        self._started = time.time()
        self._meta.update(host=self.host.host_facts(), started_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
        # O87: the host's OS release, glibc and kernel where an Apptainer run keeps its node's; recorded, never refused.
        # Merged in: the platform may have recorded a fact before the start (the federation's window, O86)
        self._facts.write(infrafacts.NODE, {"node": hostfacts.of_node(lambda: self.host.host_readings())})
        work = self.dir / "work"
        self._note_mount(work)  # registered before the mount (unmounting what never got mounted is harmless)
        self.host.make_quota_dir(self.dir / "work.img", work, s.limits.work_disk_bytes, s.agent_uid)
        self._note_mounted(work)
        hosts = self._gate_hosts() if mode is DataPathMode.REST else {}
        if mode is DataPathMode.REST:
            self._prepare_gate(hosts)
        self._checkpoint()
        subnet, tries = self._create_network()
        self._meta["network"] = {  # the position of the pool, never an address or the pool itself (O12)
            "pool": self._pool_position(subnet),
            "prefix": s.network.prefix,
            "attempts": tries,
        }
        self._checkpoint()
        if self._readlog_pin is not None:
            self._start_readlog()  # before the agent: its socket directory is bound into it, and its canary follows
            self._checkpoint()
        gate_ip = self._start_gate() if mode is DataPathMode.REST else None
        self._checkpoint()
        share = self._prepare_share() if mode is DataPathMode.MOUNT else None
        self._checkpoint()
        self._start_agent(work, share, gate_ip, list(hosts))  # binds the share before the FUSE mount is stacked on it
        if share is not None:
            self._checkpoint()  # an abandoned start writes no token and starts no sidecar
            self._start_mount(share)
            self._wait_agent_mount(share)
        self._init_sleep = self._identify_init_sleep()  # before any cell: a probe's process would be one more
        self._checkpoint()
        roles = {"agent": self.names.agent} | ({"gate": self.names.gate} if gate_ip else {})
        if self._readlog is not None:
            roles["readlog"] = self.names.readlog
        if share:
            roles["sidecar"] = self.names.sidecar
        escalation = DL.Escalation(
            s.kill_grace_s, self._abort_mount, sleep=self._sleep, clock=self._clock,
            restorable=self.spec.mode is DataPathMode.MOUNT,
            # whose block a survivor's wait is: the providers this run's own injection holds down when the verdict is
            # asked for, and the holder of each space, both from the spec (`SandboxSpec.held_down`, `space_holders`)
            attribute=attribution.attributer(self.spec.held_down, self.spec.space_holders),
        )  # fmt: skip
        self._cells = CellRunner(
            self.host, self.obs, self.names, s, self._meta, self.registry, roles, self._started, escalation,
            stop=self._stop_at_deadline, meta_lock=self._meta_lock, output_cap_bytes=self._output_cap,
        )  # fmt: skip
        self._cells.init_sleep = self._init_sleep
        if share:  # what the deadline reads a survivor of this run with: nothing without a mount, so never the agent's
            self._cells.diagnosis = DockerDiagnosis(
                self.host,
                waits=self.waits,
                mountpoint=lambda: TD.host_path(self.dir / "mount"),
                mount_path=str(s.mount.path),
                inputs=tuple(path for _, path in self._input_copies),
                clock=self._clock,
            )
        self._verify_read_only()
        self._verify_resolv()
        if share and s.mount.io_mode == DIRECT:
            self._verify_direct_io()
        self._verify_inputs()
        if self._readlog is not None:
            self._send_readlog_canary()  # the log's first record, from a cell of the agent's own uid, before any of its own
        self._cells.sample_pids()
        self._start_sampler()

    def _gate_hosts(self) -> dict[str, dict[str, Any]]:
        """The zone and the agent's pinned local provider: the gate serves these two and nothing else (O03, O05), by
        their names on `[sandbox.federation]`'s network when it is declared (`gate_upstreams`)."""
        return gate_upstreams(self.s, self.spec.zone, self.spec.provider)

    def _agent_zone_host(self) -> str:
        """The zone's name as the agent's client is given it (`ONEDATA_ONEZONE_HOST`): one the gate serves."""
        return self.s.federation.zone if self.s.federation is not None else self.spec.zone.host

    def _give_gate_its_tls(self, names: Sequence[str]) -> None:
        """The gate runs as root with every capability dropped but NET_BIND_SERVICE, so it reads only what root owns or
        anyone may read (#203). Each key it serves a name with is made owner-only and then root's, as its token file is
        (`_write_token_file`), so the gate loads it and no other user of the host can; each certificate, no secret, and
        the directory they are mounted from are made readable to anyone, whatever the driver's umask. The run's CA key
        stays the driver's, owner-only: the gate never reads it."""
        tls = self.dir / "tls"
        tls.chmod(0o755)
        (tls / "ca.pem").chmod(0o444)  # the run's CA certificate, bind-mounted into the agent: no secret
        for name in names:
            (tls / f"{name}.pem").chmod(0o444)
            key = tls / f"{name}.key"
            key.chmod(0o400)
            if self.host.run(["chown", "0:0", str(key)], 20, sudo=True).returncode != 0:
                raise SandboxError("the gate's TLS keys could not be given to the gate's user")

    def _prepare_gate(self, hosts: dict[str, dict[str, Any]]) -> None:
        self.host.make_ca(self.dir / "tls", list(hosts))
        self._give_gate_its_tls(list(hosts))
        (self.dir / "gatelog").mkdir()
        (self.dir / "gatelog").chmod(0o777)  # the gate runs as root without DAC_OVERRIDE
        (self.dir / "gatelog" / "requests.jsonl").touch()  # there from the start: a log that is missing is unreadable
        (self.dir / "gatelog" / "requests.jsonl").chmod(0o666)
        check = self.s.tls  # the platform's [tls]: the gate's upstream checks the federation's certificate as it says
        config = {
            "run_key": self.spec.run_key,
            "verify_ssl": not check.insecure,
            "log": "/var/gate/requests.jsonl",
            "tls_dir": "/etc/gate/tls",
            "hosts": hosts,
            "listing": self.spec.listing,  # paged, or every listing answered complete (O21)
            "token_file": GATE_TOKEN_PATH,  # where `gate_run_args` binds the run's file of the token, read-only
            # how long the gate waits for the upstream's next byte, the default's value when none is declared (O85)
            "upstream_read_timeout_s": self.s.gate_upstream_read_timeout_s,
        }
        if self._ca_copy is not None:
            config["upstream_ca_file"] = GATE_CA_PATH  # the run's copy, which `gate_run_args` mounts there read-only
        (self.dir / "gate.json").write_text(json.dumps(config), encoding="utf-8")
        (self.dir / "gate.json").chmod(0o444)  # no secret; the gate, root without DAC_OVERRIDE, reads it as anyone
        # the fact is what the file holds, read back, never what was meant (O85)
        given = json.loads((self.dir / "gate.json").read_text(encoding="utf-8"))["upstream_read_timeout_s"]
        self.record_infrastructure_fact(gatepolicy.UPSTREAM_READ_TIMEOUT_FACT, given, owner=infrafacts.GATE)

    def _pool_position(self, subnet: str) -> int | None:
        """Which pool of `[sandbox.network] pools`, by position in the file, a subnet was taken from."""
        net = ipaddress.ip_network(subnet)
        pools = hostops.strict_networks(self.s.network.pools)
        return next((i for i, pool in enumerate(pools) if net.subnet_of(pool)), None)

    # ------------------------------------------------------------------------------------------------ mount record
    def _record_file(self) -> Path:
        return self.s.work_root / MOUNT_RECORDS / f"{self.sid}.json"

    def _write_mount_record(self) -> None:
        """Write, crash-safely, the lease and the mounts of this sandbox: what a probe finds them by, wherever the
        directory has gone (C19). A mount is identified by its path and by its identity in the mount table, the mount
        id, device, source and type it was made with (`hostops.mount_identity`), which moving it does not change."""
        document = {"sid": self.sid, "lease": self.spec.lease_key, "mounts": self._mount_log}
        target = self._record_file()
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            temporary = target.with_suffix(".tmp")
            with open(temporary, "w", encoding="utf-8") as handle:
                handle.write(json.dumps(document, sort_keys=True))
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, target)
        except OSError as e:
            raise SandboxError(
                f"the record of the sandbox's mounts could not be written ({describe_error(e)})"
            ) from None

    def _note_mount(self, path: Path) -> None:
        """Register a mount point and record it, before the mount is made."""
        self._register_creation()
        self._mounts.append(path)
        self._mount_log.append({"path": str(path), "id": None, "dev": None, "source": None, "fstype": None})
        self._write_mount_record()

    def _note_mounted(self, path: Path) -> None:
        """Record the identity of the mount just made, as the table shows it now (C19): what the teardown and the probe
        look for, wherever the mount goes. A mount whose identity cannot be read could not be shown gone once moved, so
        the start fails."""
        try:
            table = hostops.parse_mountinfo(self.host.read_text("/proc/self/mountinfo"))
        except (OSError, SandboxError) as e:
            log.error("the identity of a new mount could not be read: %s", describe_error(e))
            raise SandboxError("the identity of a new mount could not be read") from None
        found = [m for m in table if m["mountpoint"] == str(path)]
        if not found:
            raise SandboxError("a new mount is not in the mount table")
        entry = next(e for e in self._mount_log if e["path"] == str(path))
        top = found[-1]  # the last one is the one on top
        entry.update(id=top["id"], dev=top["dev"], source=top["source"], fstype=top["fstype"])
        self._write_mount_record()

    def _identities(self) -> set[tuple[str, str, str, str]]:
        """The recorded identities of this sandbox's mounts (those it made; one registered and never made has none)."""
        return {i for e in self._mount_log if (i := hostops.mount_identity(e)) is not None}

    def _drop_mount_record(self) -> str | None:
        """Remove the record once nothing it names can be live (C19): the whole mount table, read now, shows none of
        its identities, wherever those mounts are, never judged by a path. A table that cannot be read, or an identity
        in it, keeps the record, and the reason the sandbox is not gone is returned. A mount that was never identified
        (its mount command failed, or its table could not be read when it was made: `_note_mounted`) has nothing to look
        for anywhere, and no path check shows where it went: its record is never removed here, so the probe keeps the
        lease held until an operator has verified that nothing of it is mounted and cleared it (`mountrecords`)."""
        try:
            table = hostops.parse_mountinfo(self.host.read_text("/proc/self/mountinfo"))
        except (OSError, SandboxError) as e:
            log.error("the mount table could not be read, so the record of the mounts is kept: %s", describe_error(e))
            return "the mount table could not be read, so the sandbox's mounts are not shown gone"
        ours = self._identities()
        if any(hostops.mount_identity(m) in ours for m in table):
            return "a mount of the sandbox is still in the mount table, wherever it is now"
        if any(hostops.mount_identity(e) is None for e in self._mount_log):
            log.error(
                "the mount record %s holds a mount that was never identified: it holds the lease until an operator "
                "verifies nothing of it is mounted and clears it (python -m expcore_onedata.sandbox.mountrecords)",
                self.sid.rsplit("-", 1)[-1],
            )
            return None
        try:
            self._record_file().unlink(missing_ok=True)
        except OSError as e:  # a record that stays only makes the probe look again, at a table with nothing of ours
            log.error("the record of the sandbox's mounts could not be removed: %s", describe_error(e))
        return None

    def _register_container(self, name: str) -> None:
        """Remember a container before it is created, so that no interrupt leaves one that `stop` misses."""
        self._register_creation()
        self._containers.append(name)

    def _label_args(self) -> list[str]:
        return self.labels.args(self.host, self.dir, self.spec.lease_key)

    def _create_network(self) -> tuple[str, int]:
        net = self.s.network
        self._register_creation()
        self._net = self.names.net
        return netpool.create(
            self.host,
            self._net,
            pools=net.pools,
            prefix=net.prefix,
            attempts=net.max_attempts,
            extra=self._label_args(),
        )

    def _start_gate(self) -> str:
        names, s = self.names, self.s
        self._register_container(
            names.gate
        )  # registered before it is created: an interrupt cannot leave one `stop` misses
        token = self._write_token_file(GATE_TOKEN_FILE, gate_owned=True)  # the gate holds the token, not the agent
        args = gate_run_args(
            s, names, self._label_args(), self.dir, GATE_FILES, s.gate.id, token_file=token, ca_copy=self._ca_copy
        )
        self.host.docker(*args)
        self.host.docker("network", "connect", names.net, names.gate)
        self._wait_gate()
        self._remove_token_files(token)  # the gate read it before it said ready; its bind outlives the host's copy
        self.watch_container("gate", names.gate)  # its state as the run begins: the baseline the check compares with
        info = hostops.inspect(self.host, names.gate) or {}
        ip = ((info.get("NetworkSettings") or {}).get("Networks") or {}).get(names.net, {}).get("IPAddress", "")
        if not ip:
            raise SandboxError("the gate has no address on the sandbox network")
        return ip

    def _wait_gate(self) -> None:
        for _ in range(100):
            logs = self.host.docker("logs", self.names.gate, check=False)
            if "gate ready" in logs.stdout:
                return
            if (hostops.inspect(self.host, self.names.gate) or {}).get("State", {}).get("Running") is not True:
                log.error("the gate exited: %s", describe_stderr(logs.stderr))
                raise SandboxError("the gate exited before it was ready")
            self._sleep(0.1)
        raise SandboxError("the gate did not become ready")

    def _write_token_file(self, relative: Path, *, gate_owned: bool = False, again: bool = False) -> Path:
        """The run's file of the data-path token, owner-only (0400), in a directory of its own (0700), for the one
        container that reads it at its start (`sidecar_run_args`, `gate_run_args`). The gate runs as root with every
        capability dropped, so it reads only a file root owns: with `gate_owned` the file is made root's. With `again`
        the directory is the one the start made, and the file is written a second time (a restore's new sidecar, O97):
        the first was removed once oneclient had read it, and `O_EXCL` still refuses one that was not."""
        path = self.dir / relative
        path.parent.mkdir(mode=0o700, exist_ok=again)
        if path not in self._token_files:
            self._token_files.append(path)  # before it exists: every teardown removes it, whatever fails from here
        handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            stream.write(self.spec.token.reveal())
        path.chmod(0o400)
        if gate_owned and self.host.run(["chown", "0:0", str(path)], 20, sudo=True).returncode != 0:
            raise SandboxError("the run's token file could not be given to the gate's user")
        return path

    def _remove_token_files(self, *only: Path) -> None:
        """Remove the host's copies of the data-path token (`only` these, else all), verified: once its holder has
        started it keeps the token itself, so the host keeps none (O05). Run for every copy at every teardown. A run
        killed outright between writing a file and removing it (a healthy start's docker call and wait) leaves it, and
        the next start on this root removes it once it is several times older than that (`reap.reap_token_files`).

        What `rm -f` leaves is examined, never read (`tokenfiles.remove`): its path in the run's directory, kind, size
        and owner go in `metadata()["teardown"]["token_files"]`. An empty directory at the path, which a bind made as a
        missing source (the sandbox now binds with `--mount`, which refuses one), is removed and does not fail the
        teardown; a file, a link or a directory with an entry in it does, and the error names the path and its kind."""
        found = [
            item
            for path in only or tuple(self._token_files)
            if (item := tokenfiles.remove(self.host, path, self.dir)) is not None
        ]
        if not found:
            return
        with self._meta_lock:  # `metadata()` may be reading it from another thread
            teardown = self._meta.setdefault("teardown", {})
            teardown["run_directory"] = reap.named_directory(self.dir)  # its id and hash, as a record names one (O12)
            known = {item["path"]: item for item in teardown.get("token_files", [])}
            teardown["token_files"] = list({**known, **{item["path"]: item for item in found}}.values())
        if stuck := tokenfiles.stuck(found):
            what = ", ".join(f"{item['path']} ({item['type']})" for item in stuck)
            run_id = reap.named_directory(self.dir)["id"]
            raise SandboxError(
                f"{len(stuck)} of the run's copies of the data-path token could not be removed (in run directory "
                f"{run_id}: {what})"
            )

    def _token_files_left(self) -> bool:
        """Whether any of the run's copies of the token is still on the host: looked at, never assumed from a step."""
        return any(os.path.lexists(path) for path in self._token_files)

    def _prepare_share(self) -> Path:
        """The shared mount point of a mount run: a directory made a shared mount of itself (`mount --bind`,
        `--make-rshared`). **The agent binds it before the FUSE mount is stacked on it** (`start`, `_wait_agent_mount`):
        a bind taken after is a clone of the FUSE mount itself, which a later unmount on the host does not reach and
        whose replacement never propagates in (so no restore could show the agent its new mount). Taken from the bare
        share, the agent's bind is a slave of it: the sidecar's FUSE mount propagates in, the host's unmount of it
        propagates in too, and so does the next generation's mount."""
        s = self.s
        share = self.dir / "mount"
        share.mkdir()
        self._note_mount(share)
        self.host.run(["mount", "--bind", str(share), str(share)], 60, sudo=True)
        self.host.run(["mount", "--make-rshared", str(share)], 60, sudo=True)  # so the sidecar's mount propagates out
        self._note_mounted(share)
        self._meta["mount"] = {  # the keys that set it, never a path or a name (O12); its TLS is the run's `tls`
            "io_mode": s.mount.io_mode,  # the declared one, always: oneclient's own detection never runs (O36)
            "options": sidecar_options(s),  # what the sandbox itself passes to oneclient, in order
            "extra_args": extra_args_record(s.mount.extra_args),  # the study's, by option name and one hash (O12)
            "log_dir_from": "sandbox",  # always: `extra_args` may not give oneclient a log directory
            "network": "federation" if s.federation is not None else "default bridge",  # `sidecar_route`'s, by kind
        }
        if s.mount.io_mode == DIRECT:  # how many storages it reads directly, never an id or a path; the check's below
            self._meta["mount"]["direct"] = {"storages": len(s.mount.storages), "check": None}
        log_dir = self.dir / LOG_DIR  # oneclient's log is bound here, owner-only, and kept with the run's evidence
        log_dir.mkdir(mode=0o700)
        log_dir.chmod(0o700)  # whatever the driver's umask
        return share

    def _start_mount(self, share: Path) -> None:
        """Start the oneclient sidecar on the prepared share, which stacks the FUSE mount on it (the agent's bind of the
        share, taken before, receives it); its token goes in a file bound into it alone, read-only, never in an
        argument or in docker's configuration of the container (O05)."""
        s, sp, names = self.s, self.spec, self.names
        host_name = sp.provider.host
        log_dir = self.dir / LOG_DIR
        self._register_container(names.sidecar)
        t0 = time.monotonic()
        args = sidecar_run_args(
            s, names, self._label_args(), share, s.oneclient.id, host_name,
            token_file=self._write_token_file(TOKEN_FILE), log_dir=log_dir, ca_copy=self._ca_copy,
        )  # fmt: skip
        self.host.docker(*args)
        deadline = time.monotonic() + MOUNT_WAIT_S
        while not hostops.is_fuse_mounted(self.host.read_text("/proc/self/mountinfo"), str(share)):
            if (hostops.inspect(self.host, names.sidecar) or {}).get("State", {}).get("Running") is not True:
                logs = self.host.docker("logs", names.sidecar, check=False)
                raise SandboxError(f"the oneclient sidecar exited ({describe_stderr(logs.stderr)})")
            if time.monotonic() > deadline:
                raise SandboxError("the oneclient mount did not appear")
            self._sleep(0.2)
        self._meta["mount"]["wait_s"] = round(time.monotonic() - t0, 3)
        self._gens[0]["wait_s"] = self._meta["mount"]["wait_s"]
        self._meta["mount"]["remounts"] = 0  # every run says how many times its mount was restored (a covariate, O97)
        self._meta["mount"]["generations"] = self._gens  # the live list: `metadata()` copies it as it stands
        started = self.host.docker("logs", names.sidecar, check=False, timeout=30)  # the entrypoint's one line, first
        self._meta["mount"]["image_config"] = image_config_record(started.stdout if started.returncode == 0 else None)
        self._remove_token_files(self.dir / TOKEN_FILE)  # oneclient read it as it started; its bind outlives this copy
        self.watch_container("sidecar", names.sidecar)
        build = sidecar_build(self.host, names.sidecar, s.oneclient.id)  # O65: execs in the running sidecar, never a cp
        with self._meta_lock:  # `metadata()` may be reading it from another thread
            self._meta["mount"]["oneclient_build"] = build

    def _wait_agent_mount(self, share: Path) -> None:
        """Until the agent container's own mount table shows the run's FUSE mount at the mount path, once and on the
        device the host shows at the share (`remount.bar`, as the restore's bar): read from the two tables, never through
        the mount, for at most `MOUNT_WAIT_S`. The mount propagates in as it is made, so this normally holds at the first
        look; one that does not reach the agent (a dockerd in a private or slave mount namespace) fails the start, since
        the agent's mount path is first a bare read-only bind, which answers a write with EROFS as the mount does: the
        read-only probe (`_verify_read_only`, O20) would pass on it. It runs before the probe and before any cell."""
        mountpoint, deadline = TD.host_path(share), self._clock() + MOUNT_WAIT_S
        while True:
            why = RM.bar(
                self._host_table(), self._agent_table(), share=mountpoint, mount_path=str(self.s.mount.path),
            )  # fmt: skip
            if why is None:
                return
            if self._clock() > deadline:
                log.error("the data mount did not reach the agent container: %s", why)
                raise SandboxError(f"the data mount did not reach the agent container ({why})")
            self._sleep(0.2)

    # ------------------------------------------------------------------------------------------------ the read log
    def _start_readlog(self) -> None:
        """Start the read-log collector container (`collector_run_args`) and wait for its ready line, then write the
        run's fact of it through the one writer (owner `readlog`): both hashes, the placement and the one sender uid
        it accepts. Registered before it is created, so that no interrupt leaves one that `stop` misses. A collector
        that exits, or does not say it is ready, refuses the start."""
        names, s = self.names, self.s
        self._register_container(names.readlog)
        made = RL.prepare(self.dir, agent_uid=s.agent_uid, pin=self._readlog_pin)
        self._readlog = made
        args = collector_run_args(
            s, names, self._label_args(), made.dirs, s.gate.id, uid=made.uid, gid=made.gid, nonce=self.readlog_nonce
        )
        self.host.docker(*args)
        self._wait_readlog()
        self.watch_container("readlog", names.readlog)
        fact = readlog_facts.fact(
            collector_sha256=made.collector_sha256,
            client_sha256=made.client_sha256,
            placement="docker_container",
            expected_peer_uid=self.readlog_expected_peer_uid,
        )
        self._facts.write(readlog_facts.OWNER, {readlog_facts.KEY: fact})
        self._meta["read_log"] = {"nonce": self.readlog_nonce, "expected_peer_uid": self.readlog_expected_peer_uid}

    def _wait_readlog(self) -> None:
        for _ in range(READLOG_POLLS):
            logs = self.host.docker("logs", self.names.readlog, check=False)
            if READLOG_READY in logs.stdout:
                return
            if (hostops.inspect(self.host, self.names.readlog) or {}).get("State", {}).get("Running") is not True:
                log.error("the read-log collector exited: %s", describe_stderr(logs.stderr))
                raise SandboxError("the read-log collector exited before it was ready")
            self._sleep(0.1)
        raise SandboxError("the read-log collector did not become ready")

    def _send_readlog_canary(self) -> None:
        """The harness's canary: a cell of the agent's own uid sends the log's first record through the real client at
        the fixed target, so that a socket the agent cannot reach, or a collector that does not take it, refuses the start
        and never shows as a run that read nothing."""
        done = self._cells.run(RL.CANARY_SOURCE, 60, record=False)
        if not RL.canary_sent(done.stdout, done.exit_code):
            log.error("the read-log canary said %r (%s)", done.stdout.strip()[:200], describe_stderr(done.stderr))
            raise SandboxError("the read-log canary could not be sent from inside a cell")
        self._meta["read_log"]["canary"] = True

    def read_log(self) -> bytes | None:
        """The collector's log as the collection read it, once, after the collector had stopped; None before that, for a
        run without the channel, when the log could not be read or held the token, and when it would read intact though
        its collector did not end cleanly under the harness's stop (`_collect_readlog`;
        `readlog.instrument.ReadLogSource`). A log that is None is UNKNOWN reads, never a run that read nothing."""
        return self._readlog_bytes

    def _stop_readlog(self) -> None:
        """SIGTERM the collector and wait for it to exit, so that it drains what is queued and writes its end line; one
        still running after `READLOG_POLLS` reads is killed, so that its log is stable when it is read, and shows no end
        line. The stop is the harness's own, marked as such before the signal (no death in the run's record).
        `readlog_stop` in the metadata says what happened, as the Apptainer backend's does: `ran_until_stop` (the
        collector was shown running when the harness came to stop it), `term` (the signal was delivered),
        `ended_on_term`, `killed`, and `stopped` (the container was shown not running, the condition of reading its
        log). Only a collector that ran until this stop and ended on SIGTERM ended cleanly (`_collect_readlog`)."""
        note = self._meta["readlog_stop"] = {
            "ran_until_stop": False, "term": False, "ended_on_term": False, "killed": False, "stopped": False,
        }  # fmt: skip
        try:
            self._stop_on_purpose("readlog")
            running = self._readlog_running()
            note["ran_until_stop"] = running is True  # True only while it ran until this stop; unknown is not running
            if running is not False:  # one that is already gone has nothing to signal
                sent = self.host.docker("kill", "-s", "TERM", self.names.readlog, check=False, timeout=30)
                note["term"] = sent.returncode == 0
                exited = self._readlog_exited()
                note["ended_on_term"] = note["term"] and exited  # a TERM that was not delivered ended nothing
                if not exited:
                    self.host.docker("kill", "-s", "KILL", self.names.readlog, check=False, timeout=30)
                    note["killed"] = True
                    self._readlog_exited()
            state = (hostops.inspect(self.host, self.names.readlog) or {}).get("State", {})
            note["stopped"] = state.get("Running") is False
            note["exit_code"] = state.get("ExitCode")
        except Exception as e:
            note["error"] = describe_error(e)

    def _readlog_exited(self) -> bool:
        """Wait, at most `READLOG_POLLS` reads of 0.1 s, for the collector's container to be shown not running."""
        for _ in range(READLOG_POLLS):
            if self._readlog_running() is False:
                return True
            self._sleep(0.1)
        return False

    def _readlog_running(self) -> bool | None:
        """Whether the collector's container is running now; None when docker cannot say."""
        info = hostops.inspect(self.host, self.names.readlog)
        return None if info is None else info.get("State", {}).get("Running") is True

    def _collect_readlog(self, dest: Path, result: dict[str, Any]) -> None:
        """Stop the collector, read its log ONCE from the run's own directory (never from the running container),
        scan it for the token, and copy it into the evidence: `read_log` in the result names the copy, or is None when
        the log is not read (unknown reads, never none).

        One rule for both backends: when the collector did not end cleanly under the harness's OWN stop (it was not
        running when the collection came to stop it, because something else killed it, stopped it or it crashed, or
        it needed the kill, or could not be shown gone), a log that would read INTACT is withheld (None, no copy: it
        reads `log_missing`, unknown), since a lost collector is never a clean log however complete its bytes look;
        a log that already reads unknown (a killed collector's has no end line) is kept as evidence, with its own
        reasons. A collector's death is the run's infrastructure failure (`infra_check`). A log that holds the data-path token is removed with its source (a
        secret is never evidence, `_remove_token_files`) and the collection fails (O05). A second collection finds the
        collector gone and writes the bytes it already read. The bytes are exposed only once the scan has passed: a
        collection that fails between the read and the scan has exposed none, and the next one reads and scans the
        stopped collector's log again (the collector is stopped once)."""
        if self._readlog_token_hit:
            raise kinds.collection_error("the run's evidence", "the read log held the data-path token")
        if not self._readlog_collected:
            if not self._readlog_stopped:  # a retry after a failure below reads the stopped collector's log again
                self._stop_readlog()
                self._readlog_stopped = True
            data = self._read_stopped_log()
            token = self.spec.token.reveal().encode() if self.spec.token is not None else b""
            if data is not None and token and token in data:
                self._readlog_token_hit = True
                self._remove_log_with_token()
                raise kinds.collection_error("the run's evidence", "the read log held the data-path token")
            # the bytes are exposed (`read_log()`, the copy) only once they have passed the scan: a failure or an
            # interrupt before this line leaves the next collection to read and scan them again
            self._readlog_bytes = data
            self._readlog_collected = True
        if self._readlog_bytes is None:
            result["read_log"] = None
            return
        (dest / RL.COPY_NAME).write_bytes(self._readlog_bytes)
        result["read_log"] = RL.COPY_NAME

    def _remove_log_with_token(self) -> None:
        """Remove the collector's log, verified, as a copy of the token: registered first, so that every teardown
        removes it again and a kept run is never moved with it (`_remove_token_files`, `_token_files_left`)."""
        path = RL.log_path(self._readlog.dirs)
        if path not in self._token_files:
            self._token_files.append(path)
        self._remove_token_files(path)

    def _scrub_readlog(self, errors: list[str]) -> None:
        """A run kept as evidence holds no secret (O05), whatever stopped its collection: the collector's log, read and
        scanned by `_collect_readlog` or not (a collection that failed first never got to it), is scanned for the token
        here, once the collector's container is gone and the file cannot grow, and removed when it holds it or cannot be
        scanned."""
        token = self.spec.token.reveal().encode() if self.spec.token is not None else b""
        if RL.holds_token(self._readlog.dirs, token) is False:
            return
        try:
            self._remove_log_with_token()
        except SandboxError as e:
            errors.append(str(e))
        except Exception as e:
            log.error("the read log could not be removed from the kept run: %s", describe_error(e))
            errors.append(f"a teardown step failed ({type(e).__name__})")

    def _read_stopped_log(self) -> bytes | None:
        """The log of the stopped collector, read once, or None: not read when the container was not shown stopped (its
        file could still grow), and withheld when the stop was not clean and the log would read intact."""
        stop = self._meta["readlog_stop"]
        if not stop.get("stopped"):
            return None
        data = self._read_log_once()
        clean = stop.get("ran_until_stop") is True and stop.get("ended_on_term") is True
        if data is None or clean:
            return data
        found = readlog_reader.read_log(data, self.readlog_nonce, expected_peer_uid=self.readlog_expected_peer_uid)
        if found.intact:
            log.error("the read-log collector did not end cleanly under the harness's stop: its log is withheld")
            return None
        return data

    def _read_log_once(self) -> bytes | None:
        try:
            return RL.read_log_bytes(self._readlog.dirs)
        except OSError as e:
            log.error("the read log could not be read: %s", describe_error(e))
            return None

    def _one_shot_name(self) -> str:
        """The name of a one-shot container of the agent image, registered before it is created, so a `stop` that runs
        meanwhile looks for it."""
        name = f"{self.names.agent}-once-{uuid.uuid4().hex[:6]}"
        self._checkpoint()
        self._register_container(name)
        return name

    def _certifi(self) -> str | None:
        """Where the agent image keeps its certifi bundle, which the published client verifies the gate against (O23),
        or None, recorded, when the image has no certifi. An interpreter that fails, or an answer that is not one path
        the sandbox can mount over, refuses the start: no answer is taken for `none`."""
        name = self._one_shot_name()
        result = self.host.docker(*certifi_probe_args(self.s, name, self._label_args(), self.s.agent.id), check=False)
        if result.returncode != 0:
            raise SandboxError(
                f"the agent image did not say where its certifi bundle is ({describe_stderr(result.stderr)})"
            )
        try:
            found = certifi_bundle(result.stdout)
        except ValueError:
            raise SandboxError(
                "the agent image's answer about its certifi bundle is not one path to mount over"
            ) from None
        self._meta["certifi"] = "not_in_image" if found is None else "run_ca_added"
        return found

    def _trust_bundles(self) -> dict[str, Path]:
        """For each configured path of a CA bundle in the agent image, and its certifi bundle when it has one (O23): the
        image's own bundle plus the run's CA."""
        out: dict[str, Path] = {}
        ca = (self.dir / "tls" / "ca.pem").read_text(encoding="utf-8")
        for n, path in enumerate(trust_targets(self.s.trust_paths, self._certifi())):
            name = self._one_shot_name()
            # labelled like every other container of the sandbox, so that the probe and the orphan reaper find it if the
            # docker call is cut off before `--rm` has removed it (C19)
            base = self.host.docker(
                *("run", "--rm", "--name", name, *self._label_args(), "--entrypoint", "cat", self.s.agent.id, path)
            ).stdout
            bundle = self.dir / "tls" / f"trust-{n}.pem"
            bundle.write_text(base + "\n" + ca, encoding="utf-8")
            bundle.chmod(0o444)  # certificates only, mounted into the agent: readable whatever the driver's umask
            out[path] = bundle
        return out

    def _write_resolv(self) -> Path:
        """The run's own copy of the neutral /etc/resolv.conf (`cellresolv`, O56), the file the agent's container binds
        read-only over the engine's own. 0444, so the agent's user reads it whatever the driver's umask; the bind is of
        this copy and never of a path a study names."""
        path = self.dir / "resolv.conf"
        path.write_text(cellresolv.RESOLV_TEXT, encoding="utf-8")
        path.chmod(0o444)
        return path

    def _start_agent(self, work: Path, share: Path | None, gate_ip: str | None, gate_hosts: list[str]) -> None:
        s, sp = self.s, self.spec
        rest = sp.mode is DataPathMode.REST
        args, env = agent_run_args(
            s, self.names, self._label_args(), image_id=s.agent.id, mode=sp.mode, work=work, share=share,
            resolv=self._write_resolv(), gate_ip=gate_ip, gate_hosts=gate_hosts,
            ca=self.dir / "tls" / "ca.pem" if rest else None,
            trust_bundles=self._trust_bundles() if rest else {}, zone_host=self._agent_zone_host() if rest else None,
            inputs=self._input_copies, readlog=self._readlog.dirs if self._readlog else None,
        )  # fmt: skip
        self._register_container(self.names.agent)
        self.host.docker(*args, env=env)

    def _identify_init_sleep(self) -> dict[str, Any]:
        """The agent's init's `sleep infinity`, by its pid and start time, read once the container has started and before
        any cell runs (`teardown.init_sleep`): the one process the kill at a cell's deadline, the quiesce and the
        teardown spare besides the init. A process of the agent's can name itself `sleep` and be reparented to the init,
        but it cannot take this start time (O34). The init starts it just after docker returns, so it is looked for a few
        times; a container whose `sleep` cannot be told from the agent's processes could not bound a cell, so its start
        fails."""
        for _ in range(INIT_SLEEP_POLLS):
            info = TD._inspect(self.host, self.names.agent, self.waits)
            if info is not None and info["running"] and info["pid"] > 0:
                found = TD.init_sleep(self.host, info)
                if found is not None:
                    return found
            self._sleep(0.1)
        raise SandboxError("the agent container's init and its sleep could not be identified at its start")

    def _verify_read_only(self) -> None:
        """Prove the root and the mount refuse a write, from inside the agent, and refuse to hand out a sandbox that does not."""
        paths = {"root": "/ro-probe"}
        if self.spec.mode is DataPathMode.MOUNT:
            paths["mount"] = f"{self.s.mount.path}/ro-probe"
        proved: dict[str, bool] = {}
        for what, path in paths.items():
            r = self._cells.run(READ_ONLY_PROBE.format(path=path), 60, record=False)
            said = r.stdout.strip()
            if r.exit_code != 0 or said != f"blocked {errno.EROFS}":
                log.error("read-only probe of the %s said %r (%s)", what, said, describe_stderr(r.stderr))
                raise SandboxIntegrityError(f"the {what} is not read-only for the agent")
            proved[what] = True
        self._meta["read_only_verified"] = proved

    def _verify_resolv(self) -> None:
        """Have a cell read /etc/resolv.conf back and refuse to hand out a sandbox whose agent reads anything but the
        neutral file, which the engine's own, with the host's search domain, would be (O56). The record keeps the hash the
        cell read, never the text."""
        r = self._cells.run(cellresolv.PROBE, 60, record=False)
        digest, problem = cellresolv.judge(r.exit_code, r.stdout)
        if problem is not None:
            log.error("resolv.conf probe: %s (%s)", problem, describe_stderr(r.stderr))
            raise SandboxError(problem)
        cellresolv.note(self._facts, digest)  # `metadata()` may be reading it from another thread: the writer's lock

    def _verify_direct_io(self) -> None:
        """Show that the direct mount reads the local provider's storage itself, or refuse to hand the sandbox out (O40,
        `directio`): the agent reads the check file whole, once the mount says the local provider holds all of it,
        then the sidecar's log must say forced direct, no forced proxy, and hold no line of detection or fallback."""
        mount = self.s.mount
        probe = self._cells.run(
            directio.probe_source(f"{mount.path}/{mount.direct_check_file}"), directio.READ_DEADLINE_S + 30,
            record=False,
        )  # fmt: skip
        text = self._read_sidecar_log()
        problems, record = directio.judge(
            directio.parse_probe(probe.stdout), text or "", [storage_id for storage_id, _ in mount.storages]
        )
        self._meta["mount"]["direct"]["check"] = record
        if text is None:
            problems.insert(0, "the sidecar's oneclient log could not be read")
        if problems:
            log.error("direct I/O check: %s", "; ".join(problems))
            raise SandboxError(f"direct I/O is not in effect for the mount: {'; '.join(problems)}")

    def direct_io_lines(self) -> list[str] | None:
        """The names of the lines of `directio.MARKERS` the sidecar's log holds now, or None when it could not be read
        (O40): with a direct mount, any one of them means some read since the start did not go to the storage. After a
        restore (O97) the lines of every generation's log stand, the ones a restore closed and the live one's: a
        generation whose log could not be read makes the whole unknown, never direct."""
        text = self._read_sidecar_log()
        earlier = [g["direct_lines"] for g in self._gens if "direct_lines" in g]
        return RM.direct_lines(
            earlier, None if text is None else directio.marker_lines(text), order=tuple(directio.MARKERS)
        )

    def _direct_io_held(self) -> None:
        """At collection, show that every read of a direct run went to the storage itself, or set the run aside (O40). A
        file whose direct read is refused for permissions is read again through the provider (`fsLogic.cc`,
        `readInternal`), after the start's check passed, and the log is the only trace; an unreadable log is unknown,
        never direct. The record keeps the names of the lines found (`mount.direct.during_run`)."""
        lines = self.direct_io_lines()
        self._meta["mount"]["direct"]["during_run"] = lines
        if lines is None:
            raise kinds.collection_error(
                "the direct mount's log", "the sidecar's oneclient log could not be read, so no read is shown direct"
            )
        if lines:
            raise kinds.collection_error(
                "the direct mount",
                f"the sidecar's oneclient logged {', '.join(lines)}: a read did not go to the storage",
            )

    def _note_io_mode(self) -> None:
        """At collection, read the mount's effective I/O mode from oneclient's own log and keep it with the declared one
        (`mount.effective`, O49): a log that cannot be read is an unknown reading, never an error of the collection,
        since the instrument's check is what refuses the run."""
        try:
            text = self._read_sidecar_log()
        except (OSError, SandboxError) as error:
            log.error("the sidecar's oneclient log could not be read for the I/O mode: %s", describe_error(error))
            text = None
        reading = iomode.judge(self.s.mount.io_mode, text)
        earlier = [g["io_mode"] for g in self._gens if "io_mode" in g]  # the generations a restore closed (O97)
        if earlier:  # the worst of them stands, so a first oneclient that ran in another mode is never unjudged
            reading = iomode.worst([*earlier, reading]) or reading
        with self._meta_lock:  # `metadata()` may be reading it from another thread
            self._meta["mount"]["effective"] = reading

    def mount_io_mode(self) -> dict[str, Any]:
        """The mount's I/O mode for the run's record (O49, `iomode`): `{"mount": False}` without a mount; with one, the
        reading the collection took of oneclient's log, `declared`, `effective`, `agree` and what shows them. Before the
        collection there is none, so the reading is unknown (`iomode.NOT_COLLECTED`), never the declared mode."""
        if self.spec.mode is not DataPathMode.MOUNT:
            return {"mount": False}
        with self._meta_lock:
            taken = self._meta["mount"].get("effective")
        reading = taken or iomode.judge(self.s.mount.io_mode, None, why_unread=iomode.NOT_COLLECTED)
        return {"mount": True, **json.loads(json.dumps(reading))}

    def _read_sidecar_log(self) -> str | None:
        """The sidecar's oneclient INFO log, read as root in the sidecar, or None when it could not be read."""
        found = self.host.docker(
            "exec", "-u", "0", self.names.sidecar, "cat", f"{SIDECAR_LOG_DIR}/{directio.LOG_FILE}",
            check=False, timeout=60,
        )  # fmt: skip
        return found.stdout if found.returncode == 0 else None

    def _snapshot_inputs(self) -> list[tuple[Path, str]]:
        """Copy each read-only input into the run's directory and record its hash, its files and bytes, and its path in
        the agent (never the host's) under `read_only_inputs`; the copy is what the agent's container mounts (O20). A
        copy whose hash is not the one the input was declared with refuses the start; the copy is then given to root and
        made read-only, on the host as in the agent."""
        if not self._inputs:
            return []
        base = self.dir / "inputs"
        base.mkdir(mode=0o700)
        base.chmod(0o700)  # the copies are the driver's, and no other user of the host reaches them
        copies, recorded = [], []
        for n, item in enumerate(self._inputs):
            copy = base / str(n)
            try:
                facts = inputs.snapshot(item.source, copy)
            except (OSError, inputs.InputUnsafe) as error:
                log.error("read-only input %d could not be copied: %s", n, describe_error(error))
                raise SandboxError(f"read-only input {n} could not be copied into the run's directory") from None
            if item.sha256 is not None and facts["sha256"] != item.sha256:
                raise SandboxIntegrityError(f"read-only input {n} is no longer the content it was declared with")
            self._read_only_on_the_host(n, copy)
            recorded.append({"path": item.target, **facts})
            copies.append((copy, item.target))
        self._meta["read_only_inputs"] = recorded
        return copies

    def _read_only_on_the_host(self, n: int, copy: Path) -> None:
        """Give an input's copy to root and take every write bit away: 0444 files (0555 executable ones), 0555
        directories. The modes keep each file's executable bit, so the copy keeps its hash."""
        for argv in (["chown", "-R", "-P", "-h", "0:0", "--", str(copy)], ["chmod", "-R", "a-w", "--", str(copy)]):
            done = self.host.run(argv, 60, sudo=True)
            if done.returncode != 0:
                log.error("read-only input %d: %s failed: %s", n, argv[0], describe_stderr(done.stderr))
                raise SandboxError(f"read-only input {n} could not be made root's and read-only on the host")

    @property
    def read_only_inputs(self) -> list[dict[str, Any]]:
        """What the start recorded of each read-only input: its path in the agent, its hash, its files and bytes."""
        return [dict(item) for item in self._meta.get("read_only_inputs", [])]

    def _inputs_unchanged(self) -> None:
        """At collection, hash each input's copy again: one that no longer has the hash the run recorded was not what
        the agent was declared to see throughout, which the harness, not the agent, let happen (O20)."""
        for n, ((copy, _), facts) in enumerate(zip(self._input_copies, self.read_only_inputs, strict=True)):
            try:
                same = inputs.digest(copy)["sha256"] == facts["sha256"]
            except (OSError, inputs.InputUnsafe):
                same = False
            if not same:
                raise kinds.collection_error(
                    "the read-only inputs", f"input {n}'s copy no longer has the hash the run recorded"
                )

    def _verify_inputs(self) -> None:
        """Prove from inside the agent that each read-only input refuses every change as a read-only file system does,
        while the agent can read it and run its executable file, then show its copy and its source unchanged since they
        were hashed; refuse to hand out a sandbox where either fails (O20)."""
        recorded = self._meta.get("read_only_inputs", [])
        for n, ((copy, target), item, facts) in enumerate(zip(self._input_copies, self._inputs, recorded, strict=True)):
            name, runnable = inputs.probe_targets(copy)
            r = self._cells.run(inputs.probe_source(target, name, runnable), 60, record=False)
            why = inputs.judge(r.stdout, runnable is not None)
            if why is not None:
                log.error("read-only input %d: %s (%s)", n, why, describe_stderr(r.stderr))
                raise SandboxIntegrityError(f"read-only input {n} is not read-only for the agent: {why}")
            for what, root in (("copy", copy), ("source", item.source)):
                try:
                    same = inputs.digest(root)["sha256"] == facts["sha256"]
                except (OSError, inputs.InputUnsafe):
                    same = False
                if not same:
                    raise SandboxIntegrityError(f"read-only input {n} changed between its hash and its mount ({what})")
        if self._inputs:
            self._meta["read_only_verified"]["inputs"] = True

    # ------------------------------------------------------------------------------------------------ watching
    def watch_container(self, role: str, container: str) -> None:
        """Register a container of this run that is not the agent's and record its state now as the baseline. It must be
        running: one that is not, or whose state cannot be read, is a failed start."""
        st, why = self.obs.state(container)
        if st is None:
            raise SandboxError(f"the {role} could not be inspected when it came up ({why})")
        if st["status"] != "running":
            raise SandboxError(f"the {role} is not running when the run begins (status {st['status']})")
        if not self._watched:
            self._uptime0 = self.obs.uptime()  # the kernel log is read from here when a death needs its limit named
        self._watched[role] = {"container": container, "start": st}
        if container not in self._containers:
            self._register_container(container)

    def infra_container_check(self) -> dict[str, Any]:
        """Deprecated: `infra_check()`, the name both backends answer to, gives the same answer."""
        warnings.warn(
            "DockerSandbox.infra_container_check() is deprecated: call infra_check(), which both backends have",
            DeprecationWarning,
            stacklevel=2,
        )
        return self.infra_check()

    def infra_check(self) -> dict[str, Any]:
        """The state of every registered container now against its baseline, and the cause of each death. Read from the
        host while the containers are up, never from the agent's output. A container with no problem ran throughout.
        Every backend's sandbox answers it in this shape (`api.InfraReadings`)."""
        found, containers = [], {}
        for role, w in self._watched.items():
            # a container the harness stopped itself is judged by its state just before that stop: the stop is no death
            on_purpose = w.get("stopped_by_harness")
            end, why = (on_purpose["end"], on_purpose["why"]) if on_purpose else self.obs.state(w["container"])
            probs = ID.problems(role, self.spec.mode.value, w["start"], end, why)
            containers[role] = {
                "start": w["start"],
                "end": end,
                "problems": probs,
            }  # by role: a name holds the lease key
            if on_purpose:
                containers[role]["stopped_by_harness"] = True
            if probs:
                found.append((role, probs, w["start"], end, why))
        deaths: list[dict] = []
        if found:
            kernel = self.obs.kernel_oom(self._uptime0)
            hit = {k.get("role") for k in self._meta.get("earlyoom_kills") or [] if isinstance(k, dict)}
            for role, probs, start, end, why in found:
                cause = ID.cause_of(role, start, end, why, kernel=kernel, earlyoom=role in hit)
                deaths.append(
                    {
                        "role": role,
                        "condition": self.spec.mode.value,
                        **cause,
                        "problems": probs,
                    }
                )
        infra = [d for d in deaths if d["category"] == "infrastructure"]
        return {"containers": containers, "deaths": deaths, "death": [p for d in infra for p in d["problems"]]}

    def _start_sampler(self) -> None:
        if not self._sample_period:
            return

        def loop() -> None:
            while not self._sampler_stop.is_set():
                try:
                    self._cells.sample_pids()
                except Exception as e:
                    log.debug("sampling failed: %s", describe_error(e))
                self._sampler_stop.wait(self._sample_period)

        threading.Thread(target=loop, daemon=True, name=f"sample-{self.names.agent}").start()

    # ------------------------------------------------------------------------------------------------ the API
    def exec(self, code: str, timeout_s: float, *, record: bool = True) -> ExecResult:
        """Run Python source as the unprivileged user (see `CellRunner.run`), with the data gate's refusals that came
        while it ran (`gate_refusals`).

        `record=False` makes it a step of the harness's own, a check before the agent's loop starts (O24), and it runs
        only before the agent's run: it is refused once the run's start is marked or one of the agent's cells has begun,
        since after the mark its requests would count as the agent's, and between cells it would take a cell's refusals
        and kills. It runs the same way, as the agent's user in the agent's container, and is no cell of the agent's: it
        is recorded under `harness_steps` with its exit status, its refusals and the host killer's kills it met, none
        of which the agent's first cell takes. Its only time limit is the backstop `timeout` in the container
        (`CAP_MARGIN_S` after `timeout_s`): the harness's timer, which would stop the agent's processes, is not started,
        and no kill cause is read. A step that backstop killed is `timed_out`, with `bound` naming it, as a cell of the
        agent's is when its timer kills it; a step that exits 137 sooner, by itself, is not (O39, `bounds`).

        A cell's limit is a hard deadline (deadline.py, O34): a process of the cell that outlives its kill has the
        mount aborted from the sidecar (`_abort_mount`), or the sandbox stopped (`_stop_at_deadline`), and the run is
        over: every later `exec` and the collection of a stopped run raise `InfraError("cell_unkillable")`.

        An exec not known to have completed, its program not delivered whole or its exit not recorded, that no timeout
        or kill explains, raises `completion.ExecIncomplete` (kind `sandbox`) naming why, a harness step's recorded
        first with its cause (O55): never a cell that ran and printed nothing."""
        self._refuse_if_ended()
        if self._cells is None or self._stopped:
            raise SandboxError("the sandbox is not running")
        self._cells.refuse_while_restoring()  # an aborted mount not yet restored: a cell would read a dead directory
        self._enter(record)
        with self._fetch_lock:  # after a fetch under way; a cell, its start and its end, voids a collection for a fetch
            self._collected, self._execs, self._exec_generation = False, self._execs + 1, self._exec_generation + 1
        try:
            try:
                res = self._cells.run(code, timeout_s, record=record)
            except ExecIncomplete as incomplete:  # the gate's refusals and a step's record are taken all the same
                incomplete.result.gate_refusals = self._new_refusals()
                if not record:
                    self._record_step(incomplete.result, incomplete=incomplete.cause)
                raise
            res.gate_refusals = self._new_refusals()
            if not record:
                self._record_step(res)
        finally:
            with self._fetch_lock:
                self._collected, self._execs, self._exec_generation = False, self._execs - 1, self._exec_generation + 1
            if not record:
                with self._phase:
                    self._steps_running -= 1
        return res

    def _enter(self, record: bool) -> None:
        """Say whose the code about to run is (O24): an agent's cell has begun once its `exec` is entered, and a harness
        step runs only before that and before the mark. Both wait while a mark is being set."""
        with self._phase:
            if record:
                self._agent_began = True
                return
            if "run_start" in self._meta or self._agent_began:
                raise SandboxError(
                    "a harness step runs only before the agent's run: its start is marked or a cell began"
                )
            self._steps_running += 1

    def restore_mount(self) -> dict[str, Any]:
        """Bring the run's mount back after a cell's deadline aborted it and the survivors were the agent's
        (`api.MountRestoring`, `cells.CellRunner.restore`): `{"ok": None}` when nothing is pending, else the restore's own
        answer, which ends the run when it failed. The code tool calls it, inside the agent's paused clock. It never
        raises. The restore itself is `_restore_host_mount`."""
        if self._cells is None:
            return {"ok": None, "why": "the sandbox is not running"}
        return self._cells.restore(self._restore_host_mount)

    def _log_dir_of(self, generation: int) -> Path:
        """The run's own directory for the oneclient log of a generation of the sidecar: the first keeps its name, each
        later one has a directory of its own, so a restore never overwrites the log of the mount it replaces."""
        return self.dir / (LOG_DIR if generation == 1 else f"{LOG_DIR}-{generation}")

    def _restore_wanted(self) -> bool:
        """Whether the runner still holds this restore as running: a stop that waited its bound for it, and the run's end,
        give it up (`CellRunner._abandon_restore`), and a restore given up on makes nothing more."""
        with self._meta_lock:
            record = self._cells.pending_restore if self._cells is not None else None
            return record is not None and record.get("restore") == DL.RESTORE_RUNNING and not self._stopped

    def _restore_host_mount(self) -> dict[str, Any]:
        """Bring the run's mount back after a cell's deadline aborted it and the survivors were the agent's (O97,
        `api.MountRestoring`): remove the sidecar the abort ended, unmount the dead share, and start a new sidecar on the
        same share, with a token file written again and a log directory of its own. The mount is shown back by the
        host's and the agent's own mount tables, never by a read through it, and the new sidecar has its own baseline
        for the watch on the containers. `{"ok": True, "generation": n, "wait_s": s}`, or `{"ok": False, "why": ...}` in
        the fixed words of `remount`, which the runner ends the run on. It never raises. Every step first asks whether
        the runner still wants the restore, so one it gave up on creates nothing the stop does not know."""
        if self.spec.mode is not DataPathMode.MOUNT or self.names.sidecar not in self._containers:
            return {"ok": False, "why": RM.NO_MOUNT}
        generation, began = len(self._gens) + 1, self._clock()
        try:
            why = self._remount(generation, began + RM.RESTORE_TOTAL_S)
        except Exception as error:  # the class only reaches the record: its text may name a path
            log.error("the mount's restore raised: %s", describe_error(error))
            why = f"the restore raised {type(error).__name__}"
        if why is not None:
            log.error("the mount could not be restored: %s", why)
            return {"ok": False, "why": why}
        wait_s = round(float(self._clock() - began), 3)
        with self._meta_lock:
            self._gens.append({"wait_s": wait_s, "fusectl": None, "abort": None})  # the live list `metadata()` copies
            self._meta.setdefault("mount", {})["remounts"] = generation - 1
        return {"ok": True, "generation": generation, "wait_s": wait_s}

    def _remount(self, generation: int, until: float) -> str | None:
        """The steps of `_restore_host_mount`; None when the mount is back, else why not, in `remount`'s words. The
        whole is bounded by `until` (`remount.RESTORE_TOTAL_S`): no token is written and no sidecar started past it, and
        the wait for the new mount ends at it."""
        share = self.dir / "mount"
        mountpoint = TD.host_path(share)
        if not self._restore_wanted():
            return RM.NOT_WANTED
        found = TD._fuse_at(self.host, mountpoint, self.waits)
        if found is None:
            return RM.HOST_TABLE
        self._close_generation(generation - 1)  # its log is read from the host, before anything of it is removed
        try:
            hostops.remove_container(self.host, self.names.sidecar)
        except SandboxError:
            return RM.OLD_SIDECAR
        if not self._restore_wanted():
            return RM.NOT_WANTED
        if not TD._unmount_host(self.host, mountpoint, found, self.waits, _no_step_log):
            return RM.UNMOUNT
        # the unmount step alone also accepts a host table it could not read when its command reported success (the
        # teardown's own use of it); a restore does not: the dead mount is gone only when the table is READ and shows no
        # FUSE entry at the share, which is what makes a mount seen there afterwards the new one (`remount.bar`)
        left = TD._fuse_at(self.host, mountpoint, self.waits)
        if left is None:
            return RM.HOST_TABLE
        if left:
            return RM.UNMOUNT
        if not self._restore_wanted():
            return RM.NOT_WANTED
        if (why := self._clear_agent_copy()) is not None:
            return why
        if self._clock() >= until:  # nothing of the new generation is begun past the restore's time
            return RM.OUT_OF_TIME
        try:
            token = self._write_token_file(TOKEN_FILE, again=True)
        except (OSError, SandboxError):
            return RM.TOKEN
        why = None
        try:
            why = self._start_next_sidecar(generation, token, mountpoint, until)
        finally:
            try:
                self._remove_token_files(token)  # oneclient read it as it started; its bind outlives this copy
            except SandboxError:
                why = why or RM.TOKEN
        if why is not None:
            return why
        return RM.bar(
            self._host_table(),
            self._agent_table(),
            share=mountpoint,
            mount_path=str(self.s.mount.path),
        )

    def _clear_agent_copy(self) -> str | None:
        """Show that no copy of the dead mount is left in the agent container's own mount namespace, and detach one that
        the host's unmount did not reach (`teardown._unmount_namespaces`, which the teardown makes for the same reason):
        a new mount that propagates in beside a stale one would be shown there twice. None, or why not."""
        agent = TD._inspect(self.host, self.names.agent, self.waits)
        if agent is None or agent.get("unknown") or not agent.get("running") or agent["pid"] <= 0:
            return RM.AGENT_TABLE
        clean = TD._unmount_namespaces(self.host, [("agent", agent["pid"])], self.waits, _no_step_log)
        return None if clean else RM.STALE_IN_AGENT

    def _start_next_sidecar(self, generation: int, token: Path, mountpoint: str, until: float) -> str | None:
        """Start the sidecar of the next generation, wait until its mount is in the host's table, and give the watch on
        the containers its baseline: the old sidecar's end was the harness's, the new one's is its own. None, or why not.
        The runner is asked again before the sidecar is started and at every look at the mount, since a stop that gave up
        on the restore removes by name what it knew of."""
        log_dir = self._log_dir_of(generation)
        try:
            log_dir.mkdir(mode=0o700)
            log_dir.chmod(0o700)  # whatever the driver's umask
            if not self._restore_wanted():
                return RM.NOT_WANTED
            if self._clock() >= until:
                return RM.OUT_OF_TIME
            self._register_creation()  # the name is the one the stop knows: a stop that ran meanwhile is not the last
            self.host.docker(
                *sidecar_run_args(
                    self.s, self.names, self._label_args(), self.dir / "mount", self.s.oneclient.id,
                    self.spec.provider.host, token_file=token, log_dir=log_dir, ca_copy=self._ca_copy,
                ),
                timeout=max(1.0, min(hostops.DOCKER_TIMEOUT_S, until - self._clock())),  # never past the restore's time
            )  # fmt: skip
        except (OSError, SandboxError):
            return RM.NEW_SIDECAR
        deadline = min(self._clock() + MOUNT_WAIT_S, until)  # the mount's own wait, never past the restore's time
        try:
            while not hostops.is_fuse_mounted(self.host.read_text("/proc/self/mountinfo"), mountpoint):
                if not self._restore_wanted():
                    return RM.NOT_WANTED
                if (hostops.inspect(self.host, self.names.sidecar) or {}).get("State", {}).get("Running") is not True:
                    return RM.NEW_SIDECAR
                if self._clock() > deadline:
                    return RM.OUT_OF_TIME if deadline == until else RM.NOT_MOUNTED
                self._sleep(0.2)
            if not self._restore_wanted():
                return RM.NOT_WANTED
            self.watch_container("sidecar", self.names.sidecar)
        except (OSError, SandboxError):
            return RM.NEW_SIDECAR
        return None

    def _host_table(self) -> str | None:
        """The host's mount table, as text; None when it cannot be read."""
        try:
            return self.host.read_text("/proc/self/mountinfo")
        except OSError:
            return None

    def _agent_table(self) -> str | None:
        """The agent container's own mount table, read as root from its init's `/proc`; None when it cannot be read."""
        agent = TD._inspect(self.host, self.names.agent, self.waits)
        if agent is None or agent.get("unknown") or not agent.get("running") or agent["pid"] <= 0:
            return None
        done = TD._sudo(self.host, "cat", str(TD.PROC / str(agent["pid"]) / "mountinfo"), timeout_s=self.waits.probe_s)
        return done.stdout if done.returncode == 0 else None

    def _close_generation(self, generation: int) -> None:
        """What generation `generation` of the sidecar showed of its oneclient log, read as root from the run's own log
        directory (the container that wrote it is stopped), kept with the generation before the next one begins: the I/O
        mode it showed and, for a direct mount, which lines of detection or fallback it logged; None where the log could
        not be read, which is unknown and never direct."""
        text: str | None = None
        try:
            done = self.host.run(
                ["cat", str(self._log_dir_of(generation) / directio.LOG_FILE)], self.waits.command_s, sudo=True
            )
            text = done.stdout if done.returncode == 0 else None
        except (OSError, SandboxError):
            text = None
        shown: dict[str, Any] = {"io_mode": iomode.judge(self.s.mount.io_mode, text)}
        if self.s.mount.io_mode == DIRECT:
            shown["direct_lines"] = None if text is None else directio.marker_lines(text)
        with self._meta_lock:  # `metadata()` may be reading the generations from another thread
            self._gens[generation - 1].update(json.loads(json.dumps(shown, default=str)))

    def settle_deadline(self) -> dict[str, Any] | None:
        """Before anyone decides how the run ended (`launch`, `collect`): a cell still running has its deadline enforced
        now, and one under way is waited for (`CellRunner.settle`, O34). The record of the deadline that ended the run,
        or None. It never raises."""
        return self._cells.settle() if self._cells is not None else None

    def _refuse_if_ended(self, *, unless: tuple[str, ...] = ()) -> None:
        """Raise `InfraError("cell_unkillable")` once a cell's deadline ended the run (O34), unless it ended as one of
        `unless`: after an abort the mount is dead, and no later cell may read it as if it were an empty directory."""
        if self._cells is None:
            return
        with self._meta_lock:
            record = self._cells.ended
        if record is not None and record["outcome"] not in unless:
            raise kinds.run_ended_error(record)

    def _abort_mount(self, timeout_s: float) -> dict[str, Any]:
        """At a cell's deadline, when a process of the cell outlived its kill (O34): abort the run's FUSE connection from
        the sidecar, which holds the mount and SYS_ADMIN (`containers.sidecar_abort_args`), nothing in the agent's
        container, within `timeout_s`, what the deadline's margin has left. The connection is the device of the run's
        mount in the host's table, read without touching the mount. `ok` is None when there is no mount to abort; once it
        is True the mount is dead until the run restores it (`_restore_host_mount`, O97)."""
        if self.spec.mode is not DataPathMode.MOUNT or self.names.sidecar not in self._containers:
            return {"ok": None, "why": "the run has no FUSE mount"}
        until = self._clock() + timeout_s
        found = TD._fuse_at(self.host, TD.host_path(self.dir / "mount"), self.waits)
        connections = sorted({n for m in found or [] if (n := TD._conn(m["dev"])) is not None})
        if not connections:
            return {"ok": None, "why": "the mount's FUSE connection is not in the host's mount table"}
        # the abort ends oneclient, and with it the sidecar: that end is the harness's, noted before it is made, so that
        # a restore that follows is not a death of infrastructure and the new sidecar has a baseline of its own (O97)
        self._stop_on_purpose("sidecar")
        failed = []
        for n in connections:
            left = min(self.waits.command_s, until - self._clock())
            if left <= 0:
                return {"ok": False, "connections": len(connections), "why": "the deadline's margin ran out"}
            done = self.host.docker(*sidecar_abort_args(self.names, n), check=False, timeout=left)
            if done.returncode != 0:
                failed.append(done)
        note: dict[str, Any] = {"ok": not failed, "connections": len(connections)}
        if failed:
            note.update(rc=failed[0].returncode, stderr=stderr_digest(failed[0].stderr))
            log.error("the sidecar could not abort the mount's FUSE connection: %s", describe_stderr(failed[0].stderr))
        else:
            with self._meta_lock:
                self._meta.setdefault("mount", {})["aborted"] = True  # it was, once at least; a restore brings it back
        with self._meta_lock:  # what was done to this generation, as the Apptainer host mount keeps it (O97)
            self._gens[-1]["abort"] = {k: note[k] for k in ("ok", "connections", "rc", "stderr") if k in note}
        return note

    def _stop_at_deadline(self) -> dict[str, Any]:
        """At a cell's deadline, when the abort could not end the cell (O34): stop the sandbox, from the timer's thread,
        once the deadline's outcome is recorded and the run classified (`cells.CellRunner._stop_after`); the ordered
        teardown has its own last resorts, and the driver's later stop finds it stopped. A stop that fails is recorded,
        never raised here."""
        try:
            self.stop()
        except SandboxError as e:
            log.error("the sandbox could not be stopped at a cell's deadline: %s", describe_error(e))
            return {"ok": False, "error": "the sandbox's teardown was incomplete"}
        return {"ok": True}

    def _new_refusals(self) -> tuple[str, ...]:
        """The data gate's refusals since the last cell or step; an unreadable log stands for them, unknown never none."""
        lines = self._gate_log_lines()
        if lines is None:
            return (gatelog.UNREADABLE,)
        seen = gatelog.refusals(lines)
        new, self._refusals_seen = tuple(seen[self._refusals_seen :]), len(seen)
        return new

    def _record_step(self, res: ExecResult, *, incomplete: str | None = None) -> None:
        """A harness step's record (O24), with the host killer's kills it met, read now so no cell of the agent's takes
        them (None when its journal could not be read), what its completion record showed (`exec_check`, O55), and, for
        one that did not complete, why (`incomplete`)."""
        steps = self._meta.setdefault("harness_steps", [])
        steps.append(
            {
                "step": len(steps) + 1,
                "status": res.status,
                "exit_code": res.exit_code if res.status == RAN else None,
                "duration_s": res.duration_s,
                "timed_out": res.timed_out,
                "bound": res.bound,
                "gate_refusals": list(res.gate_refusals),
                **({"output_cut": res.output_cut} if res.output_cut else {}),  # only a step that was cut (O43)
                "earlyoom_kills": self._cells.step_earlyoom(),
                "exec_check": res.exec_check,
                **({"incomplete": incomplete} if incomplete else {}),  # only a step that did not complete (O55)
            }
        )

    def mark_run_start(self) -> dict[str, Any]:
        """Mark where the agent's run begins (O24): the executor calls this once, after its own steps (`exec(...,
        record=False)`) have returned and before the agent's loop starts. A REST data path's gate is signalled (SIGUSR1)
        and writes the mark in its own log, naming each request it had begun and not yet logged; the mark is read back
        before this returns, and an agent's cell entered meanwhile waits until it has, so no request of the agent's can
        come before it. The count of the bytes served then takes only the answers after it, and counts those before it
        apart (`served_bytes`). Without a gate nothing is signalled. Returns what the mark found, kept as
        `metadata()["run_start"]`: `gate`, and with a gate `signalled` and `confirmed`. A mark not confirmed leaves the
        count unknown (`run_start_unconfirmed`); the executor decides whether its run goes on. Refused once an agent's
        cell has begun (its `exec` entered, not ended), while a harness step runs, once the gate was stopped, and a
        second time."""
        with self._phase:  # held to the end: a cell entered meanwhile starts after the mark is in the log
            if self._cells is None or self._stopped:
                raise SandboxError("the sandbox is not running")
            if "run_start" in self._meta:
                raise SandboxError("the run's start is already marked")
            if self._agent_began:
                raise SandboxError("the run's start must be marked before the agent's first cell begins")
            if self._steps_running:
                raise SandboxError("the run's start cannot be marked while a harness step runs")
            if "gate_stop" in self._meta:
                raise SandboxError("the run's start cannot be marked after the collection stopped the gate")
            return self._mark()

    def _mark(self) -> dict[str, Any]:
        """Set the mark (`mark_run_start`, whose lock the caller holds)."""
        if self.spec.mode is not DataPathMode.REST:
            self._meta["run_start"] = {"gate": False}
            return dict(self._meta["run_start"])
        note = self._meta["run_start"] = {"gate": True, "signalled": False, "confirmed": False}
        r = self.host.docker("kill", "-s", "USR1", self.names.gate, check=False, timeout=30)
        note["signalled"] = r.returncode == 0
        for _ in range(RUN_START_POLLS if note["signalled"] else 0):
            lines = self._gate_log_lines()
            if lines is not None and gatelog.run_start_marks(lines):
                note["confirmed"] = True
                break
            self._sleep(0.1)
        if not note["confirmed"]:
            log.error("the gate's mark of the run's start was not read back (signalled: %s)", note["signalled"])
        return dict(note)

    def served_bytes(self) -> dict[str, Any]:
        """The bytes the agent read through its data path in this run (O22), as `gatelog.served` counts them, with the
        data path and its listing mode. REST: counted once, by the collection, from the log of the gate it stopped;
        before that every count is unknown (`gate_not_collected`). A mount: unknown (`mount_not_through_gate`), since
        its reads go through oneclient and no gate sees them. No data path: zero, since there is nothing to read
        through. The tables of the files and directories served follow the counts: None when they are unknown, empty
        when they are zero. Every answer records the caps of the tables, `[sandbox.served_bytes]`. Unknown is never
        zero. `run_start_marked` says whether `mark_run_start` was called: with it, a REST count holds only the answers
        after the mark, and those before it are `before_run_start` (O24)."""
        path = {
            "data_path": self.spec.mode.value,
            "listing": self._meta.get("listing"),
            "run_start_marked": "run_start" in self._meta,
        }
        caps = self.s.served_caps
        if self.spec.mode is DataPathMode.MOUNT:
            return path | gatelog.served_unknown(MOUNT_NOT_THROUGH_GATE, caps=caps)
        if self.spec.mode is DataPathMode.NONE:
            return path | gatelog.served_nothing(caps)
        return path | self._meta.get("served_bytes", gatelog.served_unknown(NOT_COLLECTED, caps=caps))

    def gate_refusals(self) -> list[str]:
        """The reasons of the answers the data gate refused for its own integrity so far (O05), from its log; empty
        without a gate. A log that cannot be read stands for `gatelog.UNREADABLE`: its refusals are unknown (O16)."""
        lines = self._gate_log_lines()
        return [gatelog.UNREADABLE] if lines is None else gatelog.refusals(lines)

    def _gate_log_lines(self) -> list[str] | None:
        """The gate log's lines; empty without a gate, None when it cannot be read (logged): an OS error, or bytes that
        are not UTF-8. `_prepare_gate` creates the file, so a missing one is unreadable too."""
        if self.spec.mode is not DataPathMode.REST:
            return []
        try:
            return self._read_gate_log().splitlines()
        except (OSError, ValueError) as e:  # UnicodeDecodeError is a ValueError
            log.error("the gate log could not be read for the gate's refusals: %s", describe_error(e))
            return None

    def _read_gate_log(self) -> str:
        """The gate log's text, read without following a link (O19): a log that is a link or any file but a regular one
        is unreadable (`OSError`), as one that is missing is."""
        descriptor = os.open(self.dir / "gatelog" / "requests.jsonl", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(descriptor, "rb") as handle:
            if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                raise OSError(errno.EINVAL, "the gate log is not a regular file")
            return handle.read().decode("utf-8")

    @property
    def stopped(self) -> bool:
        return self._stopped

    def record(self, **fields: Any) -> None:
        """Add facts to the metadata (the lease, the token records: never a value). Not the run's infrastructure facts as
        a whole, which `record_infrastructure_fact` adds to one at a time (O89)."""
        infrafacts.refuse_replacement(fields)
        self._meta.update(fields)

    def note_evidence(self, dest: Path) -> None:
        """Remember a directory `collect` wrote the run's evidence into, so a fact that exists only after the
        collection (the federation's window, O86) can be written beside `metadata.json` there."""
        with self._meta_lock:
            if dest not in self._evidence:
                self._evidence.append(dest)

    def evidence_dirs(self) -> tuple[Path, ...]:
        """The directories `collect` wrote into, in order."""
        with self._meta_lock:
            return tuple(self._evidence)

    def record_infrastructure_fact(self, key: str, value: Any, *, owner: str) -> None:
        """Add one fact to the run's `infrastructure_facts` (the platform's own observation: the federation's window,
        O86), the table the Apptainer backend always has and a Docker run has once it holds one. Plain JSON, never a
        secret. Merged beside the others, and `owner` names who writes it (`infrafacts`, O89): the key is its own, to
        record again, and no other owner's key may be overwritten."""
        self._facts.write(owner, {key: value})

    def collect(self, dest_dir: str | Path, outputs: Sequence[str] = ()) -> dict[str, Any]:
        """Stop whatever of the agent's still runs, then copy out the run's evidence and the named files of /work.

        The copy runs as root and never follows or keeps a link (`copyout.py`, O19), while the agent's container is
        frozen through its cgroup (`_frozen`). An output that holds a link, a special file, a hard link out of it,
        another file system, a path too long to copy or more than the working disk holds, or whose way holds one of
        these, was made so by the agent: nothing of the outputs is copied, and the collection ends normally with each
        object named by its path and what it is, never a link's target, under `refused_output` in its result and in the
        metadata, for the study's scorers; the attempt's outcome is the loop's and the scorers'. A collection that fails
        for the harness's own reasons (a container that cannot be frozen, a copy command or the disk failing, a copy
        that is not what was listed, a gate log that is not a plain file, a read-only input's copy that lost its hash,
        a direct mount whose log shows a read that did not go to the storage, or cannot be read: O40)
        raises `InfraError` of kind `output_collection`, and the sandbox's disks are then kept when it stops: a source
        is never deleted after a failed copy. An agent that could not be shown stopped also fails the collection. A run a
        cell's deadline stopped, or left with a process that outlived its kill, raises `InfraError("cell_unkillable")`
        (O34); after the mount's abort alone the outputs are collected as usual. A cell still running has its deadline
        settled first (`settle_deadline`), so none fires while the agent is frozen and its outputs are copied."""
        with self._fetch_lock:  # after a fetch under way; the cells' generation noted before the quiesce
            self._collected, self._collections, generation = False, self._collections + 1, self._exec_generation
        collected = False  # set once the copy succeeded; the end of the collection (`_fetchable_after`) is one step
        try:
            self.settle_deadline()
            self._refuse_if_ended(unless=(DL.MOUNT_ABORTED,))
            try:
                state = self._cells.quiesce("before collection")
                if not CellRunner.quiet(state):
                    log.error("processes left before collection: %s", state)
                    raise SandboxError("the agent's processes could not be shown stopped before collection")
                result = self._collect(Path(dest_dir), outputs)
                collected = True
                return result
            except BaseException:
                self.keep_evidence = True
                raise
        finally:
            self._fetchable_after(generation, collected)

    def _fetchable_after(self, generation: int, collected: bool) -> None:
        """A collection ends, however it ends: it is counted out and the run's fetchability decided in one critical
        section, so that of two collections that end together the later one sees the earlier one gone. The last one to
        end decides (`fetch.py`): the run is fetchable only when that one collected, no cell began or ended since the
        cells' generation it noted before its quiesce, none runs, and no other collection runs."""
        with self._fetch_lock:
            self._collections -= 1
            self._collected = (
                collected and generation == self._exec_generation and not self._execs and self._collections == 0
            )

    def fetch(self, path: str, base: str | Path) -> Path | None:
        """One file the agent left under /tmp, or under /work outside /work/output, copied to `base` after the
        collection and before the stop (`fetch.py`); None when it cannot be, the reason in `base/fetched.jsonl`. The
        copy is the collection's (`copyout`, as root, never following a link) with the agent's container frozen: from
        the host's disk for /work, through the init's root for /tmp (`_fetch_copy`); never `docker cp`, nothing run in
        the container. No `exec` or `collect` begins while it runs, and none may be under way. The harness's own failure
        raises `InfraError` of kind `output_collection` and keeps the run's disks, as a failed collection does."""
        with self._stop_lock, self._fetch_lock:
            try:
                ready = FETCH.not_ready(self._collected and not self._execs, self._stopped)
                return FETCH.fetch_one(
                    path, base, refused=ready, copy=self._fetch_copy,
                    token=self.spec.token.reveal() if self.spec.token else "",
                )  # fmt: skip
            except Exception:
                self.keep_evidence = True  # a source is never deleted after a failed copy
                raise

    def _fetch_copy(
        self, place: str, rel: str, dst: Path, accepted: Callable[[], None], made: Callable[[int, int], None]
    ) -> bool:
        """`fetch`'s copy of one file, with the agent's container frozen by the fetch itself (`_fetch_frozen`). /tmp is
        the container's own tmpfs, which the host reaches only through a process of the container: the copy helper, as
        root, pins the init the frozen container's inspection names and reaches `tmp` from its root
        (`fetch.BehindRoot`), so the copy reads the agent's /tmp or fails. /tmp and /work are both the agent's own
        trees, so each is listed with `restore_locked` (as the collection lists /work): as root the helper changes no
        mode, but a file the agent locked that has another link is refused as unreadable under both, never as a link
        out of the output."""
        with self._fetch_frozen(place) as state:
            if place == FETCH.WORK:
                return FETCH.copy_one(
                    self.host, self.dir / "work", rel, dst, accepted=accepted, made=made,
                    max_bytes=self.s.limits.work_disk_bytes, restore_locked=True,
                )  # fmt: skip
            host = FETCH.BehindRoot(self.host, state["pid"], state["id"])
            root = FETCH.PROC / str(state["pid"]) / "root" / FETCH.TMP
            return FETCH.copy_one(
                host, root, rel, dst, accepted=accepted, made=made,
                max_bytes=self.s.limits.tmp_bytes, restore_locked=True,
            )  # fmt: skip

    @contextlib.contextmanager
    def _fetch_frozen(self, place: str) -> Iterator[dict[str, Any] | None]:
        """A fetch's own freeze of the agent's container (never `_frozen`, which the collection keeps as it is): a
        container that is not running has no /tmp (`fetch.Unavailable`), and its /work on the host's disk is read as is
        (None), as `_frozen` reads it; one already paused is refused, never thawed; the fetch's pause must be shown in
        the cgroup, then one inspection gives the id, the init's pid and its running and paused state the copy is made
        with. After the copy an inspection must show it the same, still frozen; then it is thawed, and another must show
        it the same and no longer paused, whatever the copy did (a refusal too). The name is read once, for the
        container's full id: every pause, unpause and later inspection names that id, never a name another container
        may take meanwhile. A pause that fails may still have taken effect (a client that timed out): the container
        shown paused then is thawed (`_fetch_pause`). Anything else is the harness's failure (`SandboxError`); the
        caller removes the copy."""
        before = self._fetch_state(self.names.agent)
        if before is None or not before["running"]:
            if place == FETCH.TMP:
                raise FETCH.Unavailable("the agent's container is not running: its /tmp is gone")
            yield None
            return
        if before["paused"]:
            raise SandboxError("the agent's container was already paused: a fetch thaws only what it paused")
        agent = before["id"]
        if not FETCH.CONTAINER_ID.fullmatch(agent):
            raise SandboxError("the agent's container has no full id to freeze it by for a fetch")
        self._fetch_pause(agent)
        frozen: dict[str, Any] | None = None
        try:
            frozen = self._fetch_state(agent) if self._cgroup_frozen(agent) else None
            if frozen is None or (frozen["id"], frozen["running"], frozen["paused"]) != (agent, True, True):
                raise SandboxError("the agent's container could not be shown frozen before a file was fetched")
            if frozen["pid"] <= 1:
                raise SandboxError("the agent's container's init has no pid to reach its /tmp by")
            yield frozen
            if self._fetch_state(agent) != frozen:
                raise SandboxError("the agent's container changed while a file was fetched from it")
        finally:  # on every way out, a refusal's too: what the fetch paused is thawed and shown so
            thawed = self.host.docker("unpause", agent, check=False, timeout=60)
            if thawed.returncode != 0:
                log.error("the agent's container could not be thawed after a fetch: %s", describe_stderr(thawed.stderr))
                raise SandboxError("the agent's container could not be thawed after a file was fetched")
            if self._fetch_state(agent) != {**(frozen or before), "paused": False}:
                raise SandboxError("the agent's container is not as it was, thawed, after a file was fetched")

    def _fetch_pause(self, agent: str) -> None:
        """Pause the agent's container, named by its id, for a fetch. On any error the pause may still have taken effect
        (a client that timed out, exit 124): an inspection by the id that shows it paused has it unpaused by the id, and
        the fetch fails as the harness's (`SandboxError`) either way."""
        try:
            paused = self.host.docker("pause", agent, check=False, timeout=60)
            if paused.returncode == 0:
                return
            log.error("the agent's container was not paused for a fetch: %s", describe_stderr(paused.stderr))
        except Exception as error:  # whatever the client did, the pause may have taken effect: checked below
            log.error("the agent's container was not paused for a fetch: %s", describe_error(error))
        try:
            state = self._fetch_state(agent)
            if state is not None and state["paused"]:
                thawed = self.host.docker("unpause", agent, check=False, timeout=60)
                if thawed.returncode != 0:
                    log.error("a failed pause for a fetch was not undone: %s", describe_stderr(thawed.stderr))
        except Exception as error:  # the fetch fails all the same; the run's disks are kept
            log.error("a failed pause for a fetch could not be checked: %s", describe_error(error))
        raise SandboxError("the agent's container could not be frozen before a file was fetched")

    def _fetch_state(self, ref: str) -> dict[str, Any] | None:
        """The agent's container's id, init pid, and running and paused state, from one `docker inspect` of `ref` (its
        name, then its id); None when docker says it does not exist; `SandboxError` when it cannot say."""
        done = self.host.docker("inspect", ref, check=False, timeout=TD.WAITS.command_s)
        info = hostops.inspect_from(done)
        if info is None and done.returncode == 1 and re.search(r"no such (object|container)", done.stderr.lower()):
            return None
        state = (info or {}).get("State") or {}
        running, paused = state.get("Running"), state.get("Paused")
        if info is None or not isinstance(running, bool) or not isinstance(paused, bool):
            raise SandboxError("the agent's container could not be inspected for a fetch")
        return {"id": str(info.get("Id", "")), "pid": int(state.get("Pid") or 0), "running": running, "paused": paused}

    def _collect(self, dest: Path, outputs: Sequence[str]) -> dict[str, Any]:
        for rel in outputs:
            if rel.startswith("/") or ".." in Path(rel).parts:
                raise SandboxError("an output to collect must be a relative path inside the working directory")
        dest.mkdir(parents=True, exist_ok=True)
        self.note_evidence(dest)
        got = dict.fromkeys(outputs, False)
        refused: dict[str, Any] | None = None
        try:
            copies = [(rel, dest / "work" / rel) for rel in outputs]
            with self._frozen():  # nothing of the agent's can change the tree while it is listed and copied
                work = self.dir / "work"
                copied = copyout.copy_tree(
                    self.host, work, copies, max_bytes=self.s.limits.work_disk_bytes, restore_locked=True
                )
            got = {rel: copied[rel] is not None for rel in outputs}
        except copyout.UnsafeOutput as unsafe:  # the agent's own doing: for the scorers, never a set-aside
            refused = self._meta["refused_output"] = copyout.record(unsafe.refused)
        except SandboxError as failed:  # the copy command, the disk or the copy failed: the harness's own failure
            raise kinds.collection_error("the run's outputs", str(failed)) from None
        self._inputs_unchanged()
        if self.spec.mode is DataPathMode.MOUNT:
            self._note_io_mode()  # while the sidecar runs, and before the direct check below, which may refuse
        if self.spec.mode is DataPathMode.MOUNT and self.s.mount.io_mode == DIRECT:
            self._direct_io_held()  # while the sidecar runs: its log is read in it
        self._meta["infra_check"] = check = self.infra_check()  # while everything runs
        result: dict[str, Any] = {"outputs": got, "deaths": check["deaths"]}
        if refused is not None:
            result["refused_output"] = refused
        if self.spec.mode is DataPathMode.REST:
            self._stop_gate()
            if "served_bytes" not in self._meta:  # counted once (O22): a second collection finds the gate already gone
                lines, caps, mark = self._gate_log_lines(), self.s.served_caps, self._meta.get("run_start")
                self._meta["served_bytes"] = gatelog.served(lines, self._meta["gate_stop"], caps, run_start=mark)
            log_copy = [("requests.jsonl", dest / "gate-requests.jsonl")]
            try:  # the gate's own file, in a directory only the gate writes: anything amiss there is not the agent's
                if not copyout.copy_tree(self.host, self.dir / "gatelog", log_copy, max_bytes=None)["requests.jsonl"]:
                    raise SandboxError("copying a file out of the sandbox failed: it is missing")  # made at start
            except SandboxError as failed:
                raise kinds.collection_error("the gate log", str(failed)) from None
            result["gate_log"] = "gate-requests.jsonl"
        if self._readlog is not None:
            self._collect_readlog(dest, result)
        (dest / "metadata.json").write_text(json.dumps(self.metadata(), indent=1, default=str), encoding="utf-8")
        return result

    @contextlib.contextmanager
    def _frozen(self) -> Iterator[None]:
        """Freeze every process of the agent's container through its cgroup (`docker pause`) while its outputs are
        listed and copied, and thaw it after, whatever happened (O19). Whatever of the agent's survived the kills before
        collection, renamed or hidden among zombies, is frozen with the rest: the freeze is confirmed by the cgroup's
        own state (`frozen 1` in `cgroup.events`), never by a list of processes, and a freeze that cannot be confirmed
        stops the collection before anything is listed, as the harness's failure. A container that runs nothing can
        change nothing and is not frozen."""
        info = TD._inspect(self.host, self.names.agent, TD.WAITS)
        if info is not None and info.get("unknown"):
            raise SandboxError("the agent's container could not be inspected before its outputs were copied")
        if info is None or not info["running"]:
            yield
            return
        paused = self.host.docker("pause", self.names.agent, check=False, timeout=60)
        try:
            if paused.returncode != 0 or not self._cgroup_frozen(info["id"]):
                log.error(
                    "the agent's container was not frozen (%s): %s", paused.returncode, describe_stderr(paused.stderr)
                )
                raise SandboxError("the agent's container could not be frozen before its outputs were copied")
            self._meta["frozen_for_collection"] = True
            yield
        finally:
            thawed = self.host.docker("unpause", self.names.agent, check=False, timeout=60)
            if paused.returncode == 0 and thawed.returncode != 0:
                log.error("the agent's container could not be thawed: %s", describe_stderr(thawed.stderr))

    def _cgroup_frozen(self, container_id: str) -> bool:
        """Whether the container's cgroup says it is frozen; False when its state cannot be read."""
        for directory in (
            TD.CGROUP_ROOT / "system.slice" / f"docker-{container_id}.scope",
            TD.CGROUP_ROOT / "docker" / container_id,
        ):
            try:
                events = self.host.read_text(directory / "cgroup.events")
            except OSError:
                continue
            return "frozen 1" in events.splitlines()
        return False

    def _stop_on_purpose(self, role: str) -> None:
        """Note that the harness itself is about to stop a watched container: its state read now, just before, stands as
        its last state of the run, so the stop that follows is never counted as a death of infrastructure (O16, O17).
        A death before this moment still shows in that state."""
        w = self._watched.get(role)
        if w is None or "stopped_by_harness" in w:
            return
        try:
            end, why = self.obs.state(w["container"])
        except Exception as e:  # unknown, never clean: the state that cannot be shown is a problem of its own
            end, why = None, f"its state could not be read before the harness stopped it ({type(e).__name__})"
        w["stopped_by_harness"] = {"end": end, "why": why}

    def _stop_gate(self) -> None:
        """SIGTERM the gate and wait for it to exit, so that it writes its close line for every client connection still
        open before its log is copied (`docker rm -f` is a SIGKILL and leaves no line). Never costs the collection. The
        stop is the harness's own, marked as such before the signal, so the run's record does not call it a death."""
        note = self._meta["gate_stop"] = {"signalled": False}
        try:
            self._stop_on_purpose("gate")
            r = self.host.docker("kill", "-s", "TERM", self.names.gate, check=False, timeout=30)
            note["signalled"] = r.returncode == 0
            deadline = time.monotonic() + GATE_STOP_WAIT_S
            while note["signalled"] and time.monotonic() < deadline:
                state = (hostops.inspect(self.host, self.names.gate) or {}).get("State", {})
                if state.get("Running") is False:
                    note["exit_code"] = state.get("ExitCode")
                    self._note_end(GATE)  # its connections to the provider are closed: its requests' processes die
                    break
                self._sleep(0.1)
            logs = self.host.docker("logs", self.names.gate, check=False, timeout=30)
            note["output_read"] = logs.returncode == 0
            if note["output_read"]:  # only output that was read can show that nothing went wrong (O22)
                said = logs.stderr + logs.stdout
                note["log_write_failed"] = "GATE LOG FAILED" in said
                note["teardown_incomplete"] = any(m in said for m in TEARDOWN_TROUBLE)  # a close line may be missing
            else:  # unknown, never "no failure": the count of the bytes served is then unknown too
                note["log_write_failed"] = note["teardown_incomplete"] = None
        except Exception as e:
            note["error"] = describe_error(e)

    def sidecar_errors(self) -> dict[str, Any] | None:
        """Deprecated: `mount_errors()`, the name both backends answer to, gives the same answer."""
        warnings.warn(
            "DockerSandbox.sidecar_errors() is deprecated: call mount_errors(), which both backends have",
            DeprecationWarning,
            stacklevel=2,
        )
        return self.mount_errors()

    def mount_log(self) -> dict[str, Any] | None:
        """oneclient's INFO log as the sidecar holds it, `{"text": ...}` with the token replaced by `<token>`, or
        `{"unavailable": reason, "stderr": ...}`; None without a sidecar (`api.InfraReadings`). A study reads it here,
        never with a `docker exec` of its own."""
        if self.spec.mode is not DataPathMode.MOUNT:
            return None
        r = self.host.docker(
            "exec", self.names.sidecar, "cat", f"{SIDECAR_LOG_DIR}/oneclient.INFO", check=False, timeout=60
        )
        if r.returncode != 0:
            return {"unavailable": "the oneclient log could not be read", "stderr": stderr_digest(r.stderr)}
        token = self.spec.token.reveal() if self.spec.token else ""
        return {"text": r.stdout.replace(token, "<token>") if token else r.stdout}

    def mount_errors(self) -> dict[str, Any] | None:
        """Warnings and errors of the oneclient sidecar by origin (`oneclient_log.summarize` of `mount_log()`'s text),
        or its `{"unavailable": reason, ...}`; None without a sidecar."""
        found = self.mount_log()
        if found is None or "text" not in found:
            return found
        return summarize_oneclient_log(found["text"])

    def metadata(self) -> dict[str, Any]:
        """The facts of the run for its record. Never a secret: tokens are not in it, and the sidecar's log is summarised."""
        with self._meta_lock:  # a cell's deadline may be writing its record from its timer's thread (O34)
            meta = json.loads(json.dumps(self._meta, default=str))
        if not self._stopped and self._cells is not None:
            meta["cells"] = len(self._cells.cells)
            meta["memory"] = {k: v for k, v in self.obs.memory_facts(self.names.agent).items() if k != "events"}
            meta["containers"] = {r: self.obs.totals(c) for r, c in self._cells.roles.items()}
            check = self.infra_check()
            meta["container_deaths"], meta["infra_death"] = check["deaths"], check["death"]
        if self.spec.mode is DataPathMode.REST:
            try:
                meta["gate"] = gatelog.summarize(self._read_gate_log().splitlines())
            except OSError as e:
                meta["gate"] = gatelog.unknown(f"the gate log could not be read: {e.strerror}")
            except ValueError:  # bytes that are not UTF-8, or a line that is not JSON: unknown, never a crash
                meta["gate"] = gatelog.unknown("the gate log could not be parsed")
        meta["served_bytes"] = self.served_bytes()
        meta["sidecar_log"] = self.mount_errors() if not self._stopped else None
        cellhost.note(self._facts, meta)  # O73: the name the agent's container was created with, beside the node's
        return meta

    # ------------------------------------------------------------------------------------------------ stop
    def stop(self, *, force: bool = False) -> None:
        """Tear down in order and verify; raise `SandboxError` when anything is not gone. Safe to call again (idempotent).

        One teardown at a time: the sampler's thread and the driver's `finally` may both stop; the second waits, then
        finds it stopped. A SIGTERM cannot cut it short (termination.py): that would leave what it exists to remove.
        A stop that ran while a start was still creating things does not count as the last: whatever was registered
        after it began leaves the sandbox not stopped, and `force` runs the teardown again whatever is believed. A
        cell's deadline under way is waited for first, at most its margin, so the teardown never races it (O34)."""
        if self._cells is not None:
            self._cells.wait_decided()
        with TERM.sigterm_deferred(), self._stop_lock:
            self._stop_locked(force)

    def session_kinds(self) -> tuple[str, ...]:
        """The sessions this sandbox's data path holds on the provider, which a run's admission drains after (`fault_drain`):
        its mount for a mount, its REST gate for REST, none for a run with no data path."""
        return {DataPathMode.MOUNT: (MOUNT,), DataPathMode.REST: (GATE,)}.get(self.spec.mode, ())

    def session_ends(self) -> dict[str, float]:
        """When each session of `session_kinds` was shown ended, on `time.monotonic`: the gate when its stop was
        confirmed (the collection stops it, else the removal of its container), the mount when the teardown had stopped
        and removed the oneclient sidecar. A kind the sandbox could not show gone (a stop that failed, was cut, or left
        the mount live) is absent, and unknown is never zero."""
        with self._meta_lock:
            return dict(self._ends)

    def _note_end(self, kind: str) -> None:
        """Record that a session of this kind is shown ended now; the first moment it was shown stands."""
        with self._meta_lock:
            if kind in self._ends:
                return
            self._ends[kind] = time.monotonic()
            self._meta.setdefault("session_ends", {})[kind] = datetime.now(UTC).isoformat(timespec="seconds")

    def teardown_left(self) -> dict[str, Any]:
        """What a stop under way has not yet shown removed, for the record of one that was cut at its deadline (O42): the
        phase it is in (`step`), how many of the sandbox's containers it has not removed, whether its network is not,
        and how many of its mounts are not unmounted. Counts and a phase name, never a name of the configuration; read
        from what the stop has noted, so it asks the host nothing and cannot wait on it. What a step did not show
        removed counts as left: `containers` counts every container the start registered that the stop has not yet
        shown removed, as of its last look (a one-shot `--rm` that went by itself is counted until the stop has looked
        for it, and one a start still in flight creates after the stop looked is not)."""
        return {
            "step": self._teardown_step,
            "containers": sum(1 for c in self._containers if c not in self._removed),
            "network": self._net is not None and not self._net_removed,
            "mounts": len([m for m in self._mounts if m not in self._unmounted]),
        }

    def _step(self, errors: list[str], fn: Callable[..., Any], *a: Any) -> bool:
        """Every step runs whatever an earlier one raised (a timeout, a daemon error); a failure is recorded. Whether
        the step succeeded."""
        try:
            fn(*a)
        except Exception as e:
            log.error("teardown step %s failed: %s", getattr(fn, "__name__", "step"), describe_error(e))
            errors.append(f"a teardown step failed ({type(e).__name__})")
            return False
        return True

    def _step_token_files(self, errors: list[str]) -> None:
        """The teardown's first step, `_remove_token_files`, with its own message kept in the error the teardown raises:
        it names the path and kind of what is left (never a content), which an operator needs to find it."""
        try:
            self._remove_token_files()
        except SandboxError as e:
            log.error("teardown step _remove_token_files failed: %s", describe_error(e))
            errors.append(str(e))
        except Exception as e:
            log.error("teardown step _remove_token_files failed: %s", describe_error(e))
            errors.append(f"a teardown step failed ({type(e).__name__})")

    def _stop_locked(self, force: bool = False) -> None:
        if self._stopped and not force:
            return
        if self._cells is not None and self._cells.ended is not None:
            # a run a cell's deadline ended is set aside as infrastructure: its disks are kept, as a failed collection's
            # are, whichever stop comes first, the deadline's own or the driver's (O34)
            self.keep_evidence = True
        with self._created_lock:
            created = self._created
        errors: list[str] = []
        complete = False
        self._sampler_stop.set()
        try:
            # first, on every path, a held sandbox's and a kept run's included: a secret is never evidence (O05), and a
            # step below that raises or hangs must find none left on disk
            self._teardown_step = "token files"
            self._step_token_files(errors)
            held: set[str] = set()
            if self.names.sidecar in self._containers:
                # a oneclient sidecar was started (or tried), also after a failed start: the readers stop, the FUSE
                # mount goes, then the sidecar, then the agent; no container is killed with the mount live (O15)
                self._teardown_step = "fuse teardown"
                log_path = self.s.work_root / TD.TEARDOWN_LOG_DIR / f"{self.sid}.jsonl"
                agent = self.names.agent if self.names.agent in self._containers else None
                res = TD.ordered_fuse_teardown(
                    self.host,
                    agent,
                    self.names.sidecar,
                    self.dir / "mount",
                    waits=self.waits,
                    log_path=log_path,
                    agent_sleep=self._init_sleep,
                )
                self.teardown_log = res.log
                self._removed.update(res.removed)
                errors.extend(res.errors)
                if res.fuse_safe and self.names.sidecar in res.removed:
                    self._note_end(MOUNT)  # oneclient is gone, so its last connection to the provider has closed
                if not res.fuse_safe:
                    held = {self.names.agent, self.names.sidecar}
            self._teardown_step = "containers"
            for c in reversed(self._containers):
                if c not in held and self._step(errors, hostops.remove_container, self.host, c):
                    self._removed.add(c)
                    if c == self.names.gate:
                        self._note_end(GATE)  # a gate not stopped before (no collection) is gone with its container
            if held:  # the network and the mounts cannot go while those two live: all of it is left for a retry
                errors.append("the sidecar and the agent are left running with a FUSE mount that could not be released")
                if self._readlog is not None:  # the run directory stays: a log that holds the token must not stay in it
                    self._teardown_step = "read log"
                    self._scrub_readlog(errors)
            else:
                self._remove_the_rest(errors)
            complete = not errors
            if complete:  # a mount or a gate that was never started is nothing left connected
                for kind, name in ((MOUNT, self.names.sidecar), (GATE, self.names.gate)):
                    if kind in self.session_kinds() and name not in self._containers:
                        self._note_end(kind)
        finally:
            with self._created_lock:  # and only if nothing was registered since this teardown began
                self._stopped = complete and self._created == created
            if self._stopped and (kept := self._drop_mount_record()) is not None:
                errors.append(kept)
                self._stopped = False
            if self._stopped:
                TERM.unregister(self)
        if errors:
            raise SandboxError("sandbox cleanup incomplete: " + "; ".join(errors))

    def _mounts_may_be_live(self, errors: list[str]) -> bool:
        """Whether a mount of the sandbox may still be live: an unmount that failed, a mount table that cannot be shown
        whole, a mount the table still lists under the run directory, or one with the identity of a mount the sandbox
        made anywhere in the table, wherever it was moved to. Unknown is live (C19)."""
        if errors:  # the unmounts above are the only steps that ran since the caller began counting
            return True
        try:
            table = hostops.parse_mountinfo(self.host.read_text("/proc/self/mountinfo"))
        except (OSError, SandboxError):
            return True
        under, ours = str(self.dir).rstrip("/") + "/", self._identities()
        return any(m["mountpoint"].startswith(under) or hostops.mount_identity(m) in ours for m in table)

    def _remove_the_rest(self, errors: list[str]) -> None:
        self._teardown_step = "network and mounts"
        if self._net:  # a leaked network keeps its subnet
            self._net_removed = self._step(errors, hostops.remove_network, self.host, self._net)
        unmount_errors: list[str] = []
        for m in reversed(self._mounts):
            if self._step(unmount_errors, self.host.unmount, m):
                self._unmounted.add(m)  # a set: a stop tried again asks again, and counts each mount once
        errors.extend(unmount_errors)
        if self.keep_evidence:
            with self._meta_lock:  # `metadata()` may be reading it from another thread
                self._meta["evidence_kept"] = {
                    "under": "sandbox.work_root",
                    "directory_id": self.sid.rsplit("-", 1)[-1],
                    "relocated": False,
                }
        self._teardown_step = "run directory"
        if self.keep_evidence and self._readlog is not None:
            self._scrub_readlog(errors)  # the collector is gone: its log cannot grow, and a secret is never evidence
        if self._mounts_may_be_live(unmount_errors):
            # a directory is never moved, renamed or removed while a mount under it may be live: the mount would go with
            # it, to a path no probe looks at, and the lease would be freed over a live mount (O15, C19)
            errors.append(
                "the run directory is left where it is: a mount under it may be live, or one of its own elsewhere"
            )
            return
        if self.keep_evidence and self._token_files_left():  # a secret is never evidence: the run stays where it is
            with self._meta_lock:
                self._meta["evidence_kept"]["left_in_place"] = "a copy of the data-path token could not be removed"
            errors.append(
                "the run directory is left where it is: a copy of the data-path token in it could not be removed, "
                "so it is not kept as evidence"
            )
            return
        if self.keep_evidence:  # the copy failed: the disks hold the only record of the run
            if self._ca_copy is not None:  # the CA bundle is configuration, not evidence: it is never kept with the run
                self._step(errors, lambda: self.host.run(["rm", "-f", str(self._ca_copy)], 20, sudo=True))
                if self._ca_copy.exists():
                    errors.append("the run's copy of the CA bundle could not be removed before the evidence was kept")
            kept = self.s.work_root / "_kept_evidence"
            self._step(errors, lambda: self.host.run(["mkdir", "-p", str(kept)], 20, sudo=True))
            self._step(errors, lambda: self.host.run(["mv", str(self.dir), str(kept / self.sid)], 60, sudo=True))
            with self._meta_lock:
                self._meta["evidence_kept"]["relocated"] = True
            if self.dir.exists() or not (kept / self.sid).exists():
                errors.append("the evidence could not be moved to the place it is kept")
        else:
            self._step(errors, lambda: self.host.run(["rm", "-rf", "--one-file-system", str(self.dir)], 300, sudo=True))
            if self.dir.exists():  # verified, not assumed
                errors.append("the run directory still exists")

    def __enter__(self) -> DockerSandbox:
        return self

    def __exit__(self, *exc: object) -> None:
        self.stop()


def _linux() -> bool:
    """Whether this host passes a Unix socket through a bind (the read-log channel): Linux only."""
    return sys.platform.startswith("linux")


def _no_step_log(step: str, **facts: Any) -> dict[str, Any]:
    """The step log a restore passes the teardown's unmount, which records each step; a restore keeps none of them."""
    return {}


__all__ = ["DockerSandbox"]
