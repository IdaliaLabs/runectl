# CLI reference

`runectl` is the whole product ([`ARCHITECTURE.md`](ARCHITECTURE.md) D13). Every command
below is non-interactive: no prompts, nothing that blocks a run waiting on a human, no
`--yes` flag, because nothing asks.

Examples use `uv run runectl`; drop the prefix when the console script is installed.

### Stability

`runectl` is `0.x`, pre-1.0 per [SemVer](https://semver.org/). Flags, output shapes and
exit codes here are the current contract, not a frozen one: a minor version bump (`0.1` →
`0.2`) can change them. The trace event envelope carries its own version field (`v`,
currently `1`), so a breaking change to the trace format is detectable by a reader even
during `0.x`. Release-to-release changes: [`CHANGELOG.md`](../CHANGELOG.md).

---

## Providers, models, and keys

`runectl` is bring-your-own-key across three first-class providers, with **no default
provider and no default model**. `--model` is always required: model choice materially
changes results per category, so it is never made implicitly (D5,
[`ARCHITECTURE.md`](ARCHITECTURE.md)).

### The model registry

Provider and capability come from an explicit table in
`src/runectl/providers/registry.py` — never from sniffing a string prefix like `claude-`.
An unregistered model id is a hard error (exit 6), not a guess.

Every registered model supports tool use — a hard requirement of the loop, so it is not a
column. Rows are grouped by provider, cheapest first.

| Model id | Provider | Context | Prompt cache | Thinking | `off` honored | $/1M in | $/1M out |
|---|---|---|---|---|---|---|---|
| `claude-haiku-5-5` | anthropic | 1M | ✓ 0.1x | to `max` | **no** | 0.10 | 0.50 |
| `claude-haiku-4-5` | anthropic | 200K | ✓ 0.1x | — | n/a | 1.00 | 5.00 |
| `claude-sonnet-5-6` | anthropic | 1M | ✓ 0.05x | to `max` | **no** | 2.00 | 10.00 |
| `claude-sonnet-5-5` | anthropic | 1M | ✓ 0.05x | to `max` | **no** | 2.00 | 10.00 |
| `claude-sonnet-5` | anthropic | 1M | ✓ 0.1x | to `max` | **no** | 2.00 | 10.00 |
| `claude-sonnet-4-6` | anthropic | 1M | ✓ 0.1x | to `high` | yes | 3.00 | 15.00 |
| `claude-opus-5-6` | anthropic | 1M | ✓ 0.05x | to `max` | **no** | 4.00 | 20.00 |
| `claude-opus-5-5` | anthropic | 1M | ✓ 0.05x | to `max` | **no** | 4.00 | 20.00 |
| `claude-opus-5` | anthropic | 1M | ✓ 0.1x | to `max` | **no** | 5.00 | 25.00 |
| `claude-opus-4-8` | anthropic | 1M | ✓ 0.1x | to `max` | yes | 5.00 | 25.00 |
| `claude-opus-4-7` | anthropic | 1M | ✓ 0.1x | to `max` | yes | 5.00 | 25.00 |
| `claude-opus-4-6` | anthropic | 1M | ✓ 0.1x | to `high` | yes | 5.00 | 25.00 |
| `claude-fable-5-2` | anthropic | 1M | ✓ 0.025x | to `max` | **no** | 8.00 | 40.00 |
| `claude-fable-5-1` | anthropic | 1M | ✓ 0.025x | to `max` | **no** | 10.00 | 50.00 |
| `claude-fable-5` | anthropic | 1M | ✓ 0.1x | to `max` | **no** | 10.00 | 50.00 |
| `gpt-5-nano` | openai | 400K | ✓ 0.1x | to `high` | **no** | 0.05 | 0.40 |
| `gpt-4.1-nano` | openai | 1.05M | ✓ 0.25x | — | n/a | 0.10 | 0.40 |
| `gpt-6-luna` | openai | 1.05M | ✓ 0.1x | to `high` | **no** | 0.10 | 0.50 |
| `gpt-4o-mini` | openai | 128K | ✓ 0.5x | — | n/a | 0.15 | 0.60 |
| `gpt-5.6-luna` | openai | 1.05M | ✓ 0.1x | — | n/a | 0.20 | 1.20 |
| `gpt-5.4-nano` | openai | 400K | ✓ 0.1x | — | n/a | 0.20 | 1.25 |
| `gpt-4.1-mini` | openai | 1.05M | ✓ 0.25x | — | n/a | 0.40 | 1.60 |
| `gpt-5-mini` | openai | 400K | ✓ 0.1x | to `high` | **no** | 0.25 | 2.00 |
| `gpt-5.4-mini` | openai | 400K | ✓ 0.1x | — | n/a | 0.75 | 4.50 |
| `gpt-6.1-terra` | openai | 1.05M | ✓ 0.05x | to `high` | **no** | 1.00 | 5.00 |
| `gpt-4.1` | openai | 1.05M | ✓ 0.25x | — | n/a | 2.00 | 8.00 |
| `gpt-5.1` | openai | 400K | ✓ 0.1x | to `high` | yes | 1.25 | 10.00 |
| `gpt-5` | openai | 400K | ✓ 0.1x | to `high` | **no** | 1.25 | 10.00 |
| `gpt-6.2-sol` | openai | 1.05M | ✓ 0.05x | to `high` | **no** | 2.00 | 10.00 |
| `gpt-4o` | openai | 128K | ✓ 0.5x | — | n/a | 2.50 | 10.00 |
| `gpt-5.6-terra` | openai | 1.05M | ✓ 0.1x | — | n/a | 2.00 | 12.00 |
| `gpt-5.2` | openai | 400K | ✓ 0.1x | to `xhigh` | yes | 1.75 | 14.00 |
| `gpt-5.4` | openai | 272K | ✓ 0.1x | — | n/a | 2.50 | 15.00 |
| `gpt-5.6-sol` | openai | 1.05M | ✓ 0.1x | — | n/a | 4.00 | 20.00 |
| `gpt-5.5` | openai | 272K | ✓ 0.1x | — | n/a | 5.00 | 30.00 |
| `gpt-6.3-astra` | openai | 1.05M | ✓ 0.05x | to `high` | **no** | 8.00 | 40.00 |
| `gpt-6-astra` | openai | 1.05M | ✓ 0.1x | — | n/a | 10.00 | 50.00 |
| `gemini-2.5-flash-lite` ⚠️ | google | 1M | ✗ | to `high` | yes | 0.10 | 0.40 |
| `gemini-3.1-flash-lite` | google | 1M | ✓ 0.1x | to `high` | **no** | 0.25 | 1.50 |
| `gemini-3.5-flash-lite` | google | 1M | ✓ 0.1x | to `high` | **no** | 0.30 | 2.50 |
| `gemini-2.5-flash` ⚠️ | google | 1M | ✗ | to `high` | **no** | 0.30 | 2.50 |
| `gemini-4-hydrogen` | google | 1M | ✓ 0.05x | to `high` | **no** | 1.50 | 7.50 |
| `gemini-helium` | google | 1M | ✓ 0.05x | to `high` | **no** | 1.50 | 7.50 |
| `gemini-3.8-flash` | google | 1M | ✓ 0.1x | to `high` | **no** | 1.50 | 7.50 |
| `gemini-3.7-flash` | google | 1M | ✓ 0.1x | to `high` | **no** | 1.50 | 7.50 |
| `gemini-3.6-flash` | google | 1M | ✓ 0.1x | to `high` | **no** | 1.50 | 7.50 |
| `gemini-3.5-flash` | google | 1M | ✓ 0.1x | to `high` | **no** | 1.50 | 9.00 |
| `gemini-2.5-pro` ⚠️ | google | 1M | ✓ 0.1x | to `high` | **no** | 1.25 | 10.00 |
| `gemini-3.1-pro-preview` | google | 1M | ✓ 0.1x | to `high` | **no** | 2.00 | 12.00 |
| `gemini-4-neon` | google | 1M | ✓ 0.05x | to `high` | **no** | 3.00 | 15.00 |
| `gemini-4-carbon` | google | 1M | ✓ 0.05x | to `high` | **no** | 4.00 | 20.00 |

**⚠️ marks a retired model** — one `runectl` cannot use. The reason is
stated per-row in `models list`:

- **Closed to new accounts** — the three `gemini-2.5-*` rows. The model exists and
  existing accounts can call it; a new key gets a 404. `models.list()` still returns all
  three, so only a real call settles availability.

`gpt-6-astra` and the three `gpt-5.6-*` rows were retired on 2026-09-13 because
`v1/chat/completions` refuses function tools on them. The adapter moved to `v1/responses`
on 2026-09-16 and they work there.

**Long prompts.** The four newest OpenAI rows bill a request above 272K input tokens at
2x input and 1.5x output, and `claude-haiku-5-5` bills a request above 100K at 5x both.
The ledger applies those rates; the table shows the base rate. History is compacted at
200,000 characters, so a run rarely reaches either threshold.

**Rows added 2026-12-30** (`claude-*-5-2`, `-5-5` and `-5-6`, `gpt-6.3-astra`,
`gpt-6.2-sol`, `gpt-6.1-terra`, `gpt-6-luna`, `gemini-4-*` and `gemini-helium`) come from
the providers' published pages. None has been called live from `runectl`.

Retired rows stay registered because whoever does have access can still name them
explicitly, and because a specific reason beats an unknown-model error. They are never
chosen as a default: `cheapest_model_for` skips them, so `--utility-model` never lands on
one.

**The `off` honored column.** On most current models, sending no thinking configuration
does not mean the model does not think: Anthropic documents Sonnet 5 and Opus 5 as
thinking by default and the Fable family as always on; Gemini 3.x and 2.5 think by default
except `flash-lite`; OpenAI's reasoning models default to `medium` effort. Where `off`
cannot be honored, `runectl` requests the cheapest real level (`low`) and records the
clamp — see *Extended thinking* below.

The OpenAI rows in both columns are live-probed rather than read off a page: one real call
per model per level, with a tool attached. The difference was material. Documentation
implied eight rows accepted `max` (none do; `xhigh` is the ceiling) and implied the `gpt-5`
family accepted `reasoning_effort: "none"` (it does not, and the registry comment asserted
the opposite until a real call proved it).

**The prompt-cache column** carries the cache-read multiplier, which is not uniform: a
cached input token costs 0.10x a fresh one on everything current, 0.25x on `gpt-4.1*` and
0.50x on `gpt-4o*`. It is a per-model field (`cache_read_multiplier`), read per row by the
cost ledger rather than applied as one constant.

> **Pricing and availability snapshot.** Rows added 2026-12-30 were read from each
> provider's pricing page on that date, along with the `gemini-3.x-flash` rate that
> applies from 2027-01-01. Older rows keep their earlier check dates. Anthropic rows: checked 2026-09-11 against the
> published model table, prices unchanged since a live `client.models.list()` verification
> on 2026-09-07. OpenAI rows: checked 2026-09-11 against
> <https://developers.openai.com/api/docs/pricing>. Google rows: checked 2026-09-11
> against <https://ai.google.dev/gemini-api/docs/pricing>.
>
> This table has been wrong twice, both times in ways that silently corrupted cost
> reports. The 2026-09-05 snapshot recorded Opus 5 at $15/$75 and Sonnet 5 at $3/$15, both
> at a 200K context window — four wrong numbers, corrected 2026-09-07. The OpenAI rows were
> then carried as unverified estimates and not re-checked until 2026-09-11, at which point
> `gpt-5` proved to be $1.25/$10.00 rather than the listed $5.00/$15.00, and `gpt-5-mini`
> $0.25/$2.00 rather than $0.50/$1.50. Re-verify before relying on any of it for real
> spend.

### Extended thinking

`--thinking <off|low|medium|high|xhigh|max>` on `runectl run` and `runectl bench run`,
default `off`. `runectl models list` reports which registered models support it. The level
is per-run and per-model, never a category concern: a category playbook has no opinion on
reasoning spend.

Anthropic uses adaptive thinking (`thinking: {"type": "adaptive"}`) plus
`output_config.effort` for the level; `display: "summarized"` is always set, since the
API's own default (`"omitted"`) returns thinking blocks with empty text. `budget_tokens`
is rejected outright on Opus 5 and Sonnet 5. OpenAI and Google map onto their own
reasoning-effort/thinking-budget parameters through the same `ModelInfo.thinking_style`
field; both were verified live on 2026-09-13 — see [`STATUS.md`](STATUS.md).

Two OpenAI-specific limits, both live-confirmed. `reasoning_effort` accepts a narrower set
of values per model than the SDK's type suggests, and narrower again once function tools
are attached — the cause of four retired rows and four more registered as non-thinking.
And Chat Completions returns no reasoning content, so `llm.thinking` events never appear on
an OpenAI run even at `--thinking high`: the level is requested and billed, with nothing to
render. Anthropic and Google both return summarized thinking text.

#### Clamping, in both directions

Where a model cannot represent the requested level, `runectl` clamps to the nearest
supported one and records the clamp in the trace; a substitution is never silent. The
resolved level is written to `run.started` — with `thinking_clamped_from` naming what was
requested — and to `run.json`.

Clamping goes up as well as down. `off` means "do not request thinking". On a model where
thinking is on by default, or cannot be turned off at all, that is not the same as no
thinking occurring: omitting the parameter leaves the provider's default in force, which is
usually the most expensive setting. For those models — the `off` honored column in the
registry table — `runectl` resolves `off` up to `low`, the cheapest level that constitutes
a real request, and records the clamp:

```
run.started  ... thinking_level='low' thinking_clamped_from='off'
```

Fixed 2026-09-11. Before the fix, `--thinking off` (the default) on `claude-sonnet-5`
produced a run that thought, billed for the reasoning tokens, and wrote
`thinking_level='off'` into its own trace with no clamp recorded. Every published bench
result in [`../bench/results/README.md`](../bench/results/README.md) was scored under that
behavior: those numbers are what those runs cost, and they are not comparable with runs
made after the fix.

For Anthropic, `runectl` does not send `thinking: {"type": "disabled"}` even on Sonnet 5,
where the API accepts it. Anthropic documents that disabling thinking on this model tier
makes tool-heavy agentic workloads write tool calls into visible text, where they never
execute and then pollute the conversation history — the exact shape of this loop. The
documented guidance is to leave thinking on and lower the effort, which is what the clamp
does.

**Adding a model:** add a `ModelInfo` entry to `MODEL_REGISTRY`; the cost ledger, prompt
caching, and utility-model selection all read from that row. **Adding a provider:** a
`ProviderName` literal, a registry entry, and one adapter module implementing the
`Provider` protocol — not a redesign.

### Key resolution

Precedence, highest first:

1. `--api-key <value>`
2. The environment variable — `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `GOOGLE_API_KEY`
3. The OS keyring (service name `runectl`, username the provider name)
4. `~/.config/runectl/keys.json`, mode 0600

```bash
uv run runectl keys set anthropic sk-ant-...   # keyring, or the 0600 file as fallback
uv run runectl keys list                       # presence only, never values
uv run runectl keys rm anthropic               # removes from both
uv run runectl keys check                      # one model-listing request per provider, no spend
```

If no key is found, `runectl run` exits **6** with a message naming all four options.
Keys are never written into a run's config snapshot, never logged, and are redacted from
the trace by a writer-level filter before anything hits disk — see
[`ARCHITECTURE.md`](ARCHITECTURE.md#redaction).

### The single call path

Every LLM call, main-loop and internal utility alike, goes through
`providers.base.complete_with_retry`. Non-streaming: there is no live UI to feed, and
non-streaming keeps retries, caching, cassettes and replay determinism straightforward.
Live watchability comes from per-step trace events instead. Retries are 4 attempts by
default with exponential backoff (`2^n`) plus up to 1 s jitter, on 429/5xx/connection/
timeout errors; exhausting them raises `ProviderError` → exit **5**. Prompt caching is
applied to the stable system prefix where the registry records support.

### The utility model

History compaction uses a separate, cheaper model through the same path into the same ledger. Default: the cheapest registered
non-retired model of the same provider as `--model`. Override with `--utility-model <id>`;
a model belonging to a different provider resolves that provider's key independently. There
is no hardcoded utility model, and utility tokens appear in `cost.updated` events like any
other.

### Cost accounting

`CostLedger.record()` computes
`(input_tokens / 1e6) * price_in + (output_tokens / 1e6) * price_out` per call, keeps
per-call entries, and maintains a running total. `cost.updated` fires after every call
with both the call's cost and the cumulative total; the final figure lands in `run.json`.

### Record and replay

```bash
uv run runectl run --model gpt-5 --challenge chal.toml --record
uv run runectl replay <run_id> --check
```

`RecordingProvider` wraps a real provider and appends `{request_hash, response}` to
`cassette.jsonl` for every call. `ReplayProvider` reads that file and serves the recorded
completion for a matching hash, with no network call. The hash covers the system prompt,
the full message list, tool names, `max_tokens`, and the resolved thinking configuration,
so a cassette recorded with thinking off is never served to a replay requesting thinking
on. A request the cassette does not contain raises rather than improvising.

`ScriptedProvider` is the test-only sibling: a fixed list of hand-written `Completion`
objects returned in order. With `StubSandbox`, it is why the whole test suite runs with no
daemon and no spend.

A cassette replays only against the code that recorded it: a change to the system prompt,
the first message or `max_tokens` changes every hash. Cassettes recorded before 2026-12-30
report a mismatch under `--check` for that reason.

### Writing an adapter

Implement one method:

```python
class Provider(Protocol):
    def complete(
        self, *,
        system: str,
        messages: Sequence[Message],
        tools: Sequence[ToolSchema],
        max_tokens: int,
    ) -> Completion: ...
```

`Message` is the canonical shape (`role`, `content`, `tool_call_id`, `tool_name`,
`tool_calls`); each adapter derives its own wire format at the boundary. Tool schemas come
from the single definition in `tools/schema.py` via `to_anthropic()`, `to_openai()` or
`to_google()`, never hand-written per provider. Map the SDK's rate-limit, connection,
timeout and 5xx exceptions onto `TransientProviderError` so `complete_with_retry` can back
off, and let everything else propagate. Return a `Completion` carrying `text`,
`tool_calls`, `usage` and `stop_reason`.

> **All three adapters verified live; all three had defects when they were.** Anthropic:
> the 2026-09-09 ten-challenge bench plus auth and error handling (rejected key exits 6,
> bad request exits 5). Google and OpenAI: 2026-09-13, every registry row called for real
> plus a full challenge run each. Each of those two passes turned up four defects that
> typing, linting and a green unit suite had missed. Not covered: neither OpenAI nor Google
> has solved a challenge, and every published bench number is Anthropic-only. See
> [`STATUS.md`](STATUS.md).

---

## `runectl run`

Solve one challenge end to end, writing a replayable trace.

```bash
uv run runectl run --model claude-sonnet-5 --challenge chal.toml
uv run runectl run --model gpt-5 --name "sanity" --category web --description "..."
```

### Options

| Flag | Default | Meaning |
|---|---|---|
| `--model <id>` | **required** | Main model. Must be in the model registry — see [`ARCHITECTURE.md`](ARCHITECTURE.md#providers-models-and-keys). Never inferred. |
| `--challenge <path>` | — | A challenge TOML file supplying name/category/description/files/flag_format together, so a driving agent need not shell-quote a description. |
| `--name <str>` | — | Challenge name. Required unless `--challenge` is given. |
| `--category <str>` | — | Category name; must match a shipped category TOML. Required unless `--challenge` is given. |
| `--description <str>` | `""` | The challenge prompt as issued. |
| `--description-file <path>` | — | Read the description from a file instead. `--description` wins if both are given. |
| `--file <path>` | — | A provided challenge file to copy into the sandbox. Repeatable. |
| `--flag-format <regex>` | — | Expected flag shape. A non-matching candidate is held for approval rather than auto-finalized (D11). With no format supplied the check does not apply; it never blocks on its own absence. |
| `--utility-model <id>` | cheapest non-retired model of `--model`'s provider | Model used for internal summarization calls. Its tokens land in the same cost ledger. |
| `--api-key <str>` | — | Highest-precedence key source. `runectl keys set` or an environment variable is preferred. |
| `--approval <gated\|strict\|auto>` | `gated`, or `[run] approval` from config | What a cleared candidate becomes. `gated`: auto-finalize only if re-derived in the sandbox and matching `--flag-format`; otherwise exit 2. `strict`: never auto-finalize. `auto`: finalize on plausibility and provenance alone. Provenance and decoy checks apply under all three. Corroboration is reported on every candidate and gates nothing (D11, amended 2026-09-08); the disconfirmation review that once ran alongside it was removed outright 2026-09-10 for the same reason (D11/D15). Validated against those three since 2026-09-10: anything else exits **6**. It previously fell through to `gated` silently, which relaxed the flag gate on a typo. |
| `--network <none\|bridge>` | the category's value | Container network mode. `none` for offline categories. With no flag, an offline category gets `bridge` when the description names a remote target (`nc HOST PORT`, or a URL or `host:port` alongside wording such as "connect to" or "is running at"), and a line on stderr says so. |
| `--max-steps <int>` | the category's `step_limit` | Hard step backstop for this run. |
| `--max-cost <usd>` | `0.50`, or `[run] max_cost` from config | Hard spend ceiling for this run. `0` disables it. On reaching the ceiling the run emits `budget.exhausted` and ends at exit 3 (D19). |
| `--record` | off | Record provider request/response pairs to `cassette.jsonl` so the run can be replayed at zero spend. |
| `--output <jsonl\|human>` | `human` on a TTY, `jsonl` otherwise | Render mode. See "Output contract" below. |
| `--thinking <off\|low\|medium\|high\|xhigh\|max>` | the configured per-provider default (`runectl config`), or `off` | Extended thinking (D20). The resolved level, after any provider clamp, is written to `run.started` and `run.json`, so reasoning spend is never invisible. See *Extended thinking* above. |

### Challenge TOML

```toml
name = "quick-math"
category = "crypto"
flag_format = "csictf\\{[\\w!@#?$%.'\"+:>-]{3,60}\\}"
files = []

description = """
Ben has encrypted a message with the same value of 'e' for 3 public moduli...
"""
```

`name` and `category` are required; `description` defaults to empty, `files` to none,
`flag_format` to unset. Paths in `files` resolve relative to the TOML file's own directory,
not the working directory; an absolute path is left alone. A challenge directory is
therefore a unit that can be moved or vendored whole:
`runectl run --challenge bench/practice/easy-03/chal.toml` from the repo root resolves
`easy-03/files/enc.txt` regardless of where the command was issued. See
`challenge_from_file` in `src/runectl/cli/run_cmd.py`, which also rejects a directory or a
missing path with exit 6 rather than a traceback.

A `[service]` table runs the challenge's own server in a second container:

```toml
[service]
command = "python3 server.py"   # run from the service directory
port = 9001
dir = "service"                 # default; relative to the TOML file
```

The agent reaches it at `target:9001` and is told so in its first message. The service
directory is copied to the service container only, so a flag kept there is not readable
from the agent's shell. Both containers use the arena image under the same limits and share
a network created for the run; under `network = "none"` that network has no route out. The
run ends with exit 4 if the port does not open within 40 seconds, and the error includes
the last lines the server printed. Both containers and the network are removed at the end.

### Output contract

The contract that makes `runectl` scriptable by another agent.

- **`--output jsonl`** — the default when stdout is not a TTY. Every trace event is written
  to **stdout** as a single-line JSON object as it happens. The final line of stdout is the
  run id. Nothing else goes to stdout.
- **`--output human`** — the default on a TTY. The same event stream is rendered to
  **stderr**. Only the run id goes to stdout.

Either way stdout is safe to pipe. The human renderer is a pure function of the event
stream and cannot display anything the trace does not contain.

```bash
# a driving agent's happy path
run_id=$(uv run runectl run --model gpt-5 --challenge chal.toml --output jsonl | tail -1)
case $? in
  0) echo "solved" ;;
  3) echo "exhausted, nothing found" ;;
  *) echo "failed: $?" ;;
