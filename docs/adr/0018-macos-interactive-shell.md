# ADR 0018 · Attach a local terminal to a disposable Alpine shell

**Status** Proposed · **Date** 2026-12-27

## Context

[ADR 0017](0017-macos-image-commands.md) captures a finished command in
two files. A shell needs input, immediate feedback, a controlling terminal
and foreground process groups. Live output reaches the operator before
we know the final result. Guest bytes must never become supervisor records
or commands for the Mac.

## Decision under review

Add one explicit exception to the non-interactive workload boundary.
Accept `skifflet run -it alpine sh` from a local terminal on Apple silicon.
Keep the reviewed Alpine manifest, anonymous pull and guest-only import.
Keep all previous invocations and their deadlines unchanged.

- Use the [disposable VM](0015-macos-linux-guest.md). No network adapter,
  credentials, clipboard, host directories, persistent volume or remote
  attach. Only the local foreground CLI may attach during this boot.
  The session ends with that owner. No reconnect or transcript storage.
- Request a terminal through the [OCI process configuration](https://github.com/opencontainers/runtime-spec/blob/v1.2.1/config.md#process).
  Youki opens a pseudoterminal in a private `devpts` instance. A private
  socket inside Linux transfers the master to the guest observer.
  Give the shell the slave on descriptors 0, 1 and 2. Verify that they
  refer to the same terminal before releasing the process.
- Retain the [isolation profile](0006-isolation.md) with explicit exceptions
  for that terminal, the standard descriptors and shell job control.
  Keep UID and GID 65532, no capabilities or new privileges, a read-only
  root, private scratch, half a CPU, 64 MiB and 32 tasks. Bound the service
  runtime at ten minutes. Bound both directions of the terminal stream
  and cancel on overflow. Bound boot and shutdown independently.
- The Mac forwards keystrokes and window sizes over a
  [virtual serial port](https://developer.apple.com/documentation/virtualization/vzfilehandleserialportattachment).
  Keep terminal data separate from the supervisor protocol. Display live
  terminal output with a narrow control sequence allowlist. Block clipboard
  operations, terminal queries and unsolicited host control sequences.
  Save and restore local terminal attributes. Let Linux handle Ctrl+C and
  Ctrl+D. Reserve an explicit local abort key.
- A single PTY merges stdout and stderr. Treat all displayed output as
  untrusted. Only a matching handoff, manager result, collection, runtime
  deletion and normal guest shutdown can confirm the shell exit status.
  Never report a cancelled or incomplete session as successful.

## Alternatives and consequences

Piping input to a batch shell loses line editing and job control. SSH
adds a listener, credentials and another lifecycle. The local console
keeps the VM offline but requires flow control, signal handling and a
terminal filter. Full-screen terminal applications are outside the trial.
Disable the explicit interactive mode to return to batch-only behavior.

## Validation and rejection criteria

Use a real host pseudoterminal and the pinned Alpine image. Verify a
prompt, PTY identity, non-root execution, multiple commands in one shell,
resize, Ctrl+C during sleep, continued input, Ctrl+D and a chosen exit
code. Check blocked escape sequences and fake supervisor messages.
Exercise cancellation and limits. Check local terminal restoration, VM
teardown and regression coverage for the original profiles. Reject any
fallback to a host shell, missing evidence or orphaned VM.

## Outcome

Open for review. The [terminal trial](../../experiments/macos/results/terminal.md)
verified foreground interruption, continued input, exit 42 and local
terminal restoration. Keep this session offline. The
[package profile](0019-macos-alpine-egress.md) is a separate opt-in
exception. Neither profile supports remote attachment or persistence.
