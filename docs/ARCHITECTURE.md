# Architecture

`runectl` gives a language model a shell inside a container, watches whether it is getting
anywhere, and does not believe a flag until the evidence has been checked by something other than
the model.

## One run

1. **Resolve.** `challenges.py` turns a directory, file, URL or pasted text into a `Challenge`:
   description, files, category, flag format, and the server to start if the challenge ships one.
2. **Triage.** A fixed set of read-only commands (`file`, `strings`, and so on, by category) runs
   before the first paid call. Triage never receives the challenge's name or description, so
   behaviour keyed to a known challenge has nowhere to live.
3. **Loop.** The model makes one tool call per step. The result goes back to it, is scored for
   progress, and is written to the trace.
4. **Flag checks.** `submit_flag` goes to the judge, which finalizes the flag, holds it for a
   person, or rejects it with a reason the model can act on.
5. **Finish.** The container is removed and the run's manifest gets its outcome and cost.

`engine.solve` runs one or more of these against each other. Attempts share nothing. The first
finalized flag ends the rest; with `--agree N`, a flag needs N attempts to reach it separately.

## Modules

| Path | Holds |
|---|---|
| `challenges.py`, `engine.py`, `resume.py` | What to solve; running attempts; notes carried from an earlier run |
| `loop/` | The step loop, run state, context trimming and history summaries |
| `flags/` | The judge: provenance, decoys, plausibility, re-derivation |
| `progress/` | Output fingerprints, progress scores, budgets on repeated dead ends |
| `tools/` | The tools the model sees, defined once and translated per provider |
| `sandbox/` | A small `Sandbox` protocol with Docker, replay and test implementations |
| `providers/` | Anthropic, OpenAI, Google, and any OpenAI-compatible server; prices; record and replay |
| `categories/` | One TOML per category: playbook, tools, limits. No code |
| `trace/` | The append-only event log and the run store |
| `ctfd/` | Reading and submitting to a CTFd scoreboard |
| `web/` | The local page and the single-file HTML export |
| `bench/` | Suites with known answers, and scoring |
| `cli/` | The only package that prints |

The loop knows the `Sandbox` and `Provider` protocols and never Docker or a vendor SDK. That is what
lets the test suite run the real loop with neither.

## Tools

`run_command`, `run_gdb` (batch only), `write_file`, `view_image`, `search_flag`, `submit_flag`.

Nothing is interactive: a program that needs a conversation is driven from a script. A command runs
for 30 seconds, or 10 minutes when the model marks it `long_running`. Output is cut to a head, a
tail and the lines in between that look like flags, errors or addresses.

## Flag checks

The model is not a witness for its own answer. A submitted flag goes through these in order:

| Check | On failure |
|---|---|
| It looks like a flag, not a placeholder | rejected |
| Its value is not hex for readable text (asked once; some flags are hex) | sent back |
| It appears in a tool's output (hex dumps are read as the bytes they show), or its computed value does and the challenge states the wrapper | rejected |
| No earlier command already contained it, so the model is not reading back its own guess | rejected |
| It is not next to a decoy marker such as "not the flag" | sent back; held if submitted again, or if the run ends with nothing better |
| It is not the description's own example | rejected |
| It matches the flag format, when one is known | held |
| The model did not type the value in pieces and join them | held |
| Running the cited command again prints the same thing | held |

A flag seen only in a picture has no output to search. The picture is sent to the model a second time,
alone, with a request to copy out its text, and that reading has to contain the flag.

A held flag ends the run with exit code 2. At a terminal the operator is asked; a wrong answer sends
the model back to work with that fact. In event mode the scoreboard's reply does the same.

These checks reduce wrong flags. They do not remove them: a model that computes the wrong thing twice
passes re-derivation. The bench counts wrong flags separately for that reason.

## Progress

Each output is fingerprinted with timestamps, addresses and process ids removed. A step that shows
something new makes progress; one that repeats what is known does not. Commands are grouped into
families (factoring, decoding, web fuzzing, and so on). A command or family that keeps producing
nothing is blocked for a while and the model is told to change approach. A run ends on its step limit,
its cost limit, a finalized or held flag, or three replies in a row without a tool call.

## Trace

A run is a directory:

```
runs/<run_id>/
    run.json        manifest: challenge, model, settings, outcome, cost
    trace.jsonl     every event, in order, flushed as it happens
    artifacts/      strings over 8 KB, referenced by hash
    cassette.jsonl  provider replies, with --record
```

Files are the only store. The terminal view, the web page, the write-up and the HTML export are all
readers of `trace.jsonl`, and none of them can show something it does not contain. A run killed halfway
leaves a readable prefix. Strings shaped like API keys are removed from the trace before it is written. They are not removed from
`run.json`, which holds the challenge text, or from a `--record` cassette.

| Event | Written when |
|---|---|
| `run.started`, `challenge.loaded`, `triage.result` | the run begins |
| `llm.request`, `llm.response`, `llm.thinking`, `cost.updated` | a model is called |
| `tool.call`, `tool.result`, `progress.scored` | a step runs |
| `budget.blocked`, `strategy.shift` | a dead end is cut off |
| `flag.candidate`, `flag.rederived`, `image.reread`, `flag.decision` | a flag is submitted and checked |
| `budget.exhausted`, `error`, `run.finished` | the run ends |

`runectl replay --check` runs the loop again from the recorded model replies and tool results, and fails
if the calls or the outcome differ. It needs no Docker, key or money.

## Sandbox

Each attempt gets its own container from `src/runectl/arena/Dockerfile`: Kali with the usual CTF tools,
x86-64 on every host, no root, no capabilities, 2 GB of memory. Challenge files are copied in; nothing
is mounted. `crypto` and `misc` have no network unless the challenge names a remote host.

A challenge that ships its own server gets a second container on a private network. The agent can
connect to it and cannot read its files. Limits of this design are in [SECURITY.md](../SECURITY.md).

## Web page and event mode

`runectl ui` listens on 127.0.0.1 only. Every request needs a random token that is in the printed
address, and the `Host` header is checked, so another site open in the same browser cannot reach it.
Solves started from the page are `runectl solve --json` processes; the server never runs the loop.

`runectl ctf run` keeps one state file per event and can be stopped and started again. Flags are sent
only with `--submit`, never more than three wrong ones per challenge, and never on a challenge's last
allowed attempt.

## Decisions worth knowing

| Decision | Reason |
|---|---|
| Several independent attempts instead of planner and worker agents | Published CTF results gain more from repeated attempts than from added roles, and attempts are simple to stop, price and compare |
| Playbooks are data, and no challenge-specific code exists | A solver tuned to its own test set says nothing about the next challenge |
| One prompt prefix per run | Providers cache it, which is most of the input cost of a long run |
| Tool output is trimmed by rule, not by a model | A paraphrase of disassembly or hex is not usable evidence |
| No database | A few thousand small JSON files are quick to list, and there is nothing to migrate or rebuild |
| The page is one HTML file with no build step or dependencies | The same file serves the live view and the export |

Changed in 0.2: the terminal interface was replaced by the local page, `--model` became optional, a wrong
flag no longer ends a run, and the SQLite index was removed.
