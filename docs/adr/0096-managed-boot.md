# ADR 0096 · Repeat delegated recovery across host boots

**Status** Proposed · **Date** 2027-01-01

## Context

ADR 0086 spends the original invocation once and requires a single live
project. ADR 0094 admits multiple projects. The node must recover them
without the agent, registry or control plane.

## Decision under review

Keep once unchanged. Opt in with managed:VM_UUID:DISK_UUID on a fresh
delegated scope only. Preserve the device, directory, policy and engine
binding. Never infer a manual stop from host shutdown. Persist the desired
generation across a clean shutdown and require evidence of ownership.
Validate each generation independently against its admission, prior owner,
verified cache and port. Transfer ownership transactionally at most once
per generation and boot. A failure of the global identity check blocks
the engine. A local failure holds only the affected project.

Expose recovering, running and recovery_hold in delegated ps. Include
a stable reason_code on a hold. Keep held projects visible and charged.
During recovery, return conflict with code recovering for both up and
down before receipt replay. Bound each recovery to 30 seconds from its
start. On timeout withdraw routing and hold for review. A hold rejects
up with code recovery_hold. Allow authenticated matching down, persist
the stop before cleanup and confirm only after verifying absence and
releasing the reservation. On uncertain ownership never claim success.
Publish again under a fresh project identifier. No resume command.
Use capacity_exhausted and operation_in_progress for their respective
conflicts. Preserve denied for policy violations and keep reason readable.

Count only confirmed service failures, once per invocation. Persist the
streak across boots and hold after three consecutive failures. Reset
after five minutes of continuous observed readiness. Neither a boot ID
change nor an interrupted observation counts as a service failure.
Ambiguous or incomplete transitions can still require review.

## Validation and consequences

Use temporary ledgers and synthetic inputs first. Before operational use
require a separate approved guest trial with at least two independent
projects, two consecutive clean reboots and abrupt cuts before five
minutes. Check independent recovery, exact port and digest, a manual
down, repeated failure, duplicate requests, an interrupted transfer,
unavailable images, invalid identity, timeout, and held teardown.
Keep the agent and registry offline during recovery. Reconsider if the
engine cannot prove single ownership or observe shutdown ordering.

## Consumer contract

The agent must treat recovering as transitional, poll ps on recovery
conflicts and surface recovery_hold with reason_code. An accepted pending
down is not proof of absence. Wait for down before assigning a fresh ID.
Do not assume a legacy agent understands these states. Test both sides
before opting a node into managed mode. Never edit the binding of an
existing once ledger in place.
