# Stage 8 results · A startup deadline independent of service lifetime

On 2026-12-28 all **1,600 invocations** in the final [series](series.csv)
matched the declared outcomes on one Debian amd64 guest. Each of 100
rounds covered 16 cases. Peak concurrency was eight. No external safety
stop fired. A separate [audit](../review.py) reconstructed the same CSV
byte for byte from private records.

**The key result** was that 300 abandoned starts were collected while
100 healthy services survived a lost reply and 100 replacements survived
their predecessors' timers. The service lifetime was unlimited. These
are controlled [ADR 0021](../../../docs/adr/0021-startup-cancellation-and-deadline.md)
fixtures with the controller absent throughout. The driver remained
available to observe and enforce an independent safety budget.

## What the outcomes mean

| Cases | Invocations | Observed |
| --- | ---: | --- |
| Missing arm record | 100 | The launcher exited 1 before handoff. No release decision or application output. |
| Cancellation before release | 100 | All delayed launchers refused start. No executor entry or markers. The waiting init required bounded forced teardown. |
| Launcher lost before or after claiming release | 200 | The checker stopped each waiting init. No start was sent. Both groups retained creation evidence. |
| First checker failed after claiming expiry | 100 | A second manager invocation completed teardown against the original deadline and gate. |
| Forced expiry and competing expiry | 200 | The executor reached the gate and refused passage with exit 125. No application markers. |
| Exec failure after passage | 100 | The fixed absent target returned ENOENT. The executor exited 126 without either application marker. |
| Immediate jobs | 200 | 100 exits of each code, 0 and 42. Both stream markers persisted on every run. |
| Lost reply and replacement | 200 | Each original process was still present after the relevant deadlines. All handled a later stop and exited 0. |
| Stop around handler installation | 400 | The four combinations below produced distinct, repeatable results. |

The 500 manager timeouts were expected forced stops. They account for
100 cancellations, 300 abandoned starts and 100 early direct stops.
A manager timeout alone cannot distinguish those cases. The decision,
gate, process observations and streams supply the context.

### Handler timing and observation

The application wrote its two markers before installing a SIGTERM handler.
The slow build path delayed installation by 500 ms. The driver checked the
actual disposition before requesting stop. These observations separate
the two changes made together in [stage 1](../../stage1/results/README.md#what-changed).

| Stop request | Direct manager stop | Bounded observer before signaling |
| --- | --- | --- |
| Before installation | 100/100 timeout and SIGKILL | 100/100 exit 0 after waiting |
| After installation | 100/100 exit 0 | 100/100 exit 0 without waiting |

Both markers were present even in all 100 forced direct stops. The observer
took 219–326 wait samples in the slow case. This only supports the observer
for the reviewed executable and known signal behavior. It does not infer
application readiness or promise graceful shutdown of arbitrary software.

### Deadlines and contention

For 1,500 timers, the successful checker started 4.7–747.9 ms after the
scheduled deadline, with a median of 26.3 ms. This includes the retry in
100 cases. For the 300 abandoned starts, collection was observed
1.276–2.021 seconds after the scheduled deadline, with a median of 1.410
seconds. The longest complete attempt took 3.448 seconds. No attempt
reached the driver watchdog at 18 seconds.

Expiry won all 100 `race` cases. The executor polls for the helper's
arrival, which favors the helper. The other ordering was exercised by
letting the application pass before a late check. The contention series
does not establish scheduling fairness or cover both winners under the
same interleaving. Expiry takes effect at the atomic transition. The
timer does not impose a hard real-time cutoff.

## Pilot failure and correction

The first pilot recorded 15 exits and finalized 14 cases. In the
cancellation case the timer saw a unit already in `deactivating`.
The checker required `active` and failed again on retry. The launcher
had refused release and the manager collected init, but the missing
checker record failed the pilot. The remaining OCI metadata was cleaned
separately after ownership and collection checks.

The revised checker recognizes a matching stop in progress and leaves
the existing stop deadline intact. In the final cancellation group, 99
checks observed teardown in progress and one found the completed result.
A separate 16-case smoke run passed before the series. Neither pilot is
included in the 1,600 rows.

## Reproduction and limits

Use the [procedure and case definitions](../README.md). The guest ran
Debian 13.8 amd64, kernel 6.12.122 and systemd 257.13 with four vCPUs,
8 GiB RAM, no swap and cgroup v2. Each isolated workload had half a CPU,
64 MiB and 32 tasks. The build used Rust 1.100.0, the stage 1 lockfile
with Youki 0.9.0, a Zig C linker targeting glibc 2.36 and a static musl
fixture. The linker ignored a deprecated optimization setting.

The [six input hashes](trial.sha256) identify the installed application
and test files. The manifest SHA-256 is
`5d08915c0e1802370caec01699c2aed99d2c6b108cfd92e5945165dd8f1baa05`.
The CSV SHA-256 is
`ca49d1b95f6f794c038e58af02cb00e0e64394632bc501fa7055bf6371cd837f`.
Rows follow submission order. `entered` records arrival at the trusted
executor. Gate values 0, 1 and 2 mean waiting, passed and expired.
`late_us` is measured at the successful checker and is empty when no
timer was armed. `elapsed_us` covers the full attempt through verification
and cleanup, including any wait for the predecessor's timer.

Final inspection found no trial processes, workload or timer units,
residual cgroups, mounts or live runtime directories. Private records
remain on the guest. This trial did not test an integrated controller,
host failure, repeated checker failure, hostile workloads or live upgrades.
The lost reply occurs after the library call returns. A crash at every
instruction within that call remains untested. Keep the startup policy
under review.
