"""Predict new-request outcomes using one immutable catalog revision."""
from dataclasses import asdict, dataclass

from reports import Endpoint, Identity, Inventory, Placement, Scope


@dataclass(frozen=True)
class Dependency:
    provider: str
    interface: str
    required: bool
    fallback: str


@dataclass(frozen=True)
class Operation:
    service: str
    revision: str
    name: str
    uses: tuple[Dependency, ...]


@dataclass(frozen=True)
class Interface:
    service: str
    revision: str
    name: str
    protocol: str
    operation: str | None  # None means an explicitly declared leaf.


@dataclass(frozen=True)
class Route:
    scope: Scope
    caller: Identity
    provider: str
    target: Identity | None
    endpoint: Endpoint
    network: str
    resolver: str
    policy: str
    authorization: str
    via: tuple[str, ...] = ()


@dataclass(frozen=True)
class Observation:
    route: Route
    source: str
    at: int
    stage: str
    outcome: str


@dataclass(frozen=True)
class Snapshot:
    inventory: Inventory
    operations: tuple[Operation, ...]
    interfaces: tuple[Interface, ...]
    routes: tuple[Route, ...]
    evidence: tuple[Observation, ...]
    incomplete: frozenset[tuple[Identity, str, str]] = frozenset()
    trace_coverage: bool = True

    def __post_init__(self):
        if any(r.scope != self.inventory.scope for r in (*self.routes, *(e.route for e in self.evidence))):
            raise PermissionError("path outside partition")
        if any(e.at > self.inventory.now for e in self.evidence):
            raise ValueError("future evidence")


# Receiver policy, independent of the host reporter lease.
MAX_AGE = {"client": 20, "authorized-check": 20, "policy": 30}


def path(view, route, drain):
    observations = []
    facts = set()
    for item in view.evidence:
        if item.route != route:
            continue
        age = view.inventory.now - item.at
        fresh = age < MAX_AGE.get(item.source, 0)
        observations.append(dict(source=item.source, at=item.at, age=age, fresh=fresh,
                                 stage=item.stage, outcome=item.outcome))
        if not fresh:
            continue
        if (item.source in ("client", "authorized-check") and item.stage == "application"
                and item.outcome in ("success", "card declined")):
            facts.add("reachable")
        if item.source == "policy" and item.stage == "authorization" and item.outcome == "denied":
            facts.add("unreachable")
    lost = [host for host in route.via if host in drain]
    if lost:
        state, why = "unreachable", "gateway drained on " + ", ".join(lost)
    elif len(facts) > 1:
        state, why = "unknown", "conflicting evidence"
    elif "reachable" in facts:
        state, why = "reachable", "application response"
    elif "unreachable" in facts:
        state, why = "unreachable", "authorization denied"
    elif not observations:
        state, why = "unknown", "no matching observation"
    elif not any(o["fresh"] for o in observations):
        state, why = "unknown", f"evidence expired (age {min(o['age'] for o in observations)}s)"
    else:
        state, why = "unknown", "insufficient evidence"
    return dict(route=asdict(route), state=state, reason=why, evidence=observations)


def candidate(view, dep, placement, routes, drain, stack):
    row = placement.row
    key = row.key
    target = next((i for i in view.interfaces if (i.service, i.revision, i.name) ==
                   (key.service, row.revision, dep.interface)), None)
    paths = [path(view, r, drain) for r in routes if r.target == key and r.endpoint in row.addresses(view.inventory.now)
             and target and r.endpoint.protocol == target.protocol]
    entry = dict(identity=asdict(key), revision=row.revision, reported=placement.received,
                 expires=placement.expires, paths=paths)
    stale = view.inventory.uncertainty(placement)
    state = "excluded"
    if key.host in drain:
        why = "host drained"
    elif stale:
        state, why = "unknown", stale
    elif row.live is False or row.draining:
        why = "stopped" if not row.live else "already draining"
    elif target is None:
        state, why = "unknown", "missing interface mapping"
    elif row.readiness(dep.interface, view.inventory.now) is False:
        why = "interface unready"
    elif row.live is None or row.draining is None:
        state, why = "unknown", "missing liveness or drain state"
    elif row.readiness(dep.interface, view.inventory.now) is None:
        state, why = "unknown", "missing or expired interface readiness"
    elif not paths:
        state, why = "unknown", "no matching route"
    elif any(p["state"] == "reachable" for p in paths):
        state, why = "eligible", "confirmed path"
        if target.operation is not None:
            nested = operation(view, placement, target.operation, drain, stack)
            entry["downstream"] = nested
            if nested["state"] != "available":
                state = "excluded" if nested["state"] == "blocked" else "unknown"
                why = nested["reason"]
    else:
        uncertain = [p for p in paths if p["state"] == "unknown"]
        state = "unknown" if uncertain else "excluded"
        why = (uncertain or paths)[0]["reason"]
    return dict(entry, state=state, reason=why)


