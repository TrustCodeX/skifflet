//! Separate Linux observation and lifecycle profiles. No Docker socket fallback and no native operator connection.
mod jobs;
mod lifecycle;
mod list;
mod resources;
mod stream;
use stream::Mode;

use anyhow::{ensure, Context, Result};
use serde_json::json;
use skifflet_client::{
    self as api,
    inventory::{Snapshot, MAX, UID},
};
use std::{
    fs,
    io::{Read, Write},
    os::unix::{
        fs::{FileTypeExt, MetadataExt, PermissionsExt},
        net::{UnixListener, UnixStream},
    },
    path::Path,
    time::{Duration, Instant},
};

const SOCKET: &str = "/run/skifflet-v0380-docker/api.sock";
const VERSION: &str = "1.56";

fn snapshot() -> Result<Snapshot> {
    let mut stream = UnixStream::connect(api::inventory::SOCKET)?;
    api::authenticate(&stream)?;
    api::receive(&mut stream, MAX, Instant::now() + Duration::from_secs(2))
}

struct Reply(u16, String, Mode);
fn json_reply(data: serde_json::Value) -> Reply {
    Reply(200, data.to_string(), Mode::Fixed)
}
fn error(status: u16, message: &str) -> Reply {
    Reply(status, json!({"message":message}).to_string(), Mode::Fixed)
}

fn route(method: &str, target: &str, read: impl FnOnce() -> Result<Snapshot>) -> Reply {
    if !matches!(method, "GET" | "HEAD") {
        return error(405, "read-only inventory");
    }
    let (path, query) = target.split_once('?').unwrap_or((target, ""));
    let path = if let Some(rest) = path
        .strip_prefix("/v")
        .filter(|s| s.starts_with(|c: char| c.is_ascii_digit()))
    {
        let Some((v, _)) = rest.split_once('/') else {
            return error(400, "missing route");
        };
        if v != VERSION {
            return error(400, "only API 1.56 is supported");
        }
        &rest[v.len()..]
    } else {
        path
    };
    if path == "/_ping" && query.is_empty() {
        return Reply(200, "OK".into(), Mode::Fixed);
    }
    if method != "GET" {
        return error(405, "HEAD requires /_ping");
    }
    match path {
        "/version" if query.is_empty() => Reply(
            200,
            json!({
                "Version":env!("CARGO_PKG_VERSION"),"ApiVersion":VERSION,"MinAPIVersion":VERSION,
                "Os":"linux","Arch":"amd64","Platform":{"Name":"Skifflet inventory preview"}
            })
            .to_string(),
            Mode::Fixed,
        ),
        "/containers/json" => {
            let Ok(options) = list::Options::parse(query) else {
                return error(
                    400,
                    "unsupported list options (size accounting is unavailable)",
                );
            };
            match read() {
                Ok(view) => json_reply(options.render(view)),
                Err(_) => error(503, "inventory unavailable"),
            }
        }
        _ => resources::route(path, query, read),
    }
}

// Single message only. No body, transfer coding, connection reuse or request logging.
fn handle(request: &[u8], uid: u32, read: impl FnOnce() -> Result<Snapshot>) -> Reply {
    let bad = || error(400, "invalid HTTP request");
    if !request.is_ascii() {
        return bad();
    }
    let Ok(text) = std::str::from_utf8(request) else {
        return bad();
    };
    let Some(head) = text.strip_suffix("\r\n\r\n") else {
        return bad();
    };
    let mut lines = head.split("\r\n");
    let mut start = lines.next().unwrap_or_default().split(' ');
    let (Some(method), Some(target), Some("HTTP/1.1"), None) =
        (start.next(), start.next(), start.next(), start.next())
    else {
        return bad();
    };
    if !target.starts_with('/') || target.bytes().any(|b| b.is_ascii_control()) {
        return bad();
    }
    let mut host = false;
    let mut length = false;
    for line in lines {
        let Some((name, value)) = line.split_once(':') else {
            return bad();
        };
        if name.is_empty()
            || !name.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'-')
            || value.bytes().any(|b| b.is_ascii_control())
        {
            return bad();
        }
        match name.to_ascii_lowercase().as_str() {
            "host" if !host && !value.trim().is_empty() => host = true,
            "content-length" if !length && value.trim() == "0" => length = true,
            "host" | "content-length" | "transfer-encoding" | "upgrade" | "expect" => return bad(),
            "authorization" | "proxy-authorization" | "x-registry-auth" | "x-registry-config" => {
                return error(403, "credentials not accepted")
            }
            _ => {}
        }
    }
    if !host {
        return bad();
    }
    if uid == api::control::UID && !matches!(target, "/_ping" | "/version") {
        return lifecycle::dispatch(method, target);
    }
    route(method, target, read)
}

