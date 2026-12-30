# ADR 0060 · List one native project with the original Docker CLI

**Status** Proposed · **Date** 2026-12-30

## Context

The [native comparison](0059-compose-reference-trial.md) and the
[original-client suite](0038-docker-conformance.md) answer different
questions. Start [the optional adapter](0030-docker-engine-api.md)
with the Linux amd64 Docker CLI 29.9.3 and the
[Engine 1.56 list contract](https://docs.docker.com/reference/api/engine/version/v1.56/).
The operator still owns every lifecycle change through the native API.

## Decision under review

Run a separate, unprivileged Rust process for HTTP on a private Unix
socket. Keep it disabled by default. Give the CLI an isolated config
and an explicit context. Never modify another context or socket.
Use a single local reader principal for the CLI and adapter. Check the
kernel peer UID on both hops. The controller grants this UID a bounded,
one-way projection of one explicitly selected project. No caller-supplied
identity, project name or operation crosses that boundary. The adapter
verifies the controller peer. A multi-user relay needs a separate design.

Keep HTTP parsing outside the controller. Accept a bounded request,
close after one reply and fail unsupported routes, versions, query
options, filters and mutations explicitly. Provide ping, version and
container list only. Do not accept registry credentials. Do not start
a Docker daemon or fall back to one. Protect the ledger, native socket,
runtime directories and service manager from the reader.

Use the native container generation to derive a stable full Docker ID.
Keep creation time across retries, stop, start and restart. A replacement
gets a fresh identity. Show current members only, including stopped ones
with all requested, and drop removed generations. Use service names and
project labels. Omit arguments, environment values, mounts and private
paths. Accept only the reviewed no-publication profile. Fail closed
when the controller or a consistent inventory is unavailable.

## Alternatives and consequences

A shell alias cannot exercise negotiation or Docker formatting. Giving
the adapter the operator socket would expose mutation authority. A
separate read model adds a socket and explicit mapping rules, but requires
no database replica and cannot accept write commands. The reader may
access its own scoped projection directly. This is a privileged grant.

## Validation and rejection criteria

On the Docker-free guest use at most two unprivileged offline services
from a verified local image, each limited to one CPU, 256 MiB and 64
tasks. Use disposable state, no real secrets, published ports, shared
folders, firewall changes or reboot. Check empty, running and stopped
lists, filters, full IDs, replacement, adapter absence, denied peers,
malformed requests and unsupported operations. Check native state after
denial and unchanged default context. Reject stale success, leaked data,
unexpected authority, fabricated capabilities and identity drift.

## Outcome

Two [Linux 0.22.0-dev.1 trial runs](../../validation/v0220/README.md)
verified scoped listings with the original client. The adapter rejected
size accounting and writes. Full Engine API support, Compose against the
adapter, Desktop and macOS remain separate qualifications.