esac
```

### Exit codes

| code | meaning | produced today? |
|---|---|---|
| 0 | flag found and finalized | yes |
| 2 | flag candidate found, awaiting approval — not a failure | yes |
| 3 | run exhausted, no candidate | yes |
| 4 | sandbox / infrastructure failure | yes |
| 5 | provider failure after retries | yes |
| 6 | usage / config error — including a provider account out of credit, which never clears on retry | yes |

Codes 0, 2 and 3 are outcomes of a finished run, carried on the run's manifest and its
`run.finished` event rather than raised as exceptions. Codes 4, 5 and 6 mean the run could
not proceed, and correspond to `SandboxError`, `ProviderError` and `UsageError` in
`errors.py`.

---

## `runectl trace show`

```bash
uv run runectl trace show <run_id>
uv run runectl trace show <run_id> --format jsonl
```

`timeline`, the default, replays the run through the same renderer a live run uses, so the
output after the fact is identical to what a live viewer saw:

```
  ▶ modern-clueless-child [crypto]  claude-sonnet-5
    max 20 steps · network=none · approval=gated
  8 → run_command  python3 -c " parts = ['52','41','58','51','47','57','49','48',…
  8 ← ok           b'csictf{you_are_a_basic_person}' (0.5s)
  9 ✓ finalized: csictf{you_are_a_basic_person}
      flag observed verbatim in tool output at seq 43
  ■ solved — csictf{you_are_a_basic_person}
    9 steps (7 with progress, 78%) · 0 blocked
    $0.0724 · 66s · exit 0
