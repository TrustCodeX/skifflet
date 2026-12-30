//! A private stock endpoint and a front-end that reports available units.
use std::{
    env,
    io::{Read, Write},
    net::{TcpListener, TcpStream},
    time::Duration,
};
fn units() -> std::io::Result<u32> {
    let upstream = TcpStream::connect("stock:7070")?;
    upstream.set_read_timeout(Some(Duration::from_secs(1)))?;
    let mut value = String::new();
    upstream.take(32).read_to_string(&mut value)?;
    value.parse().map_err(std::io::Error::other)
}
fn main() -> std::io::Result<()> {
    let role = env::args().nth(1).expect("role");
    match role.as_str() {
        "stock" => {
            let quantity = env::var("QUANTITY")
                .expect("quantity")
                .parse::<u32>()
                .unwrap();
            for socket in TcpListener::bind("0.0.0.0:7070")?.incoming() {
                let _ = write!(socket?, "{quantity}");
            }
        }
        "check" => {
            units()?;
        }
        "report" => {
            for client in TcpListener::bind("0.0.0.0:8080")?.incoming() {
                let mut socket = client?;
                socket.set_read_timeout(Some(Duration::from_secs(1)))?;
                let mut data = [0; 1024];
                if socket.read(&mut data).unwrap_or(0) == 0 {
                    continue;
                }
                let Ok(q) = units() else { continue };
                let body = format!("{}:{}", env::var("SITE_NAME").unwrap(), q);
                let _ = write!(
                    socket,
                    "HTTP/1.0 200 OK\r\nContent-Length: {}\r\n\r\n{body}",
                    body.len()
                );
            }
        }
        _ => panic!("unknown role"),
    }
    Ok(())
}
