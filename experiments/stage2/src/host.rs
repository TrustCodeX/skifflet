//! The system manager owns the unit. A signal only prompts a fresh observation.
use crate::store::{Binding, Intent};
use anyhow::{bail, ensure, Result};
use std::{
    collections::BTreeMap,
    fs::{self, File},
    os::fd::{AsRawFd, FromRawFd},
    os::unix::fs::MetadataExt,
    path::Path,
    process::Command,
    sync::mpsc::{self, Receiver},
    thread,
    time::{Duration, Instant},
};
use zbus::{
    blocking::{Connection, MessageIterator},
    MatchRule,
};

pub const LAUNCHER: &str = "/opt/skifflet-stage1/skifflet-stage1";
pub const FIXTURE: &str = "/opt/skifflet-stage2/fixture";
const MANAGER: &str = "org.freedesktop.systemd1";
type Fields = BTreeMap<String, String>;

pub fn subscribe(id: &str) -> Result<Receiver<()>> {
    let bus = Connection::system()?;
    let path = format!("/org/freedesktop/systemd1/unit/skifflet_2d{id}_2eservice");
    let rule = MatchRule::builder()
        .msg_type(zbus::message::Type::Signal)
        .sender(MANAGER)?
        .path(path)?
        .interface("org.freedesktop.DBus.Properties")?
        .member("PropertiesChanged")?
        .build();
    let events = MessageIterator::for_match_rule(rule, &bus, Some(32))?;
    let (tx, rx) = mpsc::sync_channel(1);
    thread::spawn(move || {
        for event in events {
            if event.is_err() {
                break;
            }
            // Multiple notifications can be reconciled against one current snapshot.
            let _ = tx.try_send(());
        }
    });
    bus.call_method(
        Some(MANAGER),
        "/org/freedesktop/systemd1",
        Some("org.freedesktop.systemd1.Manager"),
        "Subscribe",
        &(),
    )?;
    Ok(rx)
}

fn systemctl(args: &[&str]) -> Result<String> {
    let result = Command::new("/usr/bin/systemctl").args(args).output()?;
    ensure!(result.status.success(), "manager query failed");
    Ok(String::from_utf8(result.stdout)?.trim().to_owned())
}

pub fn enumerate(expected: Option<&str>) -> Result<()> {
    let rows = systemctl(&[
        "list-units",
        "--all",
        "--plain",
        "--no-legend",
        "--no-pager",
        "skifflet-*.service",
    ])?;
    let names: Vec<_> = rows
        .lines()
        .filter_map(|l| l.split_whitespace().next())
        .collect();
    ensure!(
        names == expected.into_iter().collect::<Vec<_>>(),
        "unexpected workload inventory"
    );
    Ok(())
}

pub fn launch(intent: &Intent) -> Result<()> {
    launch_fixture(intent, "term")
}

pub fn launch_fixture(intent: &Intent, case: &str) -> Result<()> {
    ensure!(
        matches!(case, "term" | "exit0" | "exit42"),
        "unsupported fixture"
    );
    let mut cmd = Command::new("/usr/bin/systemd-run");
    cmd.args([
        "--no-block",
        "--quiet",
        "--unit",
        &intent.unit,
        "--slice=skifflet.slice",
    ])
    .arg(format!(
        "--working-directory={}",
        std::env::current_dir()?.display()
    ))
    .arg("-E")
    .arg(format!("STAGE1_ID={}", intent.invocation))
    .arg("-E")
    .arg(format!("STAGE1_CASE={case}"))
    .arg("-E")
    .arg(format!("STAGE1_FIXTURE={}", intent.fixture))
    .arg("-p")
    .arg(format!(
        "ReadWritePaths=/sys/fs/cgroup/skifflet.slice/{}",
        intent.unit
    ));
    for property in [
        "Type=notify",
        "NotifyAccess=main",
        "Restart=no",
        "KillMode=mixed",
        "TimeoutStartSec=15s",
        "TimeoutStopSec=5s",
        "RuntimeMaxSec=30s",
        "CollectMode=inactive-or-failed",
        "Delegate=cpu memory pids",
        "DelegateSubgroup=launcher",
        "MemoryMax=256M",
        "TasksMax=128",
        "CPUQuota=100%",
        "LimitCORE=0",
        "ReadOnlyPaths=/sys/fs/cgroup",
        "StandardInput=null",
        "StandardOutput=journal",
        "StandardError=journal",
        &format!("ExecStop={LAUNCHER} stop"),
        &format!("ExecStopPost={LAUNCHER} post"),
    ] {
        cmd.args(["-p", property]);
    }
    ensure!(cmd.arg(LAUNCHER).status()?.success(), "ambiguous launch");
    Ok(())
}

