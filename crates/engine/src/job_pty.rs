//! The controller owns the master and the lease, never the Docker adapter.
use super::*;
use std::{
    fs::File,
    io::{Read, Write},
    os::fd::AsRawFd,
    sync::{
        atomic::{AtomicU32, Ordering},
        Arc,
    },
};

#[derive(Clone)]
pub struct Session {
    size: Arc<AtomicU32>,
}
pub fn valid([h, w]: [u16; 2]) -> bool {
    (1..=4096).contains(&h) && (1..=4096).contains(&w)
}
impl Session {
    pub fn resize(&self, size: [u16; 2]) -> Result<()> {
        ensure!(valid(size));
        self.size.store(
            (u32::from(size[0]) << 16) | u32::from(size[1]),
            Ordering::Release,
        );
        Ok(())
    }
    pub fn active(&self) -> bool {
        Arc::strong_count(&self.size) > 1
    }
}

struct Owner {
    key: String,
    _lease: File,
    listener: UnixListener,
}
impl Drop for Owner {
    fn drop(&mut self) {
        terminal::discard(&self.key);
    }
}
impl Owner {
    fn bind(key: &str) -> Result<Self> {
        let path = api::console_path(key);
        let lease = File::create_new(path.with_extension("owner"))?;
        lease.try_lock()?;
        let listener = UnixListener::bind(path).inspect_err(|_| terminal::discard(key))?;
        listener.set_nonblocking(true)?;
        Ok(Self {
            key: key.into(),
            _lease: lease,
            listener,
        })
    }
    fn accept(&self, channel: &UnixStream) -> Result<File> {
        let end = Instant::now() + Duration::from_secs(12);
        while Instant::now() < end {
            let mut event = libc::pollfd {
                fd: channel.as_raw_fd(),
                events: libc::POLLRDHUP,
                revents: 0,
            };
            // Check owner loss even while waiting for the initial start request.
            ensure!(unsafe { libc::poll(&mut event, 1, 15) } >= 0 && event.revents == 0);
            match self.listener.accept() {
                Ok((peer, _)) => {
                    api::authenticate(&peer)?;
                    peer.set_read_timeout(Some(Duration::from_secs(5)))?;
                    return api::pty::receive(peer);
                }
                Err(e) if e.kind() == std::io::ErrorKind::WouldBlock => continue,
                Err(e) => return Err(e.into()),
            }
        }
        anyhow::bail!("terminal start timeout")
    }
}

// A broken initial response or a failed relay thread allocation must
// still reap the per-exec helper. Normal return has already reaped it.
struct Reap(std::process::Child);
impl Drop for Reap {
    fn drop(&mut self) {
        if !matches!(self.0.try_wait(), Ok(Some(_))) {
            let _ = self.0.kill();
            let _ = self.0.wait();
        }
    }
}

pub type Exit = Arc<std::sync::atomic::AtomicI32>;
pub fn open(
    mut stream: UnixStream,
    key: &str,
    size: [u16; 2],
    exec: Option<(&engine::Intent, Exit)>,
) -> Result<Session> {
    let owner = Owner::bind(key)?;
    let session = Session {
        size: Default::default(),
    };
    session.resize(size)?;
    let control = session.clone();
    let child = match exec {
        Some((i, result)) => Some((Reap(tenant::spawn(i, key)?), result)),
        None => None,
    };
    api::send(&mut stream, &json!({"status":101}), api::jobs::REPLY)?;
    thread::Builder::new()
        .name("job-terminal".into())
        .spawn(move || {
            let result = owner
                .accept(&stream)
                .and_then(|master| relay(&mut stream, master, &control));
            if let Err(error) = result {
                eprintln!("terminal closed: {error}");
            }
            drop(owner);
            if let Some((mut helper, code)) = child {
                let until = Instant::now() + Duration::from_secs(3);
                loop {
                    match helper.0.try_wait() {
                        Ok(Some(status)) => {
                            code.store(status.code().unwrap_or(125), Ordering::Release);
                            break;
                        }
                        Ok(None) if Instant::now() < until => {
                            thread::sleep(Duration::from_millis(10))
                        }
                        _ => {
                            code.store(125, Ordering::Release);
                            break;
                        }
                    }
                }
            }
        })?;
    Ok(session)
}

fn relay(stream: &mut UnixStream, mut master: File, control: &Session) -> Result<()> {
    stream.set_nonblocking(true)?;
    let until = Instant::now() + Duration::from_secs(60);
    let mut last = 0;
    let mut filter = api::pty::Filter::Text;
    let mut input = Vec::new();
    let mut display = Vec::new();
    let (mut sent, mut received) = (0, 0);
    let mut buf = [0u8; 4096];
    let events = |reading: bool, writing: bool| {
        (if reading { libc::POLLIN } else { 0 }) | (if writing { libc::POLLOUT } else { 0 })
    };
    while Instant::now() < until {
        let size = control.size.load(Ordering::Acquire);
        if size != last {
            let ws = libc::winsize {
                ws_row: (size >> 16) as u16,
                ws_col: size as u16,
                ws_xpixel: 0,
                ws_ypixel: 0,
            };
            // The descriptor is a verified PTY master and ws is live for the call.
            ensure!(unsafe { libc::ioctl(master.as_raw_fd(), libc::TIOCSWINSZ, &ws) } == 0);
            last = size;
        }
        let mut fds = [
            libc::pollfd {
                fd: stream.as_raw_fd(),
                events: events(input.is_empty(), !display.is_empty()) | libc::POLLRDHUP,
                revents: 0,
            },
            libc::pollfd {
                // A closed master always polls as hung up. Suspend it while
                // waiting for a slow reader to drain the last display chunk.
                fd: if display.is_empty() || !input.is_empty() {
                    master.as_raw_fd()
                } else {
                    -1
                },
                events: events(display.is_empty(), !input.is_empty()),
                revents: 0,
            },
        ];
        // Both descriptors remain owned for this bounded wait.
        ensure!(unsafe { libc::poll(fds.as_mut_ptr(), 2, 35) } >= 0);
        let a = fds[0].revents;
        let b = fds[1].revents;
        if a & (libc::POLLERR | libc::POLLHUP | libc::POLLRDHUP) != 0 {
            break;
        }
        if a & libc::POLLOUT != 0 {
            let n = stream.write(&display)?;
            display.drain(..n);
        }
        if b & libc::POLLOUT != 0 {
            let n = master.write(&input)?;
            input.drain(..n);
        }
        if a & libc::POLLIN != 0 {
            let n = stream.read(&mut buf)?;
            sent += n;
            ensure!(
                n > 0 && sent <= 256 * 1024 && !buf[..n].contains(&0x1d),
                "terminal input closed or limited"
            );
            input.extend_from_slice(&buf[..n]);
        }
        if display.is_empty() && b & (libc::POLLIN | libc::POLLHUP | libc::POLLERR) != 0 {
            let n = match master.read(&mut buf) {
                Ok(0) => break,
                Err(e) if e.raw_os_error() == Some(libc::EIO) => break,
                Err(e) => return Err(e.into()),
                Ok(n) => n,
            };
            received += n;
            ensure!(received <= 1024 * 1024, "terminal output limit");
            display.extend(buf[..n].iter().copied().filter(|b| filter.accept(*b)));
        }
    }
    Ok(())
}
