# Two-host site qualification

**2027-01-01 UTC · The repeat passed both virtual power cuts.**
The first run lost both replicas and returned one HTTP 503. The two
runs are reported separately. The verdict covers the immutable site
and the [ADR 0089](../../../docs/adr/0089-two-host-failover.md) lab
configuration only. Customer admission remains blocked.

## Completed two-host run

One observer sent 145 GETs through one Rust Gateway listener in 144.904 s.
All returned HTTP 200 with the expected body and live owner. A served
76 reads and B served 69. The Gateway retried two reads internally.
No client request failed in this run. The longest interval between
request starts was 1.015 s rounded up. Client latency was 30.22 ms at
the median, 54.46 ms at the nearest-rank 95th percentile and 127.97 ms
at maximum. This includes the private laboratory transport.

| Guest cut | Survivor | Withdrawal | Successful survivor reads | Observed window | Readmission |
| --- | --- | ---: | ---: | ---: | ---: |
| A | B | 0.508 s | 33 | 32.056 s | 29.169 s |
| B | A | 1.012 s | 33 | 32.078 s | 35.218 s |
| Required | Same live instance | ≤ 15 s | ≥ 30 | ≥ 30 s | ≤ 120 s |

The driver powered off one guest at a time without shutdown hooks.
It requested a cold start on the original disk only after the survivor
window. The engine resumed the authorized site once. The Gateway
withdrew and readmitted owners automatically. Both owners served again
before the next cut. No route was edited and the listener never moved.

The observer measured withdrawal from receipt of virtual power-off
confirmation to the first subsequent sample showing only the survivor.
Measured from the earlier cut request, the intervals were 1.098 s and
2.086 s. Readmission runs from the cold-start request to the first
sample showing two eligible owners after two probes. These are sampled
intervals on one monotonic clock. The [procedure](README.md) requires
both the eligible set and actual responses from both guests.

The four guest readiness records matched the initial and final observer
identities by hash. Boot, invocation and instance changed on each guest.
Each retained its own engine identity, disk and deployment generation.
Both served the same verified revision. The external supervisors logged
one cut and one return per guest. The lowest free parent RAM was 5,931
MiB across 444 samples for A and 27,276 MiB across 413 samples for B.
Both guests finished powered off, with their original media assignments
restored and both trial serial channels disabled.

### Replay

Run `python3 -B test_measurements.py` from this directory to replay the
[anonymized record](measurements.json) through the same acceptance
function. Run `python3 -B -m unittest discover -v` for replay and negative
controls. The record preserves equality across opaque identities using
per-field aliases. Times are relative seconds. Each read contains start,
end including the status query, GET latency, HTTP status, responder,
body, serving instance, eligible A and B instances (null when absent),
then cumulative retries, unavailable responses, A responses and B
responses. Raw logs and placement inventory remain private. Replay
checks internal consistency. Physical placement and the actual cuts
require the independent supervisor records.

## Interrupted two-host run

In the first simultaneous run, the client received 79 correct responses
and one HTTP 503 in 80 GETs. The Gateway retried two reads. Guest A had
already returned and both owners had served traffic before the cut of B.
During that second outage the external supervisor on parent A recorded
2,987 MiB free, below the 3,072 MiB floor, and powered off A. With both
guests off the Gateway reported no eligible replica. The client stopped
at the first failed read. The survivor window and return of B were
incomplete. This run failed the reserve and availability gates.

| Guest cut | First survivor-only observation after off confirmation | Successful survivor reads while off | First observed readmission from restart request |
| --- | ---: | ---: | ---: |
| A | 0.327 s | 33 over 32.052 s | 29.118 s |
| B | 1.041 s | 5 over 3.893 s | Interrupted |

The operator verified both guests were off and the trial media detached.
No unrelated workload was stopped to free memory.
For the repeat, the supervisor requires 5,500 MiB before each boot
and stops the trial below 4,352 MiB.
The earlier 3,200 MiB stop threshold left too little margin for a sudden
drop between samples. Sampling cannot guarantee a hard memory reservation.

## Single-guest preflights

The same Gateway build served the reviewed site from two real Paçoca
guests on different physical hosts in separate runs. Each run enabled
one guest and left its peer absent. These preliminary samples do not
measure failover.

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

The successful repeat covers one guest loss at a time. Physical host loss,
redundant ingress, writer fencing and durable transaction recovery remain
outside this read-only exercise. Keep the [customer gates](../acceptance.md)
open.