```

Commands and outputs are clipped to one line each, since an exploit script runs to
thousands of characters and the live view must stay readable. Full text is always in
`trace.jsonl`. `--format jsonl` prints the raw event stream, one JSON object per line.

Exits 6 if the run id doesn't exist.

A run killed mid-flight leaves a torn final line. The reader stops at the last valid line
and renders everything before it: a valid prefix, never a parse error about the tail.

---

## `runectl writeup`

```bash
uv run runectl writeup <run_id>
uv run runectl writeup <run_id> -o writeup.md
```

Prints a Markdown writeup of a run: the challenge, the steps scored as progress with their
commands and output, the final version of each script those steps ran, the flag and whether
its command reproduced it. It is assembled from the trace, calls no model and costs nothing.
An unsolved run gets the same document with the outcome stated. `-o` refuses to overwrite an
existing file (exit 6).

---

## `runectl replay`

```bash
uv run runectl replay <run_id>
uv run runectl replay <run_id> --check
```

Re-runs the loop against `ReplayProvider` (serving recorded completions from
`cassette.jsonl` by request hash) and `ReplaySandbox` (serving the recorded `ExecResult`s
from the original trace, in order). No Docker daemon is contacted and no API call is
made.

A replay is itself a real run: it gets a **new run id** and writes its own trace, whose
`config_snapshot` records `{"replay_of": "<original run id>"}`. The new run id is printed
to stdout.

`--check` compares two things and exits **1** on either divergence: the two runs'
`tool.call` event sequences, and their outcomes. That is the regression test — change the
loop, replay a recorded run, and see immediately whether the agent would have acted
differently or reached a different verdict on the same evidence.

The outcome comparison was added 2026-09-10, after comparing only the sequence let a defect
hide for a milestone: an unrecorded sandbox call in the D15 judge desynchronized
`ReplaySandbox`'s positional queue, so replays issued identical tool calls while ending
`candidate` instead of `solved`, with `--check` reporting OK throughout. See
[`ARCHITECTURE.md`](ARCHITECTURE.md) D3's 2026-09-10 amendment.

Requires the original run to have been recorded with `--record`; exits 6 otherwise.

---

## `runectl keys`

```bash
uv run runectl keys set anthropic sk-ant-...
uv run runectl keys list
uv run runectl keys rm openai
uv run runectl keys check [PROVIDER]
```

`set` writes to the OS keyring, falling back to `~/.config/runectl/keys.json` at mode
0600 if no keyring backend is available. `list` reports presence only — it never prints a
key value. `rm` removes the key from both the keyring and the file.

`check` confirms that the provider accepts a stored key without spending anything. It sends
one model-listing request per provider (10 second timeout, no retries), with the key resolved
through the same precedence as a run. Without `PROVIDER`, every provider is checked and those
with no key print `not set` and are skipped. One line per provider:

```
openai: valid
google: rejected (API key not valid)
anthropic: unreachable (timeout)
```

| Exit | Meaning |
|---|---|
| 0 | every checked key is valid |
| 5 | no key rejected, at least one provider unreachable (timeout, connection error, 5xx) |
| 6 | at least one key rejected (401/403, or Google's invalid-key 400), or `PROVIDER` was named and has no key |

Valid providers: `anthropic`, `openai`, `google`.

See "Key resolution" above for the full precedence order.

---

## `runectl config`

Defaults, in `~/.config/runectl/config.toml` (overridable with `RUNECTL_CONFIG_HOME`).
This is a convenience surface and does not relax D5: `--model` remains required on every
`runectl run`, and the run path never reads a model from here.

```bash
uv run runectl config set anthropic.model claude-sonnet-5
uv run runectl config set anthropic.thinking high
uv run runectl config set run.approval strict
uv run runectl config set run.max_cost 2.50
uv run runectl config get anthropic.thinking
uv run runectl config list
uv run runectl config path
```

| Key | Read by | Effect |
|---|---|---|
| `<provider>.model` | TUI launcher | Preselected model for that provider |
| `<provider>.thinking` | `runectl run` | Level `--thinking` resolves to when omitted |
| `run.approval` | `runectl run`, `runectl bench run` | Policy `--approval` resolves to when omitted |
| `run.max_cost` | `runectl run`, `runectl bench run` | Per-run ceiling `--max-cost` resolves to when omitted |

Precedence for both `[run]` keys is explicit flag > config > built-in default. `run.max_cost`
is what lifts the $0.50 per-run ceiling for an expensive model; `0` disables the ceiling
entirely.

An API key pasted into `SECTION.KEY` is rejected: `config.toml` is plain text, not the
keyring, and `runectl keys set` is the route. `config get` on an unset key prints nothing
and exits 1, which is not an error condition.

---

## `runectl models list`

The model registry joined with per-provider key presence on this machine and each model's
thinking support — the discoverability counterpart to `--model` always being required
(D5).

```bash
uv run runectl models list
```

```
claude-haiku-4-5	provider=anthropic	key=yes	thinking=no	ctx=200000	$1.00/$5.00 per 1M
claude-sonnet-5	provider=anthropic	key=yes	thinking=yes (max max)	ctx=1000000	$2.00/$10.00 per 1M
gemini-3.1-flash-lite	provider=google	key=no	thinking=yes (max high)	ctx=1000000	$0.25/$1.50 per 1M
gpt-5-nano	provider=openai	key=yes	thinking=yes (max high)	ctx=400000	$0.05/$0.40 per 1M
gpt-5.6-luna	provider=openai	key=yes	thinking=no	ctx=1050000	$0.20/$1.20 per 1M
...
```

All 51 rows, grouped by provider and ordered cheapest first. `gpt-5-nano` at $0.05/$0.40
and `gemini-3.1-flash-lite` at $0.25/$1.50 are roughly two orders of magnitude cheaper per
run than the flagship tiers.

The `[RETIRED — ...]` marker flags the three rows that are registered but unusable, each
with its reason. That marker is the only place the reason appears.

---

## `runectl runs`

Discover, inspect and attach to runs. Read-only by design: there is no `runs rm`, because
deleting a run's directory deletes the only record of what that run did (D3).

```bash
uv run runectl runs list [--limit N] [--category C] [--outcome O] [--json]
uv run runectl runs show <run_id> [--json]
uv run runectl runs ps                       # live runectl-<run_id> containers
uv run runectl runs attach <run_id> [--exec] # prints (or runs) docker exec -it ...
```

`runs list` reads the derived SQLite index, regenerated by `runectl index rebuild`. Per D3
the index is never authoritative, so a stale or missing index yields an empty list rather
than an error. `runs ps` supplies the multi-instance visibility a Docker-per-run design
otherwise lacks: it lists live `runectl-<run_id>` containers by filtering `docker ps` on the
name prefix, and exits 4 — with the same distinct message as `arena status` — when the
daemon is unreachable.

---

## `runectl tui`

An interactive in-terminal view over runs: `runectl`'s one screen-owning surface, added to
D13 by a dated amendment rather than by drift (see
[`ARCHITECTURE.md`](ARCHITECTURE.md) D13). A TUI, not a GUI — no server, no port, no
browser — and every action composes and launches the exact non-interactive command a person
would type.

```bash
uv run runectl tui                       # live: launch and watch runs, approve flags
uv run runectl tui --replay <run_id>     # demo: animate through a finished run's trace
```

**The architectural constraint:** the TUI never runs the agent loop in-process. Launching
a run from its modal spawns `runectl run --output jsonl ...` as a subprocess and reads the
same stdout NDJSON stream any driving agent reads (*Output contract*, above).
`loop/runner.py` gained no threading or async to support it; several runs watched at once
are several subprocesses, each with its own container (D2 unchanged — one container per
run). The run remains exactly as non-interactive as when driven from a shell.

**`--replay <run_id>`** animates a finished run's already-recorded `trace.jsonl` at a
readable pace (`--playback-delay`, default 0.6 s between events). It is not `runectl
replay`, which re-executes the loop against `ReplayProvider`/`ReplaySandbox` to prove the
tool-call sequence still matches. Playback only reads what already happened, so it needs no
sandbox and no provider, and spends nothing regardless of what the original run cost.

`make demo` seeds a scratch run store with one solved, zero-spend fixture run via
`StubSandbox`/`ScriptedProvider` — no Docker, no key — and opens directly into its
playback, so the demo works on a clean checkout.

The top bar reports readiness (Docker, the arena image, which provider keys are present),
and an empty run list shows the same checks as a checklist. A missing or stale image is
reported with a pointer to `a`; the TUI never builds one on its own. D17's rule that a run
must never start a 30-minute build implicitly applies to the TUI as well.

### The rest of the CLI, one key away

Every command family below is reachable without leaving the TUI, each keyboard-bound and
searchable through Textual's command palette (`ctrl+p`). `tests/unit/test_cli_tui_parity.py`
holds this table to the real CLI surface.

| Key | Opens | Same as |
|---|---|---|
| `k` | Keys — view presence, set, remove or check a provider key | `runectl keys set\|rm\|check` |
| `a` | Arena — view image status, build / load-from-file / pull-from-registry | `runectl arena build\|ensure` |
| `c` | Config — per-provider default model and thinking level | `runectl config set` |
| `m` | Models — every row, key presence and pricing as a table | `runectl models list` |
| `b` | Bench — compose and run a suite | `runectl bench run` |
| `x` | Attach to the selected run's container | `runectl runs attach --exec` |
| `X` | Kill a run this session launched, still in flight | sends the subprocess `SIGTERM` |
| `i` | Rebuild the derived SQLite index | `runectl index rebuild` |
| `R` | Replay-check the selected run at zero spend | `runectl replay <id> --check` |
| `w` | Save a writeup of the selected run to `writeup-<run_id>.md` in the current directory | `runectl writeup <id> -o` |
| `?` | Help overlay — what each element on the screen does, in plain language | — |

Further keys on the main screen:

| Key | Action |
|---|---|
| `n` | New run (launcher, below) |
| `/` | Filter the run list: space-separated terms, ANDed, case-insensitive, matched against challenge, category, model and outcome. `Enter` keeps the filter and returns to the list; `Escape` clears it |
| `y` | Copy the selected run's finalized flag, or its run id when it has none |
| `1`-`4` | Timeline, Thinking, Flags, Raw tabs |
| `r` | Refresh the run list and environment checks |
| `q` | Quit |

The footer shows `n`, `/`, `k`, `a`, `y`, `?` and `q`; all other bindings remain active and
are listed in `?` and the palette. The category and outcome dropdowns were replaced by the
`/` filter.

### The new-run launcher

| Field | Passed as |
|---|---|
| Name | `--name` |
| Category | `--category` |
| Description | `--description` (multi-line) |
| Files | one `--file` per path; a directory attaches the files in it |
| Flag format | `--flag-format` (regex) |
| Model | `--model`. Lists non-retired models only, providers with a key first, the most recently used model preselected |

The Advanced section holds thinking (`--thinking`), approval (`--approval`), max cost,
max steps, record cassette and a challenge TOML path (`--challenge`). Record cassette is on
by default in the TUI and adds `--record`, which `runectl replay --check` requires. The
composed command is previewed shell-quoted before launch. When a challenge TOML is set,
name, category, description, files and flag format are ignored.

### Reading the screen

The **top bar** shows the version and readiness: Docker, the arena image, and which
provider keys are present. With no runs, the list area is a readiness checklist.

The **run list** columns are status glyph, challenge name, category, model, cost and age;
columns drop on narrow terminals. It has focus at start, moving the cursor loads a run, and
`Enter` loads it immediately. Glyphs: `✓` solved, `?` candidate held for approval, `✗`
exhausted, `!` error or failed to start, a spinner for running, `◌` interrupted. A run with
no recorded outcome whose trace is older than 10 minutes shows as interrupted rather than
running. A launch that fails before its first event becomes a failed-to-start row holding
its stderr.

The **run header** is two lines: identity (challenge, category, model, thinking level,
steps, cost so far, outcome, run id) and the finalized flag. It tracks a live run rather
than filling in at the end. The **Timeline** tab groups each step under a rule with its
cost and shows multi-line commands and the first lines of output. The **Flags tab** carries
its pending-candidate count in the tab label, since a flag awaiting approval is the one
item on the screen requiring action.

The **Keys** screen runs `keys check` automatically after a key is stored and has a Check
all button.

The **model dropdown** in the launcher, bench and config screens lists every registered
model cheapest-first within provider, with price in the label and a `· no key` marker where
that provider has no key configured. Textual's `Select` searches as you type, so 51 entries
are navigable from a few characters of the id.

A splash screen shows the mark and wordmark for about a second on launch and dismisses on
any key. It never appears under `--replay`, and `RunectlTUI(splash=False)` disables it
outright — what the test suite and `scripts/capture_demo.py` use, so decoration cannot
alter what either observes.

Every action follows the launcher's rule: compose and run the real `runectl <command>` in a
subprocess, never reimplementing it. `k`, `c`, `i` and `R` capture the command's output and
show it inline. `a`, `b` and `x` suspend the TUI — Textual's `App.suspend()` hands the real
terminal to the child process and restores the TUI on exit — and run in the foreground,
because their natural output (`docker build` progress, a bench suite's live report, an
interactive shell) is a stream already readable as-is.

---

## `runectl arena`

The arena image (`runectl/arena:kali`) is the sandbox every challenge runs inside, and the
one piece of setup required before `runectl run` does anything.

```bash
uv run runectl arena ensure      # first-time setup, interactive on a TTY
uv run runectl arena build       # build from arena/Dockerfile
uv run runectl arena status      # is it here, and is it current?
```

### `arena ensure`

The first-run helper. With no flags on a TTY it offers three routes:

```
The arena sandbox image (runectl/arena:kali) isn't on this machine yet.
Challenges run inside it, so runectl needs one before it can do anything.

  1) Build it here from arena/Dockerfile
     ~15-40 min, several GB, pulls kalilinux/kali-rolling:latest from Docker Hub
  2) Load an image file I already have (a `docker save` tarball)
  3) Pull a prebuilt image from a registry
  4) Cancel

