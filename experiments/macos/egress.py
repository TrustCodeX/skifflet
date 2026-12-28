"""A single-session package mirror. The workload never owns a Virtio socket."""
import fcntl
import os
from pathlib import Path
import re
import socket
import struct
import subprocess
import sys

PORT = 18080
VSOCK_PORT = 19019
REPO = "http://127.0.0.1:18080/v3.25/main"
OBJECT = re.compile(
    rb"/(?:example|v3\.25/main/aarch64/(?:APKINDEX\.tar\.gz|Packages\.adb|"
    rb"(?:curl|libcurl|brotli-libs|libidn2|libunistring|nghttp2-libs|libpsl|zstd-libs|c-ares)"
    rb"-[0-9]+(?:\.[0-9]+){1,4}-r[0-9]+\.apk))"
)


def request(header):
    # Never forward client headers, bodies, absolute URLs or CONNECT.
    lines = header.split(b"\r\n")
    method, path, version = lines[0].split(b" ")
    if (method != b"GET" or version not in (b"HTTP/1.0", b"HTTP/1.1")
            or len(path) > 128 or not OBJECT.fullmatch(path)):
        raise ValueError("unapproved request")
    for line in lines[1:]:
        key, sep, value = line.partition(b":")
        if not sep or key.lower() in (b"content-length", b"transfer-encoding", b"upgrade"):
            raise ValueError("unsupported framing")
    return path


def fetch(path):
    with socket.socket(socket.AF_VSOCK, socket.SOCK_STREAM) as link:
        link.settimeout(22)
        link.connect((socket.VMADDR_CID_HOST, VSOCK_PORT))
        link.sendall(struct.pack("!I", len(path)) + path)
        with link.makefile("rb") as stream:
            size, = struct.unpack("!I", stream.read(4))
            if not 0 < size <= 2 * 1024 * 1024:
                raise OSError("object unavailable")
            body = stream.read(size)
            if len(body) != size:
                raise OSError("incomplete download")
            return body


def serve(client):
    client.settimeout(5)
    header = bytearray()
    while b"\r\n\r\n" not in header:
        chunk = client.recv(2048)
        if not chunk:
            return
        header.extend(chunk)
        if len(header) > 8192:
            return
    try:
        head, extra = bytes(header).split(b"\r\n\r\n", 1)
        if extra:
            raise ValueError("unexpected body")
        path = request(head)
        body = fetch(path)
        status = "200 OK"
    except ValueError:
        body, status = b"Denied by the Alpine network policy.\n", "403 Forbidden"
    except (OSError, struct.error):
        body, status = b"Approved object unavailable.\n", "502 Bad Gateway"
    client.sendall(f"HTTP/1.1 {status}\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode())
    client.sendall(body)


def bind_loopback(pid):
    original = os.open("/proc/self/ns/net", os.O_RDONLY)
    try:
        with open(f"/proc/{pid}/ns/net", "rb") as target:
            os.setns(target.fileno(), os.CLONE_NEWNET)
        if [name for _, name in socket.if_nameindex()] != ["lo"]:
            raise RuntimeError("unexpected network interface")
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        # SIOCSIFFLAGS, IFF_UP. This namespace has no other interface.
        fcntl.ioctl(listener, 0x8914, struct.pack("16sH22x", b"lo", 1))
        listener.bind(("127.0.0.1", PORT))
        listener.listen(4)
        return listener
    finally:
        os.setns(original, os.CLONE_NEWNET)
        os.close(original)


class Mirror:
    @staticmethod
    def prepare(root):
        # Only change reviewed directories in the pinned Alpine layout.
        for name in ("etc", "etc/apk", "lib", "lib/apk", "lib/apk/db", "lib/apk/exec", "usr", "usr/bin",
                     "usr/lib", "usr/share", "var", "var/cache", "var/cache/apk", "var/log"):
            path = root / name
            if path.is_symlink() or not path.is_dir():
                raise ValueError("unexpected package directory")
            path.chmod(0o755)
        repos = root / "etc/apk/repositories"
        if repos.is_symlink() or not repos.is_file():
            raise ValueError("unexpected repositories")
        repos.chmod(0o644)
        repos.write_text(REPO + "\n")

    def start(self, pid):
        with bind_loopback(pid) as listener:
            fd = listener.fileno()
            self.worker = subprocess.Popen(
                [sys.executable, "-I", "-B", str(Path(__file__).resolve()), str(fd)],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, pass_fds=(fd,),
                user=65534, group=65534, extra_groups=[], env={}, cwd="/")

    def stop(self):
        if self.worker.poll() is not None:
            raise RuntimeError("package mirror exited unexpectedly")
        self.worker.terminate()
        self.worker.wait(3)


if __name__ == "__main__":
    with socket.socket(fileno=int(sys.argv[1])) as server:
        while True:
            with server.accept()[0] as client:
                try:
                    serve(client)
                except OSError:
                    pass
