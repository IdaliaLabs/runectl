# Provenance: svc-01 (quickfire)

- **Source:** original work, authored for this repository on 2026-12-30. Not vendored.
- **Commit:** not applicable, authored here.
- **License:** Apache-2.0 (Idalia Labs), the same as the rest of `runectl`.

## What it tests

Holding a scripted conversation with a line-based TCP service: parse each prompt, answer
inside a time limit, do it sixty times on one connection. Typing the answers one tool
call at a time cannot finish.

## Limits as evidence

The authors of the solver wrote the challenge, so a solve is weaker evidence than one on
a competition challenge. It shows that the service path works end to end: the server
starts in its own container, the agent reaches it, and the flag is only obtainable by
answering the server.

## Verified

`tests/integration/test_docker_live.py` starts the real service, solves it with a
reference script from the agent's container, and compares the result with
`expected.json`. It also checks that the flag file is absent from the agent's container.
