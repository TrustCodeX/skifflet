//! Fixed, static x86-64 Linux PID 1 for the isolated guest only.
use std::{
    env, io, process,
    sync::atomic::{AtomicBool, Ordering},
    time::{Duration, Instant},
};

static STOP: AtomicBool = AtomicBool::new(false);
extern "C" fn finish(_: i32) {
    STOP.store(true, Ordering::Relaxed);
}

unsafe extern "C" {
    fn getpid() -> i32;
    fn getuid() -> u32;
    fn getgid() -> u32;
    fn getgroups(n: i32, groups: *mut u32) -> i32;
    fn fcntl(fd: i32, cmd: i32, ...) -> i32;
    fn socket(domain: i32, kind: i32, protocol: i32) -> i32;
    fn mkdir(path: *const i8, mode: u32) -> i32;
    fn syscall(number: i64, ...) -> i64;
    fn signal(sig: i32, action: usize) -> usize;
    fn poll(fds: *mut u8, count: usize, timeout: i32) -> i32;
    fn pause() -> i32;
}

fn errno() -> i32 {
    io::Error::last_os_error().raw_os_error().unwrap()
}

fn tick() {
    if unsafe { poll(std::ptr::null_mut(), 0, 20) } < 0 {
        assert_eq!(errno(), 4);
    }
}

fn pair(s: &str) {
    println!("stage4 out {s}");
    eprintln!("stage4 err {s}");
}

fn neighbor() {
    let mut n = 0u64;
    while !STOP.load(Ordering::Relaxed) {
        n += 1;
        pair(&n.to_string());
        tick();
    }
    pair(&format!("end {n}"));
}

fn memory() -> ! {
    pair("memory");
    // Dirty at most 80 MiB in the verified 64 MiB leaf. The guest has no swap.
    let mut region = vec![0u8; 80 * 1024 * 1024];
    for page in region.chunks_mut(4096) {
        unsafe {
            page.as_mut_ptr().write_volatile(1);
        }
    }
    process::exit(79)
}

fn pids() -> ! {
    // The observer verifies pids.max=32 before release. Only the parent iterates.
    for attempt in 1..=32 {
        match unsafe { syscall(57) } {
            0 => loop {
                unsafe {
                    pause();
                }
            },
            -1 => {
                assert_eq!(errno(), 11);
                assert_eq!(attempt, 32);
                pair("pids-full");
                loop {
                    unsafe {
                        pause();
                    }
                }
            }
            _ => {}
        }
    }
    process::exit(79)
}

fn main() {
    let case = env::args().nth(1).unwrap();
    assert_eq!(env::vars().count(), 2);
    assert_eq!(env::var("PATH").as_deref(), Ok("/"));
    assert_eq!(env::var("HOME").as_deref(), Ok("/tmp"));
    unsafe {
        assert_eq!((getpid(), getuid(), getgid()), (1, 65532, 65532));
        assert_eq!(getgroups(0, std::ptr::null_mut()), 0);
        for fd in 3..256 {
            assert_eq!(fcntl(fd, 1), -1);
            assert_eq!(errno(), 9);
        }
        assert_eq!(socket(2, 1, 0), -1);
        assert_eq!(errno(), 1);
        let action = if case == "pids" {
            1
        } else {
            finish as *const () as usize
        };
        assert_ne!(signal(15, action), usize::MAX);
    }
    match case.as_str() {
        "neighbor" => return neighbor(),
        "memory" => memory(),
        "pids" => pids(),
        "cpu" => {
            let start = Instant::now();
            while start.elapsed() < Duration::from_millis(1200) {
                std::hint::spin_loop();
            }
            pair("cpu");
        }
        "deny" => {
            // Scratch is writable. mkdir itself is outside the allowlist.
            assert_eq!(unsafe { mkdir(c"/tmp/denied".as_ptr(), 0o700) }, -1);
            assert_eq!(errno(), 1);
            pair("denied");
        }
        _ => process::exit(79),
    }
    while !STOP.load(Ordering::Relaxed) {
        tick();
    }
}
