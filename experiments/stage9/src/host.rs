use super::*;
use crate::engine::Intent;
use std::{collections::BTreeMap, io::Write, os::unix::fs::PermissionsExt, process::Command};

pub type Fields = BTreeMap<String, String>;
pub fn fields(body: &str) -> Result<Fields> {
    let mut f = Fields::new();
    for line in body.lines() {
        let (k, v) = line
            .split_once('=')
            .ok_or(anyhow::anyhow!("invalid evidence"))?;
        ensure!(f.insert(k.into(), v.into()).is_none());
    }
    Ok(f)
}

fn invoke(binary: &str) -> Command {
    let mut cmd = Command::new("/usr/bin/timeout");
    cmd.args(["-k", "1", "2", binary]);
    cmd
}
fn output(cmd: &mut Command) -> Result<String> {
    let out = cmd.output()?;
    ensure!(
        out.status.success(),
        "host operation failed {:?} {}",
        cmd,
        String::from_utf8_lossy(&out.stderr)
    );
    Ok(String::from_utf8(out.stdout)?.trim().into())
}
pub fn publish(dir: &Path, name: &str, data: &str) -> Result<()> {
    let tmp = dir.join(format!(".{name}.{}", std::process::id()));
    let mut f = fs::File::create_new(&tmp)?;
    f.write_all(data.as_bytes())?;
    f.sync_all()?;
    fs::hard_link(&tmp, dir.join(name))?;
    fs::remove_file(tmp)?;
    fs::File::open(dir)?.sync_all()?;
    Ok(())
}

pub fn launch(i: &Intent) -> Result<()> {
    let d = i.dir();
    fs::create_dir(&d)?;
    fs::File::open(BASE)?.sync_all()?;
    publish(&d, "intent", &serde_json::to_string(i)?)?;
    publish(&d, "traced", "integrated")?;
    if profile::TRIAL_FAULTS && Path::new(BASE).join("hold-next").try_exists()? {
        fs::rename(Path::new(BASE).join("hold-next"), d.join("hold"))?;
    }
    let bundle = d.join("bundle");
    let root = bundle.join("rootfs");
    i.prepare_root(&root)?;
    publish(&bundle, "config.json", &i.config())?;
    fs::set_permissions(
        bundle.join("config.json"),
        fs::Permissions::from_mode(0o444),
    )?;
    for p in [&root, &bundle] {
        fs::set_permissions(p, fs::Permissions::from_mode(0o555))?;
        fs::File::open(p)?.sync_all()?;
    }
    fs::create_dir(d.join("runtime"))?;
    fs::File::open(&d)?.sync_all()?;
    let mut c = invoke("systemd-run");
    c.args([
        "--quiet",
        "--no-block",
        "--unit",
        &i.unit(),
        "--slice=skifflet.slice",
    ])
    .arg(format!("--working-directory={}", d.display()));
    for (k, v) in i.env() {
        c.arg("-E").arg(format!("{k}={v}"));
    }
    for prop in [
        "Type=notify",
        "NotifyAccess=main",
        "Restart=no",
        "KillMode=mixed",
        "OOMPolicy=continue",
        "TimeoutStartSec=15s",
        "TimeoutStopSec=1200ms",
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
        &format!("ReadWritePaths=/sys/fs/cgroup/skifflet.slice/{}", i.unit()),
        &format!("ExecStop={BIN} stop"),
        &format!("ExecStopPost={BIN} post"),
    ] {
        c.args(["-p", prop]);
    }
    #[cfg(feature = "network")]
    if i.service || i.managed_compose() {
        // Reverse shutdown order: record intent, stop workloads, stop controller.
        c.args([
            "-p",
            "After=skifflet-v0380.service",
            "-p",
            "Before=skifflet-v0380-drain.service",
        ]);
    }
    #[cfg(feature = "network")]
    if i.terminal_job {
        c.args(["-p", "RuntimeMaxSec=60s"]);
    } else if i.terminal.is_some() {
        c.args(["-p", "RuntimeMaxSec=600s"]);
    } else if i.capture && !i.service {
        c.args(["-p", "RuntimeMaxSec=12s"]);
    }
    output(c.arg(BIN))?;
    Ok(())
}

