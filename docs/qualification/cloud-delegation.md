# Cloud node delegation · laboratory evidence

**Restricted experiment only. General activation remains blocked.** The
operator approved the [ADR 0093](../adr/0093-agent-delegation.md) trial,
including a lab-only capability exception. This does not accept the ADR
for production. The controlling contract is Cloud agent/engine-interface.md,
checked against Cloud main at a8f4c96e3b3f128ee8356a291f30dc4d3fedd3bf.
See also Cloud ADR 0008 and the agent README, session, engine and work code.

## Contract matrix

Met applies only to a dedicated trust domain in the tested configuration.
Engine paths are relative to crates/engine/src. Guest cases refer to
[guest.py](../../validation/cloud-agent/guest.py). See the
[installation and repeat procedure](../../validation/cloud-agent/README.md).

| Item | Status | Implementation and evidence |
|---|---|---|
| 1. Root delegation | Partial | hub.rs load and delegation.rs File. Guest missing-policy start failed. UID 990 could neither open the file for writing nor use policy administration. The example capacity of 20 is unsupported. |
| 2. Second socket | Met | delegation.rs bind and exchange, client/src/lib.rs client_pid. Guest UID 990 connected, 991 and root were refused on the delegated endpoint, 990 could not reach the operator endpoint. |
| 3. Capability | Partial | delegation.rs exchange and main.rs serve. Real agent negotiated compose-delegation:1 only in the explicit cloud-lab experiment. No normal-build rollout. |
| 4. Closed operations | Met | delegation.rs exchange. Agent connected, pulled, queried status and catalog, started and drained revisions. Guest policy mutation denied. |
| 5. Closed model | Partial | delegation.rs model, oci_project.rs, store.rs. Guest refused CPU, memory, PID, command, root user and mount mutations. Only a restricted subset of agent inputs works. |
| 6. Own projects and complete catalog | Met in dedicated scope | main.rs cloud.scope, delegation.rs catalog. Empty then one active project after each transition. Operator-name query denied. Fresh state is mandatory and the operator cannot create projects here. No mixed ledger or cross-tenant claim. |
| 7. Request keys | Partial | project.rs receipt, oci_project.rs admission, store.rs public. Guest crash case saw one generation, one invocation and one manifest fetch. Same key returned failed, changed CPU returned conflict. Other crash boundaries remain open. |
| 8. Registry by digest | Partial | store.rs and ../prepare.py source. Unprivileged worker fetched two HTTPS manifests and blobs. Guest denied a different repo. ../test_prepare.py tested redirect, mismatch and tag refusal. Only anonymous TLS with an operator CA. |
| 9. Capacity and GC | Partial | oci_project.rs admission counts non-down projects. A/B overlap allowed under max_workloads 2. Fixed eight-image inventory, no delegated reclamation or full-capacity race test. |
| 10. Cold return | Partial | site_boot.rs reviewed and resume_hosted. Guest return saw one catalog entry and A over HTTP without agent, registry or control. Multiple active or ambiguous projects cannot automatically resume. Catalog lists names only. No interrupted-boot ps/catalog parity test. |
| 11. Live replacement or revocation | Missing | hub.rs current rejects stale bytes, including down. No live rotation or drain test. |
| 12. Port continuity | Missing | main.rs controller lifetime. Crash test measured receipts, not persistent connections. No guarantee or continuity test. |

## Evidence · 2027-01-01

Engine ab43a2834188bd43a2fcf47e026498054506d840, Linux amd64 release
with cloud-lab, SHA-256
`bb19ff4775c77a5ffb65980544d65b25e14e38fc2f1a6305ccbf649c64b49756`.
Unmodified agent binary SHA-256
`254e7441d99efff98552bd5dcb110675cf7d1f3bd5d954c1a25abd99ff151f24`.
Formatting and 20 preparation tests passed. No full Rust suite claim.
The agent and engine were real. The control was the Cloud simulator with
a local driver. The HTTPS registry was a disposable fixture. No production
control, credentials, enrollment or external network. One Paçoca VM,
1 vCPU, 768 MiB RAM, existing 3 GiB disk. No reformat. Guest off and media
restored after testing. Lowest observed free host memory in the final
rollout was 4,823 MiB.

| Manifest under registry.example/acme/site | SHA-256 |
|---|---|
| A | 885cc67a72eb2f8812b91a520584a3073fc25d7404ea02957b0170706d247536 |
| B | 7f4150e2160049346291f93a6a434974dbeefb0762f0be57a893aa87867861f1 |

The driver reported three successful deployments. Independent loopback
HTTP reads returned a-static, b-static and a-static. Rollback used the
prior version in a new deployment. Two manifest requests total. The site
survived agent termination. After a hard virtual power cycle the boot
harness reinstalled the persisted delegation, started the unit and checked
HTTP and the catalog. This does not prove unattended OS provisioning.

In a separate run, the observer read a committed starting record, killed
the agent then the controller main process and restarted the controller.
The repeated operation failed without a new invocation. The changed
payload conflicted. The agent restarted with the same journal. After
five seconds the database still had one original up record and one
attempt. The success-only test control can terminate on this deliberate
failure. This is a failed deployment with bounded replay evidence, not
successful automatic convergence. Separate kills on either side of each
commit, sustained reconnection and lost replies remain unqualified.

An early cold return rejected mismatched persisted policy bytes. The
installer now flushes the policy and synchronizes the filesystem before
starting the controller. Two later cold returns passed. An earlier crash
run also repeated registry reads. The final build checks the local tree
and immutable digest before returning a cache hit.

## Contract changes still needed

* Align validation before scheduling. Use a dedicated non-root agent UID
  from 100 through 59999, workload UID 65532, 50–1000 millicores, 16–256 MiB,
  exactly 64 tasks, unprivileged target and loopback ports, and a single
  static /site entrypoint. The native environment allows up to 16 entries,
  256 bytes per assignment and 1024 serialized bytes. Reject PATH, LD_
  variables, substitution and control characters. Agree on key suffix
  space within 64 bytes. Test both model and transport boundaries.
* Define canonical HTTPS registry names without explicit ports for this
  slice, separate credential and token authority, and CA lifecycle.
  Keep credentials outside both the agent and workloads.
* Define a verifiable placement authority. Project hashes alone convey
  no tenant proof. Do not mix customers. Retain the
  [hosted-site limits](hosted-sites.md).
* Agree on drain-only negotiation and UID rotation before revocation.
  The agent currently advertises start and stop together. Separate
  emergency cutoff from planned drain. Resolve image reclamation,
  multi-project recovery, explicit uncertainty reporting and port
  ownership before broadening the capability.
