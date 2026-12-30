# Linux 0.20.0-dev.1 · Plan and reconcile a four-service application

[ADR 0058](../../docs/adr/0058-project-reconciliation.md) Linux amd64 experiment.
One operator controls two independent Compose projects on an offline guest.
Each service has at most one CPU, 256 MiB and 64 tasks including probes.

## Local workflow

The following example assumes the reviewed images, model grants and
ephemeral credential sources have already been installed. The automated
trial below manages them for the duration of the run.

```sh
skifflet compose -f shop.yaml up --request initial
skifflet compose -f shop.yaml ps --json
skifflet compose -f next.yaml plan --local --json
skifflet compose -f next.yaml up --expect "$generation" "$revision" --request change1
skifflet compose -f next.yaml restart cache --request clear1
skifflet compose -f next.yaml stop --request pause1
skifflet compose -f next.yaml up --request resume1
skifflet compose -f next.yaml down --request remove1
```

Use the observed generation and current revision from the local plan.
It acquires no reservation. Use a fresh request key for each distinct
operation. Repeat the same key and input to retrieve a committed outcome.
Review `ps` for the current state even when a replay succeeds. Project and
service identifiers survive recreation in this installation. Container
identifiers survive restart. Each start gets a new invocation and each
confirmed creation a fresh instance. Only live helpers contribute to
the internal and loopback binding list. A binding does not prove a
successful application call or interface readiness.
The service revision includes the normalized service, effective UID and
credential version. The project revision and policy epoch are separate.

The controller admits changes to an existing graph. It rejects changes
to identity, network attachments, dependencies or storage that require
a different layout. A changed provider does not imply consumer replacement.
There can be a service interruption. A failed update reports `partial`,
the last committed revision and per-service actions. A correction needs
a fresh plan and request. Application writes remain committed.

## Reproduce in disposable installations

Use the [v0.16 setup](../v0160/README.md), the
[v0.17 driver](../v0170/README.md) and the two private networks from
[v0.18](../v0180/README.md). Use the current Linux executables and **new
private state for each scenario**. Never reuse the published alpha or
an earlier preview ledger. Keep the original two references and blobs
for the inventory project. Install the original v0.16 refs, trial.py
and guest.py under /opt/skifflet-v0160 before generating grants. The
drivers import those files, even in generation mode. Keep the current
parallel_projects.py and policy.py in the builder working directory.
All downloads and fixture assembly occur
outside the guest. No host directory is shared with the VM.

### Shop and inventory

Build the HTTP application and image fixtures in an empty staging
directory. Use the verified PostgreSQL input from v0.16 and the Nginx
and Redis manifests, configurations and layers pinned by the v0.6
image preparation code. These fixture images include real Linux server
binaries with a reviewed configuration. They are private derivatives.

```sh
rustc --edition 2021 -D warnings --target x86_64-unknown-linux-musl \
  -C linker=rust-lld -C opt-level=s -C strip=symbols -C panic=abort \
  validation/v0200/api.rs -o "$stage/billing"
python3 -B validation/v0200/fixtures.py "$pg_blobs" "$server_blobs" \
  "$stage/blobs" "$v0160_stage" > "$stage/live.refs"
```

The last argument points to the v0.16 staging directory with refs and
blobs. The fourth digest in live.refs uses those verified layers and an
API-only configuration. Stage the original layers alongside the new
blobs. The old manifest inherited PostgreSQL volume and signal metadata
and failed admission outside the reviewed IPC image. The builder now
gives the old API its own explicit process configuration. The test uses
that digest for legacy.yaml and the first digest for the upgraded API.
Check the other digests against shop.yaml. A rebuild can change the pins.
Stage the new blobs and live.refs, shop.yaml and shop.py alongside the
earlier scripts. Generate and inspect each revision offline as the
unprivileged builder. Never generate operator grants from arbitrary input.

```sh
python3 -IB policy.py > base.json
python3 -IB shop.py generate < base.json > candidate.json
```

Review and install the generated YAML and candidate.json as hub.json,
root-owned and read-only. Run `python3 -IBu shop.py` as root in the
installation directory. The script creates and removes synthetic secret
sources. The database stays on a private test volume. Only guest loopback
ports 18080 and 18081 are used.

### Storage and interruptions

Prepare base.json as above. For retained.py, follow the
[v0.19 seeded inventory setup](../v0190/README.md) and use its
storage.py grants. Include the pinned, initially empty output directory.
Run `python3 -IBu retained.py` in the installed directory.

The following two independent trials require an explicit engine build
with `--features trial-barriers`. Never distribute this build. Only a
root-owned marker under the private offline state directory can stop
this controller. The driver confirms the test process identity and
targets its pidfd. The default build ignores these markers.

