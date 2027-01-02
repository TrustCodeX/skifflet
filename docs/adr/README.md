# Architecture decisions

[Skifflet](../../README.md) uses Architecture Decision Records (ADRs) to make
design choices reviewable before implementation. Each proposal states what
would change the decision. The first record establishes the process.

| ADR | Question | Status |
| --- | --- | --- |
| [0001](0001-record-decisions-first.md) | How do we make and revise decisions? | Accepted |
| [0002](0002-workload-boundary.md) | Which workloads and hosts belong in the first experiment? | Proposed |
| [0003](0003-runtime-boundary.md) | Where should Rust call Youki's libcontainer? | Proposed |
| [0004](0004-supervision.md) | Can systemd replace a resident shim and preserve exit status? | Proposed |
| [0005](0005-recovery.md) | What can the engine recover after a crash? | Proposed |
| [0006](0006-isolation.md) | What must be isolated before a workload can run? | Proposed |
| [0007](0007-evaluation.md) | Which failures rule out the design, and how should we measure cost? | Proposed |
| [0008](0008-live-service-catalog.md) | How can a live service catalog correlate contracts, running instances and observed calls across hosts? | Proposed |
| [0009](0009-consumer-reachability-and-impact.md) | Which callers can reach a service, and which operations would a change affect? | Proposed |
| [0010](0010-host-compatibility.md) | Which guest and host capabilities must we verify before a trial? | Proposed |
| [0011](0011-process-ownership-and-lifecycle.md) | Who owns the process at each step from start request to exit? | Proposed |
| [0012](0012-cgroup-ownership.md) | Who may change the cgroup hierarchy and how do we preserve capacity for teardown? | Proposed |
| [0013](0013-local-state-and-reconciliation.md) | How do we reconcile local intent, creation and exit evidence after a crash? | Proposed |
| [0014](0014-execution-observation-and-control.md) | How can we observe a host without gaining authority over its workloads? | Proposed |
| [0015](0015-macos-linux-guest.md) | Can a Mac run the Linux trial in one disposable ARM64 guest? | Proposed |
| [0016](0016-pinned-hub-image.md) | Can the offline Mac guest run a reviewed Docker Hub image? | Proposed |
| [0017](0017-macos-image-commands.md) | Can Alpine and BusyBox run operator commands in the offline Mac guest? | Proposed |
| [0018](0018-macos-interactive-shell.md) | Can a local terminal control an Alpine shell inside the disposable Mac guest? | Proposed |
| [0019](0019-macos-alpine-egress.md) | Can the disposable Alpine shell install curl through a restricted HTTPS gateway? | Proposed |
| [0020](0020-integrated-rust-engine.md) | Which parts of the Linux engine share code and which require separate processes? | Proposed |
| [0021](0021-startup-cancellation-and-deadline.md) | Who wins a stop during startup and who bounds the wait if the launcher dies? | Proposed |
| [0022](0022-local-api-and-cli.md) | How can a local operator safely retry a request and identify its result? | Proposed |
| [0023](0023-versioned-catalog-reports.md) | How can host reports preserve identity and unknown evidence across revisions? | Proposed |
| [0024](0024-alpha-release-criteria.md) | What must a Linux developer alpha demonstrate before release? | Proposed |
| [0025](0025-compose-compatibility.md) | How do we measure file, behavior and client compatibility with Docker Compose? | Proposed |
| [0026](0026-image-management-and-oci-storage.md) | How do image resolution and writable roots survive restarts and recreation? | Proposed |
| [0027](0027-volumes-and-bind-mounts.md) | Which mounts retain data and who can remove them? | Proposed |
| [0028](0028-networking-and-ports.md) | Which names and ports should peers and host clients be able to reach? | Proposed |
| [0029](0029-compose-project-lifecycle.md) | How should the controller reconcile project operations, dependencies and replicas? | Proposed |
| [0030](0030-docker-engine-api.md) | How could the original Compose client use an optional local Engine API adapter? | Proposed |
| [0031](0031-linux-alpha-package.md) | How should the limited alpha install and retain state on Debian and Ubuntu? | Proposed |
| [0032](0032-pacoca-live-provisioning.md) | How does a Paçoca Live guest recover engine state across fresh installations? | Proposed |
| [0033](0033-product-architecture.md) | Which components must be present to run a workload? | Proposed |
| [0034](0034-public-api-and-rust-client.md) | How can independent clients share a versioned local API and Rust SDK? | Proposed |
| [0035](0035-persistent-macos-vm.md) | How should a persistent Linux guest on Apple silicon own state and host access? | Proposed |
| [0036](0036-native-desktop.md) | How can an optional Rust desktop client observe and configure the engine? | Proposed |
| [0037](0037-cross-platform-packaging.md) | How should Linux and Mac components install and update independently? | Proposed |
| [0038](0038-docker-conformance.md) | Which comparisons justify a Docker compatibility claim? | Proposed |
| [0039](0039-reviewed-pulls-and-namespace-init.md) | How can the Linux preview pull reviewed roots and stop Alpine sleep without a forced kill? | Proposed |
| [0040](0040-reviewed-tags-layers-and-removal.md) | How can reviewed tags and layered roots support safe local image removal? | Proposed |
| [0041](0041-linux-storage-preview.md) | Which storage survives a local container replacement, and who may remove it? | Proposed |
| [0042](0042-isolated-network-preview.md) | Can an isolated peer discover a service while only the guest loopback publishes it? | Proposed |
| [0043](0043-compose-counter.md) | Can Compose preserve the counter while replacing a pair of isolated services? | Proposed |
| [0044](0044-compose-services.md) | Can Nginx wait for a healthy Redis and recover within a bounded retry budget? | Proposed |
| [0045](0045-generic-oci-execution.md) | Can one engine run new OCI images from verified configuration without application-specific code? | Proposed |
| [0046](0046-linux-tags-and-terminal.md) | Can reviewed Hub names and a foreground terminal use the same Linux controller? | Proposed |
| [0047](0047-public-hub-policy.md) | Can an operator admit new public repositories and commands without pre-registering every image? | Proposed |
| [0048](0048-application-profiles.md) | Can larger application images use verified scripts, explicit environment values and individual resource limits? | Proposed |
| [0049](0049-application-network.md) | How can OCI applications discover peers and publish a loopback TCP port without host forwarding? | Proposed |
| [0050](0050-oci-compose.md) | Can Compose run verified OCI applications with project DNS and explicit loopback publication? | Proposed |
| [0051](0051-stateful-compose.md) | How can OCI Compose preserve data, gate startup on health and bound replacements? | Proposed |
| [0052](0052-compose-storage.md) | How do multiple volumes, a read-only bind and writable state behave across retries and recreation? | Proposed |
| [0053](0053-compose-configuration.md) | How do public settings, file secrets, numeric users and executable probes interact in Compose? | Proposed |
| [0054](0054-compose-service-policy.md) | Which operator grants allow a new Compose application to run without changing Skifflet? | Proposed |
| [0055](0055-concurrent-compose-projects.md) | How can projects share a controller while retaining independent resources and progress? | Proposed |
| [0056](0056-project-network-policy.md) | Which peers, listeners and outbound destinations can each network attachment reach? | Proposed |
| [0057](0057-container-storage.md) | Which writes survive restart, recreation and ordinary teardown? | Proposed |
| [0058](0058-project-reconciliation.md) | How do updates and recovery preserve confirmed ownership and committed data? | Proposed |
| [0059](0059-compose-reference-trial.md) | How can two Linux engines run the same four-service project with comparable evidence? | Proposed |
| [0060](0060-read-only-docker-inventory.md) | How can the original Docker CLI list one project without mutation authority? | Proposed |
| [0061](0061-observe-docker-project.md) | How can the Docker CLI inspect one project, its resources, logs and live usage? | Proposed |
| [0062](0062-docker-container-lifecycle.md) | How can an authorized Docker client change a single container without affecting its siblings? | Proposed |
| [0063](0063-docker-pull-create-run.md) | How can a scoped Docker client import, create and run standalone containers? | Proposed |
| [0064](0064-public-docker-jobs.md) | How can the original Docker CLI run public Hub images with custom arguments under local policy? | Proposed |
| [0065](0065-docker-interactive-terminal.md) | How can the Docker CLI attach an interactive shell at start or inside a running container? | Proposed |
| [0066](0066-docker-run-resources.md) | How can Docker run configure a standalone job, retain its data and publish one private TCP service? | Proposed |
| [0067](0067-docker-standalone-services.md) | How can a detached Docker service hold multiple named volumes and TCP mappings until stopped? | Proposed |
| [0068](0068-standalone-restart-and-init.md) | When may a detached service restart, recover after boot and delegate PID 1 to init? [Trial](../../validation/v0300/README.md) | Proposed |
| [0069](0069-installed-controller-recovery.md) | How can an installed controller recover failed services without duplicating workloads or undoing a stop? [Trial](../../validation/v0310/README.md) | Proposed |
| [0070](0070-installed-docker-adapter-and-execution-policy.md) | How can a persistent Docker endpoint admit only reviewed commands and resources across boots? [Trial](../../validation/v0320/README.md) | Proposed |
| [0071](0071-terminal-access-and-policy-administration.md) | How can a terminal user run approved Docker commands while native policy administration stays restricted to the operator? [Trial](../../validation/v0330/README.md) | Proposed |
| [0072](0072-flexible-offline-execution.md) | How can an operator delegate arbitrary offline commands across verified local images within configurable resource ceilings? [Trial](../../validation/v0340/README.md) | Proposed |
| [0073](0073-policy-controlled-hub-import.md) | How can the Docker CLI import public Hub images without expanding the authority of flexible offline jobs? [Trial](../../validation/v0350/README.md) | Proposed |
| [0074](0074-automatic-pull-on-miss.md) | How can Docker run fetch a missing, pre-reviewed image while keeping execution and download grants independent? [Trial](../../validation/v0360/README.md) | Proposed |
| [0075](0075-trusted-repository-tags.md) | How can an operator trust a repository to update tags without changing existing containers? [Trial](../../validation/v0370/README.md) | Proposed |
| [0076](0076-offline-image-management.md) | How can the original Docker CLI inspect, tag and retire local images without breaking existing containers? [Trial](../../validation/v0380/README.md) | Proposed |
| [0077](0077-persistent-http-pilot.md) | How should a sustained synthetic HTTP pilot be isolated and measured on a shared Linux host? | Proposed |
| [0078](0078-private-pulse-failover.md) | How can one private client endpoint survive loss of either synthetic application path? | Proposed |
| [0079](0079-native-compose-catalog.md) | How can the Rust engine discover arbitrary admitted Compose services and their live bindings? | Proposed |
| [0080](0080-native-catalog-rollout.md) | How can a private route adopt native discovery one replica at a time? | Proposed |
| [0081](0081-independent-rust-gateway.md) | Can a separate Rust gateway qualify and balance private routes from native catalog evidence? | Proposed |
| [0082](0082-permanent-private-gateway.md) | How can the private listener move to the Rust gateway and survive a relay outage? | Proposed |

