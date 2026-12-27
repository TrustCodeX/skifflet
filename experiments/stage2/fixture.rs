//! Static PID 1. Keep writing until a handled stop and commit the final count on both streams.
use std::sync::atomic::{AtomicBool, Ordering};
use std::{env, io};

static DONE: AtomicBool = AtomicBool::new(false);
extern "C" fn stop(_: i32) {
    DONE.store(true, Ordering::Relaxed);
}

unsafe extern "C" {
    fn getpid() -> i32;
    fn getuid() -> u32;
    fn getgid() -> u32;
    fn getgroups(size: i32, list: *mut u32) -> i32;
    fn fcntl(fd: i32, cmd: i32, ...) -> i32;
    fn socket(domain: i32, kind: i32, protocol: i32) -> i32;
    fn signal(sig: i32, action: usize) -> usize;
    fn poll(fds: *mut u8, count: usize, timeout: i32) -> i32;
}

fn main() {
    assert_eq!(env::args().collect::<Vec<_>>(), ["/fixture", "term"]);
    assert_eq!(env::vars().count(), 2);
    assert_eq!(env::var("PATH").as_deref(), Ok("/"));
    assert_eq!(env::var("HOME").as_deref(), Ok("/tmp"));
    unsafe {
        assert_eq!((getpid(), getuid(), getgid()), (1, 65532, 65532));
        assert_eq!(getgroups(0, std::ptr::null_mut()), 0);
        for fd in 3..256 {
            assert_eq!(fcntl(fd, 1), -1);
            assert_eq!(io::Error::last_os_error().raw_os_error(), Some(9));
        }
        assert_eq!(socket(2, 1, 0), -1);
        assert_eq!(io::Error::last_os_error().raw_os_error(), Some(1));
    }
    let mut n = 0;
    while !DONE.load(Ordering::Relaxed) {
        n += 1;
        println!("stage2 out {n}");
        eprintln!("stage2 err {n}");
        if n == 1 {
            assert_ne!(
                unsafe { signal(15, stop as *const () as usize) },
                usize::MAX
            );
        }
        // poll with zero descriptors is allowed by the unchanged stage 1 policy.
        if unsafe { poll(std::ptr::null_mut(), 0, 10) } < 0 {
            assert_eq!(
                io::Error::last_os_error().kind(),
                io::ErrorKind::Interrupted
            );
        }
    }
    println!("stage2 out end {n}");
    eprintln!("stage2 err end {n}");
}
