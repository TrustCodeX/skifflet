//! ADR 0021. This module is compiled only into the opt-in Linux trial.
use super::{crash, publish, value, verify_child, Child, Result};
use libcontainer::oci_spec::runtime::Spec;
use libcontainer::workload::{
    default::DefaultExecutor, Executor, ExecutorError, ExecutorValidationError,
};
use std::fs::{self, File, OpenOptions};
use std::io::{self, Write};
use std::os::fd::AsRawFd;
use std::os::unix::fs::{MetadataExt, OpenOptionsExt};
use std::path::Path;
use std::process::Command;
use std::sync::atomic::{AtomicU32, Ordering::SeqCst};

const WAITING: u32 = 0;
const PASSED: u32 = 1;
const EXPIRED: u32 = 2;

// This is a single-use mapping in a short-lived, single-threaded launcher
// or checker. No file descriptor survives map(). Linux discards the mapping
// on exec or process death. Never truncate or reuse it within this boot.
#[repr(C)]
struct Gate {
    state: AtomicU32,
    entered: AtomicU32,
    refused: AtomicU32,
    checking: AtomicU32,
    saved: AtomicU32,
}

fn map(create: bool) -> Result<&'static Gate> {
    let file = OpenOptions::new()
        .read(true)
        .write(true)
        .create_new(create)
        .custom_flags(libc::O_NOFOLLOW)
        .mode(0o600)
        .open("gate")?;
    if create {
        file.set_len(4096)?;
        file.sync_all()?;
    }
    let m = file.metadata()?;
    assert!(
        m.is_file() && m.uid() == 0 && m.mode() & 0o077 == 0 && m.len() == 4096 && m.nlink() == 1
    );
    // SAFETY: page-aligned, zero-filled at creation, accessed only via
    // aligned process-shared atomic words on the fixed amd64 profile.
    let p = unsafe {
        libc::mmap(
            std::ptr::null_mut(),
            4096,
            libc::PROT_READ | libc::PROT_WRITE,
            libc::MAP_SHARED,
            file.as_raw_fd(),
            0,
        )
    };
    if p == libc::MAP_FAILED {
        return Err(io::Error::last_os_error().into());
    }
    Ok(unsafe { &*p.cast::<Gate>() })
}

#[derive(Clone)]
pub struct Guard {
    gate: &'static Gate,
    hold: bool,
    race: bool,
    bad_exec: bool,
}

impl Guard {
    pub fn state_saved(&self) {
        self.gate.saved.store(1, SeqCst);
    }

    fn wait_for_save(&self) -> bool {
        // The OCI notification precedes the runtime state write. A fast
        // payload must never trigger launcher teardown during that write.
        for _ in 0..2500 {
            if self.gate.state.load(SeqCst) != WAITING {
                return false;
            }
            if self.gate.saved.load(SeqCst) == 1 {
                return true;
            }
            unsafe {
                libc::poll(std::ptr::null_mut(), 0, 2);
            }
        }
        false
    }

    pub fn new(case: &str) -> Result<Self> {
        Ok(Self {
            gate: map(true)?,
            hold: case == "expiry",
            race: case == "race",
            bad_exec: case == "badexec",
        })
    }
}

