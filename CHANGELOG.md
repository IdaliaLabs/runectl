# Changelog

Versions follow [SemVer](https://semver.org/). While the major version is 0, commands and output can change
between minor versions.

## 0.2.0 (unreleased)

A redesign around one command. `runectl solve` takes a directory, a file, a URL or text and needs no other
option.

### Added
- **Several attempts at once.** `--attempts`, `--parallel`, repeated `--model`, and `--agree N` to accept a
  flag only when N attempts found it separately.
- **`runectl resume`.** A run that failed, or found a wrong flag, continues from what it established, with an
  optional hint.
- **`runectl ui`.** A local page to start, watch, replay and approve runs. `runectl export` writes a run as one
  HTML file.
- **`runectl ctf`.** Lists, downloads and works through a CTFd scoreboard within a budget. Submits only with
  `--submit`.
- **Pictures.** The `view_image` tool shows an image to the model. A flag read from a picture is confirmed by a
  second, separate reading.
- **Local models and OpenRouter**, as `local/NAME` and `openrouter/VENDOR/NAME`.
- **Public benchmark.** `runectl bench fetch` downloads InterCode-CTF. `bench run` has `--repeat`, `--parallel`
  and `--attempts`, and reports a confidence interval and the cost per solve.
- **Challenges with a server.** A `[service]` table in `chal.toml` starts it in a second container.
- **`runectl writeup`** and **`runectl keys check`**.
- 14 models. Prices are from the providers' pages; these rows have not been called.
- More tools in the sandbox image, among them a decompiler, PARI/GP, GMP-ECM, rockyou, tesseract and qemu-user.

### Changed
- `--model` is optional.
- `run` is `solve`; `trace show` is `show`; `flag approve` is `approve`; `runs list` is `runs`; `arena ensure` and
  `arena build` are `arena setup`.
- At a terminal, a held flag is put to the operator, and a wrong one sends the model back to work.
- The model is told the flag format and which tools are installed. It was told neither.
- Longer replies, 10-minute commands, more visible tool output, and history that compacts later.
- Budgets no longer block plain shell and script use.
- The sandbox recipe ships with the package, so installing without a clone works.
- Cassettes recorded by earlier versions do not replay.
- Benchmarks run without internet access unless `--network bridge` is given. Online, a run can find the write-up.

### Removed
- The terminal interface, replaced by `runectl ui`.
- The SQLite index. Run files were always the source; listing them directly is fast enough.

### Fixed
- A correct flag was rejected when it was a short number, when it was read next to the compiler symbol
  `frame_dummy`, or when the model cited a later copy of it.
- A correct flag was turned away when it was printed only in a hex dump, when a short value followed a label, or
  when the text around it said it was not the flag. The last kind is held if the run finds nothing better.
- A flag whose value the model typed in pieces and joined was accepted. It is held.
- `solve` kept only the base names of a directory's files, so two with the same name overwrote each other.
- A command that left a process running in the background lost all its output.
- A tool call cut off at the output limit could run half-written.
- A flag from a solver slower than 60 seconds could not be confirmed.
- A fresh install could fail on a missing `httpx`. The provider SDKs now have an upper version bound.
- The sandbox image did not build against current pwndbg. That tool is now pinned.

## 0.1.5 (2026-09-13)
- `config set run.max_cost` and `run.approval` had no effect. They do now.
- Bench results are published as separate runs instead of one number.

## 0.1.4 (2026-09-13)
- First real calls to every registered OpenAI model. Fixed `--thinking max` and `off` for them, and cached
  tokens missing from the trace.

## 0.1.3 (2026-09-13)
- First real Gemini run. Fixed its second turn always failing, rate-limit waits, and three closed models.
- Reading a trace stopped at the first output over 8 KB.

## 0.1.2 (2026-09-12)
- An account without credit exits 6 instead of 5.

## 0.1.1 (2026-09-11)
- First public release.
