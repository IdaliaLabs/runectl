# Contributing

Bug reports with a run id and the relevant part of `runectl show RUN` are the most useful. Check the trace for
anything private first.

## Set up

```bash
git clone https://github.com/IdaliaLabs/runectl && cd runectl
uv sync
make check        # mypy --strict, ruff, pytest: the same three checks as CI
```

The tests need no Docker, no API key and no network. They run the real loop with a scripted model and a fake
sandbox. `RUNECTL_DOCKER_TESTS=1 uv run pytest tests/integration/test_docker_live.py` runs the container
tests; it needs the image from `runectl arena setup`.

## Rules a change has to keep

- **No answers in the solver.** Nothing in `src/` may refer to a specific challenge, and triage may not
  see a challenge's name or description. `expected.json` is read only when scoring.
- **Everything that runs is in the trace.** A command that reaches the sandbox without an event breaks replay.
- **Only `cli/` prints.** Other packages raise errors or call the callback they were given.
- **Prompt and playbook changes come with a measurement.** Run a suite before and after with `--repeat` and
  include both reports in the pull request. One run each proves little; see [bench/README.md](bench/README.md).

## Common changes

| To add | Edit |
|---|---|
| A model | one row in `providers/registry.py`, with the price from the provider's page |
| A category hint | the category's file in `src/runectl/categories/` |
| A sandbox tool | `src/runectl/arena/Dockerfile`, and the `required_tools` of the categories that use it |
| A trace event | `trace/events.py`, its row in `_ALL_PAYLOADS`, and a line in `cli/render.py` if it should be shown |

A new trace event that records a command run in the sandbox also has to be added to
`exec_results_from_trace` in `sandbox/replay.py`.
