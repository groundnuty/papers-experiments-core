# Plan: consolidation after the first study

The core's first study is finished. This plan follows a retrospective that asked whether the core stayed a reusable core
or became one study's system. Tracking issue: #559.

## What the retrospective found

| Question | Answer | Evidence |
|---|---|---|
| Did the boundary hold? | For imports and names, yes | the import-graph and study-token tests pass on main; the study's design stayed in its plugin |
| Is generality proven? | No | one consumer drove every late feature; some platform- and study-shaped concepts entered `expcore` |
| Can a newcomer use it? | Not yet | no release, a one-line README, documents near 1 MB, a stale plan table, campaign operations kept outside the repository |

## Principles

- No release deadline. Merge, stabilise and test generality first; a tag comes when a second study has been built.
- Main holds everything that ran. Nothing a campaign ran on is deleted; it is tagged.
- The generality test drives priorities. Boundary moves and runbook commands follow what a newcomer trips over.
- Every change is a PR with tests and its regression entry. Issues and documents describe mechanisms, not any study's
  names or results.

## Tracks

| Order | Track | Issue |
|---|---|---|
| 1 | Converge main: land the re-run verb and the sandbox fetch, give every branch a disposition, tag what ran | #560 |
| 2 | Generality test 1 (stub model and platform), then test 2 (Compose federation) | #561 |
| 3 | Controller and fleet gaps | #563 |
| 3 | Lease and attempt accounting gaps | #564 |
| 3 | The campaign runbook as commands or recipes | #565 |
| 4 | Documentation for a newcomer | #566 |
| 4 | Boundary review of `expcore`'s later subpackages | #562 |
| 5 | Triage of the open issues and the minors collection | #567 |

## Status

| Track | State |
|---|---|
| all | planned |
