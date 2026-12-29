"""Fixed Linux namespace setup and privilege-separated DNS/HTTP relay."""

import ctypes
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
    address = WEB if role == "web" else CLIENT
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
    resource.setrlimit(resource.RLIMIT_NOFILE, (32, 32))
    os.setgroups([])
    os.setgid(65530)
    os.setuid(65530)
    if ctypes.CDLL(None).prctl(38, 1, 0, 0, 0) != 0:
        raise RuntimeError("no_new_privs")
    signal.alarm(0)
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


def main():
    signal.alarm(2)
    role, invocation, pid, start, owner, expected = sys.argv[1:]
    parent = os.pidfd_open(os.getppid())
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
    ip("addr", "add", BRIDGE + "/24", "dev", "br0")
    ip("link", "set", "br0", "up")
    attach(target, bridge, "web")
    isolated({"lo", "br0", "web"})
    os.close(target)
    os.close(bridge)
    serve(parent, workload, role, inode)


if __name__ == "__main__":
    main()
