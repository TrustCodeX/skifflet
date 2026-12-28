"""Scoped, in-memory host report replay. The collector owns the clock."""
from dataclasses import dataclass

Scope = tuple[str, str, str]  # trust domain, environment, namespace


@dataclass(frozen=True)
class Identity:
    host: str
    service: str
    instance: str
    invocation: str


@dataclass(frozen=True)
class Endpoint:
    interface: str
    protocol: str
    network: str
    address: str
    binding: str


@dataclass(frozen=True)
class Instance:
    key: Identity
    revision: str
    endpoints: tuple[Endpoint, ...]
    ready: frozenset[str]
    live: bool | None = True
    draining: bool | None = False

    def readiness(self, name, now):
        # The original fixture explicitly declares a complete ready set.
        return name in self.ready

    def addresses(self, now):
        return self.endpoints


@dataclass(frozen=True)
class Report:
    scope: Scope
    host: str
    generation: int
    sequence: int
    kind: str
    rows: tuple[Instance, ...] = ()
    remove: Identity | None = None


@dataclass(frozen=True)
class Placement:
    scope: Scope
    row: Instance
    received: int
    expires: int


@dataclass(frozen=True)
class Host:
    generation: int = 0
    sequence: int = 0
    gap: bool = True
    placements: tuple[Placement, ...] = ()
    reported_until: int = 0


@dataclass(frozen=True)
class Inventory:
    scope: Scope
    revision: int
    now: int
    hosts: tuple[tuple[str, Host], ...]

    def rows(self, service):
        return tuple(p for _, host in self.hosts for p in host.placements
                     if p.row.key.service == service)

    def missing(self):
        return tuple(name for name, host in self.hosts if host.gap or self.now >= host.reported_until)

    def uncertainty(self, placement):
        host = dict(self.hosts)[placement.row.key.host]
        if host.gap:
            return "report gap"
        if self.now >= placement.expires:
            return "lease expired"
        return None


class Collector:
    """One fixed reader partition. Synthetic principals are assigned by the harness."""

    def __init__(self, scope, hosts, ttl=30):
        self.scope = scope
        self.hosts = {host: Host() for host in hosts}
        self.revision = 0
        self.clock = 0
        self.ttl = ttl

    def apply(self, principal, report, received):
        name = report.host
        if (principal != (self.scope, name) or report.scope != self.scope or name not in self.hosts
                or any(row.key.host != name for row in report.rows)
                or (report.remove and report.remove.host != name)):
            raise PermissionError("report outside publisher scope")
        g, seq = report.generation, report.sequence
        if received < self.clock or g < 1 or seq < 1:
            raise ValueError("invalid clock or cursor")
        if not ((report.kind == "snapshot" and not report.remove)
                or (report.kind == "upsert" and len(report.rows) == 1 and not report.remove)
                or (report.kind == "remove" and not report.rows and report.remove)):
            raise ValueError("invalid report")
        old = self.hosts[name]
        if (g, seq) <= (old.generation, old.sequence):
            return "ignored"
        until = received + self.ttl
        if report.kind == "snapshot":
            current = {}
        elif old.gap or g != old.generation or seq != old.sequence + 1 or received >= old.reported_until:
            self._save(name, Host(g, seq, True, old.placements, old.reported_until), received)
            return "gap"
        else:
            current = {p.row.key.instance: p for p in old.placements}
        if report.remove:
            entry = current.get(report.remove.instance)
            if not entry or entry.row.key != report.remove:
                # Consume the cursor, but never turn a stale removal into a renewal.
                self._save(name, Host(g, seq, False, old.placements, old.reported_until), received)
                return "ignored"
            del current[report.remove.instance]
        for row in report.rows:
            current[row.key.instance] = Placement(self.scope, row, received, until)
        if report.kind == "snapshot" and len(current) != len(report.rows):
            raise ValueError("duplicate Instance")
        placements = tuple(current.values())
        others = [p for host, state in self.hosts.items() if host != name for p in state.placements]
        for field in ("instance", "invocation"):
            keys = [getattr(p.row.key, field) for p in (*others, *placements)]
            if len(set(keys)) != len(keys):
                raise ValueError("conflicting identity")
        # A heartbeat for one Instance cannot refresh its neighbors.
        self._save(name, Host(g, seq, False, placements, until), received)
        return "accepted"

    def _save(self, name, host, received):
        self.hosts[name] = host
        self.revision += 1
        self.clock = received

    def disconnect(self, now):
        if now < self.clock:
            raise ValueError("out-of-order disconnect")
        for name, old in self.hosts.items():
            self._save(name, Host(old.generation, old.sequence, True, old.placements,
                                  old.reported_until), now)

    def freeze(self, reader_scope, now):
        if reader_scope != self.scope:
            raise PermissionError("reader outside partition")
        if now < self.clock:
            raise ValueError("snapshot predates latest report")
        return Inventory(self.scope, self.revision, now, tuple(sorted(self.hosts.items())))
