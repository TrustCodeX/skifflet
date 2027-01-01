# Private order replication trial

[ADR 0092](../../../docs/adr/0092-replicated-orders.md) tests one
synthetic stream and one trusted, mandatory external sequencer.
The Paçoca guest supervisor runs a separate SQLite endpoint beside
the Skifflet workload. The endpoint checks the static deployment
on every batch. Site code gets no data access. This experiment adds
no storage driver, production API, route or dependency to the engine.

## Protocol

The client supplies a 128-bit key and a synthetic payload. The operator
journal serializes the four fields of each record in sequence order
(key, payload, receipt ID, pending event ID). An order and its outbox
entry commit together in each store. Exact retries reuse the record.
A private client file retains the acknowledged records outside the guests.

The sequencer is the only authority. Keep one process and one serialized
writer for a fresh journal. It persists an increasing epoch, writer and
boot ID before issuing commands. A guest may apply already assigned
records over its trusted link. It has no client listener, signing key
or right to generate orders. A local fence alone cannot invalidate a
disconnected guest. The sequencer rejects its old epoch and checks the
current grant again before replying. A late application can only copy
a previously assigned record. On ambiguous delivery the same logical
key goes through promotion and reconciliation.

An acknowledgment requires a durable assignment and a matching ordered
digest on the current writer. A reachable admitted peer mirrors each
batch before the reply. An unavailable peer leaves the admitted set.
The journal retains payloads for replay. On rejoin, check the local
prefix against the journal and the last observed durable count before
applying anything. Never truncate a divergent replica. Compare all
three ordered exports with the retained receipts after each recovery.

## Operator procedure

1. Obtain approval for both guests, the independent journal, communication
   controls and virtual power cuts. Reserve both guests. Use the existing
   [offline guest checks](../failover/README.md), verified disks, separate
   mounts and opt-in [return profile](../power/RETURN.md). Keep the NIC
   on an isolated internal network without a route, with no shared folders
   or enrollment. Enforce external memory, time and shutdown guards.
2. Stage `orders.py`, `replica.py`, the [site reader](../failover/site.py)
   as `site_reader.py`, [trial.py](../power/trial.py) and the verified
   guest support files on read-only media. Each side uses the same site A
   fixture, expected `revision` and unique per-trial 32-hex `run` value.
   Use distinct `role` values A and B and modes initial and return. Give
   each guest its own engine installation and fresh directory. Verify the
   VM, disk, image and OS before mounting. Never format existing disks.
3. After preparing the engine unit, run `python3 -IBu ./replica.py` in
   the guest payload directory. Wait for a fresh ready marker. Connect
   each local serial pipe to its own authenticated SSH channel. The
   external runner supplies one bounded line exchange per peer. Requests
   are base64 JSON arrays with run, role, nonce, boot and arguments.
   Responses are JSON arrays with the same nonce and a result. The
   transport must restrict access, bind the correct VM, enforce timeouts
   and reconnect after power loss. Encoding supplies no authentication.
4. On the independent machine, call `exercise.exercise` with a new private
   directory, a mapping from role to `Peer(role, run, exchange)`, expected
   revision, hypervisor control and a thread-safe private event sink.
   `control(role, "off")` must wait until that VM leaves the running list.
   `control(role, "boot")` starts it with return media and acknowledges
   boot initiation. Never switch the writer in either callback. The
   single write worker makes that decision from channel failure.
5. Stop on a failed invariant. Keep the private journals, receipts and
   device logs. Shut down both guests, verify original settings and
   remove only the trial helpers. A failed run needs investigation and
   a fresh directory. Do not resume from an unverified sequencer.

Run `python3 -B -m unittest discover -s . -p test_orders.py` in this
directory for local storage and failure controls. Private adapters,
credentials and host assignments stay outside the repository.
