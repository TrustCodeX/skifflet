use libc::*;
use std::io;
use std::mem::{size_of, zeroed};
use std::os::fd::{AsRawFd, FromRawFd, OwnedFd};
use std::os::unix::net::UnixDatagram;

pub struct Child {
    pub pid: i32,
    pidfd: OwnedFd,
}

impl Child {
    pub fn open(pid: i32) -> io::Result<Self> {
        // The caller checks the returned handle against the waiting init and its leaf.
        let fd = unsafe { syscall(SYS_pidfd_open, pid, 0) };
        if fd < 0 {
            return Err(io::Error::last_os_error());
        }
        let pidfd = unsafe { OwnedFd::from_raw_fd(fd as i32) };
        Ok(Self { pid, pidfd })
    }

    pub fn cancel_probe(&self) -> io::Result<()> {
        // The preflight never calls start. Limit cancellation to this exact pidfd.
        if unsafe {
            syscall(
                SYS_pidfd_send_signal,
                self.pidfd.as_raw_fd(),
                SIGKILL,
                0usize,
                0,
            )
        } < 0
        {
            return Err(io::Error::last_os_error());
        }
        Ok(())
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
