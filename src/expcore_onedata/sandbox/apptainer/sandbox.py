# Provenance: new
"""One sandboxed run on an HPC batch node: setuid Apptainer for the cells, the core's gate and the egress collector as
helper processes on the node, over an injectable `NodeOps` (O56).

`ApptainerSandbox` is the platform layer's `Sandbox` (`api.py`), and also what `SandboxPlatform` (`provider.py`) and the
code tool call of a sandbox beyond that protocol: `start`/`begin`/`abandon`, `exec`, `mark_run_start`, `collect`,
`fetch`, `stop`, `metadata`, `record`, `read_only_inputs`, `settle_deadline`, `gate_refusals`, `served_bytes`,
`mount_io_mode`, `session_kinds`, `session_ends`, `teardown_left`, `keep_evidence`, `stopped`, `tool_server_process`;
for the egress instrument (`expcore.egress.EgressLog`) `egress_log`, `egress_declaration` and `egress_nonce`; for the
read-log instrument (`expcore_onedata.readlog.ReadLog`) `read_log`, `readlog_nonce` and `readlog_expected_peer_uid`; for
the process visibility instrument (`expcore.visibility.ProcessVisibility`) `process_visibility`; and for a study's
reading after the run, with Docker's names and shapes (`api.InfraReadings`), `infra_check`, `mount_log` and
`mount_errors`.

Per run, under `work_root/<sid>` (owner-only, on the node's tmpfs), recorded first in `work_root/_runs/<sid>.json`
(`runs.py`), so a driver killed outright is reaped by the next start and its key held by the probe:

* `work/`, `tmp/` and `shm/`: the cell's `/work`, `/tmp` and `/dev/shm`, kept across cells, bounded by the watch;
  with `work_disk = "image"`, `work/` holds the run's ext3 image instead, a directory of which is the cell's `/work`,
  a write past its size refused with ENOSPC as on Docker, proven before the agent's first cell (`workdisk.py`, O71);
* the egress collector (`egress-collector.py`, a pinned copy), started first, on a fresh 0700 socket directory that
  every cell binds read-only at `/hpcop-egress`; the pinned egress shim, preloaded in every cell through a bound
  `/etc/ld.so.preload`; a canary connect from inside a cell opens the collector's log before anything else runs, and
  proves the watch sees a cell's processes, or the start fails;
* with `readlog_collector_sha256` declared (O91), the read-log channel (`readlogrun.py`): its collector, a second
  helper, started before any cell; its socket directory and the client module bound read-only in every cell at fixed
  targets; a canary sent through the real client from inside a cell; at the collection the collector stopped and its
  log read once
  (`read_log()`), a log that is missing or has no end line reading as unknown, never as no reads;
* REST: the core's gate on 127.0.0.1 (`gaterun.py`), with the token in its memory alone; the cell resolves the zone's
  and the provider's names to the loopback and trusts the run's CA; its `ONEDATA_TOKEN` is the placeholder (O23);
* a mount: oneclient on the node, outside every cell, by the helper of hook (c) (`mounthook.py`, `hostmount.py`); a
  mount run is refused at its start without the helper, without `[sandbox.mount]`, and by the helper itself for a
  direct mount (HPC mounts are proxy-only until the direct-I/O comparison passes);
* no name server: every cell binds the neutral `resolv.conf` (`cellresolv`: no name server, no search or domain line,
  the file a Docker agent binds too) and an `nsswitch.conf` whose hosts are `files`, so the C library resolves the
  names of `/etc/hosts` alone: the federation's, as Docker's `--add-host` gives them (`facts.py`, `dns_none`); the
  start has a cell read the file back, and the run records its hash (`resolv_conf_sha256`);
* every cell one `apptainer exec --containall` (`cells.py`, `argv.py`), the root of the image and every bind but
  `/work`, `/tmp` and `/dev/shm` read-only, proved at the start as on Docker, with the read-only inputs (O20).
* every cell's command under `prlimit --nofile=N:N` and `taskset -c <cores>` (`limits.py`, O70): the open-file limit
  and the pin the canary reads back from inside a cell, with the watch's polls of `pids`, the cores of the run's
  tasks and the gate's memory; each run's `infrastructure_facts.limits` says which readings were shown.

What departs from the Docker sandbox is recorded in every run's metadata (`facts.py`).
"""

from __future__ import annotations

import contextlib
import errno
import json
import logging
import os
import re
import secrets
import signal
import stat
import sys
import threading
import time
import uuid
import warnings
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

from expcore.config.loading import ConfigError
from expcore.egress import Declaration, declaration
from expcore_onedata import tls as TLS
from expcore_onedata.fault_drain import GATE, MOUNT
from expcore_onedata.sandbox import attribution as AT
from expcore_onedata.sandbox import (
    cellhost,
    cellresolv,
    gatelog,
    gatepolicy,
    hostfacts,
    infrafacts,
    inputs,
    kinds,
    tokenfiles,
)
from expcore_onedata.sandbox import deadline as DL
from expcore_onedata.sandbox import fetch as FETCH
from expcore_onedata.sandbox import termination as TERM
from expcore_onedata.sandbox.api import (
    DataPathMode,
    ExecResult,
    ReadOnlyInput,
    SandboxError,
    SandboxIntegrityError,
    SandboxSpec,
    ServerProcess,
    StartRefused,
)
from expcore_onedata.sandbox.apptainer import argv as AV
from expcore_onedata.sandbox.apptainer import (
    facts,
    gaterun,
    helpers,
    layout,
    loopback,
    readlogrun,
    runs,
    sockets,
    workdisk,
    workproof,
)
from expcore_onedata.sandbox.apptainer import limits as LM
from expcore_onedata.sandbox.apptainer import stuck as STUCK
from expcore_onedata.sandbox.apptainer.cells import RUN_ENDED_FACT, AppCellRunner
from expcore_onedata.sandbox.apptainer.collect import Collection
from expcore_onedata.sandbox.apptainer.infra import InfraCheck
from expcore_onedata.sandbox.apptainer.mounthook import MOUNT_REFUSED, MountHelper, MountHelperFactory
from expcore_onedata.sandbox.apptainer.node import NodeOps
from expcore_onedata.sandbox.apptainer.stuckread import Diagnosis
from expcore_onedata.sandbox.apptainer.teardown import Teardown
from expcore_onedata.sandbox.apptainer.watch import Watch, spaces_of
from expcore_onedata.sandbox.cellhost import OwnNames
from expcore_onedata.sandbox.cells import OUTPUT_CAP_BYTES
from expcore_onedata.sandbox.completion import ExecIncomplete
from expcore_onedata.sandbox.containers import (
    CA_PATH,
    CERTIFI_PROBE,
    ENV_CA_BUNDLES,
    ENV_TOKEN,
    ENV_VERIFY_SSL,
    ENV_ZONE_HOST,
    certifi_bundle,
    trust_targets,
)
from expcore_onedata.sandbox.hostops import describe_error, describe_stderr
from expcore_onedata.sandbox.oneclient_log import summarize as summarize_oneclient_log
from expcore_onedata.sandbox.registry import DEFAULT, Registry
from expcore_onedata.sandbox.sandbox import READ_ONLY_PROBE, RUN_KEY, RUN_START_POLLS
from expcore_onedata.sandbox.settings import SandboxSettings

log = logging.getLogger(__name__)

COLLECTOR_READY = "egress collector ready"
LOG_UNREAD = "the oneclient log could not be read"
GATE_ATTEMPTS = 3  # a free port another process took before the gate bound it: tried again with another
PROBE_S = 60.0
RESTORE_BUDGET_S = (
    90.0  # a restore's own total deadline: below the 100 s the runner waits for one (`cells.RESTORE_WAIT_S`)
)
RESTORE_LOCK_S = 60.0  # the most a stop waits for a restore to end once told to (its step may be an unmount of 30 s)


