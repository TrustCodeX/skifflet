# Two-host site qualification

**2027-01-01 UTC · Partial. Automatic guest failover remains unqualified.**

The same Gateway build served the reviewed site from two real Paçoca
guests on different physical hosts in separate runs. Each run enabled
one guest and left its peer absent. There was no overlap. No site request
crossed a virtual power cut. No availability or recovery target can be
inferred from these samples.

| Guest | Correct site reads | After closing its only channel | Lowest free parent RAM during successful run |
| --- | ---: | ---: | ---: |
| A | 10/10 | HTTP 503 | 5,758 MiB |
| B | 10/10 | HTTP 503 | 21,986 MiB |

The private observer verified the expected revision, waited for the single
eligible owner and checked HTTP 200, exact body, guest label and live
instance on every read. The extra GET after disconnect returned the
expected unavailable response in each case. These two intentional
negative controls are separate from the twenty successful GETs.
The guest workloads were offline. The observer used ephemeral loopback
listeners, mutual TLS and a private serial stream over authenticated SSH.
The two guests finished powered off. The original guest regained its
previous optical media. The new guest retained its own disk with the
trial payload detached. Both secondary serial devices were disabled.

## Reproducible inputs

- Paçoca Live 0.15.0 amd64, isolated boot medium SHA-256
  `7cf99334f5bfbc1df91bc59ef3ca5deb623001f0476ce9ea0362241b289893bf`.
- [One-shot engine](../power/RETURN.md) SHA-256
  `3b03ecb488f4765ee068a3369922a8bde4e39da1aa0bb10583f7f21d9dbb4ad7`.
- [Static A manifest](../paired/REPORT.md) on both guests with service
  revision `f967699ef11792c1c8ff89cdc2ec218f227e64920dbff8a8c1e6793a42ff2b1a`.
- Gateway with the static-lab feature, observer binary SHA-256
  `b99d31c69b9f633f94f1a2d85ab42c715b22e351ab40d1a2f1dd99a984e18a35`.

The first B preflight rejected a mismatched manifest constant. The
corrected reader pins the independently recorded static A digest. No
disk was reformatted. The first A transport preflight failed to open the
hypervisor-owned channel. The successful A run used a user-owned private
endpoint with the virtual serial adapter as client. Neither failed
preflight reached the client measurement window.

## Outstanding gates

The [local TLS exercise](loopback.py) used synthetic peers. It passed
alternation, automatic withdrawal in both directions, admission of a
replacement A and a 503 when neither peer qualified. Four verifier tests
also passed. These checks cover routing and trace validation only.

The [two-host procedure](README.md) still requires simultaneous operation
and two supervised virtual power cuts. Record every read and retry during
detection, the 15-second withdrawal bound, 30 seconds of uninterrupted
survivor service, fresh ownership and readmission within 120 seconds in
each direction. No values for these metrics were measured here. Keep the
[customer gates](../acceptance.md) open.
