//! Statically linked, fixed OCI payload. No loader, shell or external programs.
use std::{env, io, process};

unsafe extern "C" {
    fn getpid() -> i32;
    fn getuid() -> u32;
    fn getgid() -> u32;
    fn getgroups(size: i32, list: *mut u32) -> i32;
    fn fcntl(fd: i32, cmd: i32, ...) -> i32;
    fn socket(domain: i32, kind: i32, protocol: i32) -> i32;
    fn signal(sig: i32, action: usize) -> usize;
    fn pause() -> i32;
    #[cfg(feature = "stage8")]
    fn poll(fds: *mut u8, nfds: usize, timeout: i32) -> i32;
    fn _exit(code: i32) -> !;
}

extern "C" fn stop(_: i32) {
    unsafe { _exit(0) }
}

fn main() {
    let mode = env::args().nth(1).expect("mode");
    assert_eq!(env::vars().count(), 2);
    assert_eq!(env::var("PATH").as_deref(), Ok("/"));
    assert_eq!(env::var("HOME").as_deref(), Ok("/tmp"));
    // The reviewed profile caps the descriptor table at 256 and denies socket().
    unsafe {
        assert_eq!((getpid(), getuid(), getgid()), (1, 65532, 65532));
        assert_eq!(getgroups(0, std::ptr::null_mut()), 0);
        for fd in 3..256 {
            assert_eq!(fcntl(fd, 1), -1); // F_GETFD
            assert_eq!(io::Error::last_os_error().raw_os_error(), Some(9)); // EBADF
        }
        assert_eq!(socket(2, 1, 0), -1);
        assert_eq!(io::Error::last_os_error().raw_os_error(), Some(1)); // EPERM
    }
    println!("stage1 out 1");
    eprintln!("stage1 err 1");
    // In the coordinated trial the handler is a stop boundary only after both writes.
    unsafe {
        #[cfg(feature = "stage8")]
        if mode == "force" {
            // The stage 8 driver requests stop during this window. Use the
            // existing poll allowlist without adding a control descriptor.
            assert_eq!(poll(std::ptr::null_mut(), 0, 500), 0);
        }
        #[cfg(feature = "stage8")]
        let action = stop as *const () as usize;
        #[cfg(not(feature = "stage8"))]
        let action = if mode == "force" {
            1
        } else {
            stop as *const () as usize
        };
        assert_ne!(signal(15, action), usize::MAX);
    }
    match mode.as_str() {
        "exit0" => process::exit(0),
        "exit42" => process::exit(42),
        "term" | "force" => loop {
            unsafe {
                pause();
            }
        },
        _ => process::exit(126),
    }
}
