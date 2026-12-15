# papers-experiments-core

A reusable core for studies of LLM agents that work on research data. A study imports it instead of writing its own
harness: the agent loop and model backends, tools, records that replay offline, campaigns that run every planned run
once and resume, the statistics of paired contrasts, and the replication package. Two platforms ship with it: a layer for
the Onedata federated data system, and a small in-process SPARQL example.

## The three layers

| Layer | Lives in | Holds |
|---|---|---|
| Generic core | `src/expcore` | agent loop, model backends, tool client, prompts, records and replay, campaigns (a scheduler on one host, and an elastic controller that leases runs to machines that come and go), statistics, provenance, replication packages |
| Platform layer | `src/expcore_onedata` (and `examples/sparql_platform`) | how a platform's data, sandbox and tools are set up, checked and reset |
| Study plugin | the study's own repository | its tasks, conditions, scorers and analysis: everything with a name |

The core imports neither a platform nor a study, and a test holds that boundary.

## Quick start

You need Python 3.12 or 3.13 (the versions CI tests), [uv](https://docs.astral.sh/uv/) and git. The example study runs in seconds, with no
network and no API key: its models are stubs that play a script.

```sh
mkdir my-work && cd my-work && git init
uv init --bare --python 3.13          # or 3.12
uv add <path to a git checkout of this repository>
uv run python -m expcore example my-study
git add . && git commit -m "a new study"
uv run python -m expcore run my-study
uv run python -m expcore check my-study/out/runs
uv run python -m expcore analyze my-study
uv run python -m expcore report my-study      # writes my-study/out/report.md
```

Install the core from a git checkout or a git URL, not from a source archive. Every record is stamped with the core's
commit, and a core built without git cannot say what commit it is: `run` refuses it.

A study's code must be committed before `run`, `check`, `analyze` and `report`, because every record carries the study's
code identity too.

## Where to read next

1. [`examples/tiny_study/README.md`](examples/tiny_study/README.md): what each file of the example holds, what each
   command does, and what to do after a change. This is the place to start a study of your own: copy the example,
   change the names and the behaviour, keep the shape.
2. [`docs/minimal-study.md`](docs/minimal-study.md): which plugin members and configuration keys a study needs,
   which it may leave out with their defaults, and a study of five files.
3. [`docs/study-guide.md`](docs/study-guide.md): how to build a study.
   - Sections 1, 3, 4 and 5 (start, design, run, score and analyse) are the path for any study.
   - Section 2 lists every configuration file. Much of it, and the parts of sections 4 and 5 about data paths, sandboxes,
     HPC batch nodes, fault injection and outages, applies only to studies on the Onedata platform.
   - Section 10 shows how to write a platform of your own.
4. [`examples/sparql_platform/README.md`](examples/sparql_platform/README.md): a second, small platform, with its own
   example study.
5. [`docs/records.md`](docs/records.md): every field of a run record, for writing a scorer.
6. [`docs/interfaces.md`](docs/interfaces.md): the reference for every interface. It is long; search it for the name you
   need.
7. [`docs/architecture.md`](docs/architecture.md): the design decisions behind the layers.

For maintainers: [`docs/regressions.md`](docs/regressions.md) lists the failure modes the core must keep handled, with
the test that holds each. [`CHANGELOG.md`](CHANGELOG.md) lists every change. [`deploy/`](deploy/) brings up Onedata
federations, on one host with Docker Compose or on HPC batch nodes with Apptainer. [`AGENTS.md`](AGENTS.md) holds the
conventions for contributing, and `make check` is the definition of green.

## Status

Version 0.1.0 is not released yet. The core has run one large study end to end. Its consolidation, which covers making
the documentation usable for a newcomer, is tracked in
[#559](https://github.com/groundnuty/papers-experiments-core/issues/559).

## License

[MIT](LICENSE).
