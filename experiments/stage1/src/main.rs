//! An instrumented experiment, never a general workload launcher.
#[cfg(not(all(
    target_os = "linux",
    any(
        all(target_arch = "x86_64", not(feature = "arm64-guest")),
        all(
            target_arch = "aarch64",
            feature = "arm64-guest",
            not(feature = "stage4")
        )
    )
)))]
compile_error!("use Linux x86-64 for stage 1 or the separate ARM64 guest profile");
#[cfg(feature = "arm64-guest")]
#[path = "../../macos/command.rs"]
mod command;
#[cfg(feature = "stage4")]
#[path = "../../stage4/limits.rs"]
mod limits;
#[cfg(all(feature = "stage8", feature = "arm64-guest"))]
compile_error!("stage 8 requires its own Linux amd64 profile");
pub(crate) mod protect;
#[cfg(feature = "stage8")]
#[path = "../../stage8/startup.rs"]
mod startup;
mod stop;
use libcontainer::container::{builder::ContainerBuilder, Container, ContainerStatus};
use libcontainer::syscall::syscall::SyscallType;
use sha2::{Digest, Sha256};
use std::os::unix::fs::MetadataExt;
use std::path::PathBuf;
type Result<T> = std::result::Result<T, Box<dyn std::error::Error>>;
mod linux;
use linux::Child;
use std::fs::File;
use std::io::Write;
use std::path::Path;
use std::time::{Duration, Instant};
use std::{env, fs, io, process, thread};

