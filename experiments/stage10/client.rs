//! The trusted client owns the one-way handoff. The reader inherits no socket.
use super::*;
use std::{
    io::Write,
    os::unix::fs::{FileTypeExt, OpenOptionsExt},
    process::{Command, Stdio},
};

fn tick() -> Result<u64> {
    let mut t = libc::timespec {
        tv_sec: 0,
        tv_nsec: 0,
    };
    ensure!(unsafe { libc::clock_gettime(libc::CLOCK_BOOTTIME, &mut t) } == 0);
    Ok(t.tv_sec as u64 * 1_000_000_000 + t.tv_nsec as u64)
}

pub struct Cursor {
    generation: u64,
    sequence: u64,
}
impl Cursor {
    pub fn new() -> Result<Self> {
        Ok(Self {
            generation: tick()?,
            sequence: 0,
        })
    }
    pub fn frame(&mut self, attempts: Vec<Value>) -> Result<Value> {
        self.sequence = self
            .sequence
            .checked_add(1)
            .ok_or(anyhow::anyhow!("sequence"))?;
        let frame = json!({
            "schema": "skifflet.catalog.host/v1",
            "scope": ["example.test", "lab", "fixtures"],
            "host": "local",
            "generation": self.generation,
            "sequence": self.sequence,
            "observed_ns": tick()?,
            "kind": "snapshot",
            "coverage": "complete",
            "attempts": attempts
        });
        ensure!(serde_json::to_vec(&frame)?.len() < 4096);
        Ok(frame)
    }
}

pub fn handles(args: &[String]) -> bool {
    matches!(
        args.first().map(String::as_str),
        Some("catalog" | "services" | "instances" | "dependencies" | "consumers" | "impact")
    )
}

fn offer(data: &[u8]) -> Result<&'static str> {
    // Never wait for reader presence or capacity. Linux PIPE_BUF is 4096.
    let f = fs::OpenOptions::new()
        .write(true)
        .custom_flags(libc::O_NONBLOCK | libc::O_NOFOLLOW)
        .open(Path::new(BASE).join("outbox"));
    let mut f = match f {
        Err(e) if e.raw_os_error() == Some(libc::ENXIO) => return Ok("disconnected"),
        other => other?,
    };
    let m = f.metadata()?;
    ensure!(m.file_type().is_fifo() && m.uid() == 0 && m.mode() & 0o077 == 0 && data.len() <= 4096);
    match f.write(data) {
        Ok(n) if n == data.len() => Ok("accepted"),
        Err(e) if e.kind() == std::io::ErrorKind::WouldBlock => Ok("full"),
        Err(e) if e.kind() == std::io::ErrorKind::BrokenPipe => Ok("disconnected"),
        _ => anyhow::bail!("atomic offer failed"),
    }
}

pub fn query(
    args: Vec<String>,
    json_output: bool,
    snapshot: impl FnOnce() -> Result<Value>,
) -> Result<()> {
    ensure!(unsafe { libc::geteuid() } == 0, "local operator required");
    let stream = args == ["catalog", "read"];
    let offline = args.iter().any(|s| s == "--scenario");
    let mut data = if stream || offline {
        Vec::new()
    } else {
        serde_json::to_vec(&snapshot()?)?
    };
    if !data.is_empty() {
        data.push(b'\n');
    }
    if args == ["catalog", "publish"] {
        let state = offer(&data)?;
        println!("{}", json!({"delivery":state}));
        return Ok(());
    }
    if args == ["catalog", "export"] {
        std::io::stdout().write_all(&data)?;
        return Ok(());
    }
    ensure!(
        args.len() <= 8
            && args.iter().all(|a| !a.is_empty()
                && a.len() <= 40
                && a.bytes()
                    .all(|b| b.is_ascii_alphanumeric() || b"_-".contains(&b)))
    );
    let mut cmd = Command::new("/usr/bin/systemd-run");
    cmd.args([
        "--quiet",
        "--wait",
        "--pipe",
        "--collect",
        "--service-type=exec",
    ]);
    for property in [
        "DynamicUser=yes",
        "NoNewPrivileges=yes",
        "ProtectSystem=strict",
        "ProtectHome=yes",
        "PrivateDevices=yes",
        "ProtectProc=invisible",
        "PrivateNetwork=yes",
        "PrivateTmp=yes",
        "CapabilityBoundingSet=",
        "InaccessiblePaths=-/var/lib/skifflet-stage10 -/var/lib/skifflet-stage9 -/run/skifflet-stage10 -/var/lib/skifflet-alpha1 -/run/skifflet-alpha1 /run/systemd/private -/run/dbus",
        "SystemCallFilter=~@network-io",
        "SystemCallErrorNumber=EPERM",
        "MemoryMax=48M",
        "CPUQuota=25%",
        "TasksMax=4",
        "RuntimeMaxSec=120s",
        "LimitCORE=0",
        "LimitFSIZE=128K",
    ] {
        cmd.args(["-p", property]);
    }
    cmd.args(["/usr/bin/python3", "-IB"])
        .arg(Path::new(BIN).with_file_name("reader.py"))
        .arg("--isolated")
        .args(args);
    if json_output {
        cmd.arg("--json");
    }
    if !stream {
        cmd.stdin(Stdio::piped());
    }
    let mut child = cmd.spawn()?;
    if let Some(mut input) = child.stdin.take() {
        input.write_all(&data)?;
    }
    ensure!(child.wait()?.success(), "reader rejected query");
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn frames_are_ordered_and_bounded() -> Result<()> {
        let mut cursor = Cursor::new()?;
        let first = cursor.frame(Vec::new())?;
        assert_eq!(first["schema"], "skifflet.catalog.host/v1");
        assert_eq!(first["sequence"], 1);
        assert!(cursor.frame(vec![json!("x".repeat(4096))]).is_err());
        let after = cursor.frame(Vec::new())?;
        assert_eq!(after["generation"], first["generation"]);
        assert_eq!(after["sequence"], 3);
        Ok(())
    }

    #[test]
    fn reader_cannot_route_control_verbs() {
        for verb in [
            "run",
            "stop",
            "rm",
            "controller",
            "expire",
            "post",
            "cleanup",
        ] {
            assert!(!handles(&[verb.into()]));
        }
    }
}
