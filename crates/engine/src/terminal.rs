//! Attachment uses only a fresh request key under the private runtime directory.
use super::*;

pub fn owned(key: &str) -> bool {
    if !token(key) {
        return false;
    }
    let lease = api::console_path(key).with_extension("owner");
    fs::File::open(lease)
        .is_ok_and(|file| matches!(file.try_lock(), Err(fs::TryLockError::WouldBlock)))
}
pub fn discard(key: &str) {
    if token(key) {
        let socket = api::console_path(key);
        let _ = fs::remove_file(socket.with_extension("owner"));
        let _ = fs::remove_file(socket);
    }
}

pub fn configure(spec: &mut Value) {
    spec["process"]["terminal"] = json!(true);
    let env = spec["process"]["env"].as_array_mut().unwrap();
    env.retain(|entry| {
        !matches!(
            entry.as_str().unwrap().split('=').next(),
            Some("TERM" | "PS1" | "HISTFILE")
        )
    });
    env.extend(["TERM=dumb", "PS1=skifflet:\\w$ ", "HISTFILE=/dev/null"].map(|s| json!(s)));
    devices(spec);
    command_syscalls(spec);
}

pub fn devices(spec: &mut Value) {
    // A readonlyPaths remount adds nodev. Make the private /dev directory
    // non-writable to the application instead. The image root remains read-only.
    let mounts = spec["mounts"].as_array_mut().unwrap();
    let dev = mounts
        .iter_mut()
        .find(|m| m["destination"] == "/dev")
        .unwrap();
    dev["options"] = json!(["nosuid", "noexec", "mode=555", "size=1m"]);
    mounts.push(
        json!({"destination":"/dev/pts","type":"devpts","source":"devpts",
        "options":["nosuid","noexec","newinstance","max=1","ptmxmode=0600","mode=0600"]}),
    );
    spec["linux"]["readonlyPaths"]
        .as_array_mut()
        .unwrap()
        .retain(|p| p != "/dev");
}

// A non-interactive shell may also need pipes and child processes.
// Keep terminal setup and its device mount separate.
pub fn command_syscalls(spec: &mut Value) {
    let rules = spec["linux"]["seccomp"]["syscalls"].as_array_mut().unwrap();
    rules.push(json!({"names":["setpgid","getpgrp","getpgid","getsid","getresuid","getresgid",
        "dup","dup2","dup3","chdir","fchdir","umask","pipe","pipe2","select","pselect6",
        "wait4","waitid","rt_sigsuspend","rt_sigtimedwait","rt_sigpending","kill","tgkill",
        "times","getrusage","sched_getaffinity","restart_syscall","fork","vfork","sendfile","sysinfo",
        "mkdir","mkdirat","unlink","unlinkat","ftruncate","rename","renameat","statfs","fstatfs"],
        "action":"SCMP_ACT_ALLOW"}));
    if hub::policy().is_some() {
        // Runtime stream detection needs the type and family of the inherited
        // journal descriptors. Keep socket creation and connection denied.
        for fd in [1, 2] {
            rules.push(
                json!({"names":["getsockopt","getsockname"],"action":"SCMP_ACT_ALLOW",
                "args":[{"index":0,"op":"SCMP_CMP_EQ","value":fd}]}),
            );
        }
        // Event loops and thread creation for application runtimes.
        // Do not allow socket creation or namespace flags.
        rules.push(
            json!({"names":["epoll_create","epoll_create1","epoll_ctl","epoll_wait",
            "epoll_pwait","epoll_pwait2","eventfd2","getrlimit","gettimeofday","getcpu",
            "sched_getparam","sched_getscheduler","membarrier","rseq","sigaltstack","flock",
            "fsync","fdatasync","pwrite64","getitimer","setitimer","restart_syscall",
            "getpriority","sched_yield","times","clock_getres","fchmod","umask","getdents"],
            "action":"SCMP_ACT_ALLOW"}),
        );
        let thread = libc::CLONE_VM
            | libc::CLONE_FS
            | libc::CLONE_FILES
            | libc::CLONE_SIGHAND
            | libc::CLONE_THREAD
            | libc::CLONE_SYSVSEM
            | libc::CLONE_SETTLS
            | libc::CLONE_PARENT_SETTID
            | libc::CLONE_CHILD_CLEARTID;
        for flags in [thread, thread | libc::CLONE_DETACHED] {
            rules.push(json!({"names":["clone"],"action":"SCMP_ACT_ALLOW","args":[{"index":0,"op":"SCMP_CMP_EQ","value":flags}]}));
        }
    }
    for flags in [17, 16657, 18874385] {
        rules.push(json!({"names":["clone"],"action":"SCMP_ACT_ALLOW","args":[{"index":0,"op":"SCMP_CMP_EQ","value":flags}]}));
    }
    rules.push(json!({"names":["clone3"],"action":"SCMP_ACT_ERRNO","errnoRet":38}));
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn terminal_keeps_guest_isolation() {
        let mut s: Value = serde_json::from_str(TEMPLATE).unwrap();
        configure(&mut s);
        assert_eq!(s["process"]["terminal"], true);
        assert_eq!(s["root"]["readonly"], true);
        assert_eq!(s["process"]["user"]["uid"], 65532);
        assert!(!s["linux"]["seccomp"]["syscalls"]
            .to_string()
            .contains("\"socket\""));
        assert!(s["mounts"].to_string().contains("newinstance"));
    }
}
