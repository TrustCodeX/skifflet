# Docker Hub import and offline execution on Linux 0.35.0-dev.1

[Decision](../../docs/adr/0073-policy-controlled-hub-import.md) · [Operator guide](../../packaging/v0350/README.md)

The original Docker CLI 29.9.3 used one private context on an isolated
Debian 13 amd64 guest. The client ran as an ordinary login without a
Docker daemon. The operator controlled admission through the native CLI.
The initial deployment had an empty store and no active grant.

## Public image evidence

A separate machine fetched the official Docker Hub indexes, selected
the Linux amd64 descriptors and checked manifest lengths and hashes.
The client and native inventory in the guest returned the same digests.

| Image reviewed | Docker selector used | Platform manifest |
| --- | --- | --- |
| Alpine 3.22 | Tag | `sha256:9db2934886712d877c932e07249c75a59e6ca27adfbccc05261987a17bef2d63` |
| BusyBox 1.37.0-musl | Digest | `sha256:47e8a8e752c64dd4f9135800f970f5a666ad53e2d3fea8e2fba8eea4ebe6fb1a` |

Only the unprivileged importer had a temporary outbound HTTPS exception
to reviewed addresses for Docker authentication, registry and layer
delivery. The guest used a private hosts file and no DNS. The address
set expired after 115 seconds with a separate cleanup timer. The two
cold pulls and checks took about five seconds. Cleanup removed the
exception immediately. The full firewall ruleset hash matched the
baseline before execution and again after cleanup.

| Check | Observation |
| --- | --- |
| Missing grant | Validation left the policy locked. Pull was refused. |
| Invalid updates | An ambiguous tag plus digest grant, a partial wildcard and an execution policy failed without replacing the accepted document. |
| Source selection | Another repository, a tag for the pinned BusyBox grant, a mismatched digest and another registry were rejected. |
| Phase separation | Creation failed even after both images were present. A revoked import could not pull again. The offline controller rejected version 3, an explicit pull and a run against a missing tag. |
| Execution ceilings | Requests for 49 MiB or 0.75 CPU exceeded the selected rule and failed. No refused request allocated a job. |
| Alpine | Shell arithmetic returned `323`. Inspect reported the requested 250 milli-CPUs, 32 MiB and 12 tasks. |
| BusyBox | A direct printf preserved spaces and the literal text `$HOME`. Inspect reported inherited values of 500 milli-CPUs, 48 MiB and 16 tasks. |
| Cleanup | Both jobs exited successfully, ran as 65532:65532 with read-only roots and network mode none, and were removed after revocation. The ledger passed integrity checking. Both invocations were resolved and clean, with no remaining workload cgroups. |

The operator stopped the importer and its timers, removed staging and
left the offline preview locked with both images cached. The earlier
default Docker context still reported 0.33.0-dev.1. The trial involved
no real data, personal credentials, volumes, port mappings or reboot.

## Reproduce

Review current platform digests first. Tags may have changed. Follow
the [operator guide](../../packaging/v0350/README.md) for the install
and phase transitions. Use the harness in place of the manual example
commands. Copy this directory to root-owned staging with no untrusted
writers. The selected login needs noninteractive sudo for the lab's
native operator commands. Use assertions and an empty deployment.

1. Run `python3 -I -u trial.py before` with egress denied.
2. Arrange an independently expiring, UID-scoped window and unconditional
   restoration of the guest firewall. Inside it run
   `timeout -k 2 105 python3 -I -u trial.py pull`. Close the window on
   success or failure. The harness never edits the guest firewall.
3. Check the original firewall, absence of worker processes, reviewed
   digests and locked policy. Run `python3 -I -u trial.py after`.
4. Switch to the offline controller and confirm the importer is inactive.
   From the reviewed staging directory run the following commands.

```sh
sudo systemd-run --unit=skifflet-v0350-guard --collect --on-active=8min /usr/bin/python3 -I "$PWD/guard.py"
python3 -I -u trial.py run
sudo /opt/skifflet-v0350/skifflet policy show --json
docker --config "$HOME/.docker-skifflet-v0350" --context skifflet-v0350 ps -a
```

After confirming zero rules and no remaining jobs, stop the guard timer.
If interrupted, revoke the active policy and inspect the trial objects
before removing them. Do not switch to execution after an incomplete pull
or before verifying restoration.

Formatting, release Clippy with warnings denied and systemd unit checks
passed. The guest passed 121 Rust tests and 18 importer tests. Three
packet tests passed on the build host. The linker ignored a deprecated
optimization setting. Wildcard and namespaced repository selection were
tested in Rust. The live downloads covered only the two official images.
No private registry, automatic download during run, reboot recovery or
general image compatibility claim follows from this test.
