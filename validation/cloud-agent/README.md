# Cloud agent qualification

Run only inside a dedicated offline Paçoca amd64 guest. This is a destructive
process-failure exercise in the guest. Never target an existing installation.
Use a new empty private directory on the verified persistent disk. Check the
guest and disk UUIDs out of band before mounting. Do not format the device.
Keep the host-side memory guard and console log outside the guest.

## Build and install

Build from the repository root on a compatible Linux builder with libseccomp.

```sh
cargo build --locked --release -p skifflet-engine --features cloud-lab
(cd crates/engine && python3 -B -m unittest test_prepare)
```

Use the existing Linux preview layout under `/opt/skifflet-v0380` with
matching skifflet, skifflet-init, skifflet-net, images.json and the new
skifflet-engine and crates/engine/prepare.py. Use root-owned 0555 executables
and 0444 data files. No writable parent or other controller on this VM.
Provide the private state mount at `/var/lib/skifflet-v0380` (root 0700).
For manual lab activation from this directory, with the test registry
already running on loopback and its disposable public CA in registry.pem,
use these commands as the operator. Never put a private key in that directory.

```sh
set -eu
: "${VM_UUID:?verified guest}" "${DISK_UUID:?verified state device}"
base=/opt/skifflet-v0380
uid=$(id -u trustcode-cloud-agent)
python3 - "$uid" "$base/hub.json" <<'PYTHON'
import json, os, sys
with open("delegation.json") as src:
    policy = json.load(src)
policy["client_uid"] = int(sys.argv[1])
with open(sys.argv[2], "x") as dest:
    json.dump(policy, dest)
    os.fchmod(dest.fileno(), 0o444)
PYTHON
install -o root -g root -m 0444 registry.pem "$base/registry.pem"
sed -e "s/VM_UUID/$VM_UUID/" -e "s/DISK_UUID/$DISK_UUID/" controller.service.in > /etc/systemd/system/skifflet-v0380.service
sync
systemctl daemon-reload
systemctl start skifflet-v0380.service
```

The agent package must create the local system account before provisioning.
For disposable live guests only, create that account in the ephemeral OS
with `useradd --system --user-group --no-create-home --shell /usr/sbin/nologin trustcode-cloud-agent`
if missing. The template has a null UID until rendered. The unit creates
/run/skifflet as root:root 0755 before every start. The controller verifies
the assigned UID before binding state. Do not edit an existing policy to
transfer ownership to another account.

The test registry name must resolve only to 127.0.0.1. Start the agent
as trustcode-cloud-agent with no supplementary groups or capabilities, a private state
directory, engine_uid 0, engine_socket /run/skifflet/delegated.sock and
ports [20000, 20003]. Use a local test endpoint only. The regular operator
socket remains root-only and offers only info in this profile. Do not
replace the file in place. Its exact bytes bind the persistent scope.
Drain via the existing agent before stopping the unit. Preserve the disk
for review if drainage fails.

## Repeat the automated trial

Use guest.py **instead of** the manual installation steps after placing
the binaries, template-rendered unit and empty state mountpoint. The guest
script handles the state bind mount and policy installation. It assumes
the system account trustcode-cloud-agent exists and the separate test control UID is free, /trial is the mounted disk, /run/skifflet does
not yet exist, the unit is stopped and there is no policy yet.

* Build the unmodified Cloud agent from the revision in the
  [report](../../docs/qualification/cloud-delegation.md) using its locked
  dependencies. A separate lab-control executable must start the Cloud
  simulator on loopback, print READY followed by its node URL, and accept
  the two image references as arguments. Use a single service, one replica,
  250 millicores, 64 MiB, no variables and port 8080. Require /health
  to return the SHA-256 of the bytes `ok`. Submit A, B, A every six
  seconds after the previous result with base generations 0, 1, 2.
  Print STEP followed by zero-based step and Succeeded only on completion.
  Keep the control alive for six more seconds. These private dependencies
  are not bundled. Install both executables under the base directory.
* Create a root-only input directory. Use the paired hosted-site builder
  (validation/hosted-site/paired/build.py) in a temporary copy with this
  site.rs and its original sibling template. Call build for guests a and b
  with role static. Copy the two sets of digest-named blobs into registry/.
  Write their manifest references under registry.example/acme/site in
  refs, one per line in order. Supply delegation.json as policy.json,
  a new 32-character lowercase hex run ID in run and initial in mode.
