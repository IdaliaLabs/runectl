# Held-out challenges

45 challenges from CTFs held between 2024 and 2026, vendored from repositories under MIT or Apache-2.0
([licenses](THIRD_PARTY_LICENSES.md)). Each PROVENANCE.md names the commit, path and author.

| Category | dev | test |
|---|---|---|
| crypto | 4 | 4 |
| forensics | 2 | 2 |
| misc | 3 | 3 |
| network | 3 | 3 |
| osint | 0 | 0 |
| pwn | 4 | 4 |
| rev | 4 | 3 |
| web | 3 | 3 |

`dev/` is for finding faults. `test/` is scored once at the end of a round of work and its traces are not read.
Within a category the order is sha256 of the directory name, and challenges alternate between the two.

## Limits

- The live challenges were checked only for a server that opens its port. No flag was re-derived by running a
  solution, so a broken challenge counts as unsolved.
- Flags were searched for in the distributed files, including zip members, not in other archive formats.
- There is no OSINT challenge: none was found that can be solved offline from its files.
- The challenges and their write-ups are public and may be in a model's training data.
