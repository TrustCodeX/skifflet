# Compose billing API · Linux 0.15.0-dev.1

The [project](compose.yaml) runs PostgreSQL and a [Rust HTTP API](billing.rs)
on the same verified PostgreSQL 16 Alpine amd64 image. The API calls psql
over the private DNS name `db`. Each POST creates a synthetic invoice for
100 cents and returns its ID. GET returns the committed total in cents.
See the [guest report](RESULTS.md).

This developer preview is for an isolated disposable guest. The API has
no HTTP authentication or TLS. It uses the PostgreSQL administrator role
for a fixed set of SQL statements. Never connect it to a production
database. POST requests are intentionally additive.

## Review the configuration

From this directory with the matching Linux CLI, review the public plan
without starting the engine.

```sh
skifflet compose --env-file public.env -f compose.yaml config --format json
skifflet compose --env-file public.env -f compose.yaml plan --json
```

Use `--env-file .env` before `-f` to select an explicit file like
[public.env](public.env). There is no automatic file discovery or ambient
shell lookup. Each line is a comment, blank or a literal assignment.
The limit is 4 KiB. Use SITE_NAME, REPORT, LANG or CACHE_LIMIT with 1–32
ASCII letters, digits, dots, underscores or hyphens. A whole
`${NAME}` value in a service environment map resolves after YAML parsing.
Public values may appear in configuration and history. This profile
does not implement service `env_file`, arbitrary expansion or interpolation
in commands, paths or image references.

## Run the reviewed application

With a separately prepared offline controller, imported image, both
external files and a fresh volume, the guest workflow is:

```sh
skifflet compose --env-file .env up -d
skifflet compose --env-file .env ps
skifflet compose --env-file .env logs web
# Wait for both services to become healthy.
curl -fsS -X POST http://127.0.0.1:18080/invoices
curl -fsS http://127.0.0.1:18080/invoices
skifflet compose --env-file .env down
```

Keep the same synthetic password across recreation of a retained cluster.
The automated trial provisions its own files, exercises the workflow
and removes those files. Run it independently of manual experiments.

| Service | Linux identity | External file | Check |
| --- | --- | --- | --- |
| db | 70:70 | /run/secrets/password | pg_isready on loopback |
| web | 65532:65532 | /run/secrets/pgpass | HTTP GET /health with SELECT 1 |

The controller admits this exact credential profile when the operator
pins the image, initialization script and static application. It validates
the consumer, command, mounts and identity before provisioning. Each
root-controlled source directory contains one mode 0400 file owned by
the service. The read-only bind also sets noexec, nodev and nosuid.
Only names and metadata enter the engine. The service can read its own
credential, so the grant requires trusted application code.

The two reviewed CMD vectors run without a shell under PID 1, in the
service's namespaces and cgroup. The supervisor discards output, limits
each check to one second, waits a second between checks and marks the
service unhealthy after two consecutive failures. A successful database
check releases the waiting web service. Health alone never restarts it.
Other identities, general secret providers, shell probes and arbitrary
commands with credentials are outside this profile.

## Reproduce the guest checks

Use the [previous guest prerequisites](../v0140/README.md#reproduce-the-guest-checks)
with a fresh Debian 13 amd64 VM, no swap or host shares and no processes
using UIDs 70, 65530, 65531 or 65532. Use skifflet-v0150 for every
installation, state and runtime directory. Build the four Linux binaries
from this revision. From the repository root, prepare the standalone
application and the common harness.

```sh
rustc --edition 2021 --target x86_64-unknown-linux-musl -C linker=rust-lld \
  -C opt-level=s -C strip=symbols -C panic=abort validation/v0150/billing.rs -o skifflet-app
sed 's/skifflet-v080/skifflet-v0150/g;s/MemoryMax=192M/MemoryMax=2G/g;s|else "IPAddressDeny=any",|else "IPAddressDeny=any", *([] if online else ["IPAddressAllow=127.0.0.1/32 10.42.0.0/24"]),|' \
  validation/v080/trial.py > guest.py
```

1. Review the SHA-256 of the executable and [init.sh](init.sh) against
   [hub.json](hub.json). Compiler changes may require reviewing and pinning
   a new build. Install skifflet-app alongside the four binaries under
   /opt/skifflet-v0150 with root ownership and mode 0555. Install guest.py,
   prepare.py, images.json, the restricted hosts file, hub.json,
   [import_image.py](import_image.py), [trial.py](trial.py), compose.yaml
   and public.env as .env, all root-owned with mode 0444.
2. Under the [temporary importer restrictions](../v080/README.md#reproduce-the-trial)
   run `sudo python3 -IBu /opt/skifflet-v0150/import_image.py`. Allow only
   UID 65531 to reach the reviewed registry endpoints over HTTPS for at
   most 120 seconds. Restore and verify the original firewall before
   running any workload.
3. In the guest, from the directory with the reviewed source, install the
   only input file at a previously unused location. Start the offline test.

```sh
sudo install -d -m 0555 /srv/skifflet-v0150/input
sudo install -m 0444 init.sh /srv/skifflet-v0150/input/init.sh
cd /opt/skifflet-v0150
sudo python3 -IBu trial.py
```

The harness generates a random synthetic password inside the guest. It
creates the two representations under /run/skifflet-v0150-credentials
in separate directories named after the external references. PostgreSQL
uses SCRAM for private TCP clients and local trust inside the database
namespace. No real credential or host directory is required. The trial
preserves a stopped synthetic cluster in private evidence, removes the
empty volume by ID and retires the imported image.
