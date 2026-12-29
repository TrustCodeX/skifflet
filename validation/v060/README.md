# Linux 0.6.0-dev.1 · Compose health and restart trial

The [project](compose.yaml) runs Nginx and Redis from pinned Linux amd64
images. [ADR 0044](https://github.com/TrustCodeX/skifflet/pull/62) describes
the proposal. See the [guest results and limitations](RESULTS.md).

## Operate the services

Use the preview CLI in a disposable guest with the offline controller
running. Work as an authorized operator in the directory containing
compose.yaml. No registry access is required inside the VM.

```sh
skifflet pull redis
skifflet pull nginx
skifflet compose -f compose.yaml plan --local
skifflet compose up -d
skifflet compose ps
skifflet compose ps --json
curl --noproxy '*' -fsS http://127.0.0.1:18080/
skifflet compose logs redis
skifflet compose logs nginx
skifflet compose down
```

Nginx returns the configured site name. Only the guest can reach the
loopback relay. Redis stays inside the private network. Its health gates
Nginx startup. The page is static and makes no request to Redis.

The CLI and engine validate the [effective model](normalized.json)
independently. Change only the following inputs. Run down with the
original settings before applying a different configuration. Use a
fresh request key for a new mutation.

| Compose input | Default | Other admitted values | Effect |
| --- | --- | --- | --- |
| nginx.environment.SITE_NAME | skifflet | preview | Body of the HTTP response |
| redis.environment.CACHE_LIMIT | 8mb | 4mb | Redis maxmemory inside the 64 MiB workload |
| nginx.restart | on-failure:2 | on-failure:1, "no" | Maximum replacements after a confirmed failure |
| redis.restart | "no" | None | No automatic replacement |

The engine accepts these two named variables as literal strings. It
never reads an operator environment or env file. The controller stores
these synthetic settings with the generation and request receipt.
Do not use secrets. A second unchanged up reuses both invocations.

## Observe a failure

The [init](../../crates/init/src/bin/servers/mod.rs) runs as PID 1 in
each workload and supervises the real server child. It calls the fixed
probe routine directly. The declared CMD forms identify these routines.
There is no shell or general command executor. One check runs about a
second after the previous one, with 200 ms socket timeouts. Redis must
return PONG. Nginx must return HTTP 200 and the configured body.

The [controller](../../crates/engine/src/project.rs) looks up the latest
marker for the current systemd invocation. It rejects future observations
and markers older than 3.5 seconds. A single miss after success gives
`degraded`, two misses give `unhealthy`. Neither starts a new process.
A successful probe restores `healthy`. Missing or stale evidence cannot
admit a dependent service.

After a confirmed Nginx failure, the controller waits for cleanup, checks
Redis again and reserves the listener for the replacement. A replacement
gets a fresh invocation and its own probe history. The retry count belongs
to the generation. Exhaustion requires explicit down and a new up. Loss
of the Redis network owner also withdraws publication. Down operates in
reverse order. Redis persistence is disabled.

## Reproduce in a fresh VM

Use Debian 13 amd64, systemd, unified cgroups, libseccomp, iproute2,
util-linux, nftables, Python 3.13, bridge and veth support. Disable swap,
keep egress restricted, reserve UIDs 65530 through 65532, leave ports
6379 and 18080 free and ensure no Skifflet units are running. The trial
pauses and kills only its own verified service children through pidfds.

Build on Linux amd64 from the repository root with Rust, the musl target
and libseccomp development files.

```sh
cargo build --locked --release -p skifflet-engine -p skifflet-cli
CARGO_TARGET_X86_64_UNKNOWN_LINUX_MUSL_LINKER=rust-lld cargo build --locked --release -p skifflet-init --target x86_64-unknown-linux-musl
cargo test --locked --release --workspace
cargo test --locked --release --manifest-path experiments/stage9/Cargo.toml --features alpha
(cd crates/engine && python3 -B -m unittest test_prepare)
```

On the connected build machine, prepare an empty directory with the
public blobs as an unprivileged user. From the repository root, use the
pinned manifests and the existing anonymous registry client.

```sh
python3 -B - <<'PY'
import os, sys
from pathlib import Path
sys.path.insert(0, "crates/engine")
import prepare

assert os.geteuid() != 0
root = Path("server-blobs")
root.mkdir()
for name in ("redis", "nginx"):
    fetch = prepare.source(name, None)
    def save(desc, kind):
        data = fetch(desc, kind)
        path = root / desc["digest"][7:]
        if path.exists():
            assert path.read_bytes() == data
        else:
            path.write_bytes(data)
        return data
    prepare.image(name, prepare.PINS[name], save)
PY
```

Install root-owned files in `/opt/skifflet-v060` with directories mode
0755. Leave `/var/lib/skifflet-v060` absent. Use the two release binaries
skifflet and skifflet-engine and the static skifflet-init and skifflet-net
with mode 0555. Install [trial.py](trial.py), [compose.yaml](compose.yaml),
[prepare.py](../../crates/engine/prepare.py) and
[images.json](../../crates/engine/images.json) there with mode 0444.
Copy the contents of server-blobs into the blobs subdirectory, mode 0444.

Run `sudo python3 -IBu /opt/skifflet-v060/trial.py` instead of the manual
session. The script starts its own transient controller and leaves it
stopped. Keep the ledger and evidence private. Inspect any failure before
trying another clean deployment.
