//! PID 1 for standalone jobs, Alpine sleep and monitored OCI services. No host control channel.
mod health;
use libc::{SIGCHLD, SIGTERM};
use std::{io, process::ExitCode};

extern "C" fn caught(_: libc::c_int) {}

fn main() -> ExitCode {
    let mut args = std::env::args().skip(1);
    let mut monitor = None;
    let mut standalone = false;
    let mut forward = SIGTERM;
    let command = match args.next().as_deref() {
        None => vec!["/bin/busybox".to_owned(), "sleep".into(), "8".into()],
        Some("child") => {
            // The Docker client owns both streams and the observed exit status.
            standalone = true;
            args.collect()
        }
        Some(mode @ ("interrupt" | "monitor")) => {
            if mode == "interrupt" {
                forward = libc::SIGINT;
            }
            let Some(check) = health::Monitor::parse(&mut args) else {
                return ExitCode::FAILURE;
            };
            monitor = check;
            args.collect()
        }
        Some("probe-http") => {
            let Some(port) = args
                .next()
                .and_then(|v| v.parse::<u16>().ok())
                .filter(|p| *p >= 1024)
            else {
                return ExitCode::FAILURE;
            };
            return ExitCode::from(u8::from(!health::probe(port)));
        }
        _ => return ExitCode::FAILURE,
    };
    if !command.first().is_some_and(|p| p.starts_with('/')) {
        return ExitCode::FAILURE;
    }
    let strings = command
        .into_iter()
        .map(|s| std::ffi::CString::new(s).unwrap())
        .collect::<Vec<_>>();
    let argv = strings
        .iter()
        .map(|s| s.as_ptr())
        .chain([std::ptr::null()])
        .collect::<Vec<_>>();
    // This statically linked process starts single threaded with no user input.
    // Install the disposition while TERM is blocked. ExecStop observes SigCgt.
    unsafe {
        if libc::getpid() != 1 || !(1..=65532).contains(&libc::geteuid()) {
            return ExitCode::FAILURE;
        }
        let mut mask: libc::sigset_t = std::mem::zeroed();
        let mut old: libc::sigset_t = std::mem::zeroed();
        libc::sigemptyset(&mut mask);
        libc::sigaddset(&mut mask, SIGTERM);
        libc::sigaddset(&mut mask, SIGCHLD);
        if libc::sigprocmask(libc::SIG_BLOCK, &mask, &mut old) != 0
            || libc::signal(SIGTERM, caught as *const () as libc::sighandler_t) == libc::SIG_ERR
            || libc::signal(SIGCHLD, libc::SIG_DFL) == libc::SIG_ERR
        {
            return ExitCode::FAILURE;
        }
        // No clone flags, threads or namespace creation. PID 2 is the sole child.
        let pid = libc::syscall(libc::SYS_fork) as libc::pid_t;
        if pid == 0 {
            if libc::signal(SIGTERM, libc::SIG_DFL) != libc::SIG_ERR
                && libc::sigprocmask(libc::SIG_SETMASK, &old, std::ptr::null_mut()) == 0
            {
                libc::execv(argv[0], argv.as_ptr());
            }
            libc::_exit(127);
        }
        if pid != 2 {
            return ExitCode::FAILURE;
        }
        let mut forwarded = false;
        loop {
            let mut status = 0;
            let child = libc::waitpid(-1, &mut status, libc::WNOHANG);
            if child == pid {
                if libc::WIFEXITED(status) {
                    let code = libc::WEXITSTATUS(status);
                    if !standalone {
                        println!("skifflet-init reaped exit={code}");
                    }
                    return ExitCode::from(code as u8);
                }
                if libc::WIFSIGNALED(status) {
                    let sig = libc::WTERMSIG(status);
                    if !standalone {
                        println!("skifflet-init reaped signal={sig}");
                    }
                    if !standalone && forwarded && sig == forward {
                        return ExitCode::SUCCESS;
                    }
                    return ExitCode::from((128 + sig) as u8);
                }
                return ExitCode::FAILURE;
            }
            if child < 0 {
                if io::Error::last_os_error().kind() == io::ErrorKind::Interrupted {
                    continue;
                }
                return ExitCode::FAILURE;
            }
            if child > 0 {
                continue;
            }
            let mut sig = 0;
            if let Some(h) = monitor.as_mut() {
                sig = libc::sigtimedwait(&mask, std::ptr::null_mut(), &h.wait());
                if sig < 0 {
                    match io::Error::last_os_error().kind() {
                        io::ErrorKind::WouldBlock | io::ErrorKind::Interrupted => continue,
                        _ => return ExitCode::FAILURE,
                    }
                }
            } else if libc::sigwait(&mask, &mut sig) != 0 {
                return ExitCode::FAILURE;
            }
            if sig == SIGTERM && !forwarded && libc::kill(pid, forward) == 0 {
                forwarded = true;
                if !standalone {
                    println!("skifflet-init forwarded signal={forward}");
                }
            }
        }
    }
}
