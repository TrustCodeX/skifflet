"""Fixed Linux namespace setup and privilege-separated DNS/HTTP relay."""

import ctypes
import json
import os
import resource
import select
import signal
import socket
import subprocess
import sys
import time

BRIDGE = "10.42.0.1"
WEB = "10.42.0.2"
CLIENT = "10.42.0.3"
ROLES = {
    WEB: "web",
    CLIENT: "client",
    **{f"10.42.0.{n}": f"peer{n}" for n in range(4, 8)},
}
LOCAL = ("127.0.0.1", 18080)
REQUEST = b"GET / HTTP/1.0\r\nHost: web\r\n\r\n"
NS = os.CLONE_NEWNET


def ip(*args):
    subprocess.run(
        ["/usr/bin/ip", *args],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        check=True,
        timeout=0.5,
    )


def netfd(pid):
    return os.open(f"/proc/{pid}/ns/net", os.O_RDONLY)


def attach(target, bridge, role):
    # Only the helper and a validated, pinned OCI network namespace are
    # involved. No link is ever created in the guest's initial namespace.
    ip("link", "add", role, "type", "veth", "peer", "name", "eth0")
    try:
        configure(target, bridge, role)
    except Exception:
        # This invocation created the pair. Never remove a pre-existing link.
        os.setns(bridge, NS)
        ip("link", "del", role)
        raise


def configure(target, bridge, role):
    ip("link", "set", role, "master", "br0", "up")
    ip("link", "set", "eth0", "netns", f"/proc/{os.getpid()}/fd/{target}")
    os.setns(target, NS)
    address = next(ip for ip, name in ROLES.items() if name == role)
    # A replacement can reuse an address while the bridge and peer
    # still have reachable ARP entries for its predecessor.
    mac = f"02:00:0a:2a:00:{int(address.split('.')[-1]):02x}"
    ip("link", "set", "eth0", "address", mac)
    ip("addr", "add", address + "/24", "dev", "eth0")
    ip("link", "set", "eth0", "up")
    ip("link", "set", "lo", "up")
    isolated({"lo", "eth0"})
    os.setns(bridge, NS)


def isolated(links):
    if {name for _, name in socket.if_nameindex()} != links:
        raise RuntimeError("unexpected network interface")
    for family in ("-4", "-6"):
        if subprocess.check_output(
            ["/usr/bin/ip", family, "route", "show", "default"],
            stdin=subprocess.DEVNULL,
            timeout=0.3,
        ):
            raise RuntimeError("unexpected default route")


def dns(sock, role):
    data, peer = sock.recvfrom(512)
    if (
        peer[0] != CLIENT
        or len(data) < 17
        or data[2:12] != bytes.fromhex("01000001000000000000")
    ):
        return
    question = data[12:]
    if (
        not 1 <= question[0] <= 63
        or len(question) != question[0] + 6
        or question[-5:] != b"\0\0\1\0\1"
    ):
        return
    label = {"redis": b"\5redis", "counter-db": b"\2db"}.get(role, b"\3web")
    found = question == label + b"\0\0\1\0\1"
    header = bytes.fromhex("85000001000100000000" if found else "85030001000000000000")
    record = (
        bytes.fromhex("c00c00010001000000000004") + socket.inet_aton(WEB)
        if found
        else b""
    )
    sock.sendto(data[:2] + header + question + record, peer)


def relay(listener, role):
    conn, peer = listener.accept()
    with conn:
        if peer[0] != LOCAL[0]:
            return
        # A bounded one-request HTTP relay, never a destination chosen by the caller.
        end = time.monotonic() + 0.55
        request = b""
        while b"\r\n\r\n" not in request and len(request) < 1024:
            remaining = end - time.monotonic()
            if remaining <= 0:
                return
            conn.settimeout(remaining)
            chunk = conn.recv(1024 - len(request))
            if not chunk:
                return
            request += chunk
        if not request.endswith(b"\r\n\r\n"):
            return
        line = request.split(b"\r\n", 1)[0]
        if line in (b"GET / HTTP/1.0", b"GET / HTTP/1.1"):
            message = REQUEST
        elif role == "counter-web" and line in (
            b"POST /increment HTTP/1.0",
            b"POST /increment HTTP/1.1",
        ):
            message = b"POST /increment HTTP/1.0\r\nHost: web\r\n\r\n"
        else:
            return
        with socket.create_connection(
            (CLIENT if role in ("nginx", "counter-web") else WEB, 8080), timeout=0.2
        ) as upstream:
            upstream.sendall(message)
            data = b""
            while len(data) < 512:
                remaining = end - time.monotonic()
                if remaining <= 0:
                    return
                upstream.settimeout(remaining)
                chunk = upstream.recv(512 - len(data))
                if not chunk:
                    conn.settimeout(0.1)
                    conn.sendall(data)
                    return
                data += chunk


