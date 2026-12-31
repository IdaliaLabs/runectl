<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="brand/png/mark-white.png">
  <img src="brand/png/mark-black.png" alt="runectl mark — a stem splitting in two" width="72">
</picture>

# runectl

[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)
[![Python 3.12](https://img.shields.io/badge/python-3.12-blue.svg)](pyproject.toml)
[![Status: v0.1.5 alpha](https://img.shields.io/badge/status-v0.1.5%20alpha-8B6FF5.svg)](CHANGELOG.md)
[![Tests: 532](https://img.shields.io/badge/tests-532%20·%20no%20key%20needed-6EE7A8.svg)](CONTRIBUTING.md)
[![Bench: 6-7/10](https://img.shields.io/badge/bench-6%E2%80%937%2F10%20across%20runs-E8C16B.svg)](bench/results/README.md)
[![Models: 37](https://img.shields.io/badge/models-51%20across%203%20providers-4FA8E8.svg)](docs/CLI.md)

</div>

Agentic CTF solver. Takes a challenge (name, category, description, any provided files) and
a provider API key, and works it autonomously inside a disposable Docker container, one
shell command at a time, recording every prompt, command, result, cost update and flag
decision to an append-only event log. CLI-only — no server, no browser, no account. Bring
your own API key and model.

## Overview

The flag is the deliverable. The log is what makes it checkable: it replays for free, so a
solve can be verified rather than taken on trust, and a failed run can be read to find out
why.

Output is machine-readable and non-interactive throughout — NDJSON event streams, no
prompts, and exit codes that distinguish a solve from a candidate from an exhausted run.
Driving `runectl` from another agent is a supported use, not an afterthought.

`runectl` is CLI-only, permanently ([`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) D13): no
`serve` command, no HTTP server, no network listener, no browser UI. The in-terminal TUI is
permitted by a dated amendment to that decision — it is a second consumer of the same event
stream, and every run it launches is a plain non-interactive `runectl run` subprocess.

## Execution flow

```mermaid
flowchart TD
    C["challenge<br/>name, category<br/>description, files"] --> T["triage<br/>deterministic<br/>never sees the name"]
    T --> L{"agent loop"}
    L -->|tool call| S["Docker sandbox<br/>runectl/arena:kali<br/>one container per run"]
    S -->|cited output| L
    L -->|candidate flag| J["flag judge<br/>provenance, anti-echo<br/>re-derive in sandbox"]
    J -->|rejected| L
    J -->|finalized| X["exit 0"]
    J -->|held| H["exit 2<br/>awaiting approval"]
    L -->|out of budget| E["exit 3"]
    L -.->|every event| TR[("trace.jsonl<br/>append-only")]
    J -.-> TR
    S -.-> TR
```

Dotted lines are writes to the trace. Nothing in the diagram executes without an event
recording it, including the judge's own re-derivation.

![runectl solving a challenge end to end: the agent reasons, runs a command in the sandbox, reads the output, and the judge re-derives the flag before finalizing it](docs/demo/runectl-demo.gif)

One whole run in five seconds — reasoning, two sandboxed commands, re-derivation, exit 0.
Replayed from its own recorded trace at zero spend (`runectl tui --replay`), not staged
footage. Reproduce it with `make demo`.

## Properties

- **No default provider, no default model.** Anthropic, OpenAI and Google are first-class,
  with **51 registered models**. `--model` is always required and resolved through an
  explicit registry, never inferred from a string prefix.
- **Append-only trace.** One JSONL event stream per run, flushed after each event. A run
  killed mid-flight leaves a valid, replayable prefix.
- **Zero-spend replay.** `--record` captures provider responses to a cassette;
  `runectl replay <run_id> --check` re-runs the loop from that cassette with no API calls
  and no Docker daemon, asserting both the tool-call sequence and the outcome match.
- **Flags require provenance.** A flag finalizes only if it appears verbatim in tool output
  the run observed and re-derives in the sandbox. An uncitable flag is rejected and the run
  continues.
- **Challenges with a server run locally.** A `[service]` table in the challenge TOML starts
  the challenge's own server in a second container. The agent reaches it over the network
  and has no access to its files.
- **Writeups come from the trace.** `runectl writeup <run_id>` prints the steps that made
  progress, the final scripts and the flag as Markdown, with no model call.
- **Triage cannot see challenge identity.** The one code path that runs before the first
  paid call receives neither the challenge name, its filenames, nor its description, so a
  fast path keyed to a specific challenge has nowhere to live.
  `tests/unit/test_triage.py` enforces it.
- **Per-model cost accounting.** Cached input, cache writes and reasoning tokens are priced
  at their own per-model rates. Two past accounting defects and their causes are recorded in
  [`CHANGELOG.md`](CHANGELOG.md).

## Status

**v0.1.5, public alpha.** M0–M9 built and green: loop, trace, sandbox, provider and replay
layers, progress/budget machinery, false-flag subsystem, `runectl bench`, and all eight
categories (`crypto`, `misc`, `web`, `pwn`, `rev`, `forensics`, `osint`, `network`) at equal
depth. `0.x` means flags and output shapes can still change.

Two scored runs of the ten-challenge suite on `claude-sonnet-5`:

| Date | Score | False flags | V1 gate | Code |
|---|---|---|---|---|
| 2026-09-09 | 7/10 | 1 | met | pre-fix |
| 2026-09-13 | 6/10 | 2 | missed | current |

The spread is not averaged away. Repeating one gated case (`esrever`) eight times on
current code false-flagged roughly one run in six, which means a single suite run cannot
establish a zero-false-flag gate at all. This README no longer claims one is established.

Published failures include: a `rev` challenge cut off mid-derivation by the per-run spend
ceiling, a `crypto` challenge finalized one transformation short, a `rev` challenge that
re-derived a confidently wrong flag, and a trace in which the agent gamed one of the
project's own checks. Full write-ups in [`bench/results/README.md`](bench/results/README.md);
line-by-line verified-versus-exists breakdown in [`docs/STATUS.md`](docs/STATUS.md).

## Requirements

| | |
|---|---|
| Python | 3.12 exactly — 3.13 unsupported ([`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) D1) |
| [uv](https://docs.astral.sh/uv/) | dependency management |
| Docker | building the arena image and running real challenges. Not needed for `pytest` or `runectl replay` |
| Provider API key | whichever model is selected. Not needed for `pytest` or `runectl replay` |

## Install

```bash
git clone https://github.com/IdaliaLabs/runectl.git
cd runectl
uv sync
uv run runectl --help
```

Examples below use `uv run runectl`. `uv tool install .` puts `runectl` on `PATH` instead.

## Quickstart

**1. Arena image.** One Kali-based image with a pinned CTF toolset, built once.

```bash
uv run runectl arena ensure     # build, load a tarball, or pull
uv run runectl arena status     # runectl/arena:kali -> sha256:...
```

Building downloads several GB. A `docker save` tarball from another machine skips it:

```bash
uv run runectl arena ensure --from-file ./arena.tar
```

`runectl run` checks for the image before creating a run directory or reading a key, and
reports how to fix a miss. It never prompts mid-run and never starts a build implicitly.

**2. Provider key.** Stored in the OS keyring, falling back to `~/.config/runectl/keys.json`
at mode 0600. Keys are never written into a run's config snapshot and are redacted from the
trace by the writer.

```bash
uv run runectl keys set anthropic sk-ant-...
uv run runectl keys list        # presence only, never values
uv run runectl keys check       # one model-listing request per provider, no spend
```

`ANTHROPIC_API_KEY` / `OPENAI_API_KEY` / `GOOGLE_API_KEY` and `--api-key` also work.

**3. Run.**

```bash
uv run runectl run \
  --challenge bench/practice/easy-01/chal.toml \
  --model claude-sonnet-5 \
  --record
```

Without a challenge file:

```bash
uv run runectl run \
  --name "quick-math" \
  --category crypto \
  --description "Ben encrypted the same message under three moduli with e=3..." \
  --flag-format 'csictf\{.+\}' \
  --model gpt-5-nano \
  --file ./capture.pcap
```

Containers are named after the run, so a live run can be inspected or taken over:

```bash
docker exec -it runectl-<run_id> bash     # shell inside the live sandbox
tail -f /ctf/.agent_live.log              # every command the agent runs
```

**4. Read the trace.**

```bash
uv run runectl trace show <run_id>                    # human timeline
uv run runectl trace show <run_id> --format jsonl     # raw events, one per line
```

```
run 20260907-220636-9221b7  easy-01 [misc]  model=claude-sonnet-5
  [   1] run.started        challenge_name='easy-01' category='misc' model='claude-sonnet-5' ...
  [   3] triage.result      category='misc' commands=['ls -la /ctf/', 'file /ctf/* 2>/dev/null', ...]
  [   7] tool.call          step=1 tool='run_command' arguments={'command': 'echo ZmxhZ3... | base64 -d'}
  [   8] tool.result        step=1 tool='run_command' ok=True kind='output' stdout='flag{sk3l3t0n_w4lk}' ...
  [  12] flag.candidate     step=2 flag='flag{sk3l3t0n_w4lk}' how_found='decoded the base64 blob' provenance_seq=8
  [  13] flag.decision      step=2 flag='flag{sk3l3t0n_w4lk}' decision='finalized' reason='flag observed verbatim in tool output at seq 8'
  [  14] run.finished       outcome='solved' flag='flag{sk3l3t0n_w4lk}' steps_used=2 cost_usd=0.00141 exit_code=0
outcome=solved exit_code=0 cost=$0.0014 steps=2
```

**5. Replay at zero spend.**

```bash
uv run runectl replay <run_id> --check
# OK: 20260907-220651-62a17a reproduces 20260907-220636-9221b7's tool-call sequence at zero spend
```

## Model selection

`--model` is required and never inferred. Common picks:

| Model | Provider | In / Out per 1M | Notes |
|---|---|---|---|
| `gpt-5-nano` | openai | $0.05 / $0.40 | cheapest model that drives the loop |
| `gpt-5-mini` | openai | $0.25 / $2.00 | same loop, stronger reasoning |
| `gemini-3.1-flash-lite` | google | $0.25 / $1.50 | cheapest Google row open to new accounts |
| `claude-haiku-5-5` | anthropic | $0.10 / $0.50 | default utility/summarizer model; 5x above 100K-token prompts |
| `claude-sonnet-5` | anthropic | $2.00 / $10.00 | every published bench number here |
| `claude-opus-5-6` | anthropic | $4.00 / $20.00 | hardest challenges |

```bash
uv run runectl models list     # all 51: price, context, thinking support, key presence
```

Three registry facts:

- **All three providers have been exercised live.** The 37 rows that existed on 2026-09-13
  were each called for real, plus one full challenge run per provider. The 14 rows added on
  2026-12-30 come from the providers' published pages and have not been called.
- **Some rows are `[RETIRED]`.** A model can be registered, listed by its own provider, and
  still unusable: the `gemini-2.5-*` rows are closed to new accounts. They stay registered for
  accounts that do have access and are never selected as a default.
- **`--thinking off` is not always honorable.** Most current models think by default and
  some cannot be stopped. Where `off` cannot be honored, `runectl` requests the cheapest
  real level and records the clamp in the trace rather than letting an unreported provider
  default run.

## TUI

`runectl tui` is a control surface, not a viewer. Every advertised CLI action has a TUI
equivalent.

The main screen has a top bar (version, Docker, arena image, which provider keys are
present), a run list on the left and a detail pane on the right. With no runs, the list
area is a readiness checklist. Run list columns are status glyph, challenge, category,
model, cost and age; columns drop on narrow terminals. The list has focus at start, moving
the cursor loads a run, and Enter loads it immediately.

| Key | Action |
|---|---|
| `n` | New run: name, category, description, files, flag format, model; thinking, approval, cost and step limits, cassette recording and a challenge TOML under Advanced |
| `/` | Filter the run list (space-separated terms, ANDed, matched against challenge, category, model and outcome); `Escape` clears |
| `k` | Keys: set or remove a provider key; checked automatically after storing, plus a Check all button |
| `a` | Arena image |
| `y` | Copy the selected run's flag, or its run id when it has none |
| `1`-`4` | Timeline / Thinking / Flags / Raw tabs |
| `?` | Help, written for a first-time TUI and CTF user |
| `q` | Quit |
| `c` / `m` / `b` | Config defaults / browse the model registry / bench suite |
| `x` / `X` | Attach to a run's container / kill one launched this session |
| `i` / `R` | Rebuild the SQLite index / replay-check a finished run |
| `w` | Save a Markdown writeup of the selected run |
| `r` | Refresh the run list and environment checks |
| `ctrl+p` | Command palette: every action, searchable |

The footer shows `n`, `/`, `k`, `a`, `y`, `?` and `q`. The remaining bindings stay active
and are listed in `?` and the command palette.

![the runectl TUI at the end of a run: a top bar with the version; a run list with status, challenge, model, cost and age on the left; on the right a two-line run header showing the solved flag, Timeline/Thinking/Flags/Raw tabs, and a timeline grouped by step with each command, its output, the candidate flag, its re-derivation and the finalized decision](docs/demo/tui-screenshot.png)

The same frame the GIF above ends on. Reading down the timeline: the agent's reasoning
(`∴`), the command it ran (`→`), what came back (`←`), the candidate flag (`?`), the
judge re-running the cited command (`↻`), and the finalize decision with the reason it was
allowed. A run with no recorded outcome and a trace untouched for 10 minutes shows as
interrupted; a launch that fails before its first event appears as a failed-to-start row
holding its stderr.

Every action composes and executes a real `runectl` command; nothing it does is reachable
only through the interface.

```bash
uv run runectl tui                     # live: launch, watch, manage
uv run runectl tui --replay <run_id>   # animate a finished run's trace, zero spend
```

## Exit codes

| Code | Meaning |
|---|---|
| 0 | flag found and finalized |
| 2 | flag candidate found, awaiting approval — not a failure |
| 3 | run exhausted, no candidate |
| 4 | sandbox / infrastructure failure |
| 5 | provider failure after retries |
| 6 | usage / config error, including a provider account out of credit |

Code 2 is `--approval gated` working as specified: a flag the judge could not re-derive in
the sandbox ends the run as a candidate rather than a claimed solve. `runectl flag list`
shows what was held and which check held it; `runectl flag approve` finalizes it.

## Command surface

```
runectl run --model <id> (--challenge <file> | --name <n> --category <c>) [--thinking <level>] [options]
runectl trace show <run_id> [--format timeline|jsonl]
runectl writeup <run_id> [-o <file>]  # Markdown writeup from the trace, no model call
runectl replay <run_id> [--check]
runectl keys set|list|rm|check <provider>
runectl arena ensure|build|status
runectl index rebuild
runectl flag list <run_id>           # pending candidates, as JSON lines
runectl flag approve <run_id> [--flag <value>]
runectl bench run --model <id> [--suite <dir>] [--max-total-cost <usd>] [--thinking <level>]
runectl config set|get|list|path     # run-wide and per-provider defaults
runectl models list                  # registry + key presence + thinking support
runectl runs list|show|ps|attach     # discover, inspect, attach
runectl tui [--replay <run_id>]      # interactive, in-terminal (D13 amendment)
```

Full reference, every flag, and the machine-readable output contract:
[`docs/CLI.md`](docs/CLI.md).

## Layout on disk

```
~/.local/share/runectl/runs/<run_id>/
    run.json         # manifest: challenge, model, config snapshot, outcome, cost, timings
    trace.jsonl      # append-only event stream — the record
    artifacts/       # outputs over 8 KB, referenced by digest from the trace
    cassette.jsonl   # recorded provider request/response pairs (--record only)
~/.local/share/runectl/index.db    # derived SQLite index; `runectl index rebuild` regenerates
~/.config/runectl/keys.json        # 0600 key file, only when the OS keyring is unavailable
```

`RUNECTL_HOME` and `RUNECTL_CONFIG_HOME` override both roots (each honors `XDG_DATA_HOME` /
`XDG_CONFIG_HOME` when unset), which keeps benchmark runs out of a real store.

## Documentation

| Document | Contents |
|---|---|
| [`docs/CLI.md`](docs/CLI.md) | Every command and flag, exit codes, the NDJSON output contract, providers/models/keys |
| [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) | Module map, data flow through one run, trace format, category files, design-decision history D1–D20 |
| [`docs/STATUS.md`](docs/STATUS.md) | What is verified, what is a stub, what is a known gap |
| [`bench/README.md`](bench/README.md) | The practice suite, the V1 gate, scoring rules |
| [`bench/results/README.md`](bench/results/README.md) | Every live bench run, failures first, with traces |
| [`SECURITY.md`](SECURITY.md) | Sandbox threat model, its limits, vulnerability reporting |
| [`CONTRIBUTING.md`](CONTRIBUTING.md) | Dev setup, the checks, architectural rules a change must not break |
| [`CHANGELOG.md`](CHANGELOG.md) | Release-to-release changes |

## Development

```bash
uv sync
uv run mypy --strict src/     # enforced in CI
uv run ruff check .
uv run pytest                 # no Docker daemon, no API key, no spend
```

The suite runs against `StubSandbox` + `ScriptedProvider` and requires neither a container
runtime nor API credit. Rationale in [`CONTRIBUTING.md`](CONTRIBUTING.md).

## Security

`runectl` executes model-authored commands against CTF material inside a Docker container.
[`SECURITY.md`](SECURITY.md) states what that boundary is, what it is not, and how to report
a vulnerability privately.

## License

[Apache-2.0](LICENSE). See [`NOTICE`](NOTICE).

The practice challenges under `bench/practice/` are not covered by it: they are vendored
from [`csivitu/ctf-challenges`](https://github.com/csivitu/ctf-challenges) under the MIT
license, with the required copyright and license text in
[`bench/THIRD_PARTY_LICENSES.md`](bench/THIRD_PARTY_LICENSES.md) and per-challenge author
credit in each `PROVENANCE.md`.
