# Stage 6 · Read the local service catalog

Can a local reader distinguish a failed creation, an exited job and a
replacement while the controller continues to work without it? This
[experiment](../../docs/adr/0007-evaluation.md#stages-6-and-7--evaluate-the-catalog-independently)
checks one host. See the [audited results](results/README.md).

## Try the recorded inventory

Use Python 3.11 or later. From `experiments/stage6`, inspect the point where
a replacement joined the surviving replica. No VM or elevated access is needed.

```sh
sed -n '7p' results/online.jsonl | python3 -I -B catalog.py --table
```

In the anonymized output, the IDs ending in 3, 4 and 5 identify the retired
replica, the survivor and its new peer. The job ending in 2 exited with code
42. The failed attempt never acquired an Instance. Replay every snapshot
as JSON and run the offline checks with the following commands.

```sh
python3 -I -B catalog.py < results/online.jsonl
python3 -B -m unittest discover
```

## Evidence boundary

- The [driver](trial.py) uses the original Stage 1 driver for the injected
  pre-creation failure and the exit-42 job. It imports the verified records
  after collection. It calls the unchanged Stage 5 controller functions for
  launch, reconciliation and cleanup of the long-running replicas. It reopens
  SQLite while both replicas are live and checks their original bindings.
  Each additional replica has its own workload, invocation and Instance.
- The [adapter](observe.py) takes a full snapshot after a committed checkpoint.
  It compares the ledger with the reconciled set of live executions. A
  reservation alone cannot publish an Instance. Uncommitted, unresolved and
  contradictory source records fail the trial. Each reader input is a
  versioned JSON line carrying the sequence, observation time, Service key,
  revision, workload, invocation, confirmed Instance if any, state and exit
  code if known. No boot ID, manager ID, PID, cgroup, raw log or bundle is sent.
- The [reader](catalog.py) joins only exact keys in the dedicated
  `example.test/lab/fixtures` partition. Its fixed operator declarations use
  [ADR 0008](../../docs/adr/0008-live-service-catalog.md#service-model).
  A missing declaration is null. The job explicitly offers and requires
  nothing. The idle service declares a status Interface. A declaration-only
  consumer can skip that optional check. These are fixture contracts. No
  application listens on a port, no traffic is inferred and readiness and
  draining remain unknown. A snapshot describes only its observation time.
- One nonblocking pipe carries complete frames of at most 4,096 bytes. Each
  offer is a single atomic write. A closed or full pipe loses that snapshot.
  The controller neither retries nor waits for an acknowledgement. Sequence
  gaps are safe here because each frame replaces the entire local view. The
  reader rejects duplicates and rewinds within a stream. There is no remote
  lease, incremental update protocol or network listener.
- A transient dynamic user reads stdin with no capabilities, private devices,
  a private network and a system call filter denying socket creation. The
  evidence directories, manager socket and D-Bus directory are inaccessible.
  The reader checks its isolation before accepting any trial input.
  It has a 48 MiB memory ceiling, a quarter of one CPU, four
  tasks, a 128 KiB output file limit and a 120-second deadline. It has no
  command path back to the launcher. The operator's trusted driver owns
  reconciliation and the bounded private test history.

## Reproduce on a disposable guest

Only the replay above runs on a workstation. Follow the
[approval and isolation requirements](../../docs/adr/0006-isolation.md)
on the [reference guest](../../docs/adr/0010-host-compatibility.md).
Confirm the clean snapshot, restricted management path, firewall, journal,
storage, lack of shared folders and absence of other engines. Use a private
operator session. Keep the original guest records. The trial creates new
invocation directories and uses a separate ledger per mode.

1. Start from the [Stage 1 installation](../stage1/results/README.md#environment-and-reproducibility).
   Pin [the original driver and launcher source](https://github.com/TrustCodeX/skifflet/tree/fd5d32fe82f4e5b9ee963f9e9a49a8fa600de494/experiments/stage1).
   Check the four installed files against `PINNED` in the driver. Keep
   `/opt/s5` absent. No Docker installation or Stage 5 daemon is used.
2. As root, prepare a new directory under `/opt/skifflet-stage6` named
   after the SHA-256 of [trial.sha256](results/trial.sha256). Use mode 0755
   on directories and 0444 on scripts. Copy the six listed files into it.
   Take `controller.py` and `common.py` from [Stage 5](../stage5/README.md).
   Install the manifest there as `SHA256SUMS`. Keep
   `/var/lib/skifflet-stage6` root-owned and private with mode 0700.
3. From the installation directory, compare the manifest with the reviewed
   digest. Run the isolated reader probe first. Stop on any failed prerequisite.

```sh
sha256sum SHA256SUMS
sha256sum -c SHA256SUMS
python3 -B -m unittest discover
sudo /usr/bin/python3 -I -B "$PWD/trial.py" --probe
sudo systemd-run --collect --quiet --wait --pipe --unit=s6-trial --service-type=exec \
  --property=RuntimeMaxSec=450s --property=LimitCORE=0 --working-directory="$PWD" \
  /usr/bin/python3 -I -B "$PWD/trial.py" --run </dev/null
```

4. Use the private trial ID printed by `--run`. Run the reviewed
   [auditor](audit.py) separately from a trusted root-owned path on the
   guest. It opens the ledger read-only and compares it to the launcher's
   files, each unit result, the planned trace and the actual reader outputs.
   Check the evidence before publishing either export.

```sh
trial="/var/lib/skifflet-stage6/${TRIAL_ID:?}"
sudo /usr/bin/python3 -I -B "${AUDITOR:?}" "$trial" > trace.csv
sudo /usr/bin/python3 -I -B "$AUDITOR" "$trial" --replay > online.jsonl
```

Keep the private directory, logs and raw records on the guest. A failed
audit or unclear ownership requires investigation. Never retry an ambiguous
launch or manufacture missing observations.