def drop_privileges():
    resource.setrlimit(resource.RLIMIT_NOFILE, (32, 32))
    os.setgroups([])
    os.setgid(65530)
    os.setuid(65530)
    if ctypes.CDLL(None).prctl(38, 1, 0, 0, 0) != 0:
        raise RuntimeError("no_new_privs")
    signal.alarm(0)


def serve(parent, workload, role, inode):
    publish = role in ("published", "counter-web", "nginx")
    udp = None
    if role not in ("counter-web", "nginx"):
        udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        udp.bind((BRIDGE, 53))
        udp.setblocking(False)
    listener = socket.socket(fileno=0) if publish else None
    if listener:
        if listener.getsockname() != LOCAL or not listener.getsockopt(
            socket.SOL_SOCKET, socket.SO_ACCEPTCONN
        ):
            raise RuntimeError("invalid reservation")
        listener.setblocking(False)
    drop_privileges()
    sockets = [parent, workload]
    if udp:
        sockets.append(udp)
    if listener:
        sockets.append(listener)
    print(inode, flush=True)
    while True:
        ready = select.select(sockets, [], [])[0]
        if parent in ready or workload in ready:
            return
        try:
            if udp in ready:
                dns(udp, role)
            if listener in ready:
                relay(listener, role)
        except OSError:
            continue


def pinned(invocation, pid, start):
    workload = os.pidfd_open(int(pid))
    target = netfd(pid)
    with open(f"/proc/{pid}/stat", encoding="ascii") as f:
        if f.read().rsplit(")", 1)[1].split()[19] != start:
            raise RuntimeError("stale pid")
    with open(f"/proc/{pid}/cgroup", encoding="ascii") as f:
        if (
            f.read().strip()
            != f"0::/skifflet.slice/skifflet-{invocation}.service/workload"
        ):
            raise RuntimeError("unexpected workload")
    host = os.stat("/proc/self/ns/net").st_ino
    if os.fstat(target).st_ino == host or os.getppid() == 1:
        raise RuntimeError("invalid namespace or parent")
    return workload, target, host


def main():
    signal.alarm(2)
    role, invocation, pid, start, owner, expected = sys.argv[1:]
    parent = os.pidfd_open(os.getppid())
    workload, target, host = pinned(invocation, pid, start)
    if role in ("client", "counter-web", "nginx"):
        bridge = netfd(owner)
        if os.fstat(bridge).st_ino != int(expected) or int(expected) == host:
            raise RuntimeError("bridge identity mismatch")
        os.setns(bridge, NS)
        attach(target, bridge, "client")
        if role in ("counter-web", "nginx"):
            os.close(target)
            os.close(bridge)
            serve(parent, workload, role, int(expected))
        return
    if role not in ("web", "published", "counter-db", "redis"):
        raise RuntimeError("invalid role")
    os.unshare(NS)
    bridge = netfd("self")
    inode = os.fstat(bridge).st_ino
    if inode == host:
        raise RuntimeError("bridge isolation")
    ip("link", "add", "br0", "type", "bridge", "forward_delay", "0")
    ip("link", "set", "br0", "address", "02:00:0a:2a:00:01")
    ip("addr", "add", BRIDGE + "/24", "dev", "br0")
    ip("link", "set", "br0", "up")
    attach(target, bridge, "web")
    isolated({"lo", "br0", "web"})
    os.close(target)
    os.close(bridge)
    serve(parent, workload, role, inode)


