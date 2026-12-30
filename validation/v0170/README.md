# Linux 0.17.0-dev.1 · Run independent Compose projects under one controller

ADR 0055 builds on the [offline inventory](../v0160/README.md).
Use a fresh private state directory. Keep the same preview installation
paths and fixture digests. Never point this controller at a v0.16 ledger.
Stage the two scripts here alongside the previous scripts. Run as a
nonprivileged builder in an empty staging directory.

```sh
python3 -IB policy.py > base.json
python3 -IB projects.py < base.json > candidate.json
```

Review each generated YAML file and revision before installing candidate.json
as hub.json. Run `python3 -IBu parallel_projects.py` as root only in the
dedicated test guest. The last scenario kills the verified trial controller.

Two projects share an operator socket. One replica per service, six
reserved services total, each capped at 1 CPU, 256 MiB and 64 tasks.
Private LANs have distinct resolver namespaces. Each graph is ordered by
required edges and bounded by the 16 KiB request limit. Disabled checks
cannot satisfy health. A successful job gate requires an observed main
process exit with code zero. No optional edges or restart propagation.

## Observed in Linux amd64

* During a nine-second prerequisite in east, west started, became healthy
  and stopped. Both used stock and report, identical image digests and
  identical request keys. East waited for the migration and healthy stock.
* A cycle, a second claim on 127.0.0.1:18080 and a third project were
  refused. A failed prerequisite left west healthy. Replaying an old
  west teardown preserved the new generation.
* Killing the trial controller while report was held withdrew the
  listener. The restarted controller reported a failed start on replay.
  Thirteen attempts were clean, with no pending receipt or network drift.

The reservation ceiling bounds active work. Long-lived storage accounting,
a dedicated catalog feed and automatic recovery remain separate concerns.