Which [1]:
```

Every route has a non-interactive form, so nothing here blocks a script:

| Flag | What it does |
|---|---|
| `--build` | Build from `arena/Dockerfile` |
| `--from-file <path>` | `docker load` a tarball, re-tagging it as the arena image if it carried another name |
| `--from-registry <ref>` | `docker pull` a prebuilt image and tag it |
| `--force` | Act even if a current image is already present |

With no flags and no TTY, `ensure` prints the remedies and exits 4 rather than prompting.
No `runectl` command blocks waiting on a human.

Moving an arena image between machines, or keeping one for an offline competition:

```bash
docker save runectl/arena:kali -o arena.tar            # on the machine that has it
uv run runectl arena ensure --from-file ./arena.tar    # on the machine that doesn't
```

### `arena status`

```
runectl/arena:kali -> sha256:...
  built from Dockerfile fingerprint: 4f2a9c1b7e0d3a55
  Dockerfile in this tree:           4f2a9c1b7e0d3a55
  architecture:                      amd64
```

Exits 4 with the remedies when the image is not built, and 4 with a distinct message when
the Docker daemon is unreachable. The two are deliberately distinguishable.

Differing fingerprints mean the image was built from an older Dockerfile, and `status`
reports `STALE`. That is a warning, not a failure: the image works, its toolset is older
than the checkout.

### `arena build`

Shells out to `docker build`, streams Docker's output to the terminal, and returns Docker's
exit code. It stamps the Dockerfile's fingerprint onto the image as a label, which is what
makes the staleness check above possible.

### What `runectl run` does about all this

Before creating a run directory or resolving an API key, `run` checks the image:

- **Missing** → exit 4, printing every remedy. No run directory is created, nothing is
  spent.
- **Daemon unreachable** → exit 4, with a message saying so specifically.
- **Stale** → a warning on stderr, then the run proceeds.
- **Built for the wrong architecture** → a warning on stderr, then the run proceeds.

### Architecture

The arena is always built and run as `linux/amd64` regardless of host. CTF challenge
binaries are overwhelmingly x86-64, and an arm64 arena — the default on Apple Silicon —
cannot execute them; the failure presents as a broken challenge rather than a broken
sandbox. Docker emulates, which is slower and correct. `arena status` reports an arena built
the wrong way.

### Attaching to a live run

Containers are named after the run, so a person can take over from the agent mid-run:

```bash
docker exec -it runectl-<run_id> bash      # a shell in the live container
tail -f /ctf/.agent_live.log               # or just watch every command it runs
```

`runectl run` prints the exact command on startup when attached to a terminal.

`run` never prompts and never builds the image implicitly
([`ARCHITECTURE.md`](ARCHITECTURE.md) D2, D4, D17): a run that can block on a question is
not scriptable, and a run that starts a 30-minute build in response to a solve request is
not honest about what it is doing.

## `runectl index rebuild`

```bash
uv run runectl index rebuild
# rebuilt index from 12 run(s)
```

Drops and regenerates `~/.local/share/runectl/index.db` entirely from the run directories
on disk. The database is a convenience index for cross-run queries and is never
authoritative; deleting it costs nothing in any run's replayability.

---

## `runectl flag`

The human half of D11. Under the default `gated` policy, a run that finds a candidate it
cannot re-derive in the sandbox, or that does not match a supplied `--flag-format`, exits
**2** and leaves the candidate in the trace rather than claiming a solve. These commands
handle what comes next.

### `runectl flag list <run_id>`

One JSON object per line per pending candidate — `step`, `flag`, `how_found`,
`provenance_seq`, and `held_because` (the checks that were not satisfied, verbatim):

```json
{"step": 2, "flag": "flag{...}", "how_found": "decoded chal.txt", "provenance_seq": 8,
 "held_because": "held for approval — rederivation: re-running the cited command did not produce the flag again"}
