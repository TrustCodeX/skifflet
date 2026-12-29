//! One local foreground owner, one console transfer. Never interpret guest
//! bytes as protocol messages or forward escape sequences to the operator.
use anyhow::{bail, ensure, Result};
use skifflet_client::{authenticate, console_path};
use std::{
    fs::{self, File, OpenOptions},
    io::{self, IsTerminal, Read, Write},
    os::{
        fd::{AsRawFd, FromRawFd},
        unix::{
            fs::{MetadataExt, OpenOptionsExt},
            net::{UnixListener, UnixStream},
        },
    },
    path::PathBuf,
    sync::atomic::{AtomicBool, Ordering},
    time::{Duration, Instant},
};

pub struct Owner {
    path: PathBuf,
    _lease: File,
    listener: UnixListener,
    tty: File,
}
impl Drop for Owner {
    fn drop(&mut self) {
        let _ = fs::remove_file(&self.path);
        let _ = fs::remove_file(self.path.with_extension("owner"));
    }
}
impl Owner {
    pub fn bind(key: &str) -> Result<Self> {
        ensure!(
            io::stdin().is_terminal() && io::stdout().is_terminal(),
            "local terminal required"
        );
        let tty = OpenOptions::new()
            .read(true)
            .write(true)
            .custom_flags(libc::O_NONBLOCK)
            .open("/dev/tty")?;
        // Only the foreground process group may take over this terminal.
        ensure!(
            unsafe { libc::tcgetpgrp(tty.as_raw_fd()) == libc::getpgrp() },
            "not in foreground"
        );
        let path = console_path(key);
        let dir = path.parent().unwrap().symlink_metadata()?;
        ensure!(dir.is_dir() && dir.uid() == 0 && dir.mode() & 0o077 == 0);
        let lease = File::create_new(path.with_extension("owner"))?;
        lease.try_lock()?;
        let listener = UnixListener::bind(&path).inspect_err(|_| {
            let _ = fs::remove_file(path.with_extension("owner"));
        })?;
        Ok(Self {
            path,
            _lease: lease,
            listener,
            tty,
        })
    }
    pub fn attach(&mut self) -> Result<()> {
        ensure!(
            ready(self.listener.as_raw_fd(), libc::POLLIN, 15000)?,
            "console timeout"
        );
        let (peer, _) = self.listener.accept()?;
        authenticate(&peer)?;
        peer.set_read_timeout(Some(Duration::from_secs(12)))?;
        let mut master = receive(peer)?;
        let _restore = Raw::enter(self.tty.as_raw_fd())?;
        let deadline = Instant::now() + Duration::from_secs(600);
        let (mut input, mut output) = (0, 0);
        let (mut pending, mut display) = (Vec::new(), Vec::new());
        let mut buf = [0u8; 4096];
        let mut last = None;
        let mut filter = Filter::Text;
        loop {
            ensure!(
                !QUIT.load(Ordering::Relaxed) && Instant::now() < deadline,
                "terminal closed"
            );
            let mut size = libc::winsize {
                ws_row: 0,
                ws_col: 0,
                ws_xpixel: 0,
                ws_ypixel: 0,
            };
            // Both ioctls operate on a live winsize of the expected length.
            unsafe {
                ensure!(libc::ioctl(self.tty.as_raw_fd(), libc::TIOCGWINSZ, &mut size) == 0);
                if last != Some((size.ws_row, size.ws_col)) {
                    ensure!(libc::ioctl(master.as_raw_fd(), libc::TIOCSWINSZ, &size) == 0);
                    last = Some((size.ws_row, size.ws_col));
                }
            }
            if !pending.is_empty() && ready(master.as_raw_fd(), libc::POLLOUT, 0)? {
                let n = master.write(&pending)?;
                pending.drain(..n);
            }
            if !display.is_empty() && ready(self.tty.as_raw_fd(), libc::POLLOUT, 0)? {
                let n = self.tty.write(&display)?;
                display.drain(..n);
            }
            if pending.is_empty() && ready(self.tty.as_raw_fd(), libc::POLLIN, 0)? {
                let n = self.tty.read(&mut buf)?;
                input += n;
                ensure!(
                    n != 0 && !buf[..n].contains(&0x1d),
                    "input closed or aborted"
                );
                ensure!(input <= 256 * 1024, "terminal input limit");
                pending.extend_from_slice(&buf[..n]);
            }
            if display.is_empty() && ready(master.as_raw_fd(), libc::POLLIN, 20)? {
                match master.read(&mut buf) {
                    Ok(0) => break,
                    Err(e) if e.raw_os_error() == Some(libc::EIO) => break,
                    Err(e) => return Err(e.into()),
                    Ok(n) => {
                        output += n;
                        ensure!(output <= 1024 * 1024, "terminal output limit");
                        display.extend(buf[..n].iter().copied().filter(|b| filter.accept(*b)));
                    }
                }
            } else if !display.is_empty() {
                std::thread::sleep(Duration::from_millis(10));
            }
        }
        Ok(())
    }
}
// Keep state across reads so partial control strings cannot leak into a prompt.
enum Filter {
    Text,
    Escape,
    Csi,
    String,
    End,
}
impl Filter {
    fn accept(&mut self, byte: u8) -> bool {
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
fn ready(fd: i32, events: i16, timeout: i32) -> Result<bool> {
    let mut p = libc::pollfd {
        fd,
        events,
        revents: 0,
    };
    // One initialized pollfd, borrowed until poll returns.
    let n = unsafe { libc::poll(&mut p, 1, timeout) };
    if n < 0 {
        return Err(io::Error::last_os_error().into());
    }
    Ok(n > 0)
}

static QUIT: AtomicBool = AtomicBool::new(false);
extern "C" fn quit(_: i32) {
    QUIT.store(true, Ordering::Relaxed);
}
struct Raw(i32, libc::termios);
impl Raw {
    fn enter(fd: i32) -> Result<Self> {
        // This CLI exits immediately after a session. Handled signals unwind
        // through the guard instead of leaving the operator's tty in raw mode.
        unsafe {
            for sig in [
                libc::SIGHUP,
                libc::SIGTERM,
                libc::SIGINT,
                libc::SIGQUIT,
                libc::SIGTSTP,
            ] {
                ensure!(
                    libc::signal(sig, quit as *const () as libc::sighandler_t) != libc::SIG_ERR
                );
            }
            let mut term = std::mem::zeroed();
            ensure!(libc::tcgetattr(fd, &mut term) == 0);
            let saved = Self(fd, term);
            libc::cfmakeraw(&mut term);
            ensure!(libc::tcsetattr(fd, libc::TCSANOW, &term) == 0);
            Ok(saved)
        }
    }
}
impl Drop for Raw {
    fn drop(&mut self) {
        // The owner keeps fd open throughout the relay.
        unsafe {
            // Drop unread paste data before returning control to the host shell.
            libc::tcsetattr(self.0, libc::TCSAFLUSH, &self.1);
        }
    }
}

fn receive(peer: UnixStream) -> Result<File> {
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
