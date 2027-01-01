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
| 1. Root delegation | Partial | hub.rs load and delegation.rs File. Guest missing-policy start failed. UID 990 could neither open the file for writing nor use policy administration. The current budget accepts up to 20 with sufficient ports. Three were exercised. |
| 2. Second socket | Met | delegation.rs bind and exchange, client/src/lib.rs client_pid. The assigned UID connected, a separate test UID and root were refused on the delegated endpoint, and the agent could not reach the operator endpoint. See the ADR 0095 socket checks below. |
| 3. Capability | Partial | delegation.rs exchange and main.rs serve. Real agent negotiated compose-delegation:1 only in the explicit cloud-lab experiment. No normal-build rollout. |
| 4. Closed operations | Met | delegation.rs exchange. Agent connected, pulled, queried status and catalog, started and drained revisions. Guest policy mutation denied. |
| 5. Closed model | Partial | delegation.rs model, oci_project.rs, store.rs. Guest refused CPU, memory, PID, command, root user and mount mutations. Only a restricted subset of agent inputs works. |
| 6. Own projects and complete catalog | Met in dedicated scope | main.rs cloud.scope, delegation.rs catalog. Empty then one active project after each transition. Operator-name query denied. Fresh state is mandatory and the operator cannot create projects here. No mixed ledger or cross-tenant claim. |
| 7. Request keys | Partial | project.rs receipt, oci_project.rs admission, store.rs public. Guest crash case saw one generation, one invocation and one manifest fetch. Same key returned failed, changed CPU returned conflict. Other crash boundaries remain open. |
| 8. Registry by digest | Partial | store.rs and ../prepare.py source. Unprivileged worker fetched two HTTPS manifests and blobs. Guest denied a different repo. ../test_prepare.py tested redirect, mismatch and tag refusal. Anonymous or operator-provisioned bearer mode. See the ADR 0095 tests below. No token issuer discovery. |
| 9. Capacity and GC | Partial | oci_project.rs admission counts non-down projects. ADR 0094 adds pressure collection in store.rs and recyclable slots in hub.rs. See [capacity evidence](#delegated-capacity--adr-0094). Full-scale admission races remain untested. |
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
  emergency cutoff from planned drain. Qualify crash recovery during reclamation,
  multi-project recovery, explicit uncertainty reporting and port
  ownership before broadening the capability.

## Delegated capacity · ADR 0094

The [capacity experiment](../adr/0094-delegated-capacity.md) uses engine
76c32c260435b9ad9151b7aeb21ef3f941b6d9ce, release Linux amd64 with
cloud-lab, and unmodified Cloud agent 667b2fbd06e008d7a66a59baf6647a9636f40735.
The Cloud contract file is unchanged. The new edge option was absent.
Only the test control and HTTPS registry were fixtures. See the
[repeat procedure](../../validation/cloud-agent/README.md#delegated-capacity-trial-adr-0094)
and [guest assertions](../../validation/cloud-agent/capacity.py).

The operator selects N from 1 through 20 with at least N loopback ports.
The inventory admits 2N + 1 distinct images. It protects live and held
references, unclean attempts, the latest successful pull in this
controller and the last N down generations in admission order across
the scope. This window cannot guarantee a rollback for each application.
A deployment overlapping its predecessor needs another workload slot.
The agent cannot request deletion. Outside the lab profile the original
inventory limit remains eight.

Collection runs before a new pull at capacity. A failed replacement can
therefore leave fewer cached images. A crash after renaming a retired
directory may leave hidden storage for operator cleanup. Entry counts do
not bound disk bytes or ledger history. Do not reduce a budget by replacing
an existing delegation. Existing state remains tied to its exact policy
and binary. Use a fresh scope for this qualification.

### Observed results · 2027-01-01

One Paçoca amd64 guest, one vCPU, 768 MiB RAM, existing 3 GiB disk,
new scope, no external route. Three slots, four loopback ports. Each
synthetic site ran under UID 65532 with 250 millicores, 64 MiB and
64 tasks. The lowest observed host reserve in the final run was
5,044 MiB. The VM was stopped and the original media restored.

| Check | Observed result |
|---|---|
| Agent rollout | All eleven deployments A through J then I succeeded. HTTP body and catalog checked after each. |
| Inventory | Resident counts 1, 2, 3, 4, 5, 6, 7, 7, 7, 7, 7. Ten manifest fetches including rollback. |
| Last slot | Direct delegated probes after the agent stopped brought the total to three. Fourth returned conflict with 13 attempts unchanged. |
| Reuse | Down freed a slot. Resubmitting the refused start succeeded and replay kept 14 attempts. |
| Active image | Requesting evicted A preserved active D, I and J. E was retired, seven directories remained, all three HTTP checks passed again. |
| Regression tests | 12 targeted Rust tests in the guest passed, 78 filtered out. All 20 preparation tests passed on the build host. |

The controller stayed up throughout the rollout. The final driver
disconnect was intentional. The capacity probes used the delegated
socket directly under UID 990. This does not establish simultaneous
last-slot races, 20-site operation, recovery from power loss during
retirement or continuous availability between observations.

SHA-256 of the final guest binaries

* Engine `44612497d776d6fdebb1908c0a8b9a37b1e350d8cfdf578602ce5095b94475b4`
* Agent `74275bef0e7da361f6108becf3760236042f1610ef0147256817cec53cd715f5`

## Private registry and socket · ADR 0095

The current Cloud contract at 424b6830b575ec4dc0c60ce751a895105cc53f4e
also requires creation of the runtime directory on every boot and a
machine-assigned account. The [unit](../../validation/cloud-agent/controller.service.in)
uses ExecStartPre and the controller verifies the installed UID. The
[installation guide](../../validation/cloud-agent/node-install.md)
covers initial setup, enabling boot and replacing an older controller.
There is no automatic ledger migration.

The lab ran ce455e9891b31b15ee2844782a9e733b2dd61244 including
7418fe8ed74c10e184ba90d37396dc20bd418d50, Linux amd64 with cloud-lab.
SHA-256 of the engine was
`344872d6321194c5807f79694f9369b026de331f3a513075af36482297ff085a`.
The unmodified agent SHA-256 was
`74275bef0e7da361f6108becf3760236042f1610ef0147256817cec53cd715f5`.
One offline Paçoca guest used a fresh directory on an existing disk.
A test control and a disposable loopback HTTPS registry supplied synthetic
assignments and the same A and B manifests as the original exercise.

| Probe on 2027-01-01 | Observation |
|---|---|
| No policy or a different UID | Both starts failed without a delegated socket. The UID mismatch did not initialize the scope. |
| Empty runtime directory removed before start | systemd recreated /run/skifflet root:root 0755. The delegated socket had mode 0600 and the account UID returned by id. SO_PEERCRED on the client reported UID 0. |
| No credential, wrong permissions, symlink, hard link, malformed value | No authenticated download or publication. The agent could not open the token. |
| Incorrect token and challenge | One refused request. No token discovery or anonymous retry. |
| HTTP 307 | No request to the redirect target. No publication. |
| Deploy, rotate and update | A and B each used one authorized manifest and two authorized blob requests. The engine stayed up. |
| Rollback | The agent successfully redeployed cached A. No further registry request. HTTP and catalog checks passed for all three versions. |
| Exposure checks | No literal test token in the sampled agent command line, environment, agent state, controller state or unit journal. |

The [guest checks](../../validation/cloud-agent/private_registry.py)
used synthetic tokens generated inside the guest. All 23 preparation
tests passed. The [standalone fixture](../../validation/cloud-agent/registry/README.md)
was separately exercised over local TLS on an ephemeral port with
negative authorization, unknown paths and verification of all six
content digests. Its systemd unit, old-package replacement and the
Cloud node reboot remain untested. Directory recreation was exercised
on a fresh guest start and subsequent service starts, without a second
guest boot. No production registry, public credentials, token renewal
service, process memory scan or cross-tenant isolation claim.