def dependency(view, caller, dep, drain, stack):
    routes = [r for r in view.routes if r.caller == caller and r.provider == dep.provider
              and r.endpoint.interface == dep.interface]
    candidates = [candidate(view, dep, p, routes, drain, stack)
                  for p in view.inventory.rows(dep.provider)]
    opaque = [path(view, r, drain) for r in routes if r.target is None]
    gaps = ["incomplete host " + h for h in view.inventory.missing() if h not in drain]
    if (caller, dep.provider, dep.interface) in view.incomplete:
        gaps.append("incomplete route inventory")
    if any(p["state"] != "unreachable" for p in opaque):
        gaps.append("unattributed gateway backend")
    if any(c["state"] == "eligible" for c in candidates):
        state = "available"
    elif gaps or any(c["state"] == "unknown" for c in candidates):
        state = "unknown"
    else:
        state = "blocked"
    return dict(**asdict(dep), state=state, candidates=candidates, opaque=opaque, gaps=gaps)


def operation(view, caller: Placement, name, drain, stack=()):
    row = caller.row
    key = row.key
    node = (key, name)
    rule = next((o for o in view.operations if (o.service, o.revision, o.name) ==
                 (key.service, row.revision, name)), None)
    result = dict(caller=asdict(key), operation=name, revision=row.revision, dependencies=[])
    stale = view.inventory.uncertainty(caller)
    if stale or node in stack or rule is None:
        reason = stale or ("cycle" if node in stack else "missing operation mapping")
        return dict(result, state="unknown", reason=reason)
    if row.live is False or row.draining or key.host in drain:
        return dict(result, state="excluded", reason="caller unavailable for new work")
    if row.live is None or row.draining is None:
        return dict(result, state="unknown", reason="missing caller liveness or drain state")
    deps = [dependency(view, key, dep, drain, stack + (node,)) for dep in rule.uses]
    result["dependencies"] = deps
    required = {item["state"] for item in deps if item["required"]}
    state = "blocked" if "blocked" in required else "unknown" if "unknown" in required else "available"
    return dict(result, state=state, reason=f"{key.service}.{name} {state}")


def assess(view, caller, name, drain):
    """Only the proposed host set varies. Never update the collector or run a fallback."""
    if caller not in view.inventory.rows(caller.row.key.service):
        raise PermissionError("caller outside this snapshot")
    drain = frozenset(drain)
    if not drain <= dict(view.inventory.hosts).keys():
        raise ValueError("unknown host")
    before = operation(view, caller, name, frozenset())
    after = operation(view, caller, name, drain)
    changes = list(zip(before["dependencies"], after["dependencies"]))
    degraded = [f"{new['provider']}.{new['interface']}" for old, new in changes
                if not new["required"] and old["state"] == "available" and new["state"] != "available"]
    state = after["state"]
    if state == "blocked" and before["state"] == state:
        impact = "already blocked"
    elif state != "available":
        impact = state
    elif any(old["required"] and count(old) > count(new) for old, new in changes):
        impact = "reduced redundancy"
    elif degraded:
        impact = "possible degradation"
    else:
        impact = "still available"
    return dict(before=before, after=after, impact=impact, optional_losses=degraded)


def count(item):
    return sum(c["state"] == "eligible" for c in item["candidates"])


def review_candidates(view, caller):
    """Keep last-seen call evidence separate from declared runtime edges."""
    if caller not in view.inventory.rows(caller.row.key.service):
        raise PermissionError("caller outside this snapshot")
    identity = caller.row.key
    declared = {(d.provider, d.interface) for op in view.operations
                if op.service == identity.service and op.revision == caller.row.revision for d in op.uses}
    last = {}
    for event in view.evidence:
        route = event.route
        pair = (route.provider, route.endpoint.interface)
        if (route.caller == identity and event.source == "client" and
                event.stage == "application" and pair not in declared):
            last[pair] = max(last.get(pair, event.at), event.at)
    return [dict(provider=p, interface=i, last_seen=t, age=view.inventory.now - t,
                 coverage="present" if view.trace_coverage else "missing",
                 stale=view.inventory.now - t >= MAX_AGE["client"])
            for (p, i), t in sorted(last.items())]
