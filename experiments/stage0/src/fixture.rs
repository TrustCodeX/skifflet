//! A fixed, in-process Linux fixture. There is no executable or command supplied by a caller.
use libc::*;
use std::os::fd::RawFd;
use std::sync::atomic::{AtomicBool, Ordering};

static RELEASED: AtomicBool = AtomicBool::new(false);

extern "C" fn terminate(_: i32) {
    // Only signal-safe operations. Distinguish a cancelled start from a handled stop.
    unsafe {
        _exit(if RELEASED.load(Ordering::Relaxed) {
            0
        } else {
            124
        })
    }
}

fn checked(n: i64, step: &'static str) {
    if n < 0 {
        eprintln!("sandbox {step} failed: {}", std::io::Error::last_os_error());
        unsafe { _exit(126) }
    }
}

fn filter() {
    // Classic BPF checks seccomp_data.arch before interpreting syscall numbers.
    fn op(code: u16, jf: u8, k: u32) -> sock_filter {
        sock_filter { code, jt: 0, jf, k }
    }
    let mut rules = vec![
        op(0x20, 0, 4),          // load arch
        op(0x15, 1, 0xc000003e), // AUDIT_ARCH_X86_64
        op(0x05, 0, 1),          // skip kill
        op(0x06, 0, SECCOMP_RET_KILL_PROCESS),
        op(0x20, 0, 0), // load nr
    ];
    for nr in [
        SYS_read,
        SYS_write,
        SYS_close,
        SYS_exit,
        SYS_exit_group,
        SYS_pause,
        SYS_rt_sigreturn,
    ] {
        rules.push(op(0x15, 1, nr as u32));
        rules.push(op(0x06, 0, SECCOMP_RET_ALLOW));
    }
    rules.push(op(0x06, 0, SECCOMP_RET_ERRNO | EPERM as u32));
    let program = sock_fprog {
        len: rules.len() as u16,
        filter: rules.as_mut_ptr(),
    };
    // The kernel copies the filter synchronously. Keep its backing array alive until return.
    unsafe {
        checked(
            syscall(SYS_seccomp, SECCOMP_SET_MODE_FILTER, 0, &program),
            "seccomp",
        );
        if syscall(SYS_socket, AF_INET, SOCK_STREAM, 0) != -1 || *__errno_location() != EPERM {
            _exit(126);
        }
    }
}

// Called once in the isolated copy of a single-threaded process, before any fixture actions.
// Every failing operation exits. After installing the filter use raw I/O and _exit only.
pub unsafe fn wait_and_run(gate: RawFd, case: &str, last_cap: i32) -> ! {
    checked(dup2(gate, 3) as i64, "gate");
    checked(syscall(SYS_close_range, 4u32, u32::MAX, 0), "close_range");
    checked(clearenv() as i64, "clearenv");
    let nil = std::ptr::null();
    let flags = MS_NOSUID | MS_NODEV | MS_NOEXEC;
    checked(
        mount(nil, c"/".as_ptr(), nil, MS_REC | MS_PRIVATE, nil.cast()) as i64,
        "propagation",
    );
    checked(
        mount(
            c"tmpfs".as_ptr(),
            c"root".as_ptr(),
            c"tmpfs".as_ptr(),
            flags,
            c"size=1m,mode=755".as_ptr().cast(),
        ) as i64,
        "root",
    );
    checked(chdir(c"root".as_ptr()) as i64, "chdir");
    checked(mkdir(c"tmp".as_ptr(), 0o777) as i64, "mkdir");
    checked(
        mount(
            c"tmpfs".as_ptr(),
            c"tmp".as_ptr(),
            c"tmpfs".as_ptr(),
            flags,
            c"size=8m,mode=1777".as_ptr().cast(),
        ) as i64,
        "scratch",
    );
    checked(
        mount(
            nil,
            c".".as_ptr(),
            nil,
            flags | MS_REMOUNT | MS_RDONLY,
            nil.cast(),
        ) as i64,
        "readonly",
    );
    checked(
        syscall(SYS_pivot_root, c".".as_ptr(), c".".as_ptr()),
        "pivot_root",
    );
    checked(umount2(c".".as_ptr(), MNT_DETACH) as i64, "detach");
    checked(chdir(c"/".as_ptr()) as i64, "new root");
    if getpid() != 1 || getppid() != 0 {
        _exit(126)
    }
    for cap in 0..=last_cap {
        checked(prctl(PR_CAPBSET_DROP, cap, 0, 0, 0) as i64, "capability");
    }
    checked(
        prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) as i64,
        "no_new_privs",
    );
    checked(syscall(SYS_setgroups, 0, 0), "groups");
    checked(syscall(SYS_setresgid, 65532, 65532, 65532), "gid");
    checked(syscall(SYS_setresuid, 65532, 65532, 65532), "uid");
    if signal(
        SIGTERM,
        if case == "force" {
            SIG_IGN
        } else {
            terminate as *const () as sighandler_t
        },
    ) == SIG_ERR
    {
        _exit(126);
    }
    filter();
    let mut cmd = 0u8;
    if write(3, b"R".as_ptr().cast(), 1) != 1 {
        _exit(126);
    }
    if read(3, (&mut cmd as *mut u8).cast(), 1) != 1 || cmd != b'G' {
        _exit(125);
    }
    if close(3) != 0 {
        _exit(126);
    }
    RELEASED.store(true, Ordering::Relaxed);
    for (fd, bytes) in [(1, b"stage0 out 1\n"), (2, b"stage0 err 1\n")] {
        if write(fd, bytes.as_ptr().cast(), bytes.len()) != bytes.len() as isize {
            _exit(127);
        }
    }
    match case {
        "exit0" | "after0" => _exit(0),
        "exit42" | "after42" => _exit(42),
        "term" | "force" | "stop" => loop {
            syscall(SYS_pause);
        },
        _ => _exit(127),
    }
}
