# Guest storage and power loss · paired results

**2027-01-01 UTC · Automatic site recovery failed in both directions.**
Both guests retained every confirmed operator record and reopened the same
engine installation. Neither site resumed serving within the observation
window. Keep paid hosting blocked.

## Results by target

Each row describes a separate run. The target lost virtual power while the
other guest continued serving. Each run used fresh directories and the
original virtual disks. The return boot reused the target's installation.

| Target | Committed rows returned | Cut to readback | Same engine and revision | Target HTTP after boot | Neighbor HTTP | Neighbor maximum |
| --- | ---: | ---: | --- | ---: | ---: | ---: |
| A | 32/32 | 24.430 s | Yes | 0/41 | 181/181 | 1.115 ms |
| B | 32/32 | 24.064 s | Yes | 0/41 | 181/181 | 0.852 ms |

Readback measures the time from the supervisor's cut request to its
observation of the post-boot SQLite receipt. It includes the virtual
power cycle, Live boot and polling delay. It does not measure service
restoration. Each neighbor answered at one-second offsets from 0 through
180 on guest loopback. Its invocation, process start, site content and
database digest were unchanged. The neighbor served its own site only.
No traffic was redirected between sites.

## What the checks establish

- **Assignment and visibility.** The two guests and ext4 filesystems had
  distinct IDs. The operator checked the assigned device and mount, rejected
  the peer filesystem UUID and wrong VM identity in the admission predicate
  and found no peer directory for the run. Before each fault the site
  process root exposed its own marker on a read-only root. The operator
  database and engine ledger paths were absent from that view.
- **Operator storage.** Each target committed 32 random records individually
  using SQLite WAL with synchronous FULL. The external observer saved a
  receipt before the fault. A further insert was open at the cut. The
  returned database passed integrity and scope checks. Its exact row count
  and digest matched the external receipt. Neither pending insert appeared.
- **Engine and deployment identity.** After the supervisor verified
  power-off and initiated a cold boot, the guest reported a new boot ID.
  The assignment matched. The Live hook started the controller with the
  original ledger. The inventory still contained exactly the pinned image.
  The digest covering engine identity, project generation, revision and
  image reference matched. No second pull, Compose up, migration, repair
  or state replacement occurred.
- **Serving failure.** Both initial and final Compose reads reported
  `recovery` on each return. Neither site's 41 HTTP attempts over 40
  seconds returned the expected body. The [boot observer](../../../crates/engine/src/ledger.rs)
  assigns active projects to review after a boot change. The
  [project controller](../../../crates/engine/src/oci_project.rs)
  holds ordinary operations in that phase. The measured behavior is
  consistent with that safeguard.

The supervisor rebooted the guest and the laboratory hook started the
controller. This does not qualify unattended physical host recovery,
automatic power-on, a permanently installed OS service or automatic site
reconciliation. Storage checks used operator-owned synthetic data. No
customer order, notification, backup, physical disk swap, adversarial
storage access, shared pool quota or independent failure domain was tested.

## Audit and provenance

See the [procedure](README.md) and [ADR 0085](../../../docs/adr/0085-guest-storage-and-power-loss.md).
The [redacted measurements](measurements.json) contain the neighbor
latencies in milliseconds, relative observer events, receipt comparison
outcomes and per-run counters. Each `side` names the guest whose power
was cut. Raw receipts, machine IDs, timestamps and serial logs remain
private. The public extract cannot authenticate a transition.

The parent observer recorded 266 memory samples per direction. Minimum
available memory was 4,307 MiB with A as target and 4,418 MiB with B as
target. Both stayed above the 3,200 MiB stop threshold at each sample.
The largest gaps were 4.046 and 3.808 seconds respectively.

The [auditor](audit.py) emitted both results and exited nonzero for
automatic recovery. Treat that as a failed gate. The six local trial tests,
four existing continuity tests and Ruff checks passed independently.

The previous [single-guest preflight](https://github.com/TrustCodeX/skifflet/blob/460ad766bbe340eb5a8845a34c2370123cd15257/validation/hosted-site/power/REPORT.md)
is excluded from these totals. A file lock had prevented the second
guest from starting. On retry the operator selected a fresh VirtualBox
[release log](https://github.com/VirtualBox/virtualbox-website/blob/main/wiki/VBoxLogging.md)
per launch of that guest. The prior log lock remained after both runs.
The two target payload manifests differed between initial and return
only in the mode selector. Both guests ended powered off with their
original media and disk identities checked.

The engine was built from `17e9081a7ca461913b5b6a40cf1ca4c87a10a5de`.
The trial operator and auditor came from
`87a930c8903b532cb53b70191401e061ff30dcea`. SHA-256 values follow.

| Artifact | Digest |
| --- | --- |
| Engine | `51d91c5be65bb61b79e96b7d1d6aaf5928c2b15d01006c2656b809196087d536` |
| CLI | `d4838c36c4aa28a56b43bb2a8cbef9b6a12e91de07cfb6af1e52e6dd4e063304` |
| Guest operator | `1cbddc14c14f15c80c3756140503b2f92d4414bc0848dbaa5338ba8939f79db0` |

## Next decision

Review an explicit boot policy for immutable sites under
[ADR 0058](../../../docs/adr/0058-project-reconciliation.md).
Require verified ownership, the exact intended revision, a fresh readiness
check and a bounded retry budget. Preserve manual stops and keep ambiguous
state on hold. Repeat both power cuts before reconsidering the
[launch gates](../../../docs/qualification/hosted-sites.md).
