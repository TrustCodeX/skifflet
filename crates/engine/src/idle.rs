//! Wake hints only. The next pass always rechecks the manager and evidence.
//! A pidfd never authorizes a transition or supplies an exit result.
use super::*;
use std::os::fd::{AsRawFd, FromRawFd, OwnedFd};

use crate::notifications::{self, Subscription};
const FALLBACK_MS: i32 = 250;
const AUDIT: Duration = Duration::from_secs(3);
const FAST: Duration = Duration::from_millis(15);

fn watch(pid: i32) -> Result<OwnedFd> {
    ensure!(pid > 1);
    // SAFETY: pidfd_open takes two scalar arguments.
    let fd = unsafe { libc::syscall(libc::SYS_pidfd_open, pid, 0u32) };
    if fd < 0 {
        return Err(std::io::Error::last_os_error().into());
    }
    // SAFETY: pidfd_open returned a fresh descriptor with no other owner.
    Ok(unsafe { OwnedFd::from_raw_fd(fd as i32) })
}

fn wait(socket: &UnixListener, children: &[OwnedFd], notices: &mut Subscription) -> Result<bool> {
    let Some((peer, fresh)) = notices.channel()? else {
        return Ok(poll(socket, children, None, FALLBACK_MS)?.unwrap_or(false));
    };
    if fresh {
        return Ok(true);
    }
    let deadline = Instant::now() + AUDIT;
    loop {
        if notifications::changed(peer)? {
            return Ok(true);
        }
        let remaining = deadline.saturating_duration_since(Instant::now());
        if remaining.is_zero() {
            return Ok(true);
        }
        if let Some(ready) = poll(
            socket,
            children,
            Some(peer.watch().fd),
            remaining.as_millis() as i32,
        )? {
            return Ok(ready);
        }
    }
}

// None means only the manager socket woke up. Drain and filter its signals.
fn poll(
    socket: &UnixListener,
    children: &[OwnedFd],
    bus: Option<i32>,
    timeout: i32,
) -> std::io::Result<Option<bool>> {
    let mut fds: Vec<_> = std::iter::once(socket.as_raw_fd())
        .chain(children.iter().map(AsRawFd::as_raw_fd))
        .chain(bus)
        .map(|fd| libc::pollfd {
            fd,
            events: libc::POLLIN,
            revents: 0,
        })
        .collect();
    // SAFETY: all descriptors stay open and the array is writable during poll.
    let n = unsafe { libc::poll(fds.as_mut_ptr(), fds.len() as _, timeout) };
    if n < 0 {
        return Err(std::io::Error::last_os_error());
    }
    // A zombie can remain readable until the manager publishes its result.
    // Keep the normal retry floor on that path to avoid spinning.
    if n == 0 || fds[0].revents & libc::POLLIN != 0 {
        return Ok(Some(true));
    }
    if fds[..1 + children.len()].iter().any(|fd| fd.revents != 0) {
        return Ok(Some(false));
    }
    if fds.last().unwrap().revents & libc::POLLIN == 0 {
        return Err(std::io::ErrorKind::BrokenPipe.into());
    }
    Ok(None)
}

impl Engine {
    fn steady_members(&self) -> Result<Vec<OwnedFd>> {
        let pending: bool = self.db.query_row(
            "SELECT EXISTS(SELECT 1 FROM oci_projects WHERE phase NOT IN ('running','down'))",
            [],
            |r| r.get(0),
        )?;
        ensure!(!pending);
        let mut children = Vec::new();
        for id in self.active()? {
            let (intent, p) = self.load(&id)?.context("missing attempt")?;
            ensure!(
                intent.terminal.is_none()
                    && p.phase == "running"
                    && !p.stop
                    && !p.remove
                    && p.result.is_none()
            );
            let created = fields(p.events.get("created").context("missing creation")?)?;
            children.push(watch(created.get("pid").context("missing pid")?.parse()?)?);
        }
        Ok(children)
    }

    pub(crate) fn wait_for_work(
        &self,
        socket: &UnixListener,
        notices: &mut Subscription,
        idle: bool,
    ) {
        if idle && hub::policy().is_some() {
            if let Ok(children) = self.steady_members() {
                match wait(socket, &children, notices) {
                    Ok(true) => return,
                    Ok(false) => {}
                    Err(err) => {
                        eprintln!("manager signals unavailable: {err:#}");
                        notices.failed();
                    }
                }
            }
        }
        thread::sleep(FAST);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::{os::linux::net::SocketAddrExt, os::unix::net::SocketAddr, process::Command};

    #[test]
    fn unfinished_projects_and_unreadable_attempts_require_fast_retry() -> Result<()> {
        let db = Connection::open_in_memory()?;
        db.execute_batch(SQL)?;
        db.execute_batch(oci_project::SCHEMA)?;
        let engine = Engine {
            db,
            network: Default::default(),
            boot: "first".into(),
        };
        assert!(engine.steady_members()?.is_empty());
        engine.db.execute(
            "INSERT INTO oci_projects VALUES('generation','demo','revision','net','starting',0)",
            [],
        )?;
        for phase in [
            "starting", "updating", "pausing", "stopping", "aborting", "recovery",
        ] {
            engine
                .db
                .execute("UPDATE oci_projects SET phase=?1", [phase])?;
            assert!(engine.steady_members().is_err(), "{phase}");
        }
        engine
            .db
            .execute("UPDATE oci_projects SET phase='down'", [])?;
        assert!(engine.steady_members()?.is_empty());
        engine
            .db
            .execute("INSERT INTO attempts VALUES('id','web','{}','{}',0)", [])?;
        assert!(engine.steady_members().is_err());
        Ok(())
    }

    #[test]
    fn idle_wait_detects_exit_and_pending_connection() -> Result<()> {
        let addr = SocketAddr::from_abstract_name(
            format!("skifflet-idle-{}", std::process::id()).as_bytes(),
        )?;
        let socket = UnixListener::bind_addr(&addr)?;
        assert!(poll(&socket, &[], None, 1)?.unwrap());
        let mut child = Command::new("/bin/true").spawn()?;
        let fd = watch(child.id() as i32);
        child.wait()?;
        assert!(!poll(&socket, &[fd?], None, 1000)?.unwrap());
        assert!(watch(0).is_err());
        let _client = UnixStream::connect_addr(&addr)?;
        let before = Instant::now();
        assert!(poll(&socket, &[], None, 2000)?.unwrap());
        assert!(before.elapsed() < Duration::from_secs(1));
        Ok(())
    }
}
