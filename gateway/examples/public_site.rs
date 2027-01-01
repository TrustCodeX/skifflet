//! ADR 0091. A single local placement with no management routes.
use anyhow::{ensure, Context, Result};
use std::{env, time::Duration};
use tokio::{
    io::{AsyncReadExt, AsyncWriteExt},
    net::{TcpListener, TcpStream, UnixStream},
    time::timeout,
};

fn token(value: &str) -> bool {
    value.len() == 32
        && value
            .bytes()
            .all(|c| c.is_ascii_hexdigit() && !c.is_ascii_uppercase())
}

fn challenge<'a>(raw: &'a [u8], host: &str) -> Result<&'a str> {
    let mut fields = [httparse::EMPTY_HEADER; 48];
    let mut req = httparse::Request::new(&mut fields);
    ensure!(req.parse(raw)? == httparse::Status::Complete(raw.len()) && req.method == Some("GET"));
    let path = req.path.and_then(|v| v.strip_prefix('/')).context("path")?;
    ensure!(token(path));
    let mut authority = false;
    let mut secure = false;
    for h in req.headers {
        match h.name.to_ascii_lowercase().as_str() {
            "host" => {
                ensure!(!authority && h.value.eq_ignore_ascii_case(host.as_bytes()));
                authority = true;
            }
            "x-forwarded-proto" => {
                ensure!(!secure && h.value == b"https");
                secure = true;
            }
            "content-length" => ensure!(h.value == b"0"),
            "transfer-encoding" | "upgrade" | "expect" => anyhow::bail!("unsupported framing"),
            _ => {}
        }
    }
    ensure!(authority && secure);
    Ok(path)
}

async fn read_site() -> Result<()> {
    // The operator-owned reader validates local deployment and ownership
    // and performs one fixed HTTP GET for each new socket. No user input.
    let mut reader = UnixStream::connect("/run/site91/verified.sock").await?;
    let mut body = Vec::new();
    (&mut reader).take(9).read_to_end(&mut body).await?;
    ensure!(body == b"a-static");
    Ok(())
}

async fn serve(mut socket: TcpStream, host: &str, placement: &str) -> Result<()> {
    let mut bytes = [0; 4096];
    let mut size = 0;
    loop {
        let n = socket.read(&mut bytes[size..]).await?;
        ensure!(n > 0);
        size += n;
        if bytes[..size].windows(4).any(|w| w == b"\r\n\r\n") {
            break;
        }
    }
    let (status, meta, body) = match challenge(&bytes[..size], host) {
        Err(_) => ("404 Not Found", String::new(), ""),
        Ok(value) => match timeout(Duration::from_secs(1), read_site()).await {
            Ok(Ok(())) => (
                "200 OK",
                format!("X-Site-Challenge: {value}\r\nX-Site-Placement: {placement}\r\n"),
                "a-static",
            ),
            _ => ("503 Service Unavailable", String::new(), ""),
        },
    };
    let response=format!("HTTP/1.1 {status}\r\n{meta}Content-Type: text/plain\r\nCache-Control: no-store\r\nX-Content-Type-Options: nosniff\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",body.len());
    socket.write_all(response.as_bytes()).await?;
    Ok(())
}

#[tokio::main(flavor = "current_thread")]
async fn main() -> Result<()> {
    let host = env::var("SITE_AUTHORITY")?;
    let placement = env::var("SITE_PLACEMENT")?;
    ensure!(
        token(&placement)
            && host.contains('.')
            && host.len() <= 253
            && host.split('.').all(|p| !p.is_empty()
                && p.len() <= 63
                && p.bytes()
                    .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == b'-'))
    );
    let listener = TcpListener::bind("127.0.0.1:18791").await?;
    loop {
        let (stream, _) = listener.accept().await?;
        let _ = timeout(Duration::from_secs(2), serve(stream, &host, &placement)).await;
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn fixed_https_get_only() {
        let nonce = "a".repeat(32);
        let raw = format!(
            "GET /{nonce} HTTP/1.1\r\nHost: lab.example\r\nX-Forwarded-Proto: https\r\n\r\n"
        );
        assert_eq!(challenge(raw.as_bytes(), "lab.example").unwrap(), nonce);
        for bad in [
            raw.replace("GET", "POST"),
            raw.replace("https", "http"),
            raw.replace("lab.example", "wrong.example"),
            raw.replace("Host:", "Host: lab.example\r\nHost:"),
            raw.replace(&nonce, "status"),
            raw.replace(&nonce, "metrics"),
            raw.replace(&nonce, "catalog"),
            raw.replace(&nonce, "health"),
            raw.replace(&nonce, &format!("{nonce}?q=1")),
            raw.replace("Host:", "Transfer-Encoding: chunked\r\nHost:"),
            raw.replace("Host:", "Content-Length: 1\r\nHost:"),
            format!("{raw}body"),
        ] {
            assert!(challenge(bad.as_bytes(), "lab.example").is_err());
        }
    }
}
