//! Bounded ExecStop observation. Only systemd delivers signals.
use super::{linux::Child, publish, value, Result};
use std::fs;
use std::os::unix::fs::MetadataExt;
use std::path::Path;
use std::time::{Duration, Instant};

fn field<'a>(s: &'a str, key: &str) -> Result<&'a str> {
    s.lines()
        .find_map(|line| line.strip_prefix(key))
        .map(str::trim)
        .ok_or("missing identity field".into())
}

pub fn observe(
    id: &str,
    manager: &str,
    cg: &str,
    executable: &str,
    handoff: Option<&str>,
) -> Result<()> {
    // systemd also runs ExecStop after natural exits. There is no target then.
    if value("MAINPID").is_empty() || !Path::new("handoff").exists() {
        return Ok(());
    }
    let evidence = fs::read_to_string("handoff")?;
    assert_eq!(field(&evidence, "manager=")?, manager);
    assert_eq!(field(&evidence, "invocation=")?, id);
    let pid: i32 = field(&evidence, "pid=")?.parse()?;
    assert_eq!(pid.to_string(), value("MAINPID"));
    let child = match Child::open(pid) {
        Ok(handle) => handle,
        Err(err) if err.raw_os_error() == Some(libc::ESRCH) => return Ok(()),
        Err(err) => return Err(err.into()),
    };
    let proc = Path::new("/proc").join(pid.to_string());
    let expected = fs::metadata(Path::new("bundle/rootfs").join(executable))?;
    let next = handoff
        .map(|p| fs::metadata(Path::new("bundle/rootfs").join(p)))
        .transpose()?;
    let deadline = Instant::now() + Duration::from_secs(1);
    let mut samples = 0;
    let outcome = loop {
        if child.exited(0)? {
            return Ok(());
        }
        if Instant::now() >= deadline {
            break "deadline";
        }
        let stat = fs::read_to_string(proc.join("stat"))?;
        let start = stat
            .rsplit_once(") ")
            .ok_or("bad stat")?
            .1
            .split_whitespace()
            .nth(19);
        assert_eq!(start, Some(field(&evidence, "start=")?));
        assert_eq!(
            fs::read_to_string(proc.join("cgroup"))?.trim(),
            format!("0::{cg}/workload")
        );
        let exe = fs::metadata(proc.join("exe"))?;
        if (exe.dev(), exe.ino()) == (expected.dev(), expected.ino())
            || next
                .as_ref()
                .is_some_and(|m| (exe.dev(), exe.ino()) == (m.dev(), m.ino()))
        {
            let status = fs::read_to_string(proc.join("status"))?;
            let term = 1u64 << (libc::SIGTERM - 1);
            if u64::from_str_radix(field(&status, "SigCgt:")?, 16)? & term != 0 {
                break "caught";
            }
            if u64::from_str_radix(field(&status, "SigIgn:")?, 16)? & term != 0 {
                break "ignored";
            }
        }
        samples += 1;
        if child.exited(1)? {
            return Ok(());
        }
    };
    // No readiness claim on expiry. Return control to the bounded manager stop policy.
    publish(
        "stop",
        &format!("{evidence}disposition={outcome}\nwait_samples={samples}\n"),
    )?;
    Ok(())
}