fn serve(mut s: UnixStream, uid: u32, client: u32) -> Result<()> {
    if uid == api::jobs::UID {
        let pid = api::client_pid(&s, client)?;
        return jobs::serve(s, pid);
    }
    api::require_uid(&s, uid)?;
    let mut buf = [0; 8192];
    let mut used = 0;
    let until = Instant::now() + Duration::from_secs(2);
    let Reply(status, body, mode) = loop {
        s.set_read_timeout(Some(until.saturating_duration_since(Instant::now())))?;
        let n = s.read(&mut buf[used..])?;
        ensure!(n > 0);
        used += n;
        if buf[..used].windows(4).any(|q| q == b"\r\n\r\n") {
            break handle(&buf[..used], uid, snapshot);
        }
        if used == buf.len() {
            break error(431, "headers too large");
        }
    };
    let reason = match status {
        200 => "OK",
        204 => "No Content",
        304 => "Not Modified",
        400 => "Bad Request",
        403 => "Forbidden",
        404 => "Not Found",
        405 => "Method Not Allowed",
        409 => "Conflict",
        431 => "Request Header Fields Too Large",
        _ => "Service Unavailable",
    };
    let kind = if matches!(mode, Mode::Logs) {
        "application/vnd.docker.multiplexed-stream"
    } else if body == "OK" {
        "text/plain"
    } else {
        "application/json"
    };
    s.set_write_timeout(Some(Duration::from_secs(1)))?;
    let length = if matches!(status, 204 | 304) {
        String::new()
    } else if matches!(mode, Mode::Fixed | Mode::Logs) {
        format!("Content-Length: {}\r\n", body.len())
    } else {
        String::new()
    };
    let headers=format!("HTTP/1.1 {status} {reason}\r\nApi-Version: {VERSION}\r\nOstype: linux\r\nContent-Type: {kind}\r\n{length}Connection: close\r\n\r\n");
    s.write_all(headers.as_bytes())?;
    if !buf.starts_with(b"HEAD ") {
        s.write_all(body.as_bytes())?;
        stream::run(s, mode)?;
    }
    Ok(())
}

// Keep an exclusive lock on the private directory for the entire binding.
// Only a stale socket owned by this reader can be retired.
fn bind(path: &Path) -> Result<(fs::File, UnixListener)> {
    let dir = fs::File::open(path.parent().context("socket parent")?)?;
    dir.try_lock()?;
    if let Ok(old) = path.symlink_metadata() {
        ensure!(old.file_type().is_socket() && old.uid() == unsafe { libc::geteuid() });
        ensure!(
            matches!(UnixStream::connect(path),Err(ref e) if e.kind()==std::io::ErrorKind::ConnectionRefused),
            "socket still in use"
        );
        let current = path.symlink_metadata()?;
        ensure!(old.dev() == current.dev() && old.ino() == current.ino());
        fs::remove_file(path)?;
    }
    Ok((dir, UnixListener::bind(path)?))
}

