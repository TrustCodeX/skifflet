"""Synthetic owner, host, network and client inputs. No traffic is generated."""
from dataclasses import replace

from impact import Dependency, Interface, Observation, Operation, Route, Snapshot
from reports import Collector, Endpoint, Identity, Instance, Report

SCOPE = ("example.test", "sandbox", "shop")
HOSTS = dict(A="checkout", B="payments", C="payments", D="checkout",
             E="checkout", K="cache", S="store")
NOW = 100
CASES = ("baseline", "second-drain", "fresh-e", "denied-e", "unready", "lost-b", "lost-both",
         "expired-host", "expired-path", "gateway", "opaque", "duplicate", "gap", "resync",
         "replacement", "reverified", "missing-map", "cycle", "trace-loss", "incomplete",
         "disconnected", "reconnected", "cache-drain")


def instance(host, suffix="1"):
    service = HOSTS[host]
    key = Identity(host, service, f"{service}-{host}-{suffix}", f"run-{host}-{suffix}")
    names = {"payments": ("charge", "health"), "checkout": ("submit",),
             "cache": ("session",), "store": ("buy",)}[service]
    endpoints = tuple(Endpoint(name, "redis" if service == "cache" else "https",
                               "shop", f"{host.lower()}{n}.example.test", f"{host}-{name}-{n}-{suffix}")
                      for name in names for n in range(2 if (host, name) == ("C", "charge") else 1))
    return Instance(key, "v1", endpoints, frozenset(names) if service != "cache" else frozenset())


def send(collector, host, tick, sequence, kind, *rows, remove=None, generation=1):
    return collector.apply((SCOPE, host), Report(SCOPE, host, generation, sequence, kind, rows, remove), tick)


def hosts(case, collector_type=Collector):
    rows = {host: instance(host) for host in HOSTS}
    if case == "cache-drain":
        rows["K"] = replace(rows["K"], ready=frozenset(["session"]))
    if case == "unready":
        for host in ("B", "C"):
            rows[host] = replace(rows[host], ready=frozenset(["health"]))
    if case == "second-drain":
        rows["B"] = replace(rows["B"], draining=True)
    old = {"expired-host": "C", "duplicate": "C", "lost-b": "B", "lost-both": "BC"}.get(case, "")
    collector = collector_type(SCOPE, rows)
    for host in sorted(rows, key=lambda h: h not in old):
        send(collector, host, 60 if host in old else 90, 1, "snapshot", rows[host])
    if case == "duplicate":
        send(collector, "C", 99, 1, "snapshot", rows["C"])
    if case in ("disconnected", "reconnected"):
        collector.disconnect(97)
        if case == "reconnected":
            for host, row in rows.items():
                send(collector, host, 99, 2, "snapshot", row)
    if case in ("gap", "resync"):
        send(collector, "C", 98, 3, "upsert", rows["C"])
        if case == "resync":
            send(collector, "C", 99, 4, "snapshot", rows["C"])
    if case in ("replacement", "reverified"):
        rows["C"] = instance("C", "2")
        send(collector, "C", 98, 2, "snapshot", rows["C"])
        send(collector, "C", 99, 3, "remove", remove=instance("C").key)
    return collector.freeze(SCOPE, NOW), rows


def declarations(case):
    charge = Dependency("payments", "charge", True, "reject_payment")
    session = Dependency("cache", "session", False, "bypass_cache")
    submit = Dependency("checkout", "submit", True, "reject_order")
    upstream = Dependency("store", "buy", True, "stop")
    checkout = (charge, session) + ((upstream,) if case == "cycle" else ())
    operations = (Operation("checkout", "v1", "place_order", checkout),
                  Operation("checkout", "v1", "browse", ()),
                  Operation("store", "v1", "buy", (submit,)))
    interfaces = (Interface("payments", "v1", "charge", "https", None),
                  Interface("payments", "v1", "health", "https", None),
                  Interface("cache", "v1", "session", "redis", None),
                  Interface("store", "v1", "buy", "https", "buy"))
    if case != "missing-map":
        interfaces += (Interface("checkout", "v1", "submit", "https", "place_order"),)
    return operations, interfaces


def scenario(case="baseline", collector_type=Collector):
    if case not in CASES:
        raise ValueError("unknown scenario")
    inventory, rows = hosts(case, collector_type)
    operations, interfaces = declarations(case)
    routes, evidence = [], []

    def connect(caller, dest, *, endpoint=0, at=97, deny=False, via=(), opaque=False):
        target, origin = rows[dest], rows[caller].key
        address = target.endpoints[endpoint]
        if opaque:
            address = replace(address, binding="opaque-1", address="proxy.example.test")
        route = Route(SCOPE, origin, target.key.service, None if opaque else target.key,
                      address, "shop", f"dns-{caller}", "policy-1",
                      f"role-{caller}", via)
        routes.append(route)
        if deny:
            evidence.append(Observation(route, "policy", at, "authorization", "denied"))
        else:
            evidence.append(Observation(route, "client", at, "application", "success"))

    for caller in "ADE":
        via = ("B",) if case == "gateway" and caller == "A" else ()
        connect(caller, "B", via=via)
        expired = (caller == "E" and case not in ("fresh-e", "denied-e")
                   or caller == "A" and case == "expired-path")
        denied = caller == "D" or (caller == "E" and case == "denied-e")
        connect(caller, "C", at=70 if expired else 97, deny=denied, via=via)
        if caller == "A":
            connect(caller, "C", endpoint=1, at=70 if expired else 97, via=via)
        if case == "cycle":
            connect(caller, "S")
        if case == "cache-drain":
            connect(caller, "K")
        connect("S", caller, deny=caller == "E")

    if case in ("replacement", "reverified"):
        # Old calls survive as history, never as proof about the new binding.
        original = instance("C")
        for n, event in enumerate(tuple(evidence)):
            if event.route.provider == "payments" and event.route.target.host == "C":
                old = next(e for e in original.endpoints if e.address == event.route.endpoint.address)
                evidence[n] = replace(event, route=replace(event.route, target=original.key, endpoint=old))
        if case == "reverified":
            new = next(r for r in routes if r.caller.host == "A" and r.target == rows["C"].key)
            evidence.append(Observation(new, "authorized-check", 99, "application", "success"))
    if case == "opaque":
        connect("D", "C", via=("proxy",), opaque=True)
    # A trace is only a candidate for review. It cannot add a dependency.
    risk = Endpoint("review", "https", "shop", "risk.example.test", "risk-1")
    extra = Route(SCOPE, rows["A"].key, "risk-api", None, risk, "shop", "dns-A", "policy-1", "role-A")
    evidence.append(Observation(extra, "client", 96, "application", "success"))
    gaps = {(rows["D"].key, "payments", "charge")} if case == "incomplete" else set()
    return Snapshot(inventory, operations, interfaces, tuple(routes), tuple(evidence), frozenset(gaps),
                    trace_coverage=case != "trace-loss")