# The private application network has a single resolver and independent
# endpoint lifetimes. Only the controller has the write end of the control pipe.
def answer(packet, source, records):
    if source not in records.values() or not 17 <= len(packet) <= 512:
        return None
    if packet[2:12] != bytes.fromhex("01000001000000000000"):
        return None
    q = packet[12:]
    if not 1 <= q[0] <= 63 or len(q) != q[0] + 6 or q[-5] or q[-2:] != b"\0\1":
        return None
    address = records.get(q[1:-5].lower())
    result = b""
    if address and q[-4:-2] == b"\0\1":
        result = bytes.fromhex("c00c00010001000000000004") + socket.inet_aton(address)
    # Authoritative, zero TTL. A known label without an AAAA record is NODATA.
    flags = b"\x85\x00" if address else b"\x85\x03"
    return (
        packet[:2] + flags + b"\0\1\0" + bytes([bool(result)]) + bytes(4) + q + result
    )


def private_forwarding_off(inode, links):
    # A standard build still refuses inherited forwarding without trying a write.
    if os.environ.get("SKIFFLET_PILOT_NETNS") != "1":
        return no_forwarding()

    # Verify identity and topology before accessing the namespace-local setting.
    current = os.stat("/proc/self/ns/net").st_ino
    parent = os.getppid()
    if (
        current != inode
        or parent <= 1
        or current == os.stat("/proc/1/ns/net").st_ino
        or current == os.stat(f"/proc/{parent}/ns/net").st_ino
    ):
        raise RuntimeError("not an isolated pilot network")
    isolated(links)
    setting = "/proc/sys/net/ipv4/ip_forward"
    with open(setting, encoding="ascii") as status:
        forwarding = status.read().strip()
    if forwarding == "1":
        with open(setting, "w", encoding="ascii") as status:
            status.write("0\n")
    no_forwarding()


def no_forwarding():
    with open("/proc/sys/net/ipv4/ip_forward", encoding="ascii") as status:
        if status.read().strip() != "0":
            raise RuntimeError("forwarding enabled")


def join_segments(target, bridge, slot, networks):
    expected = {"lo"}
    for key in networks:
        if key not in ("0", "1") or not 2 <= slot <= 7:
            raise RuntimeError("invalid attachment")
        peer, nic = f"p{key}s{slot}", f"eth{key}"
        ip("link", "add", peer, "type", "veth", "peer", "name", nic)
        try:
            ip("link", "set", peer, "master", f"br{key}", "up")
            ip("link", "set", nic, "netns", f"/proc/{os.getpid()}/fd/{target}")
            os.setns(target, NS)
            private_forwarding_off(os.fstat(target).st_ino, expected | {nic})
            ip("link", "set", nic, "address", f"02:00:0a:2a:0{key}:0{slot}")
            ip("addr", "add", f"10.42.{key}.{slot}/24", "dev", nic)
            ip("link", "set", nic, "up")
            ip("link", "set", "lo", "up")
            expected.add(nic)
            isolated(expected)
            os.setns(bridge, NS)
        except Exception:
            os.setns(bridge, NS)
            ip("link", "del", peer)
            raise


def visible(source, members, pending):
    visible_names = {}
    for client, (segments, _) in members.items():
        if source not in {f"10.42.{n}.{client}" for n in segments}:
            continue
        for slot, (nets, _) in members.items():
            if slot in pending and client != slot:
                continue
            for key in sorted(segments.keys() & nets.keys()):
                for label in nets[key]:
                    visible_names.setdefault(
                        label.encode("ascii"), f"10.42.{key}.{slot}"
                    )
        break
    return visible_names


