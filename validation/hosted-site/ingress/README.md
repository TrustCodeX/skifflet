# Single-origin HTTPS trial

This is the isolated [ADR 0091](../../../docs/adr/0091-public-ingress.md)
fixture. It has no production routes, customer data or write operations.
The Gateway example only accepts a GET for a fresh 128-bit hex challenge.
The site serves the fixed eight-byte fixture. A local reader compares
the live catalog and binding with its original snapshot and reads the
workload for every response. Neither client input nor a destination
crosses the Unix socket. The connector is the only peer in the Gateway
loopback namespace with outbound access. Forwarded protocol is meaningful
only inside this boundary.

## Local checks

From this directory run

```sh
python3 -B -m unittest
bash -n edge.sh
cd ../../../gateway
cargo test --locked --features static-lab --example public_site
cargo clippy --locked --features static-lab --example public_site -- -D warnings
```

## Operator procedure

1. Obtain separate agreement for the two guests, DNS and faults. Use two
   distinct machines, empty per-run directories on their verified disks
   and the [static return profile](../power/RETURN.md). Leave the virtual
   link disconnected. Refuse shared folders, enrollment, swap, other
   runtimes, forwarded ports and unexpected disk, VM, OS or binary hashes.
   Monitor available parent RAM throughout and abort before the 3 GiB floor.
   Use external time limits and restoration guards independent of the client.
2. Prepare read-only media as in the [paired site run](../failover/README.md).
   Use the same site A content on each guest. Include the verified
   `guest.py`, [trial.py](../power/trial.py) and [site.py](../failover/site.py)
   as `site_reader.py` alongside the two guest scripts here. Supply a
   private `authority`, approved `revision`, unique 32-hex `run`, and
   `mode` of `initial` or `return`. Build the Linux amd64 example with
   the locked static-lab feature, stage as `gw91` and verify the pinned
   connector as `cloudflared91`. Check the allowlist against the provider
   before a new run. Never put credentials on the media.
3. After disk verification and mounting the trial root, execute
   `bash edge.sh "$iface"` then `python3 -IBu ./placement.py` in the guest
   payload directory. Only connect the NAT cable after a fresh isolated
   marker from this boot. Use a private serial channel to deliver a
   disposable connector token to RAM. Zone access stays outside the VM.
   Preserve the private console identity record per boot.
4. Bind only an unused temporary hostname on a dedicated replicated tunnel
   to HTTP loopback port 18791 with a final deny rule. Publish the proxied
   record only after readiness. Test each placement alone, forbidden paths,
   browser TLS and both absent. Freeze the configuration for paired reads.
5. From an independent machine use `umask 077` and
   `python3 -B sample.py "$authority" private.jsonl`. Stop with
   `touch private.end`. Retain all attempts. Compare wall duration and
   monotonic elapsed time to detect suspension. Transport timeout applies
   per operation. Reject a trace with overdue requests or missing samples.
   Join opaque response values to verified private placement records before
   counting successes. Reject unknown or reused values.
6. Capture cut request, verified hypervisor power-off, restart request and
   boot acknowledgement on the same monotonic clock. Cut a recent responder,
   hold it off for over 30 seconds, then cold boot with the same installation.
   Verify fresh ownership and public readmission before reversing direction.
   Exclude browser probes from the timed series. Never steer the client.
7. Stop the guests and retire the exact temporary DNS record and tunnel.
   Check the original media, disk identity, network and serial settings.
   Publish only elapsed times, aliases and outcomes. Keep provider, console,
   hardware, addressing and credential records private.
