# ADR 0010 · Define a reference host and check its capabilities before launch

**Status** Proposed · **Date** 2026-12-27

## Context

[ADR 0002](0002-workload-boundary.md) fixes a single Linux host. A missing
supervisor feature could make an otherwise sound handoff fail. A silent
fallback could make a different design appear to pass. We need a reproducible
reference guest and a way to distinguish an unsuitable host from a failed trial.

## Decision under review

### Reference guest

Start with a minimal [Debian 13 (trixie) amd64 installation](https://www.debian.org/releases/trixie/debian-installer/)
in a disposable, full-system VM. Use an updated stock kernel and system
manager. Freeze the exact guest image and package versions for a trial series.

| Component | Initial choice | Reason |
| --- | --- | --- |
| Architecture | Native x86-64 guest on x86-64 hardware | Avoid translation overhead in later comparisons. |
| Kernel | [Debian Linux 6.12 series](https://packages.debian.org/trixie/linux-image-amd64) | Use one distribution kernel with unified cgroup v2. |
| Service manager | [systemd 257 series](https://packages.debian.org/trixie/systemd) as host PID 1 | Test delegation and the [`MAINPIDFD=1` notification](https://manpages.debian.org/trixie/libsystemd-dev/sd_notify.3.en.html) introduced in 257. |
| Runtime candidate | [Youki v0.9.0](https://github.com/youki-dev/youki/tree/75e71b2c7e2901e8987dc63db6c075f51c13d373), `libcontainer` and matching `libcgroups` | Review the sibling creation and cgroup paths together before the OCI stage. |
| Privilege boundary | Host privileges for trusted setup, unprivileged fixture | Keep the [isolation policy](0006-isolation.md) in force throughout. |

Budget 4 vCPUs, 8 GiB RAM and 40 GiB of local disk for development and the
first correctness trials. These are planning estimates. Measure headroom
before increasing density. Use fixed allocations and disclose contention
for benchmarks. The proposed versions describe one test profile. Support
for other distributions, older kernels or newer package series remains open.

### Preflight

The operator records the image digest, package revisions, CPU allocation,
kernel configuration relevant to isolation, security modules, enabled
controllers, filesystem and journal retention. Keep the guest free of
other container engines. Use a separate restored snapshot for the comparison
in [ADR 0007](0007-evaluation.md).

Before admitting any fixture, a future operator check must establish the
following in the disposable guest.

1. The system manager can create a transient service, report its identity
   over the local system bus and deliver output to the journal. Verify the
   requested properties, including collection of failed units.
2. The kernel can open and pass a pidfd. The manager build supports the
   notification mechanism. Reserve proof of the actual main process change
   for [the handoff trial](0011-process-ownership-and-lifecycle.md).
3. The [delegated subtree](0012-cgroup-ownership.md) has usable CPU, memory
   and PID controllers. Check effective limits and the ability to isolate
   the result writer from workload limits.
4. Required namespaces, seccomp, capability restrictions, read-only mounts
   and the private local state directory are available. Verify storage
   capacity, file publication semantics and evidence capture.
5. Before the OCI stage, record the reviewed source revision, toolchain,
   dependency lock and enabled features. Compare the matching CLI protections
   against the embedded path. A version match alone cannot pass this check.

Record each check as passed, failed or unverified with a reason. A missing
or unverified prerequisite blocks its stage before workload creation.
Never install a compatibility helper, weaken isolation or change cgroup
drivers automatically. Record a new profile if an operator changes the host.

A [Compose capability report](0025-compose-compatibility.md) would also
need the selected image store, volume drivers, permitted bind roots,
network backend, address families and publication modes. Evaluate those
only in a separately approved profile. Keep missing capabilities explicit
and never enable a driver or change a host rule during configuration review.

## Alternatives and consequences

A broad distribution matrix would mix compatibility work with supervision
failures. A nested container shares host facilities and changes the parent
and delegation assumptions. A dedicated VM costs more to provision but can
be reset to the same starting point. Expand one dimension at a time after
the baseline is reproducible.

## Validation and rejection criteria

Review the same profile on a clean restore and on a guest missing a required
controller. Expect equivalent capability reports for identical inputs and a
specific refusal on the incomplete guest. Treat a new boot ID as a new boot.
Reject the profile if it depends on undocumented host modifications, host
credentials inside a fixture or an existing runtime daemon.

## Outcome

Open for review. The [OCI trial](../../experiments/stage1/results/README.md#environment-and-reproducibility)
used Debian 13.8 amd64, Linux 6.12.122, systemd 257.13 and four vCPUs.
The [timing trial](../../experiments/stage5/results/README.md) used one
vCPU after stalls on larger profiles. Keep correctness and timing evidence
separate. Recheck capabilities on each new guest. Provisioning alone
grants no approval under [ADR 0001](0001-record-decisions-first.md).
