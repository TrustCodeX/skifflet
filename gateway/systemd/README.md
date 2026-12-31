# Persistent private gateway

[ADR 0082](../../docs/adr/0082-permanent-private-gateway.md) covers one
independent edge and the existing two-relay pilot. These examples assume
systemd, Python 3, Bash, iproute2 and GNU coreutils. They apply only to
the approved, stateless private experiment.

## Prepare the edge

Use only the edge host. The relay hosts also have a pulse-ha unit.
Do not install this service on them. Check the old unit, drop-in, listener
owner and executable against the recorded deployment. Confirm the
authorized image, TLS names, pinned certificates, catalog identities and
two healthy HTTP paths. Establish an approved maintenance window and an
independent recovery session. The listener will be unavailable or return
503 during the transition and initial probe cycles.

Use a root-owned installation with no symlinks or group writes.

| Path | Content |
| --- | --- |
| /opt/skifflet-gateway/skifflet-gateway | Verified release executable, mode 0555 |
| /opt/skifflet-gateway/handoff.sh | Reviewed operator script, mode 0500 |
| /opt/skifflet-gateway/qualify.py | Operator checks, mode 0400 |
| /etc/skifflet-gateway | Private configuration directory, mode 0700 |
| /etc/skifflet-gateway/edge | Expected local short hostname |
| /etc/skifflet-gateway/gateway.json | Approved mapping, mode 0400 |
| /etc/systemd/system/skifflet-gateway.service | [Service unit](skifflet-gateway.service) |

Adapt [the sample mapping](../example.json) to the two existing private
relay addresses, verified TLS names and approved image. Use /pulse and
127.0.0.1:18081. The unit reads the existing client credentials through
systemd. Preserve the reference credential files and permissions. Add a
root-owned skifflet-gateway.service.d/peers.conf under the same systemd
directory using only the two approved /32 addresses. For example, replace
the illustrative private IPs below with the enrolled addresses.

```ini
[Service]
IPAddressAllow=10.1.1.2/32 10.1.1.3/32
```

Require working systemd IP filtering on the host. Verify network ordering
for the private overlay. Run systemd-analyze verify on the installed unit,
reload systemd and leave the candidate disabled and inactive.

Prepare two private SHA-256 manifests with absolute paths in
/etc/skifflet-gateway. Build reference.sha256 from previously trusted
hashes for the reference unit, drop-in, application, receiver, peer
inventory, public trust pins and image policy. Include the reviewed binary,
operator scripts, mapping, service and drop-in in candidate.sha256.
Keep credentials, hashes tied to private hosts, mappings and raw captures
out of source control.

## Transfer and restore

Review the scripts before use. Run the transfer as a bounded local job
that survives disconnection. For example, from a root session on the
verified edge, use the following command.

```sh
systemd-run --collect --wait --unit=skifflet-gateway-handoff \
  -p UMask=0077 -p RuntimeMaxSec=110s \
  /bin/bash /opt/skifflet-gateway/handoff.sh switch
```

The script creates a one-use private baseline, arms a two-minute local
recovery timer, then stops only the old edge. It requires unchanged
instance IDs and revisions, two probes per peer, matching metrics, six
alternating reads, the expected listener PID, non-root execution and
resource limits. It switches boot entries only after qualification.
An error after arming the timer invokes recovery. The timer also covers
an interrupted operator job. Do not start another transfer while either
job is pending. Boot enablement does not demonstrate reboot recovery.

For a separately authorized rollback of this deployment, check both
backends independently, verify the saved baseline and manifests, ensure
the listener belongs to this candidate, then run the following on the
same edge. The baseline must still match the workloads.

```sh
/bin/bash /opt/skifflet-gateway/handoff.sh restore
```

Recovery disables and stops the Rust service, enables and starts the
original edge and checks admission. Expect another cold interval. If
workload identities changed, investigate before declaring recovery.
Never bypass a failed integrity check or silently replace the baseline.
Rehearse the read-only acceptance tests with
`python3 -B -m unittest discover -s gateway/systemd` from the repository root.
