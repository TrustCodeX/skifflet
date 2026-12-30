//! Fail closed if we cannot re-exec from a sealed, anonymous Linux file.
use std::env;
use std::fs::File;
use std::io;
use std::os::fd::{AsRawFd, FromRawFd};
use std::os::unix::process::CommandExt;
use std::process::Command;

pub fn reexec() -> io::Result<()> {
    let mut source = File::open("/proc/self/exe")?;
    let seals = libc::F_SEAL_WRITE | libc::F_SEAL_SHRINK | libc::F_SEAL_GROW | libc::F_SEAL_SEAL;
    // Only kernel seals are evidence of the second invocation.
    let current = unsafe { libc::fcntl(source.as_raw_fd(), libc::F_GET_SEALS) };
    if current >= 0 && current & seals == seals {
        return Ok(());
    }
    let fd = unsafe {
        libc::memfd_create(
            c"stage1".as_ptr(),
            libc::MFD_ALLOW_SEALING | libc::MFD_CLOEXEC | libc::MFD_EXEC,
        )
    };
    if fd < 0 {
        return Err(io::Error::last_os_error());
    }
    // A successful memfd_create returned a new owned descriptor.
    let mut copy = unsafe { File::from_raw_fd(fd) };
    io::copy(&mut source, &mut copy)?;
    if unsafe { libc::fcntl(fd, libc::F_ADD_SEALS, seals) } < 0 {
        return Err(io::Error::last_os_error());
    }
    let mut cmd = Command::new(format!("/proc/self/fd/{fd}"));
    cmd.args(env::args_os().skip(1)).env_clear();
    let names = if env::args().nth(1).as_deref() == Some("tenant") {
        &[
            "STAGE1_ID",
            "STAGE1_CASE",
            "STAGE1_FIXTURE",
            "SKIFFLET_EXEC_KEY",
        ][..]
    } else {
        &[
            "STAGE1_ID",
            "STAGE1_CASE",
            "STAGE1_FIXTURE",
            "INVOCATION_ID",
            "NOTIFY_SOCKET",
        ][..]
    };
    for name in names {
        cmd.env(name, env::var_os(name).expect("missing unit environment"));
    }
    Err(cmd.exec())
}