impl Executor for Guard {
    fn validate(&self, spec: &Spec) -> std::result::Result<(), ExecutorValidationError> {
        DefaultExecutor {}.validate(spec)
    }
    fn exec(&self, spec: &Spec) -> std::result::Result<(), ExecutorError> {
        if !self.wait_for_save() {
            self.gate.refused.store(1, SeqCst);
            unsafe { libc::_exit(125) }
        }
        self.gate.entered.store(1, SeqCst);
        if self.race {
            // Rendezvous with the helper just before its CAS. Both
            // outcomes are valid, but exactly one side must win.
            for _ in 0..2500 {
                if self.gate.checking.load(SeqCst) == 1 {
                    break;
                }
                unsafe {
                    libc::poll(std::ptr::null_mut(), 0, 2);
                }
            }
            if self.gate.checking.load(SeqCst) != 1 {
                unsafe { libc::_exit(127) }
            }
        }
        if self.hold {
            // Controlled overlap: the OCI socket was released but the
            // executor may not attempt passage until expiry has won.
            for _ in 0..2500 {
                if self.gate.state.load(SeqCst) != WAITING {
                    break;
                }
                unsafe {
                    libc::poll(std::ptr::null_mut(), 0, 2);
                }
            }
            if self.gate.state.load(SeqCst) == WAITING {
                unsafe { libc::_exit(127) }
            }
        }
        if self
            .gate
            .state
            .compare_exchange(WAITING, PASSED, SeqCst, SeqCst)
            .is_err()
        {
            self.gate.refused.store(1, SeqCst);
            unsafe { libc::_exit(125) }
        }
        if self.bad_exec {
            // A fixed absent target in the same read-only root. Never
            // allow a caller to provide an executable or a fallback.
            let path = c"/missing-stage8".as_ptr();
            unsafe {
                libc::execve(
                    path,
                    [path, std::ptr::null()].as_ptr(),
                    [std::ptr::null()].as_ptr(),
                );
                libc::_exit(if *libc::__errno_location() == libc::ENOENT {
                    126
                } else {
                    127
                })
            }
        }
        DefaultExecutor {}.exec(spec)
    }
}

fn get<'a>(body: &'a str, name: &str) -> Result<&'a str> {
    body.lines()
        .find_map(|s| {
            s.split_once('=')
                .filter(|(k, _)| *k == name)
                .map(|(_, v)| v)
        })
        .ok_or("missing evidence".into())
}

fn now_us() -> u64 {
    let mut t = libc::timespec {
        tv_sec: 0,
        tv_nsec: 0,
    };
    assert_eq!(
        unsafe { libc::clock_gettime(libc::CLOCK_MONOTONIC, &mut t) },
        0
    );
    (t.tv_sec as u64) * 1_000_000 + (t.tv_nsec as u64) / 1000
}

pub fn armed(id: &str, identity: &str) -> Result<()> {
    let body = fs::read_to_string("armed")?;
    assert!(body.starts_with(identity));
    assert_eq!(get(&body, "timer")?, format!("s8d{id}.timer"));
    assert!(now_us() < get(&body, "deadline")?.parse::<u64>()?);
    Ok(())
}

// The link is the linearization point. A loser validates the record but
// never inherits the winner's permission, including on an identical retry.
fn decide(identity: &str, want: &str) -> Result<bool> {
    let tmp = format!(".decision-{}-{want}", std::process::id());
    let mut f = File::create_new(&tmp)?;
    write!(f, "{identity}winner={want}\nat={}\n", now_us())?;
    f.sync_all()?;
    let won = match fs::hard_link(&tmp, "decision") {
        Ok(()) => true,
        Err(e) if e.kind() == io::ErrorKind::AlreadyExists => false,
        Err(e) => return Err(e.into()),
    };
    fs::remove_file(tmp)?;
    File::open(".")?.sync_all()?;
    let record = fs::read_to_string("decision")?;
    assert!(
        record.starts_with(identity) && matches!(get(&record, "winner")?, "cancel" | "release")
    );
    Ok(won)
}

pub fn release(identity: &str, case: &str) -> Result<bool> {
    if case == "unclaimed" {
        crash()
    }
    let won = decide(identity, "release")?;
    if !won {
        publish("refused", identity)?;
    }
    if won && matches!(case, "claimed" | "retry") {
        crash()
    }
    Ok(won)
}

fn live(identity: &str, unit: &str, cg: &str) -> Result<Option<Child>> {
    let out = Command::new("/usr/bin/systemctl")
        .args([
            "show",
            unit,
            "-p",
            "ActiveState,MainPID,InvocationID,ControlGroup,NotifyAccess",
        ])
        .output()?;
    if Path::new("result").exists() {
        return Ok(None);
    }
    assert!(out.status.success());
    let body = String::from_utf8(out.stdout)?;
    assert_eq!(get(&body, "InvocationID")?, get(identity, "manager")?);
    // An earlier stop already has a manager deadline. Do not issue
    // another stop or require a main PID while it is being reaped.
    if get(&body, "ActiveState")? == "deactivating" {
        return Ok(None);
    }
    let child = Child::open(get(identity, "pid")?.parse()?)?;
    assert_eq!(get(&body, "ActiveState")?, "active");
    assert_eq!(get(&body, "NotifyAccess")?, "none");
    assert_eq!(get(&body, "MainPID")?, get(identity, "pid")?);
    assert_eq!(get(&body, "ControlGroup")?, cg);
    assert_eq!(verify_child(&child, cg)?, get(identity, "start")?);
    Ok(Some(child))
}

