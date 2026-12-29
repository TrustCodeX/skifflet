//! Static PID 1 fixtures for the isolated Linux networking experiment.
//! No URL, bind address or DNS server comes from an API request.
mod counter;
mod servers;
use std::{
    env,
    io::{self, Read, Write},
    net::{Ipv4Addr, TcpListener, TcpStream, UdpSocket},
    sync::atomic::{AtomicBool, Ordering},
    thread,
    time::Duration,
};

const WEB: Ipv4Addr = Ipv4Addr::new(10, 42, 0, 2);
const DNS: Ipv4Addr = Ipv4Addr::new(10, 42, 0, 1);
const REQUEST: &[u8] = b"GET / HTTP/1.0\r\nHost: web\r\n\r\n";
static STOP: AtomicBool = AtomicBool::new(false);
extern "C" fn terminate(_: libc::c_int) {
    STOP.store(true, Ordering::Relaxed);
}

fn response(id: &str) -> String {
    let body = format!("skifflet-web {id}\n");
    format!(
        "HTTP/1.0 200 OK\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
        body.len()
    )
}

fn serve(mut stream: TcpStream, id: &str) -> io::Result<()> {
    let timeout = Some(Duration::from_millis(250));
    stream.set_read_timeout(timeout)?;
    stream.set_write_timeout(timeout)?;
    let mut request = [0; REQUEST.len()];
    stream.read_exact(&mut request)?;
    if request == REQUEST {
        stream.write_all(response(id).as_bytes())?;
    }
    Ok(())
}

fn web(id: &str) -> io::Result<()> {
    // SAFETY: the handler only updates a lock-free atomic flag.
    if unsafe { libc::signal(libc::SIGTERM, terminate as *const () as libc::sighandler_t) }
        == libc::SIG_ERR
    {
        return Err(io::Error::last_os_error());
    }
    let listener = TcpListener::bind((WEB, 8080))?;
    listener.set_nonblocking(true)?;
    println!("web listening {id}");
    while !STOP.load(Ordering::Relaxed) {
        match listener.accept() {
            Ok((stream, _)) => {
                let _ = serve(stream, id);
            }
            Err(e) if e.kind() == io::ErrorKind::WouldBlock => {
                thread::sleep(Duration::from_millis(10))
            }
            Err(e) if e.kind() == io::ErrorKind::Interrupted => continue,
            Err(e) => return Err(e),
        }
    }
    Ok(())
}

// A single-label DNS IN A question. Refuse extra records, truncation,
// unexpected transaction IDs, redirects, nonzero TTLs or additional bytes.
fn query(label: &[u8], tx: [u8; 2]) -> Vec<u8> {
    let mut msg = tx.to_vec();
    msg.extend([1, 0, 0, 1, 0, 0, 0, 0, 0, 0, label.len() as u8]);
    msg.extend(label);
    msg.extend([0, 0, 1, 0, 1]);
    msg
}
fn answer(question: &[u8], packet: &[u8]) -> io::Result<Option<Ipv4Addr>> {
    let mut expected = question.to_vec();
    expected[2..4].copy_from_slice(&[0x85, 3]);
    if packet == expected {
        return Ok(None);
    }
    expected[3] = 0;
    expected[7] = 1;
    expected.extend([0xc0, 12, 0, 1, 0, 1, 0, 0, 0, 0, 0, 4]);
    if packet.len() != expected.len() + 4 || !packet.starts_with(&expected) {
        return Err(io::ErrorKind::InvalidData.into());
    }
    let bytes: [u8; 4] = packet[expected.len()..].try_into().unwrap();
    Ok(Some(Ipv4Addr::from(bytes)))
}
fn lookup(label: &[u8]) -> io::Result<Option<Ipv4Addr>> {
    let socket = UdpSocket::bind((Ipv4Addr::UNSPECIFIED, 0))?;
    socket.connect((DNS, 53))?;
    socket.set_read_timeout(Some(Duration::from_millis(650)))?;
    let mut tx = [0; 2];
    // SAFETY: tx is a writable two-byte buffer.
    if unsafe { libc::getrandom(tx.as_mut_ptr().cast(), 2, 0) } != 2 {
        return Err(io::Error::last_os_error());
    }
    let question = query(label, tx);
    socket.send(&question)?;
    let mut packet = [0; 512];
    let n = socket.recv(&mut packet)?;
    answer(&question, &packet[..n])
}
fn client(id: &str) -> io::Result<()> {
    if lookup(b"missing")?.is_some() {
        return Err(io::ErrorKind::InvalidData.into());
    }
    println!("dns missing NXDOMAIN");
    let ip = lookup(b"web")?.ok_or(io::ErrorKind::NotFound)?;
    if ip != WEB {
        return Err(io::ErrorKind::InvalidData.into());
    }
    println!("dns web {ip}");
    let timeout = Duration::from_millis(750);
    let mut stream = TcpStream::connect_timeout(&(ip, 8080).into(), timeout)?;
    stream.set_read_timeout(Some(timeout))?;
    stream.set_write_timeout(Some(timeout))?;
    stream.write_all(REQUEST)?;
    let mut data = String::new();
    stream.take(512).read_to_string(&mut data)?;
    if data != response(id) {
        return Err(io::ErrorKind::InvalidData.into());
    }
    println!("http web:8080 200 {id}");
    Ok(())
}
fn main() -> io::Result<()> {
    let args: Vec<_> = env::args().collect();
    if args.len() == 2 && matches!(args[1].as_str(), "probe-nginx" | "probe-redis") {
        return servers::probe(args[1] == "probe-redis");
    }
    if std::process::id() != 1 || unsafe { libc::geteuid() } != 65532 {
        return Err(io::ErrorKind::PermissionDenied.into());
    }
    if args.len() == 2 {
        match args[1].as_str() {
            "nginx" | "redis" => return servers::run(args[1] == "redis"),
            "counter-db" => return counter::run(true),
            "counter-web" => return counter::run(false),
            _ => return Err(io::ErrorKind::InvalidInput.into()),
        }
    }
    if args.len() != 3 || args[2].len() != 32 || !args[2].bytes().all(|b| b.is_ascii_hexdigit()) {
        return Err(io::ErrorKind::PermissionDenied.into());
    }
    match args[1].as_str() {
        "web" => web(&args[2]),
        "client" => client(&args[2]),
        _ => Err(io::ErrorKind::InvalidInput.into()),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn exact_dns_and_negative_answers_only() {
        let q = query(b"web", [1, 2]);
        let mut packet = q.clone();
        packet[2..4].copy_from_slice(&[0x85, 3]);
        assert_eq!(answer(&q, &packet).unwrap(), None);
        packet[3] = 0;
        packet[7] = 1;
        packet.extend([0xc0, 12, 0, 1, 0, 1, 0, 0, 0, 0, 0, 4, 10, 42, 0, 2]);
        assert_eq!(answer(&q, &packet).unwrap(), Some(WEB));
        for n in 0..packet.len() {
            assert!(answer(&q, &packet[..n]).is_err());
        }
        assert!(answer(&query(b"web", [1, 3]), &packet).is_err());
        packet.push(0);
        assert!(answer(&q, &packet).is_err());
    }
    #[test]
    fn response_identifies_the_serving_invocation() {
        let id = "a".repeat(32);
        let body = response(&id);
        assert!(body.contains("Content-Length: 46\r\n"));
        assert!(body.ends_with(&format!("skifflet-web {id}\n")));
    }
}
