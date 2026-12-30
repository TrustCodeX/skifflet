# Linux 0.21.0-dev.1 · Native Compose interoperability

**Partial for the invoice shop.** On 2026-12-30 two independent Linux
guests ran the same [project](shop.yaml) with their own CLI and engine.
Both committed one invoice, updated only the API and retained 100 cents
across ordinary teardown. They differed on published ports and anonymous
volumes. This is a developer preview and covers one application.
The [earlier parsing baseline](BASELINE.md) uses different versions.

## What ran

| Item | Observed input |
| --- | --- |
| Host | Windows, VirtualBox 7.2.8 r173730, separate NAT guests with management forwarded on host loopback |
| Each guest | Debian 13.8 amd64, kernel 6.12.122+deb13-amd64, four vCPUs, 8 GiB, cgroup v2 |
| Candidate | Native Skifflet CLI and engine 0.21.0-dev.1 at `226d38a2cd30032fcb26015be01eeec305a3983e`, private Unix API [0, 2], no Docker daemon |
| Reference | Docker CE and CLI 29.9.3, Compose 5.8.1, containerd.io 2.4.3, client and server API 1.56, overlayfs and systemd |
| Project | [Fixture revision](FIXTURE.md) `aca75b61505897e966135aa3a7493f6c5e45a07d`, no overrides, profiles or .env |
| First file SHA-256 | `5c4bc833a1548cccae2222316c0e4955771a75e2b0a7db4a9650295ac22b14ac` |
| Updated file SHA-256 | `b6c56516e7aa0b346d7734a771c53cba9043e94fc07b7d00ecdea68847488b71` |
| Normalized initial model SHA-256 | `a0e2895ddade962648dbd9d790c955e28490fc7360f881539951669a56685af1` |

After rebasing onto the merged documentation, both Git trees matched
the tested candidate and fixture trees byte for byte.

The reference used Docker's signed Debian trixie stable package index
dated 2026-12-16. We checked the InRelease signature against fingerprint
`9DC858229FC7DD38854AE2D88D81803C0EBFCD88`, the compressed index hash
and all four package digests before extracting them on the clone.
No registry was used at runtime. The [fixture](FIXTURE.md) records the
derivation of each platform manifest. The three complete digests are in
[shop.yaml](shop.yaml). Both native image lookups matched before launch.

## What matched and what differed

Two complete runs with fresh state and new synthetic credentials produced
the same application, identity, binding and volume observations. The
second run also checked the data directory's device and inode, the
mounted secrets, the Docker bridge driver and the exact TCP denial.
Verdicts use [ADR 0038](../../docs/adr/0038-docker-conformance.md).

| Check | Skifflet | Docker Compose | Verdict |
| --- | --- | --- | --- |
| Resolved settings for both revisions | Same normalized project | Same normalized project | Verified |
| Delayed PostgreSQL | API held | API created, waiting | Verified dependency gate |
| Routing and DNS | Nginx → API → Redis and PostgreSQL | Same | Verified |
| Direct edge → database IP, TCP 5432 | Network unreachable | Network unreachable | Verified |
| Guest request to 127.0.0.1:18080 | HTTP 200 through Nginx | Connection refused | **Partial** |
| POST then two reads via Nginx | ID 1, 100 cents miss then hit | Same | Verified |
| Repeat up | Zero replacements or restarts | Same | Verified |
| API environment change | Only API replaced, updated site, 100 cents hit | Same | Verified |
| Restart cache | Same container, new instance, 100 cents miss then hit | Same | Verified |
| Ordinary down and fresh up | Four new containers, 100 cents miss | Same | Verified |
| Retained volumes after first and second down | 1 then 1 | 3 then 5 | **Partial** |
| File secret delivery | Pinned, read-only directory | Read-only file mount | **Partial** |
| Final down | No active services or added TCP listeners | Same | Verified |
| Original Docker clients against Skifflet, faulty controllers, boot, performance | Untested | Outside trial | Untested |

**Port publication.** The reference configuration and requested host
binding contained 127.0.0.1:18080. In the pilot the runtime showed
`8080/tcp: null`. Both full trials found no active mapping or listener
and the host connection was refused at all five samples. Docker ran
with only internal project bridges, forwarding disabled in the guest,
no default bridge, IP masquerading off and the userland proxy enabled.
We did not vary those settings to isolate a cause. This result applies
only to this profile. No tunnel, proxy workaround or YAML edit was used.

For a separate application comparison, both drivers sent invoice requests
through the Nginx **network namespace** on 127.0.0.1:8080. Each observer
entered only the network namespace, dropped to UID/GID 65528 and used
the guest Python interpreter. The HTTP behavior row cannot establish
guest publication. Probes from the frontend to the database's actual
private address returned errno 101 in the second run. There was no
database listener on the guest. No service had an IPv4 or IPv6 default
route. Service names worked through each native resolver. Negative DNS
response timing was excluded from health checks.

