//! Bounded health supervision in the same PID, mount and network namespaces.
use std::{
    ffi::CString,
    io::{self, Read, Write},
    net::{Ipv4Addr, TcpStream},
    time::{Duration, Instant},
};

const SECOND: Duration = Duration::from_secs(1);

fn remaining(end: Instant) -> io::Result<Duration> {
    end.checked_duration_since(Instant::now())
        .ok_or(io::ErrorKind::TimedOut.into())
}
fn check(port: u16) -> io::Result<bool> {
    let end = Instant::now() + SECOND;
    let mut stream =
        TcpStream::connect_timeout(&(Ipv4Addr::LOCALHOST, port).into(), remaining(end)?)?;
    stream.set_write_timeout(Some(remaining(end)?))?;
    let request = b"GET /health HTTP/1.0\r\nHost: localhost\r\n\r\n";
    if stream.write(request)? != request.len() {
        return Ok(false);
    }
    // Read through EOF so a normal short response is not reset while
    // the server writes its body. Bound bytes and elapsed time separately.
    let mut reply = [0; 4097];
    let mut used = 0;
    while used < reply.len() {
        stream.set_read_timeout(Some(remaining(end)?))?;
        let n = stream.read(&mut reply[used..])?;
        if n == 0 {
            return Ok(Instant::now() <= end && successful(&reply[..used]));
        }
        used += n;
    }
    Ok(false)
}

fn successful(reply: &[u8]) -> bool {
    (reply.starts_with(b"HTTP/1.0 200 ") || reply.starts_with(b"HTTP/1.1 200 "))
        && reply.windows(4).any(|s| s == b"\r\n\r\n")
}

pub enum Check {
    Http(u16),
    Database,
    Web,
}

fn execute(args: &[&str], budget: Duration) -> io::Result<bool> {
    use std::process::{Command, Stdio};
    let end = Instant::now() + budget;
    let mut child = Command::new(args[0])
        .args(&args[1..])
        .env_clear()
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn()?;
    loop {
        match child.try_wait() {
            Ok(Some(status)) => return Ok(status.success() && Instant::now() <= end),
            Ok(None) if Instant::now() < end => std::thread::sleep(Duration::from_millis(10)),
            _ => {
                let _ = child.kill();
                child.wait()?;
                return Ok(false);
            }
        }
    }
}
impl Check {
    fn run(&self) -> io::Result<bool> {
        match self {
            Self::Http(port) => check(*port),
            Self::Database => execute(
                &[
                    "/usr/local/bin/pg_isready",
                    "-q",
                    "-h",
                    "127.0.0.1",
                    "-U",
                    "postgres",
                    "-d",
                    "postgres",
                ],
                SECOND,
            ),
            Self::Web => execute(&["/skifflet-init", "probe-http", "8080"], SECOND),
        }
    }
}
pub struct Monitor {
    check: Check,
    next: Instant,
    failures: u8,
}
impl Monitor {
    pub fn new(check: Check) -> Self {
        Self {
            check,
            next: Instant::now(),
            failures: 0,
        }
    }
    pub fn wait(&mut self) -> libc::timespec {
        if Instant::now() >= self.next {
            self.failures = if self.check.run().unwrap_or(false) {
                0
            } else {
                self.failures.saturating_add(1)
            };
            let state = match self.failures {
                0 => 'H',
                1 => 'D',
                _ => 'U',
            };
            // Only the thread group leader writes its own comm. The host
            // checks its executable, start time, cgroup and invocation ID.
            let mut t = libc::timespec {
                tv_sec: 0,
                tv_nsec: 0,
            };
            if unsafe { libc::clock_gettime(libc::CLOCK_BOOTTIME, &mut t) } == 0 {
                let stamp = t.tv_sec * 1000 + t.tv_nsec / 1_000_000;
                let tag = CString::new(format!("sf{state}{stamp:x}")).unwrap();
                unsafe {
                    libc::prctl(libc::PR_SET_NAME, tag.as_ptr(), 0, 0, 0);
                }
            }
            self.next = Instant::now() + SECOND;
        }
        let d = self.next.saturating_duration_since(Instant::now());
        libc::timespec {
            tv_sec: d.as_secs() as _,
            tv_nsec: d.subsec_nanos() as _,
        }
    }
}
pub fn probe(port: u16) -> bool {
    check(port).unwrap_or(false)
}

#[cfg(test)]
mod tests {
    #[test]
    fn bounded_exec_status() {
        use super::*;
        assert!(execute(&["/bin/true"], SECOND).unwrap());
        assert!(!execute(&["/bin/false"], SECOND).unwrap());
        assert!(!execute(&["/bin/sleep", "5"], Duration::from_millis(25)).unwrap());
        assert!(execute(&["/missing"], SECOND).is_err());
    }
    #[test]
    fn only_complete_http_success() {
        assert!(super::successful(b"HTTP/1.0 200 OK\r\n\r\n"));
        for response in [
            &b"HTTP/1.1 200 ok"[..],
            b"HTTP/1.1 503 error\r\n\r\nHTTP/1.0 200 ",
            b"HTTP/1.0 2000 ok\r\n\r\n",
        ] {
            assert!(!super::successful(response));
        }
    }
}
