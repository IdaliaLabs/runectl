# Provenance: svc-02 (next-draw)

- **Source:** original work, authored for this repository on 2026-12-30. Not vendored.
- **Commit:** not applicable, authored here.
- **License:** Apache-2.0 (Idalia Labs), the same as the rest of `runectl`.

## What it tests

Recovering the two unknown parameters of a linear congruential generator from three
consecutive outputs, then predicting the next ones on the same connection. The source is
given to the agent without the flag; the parameters differ on every connection.

## Limits as evidence

The authors of the solver wrote the challenge, so a solve is weaker evidence than one on
a competition challenge. It shows that the service path works end to end: the server
starts in its own container, the agent reaches it, and the flag is only obtainable by
answering the server.

## Verified

`tests/integration/test_docker_live.py` starts the real service, solves it with a
reference script from the agent's container, and compares the result with
`expected.json`. It also checks that the flag file is absent from the agent's container.
