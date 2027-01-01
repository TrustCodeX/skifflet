# Rebuild a guest from a logical backup

[ADR 0087](../../../docs/adr/0087-clean-guest-rebuild.md) is a disposable
offline test. Use Python 3.11 or newer. Only the host supervisor can
identify the virtual disks, establish power transitions and verify a clean
replacement. Never run this on enrolled media or customer workloads.

## Local rejection tests

```sh
P=validation/hosted-site/rebuild
python3 -B -m unittest discover -s "$P"
```

The operator fixture keeps a receipt and a synthetic outbox event in
one SQLite transaction with synchronous FULL. It exports a consistent
ordered read after 32 commits, captures eight subsequent rows, and emits
each acknowledgment separately from the logical export. The restored
schema and SQL are fixed locally. A missing or changed row, scope,
payload, sequence, receipt or event fails verification. The operator
owns these records. The immutable site cannot mount them. Nothing sends
mail.

## Supervised run

1. Freeze the [paired static A inputs](../paired/README.md), helper
   `guest.py`, original `controller.service`, reviewed Linux binaries
   and clean Paçoca Live media. Use the same inputs on both guests.
   Follow the [power trial](../power/README.md) inventory, serial logging,
   checksum and resource checks. Keep enrollment masked and remove all
   external networking, shared folders and credentials. Use a new private
   directory on the operator machine for evidence. Record a unique run
   with `python3 -c 'import uuid; print(uuid.uuid4().hex)'`.
2. Identify the source VM, original media and assigned ext4 filesystem
   before boot. Run one guest at a time with 1 vCPU, 768 MiB RAM and
   3 GiB of disk. Start with at least 4,500 MiB of available parent
   memory. Stop below 3,200 MiB or on lost supervision. Bound each guest
   run to 155 seconds. Never format an existing volume.
3. Use a checksum-verified read-only payload with the paired inputs,
   `rebuild.py`, `run` containing the run ID, and `mode` containing
   `source`. In the Live hook check the guest UUID, disk, filesystem,
   lack of swap and lack of a default route. Mount the assigned dedicated
   disk at /trial with nodev,nosuid. Install the original unit, engine,
   CLI, helpers and configuration as in the paired trial. Start the
   system bus. Run `python3 -IBu ./rebuild.py` from the payload root
   instead of running the pressure suite. Keep serial output private.
4. Confirm the source is powered off. Restore its original optical
   medium and keep the guest off. Save the serial transcript as
   `source.log` on a separate machine. Extract into an empty destination.

```sh
python3 -B "$P/audit.py" extract "$PRIVATE" "$RUN"
```

5. Only now create a new VM from the verified Live medium. Allocate
   one new blank 3 GiB disk. Match the creation receipt to the attached
   disk ID, verify the source disk is absent, and check the replacement
   guest UUID, disk geometry and absence of signatures before initializing
   the new filesystem. Require a new UUID and empty filesystem. Keep these
   host-specific operations outside the portable fixture.
6. Build a separate verified payload with `mode` set to `replacement`
   and the three JSON files in `$PRIVATE/export` at the payload root.
   Never copy a prior state directory. Follow step 3 with the new disk
   assignment. The guest rejects a modified backup through the real
   restore function before opening the destination. It then verifies
   the checkpoint, replays the tail, closes and reopens the database and
   starts an empty controller. Confirm exact HTTP content, a fresh
   instance, resource controls and 21 successful samples over 20 seconds.
   Collect `replacement.log`, confirm power-off and detach the payload.
7. For each guest retain a separate supervisor file named `source.guard`
   or `replacement.guard`. Each observation starts with `S87H`, a UTC
   ISO 8601 timestamp and a label. Record `free MIB` before start, during
   execution at gaps below 12 seconds and after shutdown. Record `start`
   just before VM launch, `ready` and `stable` on receipt and `off` on
   confirmed shutdown. For the replacement also record `rejected` and
   `parity` before readiness. Use one clock across both boots.

```sh
python3 -B "$P/audit.py" audit "$PRIVATE" "$RUN"
```

Review the VM assignments, original and final media, engine hashes,
payload manifests and independent shutdown observations separately.
The transcript parser cannot authenticate the observer. Receipts use
a separate serialization from the backup but share a trusted producer
and serial channel. They cannot detect a dishonest producer. The
[customer acceptance contract](../acceptance.md) requires independent
clients, transactions and failure domains.
