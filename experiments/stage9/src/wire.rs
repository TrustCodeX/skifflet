use super::*;
use serde::{Deserialize, Serialize};
use std::{
    io::{Read, Write},
    os::fd::AsRawFd,
    os::unix::net::{UnixListener, UnixStream},
};

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Request {
    version: u8,
    args: Vec<String>,
}

fn send(sock: &mut UnixStream, msg: &impl Serialize) -> Result<()> {
    let b = serde_json::to_vec(msg)?;
    ensure!(b.len() <= 65536);
    sock.write_all(&(b.len() as u32).to_be_bytes())?;
    sock.write_all(&b)?;
    Ok(())
}

fn receive(sock: &mut UnixStream, limit: usize, timeout: Duration) -> Result<Vec<u8>> {
    let end = Instant::now() + timeout;
    let mut buf = vec![0; 4];
    for header in [true, false] {
        if !header {
            let len = u32::from_be_bytes(buf[..].try_into()?) as usize;
            ensure!(len > 0 && len <= limit);
            buf.resize(len, 0);
        }
        let mut rest = buf.as_mut_slice();
        while !rest.is_empty() {
            sock.set_read_timeout(Some(
                end.checked_duration_since(Instant::now())
                    .ok_or(anyhow::anyhow!("deadline"))?,
            ))?;
            let n = sock.read(rest)?;
            ensure!(n > 0);
            rest = &mut rest[n..];
        }
    }
    Ok(buf)
}

fn request(sock: &mut UnixStream) -> Result<Request> {
    let mut peer = libc::ucred {
        pid: 0,
        uid: !0,
        gid: !0,
    };
    let mut n = std::mem::size_of_val(&peer) as libc::socklen_t;
    // Linux fills a ucred for this connected Unix stream.
    ensure!(
        unsafe {
            libc::getsockopt(
                sock.as_raw_fd(),
                libc::SOL_SOCKET,
                libc::SO_PEERCRED,
                (&mut peer as *mut libc::ucred).cast(),
                &mut n,
            )
        } == 0
            && n as usize == std::mem::size_of_val(&peer)
            && peer.uid == 0
    );
    let req: Request = serde_json::from_slice(&receive(sock, 2048, Duration::from_millis(150))?)?;
    ensure!(req.version == 1);
    Ok(req)
}

pub fn serve() -> Result<()> {
    let lock = fs::File::create(format!("{BASE}/controller.lock"))?;
    lock.try_lock()?;
    let engine = engine::Engine::open()?;
    if Path::new(SOCK).try_exists()? {
        fs::remove_file(SOCK)?;
    }
    #[cfg(feature = "catalog")]
    let mut cursor = crate::catalog::Cursor::new()?;
    let listener = UnixListener::bind(SOCK)?;
    listener.set_nonblocking(true)?;
    loop {
        if let Err(e) = engine.tick() {
            eprintln!("reconcile {e:#}");
        }
        match listener.accept() {
            Ok((mut sock, _)) => {
                sock.set_write_timeout(Some(Duration::from_millis(150)))?;
                let mut reply = match request(&mut sock) {
                    Ok(req) => {
                        let result = match req.args.as_slice() {
                            #[cfg(feature = "catalog")]
                            [op] if op == "catalog-snapshot" => engine.snapshot(&mut cursor),
                            _ => engine.handle(&req.args),
                        };
                        result.unwrap_or_else(|e|{
                            eprintln!("request {e:#}");
                            json!({"outcome":"unavailable","reason":"storage or observation unavailable"})
                        })
                    }
                    Err(_) => json!({"outcome":"rejected","reason":"invalid frame or peer"}),
                };
                reply["version"] = json!(1);
                let _ = send(&mut sock, &reply);
            }
            Err(e) if e.kind() == std::io::ErrorKind::WouldBlock => {
                thread::sleep(Duration::from_millis(15))
            }
            Err(e) => return Err(e.into()),
        }
    }
}

pub fn client(args: Vec<String>, json_output: bool) -> Result<()> {
    #[cfg(feature = "catalog")]
    if crate::catalog::handles(&args) {
        return crate::catalog::query(args, json_output, || {
            let mut sock = UnixStream::connect(SOCK)?;
            sock.set_write_timeout(Some(Duration::from_secs(1)))?;
            send(
                &mut sock,
                &Request {
                    version: 1,
                    args: vec!["catalog-snapshot".into()],
                },
            )?;
            let reply: Value =
                serde_json::from_slice(&receive(&mut sock, 65536, Duration::from_secs(4))?)?;
            ensure!(
                reply["version"] == 1 && reply["outcome"] == "ok",
                "snapshot unavailable"
            );
            Ok(reply["report"].clone())
        });
    }
    let req = Request { version: 1, args };
    let wait = req.args.first().is_some_and(|s| s == "wait");
    let end = Instant::now() + Duration::from_secs(6);
    loop {
        let mut sock = UnixStream::connect(SOCK)?;
        sock.set_write_timeout(Some(Duration::from_secs(1)))?;
        send(&mut sock, &req)?;
        let mut reply: Value = serde_json::from_slice(&receive(
            &mut sock,
            65536,
            end.saturating_duration_since(Instant::now()),
        )?)?;
        ensure!(reply["version"] == 1);
        if wait && reply["outcome"] == "pending" {
            if Instant::now() + Duration::from_millis(100) < end {
                thread::sleep(Duration::from_millis(60));
                continue;
            }
            reply["outcome"] = json!("deadline");
        }
        let ok = matches!(
            reply["outcome"].as_str(),
            Some("ok" | "accepted" | "complete" | "pending")
        ) || (!wait
            && matches!(reply["outcome"].as_str(), Some("unknown" | "quarantine")));
        if json_output {
            println!("{reply}");
        } else if let Some(rows) = reply["items"].as_array() {
            println!("WORKLOAD\tINVOCATION\tINSTANCE\tPHASE");
            for row in rows {
                for key in ["workload", "invocation", "instance", "phase"] {
                    print!("{}\t", row[key].as_str().unwrap_or("-"));
                }
                println!();
            }
        } else if let Some(lines) = reply["lines"].as_array() {
            for line in lines {
                println!("{}", line.as_str().unwrap_or_default());
            }
            eprintln!("journal coverage {}", reply["coverage"]);
        } else {
            println!("{reply:#}");
        }
        if !ok {
            std::process::exit(1);
        }
        return Ok(());
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn strict_requests() {
        for bad in [
            r#"{"version":1,"args":[],"args":["ps"]}"#,
            r#"{"version":1,"args":["ps"],"path":"/"}"#,
            r#"{"version":1,"args":[false]}"#,
        ] {
            assert!(serde_json::from_str::<Request>(bad).is_err());
        }
    }

    #[test]
    fn frame_bound_before_body() {
        for length in [0u32, 2049, u32::MAX] {
            let (mut a, mut b) = UnixStream::pair().unwrap();
            a.write_all(&length.to_be_bytes()).unwrap();
            assert!(receive(&mut b, 2048, Duration::from_secs(1)).is_err());
        }
    }

    #[test]
    fn single_frame() {
        let (mut a, mut b) = UnixStream::pair().unwrap();
        send(&mut a, &json!(["ps"])).unwrap();
        send(&mut a, &json!(["wait"])).unwrap();
        let data = receive(&mut b, 2048, Duration::from_secs(1)).unwrap();
        assert_eq!(data, br#"["ps"]"#);
    }
}
