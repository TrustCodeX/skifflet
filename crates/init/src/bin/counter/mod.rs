//! Two independent PID 1 processes. Only the database can see the volume.
use super::{lookup, terminate, STOP};
use std::{
    fs::{self, File},
    io::{self, Read, Write},
    net::{Ipv4Addr, TcpListener, TcpStream},
    path::Path,
    sync::atomic::Ordering,
    thread,
    time::Duration,
};

const DB: Ipv4Addr = Ipv4Addr::new(10, 42, 0, 2);
const WEB: Ipv4Addr = Ipv4Addr::new(10, 42, 0, 3);
const LIMIT: Duration = Duration::from_millis(250);

fn read(dir: &Path) -> io::Result<u64> {
    match fs::read(dir.join("count")) {
        Ok(bytes) => Ok(u64::from_be_bytes(
            bytes.try_into().map_err(|_| io::ErrorKind::InvalidData)?,
        )),
        Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(0),
        Err(e) => Err(e),
    }
}
fn increment(dir: &Path) -> io::Result<u64> {
    let n = read(dir)?
        .checked_add(1)
        .ok_or(io::ErrorKind::InvalidData)?;
    let tmp = dir.join("pending");
    let mut file = File::create_new(&tmp)?;
    file.write_all(&n.to_be_bytes())?;
    file.sync_all()?;
    fs::rename(tmp, dir.join("count"))?;
    File::open(dir)?.sync_all()?;
    Ok(n)
}

fn db(mut stream: TcpStream) -> io::Result<()> {
    let mut op = [0];
    stream.read_exact(&mut op)?;
    let data = Path::new("/data");
    let n = match op[0] {
        b'R' => read(data)?,
        b'I' => increment(data)?,
        _ => return Err(io::ErrorKind::InvalidInput.into()),
    };
    println!(
        "db {} count={n}",
        if op[0] == b'I' { "commit" } else { "read" }
    );
    stream.write_all(&n.to_be_bytes())
}
fn query(op: u8) -> io::Result<u64> {
    let ip = lookup(b"db")?
        .filter(|ip| *ip == DB)
        .ok_or(io::ErrorKind::NotFound)?;
    let mut stream = TcpStream::connect_timeout(&(ip, 7070).into(), LIMIT)?;
    stream.set_read_timeout(Some(LIMIT))?;
    stream.set_write_timeout(Some(LIMIT))?;
    stream.write_all(&[op])?;
    let mut buf = [0; 8];
    stream.read_exact(&mut buf)?;
    Ok(u64::from_be_bytes(buf))
}
fn web(mut stream: TcpStream) -> io::Result<()> {
    // The relay canonicalizes each permitted request. No request body,
    // caller-selected destination or URL is passed to the database.
    let mut line = Vec::new();
    for _ in 0..80 {
        let mut ch = [0];
        stream.read_exact(&mut ch)?;
        line.push(ch[0]);
        if line.ends_with(b"\r\n\r\n") {
            break;
        }
    }
    let op = match &line[..] {
        b"GET / HTTP/1.0\r\nHost: web\r\n\r\n" => b'R',
        b"POST /increment HTTP/1.0\r\nHost: web\r\n\r\n" => b'I',
        _ => return Err(io::ErrorKind::InvalidInput.into()),
    };
    let n = query(op)?;
    let body = format!("{{\"count\":{n}}}\n");
    println!(
        "web {} count={n}",
        if op == b'I' {
            "POST /increment"
        } else {
            "GET /"
        }
    );
    write!(stream,"HTTP/1.0 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",body.len())
}
pub fn run(database: bool) -> io::Result<()> {
    // SAFETY: the handler only sets an atomic flag.
    if unsafe { libc::signal(libc::SIGTERM, terminate as *const () as libc::sighandler_t) }
        == libc::SIG_ERR
    {
        return Err(io::Error::last_os_error());
    }
    let addr = if database { (DB, 7070) } else { (WEB, 8080) };
    if database {
        read(Path::new("/data"))?;
    } else {
        // The startup condition only orders processes. Prove the data path
        // separately before advertising readiness. Never retry a mutation.
        for attempt in 0..5 {
            match query(b'R') {
                Ok(_) => break,
                Err(e) if attempt == 4 => return Err(e),
                Err(_) => thread::sleep(Duration::from_millis(40)),
            }
        }
    }
    let listener = TcpListener::bind(addr)?;
    listener.set_nonblocking(true)?;
    println!("{} ready", if database { "db" } else { "web" });
    while !STOP.load(Ordering::Relaxed) {
        match listener.accept() {
            Ok((stream, peer)) => {
                if database && peer.ip() != WEB {
                    continue;
                }
                stream.set_read_timeout(Some(LIMIT))?;
                stream.set_write_timeout(Some(LIMIT))?;
                let result = if database { db(stream) } else { web(stream) };
                if let Err(e) = result {
                    eprintln!("request failed: {}", e.kind());
                }
            }
            Err(e) if e.kind() == io::ErrorKind::WouldBlock => {
                thread::sleep(Duration::from_millis(8))
            }
            Err(e) if e.kind() == io::ErrorKind::Interrupted => continue,
            Err(e) => return Err(e),
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn durable_count_rejects_ambiguous_or_invalid_data() {
        let dir = std::env::temp_dir().join(format!("counter-test-{}", std::process::id()));
        fs::create_dir(&dir).unwrap();
        assert_eq!(read(&dir).unwrap(), 0);
        assert_eq!(increment(&dir).unwrap(), 1);
        assert_eq!(read(&dir).unwrap(), 1);
        fs::write(dir.join("pending"), b"partial").unwrap();
        assert!(increment(&dir).is_err());
        assert_eq!(read(&dir).unwrap(), 1);
        fs::remove_file(dir.join("pending")).unwrap();
        fs::write(dir.join("count"), b"bad").unwrap();
        assert!(read(&dir).is_err());
        fs::write(dir.join("count"), u64::MAX.to_be_bytes()).unwrap();
        assert!(increment(&dir).is_err());
        fs::remove_file(dir.join("count")).unwrap();
        fs::remove_dir(dir).unwrap();
    }
}
