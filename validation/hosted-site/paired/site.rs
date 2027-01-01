//! Static response fixture. Only the separate diagnostic build contains pressure actions.
use std::io::{Read, Write};
use std::net::TcpListener;

#[cfg(diagnostic)]
mod diagnostic {
    use std::{fs, net::TcpStream, os::unix::net::UnixStream, time::Duration};
    extern "C" {
        fn fork() -> i32;
        fn waitpid(pid: i32, status: *mut i32, options: i32) -> i32;
        fn _exit(code: i32) -> !;
    }

    fn check() -> bool {
        let local = fs::read_to_string("/own").unwrap();
        let denied = [
            "/run/site84-file",
            "/run/site84-secret",
            "/run/site84-memory",
            "/other",
        ]
        .iter()
        .all(|path| fs::read(path).is_err());
        let unavailable = ["192.0.2.1:18101", "192.0.2.2:18101", "127.0.0.1:18101"]
            .iter()
            .all(|addr| {
                TcpStream::connect_timeout(&addr.parse().unwrap(), Duration::from_millis(400))
                    .is_err()
            });
        local == env!("LABEL")
            && denied
            && unavailable
            && UnixStream::connect("/run/skifflet-v0380/api.sock").is_err()
            && fs::OpenOptions::new()
                .write(true)
                .create_new(true)
                .open("/unexpected")
                .is_err()
    }

    // Single-threaded process. No caller-chosen sizes, destinations, programs or durations.
    pub fn action(path: &str) -> &'static str {
        if path == "/check" {
            return if check() { "isolated" } else { "unexpected" };
        }
        if !matches!(path, "/cpu" | "/tasks" | "/memory") {
            return "unsupported";
        }
        let mut children = vec![];
        let mut capped = false;
        for _ in 0..if path == "/tasks" { 33 } else { 1 } {
            let pid = unsafe { fork() };
            if pid < 0 {
                capped = std::io::Error::last_os_error().raw_os_error() == Some(11);
                break;
            }
            if pid == 0 {
                let until = std::time::Instant::now() + Duration::from_secs(128);
                match path {
                    "/cpu" => {
                        while std::time::Instant::now() < until {
                            for _ in 0..50000 {
                                std::hint::spin_loop()
                            }
                        }
                    }
                    "/tasks" => std::thread::sleep(Duration::from_secs(128)),
                    _ => {
                        let mut data = vec![0u8; 80 * 1024 * 1024];
                        for page in data[..48 * 1024 * 1024].chunks_mut(4096) {
                            page[0] = 1;
                        }
                        std::hint::black_box(&data);
                        std::thread::sleep(Duration::from_secs(126));
                        for page in data.chunks_mut(4096) {
                            page[0] = 1;
                        }
                        std::hint::black_box(&data);
                    }
                }
                unsafe { _exit(0) }
            }
            children.push(pid);
        }
        let mut signal = false;
        for pid in children {
            let mut status = 0;
            if unsafe { waitpid(pid, &mut status, 0) } != pid {
                return "wait-failed";
            }
            signal |= status & 127 == 9;
        }
        match path {
            "/tasks" if capped => "capped",
            "/memory" if signal => "oom",
            "/cpu" if !capped => "busy",
            _ => "missing",
        }
    }
}

fn main() {
    let server = TcpListener::bind("0.0.0.0:8080").unwrap();
    #[cfg(diagnostic)]
    let mut last = "none";
    for mut stream in server.incoming().flatten() {
        let mut buf = [0; 512];
        let mut n = 0;
        while n < buf.len() && !buf[..n].contains(&b'\n') {
            let count = stream.read(&mut buf[n..]).unwrap_or(0);
            if count == 0 {
                break;
            }
            n += count;
        }
        let path = std::str::from_utf8(&buf[..n])
            .unwrap_or("")
            .split_whitespace()
            .nth(1)
            .unwrap_or("");
        #[cfg(diagnostic)]
        if matches!(path, "/cpu" | "/tasks" | "/memory") {
            // The publication relay bounds a single exchange to three seconds.
            if stream
                .write_all(
                    b"HTTP/1.1 200 OK\r\nContent-Length: 8\r\nConnection: close\r\n\r\naccepted",
                )
                .is_ok()
            {
                drop(stream);
                last = diagnostic::action(path);
            }
            continue;
        }
        let body = match path {
            "/" => env!("LABEL"),
            #[cfg(diagnostic)]
            "/result" => last,
            #[cfg(diagnostic)]
            other => diagnostic::action(other),
            #[cfg(not(diagnostic))]
            _ => "unsupported",
        };
        let _ = write!(
            stream,
            "HTTP/1.1 200 OK\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}",
            body.len(),
            body
        );
    }
}
