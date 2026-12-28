# Stage 11 · What happened when B stopped taking orders?

With the same two payment replicas running, checkout A could still place
an order through C while checkout D could no longer place one. Routing A's
calls to C through B then blocked A as well. E still reached C directly.

We froze **12 caller forecasts** in four cases. All **eight definite
forecasts** matched the observed set of successful payment targets.
Four answers were deliberately unknown. We count these separately.
During those four cases of uncertainty, three callers could place an
order and one could not.

| Evidence at decision time | A | D | E |
| --- | --- | --- | --- |
| E's last success through C was 21.12 seconds old | Reduced redundancy | Blocked | Unknown |
| All direct paths checked again | Reduced redundancy | Blocked | Reduced redundancy |
| C restarted at the same address, before fresh calls | Unknown | Unknown | Unknown |
| A reaches C only through B | Blocked | Blocked | Reduced redundancy |

The [per-caller CSV](impact.csv) records the forecast and successful
targets before, during and after each drain. `BC` means both replicas
responded successfully. A dash means neither accepted the order.
Each cell represents three identical new-order outcomes.

## Checks and counts

- Four cases × three callers × three phases × three repeats yielded
  **108 new orders**. All 36 baseline and all 36 restored orders succeeded.
  During the drains, 21 succeeded and 15 failed as the fixture required.
  The totals exclude discovery probes, authorization checks and rechecks.
- The driver could not read C's report in any of its 12 invocations.
  The collector exited before each driver run. No catalog query initiated
  a drain. The coordinator persisted predictions and their SHA-256 digests
  before starting measurements.
- Each phase used new request nonces. We compared caller and target
  identities, checked B's upstream response when relaying and verified
  C's explicit authorization denial for D. No order or path disagreed
  with a definite prediction.
- The replacement changed both C's instance and invocation while the
  previous observations were still fresh. The old successes and denial
  could no longer establish any caller's access to the replacement.
- After every drain we verified the same five pre-drain bindings, the
  next report sequences, accepting status and restored paths. New
  observations resolved every unknown. The replacement stayed in place
  for its drain and the following case.
- Replaying private captures regenerated the CSV byte for byte. Separate
  copies with a modified forecast, false publisher, inconsistent order,
  repeated reply, invalid binding or unrestored drain all failed audit.
  The five guests were powered off after verification.

## Scope

One run on 2026-12-28 used five Debian 13.8 amd64 guests with one vCPU
and 512 MiB each, systemd 257 and Python 3.13.5. The fixed services ran
as unprivileged transient units. Their only non-loopback interface was
on an isolated virtual switch. The experiment used TLS 1.3 with temporary
client and server identities.

This tests the [stage 10 receiver](../../stage10/receiver.py) and
[stage 7 impact evaluator](../../stage7/impact.py) with live observations.
The Python fixtures supply their own reports and use a declared topology.
A drain here is an application refusing new work. A host crash, arbitrary
OCI workloads, automatic route discovery, durable recovery, production
trust management and general container networking remain untested.
Repeated calls check consistency within this setup. They cannot estimate
prediction accuracy for other systems. See the [procedure](../README.md).
