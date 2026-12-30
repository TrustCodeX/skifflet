//! Three roles for the isolated two-network fixture.
use std::{
    env,
    io::{self, Read, Write},
    net::{TcpListener, TcpStream, ToSocketAddrs},
    time::Duration,
};

fn fetch(host: &str) -> io::Result<String> {
    let mut socket = TcpStream::connect((host, 8080))?;
    socket.set_read_timeout(Some(Duration::from_secs(1)))?;
    socket.write_all(b"GET / HTTP/1.0\r\n\r\n")?;
    let mut body = String::new();
    socket.take(1024).read_to_string(&mut body)?;
    body.split_once("\r\n\r\n")
        .map(|(_, s)| s.into())
        .ok_or_else(|| io::Error::other("no response"))
}
fn hidden(label: &str) -> bool {
    (label, 8080)
        .to_socket_addrs()
        .map_or(true, |mut a| a.next().is_none())
}
fn serve(role: &str) -> io::Result<String> {
    match role {
        "db" => {
            assert!(hidden("edge"));
            Ok(env::var("SITE_NAME").unwrap())
        }
        "api" => Ok(format!("api/{}", fetch("store")?)),
        "proxy" => {
            assert!(hidden("db") && hidden("store"));
            // The database is the first attachment on the back segment.
            assert!(TcpStream::connect_timeout(
                &"10.42.0.2:8080".parse().unwrap(),
                Duration::from_millis(200)
            )
            .is_err());
            Ok(format!("edge/{}", fetch("backend")?))
        }
        _ => Err(io::Error::other("unknown role")),
    }
}
fn main() -> io::Result<()> {
    let role = env::args().nth(1).expect("role");
    for client in TcpListener::bind("0.0.0.0:8080")?.incoming() {
        let mut stream = client?;
        stream.set_read_timeout(Some(Duration::from_secs(2)))?;
        let mut request = [0; 1024];
        if stream.read(&mut request).unwrap_or(0) > 0 {
            if let Ok(body) = serve(&role) {
                let _ = write!(
                    stream,
                    "HTTP/1.0 200 OK\r\nContent-Length: {}\r\n\r\n{}",
                    body.len(),
                    body
                );
            }
        }
    }
    Ok(())
}