## Hosted sites

| ADR | Question | Status |
| --- | --- | --- |
| [0083](0083-hosted-site-boundary.md) | What must a hosted site prove before serving paying customers? | Proposed |
| [0084](0084-paired-guest-trial.md) | How does one offline guest respond when the other reaches its resource limits? | Proposed |
| [0085](0085-guest-storage-and-power-loss.md) | Which guest data and services survive a hard virtual power cut? | Proposed |
| [0086](0086-hosted-site-boot-recovery.md) | When can a verified immutable site resume once after boot loss? | Proposed |
| [0087](0087-clean-guest-rebuild.md) | Can a new guest serve the same site and recover confirmed data without the original disk? | Proposed |
| [0088](0088-offline-rollback.md) | Can we roll back the engine and OS while retaining newer acknowledged data? | Proposed |
| [0089](0089-two-host-failover.md) | Can an independent gateway preserve reads through either guest outage on separate machines? | Proposed |
| [0090](0090-gateway-redundancy.md) | Can a client preserve site reads when either independent Gateway process exits? | Proposed |
| [0091](0091-public-ingress.md) | Can an ordinary browser retain one public HTTPS origin across the loss of a complete serving host? | Proposed |
| [0092](0092-replicated-orders.md) | Can one durable journal preserve confirmed orders and fence writers through either guest loss? | Proposed |
| [0093](0093-agent-delegation.md) | How can a node agent request bounded deployments without operator access? | Proposed |
| [0094](0094-delegated-capacity.md) | How can the delegated controller bound concurrent projects and reclaim unused images? | Proposed |
| [0095](0095-delegated-registry-auth.md) | How can an unprivileged worker read a private repository without giving the agent its credentials? | Proposed |
| [0096](0096-managed-boot.md) | How can multiple delegated projects return after repeated boots? | Proposed |
| [0097](0097-delegated-limits.md) | Which effective admission limits can a delegated agent discover? | Proposed |
| [0098](0098-qualify-loop-state.md) | Can managed state recover safely on file-backed ext4? | Proposed |

