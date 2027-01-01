# Static site failover qualification

[ADR 0089](../../../docs/adr/0089-two-host-failover.md) covers one
read-only replica per physical parent and a separate observer. A test
fixture, a single working endpoint and a relay outage are all insufficient
to claim two-host failover.

## Prepare the guest pair

Use the [paired inventory](../paired/README.md) and the verified
[one-shot cold return](../power/RETURN.md) installation. Both guests use
the same A static site, service revision and image. The site content
does not identify a replica. Verify distinct parents, guest identities,
private ext4 disks and engine identities against independent inventory.
Use isolated Paçoca 0.15.0 amd64 media without enrollment, shared folders
or external networking. Only a separately approved new empty 3 GiB disk
may be initialized. Reuse existing disks without formatting.

Apply the [rollback media checks](../rollback/README.md) to each guest.
Verify the boot ISO and payload checksums, DMI, disk size and UUID,
OS files, disabled swap and lack of a default route. Mount the verified
disk at `/trial` with nodev and nosuid. Supply one read-only payload
per boot, containing `site.py`, [guest.py](../paired/guest.py),
[trial.py](../power/trial.py), the verified installation, controller
unit and static fixture. Bind the one-shot policy to the guest and disk.
Use an empty state directory per trial. Provide three text files in the
working directory.

- `role` is A or B and must match the authorized assignment.
- `run` is a fresh 32-character lowercase hex token per guest, unchanged
  across that guest's two boots.
- `mode` is initial or return. The return path has no pull or compose up.

Run `python3 -IBu site.py` after setting up the controller files and
private bus as in the power trial. Reserve ttyS1 for a private raw channel
at 115200 baud. Keep the boot console separate. No client can select a
command, path or destination. Each nonce triggers a new local catalog
lookup and HTTP GET. The guest verifies the binding and ownership before
responding. Stop on guest errors or failed identity checks.

## Observe

Build the [Gateway](../../../gateway/README.md) with the static-lab
feature on a third machine. Use Python 3.11 or newer with TLS 1.3 and
OpenSSL 3 for temporary certificates. Keep host names, virtual disk
locations, credentials, power controls and the raw JSONL record private.

Provide an authenticated SSH stream per guest to its private serial
endpoint, with host key checking and no agent forwarding. The exchange
callback writes one ASCII nonce and LF, returning a single bounded line
within 1.5 seconds. Reject wrong channels and reconnect after a cold
boot. Keep each stream local to the hypervisor. Restrict access to the
trial user. No guest login or listening network port is needed.

The operator supplies the fixed inventory, two exchange callbacks,
a private append-only record sink and two bounded power actions. Invoke
these helpers from this directory after both guest readiness markers.

```python
from exercise import exercise
from listener import listener, wait_for
from relay import Peer, require

peers = {n: Peer(n, assignments[n], streams[n].exchange) for n in "AB"}
for peer in peers.values():
    peer.read("/site")
    require(peer.first["revision"] == expected_revision, "deployment")
with listener(binary, peers, expected_revision) as port:
    wait_for(port, ["A", "B"])
    result = exercise(port, peers, control, record)
```

Supervise memory externally on both parents. Abort below 3 GiB available
and stop both guests on timeout or lost supervision. Limit each guest to
one vCPU, 768 MiB and its own disk. The guest checks the unprivileged site
and its half CPU, 64 MiB and 32 tasks. `control(node, "cut")` requests
abrupt virtual power loss and waits for hypervisor confirmation.
`control(node, "return")` starts that same guest on its original disk
with the recovery payload. Neither callback can touch routes, the other
guest or physical host power. Always power down the guests and verify the
original media assignments after the trial.

## Evaluate

Run `python3 -B -m unittest discover -v` here for synthetic verifier tests.
Archive the observer stream and both supervisor logs independently.
Replay `audit(initial, rows, events, final)` on the ordered trace.
Count failures during detection. A missing final record, aborted sample,
manual traffic switch, lost supervision or incomplete evidence invalidates
qualification. Report client successes, retries and maximum latency plus
each withdrawal, survivor window and readmission. Use one observer's
monotonic clock for durations. Never subtract timestamps across hosts.

Keep physical host failure, shared ingress, application writes, writer
fencing and customer approval separate from the guest power-cut verdict.

For a transport-only check, run
`python3 -B loopback.py /absolute/path/to/skifflet-gateway` in this
directory with the feature build. This uses in-memory peers and real
TLS sockets. It cannot certify physical placement or power loss.
