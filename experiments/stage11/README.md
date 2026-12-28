# Stage 11 · Validate caller impact with live requests

[Results](results/README.md) · [Caller matrix](results/impact.csv) ·
[Impact model](../../docs/adr/0009-consumer-reachability-and-impact.md) ·
[Validation criteria](../../docs/adr/0024-alpha-release-criteria.md)

Three checkout instances (A, D and E) use two payment instances (B and C).
Every order attempts both paths with inert data. It succeeds if at least
one accepts. C denies D. In the gateway case A can reach C only through B.
No request performs a real payment.

1. The collector on A authenticates each reporter by certificate and
   checks its claimed identity. It obtains complete, single-instance
   snapshots and separately asks each checkout to exercise its paths.
   Brokers, shared files and synchronized wall clocks are unnecessary.
2. [forecast.py](forecast.py) adapts this fixed report subset to the
   stage 10 receiver. It uses receipt times from A's monotonic clock
   for the 30-second leases and the stage 7 path policy. A successful
   call lasts 20 seconds as evidence. An explicit denial lasts 30.
   Both views use the same frozen inventory.
3. [run.py](run.py) saves the forecast and digest with exclusive creation
   and fsync. The digest catches accidental changes. The coordinator is
   trusted. The driver receives only the route mode and cannot read host
   reports. It makes three fresh orders per caller before the change,
   while B rejects new charges and relays, and after restoration. Only
   the management channel can change B's drain marker.
4. [audit.py](audit.py) recomputes predictions, checks bindings, nonces,
   eligibility and actual replies, then checks the restored inventory and
   paths. Expected unknown answers have their own verdict. The audit fails
   on unexpected uncertainty or a mismatch.

## Offline checks

Use Python 3.11 or later in this directory. The tests use synthetic
identities and contact no guests.

```sh
python3 -B -m unittest discover -v
```

## Reproduce the isolated trial

Obtain separate approval for the host and traffic profile under
[ADR 0001](../../docs/adr/0001-record-decisions-first.md). Use five
disposable Debian 13 amd64 VMs with systemd, iproute2, Python 3.13 and
one dedicated internal switch. Disable shared folders, clipboard and
agent forwarding. Keep SSH on a separate management adapter with only
loopback forwarding on the hypervisor. Keep the test NIC disconnected
until it belongs to the new network namespace.

On the coordinator create a private `target` directory (0700). Configure
`target/config` for batch SSH with pinned host keys and distinct aliases
`stage11-A` through `stage11-E`. Verify each machine's DMI product UUID
against the hypervisor and store the guest value as the first word in
`target/A.check` through `target/E.check`. Only the coordinator needs
management access with noninteractive sudo.

In each guest as root, set `last` to 11, 12, 13, 14 or 15 for A through E
respectively. Confirm that enp0s8 is the dedicated test adapter.

```sh
ip netns add stage11
ip link set enp0s8 netns stage11
ip -n stage11 link set lo up
ip -n stage11 addr add "10.77.11.$last/24" dev enp0s8
ip -n stage11 link set enp0s8 up
ip -n stage11 route
install -d -m 0700 /run/s11-keys
install -d -m 0755 /opt/skifflet-stage11
```

Connect the test cables on the internal switch. Verify the namespace
has only the connected subnet and no default route. Create a fresh
one-day CA and leaves with OpenSSL 3 on the coordinator.

```sh
pki=$(mktemp -d)/pki
sh issue.sh "$pki"
```

Use the authenticated management channel to install root-owned copies
of `fixture.py` and `unit.sh` (0555) in `/opt/skifflet-stage11`. Verify
their hashes. Put only `ca.pem`, the guest's letter-named certificate
and matching key into `/run/s11-keys` on each guest. A additionally
receives the collector and driver pairs. Keep keys 0600. Keep the CA
key on the coordinator. No developer credentials enter these services.

Start each guest's service with `sudo -n /opt/skifflet-stage11/unit.sh serve A`,
substituting the guest letter. [unit.sh](unit.sh) gives each process a
dynamic user, an empty capability set, IPv4 sockets in the test namespace,
its own credentials, 64 MiB, eight tasks, 50% of a CPU and a 30-minute
lifetime. Verify the five services are active before running the series.

```sh
python3 -IB run.py
# Set trial to the run directory name printed by the coordinator.
python3 -IB audit.py "target/$trial" > "target/$trial/impact.csv"
cmp "target/$trial/impact.csv" results/impact.csv
```

The stale case waits 21 seconds before collecting fresh host reports.
The replacement case restarts only C, then takes a new inventory without
probing any path. The two other cases use fresh observations throughout.

After success or interruption, verify B has no `/run/skifflet-s11-drain`
directory. If interrupted during a drain, remove that empty test directory
on B and recheck the services. Stop `skifflet-s11-fixture` on each clone,
power off the five guests and verify their states. Discard temporary
private keys. Retain the raw run privately. Only publish the reviewed
CSV and aggregate observations.
