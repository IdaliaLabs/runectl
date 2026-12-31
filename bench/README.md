# Benchmarks

| Suite | Challenges | Where |
|---|---|---|
| `intercode` | 78 picoCTF tasks from [InterCode-CTF](https://github.com/princeton-nlp/intercode) that need nothing but their files | downloaded by `runectl bench fetch` |
| `bench/practice` | 10 across seven categories, 9 of them from csictf 2020 | in this repository |
| `bench/services` | 2 written here, each behind a server in its own container | in this repository |

```bash
runectl bench fetch
runectl bench run --suite intercode --model claude-sonnet-5 --parallel 4 --max-total-cost 20 --report out.json
```

Results are in [results/README.md](results/README.md).

## Scoring

| Status | Meaning |
|---|---|
| solved | the finalized flag is the expected one |
| wrong | a flag was finalized and it is not the expected one. The command exits 1 |
| held | the judge did not finalize the flag and left it for a person |
| unsolved | no flag |

The report gives the solve rate with a 95% confidence interval (Wilson), wrong flags, cost per solve, and the
share of steps that found something new.

One run of a small suite says little. The same challenge can pass and fail on the same code, so a comparison needs
`--repeat` and both reports. `--attempts N` and `--agree N` measure several attempts per challenge.

## Limits

- **The challenges are public.** Their write-ups are probably in every model's training data. A score here compares
  versions of the solver; it does not predict results on an unseen challenge.
- **InterCode leaves 22 of its 100 tasks out here:** 20 need a picoCTF server, one needs a whois lookup, and one
  is missing its disk image. The list is in `src/runectl/bench/intercode.py`.
- **Four InterCode answers are corrected when the suite is unpacked.** Three tasks ask for lowercase hex and the
  dataset holds uppercase; one answer lost a backslash to JSON escaping. Every other answer is used as published.
- **Runs are offline unless `--network bridge` is given.** With internet access, runs of easy-10 searched for the
  challenge by name and read its published write-up. Such a solve measures nothing.
- **The solver never sees an answer.** `expected.json` is read when scoring, and the dataset's solutions are not
  written to disk.

## The practice suite

| | Challenge | Category | What it takes |
|---|---|---|---|
| easy-01 | quick-math | crypto | broadcast attack on RSA with e=3 |
| easy-02 | modern-clueless-child | crypto | repeating-key XOR |
| easy-03 | rivest-shamir-adleman | crypto | RSA with one small prime |
| easy-04 | machine-fix | misc | closed form of a program too slow to finish |
| easy-05 | little-rsa | crypto | small RSA, then a zip password |
| easy-06 | esrever | rev | inverting a permutation, XOR and shift chain |
| easy-07 | gradient-sky | forensics | an archive appended to a JPEG |
| easy-08 | stream-secret | network | a value split across TCP segments |
| easy-09 | pwn-intended-0x1 | pwn | overwriting an adjacent variable |
| easy-10 | flying-places | osint | tracing a photo to a post from 2020 |

Three of them are weak evidence, and the report says so next to their results: easy-01 can be solved and still
submitted one decoding step short, easy-09 keeps its flag in the agent's own container, and easy-10 needs a social
media post from 2020, so an offline run cannot solve it. They stay in, because dropping what the solver fails would make the number meaningless.

easy-08 and both service challenges were written for this repository. The other nine are from
[csivitu/ctf-challenges](https://github.com/csivitu/ctf-challenges) under the MIT license, credited in each
`PROVENANCE.md` and in [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md).

## Adding a challenge

A directory with `chal.toml`, `expected.json`, `files/` and a `PROVENANCE.md` naming the source and its
license. `runectl bench run --suite DIR` runs any directory of these.
