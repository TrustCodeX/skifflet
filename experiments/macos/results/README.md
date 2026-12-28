# Apple silicon compatibility report

This report covers the original three-fixture build. The
[Docker Hub trial](hello-world.md), [Alpine and BusyBox command
trial](commands.md), [interactive shell trial](terminal.md) and
[restricted package trial](egress.md) record separate builds and runs.

On 2026-12-27 five consecutive [sessions](../README.md) completed on
macOS 27.0.1 on Apple silicon. Each session used a fresh guest and three
sequential OCI invocations. The VM powered off after the observer finished.
The host test saw no additional VM process remain after the runs.

| Check in the final five-boot series | Passed | Failed |
| --- | ---: | ---: |
| Native ARM64 boot, systemd PID 1 and cgroup v2 | 5 | 0 |
| Job exit 0 | 5 | 0 |
| Job exit 42 | 5 | 0 |
| Handled SIGTERM with exit 0 | 5 | 0 |
| Verified stdout and stderr markers, result writer and cleanup | 15 | 0 |
| Complete session report and normal shutdown | 5 | 0 |

The guest ran Debian 13.8 with Linux 6.12.122, systemd 257.13,
libseccomp 2.6.0 and Youki `libcontainer` 0.9.0. The build used
Swift 6.4.4, Rust 1.100.0 and Zig 0.14.1 targeting glibc 2.36.
The linker ignored a deprecated optimization option. The ARM linker
wrapper omits the Cortex-A53 workaround flag unsupported by this Zig
version. The tested target was Apple silicon.

## Additional checks

- A separate smoke run passed with a minimal host environment and a
  Docker endpoint set to a nonexistent socket. No Docker client or daemon
  participates in the VM launch or in guest workload supervision.
- Changing the kernel or the ramdisk in a temporary copy caused rejection
  before boot. An unexpected CLI argument was also rejected.
- SIGINT during a separate boot caused a nonzero exit without a success
  report. The new VM process disappeared. The test did not stop any
  unrelated VM.
- Parser tests covered incomplete, reordered, duplicated, conflicting,
  oversized and unsupported records.
- During bring-up the observer rejected a tuple compared directly with a
  JSON array. The next preflight caught missing Debian boot utilities.
  The final build normalizes that comparison, supplies the utilities and
  checks for failed units before admission. Bring-up attempts are excluded
  from the five-boot series.

## Tested build

| Artifact | SHA-256 |
| --- | --- |
| Linux kernel | `e1d28f9ee80d90d3ced63d09ab184607db428608e716b85609dc52b5ae7edef0` |
| Initramfs | `ca827bc5ffe651b221b941531590f1aa05af4cd6936d6ea7d5d192668d213197` |
| ARM64 launcher | `0c2329b8c98d9ee08b28a5b55c991ad9c4c9cf37d46d8ab6988487c1013c0064` |
| Static fixture | `9d5df46231383ca2c815dd4f3d2b83e6b98fb35772d035b4fb43e082a39b786d` |

## Interpretation

This is a compatibility smoke test on one Mac. It exercises the original
handoff with one native ARM64 payload in three modes. It does not measure
concurrent load, simulate a persistent engine, qualify third-party images
or address the known [startup races](../../../docs/adr/0011-process-ownership-and-lifecycle.md).
Keep these results separate from the [Linux comparison](../../../docs/adr/0007-evaluation.md#stage-5--measure-the-whole-host).