* Run `python3 -IBu /path/to/guest.py` from the input directory with
  assertions enabled. After S93 ready, power-cycle the guest, keep the
  disk and identifiers unchanged, use return in mode and an empty registry
  directory. Require S93 recovered. The operator boot script restages the
  verified unit and binaries and starts the controller without starting
  the agent or registry.
* In a fresh run with an empty file named crash, require S93 interrupted
  starting followed by S93 crash checked. The first deployment must fail.
  The success-only control driver may exit on that failure. Judge this
  branch by receipt, invocation and manifest counts, not control success.
  Shut down after each terminal marker and restore original media. Never
  replay a completed initial run over an existing directory.

## Delegated capacity trial (ADR 0094)

Use the initial boot procedure above in a **fresh** scope. Set
`max_workloads` to 3 in policy.json before installation. Keep the four
ports so the fourth request has a free port. Do not use the crash marker
or return media. Add capacity.py next to refs in the working directory.
The driver uses the same local simulator and resource specification.
Build it against Cloud revision 667b2fbd06e008d7a66a59baf6647a9636f40735,
with no edge configured. It accepts ten ordered references on argv.
Create one service and ten versions. Deploy indices 0 through 9 then
8 again, base generations 0 through 10, with a three-second pause
before each deployment and after the last one. Use the same STEP protocol.

Generate the fixture inputs from the repository root in a new directory
with rustc and the x86_64-unknown-linux-musl target available.

```sh
set -eu
out=$(mktemp -d)
cp validation/hosted-site/site.yaml "$out/"
mkdir "$out/builder"
cp validation/hosted-site/paired/build.py validation/cloud-agent/site.rs "$out/builder/"
cp validation/cloud-agent/capacity.py "$out/"
python3 -B - "$out" <<'PY'
import json, shutil, sys
from pathlib import Path
out = Path(sys.argv[1])
sys.path.insert(0, str(out / "builder"))
import build
policy = json.loads(Path("validation/cloud-agent/delegation.json").read_bytes())
policy["max_workloads"] = 3
(out / "policy.json").write_text(json.dumps(policy))
with (out / "refs").open("x") as refs:
    for label in "abcdefghij":
        build.build(out, label, "static")
        src = out / label / "static"
        shutil.copytree(src / "blobs", out / "registry", dirs_exist_ok=True)
        image = json.loads((src / "hub.json").read_bytes())["hosted_site"]["image"]
        print(image.replace("fixture/site", policy["repositories"][0]), file=refs)
PY
```

Check for eleven successful steps, seven resident directories at steps
6–10 and ten manifest requests through rollback. The driver then exits.
The guest observer stops the agent before making direct requests under
its UID. Check three live sites and the catalog, refusal without a fourth
attempt, reuse after down, idempotent replay and pressure with an active
oldest image. Require S93 capacity passed before shutdown. The S93 prefix
identifies the shared harness. The registry log numbers are payload
lengths in bytes. Run the targeted Rust test executable in the guest
as an unprivileged user with filters `delegation::tests store::tests
hub::tests commands_are_fixed_and_offline`.

## Private registry option (ADR 0095)

Use a fresh controller scope. Before the first start, add the following
drop-in at /etc/systemd/system/skifflet-v0380.service.d/registry.conf
and run `systemctl daemon-reload`. Keep the unit's network restrictions.
The lab registry is reachable only on guest loopback.

```ini
[Service]
Environment=SKIFFLET_REGISTRY_AUTH=bearer
```

The operator must provision a registry-issued, repository-specific
pull-only token. No username/password login, token issuer discovery,
redirects or automatic refresh are supported. The operator-provided
registry.pem must trust the server for its DNS name. Do not install
the issuer's key. Keep the bearer value out of service environment,
command lines, the delegation and all build artifacts.

For the disposable guest, run the following as root with a trusted
token source in /run/operator-input/token. The input is one ASCII bearer
value of 1–4096 bytes with an optional final LF. Use a private runtime
directory on tmpfs. The filename is the lowercase SHA-256 of the exact
host and repository, without scheme, tag, digest or trailing newline.