**Storage.** Both cases kept the named SQL volume at /data through
ordinary down. Docker also created one anonymous volume per billing
container at the image's declared /var/lib/postgresql/data target. We
found four empty anonymous volumes after two lifetimes. Skifflet's
reviewed IPC profile suppresses this empty image volume. The reference
count excludes all other applications. Explicit disposal between trials
was separate from the measured down commands.

**Isolation.** Every sampled service had a read-only root, zero effective
capabilities, a separate network namespace, one CPU and 64 tasks.
PostgreSQL used UID 70 with 256 MiB, the API UID 65532 with 96 MiB and
Redis and Nginx UID 65528 with 96 MiB each. We checked live cgroup limits.
The two recipients each saw only their own read-only 0400 secret under
/run/secrets, with matching file UID. Only Skifflet required a revision
grant. SQL rejected the API's missing-password control. Skifflet accepts
only the reviewed operator file pattern for this secret form.

**Pilot corrections.** A dynamically linked init failed on minimal roots.
The harness now checks for a static amd64 ELF helper. PostgreSQL's
`samenet` rule required interface enumeration blocked by the candidate,
so we rebuilt the shared fixture with explicit private ranges and SCRAM.
Nginx on Skifflet logged denied io_setup and socketpair operations.
The tested HTTP requests passed without relaxing the sandbox. Asynchronous
I/O and multiprocess operation remain unqualified.

The final candidate ledger passed SQLite integrity checks. All ten
attempts were clean. Temporary credentials disappeared, and the synthetic
value was absent from the final reports, the candidate ledger and the
checked service journals. The original firewall hash matched its initial
value. The candidate controller stopped and the reference clone powered
off. Private lab state was kept apart from earlier previews.

## Replay in a disposable lab

Follow [the build and operator instructions](FIXTURE.md). Install run.py
alongside policy.py on each guest, with root ownership and mode 0444.
Use isolated networks and a dedicated guest for each suite. The runner
assumes no competing process or project. It changes and tears down the
shop and requires root for local inspection. Never point it at a shared
daemon. Give each fresh run a new private state directory or clean guest.

Use the candidate service settings below on a clean guest with the
reviewed binaries and policy. The reference command assumes the verified
Docker binaries under /opt/reference/usr/bin and the Compose plugin in
the system plugin search path. Run each block on its respective guest.

```sh
cd /opt/skifflet-v0210
systemd-run --unit=skifflet-v0210 --collect --setenv=SKIFFLET_OFFLINE=1 \
  -p Type=exec -p RuntimeDirectory=skifflet-v0210 -p RuntimeDirectoryMode=0700 \
  -p StateDirectory=skifflet-v0210 -p StateDirectoryMode=0700 -p UMask=0077 \
  -p LimitCORE=0 -p MemoryMax=2G -p TasksMax=48 -p Restart=no \
  -p IPAddressDeny=any -p 'IPAddressAllow=127.0.0.1/32 10.42.0.0/23' \
  /opt/skifflet-v0210/skifflet-engine controller
```

```sh
systemd-run --unit=reference021 --collect \
  --setenv=PATH=/opt/reference/usr/bin:/usr/sbin:/usr/bin:/sbin:/bin \
  /opt/reference/usr/bin/dockerd --bridge=none --host=unix:///run/docker.sock \
  --feature=containerd-snapshotter=true --userland-proxy=true --ip-masq=false --group=root
/opt/reference/usr/bin/docker load -i shop.tar
```

Supply the same one-use 64 lowercase hex characters and a newline over
protected stdin to both runs. Never include the value in argv, the
environment or evidence. In /opt/skifflet-v0210 run the appropriate
command below with assertions enabled. Keep progress and the last JSON
line private. Check the exit code before using the report.

```sh
umask 077
python3 -IBu run.py skifflet > candidate.log
python3 -IBu run.py docker > reference.log
```

The runner uses `up -d --pull never` on Docker. For Skifflet it uses a
unique request key for each mutation and adds `--expect GENERATION REVISION`
to the update. It compares stable container IDs separately from process
instances (native instance ID or Docker StartedAt). Run the following
offline after collecting both private logs.

```sh
tail -1 candidate.log > candidate.json
tail -1 reference.log > reference.json
python3 -IB validation/v0210/compare.py candidate.json reference.json
python3 -IB validation/v0210/test_compare.py
```

The comparator maps CPU to numeric units, memory and tmpfs to bytes,
short secret references to their default target, missing secret names to
project-scoped names and omitted drivers to bridge. It preserves list
order, effective commands, health conditions, dependency names, ports and
users. A mismatch in the expected shop lifecycle, reviewed normalized
model or input hashes fails the comparison. Published ports and retained
volume counts have their own verdicts. Inspect them even on exit zero.
Stop both transient services on their respective guests and audit
listeners, journals and retained resources before retiring the lab.
