# Application images · Linux 0.10.0-dev.1

This developer preview extends the [public Hub deployment](../v090/README.md).
An operator can use larger images, executable script entrypoints and
per-invocation settings. The [guest trial](trial.py) runs two applications
on the same synthetic sales data. The [results](RESULTS.md) cover a
disposable Linux amd64 guest. The Mac client and published package are
unchanged.

## Run the examples

These examples require the matching controller and CLI, the
[application policy](hub.json) and an authorized operator in the guest.
The policy admits two official repositories by platform digest and permits
explicit commands. It allows assignments to REPORT and LANG only.
Run the pulls under the temporary registry restrictions described below.

```sh
node_image=node@sha256:b68355f52e69a1401b0dfa53f8655f4fe906cf92729e6a5a4b25966de109c975
python_image=python@sha256:8f4d8ec8d5b2dfa4e337d6d8daf296a1f71203635ba2a1986873e3f617ec8391

skifflet pull "$node_image"
skifflet pull "$python_image"
skifflet images
```

Verify both digests and withdraw registry access. Start the controller
offline on the same deployment. Run each command from the guest.

```sh
skifflet run --memory 192m --cpus 0.75 --pids-limit 48 -e REPORT=sales \
  "$node_image" node -e 'console.log(process.env.REPORT, 2*35+3*10)'

skifflet run --memory 96m --cpus 0.25 --pids-limit 16 --env REPORT=sales \
  "$python_image" python3 -c 'import os,sqlite3; db=sqlite3.connect(":memory:"); print(os.environ["REPORT"],db.execute("select 2*35+3*10").fetchone()[0])'
```

Place options before the image. The CLI sends literal argv after the
image. For durable automation use `IMAGE --request KEY -- COMMAND ARG`.
The same key and normalized inputs return the committed receipt. Changing
limits or environment values with the same key produces a conflict.

## Launch controls

| CLI | API field under options | Default | Supported inputs |
| --- | --- | --- | --- |
| --memory | memory_mib | 64 | 16–256 MiB, integer with m or M suffix |
| --cpus | cpu_millis | 500 | 0.01–1 CPU, at most three decimal places |
| --pids-limit | pids | 32 | 4–64 tasks |
| -e or --env | env | [] | Explicit KEY=value assignments allowed by hub.json |

CPU uses a 100,000 µs period. The launcher writes the three workload
cgroup controls and the controller reads them back before release.
Use `skifflet inspect INVOCATION` to review resources and override names.
The controller retains the effective settings in the private ledger.

An absent environment list in the policy permits no overrides. Assignments
replace the corresponding image value or add a new key. The CLI never
looks up missing values on the host. Duplicate names, control characters
and reserved variables such as PATH and LD_* are rejected. The limit is
16 assignments, 256 bytes per pair and 1,024 serialized bytes in total.
The complete API request must still fit in 2,048 bytes. Use only non-secret
values. They are stored in the private receipt input, intent and OCI
bundle, and an application can log them.

## Image and execution boundaries

The public importer supports up to eight gzip layers, 128 MiB compressed,
384 MiB expanded and 16,384 entries. It also bounds the final materialized
tree. A hard link to an earlier regular file in the same layer becomes a
charged copy. PAX path and linkpath are validated after decoding. Directory
setgid is stripped. Set-ID executables, escaping paths and unsupported
metadata remain inadmissible.

A script must be an executable image entrypoint with an absolute shebang,
a newline within 256 bytes and a verified in-image amd64 ELF interpreter.
Interpreter arguments and nested interpreters are unsupported. The
controller can recognize the interpreter and a verified ELF command
selected from the script arguments or the image default. Arbitrary later
exec chains are outside this profile. The launcher keeps the original
script and literal arguments. The kernel runs the interpreter inside the
isolated root.

The guest uses up to two simultaneous jobs, one per image digest.
The workloads keep UID/GID 65532, no effective capabilities, no new
privileges, seccomp, read-only roots and private network namespaces.
No application port, host share or registry access is provided.

## Reproduce the automated trial

Use the [previous guest prerequisites and build steps](../v090/README.md#reproduce-the-automated-guest-checks)
with a fresh deployment named skifflet-v0100. Use this revision's binaries,
importer and images.json. Install [hub.json](hub.json), [trial.py](trial.py)
and guest.py as root-owned files with mode 0444. Generate guest.py on
the build host from the shared guest harness.

```sh
sed 's/skifflet-v080/skifflet-v0100/g;s/MemoryMax=192M/MemoryMax=2G/g' \
  validation/v080/trial.py > guest.py
```

1. Verify the two platform manifests independently. Keep the state
   directory absent before the first run. Use a disposable Debian 13
   amd64 VM with no other Skifflet units or active workload UIDs.
2. Follow the [registry restrictions](../v080/README.md#reproduce-the-trial)
   for temporary HTTPS access, with 120-second expiry, no DNS in the guest
   and a hosts file private to the controller. The controller and its
   unprivileged importer share a 2 GiB service budget. Run
   `sudo python3 -IBu /opt/skifflet-v0100/trial.py pull`.
3. Remove the temporary rules even after failure and verify the original
   firewall hash. The test script does not manage the firewall.
4. With egress blocked, run
   `sudo python3 -IBu /opt/skifflet-v0100/trial.py run`. This phase checks
   API denials, concurrent execution, result collection and historical
   settings after image retirement and controller restart. Preserve the
   ledger and guest-specific evidence privately.