fn main() -> Result<()> {
    let args: Vec<_> = std::env::args_os().skip(1).collect();
    let (uid, socket) = match args.as_slice() {
        [] => (UID, SOCKET),
        [flag] if flag == "--control" => (api::control::UID, "/run/skifflet-v0380-writer/api.sock"),
        [flag] if flag == "--jobs" => (api::jobs::UID, "/run/skifflet-v0380-standalone/api.sock"),
        _ => anyhow::bail!("expected no arguments, --jobs or --control"),
    };
    ensure!(unsafe { libc::geteuid() } == uid);
    let path = Path::new(socket);
    let dir = path.parent().unwrap().symlink_metadata()?;
    ensure!(dir.is_dir() && dir.uid() == uid);
    let (client, mode) = if uid == api::jobs::UID {
        let client: u32 = std::env::var("SKIFFLET_CLIENT_UID")?.parse()?;
        ensure!((1000..60000).contains(&client));
        ensure!(dir.gid() == unsafe { libc::getegid() } && dir.gid() != 0);
        ensure!(dir.mode() & 0o7777 == 0o710);
        (client, 0o660)
    } else {
        ensure!(dir.mode() & 0o7777 == 0o700);
        (uid, 0o600)
    };
    unsafe {
        libc::umask(0o077);
    }
    let (_lock, listener) = bind(path)?;
    fs::set_permissions(path, fs::Permissions::from_mode(mode))?;
    for s in listener.incoming() {
        use std::sync::atomic::{AtomicUsize, Ordering};
        static WORKERS: AtomicUsize = AtomicUsize::new(0);
        struct Slot;
        impl Drop for Slot {
            fn drop(&mut self) {
                WORKERS.fetch_sub(1, Ordering::Release);
            }
        }
        let s = s?;
        if WORKERS
            .try_update(Ordering::Acquire, Ordering::Relaxed, |n| {
                (n < 8).then_some(n + 1)
            })
            .is_err()
        {
            continue;
        }
        let slot = Slot;
        let _ = std::thread::Builder::new()
            .stack_size(512 * 1024)
            .spawn(move || {
                let _slot = slot;
                let _ = serve(s, uid, client);
            });
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn bind_preserves_active_and_unrelated_entries() -> Result<()> {
        let tmp = std::env::temp_dir().join(format!("skifflet-reader-{}", std::process::id()));
        fs::create_dir(&tmp)?;
        let path = tmp.join("api.sock");
        let live = UnixListener::bind(&path)?;
        let ino = path.symlink_metadata()?.ino();
        assert!(bind(&path).is_err());
        assert_eq!(path.symlink_metadata()?.ino(), ino);
        drop(live);
        let active = bind(&path)?;
        assert!(bind(&path).is_err());
        drop(active);
        fs::remove_file(&path)?;
        fs::write(&path, b"keep")?;
        assert!(bind(&path).is_err());
        assert_eq!(fs::read(&path)?, b"keep");
        fs::remove_file(path)?;
        fs::remove_dir(tmp)?;
        Ok(())
    }

    #[test]
    fn no_read_for_rejected_requests() {
        for (line, status) in [
            ("POST /v1.56/containers/create", 405),
            ("GET /v1.55/containers/json", 400),
            ("GET /v1.57/containers/json", 400),
            ("GET /version?bad=1", 404),
            ("GET /v1.56/events", 404),
            ("GET /containers/json?size=1", 400),
            ("GET /_ping", 200),
            ("HEAD /_ping", 200),
            ("GET /version", 200),
        ] {
            let req = format!("{line} HTTP/1.1\r\nHost: local\r\n\r\n");
            assert_eq!(handle(req.as_bytes(), UID, || panic!()).0, status);
        }
    }
    #[test]
    fn ambiguous_framing_and_credentials() {
        for h in [
            "Content-Length: 1",
            "Transfer-Encoding: chunked",
            "Host: other",
            " Authorization: x",
            "X-Registry-Auth: x",
            "Authorization: Bearer test",
            "Content-Length: 0\r\nContent-Length: 0",
        ] {
            let req = format!("GET /containers/json HTTP/1.1\r\nHost: d\r\n{h}\r\n\r\n");
            assert!(matches!(
                handle(req.as_bytes(), UID, || panic!()).0,
                400 | 403
            ));
        }
    }
    #[test]
    fn unavailable_is_not_empty() {
        let r = route("GET", "/v1.56/containers/json", || {
            anyhow::bail!("private failure")
        });
        assert_eq!(r.0, 503);
        assert!(!r.1.contains("private"));
    }
}