## Linux Compose review sequence

The [v0.15 guest report](../../validation/v0150/RESULTS.md) covers one
reviewed application. Use these proposed milestones to evaluate each
new capability independently. The version labels describe review targets.
[ADR 0001](0001-record-decisions-first.md) still governs each experiment.

| Target | Review | Evidence required before expanding the claim |
| --- | --- | --- |
| [v0.16.0](../../validation/v0160/README.md) | [Service policy](0054-compose-service-policy.md) | A different application runs under new grants with the same binaries. Direct API calls cannot bypass them. |
| [v0.17.0](../../validation/v0170/README.md) | [Concurrent projects](0055-concurrent-compose-projects.md) | One project progresses while another is blocked. Names, receipts and cleanup stay scoped. |
| [v0.18.0](../../validation/v0180/README.md) | [Network policy](0056-project-network-policy.md) | Verify permitted and forbidden paths from each caller. Qualify controlled egress separately. |
| [v0.19.0](../../validation/v0190/README.md) | [Storage lifetimes](0057-container-storage.md) | Observe distinct markers across restart, recreation and down. |
| [v0.20.0](../../validation/v0200/README.md) | [Reconciliation](0058-project-reconciliation.md) | Update a single service, recover interrupted operations and compare the same four-service project on two engines. |
| [v0.21.0](../../validation/v0210/README.md) | [Native comparison](0059-compose-reference-trial.md) | Compare unchanged project inputs and application behavior in separate Linux guests. |

