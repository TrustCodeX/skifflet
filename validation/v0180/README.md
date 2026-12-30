# Linux 0.18.0-dev.1 · Isolate two network segments and publish multiple TCP ports

[ADR 0056](../../docs/adr/0056-project-network-policy.md) offline profile.
Each project has a dedicated network namespace with two disconnected
bridges. A service receives one veth per attachment. The resolver filters
records by live membership and the source address. Each namespace must
have IPv4 forwarding disabled and no default route. Project-wide ambiguous
aliases are rejected. At most six distinct loopback TCP listeners per
project are held against the kernel before launch. The operator reviews
them in the exact revision grant. A listener alone does not prove readiness.

## Reproduction

Use the [v0.17 guest](../v0170/README.md) with fresh state. Compile
gateway.rs using the [inventory flags](../v0160/README.md) into a new
staging directory as inventory. Call `images.build(base, out, "inventory")`
from the v0.16 builder on the verified base and a new blobs directory.
Keep the original billing ref and replace the second line of refs with the
new digest after generating base.json. Check the GATEWAY pin in segments.py.
Include both private fixture subnets (10.42.0.0/23) in the transient
controller IPAddressAllow list. Leave IPAddressDeny=any in place.
Generate the YAML files and candidate policy with
`python3 -IB segments.py generate < base.json`. Review the results before
installation, then run `python3 -IBu segments.py` inside the isolated VM.
Use only the four guest loopback ports 18080 through 18083.

## Guest observations

Blue and red each served two HTTP listeners using identical service
keys, aliases, addresses and image digest. Each edge contacted its own
dual-attached API, which called a private in-memory data service. On
each request the edge checked that the data service and alias did not
resolve and the direct TCP path was unavailable. Each HTTP response
carried the expected project name. A conflict on the second listener
released the first reservation. Recreating blue and replaying the stale
teardown left red available. Nine attempts were clean.

The first immediate repetition encountered a recently closed socket in
the test driver. The driver now uses SO_REUSEADDR just like the engine
and still checks an actual listening socket for conflicts. These trials
do not enable outbound access, external DNS or wildcard publication.
Controller loss withdraws routes. No real egress experiment was performed.
