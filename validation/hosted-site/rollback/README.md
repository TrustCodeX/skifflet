# Offline engine and OS rollback

[ADR 0088](../../../docs/adr/0088-offline-rollback.md) exercises a
planned handoff on two disposable guests. The site is immutable.
Synthetic orders and notification events belong to the operator fixture.
The trial uses fresh installations and does not migrate an engine ledger.

## Local checks

Use Python 3.11 or newer from the repository root.

```sh
P=validation/hosted-site/rollback
python3 -B -m unittest discover -s "$P"
```

The local suite checks the auditor. Never substitute generated transcripts
for a supervised run. The scripts use the [rebuild helpers](../rebuild/)
and the [paired guest helper](../paired/guest.py).

## Prepare the frozen inputs

1. Start with a private copy of the [ADR 0087 export](../rebuild/README.md)
   and its original run identifier. Verify the original source and
   replacement receipts. Place the run identifier in `run` and keep
   `export/base.json`, `export/tail.json` and `export/witness.json`
   separate. Do not export the prior engine state. Keep a private copy
   outside the virtualization host.
2. Freeze two verified Paçoca Live amd64 roots and the same kernel and
   initrd. The OS owner supplies the versioned system tools, release
   metadata and units. The operator verifies the source revisions and
   installed file digests. Use unregistered media with no enrollment
   material. Mask enrollment, recovery, observation timers and external
   networking. Require `tc-node capabilities` to succeed. The 0.14.0
   root has no recovery executable. On 0.15.0 check `tc-recover status`
   for no armed recovery, no block and no configured policy. Stop if
   the executable, release, loaded kernel or system files disagree.
3. Keep the [previous engine](../power/REPORT.md) and
   [candidate engine](../power/RETURN.md) by SHA-256. Use the same
   controller unit, CLI, private-network helper and verified static A
   image from the rebuild trial. Record checksums before boot. A running
   controller must match its installed path and the expected executable
   hash read through the systemd main process.
4. Reserve two powered-off guests, their distinct existing 3 GiB ext4
   volumes and original optical assignments. Match each guest UUID,
   disk ID, filesystem UUID and network adapter against independent
   inventory before use. Require 1 vCPU, 768 MiB, no swap, credentials,
   external networking or shared folders. Keep the site at half a CPU,
   64 MiB and 32 tasks. Supervise from outside the guests. Abort on a
   running peer, low memory, lost supervision or unexpected state.
   Start above 4,500 MiB available and stop below 3,200 MiB. Use a
   155-second outer guard for each boot.

## Execute one stage at a time

Use a private directory containing the frozen inputs from step 1.
Run the following **before** each stage. The index runs from 0 through
4 in the order specified by the ADR. Each invocation verifies all
previous transcripts and creates a new numbered directory. Failed
or partially populated directories require review.

```sh
python3 -B "$P/audit.py" "$PRIVATE" "$INDEX"
```

- Check both VMs are off. Select A, B, B, B, A respectively. Start and
  end with the previous OS and engine. Use the newer OS for all three
  middle stages, and the candidate engine only at index 2.
- Place the new `rows.json` and `acks.json`, the original `run` file
  and a file called `step` containing the decimal index in the read-only
  payload. Include `roll.py`, `../rebuild/rebuild.py` and
  `../paired/guest.py` together. Follow the verified Live hook and
  installation procedure in the [rebuild trial](../rebuild/README.md).
  Mount only the assigned existing volume at /trial. Never format it.
  Check the OS tool manifest against the running root before launching
  `python3 -IBu ./roll.py` in the payload directory.
- The fixture reconstructs SQLite in a new private directory, verifies
  the prior acknowledgments, deploys the site from local inputs and
  checks the live process. It commits one additional row and outbox event
  atomically. It reopens the database, samples the site 21 times over
  20 seconds, exports the complete ordered rows and stops the workload.
- Save serial output as `guest.log` and supervisor output as `guard` in
  the numbered directory. Use the same UTC clock for every stage. Prefix
  each supervisor record with `S88H`, a UTC ISO 8601 timestamp and
  either `free MIB`, `start`, `ready`, `stable` or `off`. Record start
  before launch, ready and stable upon observing the corresponding guest
  events, and off on confirmed power-off. Sample memory before and after
  these transitions and throughout the boot at gaps shorter than 12 s.
  Restore original media and verify the assignments before proceeding.

## Audit the complete run

```sh
python3 -B "$P/audit.py" "$PRIVATE"
```

Require a fresh controller identity, generation and instance at every
stage. Each guest must retain its own disk. Compare every receipt, payload,
event, revision and image. Reject an overlap, missing probe summary or
shutdown-to-readiness interval over 900 seconds. Verify the raw VM
inventory and the boot media against the trusted inputs separately.
The parser cannot authenticate its inputs, detect an unobserved writer
or establish independent client acknowledgments. Keep raw data private.
