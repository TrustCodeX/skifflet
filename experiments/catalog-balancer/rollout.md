# Move the private HTTP pilot to native catalog evidence

This procedure applies to the synthetic, stateless pilot in
[ADR 0080](../../docs/adr/0080-native-catalog-rollout.md). It assumes two
healthy, previously enrolled replicas and an independent receiver. The
existing project supervisor can recreate its one service from an approved
offline image. Do not apply this procedure to a stateful project.

## Prepare

1. Verify both relays, matching application digests, time synchronization,
   probe results and alternating responses through the private edge.
   Record instance identities and the start of the measurement window.
2. Stage the matching controller and CLI with the pilot network feature
   and the new publisher. Verify hashes, file ownership, free space, unit
   dependencies and the complete offline image. Do not grant the relay
   access to the engine socket. Keep the publisher on its existing local
   socket with no external networking.
3. Prepare an operator-owned source file with only the existing host,
   project and image keys. Preserve the old file for rollback. The CLI
   now needs the project name alone. Review the
   [native API requirements](../../validation/catalog-native/README.md).

## Change one node

Keep an independent operator session on the edge. Start a bounded observer
there and save the output privately. From this directory, for replica B,
run the following in a protected location.

```sh
umask 077
python3 -I exercise.py B --replacement > replacement-B.jsonl
python3 -I audit.py B --replacement < replacement-B.jsonl
```

While observation runs, interrupt only the selected publisher. Schedule
a bounded local restart guard before the interruption. Wait until the
edge observes expiry and only the peer is eligible. Require several
successful peer responses before proceeding. A publisher interruption
alone leaves the application and relay running.

Stop the project through its supervisor and stop the matching controller.
Verify the workload unit and loopback listener are gone. Preserve the old
binaries, helpers, policy, source mapping, publisher and closed state
directory in a protected rollback set. Leave the local measurement service
and relay running. Preserve the relay's runtime directory mount.

Use a fresh private state directory at the expected path. Install the
new engine, CLI, publisher and source mapping. Start the controller and
project using the original offline policy and verified image. Require a
new identity, matching image digest and live service, a read-only root,
the original UID and cgroup limits, private networking without a default
route, the expected loopback binding and the correct HTTP response.
Start the publisher and compare its report to the engine catalog. Check
the original evidence age, binding, instance, invocation and revision.
Require two successful independent probes and alternating responses
before proceeding to A. The edge configuration stays unchanged.

If any check fails, hold the next change. Keep the affected route
withdrawn. Stop its project and controller before setting aside any new
state. Restore the entire matching previous set, including the old source
format and closed ledger. Revalidate that host as a new candidate. Never
open the old ledger with the new binary or the new ledger with the old one.

## Exercise automatic failover

After both replacements, repeat the observer without `--replacement`.
Stop just the corresponding publisher for approximately 30 seconds using
a local restart guard. Check local HTTP directly during expiry. Keep the
application running. Require the same instance to return automatically.
Repeat for the second host only after normal balancing resumes.

The observer brackets each synthetic GET with catalog reads. Count
peer-only samples when both reads identify only the same peer, including
the admission delay after evidence returns. Reject failed GETs, changes
to the peer, missing expiry, absent probe gating or lost alternation.
Keep host identifiers and raw observations private. Record workload
counter resets and separate the test windows in later comparisons.

## Observations

Two Linux amd64 nodes ran the same synthetic image with independent
application revisions and counters. Both controllers and CLIs came from
the same build. The receiver stayed active throughout. Its existing
wire contract handled both source types during the mixed-version window.

| Window | HTTP 200 / sampled GETs | Served by the sole eligible peer | Last eight responses |
| --- | ---: | ---: | --- |
| Replace B | 232 / 232 | 63 / 63 | BABABABA |
| Replace A | 116 / 116 | 57 / 57 | ABABABAB |
| Interrupt native publisher B | 184 / 184 | 50 / 50 | BABABABA |
| Interrupt native publisher A | 107 / 107 | 51 / 51 | ABABABAB |
| Total | 639 / 639 | 221 / 221 | |

Each replacement changed only the target instance. Both subsequent
publisher tests retained the two live instance IDs. Direct local HTTP
responded while the corresponding report was expired. Of the 101
peer-only samples during those two tests, 81 were during expiry and 20
were during readmission. The edge reported zero retries and zero
unavailable responses at the final check. Both local probes were healthy.

Each node retained a separate closed previous ledger and installation.
Both new workloads ran as the approved non-root UID, with a read-only root,
a separate network namespace without an IPv4 default route, half a CPU,
64 MiB of memory and 32 tasks. The local publisher and CLI agreed on
the actual instance, revision, invocation, binding, image and health.
The two local measurement services kept their original process lifetimes.

The original rollout sampler used the same before/GET/after sequence as
the observer above. The publisher drills used the updated observer.
The offline audit passed on all four private captures. Counts exclude
local probes and catalog queries. The request windows include setup time
and have different durations. They cannot establish continuous availability,
behavior on host loss or recovery of the single edge. No reboot, rollback
or persistent application data migration was tested.
