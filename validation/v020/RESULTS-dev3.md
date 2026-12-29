# Linux 0.2.0-dev.3 · Tags, OCI changesets and image retirement

One complete [two-phase trial](trial.py) on a disposable Debian 13 amd64
guest with systemd, cgroup v2 and a fresh ledger. The earlier preview stores
were left intact. The [reviewed manifest and tree hashes](../../crates/engine/images.json)
are part of the build. This evidence applies only to those pins.

## Registry phase

- Started with no images or attempts. Rejected a missing image at run time,
  an unreviewed tag, an unbound tag and a mismatched digest.
- Pulled the two existing pins. Concurrent equivalent Alpine requests
  returned one pull ID. A different tag policy and removal during that
  download conflicted. A mismatched poll ID returned unknown.
- Resolved `alpine:3.23` and `hello-world:latest` against the cached
  manifests. Pulled `bash:5.3` from an OCI index, removed it by qualified
  digest and pulled it again. All three inventory bindings matched.
- Only the worker UID received temporary registry HTTPS access. The firewall
  ruleset hash matched its baseline again before the offline phase.

## Offline phase

| Check | Observed |
| --- | --- |
| Cache | Each digest hit its verified entry. An unpublished directory was invisible. Refresh of the Bash tag with egress blocked returned unavailable and preserved the prior local binding. |
| Corruption | Same-length substitutions for the Alpine manifest and final Bash layer blocked inventory and new runs. Removal of the corrupted image failed. Original bytes restored before execution. |
| Layered root | A fixed BusyBox command verified the SHA-256 of the release file, Bash binary and entrypoint script, one from each layer. Neither the Bash interpreter nor the script was launched. |
| Retirement | The stopped job still held a reference. Removal by tag succeeded after cleanup. The image stayed absent across controller restart. Replaying the original request recovered the same receipt. A fresh start failed and both unrelated images remained. |
| Running reference | Removing Alpine by tag while sleep ran and by alias after controller restart both conflicted. The same instance, PID 1 and child survived controller restart. |
| Previous behavior | The overlapping greeting, natural sleep, UID and release checks passed. All three early stops forwarded TERM, reaped signal 15 and exited 0. The abandoned start reply replayed once. |
| Final audit | Eight resolved, cleaned attempts, nineteen receipts and SQLite integrity OK. No residual trial processes, units, timers or workload cgroups. Two cached images. Controller stopped, temporary name map removed and firewall baseline checked again. |

## Reproduction and limits

See the [build and guest procedure](README.md). The guest passed 11 Rust
workspace and 11 legacy alpha tests. The build host passed 31 Python tests
and the workspace formatting and Clippy checks. Synthetic archives covered
whiteouts, opaque directories, inherited symlinks, replacement and layer
ordering. Synthetic indexes covered changed, missing and ambiguous child
descriptors. The public tags did not move during the trial.

| Executable | SHA-256 |
| --- | --- |
| CLI | `71c21d77401aa39bece9304c104e14f8127e1b9b1d838e8bd9ad7af09efb8b3c` |
| Engine | `a94ebd64588b3c29ee0fffa4ad4aa63e3b14c10565ec2b751c633e0242f737f0` |
| Static init | `3e5f9cd4ea04ab8b49d1634ccc7b6cc88e9a9e3ca1dfa60476fc9fa48d9d7100` |

No reboot, shared blob collection, unreviewed tags, general-purpose shell,
writable root or release was tested.