fn fields(s: &str) -> Result<Fields> {
    let mut out = Fields::new();
    for line in s.lines() {
        let Some((k, v)) = line.split_once('=') else {
            bail!("malformed evidence")
        };
        ensure!(
            out.insert(k.to_owned(), v.to_owned()).is_none(),
            "duplicate field"
        );
    }
    Ok(out)
}

pub struct Live {
    pub identity: Binding,
    pidfd: File,
}

impl Live {
    pub fn attach(intent: &Intent, new: bool) -> Result<Self> {
        let deadline = Instant::now() + Duration::from_secs(10);
        let wait = || -> Result<()> {
            ensure!(
                new && Instant::now() < deadline && !Path::new("result").try_exists()?,
                "execution unconfirmed"
            );
            thread::sleep(Duration::from_millis(5));
            Ok(())
        };
        while !Path::new("start").try_exists()? {
            wait()?;
        }
        let record = fs::read_to_string("created")?;
        ensure!(
            fs::read_to_string("handoff")? == record && fs::read_to_string("start")? == record,
            "inconsistent launch records"
        );
        let info = fields(&record)?;
        ensure!(
            info["boot"] == intent.boot && info["invocation"] == intent.invocation,
            "wrong attempt"
        );
        let pid: i32 = info["pid"].parse()?;
        ensure!(pid > 1, "invalid pid");
        let fd = unsafe { libc::syscall(libc::SYS_pidfd_open, pid, 0) };
        if fd < 0 {
            return Err(std::io::Error::last_os_error().into());
        }
        // pidfd_open transfers a fresh descriptor to this controller.
        let pidfd = unsafe { File::from_raw_fd(fd as i32) };
        let identity = Binding {
            manager: info["manager"].clone(),
            pid,
            start: info["start"].clone(),
            cgroup: format!("/skifflet.slice/{}/workload", intent.unit),
        };
        let live = Self { identity, pidfd };
        while !live.executed()? {
            wait()?;
        }
        live.verify(intent)?;
        Ok(live)
    }

    fn executed(&self) -> Result<bool> {
        let a = fs::metadata(format!("/proc/{}/exe", self.identity.pid))?;
        let b = fs::metadata(FIXTURE)?;
        Ok((a.dev(), a.ino()) == (b.dev(), b.ino()))
    }

    pub fn verify(&self, intent: &Intent) -> Result<()> {
        let child = &self.identity;
        let unit = &intent.unit;
        let props = fields(&systemctl(&[
            "show",
            "-p",
            "MainPID,ControlGroup,InvocationID,ActiveState,NotifyAccess,Restart,NRestarts",
            unit,
        ])?)?;
        ensure!(
            props["MainPID"] == child.pid.to_string()
                && props["InvocationID"] == child.manager
                && props["ActiveState"] == "active"
                && props["NotifyAccess"] == "none"
                && props["Restart"] == "no"
                && props["NRestarts"] == "0"
                && props["ControlGroup"] == format!("/skifflet.slice/{unit}"),
            "manager mismatch"
        );
        let proc = format!("/proc/{}", child.pid);
        let stat = fs::read_to_string(format!("{proc}/stat"))?;
        let parts: Vec<_> = stat
            .rsplit_once(") ")
            .unwrap()
            .1
            .split_whitespace()
            .collect();
        ensure!(
            parts[1] == "1"
                && parts[19] == child.start
                && fs::read_to_string(format!("{proc}/cgroup"))?.trim()
                    == format!("0::{}", child.cgroup)
                && self.executed()?,
            "process mismatch"
        );
        let mut p = libc::pollfd {
            fd: self.pidfd.as_raw_fd(),
            events: libc::POLLIN,
            revents: 0,
        };
        ensure!(unsafe { libc::poll(&mut p, 1, 0) } == 0, "process exited");
        Ok(())
    }
}
