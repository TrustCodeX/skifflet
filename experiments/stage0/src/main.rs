//! An instrumented experiment, never a general workload launcher.
#[cfg(not(all(target_os = "linux", target_arch = "x86_64")))]
compile_error!("stage 0 requires Linux x86-64");
mod fixture;
mod linux;
use linux::Child;
use std::fs::File;
use std::io::Write;
use std::path::Path;
use std::time::{Duration, Instant};
use std::{env, fs, io, process, thread};

fn publish(name: &str, body: &str) -> io::Result<()> {
    let tmp = format!(".{name}.tmp");
    let mut f = File::create_new(&tmp)?;
    f.write_all(body.as_bytes())?;
    f.sync_all()?;
    fs::hard_link(&tmp, name)?; // no replacement, even if a writer repeats
    fs::remove_file(tmp)?;
    File::open(".")?.sync_all()
}

fn value(key: &str) -> String {
    env::var(key).unwrap_or_default()
}

fn crash() -> ! {
    unsafe {
        libc::kill(libc::getpid(), libc::SIGKILL);
    }
    process::abort()
}

fn verify_child(child: &Child, cg: &str) -> io::Result<String> {
    let stat = fs::read_to_string(format!("/proc/{}/stat", child.pid))?;
    let fields: Vec<_> = stat
        .rsplit_once(") ")
        .unwrap()
        .1
        .split_whitespace()
        .collect();
    assert_eq!(fields[1], "1");
    let membership = fs::read_to_string(format!("/proc/{}/cgroup", child.pid))?;
    assert_eq!(membership.trim(), format!("0::{cg}/workload"));
    assert!(!child.exited(0)?);
    Ok(fields[19].to_owned())
}

fn verify_manager(unit: &str, manager: &str, pid: i32, cg: &str) -> io::Result<()> {
    let deadline = Instant::now() + Duration::from_secs(2);
    loop {
        let output = process::Command::new("/usr/bin/systemctl")
            .args([
                "show",
                "-p",
                "MainPID,ActiveState,InvocationID,NotifyAccess,ControlGroup",
                unit,
            ])
            .output()?;
        let s = String::from_utf8_lossy(&output.stdout);
        if output.status.success()
            && [
                format!("MainPID={pid}"),
                format!("InvocationID={manager}"),
                format!("ControlGroup={cg}"),
                "ActiveState=active".into(),
                "NotifyAccess=none".into(),
            ]
            .iter()
            .all(|want| s.lines().any(|line| line == want))
        {
            return Ok(());
        }
        if Instant::now() >= deadline {
            return Err(io::Error::other(format!(
                "manager did not confirm handoff: {s}"
            )));
        }
        thread::sleep(Duration::from_millis(10));
    }
}

// An independent host observer may veto a trial. This is a test synchronization point.
fn checkpoint(name: &str) -> io::Result<()> {
    let deadline = Instant::now() + Duration::from_secs(4);
    while !Path::new(name).try_exists()? {
        if Instant::now() >= deadline {
            return Err(io::Error::new(io::ErrorKind::TimedOut, name.to_owned()));
        }
        thread::sleep(Duration::from_millis(2));
    }
    Ok(())
}

fn main() -> io::Result<()> {
    let id = value("STAGE0_ID");
    let manager = value("INVOCATION_ID");
    let case = value("STAGE0_CASE");
    for token in [&id, &manager] {
        assert!(token.len() == 32 && token.bytes().all(|b| b.is_ascii_hexdigit()));
    }
    assert_eq!(
        env::current_dir()?,
        Path::new("/var/lib/skifflet-stage0").join(&id)
    );
    let unit = format!("skifflet-{id}.service");
    let cg = format!("/skifflet.slice/{unit}");
    let own = fs::read_to_string("/proc/self/cgroup")?;
    let boot = fs::read_to_string("/proc/sys/kernel/random/boot_id")?;
    let header = format!("invocation={id}\nmanager={manager}\nboot={}\n", boot.trim());
    if env::args().nth(1).as_deref() == Some("post") {
        return publish(
            "result",
            &format!(
                "{header}writer={}\nresult={}\nkind={}\nstatus={}\n",
                own.trim(),
                value("SERVICE_RESULT"),
                value("EXIT_CODE"),
                value("EXIT_STATUS")
            ),
        );
    }
    assert_eq!(unsafe { libc::getppid() }, 1);
    assert_eq!(own.trim(), format!("0::{cg}/launcher"));
    publish("launcher", &format!("{header}pid={}\n", process::id()))?;
    if case == "before" {
        crash();
    }
    let node = Path::new("/sys/fs/cgroup").join(&cg[1..]);
    assert!(fs::read_to_string(node.join("cgroup.procs"))?.is_empty());
    fs::write(node.join("cgroup.subtree_control"), "+cpu +memory +pids")?;
    let leaf = node.join("workload");
    fs::create_dir(&leaf)?;
    for (name, limit) in [
        ("pids.max", "32"),
        ("memory.max", "67108864"),
        ("cpu.max", "50000 100000"),
    ] {
        fs::write(leaf.join(name), limit)?;
        assert_eq!(fs::read_to_string(leaf.join(name))?.trim(), limit);
    }
    let mut child = Child::create(&leaf, &case)?;
    let start = verify_child(&child, &cg)?;
    let identity = format!("{header}pid={}\nstart={start}\n", child.pid);
    publish("created", &identity)?;
    checkpoint("checked")?;
    if case == "waiting" {
        crash();
    }
    child.notify()?;
    verify_manager(&unit, &manager, child.pid, &cg)?;
    assert_eq!(verify_child(&child, &cg)?, start);
    publish("handoff", &identity)?;
    checkpoint("observed")?;
    if case == "ready" {
        crash();
    }
    if case == "probe" {
        return Ok(());
    } // gate EOF, no fixture body
    if case != "stop" {
        assert_eq!(verify_child(&child, &cg)?, start);
    }
    publish("start", &identity)?;
    if let Err(err) = child.gate.write_all(b"G") {
        if case == "stop" && err.kind() == io::ErrorKind::BrokenPipe {
            return Ok(());
        }
        return Err(err);
    }
    if matches!(case.as_str(), "after0" | "after42") {
        crash();
    }
    if matches!(case.as_str(), "exit0" | "exit42") {
        // Force the short-job ordering. The launcher can be killed during unit teardown.
        assert!(child.exited(1000)?);
    }
    Ok(())
}