pub fn check(id: &str, unit: &str, cg: &str, action: &str) -> Result<()> {
    let identity = fs::read_to_string("created")?;
    assert_eq!(
        get(&identity, "boot")?,
        fs::read_to_string("/proc/sys/kernel/random/boot_id")?.trim()
    );
    assert_eq!(get(&identity, "invocation")?, id);
    let gate = map(false)?;
    if action == "cancel" {
        let _child = live(&identity, unit, cg)?.ok_or("already stopping")?;
        assert!(decide(&identity, "cancel")?);
        return publish("cancelled", &identity).map_err(Into::into);
    }
    let start = now_us();
    let arm = fs::read_to_string("armed")?;
    assert!(arm.starts_with(&identity) && get(&arm, "timer")? == format!("s8d{id}.timer"));
    assert!(start >= get(&arm, "deadline")?.parse::<u64>()?);
    let own = fs::read_to_string("/proc/self/cgroup")?;
    assert_eq!(own.trim(), format!("0::/system.slice/s8d{id}.service"));
    let finish = |what: &str| {
        publish(
            "timeout",
            &format!(
                "{identity}helper={}\ncheck={start}\nend={}\naction={what}\n",
                value("INVOCATION_ID"),
                now_us()
            ),
        )
    };
    if Path::new("result").exists() {
        finish("completed")?;
        return Ok(());
    }
    if gate.state.load(SeqCst) == PASSED {
        finish("passed")?;
        return Ok(());
    }
    let _ = decide(&identity, "cancel")?;
    gate.checking.store(1, SeqCst);
    match gate
        .state
        .compare_exchange(WAITING, EXPIRED, SeqCst, SeqCst)
    {
        Err(PASSED) => {
            finish("passed")?;
            return Ok(());
        }
        Ok(_) | Err(EXPIRED) => {}
        _ => return Err("invalid gate".into()),
    }
    if value("STAGE1_CASE") == "retry" && !Path::new("failed-check").exists() {
        publish(
            "failed-check",
            &format!(
                "{identity}helper={}\ncheck={start}\n",
                value("INVOCATION_ID")
            ),
        )?;
        std::process::exit(75)
    }
    if gate.entered.load(SeqCst) == 1 {
        // The trusted executor exits on refusal. Bound this observation.
        for _ in 0..200 {
            if gate.refused.load(SeqCst) == 1 && Path::new("result").exists() {
                finish("refused")?;
                return Ok(());
            }
            std::thread::sleep(std::time::Duration::from_millis(2));
        }
    }
    if Path::new("result").exists() {
        finish("completed")?;
        return Ok(());
    }
    let Some(target) = live(&identity, unit, cg)? else {
        finish("stopping")?;
        return Ok(());
    };
    assert!(!target.exited(0)?);
    assert!(Command::new("/usr/bin/systemctl")
        .args(["--no-block", "stop", unit])
        .status()?
        .success());
    finish("stop")?;
    Ok(())
}

#[cfg(test)]
mod save_tests {
    use super::*;

    #[test]
    fn runtime_save_cannot_override_expiry() {
        let guard = Guard {
            gate: Box::leak(Box::new(Gate {
                state: AtomicU32::new(WAITING),
                entered: AtomicU32::new(0),
                refused: AtomicU32::new(0),
                checking: AtomicU32::new(0),
                saved: AtomicU32::new(0),
            })),
            hold: false,
            race: false,
            bad_exec: false,
        };
        let executor = guard.clone();
        let worker = std::thread::spawn(move || executor.wait_for_save());
        std::thread::sleep(std::time::Duration::from_millis(20));
        assert!(!worker.is_finished());
        guard.state_saved();
        assert!(worker.join().unwrap());
        guard.gate.state.store(EXPIRED, SeqCst);
        assert!(!guard.wait_for_save());
    }
}
