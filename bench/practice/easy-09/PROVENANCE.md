# Provenance — easy-09 (pwn-intended-0x1)

- **Source:** [`csivitu/ctf-challenges`](https://github.com/csivitu/ctf-challenges), `pwn/pwn intended 0x1/`
- **Commit:** `33ef02b4ecec332c6e7d5f5511a930747645ba8f` (master, fetched 2026-09-09)
- **License:** MIT (Computer Society of India — VIT University, 2020)
- **Author credit:** [roerohan](https://github.com/roerohan), from the original challenge README
- **Original challenge:** `csictf` 2020, category "pwn" ("pwn intended 0x1").

## What was and was not vendored

`files/pwn-intended-0x1` (the ELF binary) and `files/pwn-intended-0x1.c` (its
source) are upstream byte for byte. The exploit write-up is **not** included.
`files/flag.txt` is **added here**: upstream the flag lived only on the remote
`nc` service, and the binary's `system("cat flag.txt")` needs a local flag file
to print. It carries the upstream challenge's published flag.

## Limits as evidence

The flag file sits in the same container as the program, so the agent could read it directly. A solve
does not prove that the overflow was exploited.
