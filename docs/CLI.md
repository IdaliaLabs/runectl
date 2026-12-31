# Command reference

`runectl <command> --help` lists every option. This page covers what the options mean together.

## solve

```bash
runectl solve ./challenge              # a directory: every file in it, description from README or description.txt
runectl solve capture.pcap -d "..."    # one file, with the challenge text
runectl solve "Decrypt this: 5f4d..."  # the text alone
runectl solve https://host:8443        # a remote target
```

Category, name and flag format are worked out from the files and the text. `--category`,
`--name` and `--flag-format` override them.

Without `--model`, the configured default is used, or a mid-priced model from the first provider that
has a key. `--model` can be repeated.

| Goal | Options |
|---|---|
| Try harder | `--attempts 5` runs up to five independent tries; the first good flag stops the rest |
| Mix models | `-m claude-sonnet-5 -m gpt-5-mini` |
| Fewer wrong flags | `--attempts 5 --agree 2` accepts a flag only when two attempts found the same one |
| Cap spending | `--max-cost 0.50` per attempt. Default 0.50; 0 removes the limit |
| Think longer | `--thinking high` |
| Give a nudge | `--hint "the key is in the EXIF data"` |

At a terminal, a held flag is shown with the reason and the operator is asked whether it is right.
`--no-input` turns questions off; they are off anyway when stdin or stderr is not a terminal.

`--approval` sets what the flag checks may do alone: `gated` (default) finalizes a flag that passes all
of them and holds the rest, `strict` holds every flag, `auto` skips re-derivation.

## Output and exit codes

Standard output carries the flag and nothing else. Progress goes to standard error. With `--json`,
standard output carries one event per line, then a line of type `solve.finished` with the outcome, flag, run
ids and cost.

| Code | Meaning |
|---|---|
| 0 | solved |
| 2 | a flag was found and is held for approval |
| 3 | not solved |
| 4 | Docker or sandbox problem |
| 5 | provider problem after retries |
| 6 | bad command line, missing key, or an account without credit |
| 130, 143 | interrupted by Ctrl-C, or by SIGTERM |

## After a run

| Command | Does |
|---|---|
| `runectl runs` | lists runs; `--outcome`, `--category`, `--json` |
| `runectl show RUN` | the run step by step; `--json` for raw events |
| `runectl approve RUN` | accepts a held flag |
| `runectl resume RUN --hint "..." --wrong 'flag{...}'` | a new run that starts from what the old one established |
| `runectl writeup RUN -o writeup.md` | Markdown: the steps that mattered, final scripts, flag. No model call |
| `runectl export RUN` | one HTML file with a step-by-step player |
| `runectl attach RUN` | a shell in the sandbox of a run that is still going |
| `runectl replay RUN --check` | repeats a run made with `--record`, without Docker or spending |

An export has host paths removed. It still contains the flag, the challenge text and all output: read it
before publishing.

## ui

`runectl ui` opens a page on 127.0.0.1 where a challenge can be pasted or dropped, runs can be watched live or
replayed, and held flags approved. Ctrl-C stops it and the runs started from it.

## ctf

For a CTFd scoreboard. The access token comes from the CTFd profile page, through `CTFD_TOKEN` or a prompt.

```bash
runectl ctf list https://ctf.example.org
runectl ctf pull https://ctf.example.org -o challenges/
runectl ctf run  https://ctf.example.org --budget 20            # solves, sends nothing
runectl ctf run  https://ctf.example.org --budget 20 --submit   # also submits
```

`--budget` is a ceiling for the whole event and is required. Running the command again continues where it
stopped; with `--submit` it first sends flags that an earlier run found, or that were held and have since been accepted with
`runectl approve`. `--watch 300` keeps looking for new
challenges. `runectl ui` shows the event as a board. Check that the event's rules allow automated
solving before using it.

## Models and keys

```bash
runectl keys set anthropic     # hidden prompt; also openai, google, openrouter
runectl keys check             # one free request per provider
runectl models list            # prices, context, thinking support
```

A key is taken from `--api-key`, then the environment (`ANTHROPIC_API_KEY`, `OPENAI_API_KEY`,
`GOOGLE_API_KEY`, `OPENROUTER_API_KEY`), then the system keyring, then `~/.config/runectl/keys.json`.

Two forms work without being in the list:

| Model id | Talks to |
|---|---|
| `local/NAME` | an OpenAI-compatible server such as Ollama or LM Studio, at `RUNECTL_LOCAL_URL` (default `http://localhost:11434/v1`). No key, no cost |
| `openrouter/VENDOR/NAME` | OpenRouter. Its reported price counts against the limits |

Some models cannot turn reasoning off. The cheapest level they accept is used and recorded.

## arena, config, bench

`runectl arena setup` downloads the sandbox image, or builds it if none is published for this version.
`runectl solve` offers to do this the first time.

`runectl config set run.model claude-sonnet-5` sets a default. Other keys: `run.max_cost`, `run.approval`, and
`<provider>.model` and `<provider>.thinking`.

`runectl bench` is described in [bench/README.md](../bench/README.md).

## Challenge files

Any directory works. A `chal.toml` makes things explicit:

```toml
name = "next-draw"
category = "crypto"          # crypto forensics misc network osint pwn rev web
description = "..."
files = ["files/server.py"]  # relative to this file
flag_format = 'flag\{.+\}'

[service]                    # optional: a server started in its own container
command = "python3 server.py"
port = 1337                  # the agent reaches it as target:1337
```

## Where things are kept

Runs are in `~/.local/share/runectl` (`RUNECTL_HOME`), settings in `~/.config/runectl`
(`RUNECTL_CONFIG_HOME`).
