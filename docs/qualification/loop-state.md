# File-backed ext4 qualification · 2027-01-02

[ADR 0098](../adr/0098-qualify-loop-state.md) · Linux amd64, Skifflet
`b5829c891b7fd25aa74b2b3c66747c196e144f28` with cloud-lab and managed boot.
The [managed trial](managed-recovery.md) agent and corrected controller
were reused. One live guest had one vCPU and 768 MiB. Its original
disk was detached. The only writable test disk was a new 8 GiB ext4
virtual disk. Its private 4 GiB file held an inner ext4 filesystem.
No installed OS root shared that capacity. No machine was enrolled.

## Initial run · default inode initialization

The operator harness refused both an absent mount and an intentionally
misbound outer mount before controller startup. Temporary inner allocation
reduced available space from 3,729 to 1,535 MiB and removal restored
3,729 MiB before deployment. This did not exercise a pull under pressure.
The real agent deployed both synthetic projects through local HTTPS and
a simulated control plane. Both sites served their expected content.
The two unprivileged host UID probes could not open the backing file,
loop device or ledger. The controller rejected CPU and memory overages.

**Recovery blocked on the first normal reboot.** The new guard rejected
the file before reattachment. No engine recovery or virtual power cut
followed on this disk. Its logical length was still 4,294,967,296 bytes.
A read-only inspection of a raw clone using debugfs showed 8,257,600
allocated 512-byte sectors including extent metadata. Mapping the outer
file extents against the inner ext4 group descriptors identified these
missing logical blocks (4,096 bytes each, inclusive).

| Start | End | Missing blocks |
|---:|---:|---:|
| 546 | 8,736 | 8,191 |
| 524,326 | 532,511 | 8,186 |

All 16,377 missing blocks fell within inner inode table ranges. This
is consistent with deferred table initialization on loop. We did not
trace the kernel operation. The evidence shows loss of reserved space,
not confirmed data loss. Initial preallocation and mkfs nodiscard alone
did not maintain the reservation. Do not bypass the guard or automatically
allocate replacement blocks on an existing ledger.

## Scope of the finding

This is a failure of the proposed storage invariant. The guard belongs to
the guest harness. In the tested build, serve in crates/engine/src/main.rs
can create controller.lock and cloud.scope before hub::boot_binding checks
the device. A trusted operator must gate the controller before startup.
Host UID checks do not prove container escape resistance. The host guard
recorded 96 memory samples with a minimum of 8,618 MiB free. The guest
powered off and the original disk, media and serial settings were restored.
The initial run leaves power-loss recovery untested.
