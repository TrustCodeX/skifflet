//! PID 1 for the reviewed Alpine sleep profile only. No host control channel.
use libc::{SIGCHLD, SIGTERM};
use std::{io, process::ExitCode};

extern "C" fn caught(_: libc::c_int) {}

fn main() -> ExitCode {
    // This statically linked process starts single threaded with no user input.
    // Install the disposition while TERM is blocked. ExecStop observes SigCgt.
    unsafe {
        if libc::getpid() != 1 || libc::geteuid() != 65532 {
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
            let argv = [
                c"busybox".as_ptr(),
                c"sleep".as_ptr(),
                c"8".as_ptr(),
                std::ptr::null(),
            ];
            if libc::signal(SIGTERM, libc::SIG_DFL) != libc::SIG_ERR
                && libc::sigprocmask(libc::SIG_SETMASK, &old, std::ptr::null_mut()) == 0
            {
                libc::execv(c"/bin/busybox".as_ptr(), argv.as_ptr());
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
                    println!("skifflet-init reaped exit={code}");
                    return ExitCode::from(code as u8);
                }
                if libc::WIFSIGNALED(status) {
                    let sig = libc::WTERMSIG(status);
                    println!("skifflet-init reaped signal={sig}");
                    if forwarded && sig == SIGTERM {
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
            let mut sig = 0;
            if libc::sigwait(&mask, &mut sig) != 0 {
                return ExitCode::FAILURE;
            }
            if sig == SIGTERM && !forwarded && libc::kill(pid, SIGTERM) == 0 {
                forwarded = true;
                println!("skifflet-init forwarded signal=15");
            }
        }
    }
}
