# Paired guest storage and virtual power loss trial

[Manual-review baseline](REPORT.md) · [Opt-in recovery results](RETURN.md)

This is a destructive, operator-controlled lab procedure under
[ADR 0085](../../../docs/adr/0085-guest-storage-and-power-loss.md).
Never point it at a production guest, customer data or a shared disk.
The hosted site has **no writable volume**. Its ledger belongs to the
engine. The separate SQLite fixture belongs to the operator. It exercises
filesystem durability without granting a site access to product data.

## Review the inputs

Use Python 3.11 or newer. Run the local rejection tests without starting
any guest.

```sh
P=validation/hosted-site/power
python3 -B -m unittest discover -s "$P"
```

For the original baseline, pin the Linux engine and CLI to the reviewed source
`17e9081a7ca461913b5b6a40cf1ca4c87a10a5de`. Pin the
[paired fixtures](https://github.com/TrustCodeX/skifflet/tree/3c33a8d4c69e14125b4d491bd745d2840d3e81f3/validation/hosted-site/paired)
to the matching trial input. Follow that build procedure and use its
`guest.py`, `controller.service` and the **static** OCI inputs only.
Verify hashes independently before boot. Reject a different build, image
or controller configuration. Do not invoke the pressure runner.

Use two disposable Paçoca Live amd64 guests with enrollment removed and
masked, no swap, external network, port forwarding, shared folders or
clipboard. Keep the test interfaces down. Each guest has one vCPU, 768 MiB
RAM and a unique, pre-existing 3 GiB ext4 disk on /dev/sda. Use only disks
reserved for this trial. Do not format or populate them from a snapshot.
Record VM and disk IDs, the DMI product UUID and filesystem UUID from a
read-only inventory boot. Verify both assignments against the hypervisor
before each start. Duplicate, missing or ambiguous identities block the run.

## Stage each guest

Create hash-verified, read-only payloads for a fresh alphanumeric run
identifier. Each contains `trial.py`, the paired helper, the corresponding
`static/` directory and `assignment.json`. Supply the following fields.

| Field | Expected value |
| --- | --- |
| run | Unique identifier shared by this pair of boots and its observer |
| side | a or b |
| vm | The assigned DMI product UUID as exposed in the guest |
| fs | Assigned filesystem UUID |
| peer | Other guest's filesystem UUID, used only as a rejection control |

Add a file named `mode` containing either `cut` on the target or `witness`
on the other guest. Prepare a second medium for the target, with only
`mode` changed to `return` and a new checksum manifest. Never infer initial
provisioning from missing state. A return boot requires the original files.

In the verified Live boot hook, check the guest OS, cgroup v2, absence of
other engines, device size, preassigned label, no default route and no swap.
Mount the payload read-only, verify every file and emit `S84-verified`.
Install the paired unit and trusted helpers in the same paths as the
paired trial. Start the system bus. Leave the controller stopped and its
state directory empty with mode 0700. Do not mount /trial manually.
From the payload root run `python3 -IBu trial.py` as the guest operator.
Bound the hook with an external timeout. Send output to a private serial
file. Emit `S84-complete` only on success and power off on exit.

The runner checks assignments before mounting, exercises wrong VM and
peer disk identities and verifies the block device behind the mount.
It checks a read-only root and the visible file tree through the site's
process root. It verifies its own asset marker and excludes the operator
database and engine ledger. These checks do not model a hostile hypervisor
or demonstrate isolation from every other storage path.

## Optional one-shot return under ADR 0086

The original procedure above describes the manual-review baseline.
Rebuild the engine and its Linux tests from the ADR 0086 implementation
with `pilot-private-netns` and the locked workspace. Retain the same
static images, CLI and network helpers. Use new directories for this new
binary. Before checksumming each read-only payload, add this line under
`[Service]` in the paired controller unit, substituting the assigned
lowercase UUIDs from the independent inventory.

```ini
Environment=SKIFFLET_HOSTED_BOOT=once:<guest-dmi-uuid>:<filesystem-uuid>
```

Use the identical verified unit on both boots. The operator must provide
a dedicated mounted state directory with the expected filesystem visible
under /dev/disk/by-uuid. Missing or changed assignments, state or policy
block automatic recovery. This opt-in belongs to the unit, never to the
site or the client. The engine checks the original deployment and reserves
a new invocation on a fresh network. It has no second retry for that
generation. Preserve the review hold on ambiguous state.

For this variant only, after `data` in step 4 require `ready` within a
30-second guest startup budget. Record the independent observer's
`ready` timestamp on receipt. An `unavailable` result fails the gate.
Require distinct invocation and instance identities from the live catalog,
a new workload process in the verified cgroup, the same image and revision,
and the expected body over the published port. Recheck the root view
and operator storage visibility. The subsequent 41 probes must all succeed
without replacing that process. Run normal teardown only after the return
measurement. Retain the neighbor and receipt requirements unchanged.

## Independent host procedure

Use a supervisor outside both guests. Reserve at least 5,400 MiB before
starting. Sample available host physical memory about once a second,
including while waiting for guest events. Stop the pair on a reading
below 3,200 MiB, observer loss, guest error, wrong neighbor response or
six-minute deadline. Limit cleanup to the two preverified VM IDs.

1. Start the witness guest first. After the first correct HTTP probe,
   record `watch` and start the target. The witness makes 181 probes over
   180 seconds, including a final identity and database check.
2. Wait for the target's `ack` and `armed` records. Save the exact serial
   acknowledgment line as `ack.txt` outside both guests **before** the cut.
   It covers 32 individually committed random records under SQLite WAL
   with synchronous FULL. The next insert remains uncommitted.
3. Confirm both VM IDs are still running. Record `cut`, hard power off
   only the target without guest shutdown or saved state, confirm it is
   off and record `off`. Preserve its serial output as `cut.log`.
4. Switch only the target's payload medium to the verified return variant.
   Record `start` and cold boot it on the original disk. Record `data`
   on receipt of the readback and `result` on the return event. Preserve
   `return.log`. Never invoke a second pull, up, migration or ledger reset.
   Engine startup is driven by the lab hook on both boots. The site gets
   no operator repair. Observe the project and 41 HTTP attempts over 40
   seconds. A review hold blocks automatic site recovery.
5. Record `observed` when the witness confirms its original instance and
   records. Save its serial file as `witness.log`. Verify both guests off,
   then record `finished`. Repeat on fresh directories with roles reversed.

Keep a separate private directory per direction. Write `guard.log` with
UTC ISO 8601 timestamps followed by a space and either `free MIB` or the
stage and side. The final `finished` line has no side. Preserve the
original host inventory, media hashes, boot events and power transitions
for manual review. The parser cannot authenticate the inputs or prove a
physical power failure. It rejects monitoring gaps of 12 seconds or more.

```sh
python3 -B "$P/audit.py" "$RUN_A" "$RUN_B"
```

A nonzero exit includes the case where records survive and the site stays
unavailable. Never translate a database check into a service or product
qualification. Physical storage isolation, customer requests, disaster
recovery and paid use remain separate [launch gates](../acceptance.md).