def resolver(parent):
    os.unshare(NS)
    inode = os.stat("/proc/self/ns/net").st_ino
    private_forwarding_off(inode, {"lo"})
    sockets = []
    for key in ("0", "1"):
        bridge, gateway = f"br{key}", f"10.42.{key}.1"
        ip("link", "add", bridge, "type", "bridge", "forward_delay", "0")
        ip("link", "set", bridge, "address", f"02:00:0a:2a:0{key}:01")
        ip("addr", "add", gateway + "/24", "dev", bridge)
        ip("link", "set", bridge, "up")
        udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        udp.bind((gateway, 53))
        udp.setblocking(False)
        sockets.append(udp)
    isolated({"lo", "br0", "br1"})
    drop_privileges()
    print(inode, flush=True)
    members = {}
    pending = {}
    while True:
        watches = [fd for _, fds in members.values() for fd in fds]
        ready = select.select([parent, 0, *sockets, *watches], [], [])[0]
        if parent in ready:
            return
        for slot, (_, fds) in list(members.items()):
            if select.select(fds, [], [], 0)[0]:
                for fd in fds:
                    os.close(fd)
                del members[slot]
                pending.pop(slot, None)
        if 0 in ready:
            line = sys.stdin.buffer.readline(1024)
            if not line:
                return
            if line.startswith(b"activate "):
                _, slot, owner = line.split()
                if pending.get(int(slot)) != owner:
                    raise RuntimeError("stale endpoint activation")
                del pending[int(slot)]
                print(inode, flush=True)
                continue
            hold, slot, helper, main_pid, data = line.split()
            if hold == b"1":
                pending[int(slot)] = helper
            slot = int(slot)
            if slot in members or not 2 <= slot <= 7:
                raise RuntimeError("duplicate endpoint")
            fds = [os.pidfd_open(int(pid)) for pid in (helper, main_pid)]
            members[slot] = (json.loads(data), fds)
            print(inode, flush=True)
        for udp in sockets:
            if udp in ready:
                try:
                    packet, peer = udp.recvfrom(513)
                    response = answer(
                        packet, peer[0], visible(peer[0], members, pending)
                    )
                    if response:
                        udp.sendto(response, peer)
                except OSError:
                    continue


def forward(listener, destination, watches):
    conn, peer = listener.accept()
    with conn:
        if peer[0] != LOCAL[0]:
            return
        with socket.create_connection(destination, timeout=0.3) as upstream:
            deadline = time.monotonic() + 3
            remaining = 65536
            streams = {conn: upstream, upstream: conn}
            while streams and remaining:
                timeout = deadline - time.monotonic()
                if timeout <= 0:
                    return
                ready = select.select([*streams, *watches], [], [], timeout)[0]
                if not ready or any(fd in ready for fd in watches):
                    return
                for src in ready:
                    data = src.recv(min(remaining, 8192))
                    if not data:
                        streams.pop(src).shutdown(socket.SHUT_WR)
                        continue
                    remaining -= len(data)
                    streams[src].settimeout(0.2)
                    streams[src].sendall(data)
                    if not remaining:
                        return


def application():
    signal.alarm(2)
    parent = os.pidfd_open(os.getppid())
    if os.getppid() == 1:
        raise RuntimeError("controller gone")
    if sys.argv[2:] == ["resolver"]:
        return resolver(parent)
    invocation, pid, start, owner, inode, address, port, published, registration = (
        sys.argv[2:]
    )
    workload, target, host = pinned(invocation, pid, start)
    bridge = netfd(owner)
    if os.fstat(bridge).st_ino != int(inode) or int(inode) == host:
        raise RuntimeError("stale bridge")
    watches = [parent, workload, os.pidfd_open(int(owner))]
    os.setns(bridge, NS)
    if registration:
        join_segments(
            target, bridge, int(address.split(".")[-1]), json.loads(registration)
        )
    os.close(target)
    os.close(bridge)
    listener = None
    if port != "0":
        listener = socket.socket(fileno=0)
        if (
            listener.getsockname() != ("127.0.0.1", int(published))
            or not 1024 <= int(published) <= 65535
            or not listener.getsockopt(socket.SOL_SOCKET, socket.SO_ACCEPTCONN)
            or not 1024 <= int(port) <= 65535
        ):
            raise RuntimeError("unexpected publication")
        listener.setblocking(False)
    drop_privileges()
    print(inode, flush=True)
    while True:
        ready = select.select([*watches, *([listener] if listener else [])], [], [])[0]
        if any(fd in ready for fd in watches):
            return
        try:
            forward(listener, (address, int(port)), watches)
        except OSError:
            continue


if __name__ == "__main__":
    if sys.argv[1:2] == ["application"]:
        application()
    else:
        main()