```sh
set -eu
umask 077
repo=registry.example/acme/site
key=$(printf '%s' "$repo" | sha256sum | cut -d' ' -f1)
dir=/run/skifflet-registry
install -d -o root -g root -m 0700 "$dir"
tmp=$(mktemp "$dir/.new.XXXXXXXX")
install -o root -g root -m 0400 /run/operator-input/token "$tmp"
mv -Tf "$tmp" "$dir/$key"
```

Repeat atomically to rotate. The next uncached download opens the new
file. An existing worker can finish with the previous token. A local
cache hit still requires repository authorization but does not consult
the registry. Provision the runtime credentials again after boot.
An authorization failure is not a workload revocation mechanism.
Do not enable this mode on an existing anonymous ledger.

For automated qualification use the ADR 0093 initial-boot harness with the
drop-in above, the A and B fixtures and private_registry.py in the input
directory. The isolated test script generates disposable credentials
in the guest. Do not supply actual operator tokens. Require the initial
missing-policy and wrong-account refusals, directory recreation,
credential refusals and a successful rotation with the same controller.
Check the registry records for one manifest and two blob GETs per
version. Rollback should not issue another registry request. Stop at
S93 ready. No power cycle is required for this exercise.

## Local checks and delegated info

After fetching the locked Rust dependencies, run
`sh validation/cloud-agent/test-local.sh` from the checkout root.
This offline test target compiles the production SQLite transitions,
launch validator, Compose parser and limits projection directly. It
does not exercise Linux peer credentials, systemd, the OCI runtime,
the agent or a reboot. See [managed boot](managed-boot.md) before
considering the separate guest tests.

Under compose-delegation:1, info includes an optional limits object.
For the supplied policy after rendering the UID, expect this projection.

```json
{"cpu_millis":[50,500],"memory_mib":[16,64],"min_container_port":1024,"max_env":16,"max_env_entry_bytes":256,"max_env_total_bytes":1024,"max_workloads":2}
```

Both endpoints are inclusive. Count the compact JSON array of UTF-8
NAME=value strings, including quotes and escapes. Workload capacity is
a configured total. A held project consumes a slot until down completes.
Clients must handle denied for unauthorized input and conflict with
code capacity_exhausted for temporary saturation. Treat missing limits
on earlier builds as unknown.

## File-backed managed state (ADR 0098)

This optional harness is for an authorized disposable Linux guest only.
Do not attach the original data disk. The engine and its policy are unchanged.
Use the [two-project protocol](../../docs/qualification/managed-recovery.md)
with the same agent, controller and local control fixture. The private control
fixture and VM-specific packaging are not distributed here.

1. Prepare a fresh 8 GiB ext4 virtual disk with a unique outer UUID and one
   provision file containing a new inner UUID. Verify both the VM and the
   attachment against an independent inventory. Mount the assigned disk
   at /loop-lab with nodev,nosuid, owned by root with mode 0700. Start with
   /trial absent and /var/lib/skifflet-v0380 empty and unmounted.
2. Include loop_trial.py beside guest.py and managed_trial.py. Include
   loop.json with outer and inner UUID strings, expectedfs with the inner
   UUID, run with a fresh 32-character lowercase hexadecimal identifier,
   and cuts with 3. Render the managed unit with the assigned VM UUID and
   inner UUID. Start the guest harness with assertions enabled. Keep the
   controller stopped until the guest harness starts it. Do not reuse this
   layout for general automatic startup.
3. The harness consumes the provision marker before creating a private
   preallocated 4 GiB file. Only that new file is formatted. Recovery
   requires the same file inode, size, allocation, filesystem and saved
   project checkpoint. Never replace the marker on a failed run.
4. Check for the two explicit S98 preflight refusals on every boot. The
   first boot uses temporary allocation to cross the pull threshold, then
   reclaims it before deployment. No ENOSPC or low-space pull is induced.
   The final bind must identify the same state directory on the loop
   filesystem. Both host UID probes must fail to open the backing file,
   loop device and ledger for reading or writing.
5. Collect serial output outside the VM. Require verified boots 0 through
   5 in order. Allow two guest reboots. Permit external virtual power
   cuts only at cut-ready 2, 3 and 4 respectively, saving each log before
   the next start. Stop on unexpected output or failed assertions. Require
   managed-complete followed by poweroff. Restore the detached original
   media, verify the inventory and retire only the new test artifacts.

Run the host-independent checks from this directory with
`python3 -B test_loop_trial.py`. They need no VM, privileges or loop device.
