# Delegated limits and managed recovery · 2027-01-02

## Baseline

Skifflet 5c67daaff53373deb0b53f856ea7b7f3ed1f682e, Linux amd64,
release with cloud-lab. Agent source d5e5945815e765d47e23d1788479a8539dbc0c42,
unmodified. SHA-256 values for the tested executables follow.

| Binary | SHA-256 |
|---|---|
| Controller | `178e6b0d9f807921d2373f831e213910fd3fd432b77ebc3ceed2d7d99a7d994d` |
| Agent | `d43f909d6105501e8d956fae263dfc3aa0c398c347249bd642458d646d77e393` |

One isolated Paçoca Live guest used 1 vCPU, 768 MiB and a private
directory on an existing 3 GiB state disk. Each attempt used fresh
state. No enrollment, external connectivity, shared folders, real
credentials or other container engine. The guest harness reapplied the
same unit files and mounted state after each boot. This does not
qualify an installed distribution package or an unattended OS upgrade.

## ADR 0097

The real node agent connected to a local Cloud simulator. Its operator
view received all nine scalar bounds from the agent hello, matching the
seven fields in the delegated info response. The two CPU bounds were
50 and 500 mCPU, memory 16 and 64 MiB, minimum target port 1024, 16
environment entries, 256 bytes per entry, 1024 bytes total and two
workloads. The controller denied requests for 501 mCPU and 65 MiB.
The agent deployed two distinct projects from the two pinned registry
fixtures through loopback HTTPS, each with 250 mCPU, 64 MiB and 64
tasks. Both returned their distinct expected bodies and healthy response.
The agent was terminated before reboot. The simulator closing its test
stream produced an HTTP/2 disconnect after successful deployments.

## ADR 0096 on the baseline

The first normal reboot failed the pre-start check. Two projects were
running before reboot. Neither had a persisted shutdown marker on return.
The check stopped before controller startup. This is a failed checkpoint,
not evidence that both services attempted and failed to launch.

A fresh repeat checked the effective Before list on each workload via
systemctl show. The first inspected workload lacked the drain dependency.
The guard stopped the trial before reboot. No virtual power cut was
attempted on this baseline. The shared launcher in
[host.rs](../../experiments/stage9/src/host.rs) attached the ordering only
to service intents. The [Compose path](../../crates/engine/src/oci_project.rs)
constructed the delegated intent with the default false service flag.
An active drain by itself did not establish shutdown ordering.

## Reproduction

Use the [managed setup](../../validation/cloud-agent/managed-boot.md)
and the [agent harness](../../validation/cloud-agent/README.md) only in a
dedicated guest under an external supervisor. Select the test explicitly
with a cuts file containing 0 or 3, managed_trial.py and private_registry.py.
Use a new run directory per trial. Reuse that same directory and media
on each subsequent boot of the trial. The guest starts the supplied drain
unit before up. Never run this script on an installed node.

Use a loopback test control built against the same Cloud simulator and
conformance libraries. Print READY and the first node endpoint. Check
the connected node's nine bounds through the simulator's operator API
and print LIMITS OK. Create two independent projects, each with a web
service, one replica, one of the pinned images, port 8080, empty
environment and /health expecting the digest of the bytes ok. Deploy
each first version at base generation zero. Print STEP 0 Succeeded and
STEP 1 Succeeded only for confirmed operations. Exit after four seconds.
The management simulator and agent are absent during recovery.

The checked-in harness includes the dependency check added on the
second run. Stop on any error. A separate host supervisor may cut power
only at the corresponding indexed cut-ready barrier. Retain the external
log before restarting. The guest checks the prior checkpoint before it
starts the engine. The checks include distinct ports, live instances,
HTTP content, owner count, failure streaks and SQLite integrity.

## Corrected launcher · ADRs 0096 and 0097

The follow-up tested commit `10b9f2a390afd79ba7a53a29a288cb7ce8cab187`.
Both boot media carried the same cloud-lab controller, SHA-256
`27253ffe61baae09486842e07e765bfb6d713fc96afc8cbe59febe9885cf6a4f`.
The agent and drain unit were unchanged. The launcher now applies
the existing unit ordering to managed delegated Compose OCI workloads
even when the service flag is false. On shutdown the drain runs before
the workloads stop, while the controller is still available.

The host recorded three gated virtual power cuts, each after both
projects had recovered. Six distinct guest boot IDs were observed.

| Boot | Pre-start shutdown markers | Running projects | Failure streak per project |
|---|---|---|---|
| Initial deployment | N/A | 2/2 | 0 |
| Normal restart 1 | 2/2 | 2/2 | 0 |
| Normal restart 2 | 2/2 | 2/2 | 0 |
| Power loss 1 | 0/2 | 2/2 | 0 |
| Power loss 2 | 0/2 | 2/2 | 0 |
| Power loss 3 | 0/2 | 2/2 | 0 |

The [guest checks](../../validation/cloud-agent/managed_trial.py)
passed on all six boots. Each project had one live item. Generation,
revision, published port and image digest stayed constant. Both HTTP
routes per project returned the expected status and content on each
boot. Socket ownership and modes, effective unit ordering, catalog,
delegated limits and SQLite integrity passed each time. Both oversized
requests were denied on initial deployment. Recovery required neither
the running agent nor the registry. No power loss counted as a service
failure during these short intervals.

Paçoca Live reported busy shutdown mounts and loop devices during
teardown. The final guest powered off and its original media and
configuration were restored. A clean teardown of every live-media
mount remains unverified. This trial did not test physical host loss,
corrupt images, repeated application crashes, recovery timeouts or
release from a hold. It qualifies the two synthetic deployments on
the corrected build only.
