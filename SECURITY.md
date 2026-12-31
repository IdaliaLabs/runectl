# Security

`runectl` runs shell commands written by a language model against files written by strangers. This page says
what contains them and what does not.

## Reporting a vulnerability

Use a [private advisory](https://github.com/IdaliaLabs/runectl/security/advisories/new) or write to
hello@idalia.dev. Please do not open a public issue before there is a fix. This is a small project; expect a first
answer within a few days.

In scope: escaping the sandbox, secrets reaching a trace or export, model-written code running outside the
container, access to the local page from another site or machine. Out of scope: damage inside a container, and wrong
flags.

## The sandbox

Every attempt runs in its own container, removed when the attempt ends.

| Applied | |
|---|---|
| User | non-root; the run stops if the image starts as root |
| Privileges | all capabilities dropped, `no-new-privileges`, no devices or sockets |
| Limits | 2 GB of memory, 2 CPUs, 512 processes |
| Files | copied in; the host is never mounted |
| Network | off for `crypto` and `misc` unless the challenge names a remote host; on for the rest. `--network none` forces it off |
| Challenge servers | a separate container on a private network, with files the agent cannot read |

**It is Docker, not a virtual machine.** It does not hold against a kernel exploit, and there is no filter on
outgoing traffic when the network is on: a container can reach whatever the host can, including the local network. Run
malware and anything from an untrusted source inside a VM.

## Keys

Keys come from the command line, the environment, the system keyring or a file only the owner can read, in that
order. They are never passed to a container. Strings that look like provider keys are removed from traces before they
are written; that catches known formats only, and does not apply to `--record` cassettes.

## The local page

`runectl ui` listens on 127.0.0.1. Requests need a random token from the printed address, and unexpected
`Host` and `Origin` headers are refused. Trace content is shown as text under a content security policy
that allows no outside connections.

## Sharing runs

A trace or an export contains the challenge text, every command and all output. Paths on the host are removed from
an export. Flags and anything a command printed are not.