fn now() -> u64 {
    let mut t = libc::timespec {
        tv_sec: 0,
        tv_nsec: 0,
    };
    assert_eq!(
        unsafe { libc::clock_gettime(libc::CLOCK_MONOTONIC, &mut t) },
        0
    );
    t.tv_sec as u64 * 1_000_000 + t.tv_nsec as u64 / 1000
}

// Arm the independent stage 8 guard before the launcher can hand off init.
pub fn arm(i: &Intent, created: &str) -> Result<()> {
    let d = i.dir();
    let leaf = Path::new("/sys/fs/cgroup/skifflet.slice")
        .join(i.unit())
        .join("workload");
    let mut readings = Fields::new();
    #[cfg(feature = "network")]
    let controls = i.options.controls();
    #[cfg(not(feature = "network"))]
    let controls = [
        ("pids.max", "32".to_owned()),
        ("memory.max", "67108864".to_owned()),
        ("cpu.max", "50000 100000".to_owned()),
    ];
    for (name, want) in controls {
        let value = fs::read_to_string(leaf.join(name))?;
        ensure!(value.trim() == want);
        readings.insert(name.into(), want);
    }
    publish(&d, "verified-limits", &serde_json::to_string(&readings)?)?;
    let name = format!("s8d{}", i.id);
    let start = now();
    let mut c = invoke("systemd-run");
    c.args([
        "--quiet",
        "--collect",
        "--unit",
        &name,
        "--on-active=3s",
        "--timer-property=AccuracySec=1ms",
        "--timer-property=RemainAfterElapse=no",
    ])
    .arg(format!("--working-directory={}", d.display()));
    for prop in [
        "Type=oneshot",
        "Restart=on-failure",
        "RestartSec=50ms",
        "StartLimitBurst=2",
        "StartLimitIntervalSec=30s",
        "TimeoutStartSec=2s",
        "TimeoutStopSec=1s",
        "TasksMax=16",
        "MemoryMax=32M",
        "LimitCORE=0",
    ] {
        c.args(["-p", prop]);
    }
    for (k, v) in i.env() {
        c.arg("-E").arg(format!("{k}={v}"));
    }
    output(c.args([BIN, "expire"]))?;
    let timer = format!("{name}.timer");
    let state = fields(&output(invoke("systemctl").args([
        "show",
        &timer,
        "-p",
        "ActiveState,SubState,Triggers",
    ]))?)?;
    ensure!(
        state.get("ActiveState").is_some_and(|s| s == "active")
            && state.get("SubState").is_some_and(|s| s == "waiting")
            && state.get("Triggers") == Some(&format!("{name}.service"))
    );
    let value = output(invoke("busctl").args([
        "get-property",
        "org.freedesktop.systemd1",
        &format!("/org/freedesktop/systemd1/unit/{name}_2etimer"),
        "org.freedesktop.systemd1.Timer",
        "NextElapseUSecMonotonic",
    ]))?;
    let deadline: u64 = value
        .strip_prefix("t ")
        .ok_or(anyhow::anyhow!("timer"))?
        .parse()?;
    ensure!(deadline >= start + 3_000_000 && deadline <= now() + 3_000_000 && deadline > now());
    publish(
        &d,
        "armed",
        &format!("{created}timer={timer}\ndeadline={deadline}\n"),
    )?;
    publish(&d, "checked", "verified")
}

