//! In-container PID 1. The engine alone decides whether to try a new invocation.
use super::{terminate, STOP};
use std::{
    env, fs,
    io::{self, Read, Write},
    net::{Ipv4Addr, TcpStream},
    process::{self, Command},
    sync::atomic::Ordering,
    thread,
    time::{Duration, Instant},
};

fn server(redis: bool) -> io::Result<Command> {
    if redis {
        let mut cmd = Command::new("/usr/local/bin/redis-server");
        let limit = env::var("CACHE_LIMIT").map_err(|_| io::ErrorKind::InvalidInput)?;
        if !matches!(limit.as_str(), "8mb" | "4mb") {
            return Err(io::ErrorKind::InvalidInput.into());
        }
        cmd.args([
            "--bind",
            "127.0.0.1",
            "10.42.0.2",
            "--port",
            "6379",
            "--save",
            "",
            "--appendonly",
            "no",
            "--dir",
            "/tmp",
            "--maxmemory",
            &limit,
            "--maxclients",
            "32",
            "--set-proc-title",
            "no",
            "--daemonize",
            "no",
        ]);
        Ok(cmd)
    } else {
        let greeting = env::var("SITE_NAME").map_err(|_| io::ErrorKind::InvalidInput)?;
        if !matches!(greeting.as_str(), "skifflet" | "preview") {
            return Err(io::ErrorKind::InvalidInput.into());
        }
        fs::write(
            "/tmp/site.conf",
            r#"daemon off;
master_process off;
worker_processes 1;
pid /tmp/nginx.pid;
error_log stderr notice;
env SITE_NAME;
events { worker_connections 32; }
http {
    access_log off;
    client_body_temp_path /tmp/body;
    proxy_temp_path /tmp/proxy;
    fastcgi_temp_path /tmp/fastcgi;
    uwsgi_temp_path /tmp/uwsgi;
    scgi_temp_path /tmp/scgi;
    server {
        listen 8080;
        location = / { return 200 'SITE_VALUE'; }
    }
}
"#
            .replace("SITE_VALUE", &greeting),
        )?;
        let mut cmd = Command::new("/usr/sbin/nginx");
        cmd.args(["-p", "/tmp/", "-e", "stderr", "-c", "/tmp/site.conf"]);
        Ok(cmd)
    }
}

pub fn probe(redis: bool) -> io::Result<()> {
    let limit = Duration::from_millis(200);
    let port = if redis { 6379 } else { 8080 };
    let mut stream = TcpStream::connect_timeout(&(Ipv4Addr::LOCALHOST, port).into(), limit)?;
    stream.set_write_timeout(Some(limit))?;
    stream.set_read_timeout(Some(limit))?;
    if redis {
        stream.write_all(b"*1\r\n$4\r\nPING\r\n")?;
        let mut reply = [0; 7];
        stream.read_exact(&mut reply)?;
        if &reply == b"+PONG\r\n" {
            return Ok(());
        }
    } else {
        stream.write_all(super::REQUEST)?;
        let mut bytes = Vec::new();
        stream.take(512).read_to_end(&mut bytes)?;
        if (bytes.starts_with(b"HTTP/1.0 200 ") || bytes.starts_with(b"HTTP/1.1 200 "))
            && env::var("SITE_NAME")
                .is_ok_and(|site| bytes.ends_with(format!("\r\n\r\n{site}").as_bytes()))
        {
            return Ok(());
        }
    }
    Err(io::ErrorKind::InvalidData.into())
}

fn clock_ms() -> io::Result<i64> {
    let mut ts = libc::timespec {
        tv_sec: 0,
        tv_nsec: 0,
    };
    // SAFETY: ts is writable and valid for the duration of this call.
    if unsafe { libc::clock_gettime(libc::CLOCK_BOOTTIME, &mut ts) } != 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(ts.tv_sec * 1000 + ts.tv_nsec / 1_000_000)
}

pub fn run(redis: bool) -> io::Result<()> {
    // SAFETY: the signal handler only sets an atomic flag.
    if unsafe { libc::signal(libc::SIGTERM, terminate as *const () as libc::sighandler_t) }
        == libc::SIG_ERR
    {
        return Err(io::Error::last_os_error());
    }
    let mut child = server(redis)?.spawn()?;
    let mut next = Instant::now();
    let mut failures = 0u8;
    let mut health = "starting";
    loop {
        if let Some(status) = child.try_wait()? {
            process::exit(status.code().unwrap_or(1));
        }
        if STOP.load(Ordering::Relaxed) {
            // SAFETY: this direct child has not been reaped.
            unsafe {
                libc::kill(child.id() as i32, libc::SIGTERM);
            }
            child.wait()?;
            return Ok(());
        }
        if Instant::now() >= next {
            if probe(redis).is_ok() {
                failures = 0;
                health = "healthy"
            } else {
                failures = failures.saturating_add(1);
                if failures >= 2 {
                    health = "unhealthy"
                }
            }
            println!("skifflet-health {} {health} {failures}", clock_ms()?);
            next = Instant::now() + Duration::from_secs(1);
        }
        thread::sleep(Duration::from_millis(50));
    }
}
