<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="brand/png/mark-white.png">
  <img src="brand/png/mark-black.png" alt="" width="72">
</picture>

# runectl

An AI agent that solves CTF challenges in a Docker sandbox and checks its own flags.

[![CI](https://github.com/IdaliaLabs/runectl/actions/workflows/ci.yml/badge.svg)](https://github.com/IdaliaLabs/runectl/actions/workflows/ci.yml)
[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)
[![Python 3.12](https://img.shields.io/badge/python-3.12-blue.svg)](pyproject.toml)

![A solved challenge in the local page: the flag, the steps that led to it, and every command with its output](docs/images/run.png)

</div>

## Quick start

Needs [Docker](https://docs.docker.com/get-docker/), [uv](https://docs.astral.sh/uv/) and an API key from
Anthropic, OpenAI or Google. Local models work too.

```bash
uv tool install --python 3.12 git+https://github.com/IdaliaLabs/runectl
runectl keys set anthropic
runectl solve ./challenge
```

`solve` takes a directory, a file, a URL or the challenge text in quotes. The first run offers to set up the sandbox
image, which is about 9 GB. An attempt stops once it has spent $0.50; `--max-cost` changes that.

`runectl ui` opens the same thing as a local page.

## What it does

- **Covers eight categories:** crypto, rev, pwn, web, forensics, network, osint and misc, with over 60 tools in a
  Kali image, including a decompiler, pwntools, angr, z3 and PARI/GP.
- **Checks flags before it reports them.** A flag must appear in the output of a command that did not already
  contain it, and running that command again must give the same flag. Anything else is rejected or held for a person.
- **Runs several attempts at once.** `--attempts 3` stops at the first solve. `--agree 2` accepts a flag only when
  two attempts found it separately.
- **Continues after a failure.** `runectl resume RUN --hint "..."` starts from what the last run established.
- **Works through a CTFd scoreboard.** `runectl ctf run URL` downloads the challenges and solves them within a
  budget. It submits flags only with `--submit`.
- **Records every step.** A run becomes a Markdown write-up or a single HTML file. Made with `--record`, it
  replays without a key.

## Results

| Suite | Before 0.2 | 0.2 |
|---|---|---|
| [InterCode-CTF](https://github.com/princeton-nlp/intercode), 78 picoCTF tasks | 65 solved | 73 and 74 solved in two runs, 1 wrong flag in each |
| Practice suite, 9 challenges, 4 times each | 28 of 36, 4 wrong flags | 36 of 36, no wrong flag |

Measured on 2026-12-31 with `claude-haiku-5-5`, a small model, one attempt per challenge, at less than two cents
per solve. These are old public challenges, and both suites were used to find the faults 0.2 fixes, so read this as a
comparison between versions and not as a success rate on new challenges. The model was reached through a command-line
client instead of the provider API. [bench/results](bench/results/README.md) has the failures and the full reports.

## How it works

```mermaid
flowchart LR
    C[Challenge] --> T[Triage<br/>fixed commands]
    T --> M[Model]
    M -- one command --> S[Docker sandbox]
    S -- output --> M
    M -- flag --> J{Flag checks}
    J -- rejected, with the reason --> M
    J -- confirmed --> F[Solved]
    J -- unconfirmed --> H[Held for a person]
```

Each output is compared with what the run already knows. Repeated dead ends are blocked, and the model is told to
change approach. [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) has the details.

## Commands

| | |
|---|---|
| `runectl solve WHAT` | solve one challenge |
| `runectl resume RUN` | carry on from an earlier run |
| `runectl ctf list\|pull\|run URL` | work with a CTFd event |
| `runectl ui` | start, watch and replay runs in the browser |
| `runectl runs`, `show`, `writeup`, `export` | look at past runs |
| `runectl bench run` | measure a model on a suite |

Every option, the exit codes and the JSON output for scripts are in [docs/CLI.md](docs/CLI.md).

## Limits

- It gets flags wrong sometimes. The checks prove that a command produced the flag, not that the reasoning was right.
- The sandbox is a Docker container, not a virtual machine. [SECURITY.md](SECURITY.md) says what that means.
- Many competitions ban or restrict AI tools. Check the rules before using it in one.

## Development

`uv sync && make check` runs the type checker, the linter and the tests, with no Docker or key needed. See
[CONTRIBUTING.md](CONTRIBUTING.md).

Made by [Idalia Labs](https://idalia.dev). [Apache-2.0](LICENSE); the vendored practice challenges are
[MIT](bench/THIRD_PARTY_LICENSES.md).
