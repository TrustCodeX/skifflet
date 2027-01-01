# Two-Gateway read qualification

[ADR 0090](../../../docs/adr/0090-gateway-redundancy.md) separates a
Gateway process failure from the [guest power trial](../failover/REPORT.md).
This is a participating test client for an immutable site. It does not
configure a public address or change the default Gateway build.

## Inputs and isolation

1. Follow the [two-host preparation](../failover/README.md) with a new
   run token per guest on the original disks. Do not format them. Keep
   both guests up throughout measurement. Verify at least 5,500 MiB free
   before boot and abort below 4,352 MiB on either parent. Keep the
   external deadline and restore optical and serial assignments on exit.
2. Build from `gateway` with `cargo build --locked --release --features
   static-lab` on Linux amd64 or cross-compile for that target. Verify
   the same executable digest on two physically distinct Linux user
   environments. Use one unprivileged transient service per parent.
   Enforce half a CPU, 128 MiB and 32 tasks each. Disable automatic
   restart so the client must sustain an outage before the driver
   starts a fresh process.
3. Supply separate temporary [Gateway credentials](../../../gateway/README.md)
   for each path, pinned to two private relay endpoints. Use one pair of
   TLS 1.3 relay listeners per Gateway with the [guest reader](../failover/site.py)
   and [nonce validation](../failover/relay.py). Each request has to reach
   a live guest. Pin the reviewed image and service revision. Keep all
   listeners on loopback. Verify host keys and use separate SSH transports
   to the parents without agent forwarding. Check the actual bindings.
4. Give the observer two fixed local ports forwarded to those Gateways.
   Pin the two expected guest instance IDs from the verified catalog.
   The keys A and B denote physical placements. A Gateway and a serving
   guest are distinct identities even on the same parent. Require a
   different engine identity, boot and invocation on each guest.
   Keep all real assignments and raw records private.

## Run the observer

Use Python 3.11 or newer. The operator supplies the site revision, pinned
owners, authenticated tunnel ports, a private append-only record sink and
a synchronous process controller. The controller receives only a placement
and one action. For `kill`, recheck the trial unit, invocation, UID and
executable, bind to the exact process with a pidfd, terminate it abruptly
and confirm exit. For `restart`, create a fresh invocation on the same
endpoint. Abort on a failed process or limit check. Never restart the
guests or change routes in this trial.

```python
import asyncio
from paths import Client, require
from trial import exercise


async def run(ports, owners, revision, control, record):
    client = Client(ports, owners, revision)
    for _ in range(25):
        await client.probe()
        if client.eligible() == ["A", "B"]:
            break
        await asyncio.sleep(1)
    require(len(client.eligible()) == 2, "initial admission")
    return await exercise(client, control, record)
```

The client uses a fixed GET, a 1.2 s per-attempt deadline and at most
one retry within 2.5 s. A wrong owner or body withdraws the path.
Status probes run separately and require both expected owners and
revisions with fresh Gateway admission. Two valid observations restore
a withdrawn path. Client eligibility expires after three seconds.
Control runs concurrently with reads. Each direction needs all four
Gateway-to-guest combinations, an observed outage, sustained survivor
reads from both guests and fresh admission. Recheck identities from
the guests and the surviving processes after the last read.

Run `python3 -B -m unittest discover -v` here. Keep failed attempts
in the record. Stop both trial units and tunnels, discard temporary
identities and helpers, and verify guest shutdown and restored media
even when qualification fails. Keep client failover and the operator's
restart of a failed process separate in any availability claims.
