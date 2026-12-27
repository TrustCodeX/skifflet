use crate::fixture;
use libc::*;
use std::fs::{self, File};
use std::io::{self, Read};
use std::mem::{size_of, zeroed};
use std::os::fd::{AsRawFd, FromRawFd, OwnedFd};
use std::os::unix::net::{UnixDatagram, UnixStream};
use std::path::Path;

pub struct Child {
    pub pid: i32,
    pidfd: OwnedFd,
    pub gate: UnixStream,
}

impl Child {
    pub fn create(leaf: &Path, case: &str) -> io::Result<Self> {
        let last_cap = fs::read_to_string("/proc/sys/kernel/cap_last_cap")?
            .trim()
            .parse()
            .unwrap();
        let (mut gate, peer) = UnixStream::pair()?;
        let dir = File::open(leaf)?;
        let mut fd: i32 = -1;
        // linux/sched.h clone_args v2. No shared VM or thread, no exit_signal for CLONE_PARENT.
        let mut args = [0u64; 11];
        const INTO_CGROUP: u64 = 1 << 33;
        args[0] = INTO_CGROUP
            | (CLONE_PARENT
                | CLONE_PIDFD
                | CLONE_NEWPID
                | CLONE_NEWIPC
                | CLONE_NEWNET
                | CLONE_NEWNS
                | CLONE_NEWUTS) as u64;
        args[1] = std::ptr::addr_of_mut!(fd) as u64;
        args[10] = dir.as_raw_fd() as u64;
        // Single-threaded launcher. The child has a private address space and never unwinds.
        let pid = unsafe { syscall(SYS_clone3, args.as_ptr(), size_of::<[u64; 11]>()) };
        if pid < 0 {
            return Err(io::Error::last_os_error());
        }
        if pid == 0 {
            unsafe { fixture::wait_and_run(peer.as_raw_fd(), case, last_cap) }
        }
        drop(peer);
        // CLONE_PIDFD returns a new fd owned by the parent side on success.
        let pidfd = unsafe { OwnedFd::from_raw_fd(fd) };
        let mut ready = [0];
        gate.read_exact(&mut ready)?;
        assert_eq!(&ready, b"R");
        Ok(Self {
            pid: pid as i32,
            pidfd,
            gate,
        })
    }

    pub fn exited(&self, timeout_ms: i32) -> io::Result<bool> {
        let mut p = pollfd {
            fd: self.pidfd.as_raw_fd(),
            events: POLLIN,
            revents: 0,
        };
        if unsafe { poll(&mut p, 1, timeout_ms) } < 0 {
            return Err(io::Error::last_os_error());
        }
        Ok(p.revents != 0)
    }

    pub fn notify(&self) -> io::Result<()> {
        let sock = UnixDatagram::unbound()?;
        sock.connect(std::env::var_os("NOTIFY_SOCKET").expect("missing notify socket"))?;
        let data = b"MAINPIDFD=1\nREADY=1\nNOTIFYACCESS=none";
        let mut iov = iovec {
            iov_base: data.as_ptr().cast_mut().cast(),
            iov_len: data.len(),
        };
        // A word-aligned ancillary buffer holds one SCM_RIGHTS record and one pidfd.
        let mut control = [0usize; 4];
        unsafe {
            let mut msg: msghdr = zeroed();
            msg.msg_iov = &mut iov;
            msg.msg_iovlen = 1;
            msg.msg_control = control.as_mut_ptr().cast();
            msg.msg_controllen = CMSG_SPACE(size_of::<i32>() as u32) as _;
            assert!((msg.msg_controllen as usize) <= size_of::<[usize; 4]>());
            let c = CMSG_FIRSTHDR(&msg);
            (*c).cmsg_level = SOL_SOCKET;
            (*c).cmsg_type = SCM_RIGHTS;
            (*c).cmsg_len = CMSG_LEN(size_of::<i32>() as u32) as _;
            CMSG_DATA(c).cast::<i32>().write(self.pidfd.as_raw_fd());
            if sendmsg(sock.as_raw_fd(), &msg, 0) != data.len() as isize {
                return Err(io::Error::last_os_error());
            }
        }
        Ok(())
    }
}
