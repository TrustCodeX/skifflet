//! Same bounded, static PID 1 for both engines. No filesystem or network access.
use std::{env, io, process, ptr};

unsafe extern "C" {
    fn prctl(op: i32, ...) -> i32;
    fn syscall(n: i64, ...) -> i64;
    fn getpid() -> i32;
    fn getuid() -> u32;
    fn getgid() -> u32;
    fn getgroups(size: i32, list: *mut u32) -> i32;
    fn fcntl(fd: i32, cmd: i32, ...) -> i32;
    fn socket(domain: i32, kind: i32, protocol: i32) -> i32;
    fn signal(sig: i32, action: usize) -> usize;
    fn poll(fds: *mut u8, count: usize, timeout: i32) -> i32;
    fn clock_gettime(clock: i32, ts: *mut i64) -> i32;
    fn _exit(code: i32) -> !;
}

extern "C" fn stop(_: i32) {
    unsafe { _exit(0) }
}

// x86-64 classic BPF. The runtime's allowlist stays in force underneath.
#[repr(C)]
struct Insn(u16, u8, u8, u32);
#[repr(C)]
struct Program(u16, *const Insn);

fn seal() {
    let filter = [
        Insn(0x20, 0, 0, 0),          // load seccomp_data.nr
        Insn(0x15, 3, 0, 257),        // openat
        Insn(0x15, 2, 0, 138),        // fstatfs
        Insn(0x15, 1, 0, 217),        // getdents64
        Insn(0x06, 0, 0, 0x7fff0000), // allow subject to the existing filter
        Insn(0x06, 0, 0, 0x00050001), // EPERM
    ];
    let code = Program(filter.len() as u16, filter.as_ptr());
    unsafe {
        assert_eq!(prctl(22, 2usize, &code, 0usize, 0usize), 0);
        // Null pointers would yield EFAULT or EBADF if these reached the kernel.
        for (nr, flags) in [(257, 0o2000000), (257, 0o2000001), (138, 0), (217, 0)] {
            assert_eq!(syscall(nr, -100i64, 0i64, flags as i64, 0i64), -1);
            assert_eq!(io::Error::last_os_error().raw_os_error(), Some(1));
        }
    }
}

fn main() {
    seal();
    assert_eq!(env::args().collect::<Vec<_>>(), ["/fixture", "term"]);
    assert_eq!(env::var("PATH").as_deref(), Ok("/"));
    assert_eq!(env::var("HOME").as_deref(), Ok("/tmp"));
    for (k, v) in env::vars() {
        assert!(k == "PATH" || k == "HOME" || (k == "HOSTNAME" && v == "fixture"));
    }
    unsafe {
        assert_eq!((getpid(), getuid(), getgid()), (1, 65532, 65532));
        let mut group = 0u32;
        let n = getgroups(1, &mut group);
        assert!(n == 0 || (n == 1 && group == 65532));
        for fd in 3..256 {
            assert_eq!(fcntl(fd, 1), -1);
            assert_eq!(io::Error::last_os_error().raw_os_error(), Some(9));
        }
        assert_eq!(socket(2, 1, 0), -1);
        assert_eq!(io::Error::last_os_error().raw_os_error(), Some(1));
        assert_ne!(signal(15, stop as *const () as usize), usize::MAX);
        let mut ts = [0i64; 2];
        assert_eq!(clock_gettime(1, ts.as_mut_ptr()), 0); // CLOCK_MONOTONIC
        let now = ts[0] * 1_000_000_000 + ts[1];
        println!("s5 ready {now:020}");
        eprintln!("s5 check {now:020}");
        poll(ptr::null_mut(), 0, 300_000);
    }
    process::exit(79);
}