fn publish(name: &str, body: &str) -> std::io::Result<()> {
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

fn verify_child(child: &Child, cg: &str) -> std::io::Result<String> {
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

fn verify_manager(unit: &str, manager: &str, pid: i32, cg: &str) -> std::io::Result<()> {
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
fn checkpoint(name: &str) -> std::io::Result<()> {
    let deadline = Instant::now() + Duration::from_secs(4);
    while !Path::new(name).try_exists()? {
        if Instant::now() >= deadline {
            return Err(io::Error::new(io::ErrorKind::TimedOut, name.to_owned()));
        }
        thread::sleep(Duration::from_millis(2));
    }
    Ok(())
}

fn check_bundle(id: &str, case: &str) -> Result<PathBuf> {
    let mode = match case {
        #[cfg(feature = "stage8")]
        "race" => "exit0",
        #[cfg(feature = "stage8")]
        "slow-direct" | "slow-observed" => "force",
        #[cfg(feature = "stage8")]
        "fast-direct" | "fast-observed" | "unclaimed" | "claimed" | "cancel" | "lost" | "retry"
        | "expiry" | "badexec" | "replacement" | "armfail" => "term",
        #[cfg(feature = "arm64-guest")]
        "hello-world" => "hello-world",
        #[cfg(feature = "arm64-guest")]
        "alpine" | "busybox" | "alpine-tty" | "alpine-net" => case,
        "exit0" | "after0" => "exit0",
        "exit42" | "after42" => "exit42",
        "force" => "force",
        "term" | "stop" | "before" | "waiting" | "ready" | "probe" => "term",
        #[cfg(feature = "stage4")]
        "neighbor" | "deny" | "cpu" | "memory" | "pids" | "missing" | "controller" => case,
        _ => return Err("unsupported case".into()),
    };
    let expected = include_str!("../config.template.json")
        .replace("@MODE@", mode)
        .replace("@ID@", id);
    #[cfg(feature = "arm64-guest")]
    let expected = expected.replace("SCMP_ARCH_X86_64", "SCMP_ARCH_AARCH64");
    let executable = "rootfs/fixture";
    #[cfg(feature = "arm64-guest")]
    let (expected, executable) = if case == "hello-world" {
        assert_eq!(
            value("STAGE1_FIXTURE"),
            "aadcf773dad62f26c8fc7f2e4a0298aaca63ec90ec0e2e467191479baa20baec"
        );
        (
            expected.replace(r#"["/fixture", "hello-world"]"#, r#"["/hello"]"#),
            "rootfs/hello",
        )
    } else if matches!(case, "alpine" | "busybox" | "alpine-tty" | "alpine-net") {
        (expected, "rootfs/bin")
    } else {
        (expected, executable)
    };
    #[cfg(feature = "stage4")]
    let expected = limits::policy(expected, case);
    let bundle = env::current_dir()?.join("bundle");
    for name in [
        "",
        "config.json",
        "rootfs",
        executable,
        "rootfs/dev",
        "rootfs/tmp",
        "rootfs/proc",
    ] {
        let m = fs::symlink_metadata(bundle.join(name))?;
        assert_eq!(m.uid(), 0);
        assert_eq!(m.mode() & 0o222, 0);
        assert!(!m.is_symlink());
    }
    #[cfg(feature = "arm64-guest")]
    if matches!(case, "alpine" | "busybox" | "alpine-tty" | "alpine-net") {
        command::verify(&bundle, case, &expected)?;
        return Ok(bundle);
    }
    assert_eq!(fs::read_dir(bundle.join("rootfs"))?.count(), 4);
    assert_eq!(fs::read_to_string(bundle.join("config.json"))?, expected);
    let bytes = fs::read(bundle.join(executable))?;
    assert_eq!(
        format!("{:x}", Sha256::digest(bytes)),
        value("STAGE1_FIXTURE")
    );
    Ok(bundle)
}

fn cleanup(id: &str, cg: &str) -> Result<()> {
    // Only called after result publication, unit collection and complete leaf removal.
    assert!(Path::new("result").is_file());
    assert!(!Path::new(libcgroups::common::DEFAULT_CGROUP_ROOT)
        .join(&cg[1..])
        .try_exists()?);
    let root = env::current_dir()?.join("runtime").join(id);
    let config: serde_json::Value =
        serde_json::from_slice(&fs::read(root.join("youki_config.json"))?)?;
    assert_eq!(config["cgroup_path"], format!("{cg}/workload"));
    assert!(config["hooks"].is_null());
    let mut container = Container::load(root)?;
    assert_eq!(container.id(), id);
    assert!(!container.systemd());
    assert_eq!(container.status(), ContainerStatus::Stopped);
    assert_eq!(container.state.bundle, env::current_dir()?.join("bundle"));
    let pid = container.pid().ok_or("missing init pid")?.as_raw();
    assert!(fs::read_to_string("created")?
        .lines()
        .any(|l| l == format!("pid={pid}")));
    assert!(!Path::new(&format!("/proc/{pid}")).try_exists()?);
    container.delete(false)?;
    Ok(())
}

#[allow(dead_code)]
fn main() -> Result<()> {
    #[cfg(not(feature = "stage8"))]
    let base = "/var/lib/skifflet-stage1";
    #[cfg(feature = "stage8")]
    let base = "/var/lib/skifflet-stage8";
    run(base)
}

pub fn run(base: &str) -> Result<()> {
    // Only the integrated engine may combine both experiment profiles.
    #[cfg(all(feature = "stage4", feature = "stage8"))]
    assert!(matches!(
        base,
        "/var/lib/skifflet-stage9" | "/var/lib/skifflet-stage10" | "/var/lib/skifflet-alpha1"
    ));
    run_profile(base, check_bundle, "fixture")
}

// The profile is selected at compile time by the embedding controller.
pub fn run_profile(
    base: &str,
    verify: fn(&str, &str) -> Result<PathBuf>,
    executable: &str,
) -> Result<()> {
    run_profile_console(
        base,
        verify,
        executable,
        false,
        None,
        None,
        [
            ("pids.max", "32".into()),
            ("memory.max", "67108864".into()),
            ("cpu.max", "50000 100000".into()),
        ],
    )
}

pub fn run_profile_console(
    base: &str,
    verify: fn(&str, &str) -> Result<PathBuf>,
    executable: &str,
    capture: bool,
    console: Option<PathBuf>,
    handoff: Option<&str>,
    controls: [(&str, String); 3],
) -> Result<()> {
    let action = env::args().nth(1).unwrap_or_default();
    if action.is_empty() {
        protect::reexec()?;
    }

    let id = value("STAGE1_ID");
    let manager = value("INVOCATION_ID");
    let case = value("STAGE1_CASE");
    for token in [&id, &manager] {
        assert!(token.len() == 32 && token.bytes().all(|b| b.is_ascii_hexdigit()));
    }
    assert_eq!(env::current_dir()?, Path::new(base).join(&id));
    let unit = format!("skifflet-{id}.service");
    let cg = format!("/skifflet.slice/{unit}");
    #[cfg(feature = "stage8")]
    if action == "expire" || action == "cancel" {
        return startup::check(&id, &unit, &cg, &action);
    }
    if action == "cleanup" {
        return cleanup(&id, &cg);
    }
    if action == "stop" {
        return stop::observe(&id, &manager, &cg, executable, handoff);
    }
    let own = fs::read_to_string("/proc/self/cgroup")?;
    let boot = fs::read_to_string("/proc/sys/kernel/random/boot_id")?;
    let header = format!("invocation={id}\nmanager={manager}\nboot={}\n", boot.trim());
    if action == "post" {
        publish(
            "result",
            &format!(
                "{header}writer={}\nresult={}\nkind={}\nstatus={}\n",
                own.trim(),
                value("SERVICE_RESULT"),
                value("EXIT_CODE"),
                value("EXIT_STATUS")
            ),
        )?;
        #[cfg(feature = "stage4")]
        if !cfg!(feature = "stage8") || matches!(case.as_str(), "deny" | "cpu" | "pids" | "memory")
        {
            limits::snapshot(&case, &cg, &header)?;
        }
        return Ok(());
    }
    assert!(action.is_empty());
    assert_eq!(unsafe { libc::getppid() }, 1);
    let bundle = verify(&id, &case)?;
    // No supplemental groups or activated descriptors may survive into the runtime.
    if unsafe { libc::setgroups(0, std::ptr::null()) } != 0 {
        return Err(io::Error::last_os_error().into());
    }
    assert!(env::var_os("LISTEN_FDS").is_none());
    assert_eq!(own.trim(), format!("0::{cg}/launcher"));
    publish("launcher", &format!("{header}pid={}\n", process::id()))?;
    if case == "before" {
        crash();
    }
    let node = Path::new("/sys/fs/cgroup").join(&cg[1..]);
    assert!(fs::read_to_string(node.join("cgroup.procs"))?.is_empty());
    #[cfg(feature = "stage4")]
    if !cfg!(feature = "stage8")
        || matches!(
            case.as_str(),
            "deny" | "cpu" | "pids" | "memory" | "controller" | "missing"
        )
    {
        limits::before_setup(&case, &node)?;
    }
    fs::write(node.join("cgroup.subtree_control"), "+cpu +memory +pids")?;
    #[cfg(feature = "stage4")]
    limits::delegate(&case, &node)?;
    let leaf = node.join("workload");
    fs::create_dir(&leaf)?;
    #[cfg(feature = "stage4")]
    limits::admit(&case, &leaf, &header)?;
    for (name, limit) in controls {
        fs::write(leaf.join(name), &limit)?;
        assert_eq!(fs::read_to_string(leaf.join(name))?.trim(), limit);
    }
    #[cfg(feature = "stage4")]
    limits::confirm_leaf(&case, &leaf, &header)?;
    let builder = ContainerBuilder::new(id.clone(), SyscallType::default())
        .with_root_path(env::current_dir()?.join("runtime"))?
        .with_preserved_fds(0);
    #[cfg(feature = "stage8")]
    let guard = startup::Guard::new(&case)?;
    #[cfg(feature = "stage8")]
    let builder = builder.with_executor(guard.clone());
    #[cfg(feature = "arm64-guest")]
    let builder = if matches!(case.as_str(), "alpine-tty" | "alpine-net") {
        builder.with_console_socket(Some(env::current_dir()?.join("console.sock")))
    } else {
        builder
    };
    // Only descriptors 1 and 2 enter the init. Keep supervisor diagnostics
    // on the journal. All paths are relative to the private invocation.
    let builder = if capture {
        use std::os::unix::fs::OpenOptionsExt;
        assert!(console.is_none());
        let stream = |name: &str| {
            File::options()
                .write(true)
                .create_new(true)
                .mode(0o600)
                .open(name)
        };
        builder
            .with_stdout(stream("stdout")?)
            .with_stderr(stream("stderr")?)
    } else {
        builder
    };
    let builder = if console.is_some() {
        builder.with_console_socket(console)
    } else {
        builder
    };
    let (mut container, pty) = builder
        .as_init(&bundle)
        .with_systemd(false)
        .with_detach(true)
        .as_sibling(true)
        .build()?;
    assert!(pty.is_none() && !container.systemd());
    assert_eq!(container.status(), ContainerStatus::Created);
    let child = Child::open(container.pid().ok_or("missing init pid")?.as_raw())?;
    let start = verify_child(&child, &cg)?;
    let identity = format!("{header}pid={}\nstart={start}\n", child.pid);
    publish("created", &identity)?;
    checkpoint("checked")?;
    #[cfg(feature = "stage8")]
    startup::armed(&id, &identity)?;
    if case == "waiting" {
        crash();
    }
    child.notify()?;
    verify_manager(&unit, &manager, child.pid, &cg)?;
    assert_eq!(verify_child(&child, &cg)?, start);
    publish("handoff", &identity)?;
    checkpoint("observed")?;
    #[cfg(feature = "stage8")]
    if !startup::release(&identity, &case)? {
        return Ok(());
    }
    if case == "ready" {
        crash();
    }
    if case == "probe" {
        child.cancel_probe()?;
        return Ok(());
    }
    assert_eq!(verify_child(&child, &cg)?, start);
    publish("start", &identity)?;
    // One release attempt only. A failed response cannot establish that exec failed.
    container.start()?;
    #[cfg(feature = "stage8")]
    {
        File::open(Path::new("runtime").join(&id).join("state.json"))?.sync_all()?;
        guard.state_saved();
    }
    #[cfg(feature = "stage8")]
    if case == "lost" {
        crash();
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