pub fn state(i: &Intent) -> Result<Fields> {
    fields(&output(invoke("systemctl").args(["show",&i.unit(),"-p","LoadState,MainPID,ActiveState,ControlGroup,InvocationID,NotifyAccess,Restart,RuntimeMaxUSec"]))?)
}
pub fn absent(i: &Intent) -> Result<bool> {
    Ok(!Path::new("/sys/fs/cgroup/skifflet.slice")
        .join(i.unit())
        .try_exists()?
        && state(i)?.get("LoadState").is_some_and(|s| s == "not-found"))
}
pub fn stop(i: &Intent, manager: &str) -> Result<()> {
    ensure!(state(i)?.get("InvocationID").is_some_and(|s| s == manager));
    output(invoke("systemctl").args(["--no-block", "stop", &i.unit()]))?;
    Ok(())
}
pub fn helper(i: &Intent, manager: &str, role: &str) -> Result<()> {
    output(
        invoke(BIN)
            .arg(role)
            .current_dir(i.dir())
            .envs(i.env())
            .env("INVOCATION_ID", manager),
    )?;
    Ok(())
}

pub fn live(i: &Intent, child: &Fields, waiting: bool) -> Result<()> {
    let pid = child["pid"].parse::<i32>()?;
    ensure!(pid > 1);
    let proc = PathBuf::from(format!("/proc/{pid}"));
    let cg = format!("/skifflet.slice/{}", i.unit());
    #[cfg(feature = "network")]
    let unit = crate::manager::snapshot(&i.unit()).or_else(|_| state(i))?;
    #[cfg(not(feature = "network"))]
    let unit = state(i)?;
    let stat = fs::read_to_string(proc.join("stat"))?;
    let parts: Vec<_> = stat
        .rsplit_once(") ")
        .ok_or(anyhow::anyhow!("stat"))?
        .1
        .split_whitespace()
        .collect();
    ensure!(
        parts.len() > 19
            && parts[1] == "1"
            && parts[19] == child["start"]
            && fs::read_to_string(proc.join("cgroup"))?.trim() == format!("0::{cg}/workload")
    );
    let runtime = "infinity";
    #[cfg(feature = "network")]
    let runtime = if i.terminal_job {
        "1min"
    } else if i.terminal.is_some() {
        "10min"
    } else if i.capture && !i.service {
        "12s"
    } else {
        runtime
    };
    for (key, want) in [
        ("MainPID", child["pid"].as_str()),
        ("ControlGroup", &cg),
        ("ActiveState", "active"),
        ("InvocationID", &child["manager"]),
        ("NotifyAccess", "none"),
        ("Restart", "no"),
        ("RuntimeMaxUSec", runtime),
    ] {
        ensure!(
            unit.get(key).is_some_and(|s| s == want),
            "manager mismatch {key}"
        );
    }
    if !waiting {
        let a = proc.join("exe").metadata()?;
        let b = i
            .dir()
            .join("bundle/rootfs")
            .join(i.executable())
            .metadata()?;
        let matches = (a.dev(), a.ino()) == (b.dev(), b.ino());
        #[cfg(feature = "network")]
        let matches = matches
            || i.handoff().is_some_and(|next| {
                i.dir()
                    .join("bundle/rootfs")
                    .join(next)
                    .metadata()
                    .is_ok_and(|m| (a.dev(), a.ino()) == (m.dev(), m.ino()))
            });
        ensure!(matches, "unexpected application inode");
    }
    Ok(())
}

pub fn logs(i: &Intent, manager: &str) -> Result<Value> {
    ensure!(token(manager));
    let out = output(invoke("journalctl").args([
        "--no-pager",
        "--quiet",
        "-o",
        "cat",
        "-n",
        "64",
        &format!("_SYSTEMD_INVOCATION_ID={manager}"),
        &format!("_SYSTEMD_UNIT={}", i.unit()),
    ]))?;
    let lines: Vec<_> = out
        .lines()
        .filter(|s| profile::log_line(s))
        .take(64)
        .collect();
    let coverage = if lines.is_empty() {
        "missing"
    } else if lines.iter().any(|s| s.ends_with(" out 1")) {
        "from-first-marker"
    } else {
        "partial"
    };
    Ok(json!({"outcome":"ok","invocation":i.id,"lines":lines,"coverage":coverage}))
}