class ApptainerSandbox:
    """The `Sandbox` of the platform layer on an HPC batch node. Build it with `start`; stop it with `stop`."""

    _own_scan: dict[str, Any] | None = None  # the facts of the agent node's names in the gate's scan (O73)
    _own: OwnNames = OwnNames()  # what the agent node says of its own names, asked once at the start's checks (O73)
    _collected = False  # a collection succeeded and no cell ran since: what `fetch` waits for
    _execs = 0  # execs under way: a fetch meanwhile is refused
    _exec_generation = 0  # one more at each exec's start and end: a collection compares it with what it noted first
    _collections = 0  # collections under way: one that ends while another runs makes nothing fetchable

    def __init__(
        self,
        node: NodeOps,
        settings: SandboxSettings,
        spec: SandboxSpec,
        *,
        registry: Registry = DEFAULT,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        config_sha256: str | None = None,
        output_cap_bytes: int = OUTPUT_CAP_BYTES,
        mount_helper: MountHelperFactory | None = None,
        attribute: Callable[[dict[str, Any] | None], Mapping[str, Any]] | None = None,
        **docker_only: Any,  # the Docker sandbox's options a platform may pass to every backend (waits, sampling)
    ) -> None:
        self.node, self.s, self.spec, self.registry = node, settings, spec, registry
        self.app = settings.apptainer
        self.work_image = self.app is not None and self.app.work_disk == "image"  # O71: /work an ext3 image
        self._sleep, self._clock, self._output_cap, self._mount_factory = sleep, clock, output_cap_bytes, mount_helper
        # a test's own verdict function for `deadline.Escalation.attribute`; by default the run's is built from its spec
        # (`SandboxSpec.held_down`, `space_holders`: `attribution.attributer`, asked at the deadline's `survived` step)
        self._attribute = attribute
        key = re.sub(r"[^A-Za-z0-9_.-]", "_", spec.lease_key or spec.run_key)[: sockets.RUN_KEY_CHARS]
        self.sid = f"{key}-{uuid.uuid4().hex[: sockets.RUN_SUFFIX_CHARS]}"  # at most `sockets.RUN_ID_MAX_BYTES`
        self.dir = settings.work_root / self.sid
        self.run_tag = f"{AV.RUN_TAG}={self.sid}"
        self.egress_nonce = secrets.token_hex(16)
        self._readlog = readlogrun.Channel(self)  # O91: on only when the platform pins the collector
        self._meta: dict[str, Any] = {
            "run_key": spec.run_key,
            "data_path": spec.mode.value,
            "listing": spec.listing if spec.mode is DataPathMode.REST else None,
            "backend": self.app.record() if self.app is not None else {"backend": "apptainer"},
            "images": {},
            "tls": settings.tls.record(),
            "certifi": None,
            "cell_deadline": {"grace_s": settings.kill_grace_s, "margin_s": DL.margin_s(settings.kill_grace_s)},
        }
        if config_sha256:
            self._meta["platform_config_sha256"] = config_sha256
        self._meta_lock = threading.RLock()
        self._facts = infrafacts.InfrastructureFacts(self._meta, self._meta_lock)  # the one writer of its facts (O89)
        self._set_facts_record("image_unverified" if self.work_image else "directory")
        self._evidence: list[Path] = []  # where `collect` wrote its evidence: a host path, never in the metadata
        self._phase = threading.Lock()
        self._agent_began, self._steps_running, self._refusals_seen = False, 0, 0
        self._stopped, self._stop_lock = True, threading.Lock()
        self._fetch_lock = threading.Lock()  # held by a fetch throughout; by `exec` and `collect` only to change state
        self._abandoned = threading.Event()
        self._created, self._created_lock = 0, threading.Lock()
        # held by a mount restore for the whole of it, and by a stop around its teardown: the teardown never runs beside
        # a restore that may still write the token file or start a process (`_restore_host_mount`, `stop`)
        self._restore_lock = threading.Lock()
        self._cells: AppCellRunner | None = None
        self._watch: Watch | None = None
        self._limits = LM.LimitsCheck(
            cpus=settings.limits.cpus, pids=settings.limits.pids, nofile=settings.limits.nofile,
            gate_memory_bytes=settings.limits.gate_memory_bytes, has_gate=spec.mode is DataPathMode.REST,
        )  # fmt: skip
        self._helpers: dict[str, helpers.Helper] = {}
        self._mount: MountHelper | None = None
        self._token_files: list[Path] = []
        self._ca_bytes: bytes | None = None
        self._ca_copy: Path | None = None
        self._inputs: tuple[ReadOnlyInput, ...] = ()
        self._input_copies: list[tuple[Path, str]] = []
        self._image_identity: layout.Identity | None = None
        self._binds: list[AV.Bind] = []
        self._env: dict[str, str] = {}
        self._gate_port: int | None = None
        self._canary_port: int | None = None
        self._ends: dict[str, float] = {}
        self._started = time.time()
        self.keep_evidence = False
        self.collection = Collection(self)
        self.teardown = Teardown(self)
        self.infra = InfraCheck(self)

    # ------------------------------------------------------------------------------------------------ start
    @classmethod
    def start(cls, node: NodeOps, settings: SandboxSettings, spec: SandboxSpec, **options: Any) -> ApptainerSandbox:
        """Check the spec and pin the image, then build the sandbox; a failure after anything exists stops it first."""
        self = cls(node, settings, spec, **options)
        self.begin()
        return self

    def abandon(self) -> None:
        """Ask a start running in another thread to stop creating things: it cleans up what it made and raises."""
        self._abandoned.set()

    def _checkpoint(self) -> None:
        if self._abandoned.is_set():
            raise SandboxError("the start was abandoned")

    def register_creation(self) -> None:
        with self._created_lock:
            self._created += 1

    def begin(self) -> None:
        """The blocking half of `start`: check, pin, build. A failure after anything exists stops it first."""
        TERM.raise_if_requested()
        self._validate()
        self._checkpoint()
        self._stopped = False
        self._meta["pending_cleanups_left"] = self.registry.drain()
        self._meta["reaped_orphans"] = runs.reap(self.node, self.s.work_root, own=self.sid)  # never raises
        try:
            self._build()
            self._checkpoint()
            TERM.register(self)
            TERM.raise_if_requested()
        except BaseException as exc:
            try:
                self.stop(force=self._abandoned.is_set())
            except Exception as error:
                self.registry.add_pending(self)
                exc.sandbox = self  # type: ignore[attr-defined]
                log.error("cleanup after a failed start was incomplete: %s", describe_error(error))
            raise

    def _mount_refused(self) -> bool:
        """Whether a mount data path is refused here: no helper is given or the platform declares no `[sandbox.mount]`.
        The run's facts list `mount_refused` exactly when this holds; the helper's own refusals (a direct mount, a run
        without a token) come after it, at the helper's start."""
        return self._mount_factory is None or self.s.mount is None

    def _facts_record(self, work_disk: str) -> dict[str, Any]:
        """The keys `facts.record` makes for the work disk's state. Every record of a run, the one the work disk's proof
        sets again included, is made here, so each carries the platform's `provider_storage` (O57)."""
        return facts.record(
            work_disk,
            mount_refused=self._mount_refused(),
            provider_storage=self.app.provider_storage if self.app is not None else None,
        )

    def _set_facts_record(self, work_disk: str) -> None:
        """Set the keys `facts.record` makes for the work disk's state in the run's `infrastructure_facts`, as the
        work disk's own (`infrafacts`, O89), and leave every other key as it is: the node's readings (`node`, O87), the
        federation's window (`federation_window`, which the platform records from the run's preparation on, O86) and
        whatever else was recorded since the run was made."""
        self._facts.write(infrafacts.WORK_DISK, self._facts_record(work_disk))

    def _validate(self) -> None:
        sp, s = self.spec, self.s
        if self.app is None:
            raise StartRefused('the Apptainer sandbox needs [sandbox] backend = "apptainer" and [sandbox.apptainer]')
        if not RUN_KEY.fullmatch(sp.run_key):
            raise StartRefused("the run key must be 1 to 200 printable ASCII characters without spaces")
        if (sp.token is None) != (sp.mode is DataPathMode.NONE):
            raise StartRefused("a data path takes the data-path token, and no data path takes none")
        if sp.mode is DataPathMode.MOUNT and self._mount_refused():
            raise StartRefused(MOUNT_REFUSED)
        if sp.mode is not DataPathMode.NONE and sp.provider is None:
            raise StartRefused("a data path needs the agent's local provider")
        if sp.mode is DataPathMode.REST and sp.zone is None:
            raise StartRefused("a REST data path needs the zone")
        if sp.mode is DataPathMode.REST and s.federation is not None and s.federation.zone is None:
            raise StartRefused("[sandbox.federation] names no zone, which the REST data path's gate serves (O69)")
        if sp.mode is DataPathMode.REST and s.placeholder_token == sp.token.reveal():
            raise StartRefused("[sandbox] placeholder_token is the run's data-path token: the agent may hold none")
        if sp.listing not in gatepolicy.LISTINGS or (
            sp.mode is not DataPathMode.REST and sp.listing != gatepolicy.PAGED
        ):
            raise StartRefused("the listing mode must be paged or complete, and complete is for a REST data path only")
        if cellhost.is_node_name(sp.node_names):  # O73: the neutral host name is never a node's
            raise StartRefused(cellhost.REFUSAL)
        if (
            sp.node_names
        ):  # O73: asked once, here, before anything exists: a bounded lookup; the gate's list is made of it
            self._own = self.node.own_names()
            if cellhost.is_node_name(self._own.names):  # the agent node's own name is never the neutral one either
                raise StartRefused(cellhost.REFUSAL_OWN)
        if sp.mode is not DataPathMode.NONE and s.tls.ca_file is not None:
            try:
                self._ca_bytes = s.tls.bundle()
            except ConfigError as error:
                raise StartRefused(str(error)) from None
        if self.app.gate_options.get(gaterun.PEER_CHECK_KEY) is True and not gaterun.PEER_CHECK.is_file():
            raise StartRefused("gate_options asks for the gate's peer-uid check, and this core's gate does not have it")
        self._readlog.check_pin()  # O91: this core's collector is the pinned one, before anything exists
        if self.work_image and workdisk.image_size(s.limits.work_disk_bytes) < workdisk.ALIGN:
            raise StartRefused('work_disk = "image" needs [sandbox.limits] work_disk_bytes of at least 2 MiB')
        self._inputs = inputs.validate(sp.inputs, inputs.taken_paths(s), storages=inputs.storage_paths(s))
        layout.check_work_root(s.work_root, os.getuid())
        self._readlog.check_socket_path()  # O91: a collector that cannot bind its socket ends unready, saying nothing
        self._image_identity = layout.pin_image(self.app.image)  # O13, before anything exists
        self._meta["images"]["agent"] = f"sha256:{self.app.image.sha256}"

    def image_unchanged(self) -> None:
        """Before every exec: the image is still the file that was hashed (O13); `SandboxError` otherwise."""
        try:
            same = layout.identity(self.app.image.path) == self._image_identity
        except OSError:
            same = False
        if not same:
            raise SandboxIntegrityError("the agent's image changed on the node since it was pinned")

    # ------------------------------------------------------------------------------------------------ the record
    def run_record(self) -> None:
        """Write the run's record (`runs.py`): its lease, its owner, its helpers and its token files, as they are."""
        runs.write(self.s.work_root, {
            "sid": self.sid,
            "lease": self.spec.lease_key,
            "owner": self.node.identity().record(),
            "helpers": [h.record() for h in self._helpers.values()],
            "token_files": [str(p.relative_to(self.dir)) for p in self._token_files],
        })  # fmt: skip

    def _note_helper(self, helper: helpers.Helper) -> None:
        self.register_creation()
        self._helpers[helper.role] = helper
        self.run_record()

    # ------------------------------------------------------------------------------------------------ build
    def _build(self) -> None:
        self.run_record()  # before anything exists: whatever is made from here, a reaper or a probe can find
        self.register_creation()
        self.dir.mkdir(mode=0o700)
        for name in ("work", "tmp", "shm", "cell", "egress", sockets.EGRESS_SOCK_DIR):
            (self.dir / name).mkdir(mode=0o700)
        if self.work_image:
            self._make_work_disk()
        cell = self.dir / "cell"
        layout.copy_pinned(self.app.egress_shim, cell / "egresslog.so", "the egress shim")
        layout.copy_pinned(self.app.egress_collector, self.dir / "egress" / "egress-collector.py",
                           "the egress collector")  # fmt: skip
        self._readlog.prepare()  # O91: its directories and its two copies, when the platform pins the collector
        for n, pin in enumerate(self.app.preload):
            layout.copy_pinned(pin, cell / f"preload-{n}.so", f"preload library {n}")
        for n, bind in enumerate(self.app.binds):
            layout.copy_pinned(bind.file, cell / f"bind-{n}", f"bound file {n}")
        if self._ca_bytes is not None:
            self._ca_copy = TLS.write_private_copy(self._ca_bytes, self.dir)
        self._input_copies = self._snapshot_inputs()
        self._started = time.time()
        self._meta.update(host=self.node.node_facts(self.app.apptainer),
                          started_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))  # fmt: skip
        self._facts.write(infrafacts.NODE, {"node": hostfacts.of_node(lambda: self.node.node_readings())})  # O87
        self._checkpoint()
        self._start_collector()
        self._checkpoint()
        self._readlog.start()  # O91: before any cell, as the egress collector is
        self._checkpoint()
        share = self._start_mount() if self.spec.mode is DataPathMode.MOUNT else None
        self._checkpoint()
        if self.spec.mode is DataPathMode.REST:
            self._start_gate()
        self._checkpoint()
        self._lay_out_cell(share)
        self._start_cells()
        self._canary()
        self._readlog.canary()  # O91: the log's first record, sent through the real client from inside a cell
        self._verify_read_only()
        self._verify_resolv()
        self._verify_work_disk()
        self._verify_inputs()
        self._new_refusals()  # whatever the start's own steps met is not the agent's first cell's

    def _host_python(self) -> str:
        return self.app.host_python or sys.executable

    def _make_work_disk(self) -> None:
        """The run's ext3 image (`workdisk.make`), recorded unverified until its probe holds (`_verify_work_disk`)."""
        size = workdisk.image_size(self.s.limits.work_disk_bytes)
        self._meta["work_disk"] = {"mode": "image", "size_bytes": size, "enospc_verified": False,
                                   "mkfs": workdisk.mkfs_version(self.node, self.app.work_disk_mkfs)}  # fmt: skip
        workdisk.make(self.node, self.dir, size, self.app.work_disk_mkfs)

    def work_bind(self) -> AV.Bind:
        """The cell's `/work`: the run's directory, or a directory of its image (O71)."""
        return workdisk.bind(self.dir) if self.work_image else AV.Bind(self.dir / "work", "/work", True)

    def _start_collector(self) -> None:
        egress, sock_dir = self.dir / "egress", self.dir / sockets.EGRESS_SOCK_DIR
        argv = [self._host_python(), "-I", "-B", str(egress / "egress-collector.py"), str(sock_dir),
                str(egress / "egress.jsonl"), self.egress_nonce]  # fmt: skip
        try:
            helpers.start(self.node, "collector", argv, egress, COLLECTOR_READY, noted=self._note_helper,
                          env={AV.RUN_TAG: self.sid}, sleep=self._sleep, clock=self._clock)  # fmt: skip
        except SandboxError as error:
            # a socket path over a Unix socket's limit cannot be bound: the collector ends unready, saying nothing of
            # why. The load bounds the work root, so this is the backstop; it is said here and not refused up front
            # because the fake node binds no socket, and a start that works must not fail on a path it never binds.
            problem = sockets.socket_path_problem(sock_dir / sockets.SOCKET_NAME, "egress")
            if problem is None:
                raise
            raise SandboxError(problem) from error

    def _start_mount(self) -> Path:
        """Hook (c): the mount's helper, started before any cell; the node directory bound at the mount path."""
        self.register_creation()
        self._mount = self._mount_factory(self.node, self.s, self.spec, self.dir)
        # before they exist: the record lists them, so a reaper removes them first, and every teardown too (O60); each
        # must be a file of the run's directory, as the record names it relative to it and a reaper removes it there
        paths = [Path(os.path.normpath(path)) for path in self._mount.token_paths()]
        real = Path(os.path.realpath(self.dir))
        outside = [p for p in paths if p == self.dir or not p.is_relative_to(self.dir)]
        # through a link, even one that stays in the run: the reaper never follows one (`runs.remove_inside`)
        linked = [p for p in paths if p not in outside and Path(os.path.realpath(p)) != real / p.relative_to(self.dir)]
        if outside or linked:
            raise SandboxIntegrityError(
                "the mount helper named a token file outside the run's directory or through a link"
            )
        self._token_files = [*self._token_files, *paths]
        self.run_record()
        return self._mount.start()

    def _served(self) -> dict[str, dict[str, Any]]:
        """The names the gate serves, each with the URL's host and port it dials (`gaterun.hosts`):
        `[sandbox.federation]`'s when the platform declares them (O69), else the URLs' own hosts. The cell sees these
        names and no other."""
        declared = self._declared()
        return gaterun.hosts(self.spec.zone, self.spec.provider, declared)

    def _scan_names(self, served: dict[str, dict[str, Any]]) -> tuple[str, ...]:
        """The names the gate counts in the answers it relays (O73): the federation's nodes' and then the agent node's
        own, in both forms, read from the node (`cellhost.scan_names`); none when the run has no names to scan, which is
        a federation whose names are the real ones. The gate's own configuration alone holds them; the run's facts hold
        how many forms were added and why any could not be read (`own_node_scan`), never a name."""
        if not self.spec.node_names:
            return ()
        own = self._own
        scanned = cellhost.scan_names(self.spec.node_names, own.names, declared=served)
        unread = list(own.unread)
        if not unread and cellhost.lacks_domain(own.names, declared=served):  # a reason given already says why
            unread.append(cellhost.UNQUALIFIED)
        self._own_scan = {"version": 1, "forms": len(scanned) - len(self.spec.node_names), "unread": unread}
        return scanned

    def _declared(self) -> tuple[str, str] | None:
        """`[sandbox.federation]`'s zone and provider names in lower case, as the gate matches `Host` and SNI (O69);
        None when the platform declares none."""
        names = self.s.federation
        if names is None:
            return None
        if names.zone is None:
            raise SandboxError("[sandbox.federation] names no zone, which the REST data path's gate serves")
        return names.zone.lower(), names.local_provider.lower()

    def _zone_name(self) -> str:
        """The zone's name as the cell is given it (`ONEDATA_ONEZONE_HOST`): the declared one, else its URL's host."""
        declared = self._declared()
        return declared[0] if declared is not None else self.spec.zone.host

    def _start_gate(self) -> None:
        sp = self.spec
        served = self._served()
        tls_dir, gate_dir = self.dir / "tls", self.dir / "gate"
        tls_dir.mkdir(mode=0o700)
        gate_dir.mkdir(mode=0o700)
        self.node.make_ca(tls_dir, list(served))
        (tls_dir / "ca.key").unlink(missing_ok=True)  # the leaves are made: nothing signs with it again
        log_path = gate_dir / "requests.jsonl"
        log_path.touch(mode=0o600)  # there from the start: a log that is missing is unreadable, never empty
        token = self.dir / gaterun.TOKEN_FILE
        scanned = self._scan_names(served)  # once: a lookup is bounded, and the attempts share it
        for attempt in range(1, GATE_ATTEMPTS + 1):
            self._gate_port = self.node.free_port()
            config = gate_dir / f"gate-{attempt}.json"
            gaterun.write_config(config, gaterun.config(
                run_key=sp.run_key, tls=self.s.tls, served=served, listing=sp.listing, directory=gate_dir,
                tls_dir=tls_dir, token_file=token, port=self._gate_port, upstream_ca=self._ca_copy,
                options=self.app.gate_options, scan_names=scanned,
                upstream_read_timeout_s=self.s.gate_upstream_read_timeout_s,
            ))  # fmt: skip
            self._token_files = [token]  # before it exists: every teardown removes it, whatever fails from here
            self.run_record()
            gaterun.write_token(token, sp.token.reveal())
            try:
                helpers.start(self.node, "gate", gaterun.argv(self._host_python(), config), gate_dir,
                              gaterun.READY, noted=self._note_helper, env={AV.RUN_TAG: self.sid}, sleep=self._sleep,
                              clock=self._clock)  # fmt: skip
            except SandboxError:
                self._remove_token_files()
                said = helpers.output(self._helpers["gate"])
                self._retire_gate()
                if attempt < GATE_ATTEMPTS and "Address already in use" in said:
                    continue
                log.error("the gate did not start: %s", describe_stderr(said))
                raise SandboxError("the gate did not start") from None
            break
        self._remove_token_files()  # the gate read it before it said ready; it keeps it in memory alone
        written = json.loads(config.read_text(encoding="utf-8"))  # what this gate was given, not what was meant
        asked = written.get(gaterun.PEER_CHECK_KEY) is True
        given = written["upstream_read_timeout_s"]  # the fact is what the file holds, never what was meant (O85)
        self.record_infrastructure_fact(gatepolicy.UPSTREAM_READ_TIMEOUT_FACT, given, owner=infrafacts.GATE)
        # in effect only when asked of a gate that has it, which refuses to start when it cannot make it (#317)
        self._meta["gate"] = {"port": self._gate_port, "hosts": len(served),
                              "names": "declared" if self.s.federation is not None else "urls",  # whose, not which
                              "peer_uid_check": asked and gaterun.PEER_CHECK.is_file()}  # fmt: skip

    def _retire_gate(self) -> None:
        """A gate that failed to start: shown gone before another is tried (a stop that cannot show it raises)."""
        gate = self._helpers["gate"]
        helpers.stop(self.node, gate, sleep=self._sleep, clock=self._clock)  # raises, and stays for the teardown
        del self._helpers["gate"]
        os.rename(gate.stdout, gate.stdout.with_suffix(f".failed-{gate.process.pid}"))
        os.rename(gate.stderr, gate.stderr.with_suffix(f".failed-{gate.process.pid}"))
        self.run_record()

    def _remove_token_files(self) -> None:
        """Remove the run's file of the token, verified (`tokenfiles.remove`): a file that stays raises, naming its
        place in the run's directory and its kind, never a content."""
        found = [item for path in self._token_files if (item := tokenfiles.remove(self.node, path, self.dir))]
        if stuck := tokenfiles.stuck(found):
            raise SandboxError(f"{len(stuck)} of the run's copies of the data-path token could not be removed")

    def token_files_left(self) -> bool:
        return any(os.path.lexists(path) for path in self._token_files)

    def _probe_argv(self, command: Sequence[str]) -> list[str]:
        """A one-shot exec of the image for the harness's own reads: `/work` alone bound, no shim, no egress."""
        return AV.exec_argv(self.app.apptainer, self.app.image.path, [self.work_bind()], {}, command)

    def _trust_bundles(self) -> dict[str, Path]:
        """Each declared trust path and the image's certifi bundle (O23), with the run's CA appended."""
        found = self.node.apptainer(self._probe_argv([self.app.python, "-c", CERTIFI_PROBE]), PROBE_S)
        if found.returncode != 0:
            raise SandboxError(
                f"the agent image did not say where its certifi bundle is ({describe_stderr(found.stderr)})"
            )
        try:
            certifi = certifi_bundle(found.stdout)
        except ValueError:
            raise SandboxError("the agent image's answer about its certifi bundle is not one path") from None
        self._meta["certifi"] = "not_in_image" if certifi is None else "run_ca_added"
        ca = (self.dir / "tls" / "ca.pem").read_text(encoding="utf-8")
        out = {}
        for n, path in enumerate(trust_targets(self.s.trust_paths, certifi)):
            base = self.node.apptainer(self._probe_argv(["cat", path]), PROBE_S)
            if base.returncode != 0:
                raise SandboxError(f"trust path {n} could not be read in the agent image")
            target = self.dir / "cell" / f"trust-{n}.pem"
            layout.write_text(target, base.stdout + "\n" + ca)
            out[path] = target
        return out

    def _lay_out_cell(self, share: Path | None) -> None:
        """The cell's files, its binds and its environment (`argv.py`)."""
        cell, sp = self.dir / "cell", self.spec
        rest = sp.mode is DataPathMode.REST
        served = self._served() if rest else {}
        names = list(served)
        preloads = [f"{AV.PRELOAD_DIR}/{n}.so" for n in range(len(self.app.preload))]
        layout.write_text(cell / "hosts", AV.hosts_text(names))
        layout.write_text(cell / "resolv.conf", AV.RESOLV_TEXT)
        layout.write_text(cell / "nsswitch.conf", AV.NSSWITCH_TEXT)
        layout.write_text(cell / "ld.so.preload", AV.preload_text([*preloads, AV.SHIM_TARGET]))
        binds = [
            self.work_bind(), AV.Bind(self.dir / "tmp", "/tmp", True),
            AV.Bind(self.dir / "shm", "/dev/shm", True), AV.Bind(cell / "hosts", "/etc/hosts"),
            AV.Bind(cell / "resolv.conf", AV.RESOLV_CONF), AV.Bind(cell / "nsswitch.conf", AV.NSSWITCH_CONF),
            AV.Bind(self.dir / sockets.EGRESS_SOCK_DIR, AV.EGRESS_DIR), AV.Bind(cell / "egresslog.so", AV.SHIM_TARGET),
            AV.Bind(cell / "ld.so.preload", "/etc/ld.so.preload"),
            *(AV.Bind(cell / f"preload-{n}.so", target) for n, target in enumerate(preloads)),
            *(AV.Bind(cell / f"bind-{n}", b.target) for n, b in enumerate(self.app.binds)),
        ]  # fmt: skip
        binds += self._readlog.binds()  # O91: read-only, at the channel's fixed targets, in every cell
        env = {AV.RUN_TAG: self.sid}
        if rest:
            layout.write_text(cell / "ca.pem", (self.dir / "tls" / "ca.pem").read_text(encoding="utf-8"))
            layout.write_text(cell / "gate.json", AV.gate_info(self._gate_port, names))
            binds += [AV.Bind(cell / "ca.pem", CA_PATH), AV.Bind(cell / "gate.json", AV.GATE_INFO)]
            binds += [AV.Bind(bundle, path) for path, bundle in self._trust_bundles().items()]
            env |= dict.fromkeys(ENV_CA_BUNDLES, CA_PATH) | {ENV_ZONE_HOST: self._zone_name(), ENV_VERIFY_SSL: "true"}
            env |= {ENV_TOKEN: self.s.placeholder_token, AV.GATE_PORT_ENV: str(self._gate_port)}
        if share is not None:
            binds.append(AV.Bind(share, self.s.mount.path))
        binds += [AV.Bind(copy, target) for copy, target in self._input_copies]
        if not all(AV.bindable(b.source) for b in binds):
            raise SandboxError("a path the cell binds holds ':', ',' or white space")
        self._binds, self._env = binds, env

    def cell_argv(self, command: Sequence[str]) -> list[str]:
        """A cell's command line: `apptainer exec` under the file limit and the pin (`limits.prefix`, O70)."""
        return [*self._limits.command_prefix(),
                *AV.exec_argv(self.app.apptainer, self.app.image.path, self._binds, self._env, command)]  # fmt: skip

    def _start_cells(self) -> None:
        limits, own = self.s.limits, self.node.own_pidns()
        if own is None:  # the driver's and the helpers' namespace could not be told from a cell's
            raise SandboxError("the driver's own PID namespace could not be read")
        gate = self._helpers.get("gate")
        self._limits.begin(self.node.own_affinity(), None if gate is None else gate.process)
        self._watch = Watch(
            self.node, run_tag=self.run_tag, own_pidns=own, memory_bytes=limits.memory_bytes, limits=self._limits,
            spaces=spaces_of(self.dir, {"work": limits.work_disk_bytes, "tmp": limits.tmp_bytes,
                                        "shm": limits.shm_bytes}),
            memory_poll_s=self.app.memory_poll_s, disk_poll_s=self.app.disk_poll_s,
            hidden_margin_bytes=self.app.hidden_memory_margin_bytes,
        )  # fmt: skip
        self._watch.start()
        escalation = self._escalation()
        self._cells = AppCellRunner(
            self.node, self._watch, self.cell_argv, python=self.app.python, settings=self.s, meta=self._meta,
            registry=self.registry, started_epoch=self._started, escalation=escalation, stop=self._stop_at_deadline,
            meta_lock=self._meta_lock, output_cap_bytes=self._output_cap, before_exec=self.image_unchanged,
            sleep=self._sleep, clock=self._clock,
        )  # fmt: skip
        self._cells.diagnosis = self._diagnosis()

    def _diagnosis(self) -> Diagnosis | None:
        """What the deadline reads a survivor with: the cell's fixed targets (the data mount at its path on the run's
        FUSE device, `/work`, `/tmp`, `/dev/shm`, the inputs) and the connection's fusectl state, each asked when the
        deadline fires, so after a restore they are the new generation's. None for a run with no mount helper that
        has a connection: every verdict is then infrastructure (`stuckread.diagnose_node`)."""
        connection = getattr(self._mount, "connection", None) if self.spec.mode is DataPathMode.MOUNT else None
        if not callable(connection) or self.s.mount is None:
            return None
        inputs = tuple(target for _, target in self._input_copies)

        def roles() -> STUCK.Roles:
            return STUCK.Roles(self.s.mount.path, device=(connection() or {}).get("device"), inputs=inputs)

        def record() -> dict[str, str] | None:
            fusectl = (connection() or {}).get("fusectl")
            return None if fusectl is None else {"fusectl": fusectl}

        return Diagnosis(roles=roles, connection=record)

    def _escalation(self) -> DL.Escalation:
        """What the deadline does past the kill: the mount's abort, and, for a mount helper that can both abort and
        restore, the restorable escalation, whose attribution is built from the run's spec: the providers its study
        holds down when the verdict is asked for, and the holder of each space (`attribution.attributer`). A run
        without such a helper keeps `_no_mount`, and a survivor of its kill orders the sandbox's stop, as it always
        did."""
        mount = self._mount if self.spec.mode is DataPathMode.MOUNT else None
        restorable = callable(getattr(mount, "abort", None)) and callable(getattr(mount, "restore", None))
        return DL.Escalation(
            self.s.kill_grace_s, self._abort_mount, sleep=self._sleep, clock=self._clock, restorable=restorable,
            attribute=(self._attribute or AT.attributer(self.spec.held_down, self.spec.space_holders))
            if restorable else None,
        )  # fmt: skip

    def _abort_mount(self, timeout_s: float) -> dict[str, Any]:
        """The deadline's abort: the mount helper's, which frees what waits on the run's FUSE connection within
        `timeout_s` (`HostMount.abort`), or `_no_mount` for a run with no mount of the harness's own. It takes no lock:
        it runs in the timer's thread while the deadline is decided, which a stop waits for first."""
        abort = getattr(self._mount, "abort", None)
        return _no_mount(timeout_s) if abort is None else abort(timeout_s)

    def _canary(self) -> None:
        """The egress canary (`expcore.egress`): a connect from inside a cell to a listener of the harness's, the
        first record of the collector's log, so a shim that never loaded leaves a log that reads as unknown. The cell
        holds on long enough for the watch to find its namespace: a cell whose processes the harness cannot see could
        not be bounded, and the start fails. It also reads, inside the cell, the open-file limit and the cores the cell
        was given (`limits.CANARY`, O70): a hard limit that is not the declared one fails the start, and the cores are
        the run's effective set."""
        with loopback.listener() as port:
            self._canary_port = port
            hold = max(1.0, 5 * self.app.memory_poll_s)
            try:
                done = self._cells.run(LM.CANARY.format(port=self._canary_port, hold=hold), PROBE_S, record=False)
            except ExecIncomplete as incomplete:
                tool = LM.wrapper_failed(incomplete.result.exit_code, incomplete.result.stderr)
                if tool is None:
                    raise
                log.error("%s did not start the egress canary: %s", tool, describe_stderr(incomplete.result.stderr))
                raise SandboxError(
                    f"{tool} could not set the cell's limits: a node without it, or a limit it may not raise"
                ) from None
        lines = done.stdout.strip().splitlines()
        said = lines[0] if lines else ""
        probe = LM.parse_probe(done.stdout)
        self._watch.note_probe(probe)
        seen = self._cells.last_watch.get("seen") is True
        self._meta["egress"] = {"nonce": self.egress_nonce, "declaration": self.egress_declaration().to_json(),
                                "canary": said == "canary open", "supervised": seen}  # fmt: skip
        if done.exit_code != 0 or said != "canary open":
            log.error("the egress canary said %r (%s)", said, describe_stderr(done.stderr))
            raise SandboxError("the egress canary could not connect from inside a cell")
        if probe is not None and probe.nofile_hard != self.s.limits.nofile:
            log.error(
                "a cell's hard open-file limit is %d, not the declared %d", probe.nofile_hard, self.s.limits.nofile
            )
            raise SandboxError("a cell's open-file limit is not the declared one: the starter changed it")
        if not seen:
            raise SandboxError(
                "the harness cannot see a cell's processes: its time and memory bounds could not be kept"
            )

    def _verify_read_only(self) -> None:
        r = self._cells.run(READ_ONLY_PROBE.format(path="/ro-probe"), PROBE_S, record=False)
        if r.exit_code != 0 or r.stdout.strip() != f"blocked {errno.EROFS}":
            log.error("read-only probe of the root said %r (%s)", r.stdout.strip(), describe_stderr(r.stderr))
            raise SandboxIntegrityError("the root is not read-only for the agent")
        self._meta["read_only_verified"] = {"root": True}

    def _verify_resolv(self) -> None:
        """O56: a cell reads its /etc/resolv.conf back, and the start fails unless it is the neutral file the cell binds
        (`cellresolv`), as on Docker; the record keeps the hash the cell read, never the text. A bind that did not take
        would show the node's own file, with its search domain and name server."""
        r = self._cells.run(cellresolv.PROBE, PROBE_S, record=False)
        digest, problem = cellresolv.judge(r.exit_code, r.stdout)
        if problem is not None:
            log.error("resolv.conf probe: %s (%s)", problem, describe_stderr(r.stderr))
            raise SandboxError(problem)
        cellresolv.note(self._facts, digest)  # O89: the run's one writer, under the metadata's lock

    def _verify_work_disk(self) -> None:
        """O71: the work disk proved before the agent's first cell, or the start fails. The first start of this driver
        on this boot of the node with this configuration runs the full fill (`_full_fill`) and keeps its proof on the
        node (`workproof.py`); a later one checks the invariants against that proof (`_invariants`), and a proof that is
        missing, unreadable or whose invariants differ makes the full fill run again. Either way the file a cell leaves
        must come out through the collection's path, the image the agent uses is made afresh, and only then does the
        record say `/work` is closed, naming the proof it relied on (`work_disk.proof`)."""
        if not self.work_image:
            return
        size = workdisk.image_size(self.s.limits.work_disk_bytes)
        config = self._proof_config(size)
        key = workproof.key_of(config)
        kept, why = (
            workproof.load(self.s.work_root, key, config) if key is not None else (None, "unknown_configuration")
        )
        if kept is not None:
            found = self._invariants(size, kept)
            if found is not None:
                total, fstype = found
                proof = {"kind": "invariants", **workproof.reference(kept)}
                with self._meta_lock:
                    self._meta["work_disk"].update(filesystem_bytes=total, fstype=fstype, remade=True, proof=proof)
                    self._set_facts_record("image")
                return
            why = "invariants_differ"
        held, total, fstype, block = self._full_fill(size)
        document = workproof.make(key or "", config, held=held, size=size, total=total, fstype=fstype or "",
                                  superblock=block)  # fmt: skip
        kept_now = key is not None and fstype is not None and workproof.keep(self.s.work_root, document)
        with self._meta_lock:
            self._meta["work_disk"].update(
                enospc_verified=True, held_bytes=held, filesystem_bytes=total, fstype=fstype, remade=True,
                proof={"kind": "full_fill", "full_fill_because": why, "kept": kept_now,
                       **workproof.reference(document)},
            )  # fmt: skip
            self._set_facts_record("image")

    def _proof_config(self, size: int) -> dict[str, Any]:
        """What a kept proof is for (`workproof.key_of`): this boot of the node, this driver, the image, the size, the
        mkfs and Apptainer commands and their versions. A part that cannot be read is None, which keys nothing."""
        try:
            owner = self.node.identity()
            driver = f"{owner.pid}:{owner.start}"
        except OSError:
            driver = None
        return {
            "boot": self.node.boot_id(), "driver": driver, "image_sha256": self.app.image.sha256, "size_bytes": size,
            "mkfs": " ".join(self.app.work_disk_mkfs), "mkfs_version": self._meta["work_disk"].get("mkfs"),
            "apptainer": " ".join(self.app.apptainer),
            "apptainer_version": (self._meta.get("host") or {}).get("apptainer"),
        }  # fmt: skip

    def _full_fill(self, size: int) -> tuple[int, int, str | None, dict[str, Any]]:
        """A cell writes past `/work`'s size and must be refused with ENOSPC at most at it (`workdisk.judge`), and the
        file it leaves must come out through the collection's path; the image, which it filled, is made again, and
        must be an ext file system of at most its size (`workdisk.superblock`) that a cell sees as one of its own
        (`workdisk.judge_check`). What `/work` held, the file system's size, its mount type and its superblock; the
        start fails otherwise."""
        r = self._cells.run(workdisk.probe_source(size), workdisk.probe_timeout_s(size), record=False)
        held = workdisk.judge(r.stdout, r.exit_code, size)
        if held is None:
            log.error("the work disk's probe said %r (%s)", r.stdout.strip()[:80], describe_stderr(r.stderr))
            raise SandboxError("a write past /work's size is not refused with ENOSPC for the agent")
        self.collection.prove_image_copy()  # the collection's path, on the file the probe left
        workdisk.make(self.node, self.dir, size, self.app.work_disk_mkfs)  # the probed image's pages given back
        block = self._superblock(size)
        total, fstype = self._check(size)
        return held, total, fstype, block

    def _invariants(self, size: int, kept: dict[str, Any]) -> tuple[int, str | None] | None:
        """A start that relies on a kept proof: a cell leaves the copy probe's file and it must come out through the
        collection's path (else the start fails, as after a fill); the image is made again; its superblock and the
        file system a cell sees must be the proof's (size and mount type). The file system's size and type, or None
        when an invariant differs (then the full fill runs)."""
        r = self._cells.run(workdisk.mark_source(), PROBE_S, record=False)
        if r.exit_code != 0 or r.stdout.strip() != "marked":
            log.error("the work disk's mark said %r (%s)", r.stdout.strip()[:80], describe_stderr(r.stderr))
            raise SandboxError("a cell could not write the copy probe's file into /work")
        self.collection.prove_image_copy()
        workdisk.make(self.node, self.dir, size, self.app.work_disk_mkfs)
        if workdisk.superblock(workdisk.image_path(self.dir)) != kept["superblock"]:
            return None
        r = self._cells.run(workdisk.CHECK, PROBE_S, record=False)
        found = workdisk.judge_check(r.stdout, r.exit_code, size)
        if found is None or found != (kept["filesystem_bytes"], kept["fstype"]):
            return None
        return found

    def _superblock(self, size: int) -> dict[str, Any]:
        block = workdisk.superblock(workdisk.image_path(self.dir))
        if block is None or not size // 2 < block["bytes"] <= size:
            raise SandboxError("the work disk's image has no ext superblock of at most its size")
        return block

    def _check(self, size: int) -> tuple[int, str | None]:
        r = self._cells.run(workdisk.CHECK, PROBE_S, record=False)
        found = workdisk.judge_check(r.stdout, r.exit_code, size)
        if found is None:
            log.error("the work disk's check said %r (%s)", r.stdout.strip()[:80], describe_stderr(r.stderr))
            raise SandboxError("the run's /work is not a file system of its own of at most its size")
        return found

    def _snapshot_inputs(self) -> list[tuple[Path, str]]:
        """Copy each read-only input into the run's directory, hash it, and take every write bit away (O20)."""
        if not self._inputs:
            return []
        base = self.dir / "inputs"
        base.mkdir(mode=0o700)
        copies, recorded = [], []
        for n, item in enumerate(self._inputs):
            copy = base / str(n)
            try:
                found = inputs.snapshot(item.source, copy)
            except (OSError, inputs.InputUnsafe) as error:
                log.error("read-only input %d could not be copied: %s", n, describe_error(error))
                raise SandboxError(f"read-only input {n} could not be copied into the run's directory") from None
            if item.sha256 is not None and found["sha256"] != item.sha256:
                raise SandboxIntegrityError(f"read-only input {n} is no longer the content it was declared with")
            for root, dirs, files in os.walk(copy):
                for name in (*dirs, *files):
                    path = os.path.join(root, name)
                    if not os.path.islink(path):
                        os.chmod(path, stat.S_IMODE(os.lstat(path).st_mode) & ~0o222)
            copy.chmod(stat.S_IMODE(copy.stat().st_mode) & ~0o222)
            recorded.append({"path": item.target, **found})
            copies.append((copy, item.target))
        self._meta["read_only_inputs"] = recorded
        return copies

    @property
    def read_only_inputs(self) -> list[dict[str, Any]]:
        return [dict(item) for item in self._meta.get("read_only_inputs", [])]

    def _verify_inputs(self) -> None:
        recorded = self._meta.get("read_only_inputs", [])
        for n, ((copy, target), item, found) in enumerate(zip(self._input_copies, self._inputs, recorded, strict=True)):
            name, runnable = inputs.probe_targets(copy)
            r = self._cells.run(inputs.probe_source(target, name, runnable), PROBE_S, record=False)
            why = inputs.judge(r.stdout, runnable is not None)
            if why is not None:
                raise SandboxIntegrityError(f"read-only input {n} is not read-only for the agent: {why}")
            for what, root in (("copy", copy), ("source", item.source)):
                try:
                    same = inputs.digest(root)["sha256"] == found["sha256"]
                except (OSError, inputs.InputUnsafe):
                    same = False
                if not same:
                    raise SandboxIntegrityError(f"read-only input {n} changed between its hash and its mount ({what})")
        if self._inputs:
            self._meta["read_only_verified"]["inputs"] = True

    # ------------------------------------------------------------------------------------------------ the API
    def exec(self, code: str, timeout_s: float, *, record: bool = True) -> ExecResult:
        """Run Python source in a cell (`cells.AppCellRunner.run`), with the gate's refusals that came while it ran.
        `record=False` is a step of the harness's own, refused once the run's start is marked or a cell began (O24).
        An exec not known to have completed that no timeout or kill explains raises `ExecIncomplete` (O55)."""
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
            except ExecIncomplete as incomplete:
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
        with self._phase:
            if record:
                self._agent_began = True
                return
            if "run_start" in self._meta or self._agent_began:
                raise SandboxError(
                    "a harness step runs only before the agent's run: its start is marked or a cell began"
                )
            self._steps_running += 1

    def _record_step(self, res: ExecResult, *, incomplete: str | None = None) -> None:
        steps = self._meta.setdefault("harness_steps", [])
        steps.append({
            "step": len(steps) + 1, "status": res.status, "exit_code": res.exit_code, "duration_s": res.duration_s,
            "timed_out": res.timed_out, "bound": res.bound, "gate_refusals": list(res.gate_refusals),
            **({"output_cut": res.output_cut} if res.output_cut else {}), "exec_check": res.exec_check,
            **({"kill": res.kill} if res.kill else {}), **({"incomplete": incomplete} if incomplete else {}),
        })  # fmt: skip

    def settle_deadline(self) -> dict[str, Any] | None:
        return self._cells.settle() if self._cells is not None else None

    def restore_mount(self) -> dict[str, Any]:
        """Bring the run's mount back after a cell's deadline aborted it and the survivors were the agent's
        (`api.MountRestoring`, `cells.CellRunner.restore`): `{"ok": None}` when nothing is pending, else the restore's
        own answer, which ends the run when it failed. The code tool calls it, inside the agent's paused clock. It never
        raises. The restore itself is `_restore_host_mount`."""
        if self._cells is None:
            return {"ok": None, "why": "the sandbox is not running"}
        return self._cells.restore(self._restore_host_mount)

    def _restore_host_mount(self) -> dict[str, Any]:
        """Bring the mount back as a new generation (`HostMount.restore`), under the restore lock: `{"ok": True,
        "generation": n, ...}`, or `{"ok": False, "why": ...}` with a fixed phrase, which ends the run
        (`cells.restore`).
        Nothing is created once the sandbox is stopped, and a stop that begins meanwhile waits for this to end
        (`stop`), which it does at its next step."""
        restore = getattr(self._mount, "restore", None)
        if restore is None:
            return {"ok": False, "why": "this backend cannot restore its mount"}
        with self._restore_lock:
            if self._stopped:
                return {"ok": False, "why": "the sandbox is stopped"}
            self.register_creation()  # a teardown that overlaps a restore is never declared complete
            try:
                return dict(restore(timeout_s=RESTORE_BUDGET_S))
            except SandboxError as error:
                return {"ok": False, "why": str(error)}

    def _refuse_if_ended(self) -> None:
        if self._cells is None:
            return
        with self._meta_lock:
            record = self._cells.ended
        if record is not None:
            raise kinds.run_ended_error(record)

    def _stop_at_deadline(self) -> dict[str, Any]:
        try:
            self.stop()
        except SandboxError as error:
            log.error("the sandbox could not be stopped at a cell's deadline: %s", describe_error(error))
            return {"ok": False, "error": "the sandbox's teardown was incomplete"}
        return {"ok": True}

    def mark_run_start(self) -> dict[str, Any]:
        """Mark where the agent's run begins (O24): a REST gate is signalled (SIGUSR1) and the mark read back from its
        log; without a gate nothing is signalled. Refused once a cell began, while a harness step runs, after the
        collection stopped the gate, and a second time."""
        with self._phase:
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
            if self.spec.mode is not DataPathMode.REST:
                self._meta["run_start"] = {"gate": False}
                return dict(self._meta["run_start"])
            note = self._meta["run_start"] = {"gate": True, "signalled": False, "confirmed": False}
            gate = self._helpers["gate"].process
            note["signalled"] = self.node.signal(gate.pid, gate.start, signal.SIGUSR1) is True
            for _ in range(RUN_START_POLLS if note["signalled"] else 0):
                lines = self.gate_log_lines()
                if lines is not None and gatelog.run_start_marks(lines):
                    note["confirmed"] = True
                    break
                self._sleep(0.1)
            return dict(note)

    def served_bytes(self) -> dict[str, Any]:
        """The bytes the agent read through its data path (O22): as the Docker sandbox counts them."""
        path = {"data_path": self.spec.mode.value, "listing": self._meta.get("listing"),
                "run_start_marked": "run_start" in self._meta}  # fmt: skip
        caps = self.s.served_caps
        if self.spec.mode is DataPathMode.MOUNT:
            return path | gatelog.served_unknown("mount_not_through_gate", caps=caps)
        if self.spec.mode is DataPathMode.NONE:
            return path | gatelog.served_nothing(caps)
        return path | self._meta.get("served_bytes", gatelog.served_unknown("gate_not_collected", caps=caps))

    def gate_refusals(self) -> list[str]:
        lines = self.gate_log_lines()
        return [gatelog.UNREADABLE] if lines is None else gatelog.refusals(lines)

    def _new_refusals(self) -> tuple[str, ...]:
        lines = self.gate_log_lines()
        if lines is None:
            return (gatelog.UNREADABLE,)
        seen = gatelog.refusals(lines)
        new, self._refusals_seen = tuple(seen[self._refusals_seen :]), len(seen)
        return new

    def gate_log_lines(self) -> list[str] | None:
        """The gate log's lines; empty without a gate, None when it cannot be read (never following a link, O19)."""
        if self.spec.mode is not DataPathMode.REST:
            return []
        try:
            descriptor = os.open(self.dir / "gate" / "requests.jsonl", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(descriptor, "rb") as handle:
                if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                    raise OSError(errno.EINVAL, "the gate log is not a regular file")
                return handle.read().decode("utf-8").splitlines()
        except (OSError, ValueError) as error:
            log.error("the gate log could not be read: %s", describe_error(error))
            return None

    def egress_declaration(self) -> Declaration:
        """The run's egress declaration (`expcore.egress`): the gate's endpoint, the canary's, the gate's names, and
        whether the data path is the agent's own HTTP to the gate."""
        rest = self.spec.mode is DataPathMode.REST
        gate = [(AV.LOOPBACK, self._gate_port)] if rest and self._gate_port else []
        names = list(self._served()) if rest else []  # the names the agent's code was given, never the URLs' (O69)
        return declaration(gate, (AV.LOOPBACK, self._canary_port or 1), hosts=names, network_calls=rest)

    def egress_log(self) -> bytes | None:
        """The collector's log as the collection read it once the collector had stopped; None before, or when it
        could not be read (`expcore.egress.EgressSource`)."""
        return self.collection.egress_bytes

    @property
    def readlog_nonce(self) -> str:
        """The value the run's read-log collector was given, which its start line carries (`ReadLog`'s `nonce`)."""
        return self._readlog.nonce

    @property
    def readlog_expected_peer_uid(self) -> int:
        """The uid the collector was told to accept: the driver's own, which every cell runs as (`ReadLog`'s
        `expected_peer_uid`)."""
        return self._readlog.uid

    def read_log(self) -> bytes | None:
        """The read-log collector's log as the collection read it once the collector had stopped; None before, when the
        platform has no channel, or when it could not be read (`expcore_onedata.readlog.instrument.ReadLogSource`)."""
        return self.collection.readlog_bytes

    def process_visibility(self) -> dict[str, Any] | None:
        """What the watch saw of the processes `/proc` hides (`expcore.visibility.ProcessVisibility`'s source): read
        once the run's cells have ended; None before the watch exists."""
        return None if self._watch is None else self._watch.visibility()

    def mount_watch_log(self) -> Sequence[bytes | None] | bytes | None:
        """The mount guard's log (`expcore.mountguard.MountWatchSource`), its window closed first (O60); None without a
        mount helper that keeps one; the logs in order, one for each generation, for a mount that was restored (O97).
        Read after the run's cells have ended: the collection does, and so may the instrument."""
        read = getattr(self._mount, "mount_watch_log", None)
        return None if read is None else read()

    def mount_watch_logs(self) -> list[bytes | None]:
        """Every generation's mount-guard log in order (`HostMount.mount_watch_logs`): one for a mount that was never
        restored, one more for each restore; empty without a mount helper that keeps them. The window closes first."""
        read = getattr(self._mount, "mount_watch_logs", None)
        return [] if read is None else read()

    @property
    def mount_guard_nonce(self) -> str | None:
        """The nonce of the mount guard's watcher (`expcore.mountguard.MountGuard`), once the helper exists."""
        return getattr(self._mount, "nonce", None)

    @property
    def data_path_kind(self) -> str:
        """The run's data path, `mount`, `rest` or `none`, from the spec it was started with: what
        `expcore.mountguard.mount_guard_for` decides on. It is the spec's and never read from the helper, so a mount run
        whose helper keeps no watcher is still a mount run (O60)."""
        return self.spec.mode.value

    def mount_io_mode(self) -> dict[str, Any]:
        if self.spec.mode is not DataPathMode.MOUNT or self._mount is None:
            return {"mount": False}
        return {"mount": True, **self._mount.metadata().get("io_mode", {})}

    # ------------------------------------------------------------------------------------------------ the readings
    def infra_check(self) -> dict[str, Any]:
        """The state of the run's other infrastructure by role, in Docker's shape (`apptainer.infra`, O17): the
        collector, the gate, a mount's oneclient with its mount and the guard's watcher."""
        return self.infra.check()

    def infra_container_check(self) -> dict[str, Any]:
        """Deprecated, as on Docker: `infra_check()`, which gives the same answer."""
        warnings.warn(
            "infra_container_check() is deprecated: call infra_check(), which both backends have",
            DeprecationWarning,
            stacklevel=2,
        )
        return self.infra_check()

    def mount_log(self) -> dict[str, Any] | None:
        """oneclient's INFO log from the host mount's log directory, `{"text": ...}` with the token replaced by
        `<token>`, or `{"unavailable": reason}`; None without a mount (`api.InfraReadings`). It may be read during
        the run: the guard does not watch the log directory, and no cell reaches it (O60)."""
        if self.spec.mode is not DataPathMode.MOUNT:
            return None
        read = getattr(self._mount, "oneclient_log", None)
        found = read() if read is not None else None
        if found is None:
            return {"unavailable": LOG_UNREAD}
        text = found.decode("utf-8", "replace")
        token = self.spec.token.reveal() if self.spec.token is not None else ""
        return {"text": text.replace(token, "<token>") if token else text}

    def mount_errors(self) -> dict[str, Any] | None:
        """oneclient's warnings and errors by origin (`oneclient_log.summarize` of `mount_log()`'s text), its
        `{"unavailable": reason}`, or None without a mount: Docker's `mount_errors()` (O18)."""
        found = self.mount_log()
        if found is None or "text" not in found:
            return found
        return summarize_oneclient_log(found["text"])

    def sidecar_errors(self) -> dict[str, Any] | None:
        """Deprecated, as on Docker: `mount_errors()`, which gives the same answer."""
        warnings.warn(
            "sidecar_errors() is deprecated: call mount_errors(), which both backends have",
            DeprecationWarning,
            stacklevel=2,
        )
        return self.mount_errors()

    @contextlib.contextmanager
    def tool_server_process(self) -> Iterator[ServerProcess]:
        """Where the run's tool server runs on the node (O56): a process of the driver's, as Docker's is one on the
        host, outside every cell and in the node's PID namespace, which no cell can address. Its `HOME` and working
        directory are `toolserver/` of the run's directory (0700, refused if it is there already, and removed once the
        server has stopped, or by a teardown that keeps the run as evidence, before it keeps it: what the server wrote
        there is no evidence, and may hold its token), its `TMPDIR` a directory in it, and it carries the run's tag,
        so the reaper of a dead driver kills it and the lease's probe holds the key while it lives, as for the gate.
        The launcher names its whole environment (`toolserver.ToolServerLauncher.launch`); the metadata records how
        it ran, by name, never a value."""
        if self._stopped:
            raise SandboxError("the sandbox has stopped: its run has no tool server")
        home = self.dir / layout.TOOL_SERVER_DIR
        try:
            home.mkdir(mode=0o700)
        except FileExistsError:
            raise SandboxError(
                "the directory of the run's tool server is there already: its last one is not gone"
            ) from None
        home.chmod(0o700)  # whatever the driver's umask
        (home / "tmp").mkdir(mode=0o700)  # its TMPDIR: never the node's shared /tmp
        self.record(tool_server_process={"on": "node", "home": "run_directory", "tmpdir": "home", "run_tag": True,
                                         "inherited": ["PATH"]})  # fmt: skip
        try:
            self._note_tool_server_host()
            yield ServerProcess(home=home, env={AV.RUN_TAG: self.sid, "TMPDIR": str(home / "tmp")})
        finally:
            try:
                runs.remove_tree(home)
                if self._stopped:  # a stop that completed left no run directory: one there now is the server's
                    runs.remove_tree(self.dir)  # making its home again after the teardown, which no reaper would take
            except OSError as error:  # the teardown removes the run's directory, this one with it
                log.error("the tool server's directory could not be removed: %s", describe_error(error))

    def _note_tool_server_host(self) -> None:
        """O87: the tool server's host's OS release, glibc and kernel, beside the node's, when they differ from it: on
        the node's own host (the driver's child) they are the node's and nothing is added. Recorded, never refused."""
        theirs = hostfacts.of_node(lambda: self.node.tool_server_readings())  # the lookup is guarded too
        if theirs != self._facts.get("node"):
            self._facts.write(infrafacts.NODE, {"tool_server_host": theirs})

    def record(self, **fields: Any) -> None:
        infrafacts.refuse_replacement(fields)  # a fact of the run's infrastructure goes in one at a time (O89)
        with self._meta_lock:
            self._meta.update(fields)

    def note_evidence(self, dest: Path) -> None:
        """Remember a directory `collect` wrote the run's evidence into (as Docker's, for the federation's window)."""
        with self._meta_lock:
            if dest not in self._evidence:
                self._evidence.append(dest)

    def evidence_dirs(self) -> tuple[Path, ...]:
        with self._meta_lock:
            return tuple(self._evidence)

    def record_infrastructure_fact(self, key: str, value: Any, *, owner: str) -> None:
        """Add one fact beside the departures in `infrastructure_facts` (as Docker's: the federation's window, O86),
        for `owner` (`infrafacts`, O89)."""
        self._facts.write(owner, {key: value})

    def note_end(self, kind: str) -> None:
        with self._meta_lock:
            self._ends.setdefault(kind, time.monotonic())

    def session_kinds(self) -> tuple[str, ...]:
        return {DataPathMode.MOUNT: (MOUNT,), DataPathMode.REST: (GATE,)}.get(self.spec.mode, ())

    def session_ends(self) -> dict[str, float]:
        with self._meta_lock:
            return dict(self._ends)

    @property
    def stopped(self) -> bool:
        return self._stopped

    def collect(self, dest_dir: str | Path, outputs: Sequence[str] = ()) -> dict[str, Any]:
        """Stop what of the agent's still runs, then copy out the run's evidence and the named files of /work
        (`collect.Collection`)."""
        with self._fetch_lock:  # after a fetch under way; the cells' generation noted before the quiesce
            self._collected, self._collections, generation = False, self._collections + 1, self._exec_generation
        collected = False  # set once the copy succeeded; the end of the collection (`_fetchable_after`) is one step
        try:
            self.settle_deadline()
            self._refuse_if_ended()
            try:
                result = self.collection.run(Path(dest_dir), outputs)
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
        copy is the collection's (`copyout`, never following a link), from the run's `tmp/` (every cell's /tmp) or its
        `work/`, or with `work_disk = "image"` out of the image by the collection's own execs (`_fetch_copy`). The
        collection showed every process of the run's cells gone, no `exec` or `collect` begins while the fetch runs and
        none may be under way, and the run's directory stays until the teardown. The harness's own failure raises
        `InfraError` of kind `output_collection` and keeps the run, as a failed collection does."""
        with self._stop_lock, self._fetch_lock:
            try:
                ready = FETCH.not_ready(self._collected and not self._execs, self._stopped)
                return FETCH.fetch_one(
                    path, base, refused=ready, copy=self._fetch_copy,
                    token=self.spec.token.reveal() if self.spec.token is not None else "",
                )  # fmt: skip
            except Exception:
                self.keep_evidence = True  # a source is never deleted after a failed copy
                raise

    def _fetch_copy(
        self, place: str, rel: str, dst: Path, accepted: Callable[[], None], made: Callable[[int, int], None]
    ) -> bool:
        """`fetch`'s copy of one file: /tmp and /work are both the agent's own trees, written as the driver's uid, so
        each is copied as the collection copies /work (`restore_locked`: the owner's read bit given back to what the
        agent locked, as Docker's helper, which runs as root, reads it; Docker asks for it under both too). /tmp is
        the run's `tmp/` on the host; /work out of the image through the collection's own execs of it
        (`collect.Collection.image_host`), into its staging directory, then placed at `dst` as a file created anew
        (`fetch.place`), never moved over what another put there."""
        if place == FETCH.TMP:
            cap = self.s.limits.tmp_bytes
            return FETCH.copy_one(
                self.node, self.dir / "tmp", rel, dst, accepted=accepted, made=made, max_bytes=cap, restore_locked=True
            )
        cap = self.s.limits.work_disk_bytes
        if self.work_image:
            with self.collection.image_host() as (host, staging):  # the collection's own execs of the image
                copy = staging / "work" / rel
                root = Path(workdisk.CELL_WORK)
                if not FETCH.copy_one(
                    host, root, rel, copy, accepted=accepted, made=None, max_bytes=cap, restore_locked=True
                ):
                    return False
                FETCH.place(copy, dst, made)
                return True
        return FETCH.copy_one(
            self.node, self.dir / "work", rel, dst, accepted=accepted, made=made, max_bytes=cap, restore_locked=True
        )

    def metadata(self) -> dict[str, Any]:
        """The facts of the run for its record. Never a secret: the token is in none of them."""
        with self._meta_lock:
            meta = json.loads(json.dumps(self._meta, default=str))
            ended = None if self._cells is None else self._cells.ended
        if self._cells is not None:
            meta["cells"] = len(self._cells.cells)
        read = {}  # what exists only when the metadata is read, added to this copy (`infrafacts.annotate`, O89)
        if ended is not None and ended.get("scope") == "run":  # the watch ended the run: a fact of the run (O72)
            read["run_ended"] = {key: ended.get(key) for key in RUN_ENDED_FACT}
        if self._watch is not None:
            meta["watch"] = self._watch.summary()
            read["memory"] = meta["watch"]["memory"]  # never `within` unless the check held
        read["limits"] = self._limits_record()  # every key; a reading shown or unknown (O70)
        if self.spec.mode is DataPathMode.REST:
            lines = self.gate_log_lines()
            meta["gate_log"] = gatelog.unknown("the gate log could not be read") if lines is None else (
                gatelog.summarize(lines)
            )  # fmt: skip
        if self._mount is not None:
            meta["mount"] = self._mount.metadata()
        if not self._stopped and self._cells is not None:  # as Docker's: the run's other infrastructure, now
            check = self.infra_check()
            meta["container_deaths"], meta["infra_death"] = check["deaths"], check["death"]
        meta["served_bytes"] = self.served_bytes()
        cellhost.note(self._facts, meta)  # O73: added at the read, so a record of the facts made again cannot drop it
        if self._own_scan is not None:  # a copy, by reason alone (the module's `_scan_names`)
            scan = {**self._own_scan, "unread": list(self._own_scan["unread"])}
            self._facts.annotate(meta, infrafacts.METADATA, {"own_node_scan": scan})  # declared for the read's facts
        counted, timed = meta.pop("rest_node_name_hits", None), meta.pop("rest_request_durations", None)
        if self.spec.node_names and self.spec.mode is DataPathMode.REST:  # O73: scanned, so never silently absent
            read["rest_node_name_hits"] = counted or gatelog.node_name_hits_unknown(gatelog.GATE_NOT_COLLECTED)
        if self.spec.mode is DataPathMode.REST:  # O73: every gate's requests are timed, so never silently absent
            read["rest_request_durations"] = timed or gatelog.request_durations_unknown(gatelog.GATE_NOT_COLLECTED)
        self._facts.annotate(meta, infrafacts.METADATA, read)
        return meta

    def _limits_record(self) -> dict[str, Any]:
        """`infrastructure_facts.limits` (`limits.LimitsCheck.record`): the watch's, or before it exists every reading
        unknown with its reason."""
        found = None if self._watch is None else self._watch.limits_record()
        return found if found is not None else self._limits.record(kills=[], gate_kills=[], memory={})

    # ------------------------------------------------------------------------------------------------ stop
    def stop(self, *, force: bool = False) -> None:
        """Tear down in order and verify (`teardown.Teardown`); raise `SandboxError` when anything is not shown gone.
        Idempotent; a SIGTERM cannot cut it short; a cell's deadline under way is waited for first (O34)."""
        if self._cells is not None:
            self._cells.wait_decided()  # a deadline's outcome, and a restore under way up to its bound (O34, O97)
        refuse = getattr(self._mount, "refuse_restores", None)
        if refuse is not None:
            refuse()  # from here no restore writes the token file or starts a process; one running ends soon
        with TERM.sigterm_deferred(), self._stop_lock:
            if not self._restore_lock.acquire(timeout=RESTORE_LOCK_S):
                raise SandboxError("a mount restore is still running: the sandbox's teardown was not run")
            try:
                self.teardown.run(force)
            finally:
                self._restore_lock.release()

    def teardown_left(self) -> dict[str, Any]:
        return self.teardown.left()

    def __enter__(self) -> ApptainerSandbox:
        return self

    def __exit__(self, *exc: object) -> None:
        self.stop()


def _no_mount(timeout_s: float) -> dict[str, Any]:
    """The deadline's abort: there is no FUSE mount of the harness's to abort, so a survivor orders the stop."""
    return {"ok": None, "why": "the run has no FUSE mount of the sandbox's own"}


__all__ = ["ApptainerSandbox"]
