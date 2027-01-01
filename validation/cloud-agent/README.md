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
install -d -o root -g root -m 0755 /run/skifflet
install -o root -g root -m 0444 delegation.json "$base/hub.json"
install -o root -g root -m 0444 registry.pem "$base/registry.pem"
sed -e "s/VM_UUID/$VM_UUID/" -e "s/DISK_UUID/$DISK_UUID/" controller.service.in > /etc/systemd/system/skifflet-v0380.service
sync
systemctl daemon-reload
systemctl start skifflet-v0380.service
```

The test registry name must resolve only to 127.0.0.1. Start the agent
as UID 990 with no supplementary groups or capabilities, a private state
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
the two test UIDs are free, /trial is the mounted disk, /run/skifflet does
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
