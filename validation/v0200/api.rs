//! Standalone synthetic invoice service. No application logic in the engine.
use std::{
    io::{self, BufRead, BufReader, Read, Write},
    net::{TcpListener, TcpStream},
    process::{Command, Stdio},
    time::Duration,
};

fn sql(query: &str) -> Option<u64> {
    query_with_file(query, "/run/secrets/pgpass")
}

fn query_with_file(query: &str, passfile: &str) -> Option<u64> {
    let output = Command::new("/usr/local/bin/psql")
        .args([
            "-XAtqw",
            "-h",
            "db",
            "-U",
            "postgres",
            "-d",
            "postgres",
            "-v",
            "ON_ERROR_STOP=1",
            "-c",
            query,
        ])
        .env_clear()
        .env("PGPASSFILE", passfile)
        .env("PGCONNECT_TIMEOUT", "2")
        .env("PGOPTIONS", "-c statement_timeout=2000")
        .stdin(Stdio::null())
        .stderr(Stdio::null())
        .output()
        .ok()?;
    if !output.status.success() {
        return None;
    }
    std::str::from_utf8(&output.stdout)
        .ok()?
        .trim()
        .parse()
        .ok()
}

fn cache(server: &str, request: &str) -> io::Result<String> {
    let mut stream = TcpStream::connect((server, 6379))?;
    let deadline = Some(Duration::from_secs(1));
    stream.set_read_timeout(deadline)?;
    stream.set_write_timeout(deadline)?;
    write!(stream, "{request}\r\n")?;
    let mut lines = BufReader::new(stream.take(256)).lines();
    let result = lines.next().ok_or(io::ErrorKind::UnexpectedEof)??;
    if result.starts_with('$') && result != "$-1" {
        return lines.next().ok_or(io::ErrorKind::UnexpectedEof)?;
    }
    Ok(result)
}

fn serve(mut stream: TcpStream, site: &str) -> io::Result<()> {
    stream.set_read_timeout(Some(Duration::from_secs(1)))?;
    stream.set_write_timeout(Some(Duration::from_secs(1)))?;
    let mut reader = BufReader::new((&stream).take(2048));
    let mut request = String::new();
    reader.read_line(&mut request)?;
    let mut line = String::new();
    loop {
        line.clear();
        if reader.read_line(&mut line)? == 0 {
            return Ok(());
        }
        if line == "\r\n" {
            break;
        }
        let field = line.to_ascii_lowercase();
        if field.starts_with("transfer-encoding:")
            || (field.starts_with("content-length:") && field.trim() != "content-length: 0")
        {
            return Ok(());
        }
    }
    let request = request.trim_end().split_once(" HTTP/").map(|v| v.0);
    let mut hit = false;
    let result = match request {
        Some("GET /health") if site != "unready" && cache("cache", "PING")? == "+PONG" => {
            sql("SELECT 1")
        }
        Some("POST /invoices") => {
            cache("cache", "DEL invoices")?;
            sql("INSERT INTO invoices (cents) VALUES (100) RETURNING id")
        }
        Some("GET /invoices") => {
            if let Ok(total) = cache("cache", "GET invoices")?.parse::<u64>() {
                hit = true;
                Some(total)
            } else {
                let total = sql("SELECT COALESCE(sum(cents),0) FROM invoices");
                if let Some(value) = total {
                    cache("cache", &format!("SET invoices {value} EX 60"))?;
                }
                total
            }
        }
        _ => {
            stream.write_all(b"HTTP/1.0 404 Not Found\r\nContent-Length: 0\r\n\r\n")?;
            return Ok(());
        }
    };
    let (status, body) = match result {
        Some(n) => (
            "200 OK",
            format!(r#"{{"site":"{site}","value":{n},"hit":{hit}}}"#),
        ),
        None => ("503 Unavailable", "{}".into()),
    };
    write!(stream,"HTTP/1.0 {status}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",body.len())
}

fn main() -> io::Result<()> {
    if std::env::args().nth(1).as_deref() == Some("ping") {
        assert_eq!(cache("127.0.0.1", "PING")?, "+PONG");
        return Ok(());
    }
    let site = std::env::var("SITE_NAME").expect("public site name");
    assert!(site
        .bytes()
        .all(|b| b.is_ascii_alphanumeric() || b"._-".contains(&b)));
    assert!(!std::path::Path::new("/run/secrets/password").exists());
    // Verify the private TCP route needs credentials before accepting writes.
    assert_eq!(sql("SELECT 1"), Some(1));
    assert_eq!(query_with_file("SELECT 1", "/run/secrets/missing"), None);
    assert_eq!(sql("CREATE TABLE IF NOT EXISTS invoices(id serial PRIMARY KEY, cents int NOT NULL); SELECT 1"),Some(1));
    for stream in TcpListener::bind("0.0.0.0:8080")?.incoming() {
        let _ = serve(stream?, &site);
    }
    Ok(())
}
