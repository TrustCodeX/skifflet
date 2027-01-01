# Two-guest hosted site trial

This is a destructive, separately approved **disposable lab** procedure
under [ADR 0084](../../../docs/adr/0084-paired-guest-trial.md). Never
attach customer volumes, a management interface, an enrolled medium or an
existing deployment. Run with two fresh guests and an independent observer.
The diagnostic executable can exhaust its cgroup. Never route it to users.

Read the [measured results and open gates](REPORT.md) before considering
another run. To replay the redacted guest events without launching anything,
run this command from the repository root.

```sh
PAIR=validation/hosted-site/paired
python3 -I "$PAIR/audit.py" --replay "$PAIR/observations.jsonl"
```

Replay checks counters and response data only. A full audit also requires
private boot logs, external guard samples and verification of the parent.

## Prepare artifacts

Use the locked workspace on a Linux amd64 build machine with libseccomp,
the GNU and musl targets, Python 3.10+ and a static musl linker. From the repository root:

```sh
cargo build --locked --release -p skifflet-engine -p skifflet-cli --features pilot-private-netns
cargo build --locked --release --target x86_64-unknown-linux-musl -p skifflet-init --bins
cargo test --locked --release -p skifflet-cli hosted_site_normalizes
cargo test --locked --release -p skifflet-engine --features pilot-private-netns hub::site::tests
PAIR=validation/hosted-site/paired
python3 -IB "$PAIR/build.py" "$EMPTY_OUTPUT_DIRECTORY"
python3 -B -m unittest discover -s "$PAIR"
```

The [builder](build.py) uses the existing [Compose template](../site.yaml).
It creates independent a and b directories, each with static and diagnostic
subdirectories. Each contains its own policy, Compose file and three offline
OCI blobs named by SHA-256. Each image embeds a distinct label and a native
[server](site.rs). Review the digest and contents before use. The static
binary excludes pressure code at compile time. The diagnostic binary accepts
only fixed actions. It acknowledges a pressure request before starting work
because the controller bounds each TCP exchange.

Prepare a separate read-only payload for each guest with only its two
subdirectories, guest.py, controller.service and the common trusted inputs.
Record hashes independently and verify the mounted payload against the
reviewed manifest before use. Preserve engine, CLI, helper, source tree,
kernel, OS image, policy and image identities with private evidence.

## Guest and observer setup

1. Pin and verify the Live system, kernel and initrd. Build clean boot media
   from an allowlist without the enrollment directory. Mask enrollment at
   boot and verify it is masked. Disable swap and persistence on the Live
   overlay. Do not install another runtime. Start the system D-Bus and
   verify its socket before the controller starts.
2. Each VM needs one vCPU, 768 MiB RAM and a new 3 GiB guest-local ext4 disk
   mounted at /trial. Check free space before both boots. Disable shared
   folders, clipboard, drag and drop, USB, host forwarding, NAT and bridging.
   Use a unique, otherwise empty internal Ethernet segment. Assign
   192.0.2.1/30 and 192.0.2.2/30 to a and b respectively, with no default
   route. These example addresses are for the isolated test only.
3. Monitor available parent physical memory and the private serial logs
   outside both VMs. Start only with at least 5400 MiB available. Poll at
   approximately one-second intervals. Terminate only the two recorded VM
   IDs on observer failure, unexpected VM loss, S84-ABORT, less than 3200
   MiB available or a 39-minute deadline. Verify the full time series,
   both final power states and unrelated guest continuity independently.
4. Install skifflet, skifflet-engine and the static skifflet-init and
   skifflet-net executables as root-owned mode 0555 in /opt/skifflet-v0380.
   Install crates/engine/{prepare.py,images.json} there as 0444. Create
   /var/lib/skifflet-v0380 as an empty 0700 directory. Install the
   [unit](controller.service) as skifflet-v0380.service, reload systemd and
   leave it disabled. Use a fresh installation with no other profiles.
5. With the guards running, run `timeout -k 3 2200 python3 -IBu guest.py a`
   and the corresponding command for b from their respective payload roots
   as guest operators with root privileges. Redirect to separate serial
   logs. The runner mounts a **new ledger** for each role, imports pinned
   blobs offline and uses the native engine API. Never reuse these guests
   outside the lab. On success write a line containing only `S84-complete`
   after each runner exits zero. Shut down both guests even on error.

## Interpret the observations

Both guest operators exchange barrier numbers on TCP 18101. Only the
loopback site endpoint is published by Skifflet. The observer checks actual
limits, PID, process start time, live catalog identity, digest, namespaces,
effective capabilities, UID, GID, process environment, filters and content.
The diagnostic tries fixed, synthetic targets. The operator checks a
guest-local memory-backed file through a synthetic path. The diagnostic
checks that the path is hidden. Direct process-memory access across guests
remains untested. No customer credentials, database records or internal
production addresses are used.

Exercise blocks, I/O, inodes, memory, tasks and CPU separately. Swap the
static and diagnostic roles with fresh ledgers. A normal observation has
121 HTTP checks at one-second offsets from 0 through 120. The probe runs on
the neighboring guest. Its local latency excludes external ingress. A missing
slot, wrong response, delay of five seconds or changed instance rejects the
sample. Measure real throttling, refused task creation and OOM events.
The memory child holds 48 MiB during the window and requests 80 MiB at the
end. Extend that window to 135 probes over 134 seconds to cover the
transition. Inspect the child's signal and the kernel OOM kill delta.
Neither counter supplies a synchronized event timestamp.

Test blocks and inodes on separate 24 MiB guest scratch filesystems.
Use 4 KiB blocks, synchronous writes and no delayed allocation. Verify the
loop device and its backing file before setting the scratch filesystem's
reserved cluster count to zero. Leave all other reserves untouched. Check
ENOSPC and which resource ran out. Limit an independent guest writer using
cgroup v2 io.max and a 4 MiB reusable direct-I/O file. These observations
do not certify parent storage quotas or give containers writable disks.

```sh
python3 -I "$PAIR/audit.py" "$PRIVATE_A_LOG" "$PRIVATE_B_LOG" "$PRIVATE_GUARD_LOG"
```

The [auditor](audit.py) requires matching sides and cases, kernel evidence,
sample counts, control markers and completion. It does not authenticate
logs or establish the final power state. Supply the external guard samples
as UTC `HH:MM:SS free MiB` lines with integer available physical MiB,
starting before power-on and ending after shutdown. Reject gaps above
five seconds, short coverage and reserve violations. Verify power states
and timestamps independently. Reject incomplete trials and retain
private failure evidence. Review [product gates](../acceptance.md) separately.
