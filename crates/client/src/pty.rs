//! Shared Linux PTY descriptor validation and conservative display filter.
use anyhow::{bail, ensure, Result};
use std::{
    fs::File,
    io::IsTerminal,
    os::{
        fd::{AsRawFd, FromRawFd},
        unix::{fs::MetadataExt, net::UnixStream},
    },
};
// Keep state across reads so partial control strings cannot leak into a prompt.
pub enum Filter {
    Text,
    Escape,
    Csi,
    String,
    End,
}
impl Filter {
    pub fn accept(&mut self, byte: u8) -> bool {
        use Filter::*;
        *self = match (&*self, byte) {
            (Text, 8 | 9 | 10 | 13 | 32..=126) => return true,
            (Text, 27) => Escape,
            (Escape, b'[') => Csi,
            (Escape, b']' | b'P' | b'_' | b'^') => String,
            (Csi, 0x20..=0x3f) => Csi,
            (String | End, 7) | (End, b'\\') => Text,
            (String | End, 27) => End,
            (String | End, _) => String,
            _ => Text,
        };
        false
    }
}
pub fn receive(peer: UnixStream) -> Result<File> {
    let mut tag = [0u8; 32];
    let mut iov = libc::iovec {
        iov_base: tag.as_mut_ptr().cast(),
        iov_len: tag.len(),
    };
    let mut control = [0usize; 8];
    // The control buffer is word-aligned. Check level, type and exact length
    // before reading a single owned fd delivered by the kernel.
    unsafe {
        let mut msg: libc::msghdr = std::mem::zeroed();
        msg.msg_iov = &mut iov;
        msg.msg_iovlen = 1;
        msg.msg_control = control.as_mut_ptr().cast();
        msg.msg_controllen = std::mem::size_of_val(&control);
        let n = libc::recvmsg(peer.as_raw_fd(), &mut msg, libc::MSG_CMSG_CLOEXEC);
        let h = libc::CMSG_FIRSTHDR(&msg);
        ensure!(
            n == 9
                && &tag[..9] == b"/dev/ptmx"
                && msg.msg_flags & libc::MSG_CTRUNC == 0
                && !h.is_null(),
            "missing PTY"
        );
        ensure!(
            (*h).cmsg_level == libc::SOL_SOCKET
                && (*h).cmsg_type == libc::SCM_RIGHTS
                && (*h).cmsg_len == libc::CMSG_LEN(4) as usize
                && libc::CMSG_NXTHDR(&msg, h).is_null()
        );
        let fd = *libc::CMSG_DATA(h).cast::<i32>();
        let file = File::from_raw_fd(fd);
        if !file.is_terminal() || file.metadata()?.rdev() != libc::makedev(5, 2) {
            bail!("invalid PTY");
        }
        ensure!(libc::fcntl(fd, libc::F_SETFL, libc::O_NONBLOCK) == 0);
        Ok(file)
    }
}
#[cfg(test)]
mod tests {
    #[test]
    fn filter_controls() {
        let mut filter = super::Filter::Text;
        let safe: Vec<_> = b"\x1b]52;data\x07\x9b\x1b[Jone\r\n"
            .iter()
            .copied()
            .filter(|b| filter.accept(*b))
            .collect();
        assert_eq!(safe, b"one\r\n");
    }
}
