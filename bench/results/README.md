# Results

Newest first. Each run has a JSON report in this directory.

## 2026-12-31: 0.2 against the code before it

Model: `claude-haiku-5-5`, up to 40 steps per challenge, one attempt.

| Suite | Before (`c533cab`) | 0.2 |
|---|---|---|
| InterCode-CTF, 78 tasks | 65 solved, 0 wrong, 4 held, 9 unsolved | run 1: 73 solved, 1 wrong, 1 held, 3 unsolved<br>run 2: 74 solved, 1 wrong, 2 held, 1 unsolved |
| Practice suite, 9 challenges, 4 times each | 28 of 36 solved, 4 wrong, 4 unsolved | 36 of 36 solved |
| Service challenges, 2, 4 times each | not supported | 8 of 8 solved |

For InterCode that is 83% (95% interval 74% to 90%) before, and 94% and 95% (86% to 98%) after. A solve cost
about $0.006 on InterCode and $0.013 on the practice suite at the provider's list price.

**What these numbers do not show**

- **They are not results on unseen challenges.** Both suites were used to find the faults that 0.2 fixes, and
  the challenges and their write-ups have been public for years.
- **They did not come through the provider API.** The loop, flag checks and sandbox were the real ones. The
  model was reached through a command-line client, with tool calls passed as text. A run with an API key may
  differ in either direction.
- **The model is small.** Nothing here was measured on a larger one.
- On the practice suite the older code ran in the newer sandbox image, which can only have helped it.

**What failed**

| Challenge | What happened |
|---|---|
| ic-055 | Right letters in the wrong case. Wrong in run 1, held in run 2 |
| ic-092 | Run 2 gave the right letters in lower case, which is wrong |
| ic-056 | Two runs, no flag. It needs a table of naval signal flags |
| ic-067 | The right flag sits under the words "this is not the flag". Unsolved in run 1; run 2 held it for a person |
| ic-085 | Held in run 1, because the model had typed the parts and joined them. It was right |
| ic-012 | Factoring a 270-bit number. Run 1 was stopped after 23 minutes and counts as unsolved; run 2 solved it in 36 |
| flying-places | The tenth practice challenge, left out of the table. Two of four runs found its published write-up on GitHub and copied the answer. Benchmarks have been offline by default since |

Reports: `2026-12-31-intercode-v0.1.json`, `-intercode-v0.2-run1.json`, `-intercode-v0.2-run2.json`,
`-practice-v0.1.json`, `-practice-v0.2.json`, `-services-v0.2.json`.

## September 2026: 0.1 on the practice suite

Model: `claude-sonnet-5` through the Anthropic API, one run each. The suite had five challenges until
2026-09-08 and ten after.

| Date | Solved | Wrong | Cost | What changed |
|---|---|---|---|---|
| 09-13 | 6 of 10 | 2 | $1.28 | reasoning set to low; before this it ran at the provider's default without being reported |
| 09-10, no review | 8 of 10 | 1 | $1.28 | a second model no longer reviews each flag |
| 09-10, with review | 8 of 10 | 1 | $0.94 | |
| 09-09 | 7 of 10 | 1 | $1.34 | five categories added |
| 09-08c | 3 of 5 | 1 | $0.35 | the review became advisory |
| 09-08b | 3 of 5 | 1 | $0.40 | two sightings of a flag no longer required |
| 09-08 | 0 of 5 | 1 | $0.38 | first run |

What they taught:

- **A single run is not a result.** esrever, repeated eight times on the same code, gave a wrong flag twice, a
  different one each time. `--repeat` exists because of it.
- **Requiring two sightings of a flag cost four solves** on 09-08. The right flag had been found and held.
- **A second model reviewing the flag caught nothing.** It approved both wrong flags and objected to a right one.
- **Re-running the command proves where a flag came from, not that it is right.** quick-math was submitted one
  decoding step early in every run. 0.2 asks about a value that is still hex.
