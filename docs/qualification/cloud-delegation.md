# Cloud node delegation · pre-implementation review

**Blocked.** Skifflet baseline `d1af58e`. The controlling document is
`agent/engine-interface.md` at Cloud
`cc7abaee04bc7ed2db0f8e1831192c0e1d2f86bf`. Reviewed Cloud ADR 0008,
agent README, configuration, session, work, engine client, mock engine
and service validation. [ADR 0093](../adr/0093-agent-delegation.md)
is a proposal. No delegated operation has been qualified.

## Contract matrix

Paths below are relative to `crates/`. Partial means an existing
primitive can be reused. Existing tests concern the original profile.
Cases in the last column are required real-system checks, still pending.

| Item | Status | Evidence at baseline | Required check |
| --- | --- | --- | --- |
| 1. Operator file | Missing | engine/src/hub/site.rs:6–15 accepts a fixed site only | Load the exact file, refuse missing, replaced, symlinked and writable files and attempts to edit via API |
| 2. Second socket | Partial | client/src/lib.rs:216–242 checks kernel UID. engine/src/main.rs:396 authenticates root | Cross-connect root, agent and unrelated UID to both sockets |
| 3. Capability | Missing | engine/src/main.rs:93–120 initializes the operator session | Verify agent abilities with absent, valid and revoked grants |
| 4. Closed operations | Partial | engine/src/hub/site.rs:85–104 allows additional operations | Deny admin, jobs, logs, exec, unexpected fields and unknown operations |
| 5. Exact model | Partial | engine/src/hub/site.rs:44–80 fixes one model. client/src/compose.rs:425–488 validates broader Compose | Submit actual agent model, vary each field and limit, reject extra privileges and alternate encodings |
| 6. Ownership and complete catalog | Missing | engine/src/catalog.rs:8–43 filters by local grants with a bounded query | Colliding operator name and ticket, held project, more than two projects and no partial success |
| 7. Request keys | Partial | engine/src/oci_project.rs:565–580 uses existing receipts | Lose replies and kill agent and engine separately before and after commit. Verify one effect across reconnect and scope isolation |
| 8. Registry | Missing | engine/src/hub.rs:91–95 and engine/prepare.py:159–199 assume the public source | Pull two authorized manifests, reject wrong repo, digest, redirects and credential disclosure |
| 9. Capacity and reclamation | Missing | engine/src/oci_project.rs:637 limits projects and members. engine/src/oci.rs:67 limits images | Fill declared capacity, race the last slot, remove only unused images, keep recovery references |
| 10. Reboot | Partial | engine/src/site_boot.rs:66 and engine/src/main.rs:454–461 cover a fixed profile | Cold boot offline without agent, retain running deployments, leave uncertain ones held in both views |
| 11. Replacement and revocation | Missing | engine/src/hub.rs loads local policy and verifies freshness | Rotate during pull and up, prohibit new work, preserve authorized down |
| 12. Port continuity | Missing | engine/src/main.rs:444 onward and ADR 0069 describe controller lifetime | Probe existing connections and fresh traffic continuously across engine death |

Relevant existing negative tests include `strict_schema` and
`reject_lengths_and_truncation` in client/src/lib.rs,
`reject_cross_project_access_and_mutations_at_the_controller` in
engine/src/hub/site.rs and
`stops_partial_deployments_and_ambiguous_ownership_hold` in
engine/src/site_boot.rs. They do not exercise the Cloud agent.

## Contract changes for review

- Cloud contracts/src/api.rs:54–84 accepts ports starting at 1, up to
  100 environment entries and 4096 characters per value. The engine
  requires targets from 1024, up to 16 entries, 256 bytes per assignment,
  1024 serialized bytes and no control characters or dollar substitution.
  The native request ceiling is 33,792 bytes. Agree on a shared validated
  subset before scheduling. Keep the current 256 MiB, 1000 millicore
  ceiling and require a PID allowance sufficient for the fixed 64 tasks.
- Repository matching must bind registry authority and exact path.
  Cloud accepts a registry port. The current Compose parser excludes
  colons in repository names. Define canonical HTTPS names and a trusted
  credential source. Refuse unsupported names without rewriting them.
- Cloud agent/src/session.rs:98–107 advertises start and stop together.
  agent/src/engine.rs requires delegation even for status and down.
  Specify a separate drain state and which UID may use it. Never
  silently transfer ownership on UID change.
- agent/src/work.rs uses the assignment ID and an undo suffix.
  Reserve suffix space within the 64-byte key limit and reject
  collisions. Preserve the model hash before adding the session
  policy fingerprint. A complete catalog must fit the agent's
  65,536-byte reply limit or fail closed.
- Decide who attests that every delegated repository and allocation
  belongs to one allowed placement. The agent hashes an allocation
  ID into a project name. This carries no tenant proof.

## Installation and acceptance

There is no supported installation or activation command yet. Do not
point an agent at the operator socket, run it as root, or turn the
example into a general policy. The proposed activation sequence is
operator provisioning, root-owned validation, isolated state and socket,
then capability advertisement after the full first-deployment gate.
Test publish, side-by-side update, failed health, rollback and snapshot
with the actual agent in a disposable guest before packaging. Retain
the [hosted-site limits](hosted-sites.md).
