"""In-guest terminal relay for one reviewed Alpine session."""
import array
import base64
import errno
import os
import select
import socket
import stat
import struct
import termios
import time
import tty

from hub import check

OUTPUT_LIMIT = 1024 * 1024
INPUT_LIMIT = 256 * 1024


class Console:
    def __init__(self, emit, mirror=None):
        self.mirror = mirror
        self.emit = emit
        self.port = os.open("/dev/hvc0", os.O_RDWR | os.O_NOCTTY)
        tty.setraw(self.port)
        self.partial = bytearray()
        self.pending = bytearray()
        self.sent = self.received = 0
        self.overflow = False
        self.master = None
        self.size = None

    def listen(self, path):
        self.listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.listener.bind(str(path / "console.sock"))
        self.listener.listen(1)
        self.listener.settimeout(2)
        self.emit("ATTACH alpine")
        deadline = time.monotonic() + 5
        while self.size is None:
            left = deadline - time.monotonic()
            check(left > 0 and select.select([self.port], [], [], left)[0], "missing terminal size")
            self.read_input()

    def read_input(self):
        data = os.read(self.port, 4096)
        check(data, "terminal disconnected")
        self.partial.extend(data)
        while b"\n" in self.partial:
            line, _, self.partial = self.partial.partition(b"\n")
            check(len(line) <= 1400, "oversized terminal frame")
            if line.startswith(b"S "):
                rows, cols = map(int, line[2:].split())
                check(1 <= rows <= 4096 and 1 <= cols <= 4096, "terminal geometry")
                self.size = rows, cols
                if self.master is not None:
                    termios.tcsetwinsize(self.master, self.size)
            else:
                check(line.startswith(b"I ") and self.size is not None, "terminal input")
                payload = base64.b64decode(line[2:], validate=True)
                self.received += len(payload)
                self.pending.extend(payload)
                check(self.received <= INPUT_LIMIT and len(self.pending) <= 16384, "input limit")
        check(len(self.partial) <= 1400, "unterminated frame")

    def receive(self, launcher):
        # The launcher connects before the init process inherits the socket.
        with self.listener, self.listener.accept()[0] as peer:
            peer.settimeout(2)
            pid, uid, _ = struct.unpack("3i", peer.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
            check((pid, uid) == (launcher, 0), "console sender")
            fds = array.array("i")
            tag, ancillary, flags, _ = peer.recvmsg(32, socket.CMSG_SPACE(fds.itemsize), socket.MSG_CMSG_CLOEXEC)
            check(tag == b"/dev/ptmx" and not flags & socket.MSG_CTRUNC, "console transfer")
            (level, kind, data), = ancillary
            check((level, kind) == (socket.SOL_SOCKET, socket.SCM_RIGHTS), "missing master")
            fds.frombytes(data)
            self.master, = fds
        check(os.isatty(self.master) and os.fstat(self.master).st_rdev == os.makedev(5, 2), "invalid master")
        termios.tcsetwinsize(self.master, self.size)
        os.set_blocking(self.master, False)

    def check_devices(self, nodes, mounts, proc):
        pts = nodes.pop("pts")
        slave = nodes.pop("console")
        check(stat.S_ISDIR(pts.st_mode) and stat.S_ISCHR(slave.st_mode)
              and slave.st_rdev == os.makedev(136, 0), "unexpected console")
        check(any(line.split()[4] == "/dev/pts" and " - devpts " in line and
                  {"nosuid", "noexec"} <= set(line.split()[5].split(",")) for line in mounts), "devpts policy")
        check(os.path.samestat(slave, (proc / "root/dev/pts/0").stat()), "wrong PTY mount")
        for fd in "012":
            check(os.path.samestat(slave, (proc / "fd" / fd).stat()), "wrong terminal descriptor")

    def relay(self):
        # The serial supervisor owns the framing. The application has only
        # the slave, so even a literal supervisor record stays terminal data.
        deadline = time.monotonic() + 615
        try:
            while time.monotonic() < deadline:
                reads = [self.master]
                if len(self.pending) < 8192:
                    reads.append(self.port)
                ready, writable, _ = select.select(reads, [self.master] if self.pending else [], [], 1)
                if self.master in ready:
                    try:
                        data = os.read(self.master, 1024)
                    except OSError as error:
                        if error.errno == errno.EIO:
                            return False
                        raise
                    if not data:
                        return False
                    if self.sent + len(data) > OUTPUT_LIMIT:
                        self.overflow = True
                        return True
                    self.emit(f"DATA {self.sent} " + base64.b64encode(data).decode("ascii"))
                    self.sent += len(data)
                if self.port in ready:
                    self.read_input()
                if writable:
                    del self.pending[:os.write(self.master, self.pending)]
            raise TimeoutError("terminal deadline")
        finally:
            os.close(self.master)
