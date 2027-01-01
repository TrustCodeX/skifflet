use std::io::{Read, Write};
fn main() {
    let server = std::net::TcpListener::bind("0.0.0.0:8080").unwrap();
    for mut stream in server.incoming().flatten() {
        let mut buf = [0u8; 1024];
        if stream.read(&mut buf).unwrap_or(0) > 0 {
            let body = if buf.starts_with(b"GET /health ") {
                "ok"
            } else {
                env!("LABEL")
            };
            let _ = write!(
                stream,
                "HTTP/1.1 200 OK\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}",
                body.len(),
                body
            );
        }
    }
}
