# Provenance — easy-02 (modern-clueless-child)

- **Source:** [`csivitu/ctf-challenges`](https://github.com/csivitu/ctf-challenges), `crypto/Modern Clueless Child/README.md`
- **Commit:** `33ef02b4ecec332c6e7d5f5511a930747645ba8f` (master, fetched 2026-09-07)
- **License:** MIT (Computer Society of India — VIT University, 2020)
- **Author credit:** [SrishtiGohain](https://github.com/SrishtiGohain), from the original challenge README
- **Original challenge:** `csictf` 2020, category "crypto" ("Modern Clueless Child") —
  repeating-key XOR over a hex ciphertext, with a decoy character inserted at
  regular intervals that must be stripped first.

## What was and was not vendored

`chal.toml`'s `description` reproduces **only** the README's "Sources" block —
the flavour text, the ciphertext, and the key — which is what a competitor saw.

The upstream README also contains a full exploit walkthrough that names the
obfuscation character and explains the byte-level derivation. That is
deliberately **not** vendored. Including it would put an answer key inside the
challenge data, which is the same failure D10 forbids in solver code: the run
would measure reading comprehension rather than solving ability.

`expected.json` carries the known-correct flag for scoring only and is never
read by any solver code path.

## Why this challenge

The correct answer is readable English, so a solver can tell a finished decryption from an unfinished
one. easy-01 lacks that property.
