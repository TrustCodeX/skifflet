"""A bounded single-scope collector. Clock units are fixed by each offline stream."""

from dataclasses import dataclass, replace

from reports import Collector, Host, Identity, Instance, Placement

SCHEMA = "skifflet.catalog.host/v1"


@dataclass(frozen=True)
class Reading:
    interface: str
    ready: bool | None
    source: str
    observed: int
    expires: int


@dataclass(frozen=True)
class Replica(Instance):
    workload: str = ""
    readings: tuple[Reading, ...] = ()
    # Endpoints are paired by binding ID with a separate validity interval.
    intervals: tuple[tuple[str, int, int], ...] = ()

    @property
    def binding(self):
        return self.key, self.workload, self.revision

    def readiness(self, name, now):
        return next(
            (
                r.ready
                for r in self.readings
                if r.interface == name and r.observed <= now < r.expires
            ),
            None,
        )

    def addresses(self, now):
        valid = {b for b, start, end in self.intervals if start <= now < end}
        return tuple(e for e in self.endpoints if e.binding in valid)


@dataclass(frozen=True)
class Frame:
    scope: tuple
    host: str
    generation: int
    sequence: int
    kind: str
    rows: tuple[Replica, ...] = ()
    remove: tuple[Identity, str, str] | None = None
    complete: bool = True
    schema: str = SCHEMA
    # Include attempt history in duplicate comparisons for local exports.
    history: tuple = ()


class Receiver(Collector):
    """Reuse the immutable inventory and receiver-clock leases from stage 7."""

    def __init__(self, scope, hosts, ttl=30):
        super().__init__(scope, hosts, ttl)
        self.cursor_data = {}
        self.by_instance = {}
        self.by_invocation = {}
        self.retired = set()

    def apply(self, principal, report, received):
        h = report.host
        if (
            report.scope != self.scope
            or principal != (self.scope, h)
            or h not in self.hosts
            or any(x.key.host != h for x in report.rows)
            or (report.remove and report.remove[0].host != h)
        ):
            raise PermissionError("publisher scope")
        g, s = report.generation, report.sequence
        if (
            report.schema != SCHEMA
            or received < self.clock
            or any(type(n) is not int or not 0 < n < 2**63 for n in (g, s))
            or len(report.rows) > 32
            or not (
                report.kind == "snapshot"
                and report.remove is None
                or report.kind == "upsert"
                and len(report.rows) == 1
                and report.remove is None
                or report.kind == "remove"
                and not report.rows
                and report.remove is not None
            )
        ):
            raise ValueError("invalid report")
        old = self.hosts[h]
        cursor = (g, s)
        last = (old.generation, old.sequence)
        if cursor < last or (cursor == last and report == self.cursor_data.get(h)):
            return "ignored"

        def reject(reason):
            self.cursor_data[h] = report
            self._save(h, replace(old, generation=g, sequence=s, gap=True), received)
            return reason

        if cursor == last:
            return reject("quarantine")
        if not report.complete or (
            report.kind != "snapshot"
            and (
                old.gap
                or old.generation != g
                or s != old.sequence + 1
                or received >= old.reported_until
            )
        ):
            return reject("gap")
        prior = {p.row.key.instance: p for p in old.placements}
        current = {} if report.kind == "snapshot" else prior.copy()
        until = received + self.ttl
        if report.remove:
            identifier = report.remove[0].instance
            if (
                identifier not in current
                or current[identifier].row.binding != report.remove
            ):
                self.cursor_data[h] = report
                self._save(h, replace(old, sequence=s), received)
                return "ignored"
            del current[identifier]

        by_id = self.by_instance.copy()
        by_run = self.by_invocation.copy()
        seen = set()
        for row in report.rows:
            iid, run = row.key.instance, row.key.invocation
            if (
                not iid
                or not run
                or not row.workload
                or iid in seen
                or iid in self.retired
                or by_id.get(iid, row.binding) != row.binding
                or by_run.get(run, row.binding) != row.binding
                or iid in prior
                and prior[iid].row.live is False
                and row.live is not False
            ):
                return reject("quarantine")
            seen.add(iid)
            by_id[iid] = by_run[run] = row.binding
            current[iid] = Placement(self.scope, row, received, until)
        if len(by_id) > 256 or len(current) > 32:
            return reject("gap")
        # Publish only after all rows pass. Retire omitted IDs without inventing exits.
        self.retired.update(prior.keys() - current.keys())
        self.by_instance, self.by_invocation = by_id, by_run
        self.cursor_data[h] = report
        self._save(h, Host(g, s, False, tuple(current.values()), until), received)
        return "accepted"


class Synthetic(Receiver):
    """Adapt only the stage 7 fixtures, whose ready lists are explicitly exhaustive."""

    def apply(self, principal, report, received):
        rows = []
        for x in report.rows:
            names = sorted({e.interface for e in x.endpoints})
            # Observation time is part of a replayed message, independent of redelivery.
            observed = received
            previous = self.cursor_data.get(report.host)
            if (
                previous
                and (previous.generation, previous.sequence)
                == (report.generation, report.sequence)
                and previous.rows
                and previous.rows[0].readings
            ):
                observed = previous.rows[0].readings[0].observed
            readings = tuple(
                Reading(n, n in x.ready, "synthetic", observed, observed + 30)
                for n in names
            )
            intervals = tuple((e.binding, observed, observed + 30) for e in x.endpoints)
            rows.append(
                Replica(
                    x.key,
                    x.revision,
                    x.endpoints,
                    x.ready,
                    x.live,
                    x.draining,
                    x.key.service + "-" + x.key.host,
                    readings,
                    intervals,
                )
            )
        old = report.remove
        removal = (old, old.service + "-" + old.host, "v1") if old else None
        frame = Frame(
            report.scope,
            report.host,
            report.generation,
            report.sequence,
            report.kind,
            tuple(rows),
            removal,
        )
        return super().apply(principal, frame, received)
