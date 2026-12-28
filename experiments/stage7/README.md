# Stage 7 · Predict the impact of a change on each caller

A, D and E all run checkout. All three can currently place an order.
If the operator drains payment host B, will a new order still go through?
This offline replay evaluates [ADR 0008](../../docs/adr/0008-live-service-catalog.md)
and [ADR 0009](../../docs/adr/0009-consumer-reachability-and-impact.md)
using synthetic reports for seven hosts on one machine.

## Try the replay

Use Python 3.11 or later from `experiments/stage7`. The CLI uses only the
standard library. Every change is hypothetical. It has no command channel,
network client, controller import or workload credentials.

```sh
python3 -I -B replay.py
python3 -I -B replay.py --caller D
python3 -I -B replay.py --caller E --case fresh-e
python3 -I -B replay.py --caller A --case gateway --json
python3 -I -B replay.py --caller S --case second-drain
python3 -I -B replay.py --case cache-drain
python3 -I -B replay.py --drain B --drain C
```

The table lists hosts for the primary dependency of each operation.
A question mark denotes an unresolved candidate or missing coverage.
Read the projected explanations below the table for other requirements,
excluded paths and optional fallbacks. Use `--json` to inspect both views,
including endpoint bindings, policy context, evidence ages and upstream
decisions. See the [guest results](results/README.md) and [all cases](results/impact.csv).

```mermaid
flowchart LR
    S["Store S · buy"] --> A["Checkout A"]
    S --> D["Checkout D"]
    A --> B["Payments B · proposed drain"]
    D --> B
    E["Checkout E"] --> B
    A -->|"charge confirmed"| C["Payments C · ready"]
    D -.->|"policy denies"| C
    E -.->|"check expired"| C
```

The diagram shows the main checkout and payment paths. Store S also has
an explicit denial for checkout E. The store's answer depends on which
checkout paths can still reach payments. Merely counting healthy payment
replicas would give all three checkout callers the same answer.

## How the replay works

1. [Synthetic inputs](scenarios.py) separate owner contracts, host records,
   intended routes and client observations. All inputs belong to the
   `example.test/sandbox/shop` partition. The fixture assigns reporter
   identities. It does not implement authentication. K supplies the
   optional cache. An observed call to an undeclared risk service remains
   a review candidate.
2. The [collector](reports.py) accepts complete snapshots and ordered
   changes from the principal assigned to each host. The collector's
   logical clock sets 30-second leases. A duplicate cannot renew a lease.
   A new generation, a gap or a disconnect requires a full snapshot before
   the reader can claim complete coverage. A removal must match the exact
   Instance and invocation. Expired rows remain visible as last known facts.
3. The [evaluator](impact.py) compares the same immutable view twice at
   logical second 100. Only the proposed set of drained hosts changes.
   Eligible replicas need a fresh report, the right ready Interface, no
   drain and a confirmed path. The path includes the caller, binding,
   network, resolver, policy, authorization context and any intermediary.
   Two confirmed addresses for one Instance still count once.
4. Client interactions and authorized checks expire after 20 seconds,
   separately from the 30-second policy evidence. An application response
   can prove access even when a card is declined. A TCP handshake, timeout
   or conflicting evidence leaves reachability unknown. An opaque proxy
   cannot prove which backend served a call.
5. A required dependency blocks the operation only when all alternatives
   are ruled out. Known paths win over uncertain alternatives. Missing
   host or route coverage leaves an otherwise unresolved dependency
   unknown. Optional loss shows the declared fallback. Nothing executes it.
   The upstream walk follows explicit Interface-to-operation mappings.
   Missing mappings and repeated caller-operation pairs stop that branch
   with an unknown result. Other branches are evaluated independently.

## Verification

```sh
python3 -B -m unittest discover
python3 -I -B replay.py --matrix | cmp - results/impact.csv
```

The [report tests](test_reports.py) exercise ordering, leases, disconnects
and scope. The [impact tests](test_impact.py) check the worked example,
alternate paths, cycles, caller isolation, evidence quality and immutability.
The matrix lists all standard scenarios and all four assessed callers.

### Reproduce on the disposable guest

Follow [ADR 0007](../../docs/adr/0007-evaluation.md#stages-6-and-7--evaluate-the-catalog-independently).
This trial requires no OCI launch, real drain, discovery service or traffic.
The [Stage 6 inventory](../stage6/README.md) established local identity
handling. Stage 7 supplies its own synthetic identities and never reads
the private ledger. Stage 6 and Stage 1 evidence directories exist on the
reference guest and are masked from the replay.

Place only the seven Python files and [the manifest](results/trial.sha256)
in a fresh directory accessible to a dynamic user. Set `bundle` to its
absolute path. Verify the manifest and the approved file list before use.
From the guest operator shell run the following commands.

```sh
(cd "$bundle" && sha256sum -c trial.sha256)
sudo -n systemd-run --collect --quiet --wait --pipe --unit=s7-replay --service-type=exec \
  -p DynamicUser=yes -p NoNewPrivileges=yes -p CapabilityBoundingSet= -p PrivateNetwork=yes \
  -p PrivateDevices=yes -p ProtectSystem=strict -p ProtectHome=yes -p PrivateTmp=yes \
  -p 'InaccessiblePaths=/var/lib/skifflet-stage1 /var/lib/skifflet-stage6 /run/dbus /run/systemd/private' \
  -p 'SystemCallFilter=~@network-io' -p SystemCallErrorNumber=EPERM \
  -p TasksMax=4 -p MemoryMax=64M -p CPUQuota=25% -p RuntimeMaxSec=45s -p LimitCORE=0 \
  -p "BindReadOnlyPaths=$bundle:/run/skifflet-replay" --working-directory=/run/skifflet-replay \
  /usr/bin/python3 -I -B /run/skifflet-replay/lab.py </dev/null > impact.csv
```

The [guest entry point](lab.py) checks isolation and executes the tests
before emitting the CSV. The transient process gets no capabilities,
a private network, no sockets and a read-only source mount. Compare the
guest CSV with the offline run. Check the guest route tables, policy rules
and workload units before and after the experiment.

## Limits

The scenarios have bounded, trusted inputs and one process acting as
collector. They do not test a distributed transport, actual caller
authorization, wall-clock convergence, production-scale graph traversal,
spare capacity, application failover or live maintenance. No observation
grants permission to call a service or change its contract.
