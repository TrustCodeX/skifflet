"""Host-side model generator and guest-side network checks for ADR 0056."""

import http.client
import json
import socket
import sys
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))
import policy

GATEWAY = "fixture/inventory@sha256:94ba0cceb98831df60be193ab43a286d9bea978537f5cdee969a198e2659a53a"


def service(role, networks, site, depends=None, ports=()):
    result = f"""  {role}:
    image: "{GATEWAY}"
    pull_policy: never
    read_only: true
    command: ["{role}"]
    environment: {{SITE_NAME: "{site}"}}
    healthcheck:
      test: ["CMD", "/skifflet-init", "probe-http", "8080"]
      interval: 2s
      timeout: 1s
      retries: 3
    networks: {networks}
"""
    if depends:
        result += f"    depends_on:\n      {depends}: {{condition: service_healthy}}\n"
    if ports:
        result += (
            "    ports: " + json.dumps([f"127.0.0.1:{x}:8080" for x in ports]) + "\n"
        )
    return result


def site_model(name, first):
    return (
        f"name: {name}\nservices:\n"
        + service("db", "{back: {aliases: [store]}}", name)
        + service("api", "{back: {}, front: {aliases: [backend]}}", name, "db")
        + service(
            "proxy", "{front: {aliases: [edge]}}", name, "api", (first, first + 1)
        )
        + "networks:\n  back: {internal: true}\n  front: {internal: true}\n"
    )


def generate():
    assert Path("refs").read_text().splitlines()[1] == GATEWAY
    config = json.load(sys.stdin)
    config["projects"] = {}
    for name, first in [("blue", 18080), ("red", 18082)]:
        file = name + ".yaml"
        Path(file).write_text(site_model(name, first))
        config["projects"][policy.revision(policy.model(file))] = {
            "users": {"api": 65528, "db": 65528, "proxy": 65528}
        }
    print(json.dumps(config, indent=2))


def expect(port, site):
    client = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        client.request("GET", "/")
        reply = client.getresponse()
        assert reply.status == 200 and reply.read() == f"edge/api/{site}".encode()
    finally:
        client.close()


def test():
    import parallel_projects as p

    with socket.socket() as occupied:
        occupied.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        occupied.bind(("127.0.0.1", 18081))
        occupied.listen()
        p.change("blue", "up", "collide", "conflict")
        with socket.socket() as first:
            first.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            first.bind(("127.0.0.1", 18080))
        assert occupied.getsockname()[1] == 18081 and not p.rows("blue")
    print("Second port conflict unwound the first reservation.")
    for name, port in [("blue", 18080), ("red", 18082)]:
        p.change(name, "up", "start")
        p.g.until(lambda name=name: p.rows(name)["proxy"]["health"] == "healthy")
        observed = p.rows(name)
        assert observed["db"]["address"] == "10.42.0.2"
        assert {
            b["segment"] for b in observed["api"]["bindings"] if b["kind"] == "internal"
        } == {0, 1}
        bindings = observed["proxy"]["bindings"]
        assert {b["port"] for b in bindings if b["kind"] == "loopback"} == {
            port,
            port + 1,
        }
        assert not any(b["kind"] == "loopback" for b in observed["db"]["bindings"])
        expect(port, name)
        expect(port + 1, name)
    print("Six services reached their own backends through the same aliases.")

    def owners(name):
        return {b["id"] for row in p.rows(name).values() for b in row["bindings"]}

    blue, red = owners("blue"), owners("red")
    assert len(blue) == len(red) == 6 and blue.isdisjoint(red)
    old = p.change("blue", "down", "remove")
    expect(18082, "red")
    p.change("blue", "up", "again")
    assert p.change("blue", "down", "remove") == old
    p.g.until(lambda: p.rows("blue")["proxy"]["health"] == "healthy")
    expect(18080, "blue")
    expect(18083, "red")
    assert owners("red") == red and owners("blue").isdisjoint(blue | red)
    print("Recreation and stale withdrawal preserved both projects.")


if __name__ == "__main__":
    if sys.argv[1:] == ["generate"]:
        generate()
    else:
        import parallel_projects

        parallel_projects.run(test, ["blue", "red"])
