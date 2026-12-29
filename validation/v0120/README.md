# Compose for OCI applications · Linux 0.12.0-dev.1

Use the same controller and binaries for both projects. The engine reads
service names, commands, dependencies and publication from the normalized
project. It does not select a launcher by application name.

| Project | Private request | Guest access |
| --- | --- | --- |
| [invoices](compose.yaml) | api → sales:7070 on invoices_backend | 127.0.0.1:18080 → api:8080 |
| [reports](private.yaml) | worker → ledger:7070 on reports_default | None |

Both projects run Node.js and Python with SQLite. The [guest results](RESULTS.md)
cover independent starts, ordinary shutdown, lost controller and replay.

## Try the examples

Use the matching Linux CLI and controller in a disposable guest. The
[operator policy](hub.json) enables OCI Compose, private networking,
explicit commands and loopback publication. The policy restricts image
sources to the two example repositories. The example uses synthetic
inputs only. The controller keeps arguments and environment values in
private state. Never put credentials in the files.

Preload the exact platform digests in the restricted import phase below.
After verifying firewall restoration, start the controller with
`SKIFFLET_OFFLINE=1`. Confirm that `skifflet info` advertises
`oci-compose`. Run these commands from the directory containing both files.

```sh
skifflet compose -f compose.yaml config
skifflet compose -f compose.yaml plan --local
skifflet compose up -d
skifflet compose ps
curl --noproxy '*' http://127.0.0.1:18080/invoice
skifflet compose logs api
skifflet compose down

skifflet compose -f private.yaml up -d
skifflet compose -f private.yaml ps
skifflet compose -f private.yaml logs worker
skifflet compose -f private.yaml down
```

A started service can still be opening its application socket. Retry the
HTTP request until the body reads `total=100`. The worker logs `private 100`
after its first successful request. The service DNS names belong to the
private network and the published loopback address belongs to the guest.

## Supported subset

- One named project at a time, one or two services, one invocation per
  platform digest and one private network. Use the implicit default
  network or declare an internal bridge and attach every service to it.
  A DNS label starts with a lowercase ASCII letter, ends in a letter or
  digit, may contain hyphens and is at most 63 bytes. Avoid `localhost`.
- Pin public images by platform digest and use `pull_policy: never`
  and `read_only: true`. The existing image entrypoint is retained.
  A literal list replaces the command. Omitting it requires permission
  to use image defaults. The private resolver needs a real /etc directory
  without an existing resolv.conf.
- Use `mem_limit` in MiB with suffix m, quoted decimal `cpus`, integer
  `pids_limit` and authorized literal environment mappings. Limits follow
  the [application profile](../v0100/README.md). The YAML reader accepts
  short synthetic values for REPORT, LANG, CACHE_LIMIT and SITE_NAME.
  The controller independently checks allowed keys. The entire normalized
  request must fit in 2,048 bytes.
- Use required `depends_on` edges in list form or with
  `condition: service_started`. Dependencies must form an acyclic graph.
  Running process evidence controls startup order. Application readiness
  is a separate check. The project startup budget is 15 seconds.
- The optional TCP mapping uses guest 127.0.0.1 port 18080 and one
  unprivileged container port. The [relay limits](../v0110/README.md#contract)
  still apply. Omit ports for a fully private project.
- `config` and `plan` do not launch services. `plan --local` also
  checks platform digests in inventory. Actual admission still checks
  the source repository, image content, command and policy, then reserves
  the listener. A successful plan cannot guarantee that a port stays free.
- Use the original file for teardown before changing an active revision.
  Both `up` and `down` accept `--request KEY`. Replay returns the original
  operation result. Check `ps` for current state. After controller loss,
  allow reconciliation to finish, run `down`, then issue a fresh `up`.

This profile excludes builds, implicit pulls, volume mounts, multiple
networks, external traffic, replicas, health-based dependencies and
automatic restarts. Earlier reviewed projects use their own profiles.
The examples exercise the native CLI. Docker Engine API compatibility
and general Docker Compose conformance remain separate work.

## Reproduce the automated trial

Use a fresh Debian 13 amd64 guest and the [private network prerequisites](../v0110/README.md#reproduce-the-guest-checks).
Build this revision. Use skifflet-v0120 for the installation, state and
runtime directories. Install the four binaries, importer, images.json,
restricted hosts file, [policy](hub.json), both YAML files and
[trial.py](trial.py). Generate these two shared harness modules from
the repository root and install them as root-owned files with mode 0444.

```sh
sed 's/skifflet-v080/skifflet-v0120/g;s/MemoryMax=192M/MemoryMax=2G/g;s|else "IPAddressDeny=any",|else "IPAddressDeny=any", *([] if online else ["IPAddressAllow=127.0.0.1/32 10.42.0.0/24"]),|' \
  validation/v080/trial.py > guest.py
sed 's/skifflet-v0110/skifflet-v0120/g' validation/v0110/trial.py > network_guest.py
```

1. Leave the state directory absent and the guest loopback port free.
   Check the platform manifests independently. Follow the [temporary
   registry restrictions](../v080/README.md#reproduce-the-trial) for
   the unprivileged importer with at most 120 seconds of timed HTTPS.
   Run `sudo python3 -IBu /opt/skifflet-v0120/trial.py pull`.
2. Remove temporary access even on failure and independently verify the
   firewall digest. The trial script does not edit firewall rules.
3. Run `sudo python3 -IBu /opt/skifflet-v0120/trial.py run`. This kills
   the trial controller once, checks recovery and retires both images
   after success. Do not run manual examples during the automated trial.