* For interruption.py use the original v0.16 refs and run
  `python3 -IB interruption.py generate < base.json > candidate.json`.
* For population.py use the seeded refs and the storage.py candidate
  as input to `python3 -IB population.py generate`. Include storage.py
  and interruption.py. This scenario deliberately retains one
  quarantined synthetic object for operator inspection.

Review each policy and generated model as above and run its driver
with `python3 -IBu` in a fresh guest installation. Restore the ordinary
engine for all other scenarios.

### Migration and boot simulation

Run `python3 -IBu copies.py` only after shop.py has finished and the
controller is stopped. The script parks the original ledger in the same
private filesystem and temporarily uses copies at the installation path.
It synthesizes an explicit schema-one baseline by removing the boot
tables from a current copy. The exclusive migration checks the deployment
and quiescence and verifies the backup before writing schema two.
The driver restores the original and compares its hash and receipts.
Back up application data independently. An engine backup covers SQLite
metadata only.

## Guest observations

Both projects used verified local images. Only synthetic inputs were
used. The engine and test driver ran on Linux amd64. The opt-in
interruption build was confined to the two controller fault scenarios
below. The earlier concurrent-project driver also interrupts its
ordinary controller while a dependency holds startup.

The final audit covered 71 resolved and clean attempts across eight
isolated ledgers. Each passed SQLite integrity and foreign key checks.
There were no pending receipts and no project outside the down phase.
The v0.16 through v0.19 drivers accounted for 6, 13, 9 and 5 attempts.
The four v0.20 runtime scenarios accounted for 38 more. The copy test
added no attempt.

The same ordinary binaries ran all six standard scenarios. The guest
also passed 82 Rust tests across six test executables. The host passed
21 Python tests. On the final guest check the network snapshot matched,
the tested ports were free and the temporary credential directory was gone.

| Scenario | Observed outcome |
| --- | --- |
| Shop and inventory | Nineteen clean attempts. Six concurrent services, two private projects, no synthetic credential in the checked output, ledger or controller journal. |
| Migration | Fourteen receipts matched before migration, after migration and in the restored backup. A future schema was refused without changing the file. |
| Simulated boot | The stopped project stayed stopped. The interrupted update required review, had no live bindings and refused automatic replay. No new invocation. |
| Retention | Five clean attempts. Retry, restart and stop/up kept one container and private root. Three observed starts had distinct instance and invocation IDs. Image and volume removal were refused while stopped. Another project removed its detached volume. |
| Population | The controller died after copying a seed file. The unpublished volume appeared only in the quarantine list. A second project ran, filled a 1 MiB tmpfs and observed ENOSPC. A new UID could not take its volume. One clean attempt. |
| Controller loss | Thirteen clean attempts. Eight restarts were interrupted and replayed twice. Each key had a single receipt. The writer appended exactly eleven markers across eight starts and three restarts. |

Nginx reached a Rust invoice API backed by PostgreSQL. The first image
committed 100 cents. Upgrading just the API digest introduced Redis.
The first read missed the cache and the next hit it. The observed API
container changed, while its service ID and the other five invocations
remained unchanged. A no-op up reused all four shop services.

A local plan predicted only API replacement for a public environment
change. Execution matched the plan and changed only the API service
revision. An overlapping request and a stale expected revision were
refused. An intentionally unhealthy API left a partial result. The
corrected revision served the same invoice. A deliberate cache restart
preserved the container and changed the instance. The committed total
survived a full down/up. Replaying the earlier update key still returned
the original result. A missing or substituted pgpass file blocked a
subsequent resume until the original was restored.

The first boot simulation driver omitted the inventory interpolation
file during inspection. Providing the explicit public file fixed that
check. The original ledger was preserved through both runs.

The original space test could not access /dev/zero in the restricted
guest. The driver now fills tmpfs from a bounded pipeline without
changing device permissions. It checks the actual write failure.
The engine also refuses insufficient snapshot headroom in unit tests.

| Interruption during restart | Replay | Cumulative markers |
| --- | --- | ---: |
| Before reservation | failed | 1 |
| After reservation | failed | 2 |
| Before ownership transfer commit | failed | 3 |
| After ownership transfer commit | failed | 4 |
| Before start | failed | 5 |
| After verified start | failed | 7 |
| Before receipt commit | failed | 9 |
| After receipt commit | ok | 11 |

A failed operation may already have made application writes. Recovery
neither undoes them nor replays the writer. The last receipt remains
successful even though controller loss withdraws the route.

## Limits

The controller conservatively withdraws routes after ownership loss.
Ambiguous prior work after a changed boot requires operator review.
There is no automatic boot restart, adoption of unversioned databases,
live egress, host disk exhaustion or second-engine comparison in this
trial. A fixed topology and a single local operator remain prerequisites.
Package upgrades and general Docker Compose conformance remain untested.