```

Exits **3** if the run held nothing.

### `runectl flag approve <run_id> [--flag <value>]`

Finalizes a pending candidate: appends a `flag.decision` event — the trace is append-only,
so the judge's original `pending` decision stays visible — and updates `run.json` to
`outcome: solved`, `exit_code: 0`, with `approved_at` set. That timestamp keeps an approved
solve distinguishable from one the judge cleared unattended; `runectl bench` scores them
apart.

`--flag` is required only when a run held more than one candidate. Exits **6** when the run
has no pending candidate, which makes approving twice a no-op rather than a route to a
second solve.

---

## `runectl bench run`

Runs every challenge in a suite through the same path `runectl run` uses, scores each
against its `expected.json`, and reports the solve rate together with D16's progress-waste
ratio. See [`bench/README.md`](../bench/README.md) for the suite itself.

```bash
runectl bench run --suite bench/practice --model claude-sonnet-5 --max-total-cost 1.00
```

| Flag | Default | Meaning |
|---|---|---|
| `--suite <dir>` | `bench/practice` | Directory of challenge directories. |
| `--model <id>` | **required** | As for `runectl run`. |
| `--only <name>` | — | Challenge name or directory name. Repeatable. |
| `--max-cost <usd>` | `0.50`, or `[run] max_cost` from config | Ceiling for one run. `0` disables it. |
| `--max-total-cost <usd>` | `0` (off) | Ceiling for the whole suite. Stops cleanly between challenges and never lets one run overshoot the remainder. |
| `--max-steps`, `--approval`, `--utility-model`, `--api-key`, `--record` | as `runectl run` | Passed through to every run. |
| `--thinking <level>` | `off` | As for `runectl run` (D20). Defaults to `off` here rather than to the configured per-provider default: a suite runs unattended and repeatably, and a reasoning-cost surprise across ten challenges is a worse place to discover a config default than a single run. |
| `--report <path>` | — | Also write the JSON report to a file. |
| `--output <human\|json>` | `human` | `json` prints the report object on stdout. |
| `--dry-run` | off | List what would run and exit. Spends nothing. |

**Exit codes.** `0` normally, including when nothing solved, since that is a result. `1`
when any run finalized a wrong flag: a false flag is the one outcome worse than failing, so
it fails the command. `6` for a malformed or missing suite.

A wrong flag that was held for approval is not a false flag and does not fail the command.
Holding it is the D15 subsystem operating as specified.

The report carries per-case `status` (`solved`, `false_flag`, `candidate`, `unsolved`,
`error`), steps, progress ratio and cost, plus suite totals and `gate_met` — the V1 gate
of 2 solved with 0 false flags.

Note the shape: `runectl bench run`, a subcommand, not the bare `runectl bench` of the D4
command-surface sketch.

---

## Environment variables

| Variable | Effect |
|---|---|
| `RUNECTL_HOME` | Overrides the run store root (default `$XDG_DATA_HOME/runectl`, else `~/.local/share/runectl`) |
| `RUNECTL_CONFIG_HOME` | Overrides the config dir (default `$XDG_CONFIG_HOME/runectl`, else `~/.config/runectl`) |
| `ANTHROPIC_API_KEY` | Anthropic key, second in the resolution order |
| `OPENAI_API_KEY` | OpenAI key, second in the resolution order |
| `GOOGLE_API_KEY` | Google key, second in the resolution order |

`RUNECTL_HOME` keeps experimental or benchmark runs out of the real store:

```bash
RUNECTL_HOME=/tmp/scratch-runs uv run runectl run --model gpt-5-mini --challenge chal.toml
```