Track the [comparison](0038-docker-conformance.md#four-service-comparison)
separately from original Docker client support, Mac behavior and
[release qualification](0024-alpha-release-criteria.md).

The [v0.22.0 report](../../validation/v0220/README.md) for the
[read-only adapter trial](0060-read-only-docker-inventory.md)
starts the original-client suite with Docker container listings.
[ADR 0061](0061-observe-docker-project.md) extends the suite with
[project observations](../../validation/v0230/README.md) through the same client.
[ADR 0062](0062-docker-container-lifecycle.md) introduces a distinct
[control grant](../../validation/v0240/README.md) for individual members.
[ADR 0063](0063-docker-pull-create-run.md) adds the
[standalone pull, create and run trial](../../validation/v0250/README.md).
[ADR 0064](0064-public-docker-jobs.md) extends the standalone profile to
[public Hub jobs with custom arguments](../../validation/v0260/README.md).
[ADR 0065](0065-docker-interactive-terminal.md) adds a separate
[interactive terminal trial](../../validation/v0270/README.md) for run and exec.

[ADR 0066](0066-docker-run-resources.md) covers [standalone job resources](../../validation/v0280/README.md)
for named storage, explicit environment assignments and TCP publication.

[ADR 0067](0067-docker-standalone-services.md) covers the
[detached service trial](../../validation/v0290/README.md) with
multiple mounts, port reservations, stop and wait.

## Product architecture after the limited alpha

Start with [component ownership](0033-product-architecture.md) and follow
a request through the [public API](0034-public-api-and-rust-client.md).
Review the [persistent Mac guest](0035-persistent-macos-vm.md) separately
from the disposable sessions. Check that [Desktop](0036-native-desktop.md)
can be removed from the [installation](0037-cross-platform-packaging.md)
without stopping workloads. These are proposals. See the
[alpha release notes](../../packaging/deb/NOTES.md) for current limits.

## Docker Compose interoperability

Start with the [acceptance project](0025-compose-compatibility.md#first-acceptance-project).
Trace the database through [image selection](0026-image-management-and-oci-storage.md),
[volume attachment](0027-volumes-and-bind-mounts.md) and
[project networking](0028-networking-and-ports.md). Check which identities
survive a [restart or recreation](0029-compose-project-lifecycle.md#map-project-and-runtime-identity).
Compare the same behavior through the [optional API adapter](0030-docker-engine-api.md)
separately. Record results by claim and host in the
[conformance matrix](0038-docker-conformance.md). The
[Linux alpha scope](0024-alpha-release-criteria.md) remains unchanged.

## Review after the proof of concept

[ADR 0001](0001-record-decisions-first.md) remains the accepted process.
The table groups the original proposals by what a maintainer can decide
from the evidence. Each linked outcome records the limits of the trial.
Approval of a scope, technical acceptance and release approval are separate.

| Records | Evidence for review | Decision still needed |
| --- | --- | --- |
| 0002, 0003, 0006, 0010 | [OCI handoff](../../experiments/stage1/results/README.md) and [isolation](../../experiments/stage4/results/README.md) on Debian amd64 | Consider adopting the fixed workload profile and short-lived launcher for this guest. Recheck dependencies for the integrated build. |
| 0004, 0011, 0012 | [Linux process](../../experiments/stage0/results/README.md), [OCI races](0011-process-ownership-and-lifecycle.md#outcome) and [resource limits](0012-cgroup-ownership.md#outcome) | Recheck [startup cancellation and expiry](0021-startup-cancellation-and-deadline.md#outcome) with the integrated controller before generalizing supervision. |
| 0005, 0013 | [Running replica](../../experiments/stage2/results/README.md) and [short jobs](../../experiments/stage3/results/README.md) | Consider adopting invocation identity and independent exit evidence. Verify shared-ledger recovery and the [client contract](0022-local-api-and-cli.md) together. |
| 0007 | [Five paired rounds](../../experiments/stage5/results/README.md) on one vCPU | Retain the measurement method. Repeat it with the [integrated controller](0020-integrated-rust-engine.md) before generalizing. |
| 0008, 0009, 0014 | [Local projection](../../experiments/stage6/results/README.md) and [synthetic impact](../../experiments/stage7/results/README.md) | Consider adopting read-only observation and caller-specific answers. Verify the [shared report contract](0023-versioned-catalog-reports.md) before connecting hosts. |
| 0015–0019 | [Apple silicon results](../../experiments/macos/results/README.md) from separate session profiles | Review each exception independently. Keep Mac features outside the Linux release criteria. |

The [stage 8 experiment](../../experiments/stage8/results/README.md)
evaluated startup cancellation and expiry with fixed workloads. See the
[alpha milestones](0024-alpha-release-criteria.md) for the remaining
integration and release criteria.

## Stage 1 findings

The [OCI trials](../../experiments/stage1/results/README.md) exposed two
gaps in startup supervision. ADR 0011 records what happens when
[stop races startup](0011-process-ownership-and-lifecycle.md#stop-during-oci-startup)
and when [the launcher dies before OCI start](0011-process-ownership-and-lifecycle.md#launcher-loss-before-oci-start).
[ADR 0021](0021-startup-cancellation-and-deadline.md) proposes a policy
for both cases. [ADR 0007](0007-evaluation.md#regression-tests-for-the-oci-handoff)
lists the regression tests.

## Review order

1. Read the [service model](0008-live-service-catalog.md#service-model) for
   the meaning of Service, Instance, Interface and Dependency. These concepts
   apply on the first host even when no shared catalog is available.
2. Check the workload, isolation and host assumptions in 0002, 0006 and 0010.
3. Read 0003–0005 alongside the proposed ownership sequence in 0011,
   delegation in 0012 and local state in 0013. Use the
   [evaluation stages](0007-evaluation.md#advance-one-question-at-a-time)
   to identify the first observation that would rule out the design.
4. Review the [limits of observation](0014-execution-observation-and-control.md).
   Return to [ADR 0008](0008-live-service-catalog.md) for the optional
   multi-host view. Review its evidence rules separately from the local tests.
5. Walk through the [drain example in ADR 0009](0009-consumer-reachability-and-impact.md#worked-example).
   Check which callers retain a path, which lose their last path and where
   the evidence is incomplete.

Use the [ADR template](template.md) for new decisions. Keep evidence and
links to superseding decisions in the relevant record.
