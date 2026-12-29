# Stateful OCI Compose · Linux 0.13.0-dev.1

The [invoice example](compose.yaml) runs a Node.js HTTP API and a Python
service backed by SQLite on a private network. Both use the Linux amd64
digests from [0.12](../v0120/README.md). The only published address is
guest loopback. Use synthetic data in a disposable guest.

## Try it

Preload the two digests as described below. Start the matching controller
with the [restricted policy](hub.json) and SKIFFLET_OFFLINE=1. Check for
the stateful-compose capability. From the example directory run

```sh
skifflet compose -f compose.yaml plan --local
skifflet compose up -d
skifflet compose ps
curl --noproxy '*' http://127.0.0.1:18080/invoice
skifflet compose down
skifflet volume inspect invoices_ledger
skifflet compose up -d
curl --noproxy '*' http://127.0.0.1:18080/total
skifflet compose logs api
skifflet compose down
```

Each request to /invoice commits another 100 units. The /total endpoint
only reads the balance. A new API process needs a moment to bind its port
after startup. Use /pause and /resume to toggle the database readiness
response. Watch the health and restart columns separately.

## Scope and ownership

- Set allow_stateful_compose explicitly in addition to allow_oci_compose
  and allow_private_network. Enable allow_loopback_publish for this example.
  The CLI and engine must agree on the 4096-byte request limit. Start with
  fresh state. Never put secrets in the project or command arguments.
- A service must specify read_only. False selects a private copy with
  /work writable by UID 65532. Every replacement starts from the verified
  image and discards the old copy. This differs from a Docker container
  restart that keeps its writable layer.
- A service with a read-only root may instead attach one exclusive local
  volume at /data. The project and service own it across down and up.
  Only an empty directory or one regular SQLite database with a lowercase
  volume-style basename and .db suffix up to 64 MiB passes detached
  inspection. Storage has no filesystem quota. The size check applies at admission.
  Unexpected files including crash journals require operator inspection.
  There are no host binds or implicit volume deletions. After down, check
  the recorded ID before deliberately retiring a volume with
  `skifflet volume rm invoices_ledger --id EXPECTED_ID`.
- The literal CMD form in the example selects the embedded supervisor.
  PID 1 probes GET /health on the declared service loopback port every
  second after the previous check completes. Require HTTP/1.0 or HTTP/1.1
  status 200, complete headers and connection close within one second
  and 4096 bytes. Two consecutive failures report unhealthy. The engine
  checks the supervisor's process identity and a boot-clock timestamp
  in its Linux task name. A stale sample cannot release a held consumer.
- service_healthy gates initial admission. A subsequent failure of a live
  probe leaves both processes alone. The controller replaces a failed
  main process only for on-failure:1 or on-failure:2. Exhaustion stops the
  project. Use down and a fresh up to begin another generation. Request
  replay retains the original receipt. Use ps for the current state.
  The no policy is the default. There is no automatic controller failover.

See the [guest report](RESULTS.md) for observed behavior. This is a
bounded developer preview of the native CLI and API.

## Reproduce the automated trial

Use a fresh Debian 13 amd64 guest and the [private network prerequisites](../v0110/README.md#reproduce-the-guest-checks).
Build this revision. Use skifflet-v0130 for the installation, state and
runtime directories. Install the four binaries, importer, images.json,
restricted hosts file, [policy](hub.json), compose.yaml and
[trial.py](trial.py). Generate these two shared harness modules from
the repository root and install them as root-owned files with mode 0444.

```sh
sed 's/skifflet-v080/skifflet-v0130/g;s/MemoryMax=192M/MemoryMax=2G/g;s|else "IPAddressDeny=any",|else "IPAddressDeny=any", *([] if online else ["IPAddressAllow=127.0.0.1/32 10.42.0.0/24"]),|' \
  validation/v080/trial.py > guest.py
sed 's/skifflet-v0110/skifflet-v0130/g' validation/v0110/trial.py > network_guest.py
```

1. Leave the state directory absent and the guest loopback port free.
   Check the platform manifests independently. Follow the [temporary
   registry restrictions](../v080/README.md#reproduce-the-trial) for
   the unprivileged importer with at most 120 seconds of timed HTTPS.
   Run `sudo python3 -IBu /opt/skifflet-v0130/trial.py pull`.
2. Remove temporary access even on failure and independently verify the
   firewall digest. The trial script does not edit firewall rules.
3. Run `sudo python3 -IBu /opt/skifflet-v0130/trial.py run`. The script
   injects failures only into the example API. It checks the database after
   shutdown and retires the trial volume and both images after success.
   Keep manual examples separate.
